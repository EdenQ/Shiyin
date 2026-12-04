#if DEBUG
import Foundation
import GRDB

/// 重新辨識的繼承作用域：兩個資料庫同一個 meeting id、兩個執行緒交錯走 openInherit／inheritCandidates／noteInherit，
/// 各自的 before 只拿到自己記下的（fork design §F16.3「暫存的分域」，REV2-F16impl P2-1 的回歸）。
/// 只用內部的公開入口，`scripts/fork/f16-scope-check.py` 也拿它跟替身一起編譯（不開 app）
enum ForkVoiceScopeCheck {
    /// 兩庫同樣的說話者、同樣的指紋，只有旗標不同：
    /// idx 1 Amy（A 學、B 不學）、idx 2 Amy（A 不學、B 學）、idx 4 Bob（兩邊都學）
    static func seed(_ app: AppDatabase, amy1: Bool, amy2: Bool) throws {
        try app.pool.write { db in
            try db.execute(sql: """
                INSERT INTO meetings (id, title, meeting_date, source_filename, audio_file, created_at, updated_at)
                VALUES (1, 'scope', '2026-12-02', 's.wav', 's.wav', 'x', 'x')
                """)
            for (idx, name, flag) in [(1, "Amy", amy1), (2, "Amy", amy2), (4, "Bob", true)] {
                try db.execute(sql: "INSERT INTO speakers (meeting_id, idx, name, name_source, learn_voice, embedding) VALUES (1, ?, ?, 'manual', ?, ?)",
                               arguments: [idx, name, flag, Data([UInt8(idx), 7, 7, 7])])
            }
        }
    }

    /// 同步點的等待都有上限（REV3-F16impl P3）：等不到時記一筆錯誤、不無限期卡住
    struct Timeout: Error { var label: String }
    static let limit = DispatchTimeInterval.seconds(10)
    static func wait(_ s: DispatchSemaphore, _ label: String, _ errors: Errors) {
        if s.wait(timeout: .now() + limit) == .timedOut { errors.add(Timeout(label: label)) }
    }

    static func run(_ a: AppDatabase, _ b: AppDatabase) throws -> [String: Bool] {
        try seed(a, amy1: true, amy2: false)
        try seed(b, amy1: false, amy2: true)
        let openedA = DispatchSemaphore(value: 0), recordedB = DispatchSemaphore(value: 0), recordedA = DispatchSemaphore(value: 0)
        let errors = Errors()
        // A：開作用域 → 等 B 開完、記完 → 記：新 5 ← 手動另立舊 1（A 學）。同步點一律在 defer 釋放（出錯也不讓對方卡住）
        let ta = Thread {
            var opened = false
            defer {
                if !opened { openedA.signal() }
                recordedA.signal()
            }
            do {
                let old = try ForkVoiceRebuild.openInherit(a, 1)
                openedA.signal(); opened = true
                wait(recordedB, "A 等 B 記完", errors)  // l10n-skip
                _ = ForkVoiceRebuild.inheritCandidates(old)
                if let s = old.first(where: { $0.idx == 1 }) { _ = ForkVoiceRebuild.noteInherit(s, new: 5) }
            } catch { errors.add(error) }
        }
        // B：等 A 開了才開 → 記：新 5 ← 手動另立舊 2（B 學）
        let tb = Thread {
            defer { recordedB.signal() }
            wait(openedA, "B 等 A 開", errors)  // l10n-skip
            do {
                let old = try ForkVoiceRebuild.openInherit(b, 1)
                _ = ForkVoiceRebuild.inheritCandidates(old)
                if let s = old.first(where: { $0.idx == 2 }) { _ = ForkVoiceRebuild.noteInherit(s, new: 5) }
            } catch { errors.add(error) }
        }
        ta.start(); tb.start()
        wait(recordedA, "等 A 記完", errors)  // l10n-skip
        // 沒有開作用域的執行緒（例如 GoldenDump 直接呼叫 inheritNames）：記了也不能進任何一個
        let stray = DispatchSemaphore(value: 0)
        Thread {
            defer { stray.signal() }
            if let s = try? a.speakers(1).first(where: { $0.idx == 2 }) { _ = ForkVoiceRebuild.noteInherit(s, new: 7) }
            if let s = try? b.speakers(1).first(where: { $0.idx == 1 }) { _ = ForkVoiceRebuild.noteInherit(s, new: 7) }
        }.start()
        wait(stray, "野生的記錄", errors)  // l10n-skip
        if let e = errors.first { throw e }
        // 5：手動另立（看舊編號）；6：沿用 Amy（兩位同名 → 任一位 0 就 0）；7：沿用 Bob（看候選，兩邊都學）
        let inherited: [Int: (name: String, source: String, personId: Int64?)] = [5: ("Amy", "manual", nil), 6: ("Amy", "manual", nil), 7: ("Bob", "manual", nil)]
        let fa = try a.pool.write { db in try ForkVoiceRebuild.before(a, db, 1, inherited: inherited) }
        let fb = try b.pool.write { db in try ForkVoiceRebuild.before(b, db, 1, inherited: inherited) }
        // 開了沒走到 before（中途出錯）：同一個執行緒下一次 openInherit 清掉；之後 before 認不到
        let abandoned = DispatchSemaphore(value: 0)
        Thread {
            defer { abandoned.signal() }
            do {
                let old = try ForkVoiceRebuild.openInherit(a, 1)
                if let s = old.first(where: { $0.idx == 1 }) { _ = ForkVoiceRebuild.noteInherit(s, new: 5) }
                _ = try ForkVoiceRebuild.openInherit(b, 1)   // 下一次工作（換了庫）
            } catch { errors.add(error) }
        }.start()
        wait(abandoned, "中途放棄", errors)  // l10n-skip
        if let e = errors.first { throw e }
        let fStale = try a.pool.write { db in try ForkVoiceRebuild.before(a, db, 1, inherited: [5: ("Amy", "manual", nil)]) }
        // 清掉了：沒有手動對應 → 退到同名 Amy（A 的舊 2 不學）→ 0；殘留的話照手動另立的舊 1（學）→ 1
        let abandonedDropped = fStale.flags[5] == false
        return [
            "manualOwnA": fa.flags[5] == true,      // A 的舊 1 學
            "manualOwnB": fb.flags[5] == true,      // B 的舊 2 學（A 寫進 B 的話是 B 的舊 1 → 不學）
            "sameNameA": fa.flags[6] == false,
            "sameNameB": fb.flags[6] == false,
            "strayIgnoredA": fa.flags[7] == true,   // 野生的 noteInherit(舊 2, 新 7) 寫進 A 的話會變成 A 的舊 2 → 不學
            "strayIgnoredB": fb.flags[7] == true,
            "abandonedDropped": abandonedDropped,
        ]
    }

    /// 回執與嘗試代號（fork design §F16.3）：每一次嘗試在自己的執行緒上做重建交易、之後送自己的完成（同正式的 JobRunner：
    /// 存檔和回呼在同一段同步程式），用同步點控制先後。只用 `before`／`after`／`complete(app, m, receipt:)`，修正前的版本也編得過
    static func receipts(_ app: AppDatabase) throws -> [String: Bool] {
        struct Rollback: Error {}
        let m: Int64 = 1
        let errors = Errors()
        struct Snap: Equatable { var row: [String]; var pending: [String]; var prints: [Int64] }
        func row() throws -> (op: String, job: Int64?)? {
            try app.pool.read { db in
                try Row.fetchOne(db, sql: "SELECT op_id, job_id FROM ma_voice_rebuild WHERE meeting_id = ?", arguments: [m]).map { ($0["op_id"], $0["job_id"]) }
            }
        }
        func snap() throws -> Snap {
            try app.pool.read { db in
                Snap(row: try Row.fetchAll(db, sql: "SELECT op_id, job_id, job_started, tag_learn_json FROM ma_voice_rebuild WHERE meeting_id = ?", arguments: [m])
                        .map { "\($0["op_id"] as String? ?? "")|\($0["job_id"] as Int64? ?? 0)|\($0["job_started"] as String? ?? "")|\($0["tag_learn_json"] as String? ?? "")" },
                     pending: try String.fetchAll(db, sql: "SELECT coalesce(op_id, '') FROM ma_retranscribe_pending WHERE meeting_id = ?", arguments: [m]),
                     prints: try Int64.fetchAll(db, sql: "SELECT id FROM voiceprints ORDER BY id"))
            }
        }
        enum Kind { case ok, rollbackAfterOp, failBeforeOp }
        final class Attempt: @unchecked Sendable {
            let built = DispatchSemaphore(value: 0), go = DispatchSemaphore(value: 0), done = DispatchSemaphore(value: 0)
        }
        /// 開一個執行緒做一次重建（停在完成之前）；finish 讓它送完成並等它結束
        func start(job: Int64, started: String, _ kind: Kind) -> Attempt {
            let at = Attempt()
            Thread {
                var built = false
                defer {
                    if !built { at.built.signal() }
                    at.done.signal()
                }
                do {
                    try app.pool.write { db in
                        try db.execute(sql: "DELETE FROM jobs")
                        try db.execute(sql: "INSERT INTO jobs (id, meeting_id, kind, status, created_at, started_at) VALUES (?, ?, 'rediarize', 'running', 'x', ?)",
                                       arguments: [job, m, started])
                    }
                    do {
                        try app.pool.write { db in
                            let before = try ForkVoiceRebuild.before(app, db, m, inherited: [:])
                            if kind == .failBeforeOp { throw Rollback() }
                            try ForkVoiceRebuild.after(db, m, before)
                            // 這一代的 F12.15 pending（看較舊的回呼有沒有動到；樣本由快照的 voiceprints 一起比）
                            try db.execute(sql: "INSERT OR REPLACE INTO ma_retranscribe_pending (meeting_id, fingerprint, payload, created_at, op_id) VALUES (?, '', '{}', 'x', ?)",
                                           arguments: [m, "p\(job)-\(UUID().uuidString)"])
                            if kind == .rollbackAfterOp { throw Rollback() }
                        }
                    } catch is Rollback {}
                } catch { errors.add(error) }
                at.built.signal(); built = true
                guard at.go.wait(timeout: .now() + limit) == .success else { errors.add(Timeout(label: "等送完成")); return }  // l10n-skip
                ForkVoiceRebuild.complete(app, m, receipt: .init(id: job, started: started))
            }.start()
            wait(at.built, "等重建", errors)  // l10n-skip
            return at
        }
        func finish(_ at: Attempt) {
            at.go.signal()
            wait(at.done, "等完成", errors)  // l10n-skip
        }
        var result: [String: Bool] = [:]
        let same = "2026-12-02T10:00:00Z"
        // 1. A 提交；同一個 job id 同一秒的 B 回滾，送 B 的完成 → 認不到 A
        var a = start(job: 9, started: same, .ok)
        let ra = try row()
        var b = start(job: 9, started: same, .rollbackAfterOp)
        finish(b)
        let r1 = try row()
        result["rolledBackSameSecondNotClaimed"] = ra != nil && r1?.op == ra?.op
        finish(a)
        // 1b. B 在寫操作紀錄之前就失敗（DEBUG 的 failSave、上游刪說話者前出錯）
        a = start(job: 9, started: same, .ok)
        let ra2 = try row()
        b = start(job: 9, started: same, .failBeforeOp)
        finish(b)
        let r1b = try row()
        result["failedBeforeOpNotClaimed"] = ra2 != nil && r1b?.op == ra2?.op
        finish(a)
        // 2. 不同工作，兩次都提交後才送 A 的完成 → 不動 B；B 的完成認領
        a = start(job: 10, started: "2026-12-02T10:01:00Z", .ok)
        b = start(job: 11, started: "2026-12-02T10:02:00Z", .ok)
        let rb = try row()
        finish(a)
        let r2 = try row()
        result["olderCallbackAfterTwoCommits"] = rb?.job == 11 && r2?.op == rb?.op
        finish(b)
        result["ownCallbackClaims"] = try row() == nil
        // 2b. 同一個 job id、同一秒，兩次都提交，先送 A 再送 B（REV3-F16impl P2）：A 送完時 B 的列、pending、樣本原樣，最後由 B 認領
        a = start(job: 12, started: same, .ok)
        b = start(job: 12, started: same, .ok)
        let before = try snap()
        finish(a)
        let afterA = try snap()
        result["sameSecondOlderCallbackLeavesNewer"] = before.row.count == 1 && afterA == before
        finish(b)
        let r2b = try row()
        result["sameSecondNewerClaims"] = afterA.row.count == 1 && r2b == nil   // B 送之前還在、B 自己送完才認領
        // 3. 同一代只認一次：認領後列被寫回，沒有嘗試代號的回呼不再認領
        a = start(job: 13, started: same, .ok)
        let latest = try row()
        finish(a)
        let claimedOnce = try row() == nil
        try app.pool.write { db in
            try db.execute(sql: "INSERT INTO ma_voice_rebuild (meeting_id, op_id, kind, fingerprint, tag_learn_json, job_id, job_started, created_at) VALUES (?, ?, 'rediarize', '', '[]', 13, ?, 'x')",
                           arguments: [m, latest?.op, same])
        }
        let again = DispatchSemaphore(value: 0)
        Thread {
            defer { again.signal() }
            ForkVoiceRebuild.complete(app, m, receipt: .init(id: 13, started: same))
        }.start()
        wait(again, "再送一次", errors)  // l10n-skip
        let r3 = try row()
        result["sameAttemptClaimedOnce"] = latest != nil && claimedOnce && r3 != nil
        // 4. 同一個執行緒、同一個 job id、同一秒，兩次都提交，先送 A 再送 B（REV4-F16impl P2-1，正式的完成入口、不帶代號）
        func rebuildHere(job: Int64, started: String, _ kind: Kind, jobs: [(Int64, String)]? = nil, kinds: [Int64: String] = [:]) throws {
            try app.pool.write { db in
                try db.execute(sql: "DELETE FROM jobs")
                for (id, status) in jobs ?? [(job, "running")] {
                    try db.execute(sql: "INSERT INTO jobs (id, meeting_id, kind, status, created_at, started_at) VALUES (?, ?, ?, ?, 'x', ?)",
                                   arguments: [id, m, kinds[id] ?? "rediarize", status, started])
                }
            }
            do {
                try app.pool.write { db in
                    if kind == .failBeforeOp {
                        ForkVoiceRebuild.beginAttempt(db, m)   // 開始了、還沒寫操作紀錄就失敗
                        throw Rollback()
                    }
                    let before = try ForkVoiceRebuild.before(app, db, m, inherited: [:])
                    try ForkVoiceRebuild.after(db, m, before)
                    try db.execute(sql: "INSERT OR REPLACE INTO ma_retranscribe_pending (meeting_id, fingerprint, payload, created_at, op_id) VALUES (?, '', '{}', 'x', ?)",
                                   arguments: [m, "p\(job)-\(UUID().uuidString)"])
                    if kind == .rollbackAfterOp { throw Rollback() }
                }
            } catch is Rollback {}
        }
        try rebuildHere(job: 14, started: same, .ok)
        try rebuildHere(job: 14, started: same, .ok)
        let beforeSame = try snap()
        ForkVoiceRebuild.complete(app, m, receipt: .init(id: 14, started: same))   // A 的回呼（較舊）
        let afterSameA = try snap()
        result["sameThreadOlderCallbackLeavesNewer"] = beforeSame.row.count == 1 && afterSameA == beforeSame
        ForkVoiceRebuild.complete(app, m, receipt: .init(id: 14, started: same))   // B 的回呼
        let r4 = try row()
        result["sameThreadNewerClaims"] = afterSameA.row.count == 1 && r4 == nil
        // 5. 開始了、在寫操作紀錄前回滾（上游丟錯，不會送回呼）：代號跟著拿掉，同一個回執的下一次照常由自己的回呼認領
        try rebuildHere(job: 15, started: same, .failBeforeOp)
        try rebuildHere(job: 15, started: same, .ok)
        let r5 = try row()
        ForkVoiceRebuild.complete(app, m, receipt: .init(id: 15, started: same))   // 成功那一次的回呼
        let r5a = try row()
        result["rollbackBeforeOpClearsAttempt"] = r5 != nil && r5a == nil
        // 6. 排隊中的工作不算回執：同一場一筆 running、一筆 queued → 操作紀錄是 running 那一筆；只有 queued → 沒有回執
        try rebuildHere(job: 16, started: same, .ok, jobs: [(16, "running"), (17, "queued")])
        let r6 = try row()
        ForkVoiceRebuild.complete(app, m, receipt: .init(id: 16, started: same))
        try rebuildHere(job: 18, started: same, .ok, jobs: [(18, "queued")])
        let r6b = try row()
        ForkVoiceRebuild.complete(app, m, receipt: .init(id: 18, started: same))
        let r6c = try row()
        result["queuedJobNotReceipt"] = r6?.job == 16 && r6b != nil && r6b?.job == nil && r6c != nil
        try app.pool.write { db in try db.execute(sql: "DELETE FROM ma_voice_rebuild") }
        // 7. 配發前就結束的呼叫端（別的執行緒、沒有開始過）：回執相同也認不到；提交的那一次自己照常
        a = start(job: 19, started: same, .ok)
        let stray = DispatchSemaphore(value: 0)
        Thread {
            defer { stray.signal() }
            ForkVoiceRebuild.complete(app, m, receipt: .init(id: 19, started: same))
        }.start()
        wait(stray, "沒有開始過的回呼", errors)  // l10n-skip
        let r7 = try row()
        finish(a)
        let r7b = try row()
        result["callbackWithoutAttemptNotClaimed"] = r7 != nil && r7?.job == 19 && r7b == nil
        // 8. 首次轉錄（沒有舊說話者、不經過 capture）：rebuilt 自己配發代號，正常的回呼認領得到（REV4-F16impl P2-2）
        try app.pool.write { db in
            try db.execute(sql: "DELETE FROM jobs")
            try db.execute(sql: "INSERT INTO jobs (id, meeting_id, kind, status, created_at, started_at) VALUES (20, ?, 'transcribe', 'running', 'x', ?)",
                           arguments: [m, same])
            try db.execute(sql: "DELETE FROM speakers WHERE meeting_id = ?", arguments: [m])
            try db.execute(sql: "DELETE FROM segments WHERE meeting_id = ?", arguments: [m])
            try db.execute(sql: "INSERT INTO segments (meeting_id, seq, start, end, text, speaker, kind) VALUES (?, 0, 0, 10, 'x', 1, 'final')", arguments: [m])
            try db.execute(sql: "INSERT INTO speaker_tags (meeting_id, start, end, name, kind, created_at) VALUES (?, 2, 4, 'Tia', 'now', 'x')", arguments: [m])
            try db.execute(sql: "INSERT INTO speakers (meeting_id, idx, name, name_source) VALUES (?, 1, 'S1', 'default')", arguments: [m])
            try ForkVoiceRebuild.rebuilt(db, m)
        }
        let firstRow = try app.pool.read { db in try String.fetchOne(db, sql: "SELECT tag_learn_json FROM ma_voice_rebuild WHERE meeting_id = ?", arguments: [m]) }
        ForkVoiceRebuild.complete(app, m, receipt: .init(id: 20, started: same))
        let r8 = try row()
        result["firstTranscriptionClaims"] = (firstRow ?? "").contains("Tia") && r8 == nil
        try app.pool.write { db in try db.execute(sql: "DELETE FROM speaker_tags WHERE meeting_id = ?", arguments: [m]) }
        // 9. 排隊的其他種類、取消時點（fork design §F16.9 合併後補）：只有轉錄、重新辨識的那一筆 running 工作算回執
        func noReceipt(_ jobs: [(Int64, String)], kinds: [Int64: String]) throws -> Bool {
            try rebuildHere(job: jobs[0].0, started: same, .ok, jobs: jobs, kinds: kinds)
            let r = try row(), s = try snap()
            for (id, _) in jobs { ForkVoiceRebuild.complete(app, m, receipt: .init(id: id, started: same)) }
            let after = try snap()
            let ok = r != nil && r?.job == nil && after == s   // 操作紀錄沒有回執，誰的回呼都認不到
            try app.pool.write { db in try db.execute(sql: "DELETE FROM ma_voice_rebuild") }
            return ok
        }
        //   9a. 同一場 running 的是別種工作（壓縮）
        result["otherKindNotReceipt"] = try noReceipt([(30, "running")], kinds: [30: "compress"])
        //   9b. 同一場同時有 running 的轉錄和重新辨識（不止一筆，不知道是哪一筆）
        result["twoRunningNotReceipt"] = try noReceipt([(31, "running"), (32, "running")], kinds: [31: "transcribe", 32: "rediarize"])
        //   9c. 已取消、已失敗的工作
        result["cancelledJobNotReceipt"] = try noReceipt([(33, "cancelled")], kinds: [33: "transcribe"])
        result["failedJobNotReceipt"] = try noReceipt([(34, "failed")], kinds: [34: "rediarize"])
        //   9d. A 提交後被取消、沒送回呼；B（新的 job id）提交 → A 遲到的回呼不動 B 的列，B 自己的回呼認領
        try rebuildHere(job: 35, started: same, .ok)
        try rebuildHere(job: 36, started: same, .ok, jobs: [(35, "cancelled"), (36, "running")])
        let r9d = try row(), s9d = try snap()
        ForkVoiceRebuild.complete(app, m, receipt: .init(id: 35, started: same))
        let s9d2 = try snap()
        ForkVoiceRebuild.complete(app, m, receipt: .init(id: 36, started: same))
        let r9d3 = try row()
        result["cancelledAfterCommitLeavesNext"] = r9d?.job == 36 && s9d2 == s9d && r9d3 == nil
        //   9e. C 提交、還沒送回呼，同一個 job 又開始一次而在寫操作紀錄之後回滾（交易裡被取消）→ C 的列、pending 原樣；
        //       C 的回呼認不到（新的一次開始時就作廢，§F16.3），列留給啟動清掉
        try rebuildHere(job: 37, started: same, .ok)
        let s9e = try snap()
        try rebuildHere(job: 37, started: same, .rollbackAfterOp)
        let s9e2 = try snap()
        ForkVoiceRebuild.complete(app, m, receipt: .init(id: 37, started: same))
        let s9e3 = try snap()
        result["rollbackAfterOpLeavesCommitted"] = s9e.row.count == 1 && s9e2 == s9e && s9e3 == s9e
        try app.pool.write { db in try db.execute(sql: "DELETE FROM ma_voice_rebuild"); try db.execute(sql: "DELETE FROM jobs") }
        if let e = errors.first { throw e }
        return result
    }

    /// KEEP0 的純函式（fork design §F16.3、§F16.9 第 16 項）：時間版、聲音版。`f16-scope-check.py --rev` 換成沒有 KEEP0 的舊版時
    /// 用 `-D MA_NO_KEEP0` 編，這一組回傳空的
    static func keep0() -> [String: Bool] {
        #if MA_NO_KEEP0
        return [:]
        #else
        typealias R = ForkVoiceRebuild
        var result: [String: Bool] = [:]
        let dan: Set<Int> = [2]   // 舊說話者 2 不學
        // 時間版：新編號 → [舊編號: 秒數]
        result["timeSplitBoth"] = R.keepDeclinedByTime([2: [2: 45], 4: [2: 40]], declined: dan, candidates: [4]) == [4]
        result["timeMergeOverHalf"] = R.keepDeclinedByTime([2: [2: 55, 3: 40]], declined: dan, candidates: [2]) == [2]
        result["timeShortNotTriggered"] = R.keepDeclinedByTime([4: [2: 5]], declined: dan, candidates: [4]).isEmpty
        result["timeEightTriggered"] = R.keepDeclinedByTime([4: [2: 8]], declined: dan, candidates: [4]) == [4]
        result["timeHalfNotTriggered"] = R.keepDeclinedByTime([2: [2: 40, 3: 40]], declined: dan, candidates: [2]).isEmpty
        result["timeSeveralDeclinedSummed"] = R.keepDeclinedByTime([2: [2: 30, 5: 30, 3: 40]], declined: [2, 5], candidates: [2]) == [2]
        result["timeUnassignedCountsInTotal"] = R.keepDeclinedByTime([2: [2: 40, nil: 40]], declined: dan, candidates: [2]).isEmpty
        result["timeNotCandidateUnchanged"] = R.keepDeclinedByTime([1: [2: 90]], declined: dan, candidates: [4]).isEmpty
        result["timeNoDeclinedNothing"] = R.keepDeclinedByTime([2: [3: 90]], declined: dan, candidates: [2]).isEmpty
        // 聲音版
        func unit(_ k: Int, _ a: Float = 1, _ k2: Int = 0) -> [Float] {
            var v = [Float](repeating: 0, count: 8)
            v[k] = a
            if a < 1 { v[k2] = (1 - a * a).squareRoot() }
            return v
        }
        let olds = [R.VoiceItem(idx: 1, vector: unit(1), seconds: 30, learn: true), R.VoiceItem(idx: 2, vector: unit(2), seconds: 30, learn: false)]
        result["voiceSameDeclined"] = R.keepDeclinedByVoice(new: [.init(idx: 4, vector: unit(2, 0.9, 5), seconds: 30, learn: true)], old: olds, candidates: [4]) == [4]
        result["voiceUnlikeNotTriggered"] = R.keepDeclinedByVoice(new: [.init(idx: 4, vector: unit(2, 0.7, 5), seconds: 30, learn: true)], old: olds, candidates: [4]).isEmpty
        result["voiceBestIsLearnable"] = R.keepDeclinedByVoice(new: [.init(idx: 4, vector: unit(1, 0.9, 5), seconds: 30, learn: true)], old: olds, candidates: [4]).isEmpty
        result["voiceShortNotTriggered"] = R.keepDeclinedByVoice(new: [.init(idx: 4, vector: unit(2), seconds: 5, learn: true)], old: olds, candidates: [4]).isEmpty
        result["voiceMappedNotCandidate"] = R.keepDeclinedByVoice(new: [.init(idx: 2, vector: unit(2), seconds: 30, learn: true)], old: olds, candidates: [4]).isEmpty
        // 同分（兩位舊說話者同一個聲音，一位學、一位不學）：兩種輸入順序都記 0（REV-KEEP0 P3-1）
        let tieLearn = R.VoiceItem(idx: 1, vector: unit(3), seconds: 30, learn: true), tieDeclined = R.VoiceItem(idx: 2, vector: unit(3), seconds: 30, learn: false)
        let tieNew: [R.VoiceItem] = [.init(idx: 4, vector: unit(3, 0.9, 5), seconds: 30, learn: true)]
        result["voiceTieDeclinedFirst"] = R.keepDeclinedByVoice(new: tieNew, old: [tieDeclined, tieLearn], candidates: [4]) == [4]
        result["voiceTieLearnableFirst"] = R.keepDeclinedByVoice(new: tieNew, old: [tieLearn, tieDeclined], candidates: [4]) == [4]
        return result
        #endif
    }

    final class Errors: @unchecked Sendable {
        private let lock = NSLock()
        private var list: [Error] = []
        func add(_ e: Error) { lock.withLock { list.append(e) } }
        var first: Error? { lock.withLock { list.first } }
    }
}
#endif
