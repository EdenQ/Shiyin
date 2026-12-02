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

    static func run(_ a: AppDatabase, _ b: AppDatabase) throws -> [String: Bool] {
        try seed(a, amy1: true, amy2: false)
        try seed(b, amy1: false, amy2: true)
        let openedA = DispatchSemaphore(value: 0), recordedB = DispatchSemaphore(value: 0), recordedA = DispatchSemaphore(value: 0)
        let errors = Errors()
        // A：開作用域 → 等 B 開完、記完 → 記：新 5 ← 手動另立舊 1（A 學）
        let ta = Thread {
            do {
                let old = try ForkVoiceRebuild.openInherit(a, 1)
                openedA.signal()
                recordedB.wait()
                _ = ForkVoiceRebuild.inheritCandidates(old)
                if let s = old.first(where: { $0.idx == 1 }) { _ = ForkVoiceRebuild.noteInherit(s, new: 5) }
            } catch { errors.add(error) }
            recordedA.signal()
        }
        // B：等 A 開了才開 → 記：新 5 ← 手動另立舊 2（B 學）
        let tb = Thread {
            openedA.wait()
            do {
                let old = try ForkVoiceRebuild.openInherit(b, 1)
                _ = ForkVoiceRebuild.inheritCandidates(old)
                if let s = old.first(where: { $0.idx == 2 }) { _ = ForkVoiceRebuild.noteInherit(s, new: 5) }
            } catch { errors.add(error) }
            recordedB.signal()
        }
        ta.start(); tb.start()
        recordedA.wait()
        // 沒有開作用域的執行緒（例如 GoldenDump 直接呼叫 inheritNames）：記了也不能進任何一個
        let stray = DispatchSemaphore(value: 0)
        Thread {
            if let s = try? a.speakers(1).first(where: { $0.idx == 2 }) { _ = ForkVoiceRebuild.noteInherit(s, new: 7) }
            if let s = try? b.speakers(1).first(where: { $0.idx == 1 }) { _ = ForkVoiceRebuild.noteInherit(s, new: 7) }
            stray.signal()
        }.start()
        stray.wait()
        if let e = errors.first { throw e }
        // 5：手動另立（看舊編號）；6：沿用 Amy（兩位同名 → 任一位 0 就 0）；7：沿用 Bob（看候選，兩邊都學）
        let inherited: [Int: (name: String, source: String, personId: Int64?)] = [5: ("Amy", "manual", nil), 6: ("Amy", "manual", nil), 7: ("Bob", "manual", nil)]
        let fa = try a.pool.write { db in try ForkVoiceRebuild.before(a, db, 1, inherited: inherited) }
        let fb = try b.pool.write { db in try ForkVoiceRebuild.before(b, db, 1, inherited: inherited) }
        // 開了沒走到 before（中途出錯）：同一個執行緒下一次 openInherit 清掉；之後 before 認不到
        let abandoned = DispatchSemaphore(value: 0)
        Thread {
            do {
                let old = try ForkVoiceRebuild.openInherit(a, 1)
                if let s = old.first(where: { $0.idx == 1 }) { _ = ForkVoiceRebuild.noteInherit(s, new: 5) }
                _ = try ForkVoiceRebuild.openInherit(b, 1)   // 下一次工作（換了庫）
            } catch { errors.add(error) }
            abandoned.signal()
        }.start()
        abandoned.wait()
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

    /// 回執（fork design §F16.3）：同一個 job id、同一秒的開始時間（字串相同）重跑時，回滾的那一次、或較舊的那一代都不能被認領
    static func receipts(_ app: AppDatabase) throws -> [String: Bool] {
        struct Rollback: Error {}
        let m: Int64 = 1
        func row() throws -> (op: String, job: Int64?)? {
            try app.pool.read { db in
                try Row.fetchOne(db, sql: "SELECT op_id, job_id FROM ma_voice_rebuild WHERE meeting_id = ?", arguments: [m]).map { ($0["op_id"], $0["job_id"]) }
            }
        }
        func rebuild(job: Int64, started: String, fail: Bool) throws {
            try app.pool.write { db in
                try db.execute(sql: "DELETE FROM jobs")
                try db.execute(sql: "INSERT INTO jobs (id, meeting_id, kind, status, created_at, started_at) VALUES (?, ?, 'rediarize', 'running', 'x', ?)", arguments: [job, m, started])
            }
            do {
                try app.pool.write { db in
                    try ForkVoiceRebuild.after(db, m, ForkVoiceRebuild.Before())
                    if fail { throw Rollback() }
                }
            } catch is Rollback {}
        }
        var result: [String: Bool] = [:]
        let same = "2026-12-02T10:00:00Z"
        // 1. A 提交、沒完成；同一個 job id 同一秒重跑的 B 回滾，照樣送 B 的完成 → 認不到 A
        try rebuild(job: 9, started: same, fail: false)
        let a = try row()
        try rebuild(job: 9, started: same, fail: true)
        ForkVoiceRebuild.complete(app, m, receipt: .init(id: 9, started: same))
        let afterB = try row()
        result["rolledBackSameSecondNotClaimed"] = a != nil && afterB?.op == a?.op
        // 1b. 同上，但 B 在寫操作紀錄之前就失敗（DEBUG 的 failSave、上游刪說話者前出錯）
        try rebuild(job: 9, started: same, fail: false)
        let a2 = try row()
        do {
            try app.pool.write { db in
                _ = try ForkVoiceRebuild.before(app, db, m, inherited: [:])
                throw Rollback()
            }
        } catch is Rollback {}
        ForkVoiceRebuild.complete(app, m, receipt: .init(id: 9, started: same))
        let afterB2 = try row()
        result["failedBeforeOpNotClaimed"] = a2 != nil && afterB2?.op == a2?.op
        // 2. 兩次都成功提交（A、B 不同工作）之後才送 A 的完成 → 不認 B；B 的完成照常認領
        try rebuild(job: 10, started: "2026-12-02T10:01:00Z", fail: false)
        try rebuild(job: 11, started: "2026-12-02T10:02:00Z", fail: false)
        let b = try row()
        ForkVoiceRebuild.complete(app, m, receipt: .init(id: 10, started: "2026-12-02T10:01:00Z"))
        let afterOld = try row()
        result["olderCallbackAfterTwoCommits"] = b?.job == 11 && afterOld?.op == b?.op
        ForkVoiceRebuild.complete(app, m, receipt: .init(id: 11, started: "2026-12-02T10:02:00Z"))
        let afterOwn = try row()
        result["ownCallbackClaims"] = afterOwn == nil
        // 3. 同一個 job id、同一秒，兩次都提交：只有最新那一代（第二次）的完成認得到，而且只認一次
        try rebuild(job: 12, started: same, fail: false)
        try rebuild(job: 12, started: same, fail: false)
        let latest = try row()
        ForkVoiceRebuild.complete(app, m, receipt: .init(id: 12, started: same))
        let claimedOnce = try row() == nil
        try app.pool.write { db in
            try db.execute(sql: "INSERT INTO ma_voice_rebuild (meeting_id, op_id, kind, fingerprint, tag_learn_json, job_id, job_started, created_at) VALUES (?, ?, 'rediarize', '', '[]', 12, ?, 'x')",
                           arguments: [m, latest?.op, same])
        }
        ForkVoiceRebuild.complete(app, m, receipt: .init(id: 12, started: same))   // 同一代再送一次（例如外部寫回同一列）：不再認領
        let afterAgain = try row()
        result["sameAttemptClaimedOnce"] = latest != nil && claimedOnce && afterAgain != nil
        return result
    }

    private final class Errors: @unchecked Sendable {
        private let lock = NSLock()
        private var list: [Error] = []
        func add(_ e: Error) { lock.withLock { list.append(e) } }
        var first: Error? { lock.withLock { list.first } }
    }
}
#endif
