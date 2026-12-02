import Foundation
import GRDB

/// F16 重建說話者（重新轉錄、重新辨識）時保存「不學」（fork design §F16.3）：名字、旗標、標記套名、重用編號的舊樣本
/// 都在上游的重建交易裡做完；只有「學標記的聲音」留到交易之後，用這次工作的 jobs.id 當回執、op_id 同代才消耗
enum ForkVoiceRebuild {
    // MARK: 同步呼叫的作用域（lock 保護；只活在同一個同步區段）

    private static let lock = NSLock()
    /// 暫存的鍵：哪一個資料庫（寫入連線或 AppDatabase 的識別）的哪一場；兩個 pool 同一個 meeting id 不混（REV-F16impl P2-1）
    struct Key: Hashable { var database: ObjectIdentifier; var meetingId: Int64 }
    /// 重新轉錄：上游 saveTranscript 交易裡 `named` 讀到的舊說話者、舊新對應。鍵是那一筆交易的寫入連線；
    /// 同一筆交易的 `rebuilt` 用完就清，交易提交或回滾時也一定清掉（不留給下一次）
    nonisolated(unsafe) private static var captured: [Key: (old: [SpeakerName], mapping: [Int: Int])] = [:]
    /// 重新辨識：`openInherit` 開啟的作用域（場、舊說話者指紋、記下的繼承）。鍵是 AppDatabase；`active` 是這一次呼叫開的那一個
    struct InheritScope {
        var fingerprint: String
        var candidates: [SpeakerName] = []
        var manual: [Int: Int] = [:]   // 新編號 → 手動句子另立時的舊編號（JobRunner.swift:584 的 o）
    }
    nonisolated(unsafe) private static var scopes: [Key: InheritScope] = [:]
    nonisolated(unsafe) private static var active: Key?

    /// 回執：這次工作的 jobs.id 加上開始時間（同一個 job id 重跑時開始時間不同，舊列認不到）；DEBUG 是每次唯一的負數
    struct Receipt: Equatable { var id: Int64; var started: String? }
    #if DEBUG
    /// DEBUG 的模擬入口沒有工作列：作用域內每次唯一的負數回執，鍵是寫入連線＋場
    nonisolated(unsafe) private static var debugReceipts: [Key: Int64] = [:]
    nonisolated(unsafe) private static var nextDebugToken: Int64 = -1
    #endif

    // MARK: 重新轉錄（上游 saveTranscript）

    /// `ForkRetranscribe.named` 呼叫：記下這筆交易的舊說話者和舊新對應（新編號 → 舊編號）
    static func capture(_ db: Database, _ meetingId: Int64, old: [SpeakerName], mapping: [Int: Int]) {
        let key = Key(database: ObjectIdentifier(db), meetingId: meetingId)
        lock.withLock { captured[key] = (old, mapping) }
        let clear: @Sendable (Database) -> Void = { _ in _ = lock.withLock { captured.removeValue(forKey: key) } }
        db.afterNextTransaction(onCommit: clear, onRollback: clear)
    }

    /// 上游 saveTranscript 插完新說話者之後的接點（`// MA-FORK(F16)`），同一筆交易
    static func rebuilt(_ db: Database, _ meetingId: Int64) throws {
        let (old, mapping) = lock.withLock { captured.removeValue(forKey: Key(database: ObjectIdentifier(db), meetingId: meetingId)) } ?? ([], [:])
        let tagFlags = flagsByName(old.filter { $0.nameSource == "tag" })
        let learnable = try applyTagsInRebuild(db, meetingId, oldFlags: flagsByName(old), tagFlags: tagFlags)
        // 重用編號上不對應的舊樣本：同一個舊編號沿用、旗標 1、樣本的人物等於新說話者的（不是 NULL）才留
        for s in try SpeakerName.filter(Column("meeting_id") == meetingId).fetchAll(db) {
            if mapping[s.idx] == s.idx, s.learnVoice, let person = s.personId {
                try db.execute(sql: "DELETE FROM voiceprints WHERE meeting_id = ? AND speaker_idx = ? AND person_id IS NOT ?",
                               arguments: [meetingId, s.idx, person])
            } else {
                try db.execute(sql: "DELETE FROM voiceprints WHERE meeting_id = ? AND speaker_idx = ?", arguments: [meetingId, s.idx])
            }
        }
        let op = try writeOp(db, meetingId, kind: "retranscribe", learnable: learnable)
        try db.execute(sql: "UPDATE ma_retranscribe_pending SET op_id = ? WHERE meeting_id = ?", arguments: [op, meetingId])
    }

    // MARK: 重新辨識（上游 reassignSpeakers、JobRunner.rediarize）

    /// JobRunner.swift:568 的接點：開啟這次的繼承作用域，回傳舊說話者（同上游 `db.speakers`）
    static func openInherit(_ app: AppDatabase, _ meetingId: Int64) throws -> [SpeakerName] {
        let old = try app.speakers(meetingId)
        let key = Key(database: ObjectIdentifier(app), meetingId: meetingId)
        lock.withLock {
            scopes[key] = InheritScope(fingerprint: ForkRetranscribe.fingerprint(old))
            active = key
        }
        return old
    }

    /// JobRunner.swift:631 的接點：上游 inheritNames 的具名舊說話者字典（原樣回傳）；作用域開著、指紋相符才記
    static func inheritCandidates(_ old: [SpeakerName]) -> [Int: SpeakerName] {
        let named = Dictionary(old.filter { $0.nameSource != "default" && $0.nameSource != "tag" }.map { ($0.idx, $0) }, uniquingKeysWith: { a, _ in a })
        if let meetingId = old.first?.meetingId {
            let fp = ForkRetranscribe.fingerprint(old)
            lock.withLock {   // 只記進這一次呼叫開的作用域（GoldenDump 直接呼叫 inheritNames 時沒有開，什麼都不記）
                if let key = active, key.meetingId == meetingId, scopes[key]?.fingerprint == fp { scopes[key]?.candidates = Array(named.values) }
            }
        }
        return named
    }

    /// JobRunner.swift:584 的接點：手動句子另立編號時記下舊編號；永遠回傳 true（放在 if 條件裡）
    static func noteInherit(_ speaker: SpeakerName, new: Int) -> Bool {
        lock.withLock { if let key = active, key.meetingId == speaker.meetingId { scopes[key]?.manual[new] = speaker.idx } }
        return true
    }

    struct Before {
        var flags: [Int: Bool] = [:]       // 新編號 → 沿用的旗標
        var oldFlags: [String: [Bool]] = [:]
        var tagFlags: [String: [Bool]] = [:]
    }

    /// 上游 reassignSpeakers 刪說話者之前的接點（`// MA-FORK(F16)`）
    static func before(_ app: AppDatabase, _ db: Database, _ meetingId: Int64,
                       inherited: [Int: (name: String, source: String, personId: Int64?)]) throws -> Before {
        let old = try SpeakerName.filter(Column("meeting_id") == meetingId).fetchAll(db)
        let key = Key(database: ObjectIdentifier(app), meetingId: meetingId)
        let scope = lock.withLock { () -> InheritScope? in
            if active == key { active = nil }
            return scopes.removeValue(forKey: key)
        }
        let valid = scope.flatMap { $0.fingerprint == ForkRetranscribe.fingerprint(old) ? $0 : nil }
        let byIdx = Dictionary(old.map { ($0.idx, $0) }, uniquingKeysWith: { a, _ in a })
        var result = Before(oldFlags: flagsByName(old), tagFlags: flagsByName(old.filter { $0.nameSource == "tag" }))
        for (new, item) in inherited {
            if let o = valid?.manual[new], let s = byIdx[o] {   // 手動另立：明確的舊編號
                result.flags[new] = s.learnVoice
                continue
            }
            let same = (valid?.candidates ?? []).filter { $0.name == item.name && $0.nameSource == item.source && $0.personId == item.personId }
                .compactMap { byIdx[$0.idx] }   // 旗標用 writer 裡當下的值（候選只是 inheritNames 那一刻的複本）
            if !same.isEmpty {   // 上游從那一位複製這三欄；好幾位完全相同 → 任一位是 0 就 0
                result.flags[new] = same.allSatisfy(\.learnVoice)
                continue
            }
            // 退路：同名＋同人物，再退同場同名
            let byPerson = old.filter { $0.name.lowercased() == item.name.lowercased() && $0.personId != nil && $0.personId == item.personId }
            let byName = old.filter { $0.name.lowercased() == item.name.lowercased() }
            let pool = byPerson.isEmpty ? byName : byPerson
            result.flags[new] = pool.allSatisfy(\.learnVoice)
        }
        return result
    }

    /// 上游 reassignSpeakers 插完新說話者之後的接點（`// MA-FORK(F16)`）
    static func after(_ db: Database, _ meetingId: Int64, _ before: Before) throws {
        for (idx, flag) in before.flags {
            try db.execute(sql: "UPDATE speakers SET learn_voice = ? WHERE meeting_id = ? AND idx = ?", arguments: [flag, meetingId, idx])
        }
        let learnable = try applyTagsInRebuild(db, meetingId, oldFlags: before.oldFlags, tagFlags: before.tagFlags)
        // 重新辨識讓舊的重新轉錄 pending 失效（即使指紋相同）
        try db.execute(sql: "DELETE FROM ma_retranscribe_pending WHERE meeting_id = ?", arguments: [meetingId])
        _ = try writeOp(db, meetingId, kind: "rediarize", learnable: learnable)
    }

    // MARK: 標記套名（原本的 applySpeakerTags，搬進重建交易；正式、DEBUG 共用）

    /// 名字（Swift lowercased）→ 舊說話者的旗標
    static func flagsByName(_ rows: [SpeakerName]) -> [String: [Bool]] {
        rows.reduce(into: [:]) { $0[$1.name.lowercased(), default: []].append($1.learnVoice) }
    }

    /// 還是預設名稱的說話者照標記改名；同一個標記名字的舊說話者有任何一位不學 → 不學。回傳套上而且旗標 1 的
    @discardableResult
    static func applyTagsInRebuild(_ db: Database, _ meetingId: Int64, oldFlags: [String: [Bool]], tagFlags: [String: [Bool]]) throws -> [(idx: Int, name: String)] {
        let tags = try SpeakerTag.filter(Column("meeting_id") == meetingId).order(Column("id")).fetchAll(db)
        guard !tags.isEmpty else { return [] }
        let segments = try Segment.filter(Column("meeting_id") == meetingId && Column("kind") == "final").fetchAll(db)
        let candidates = try Int.fetchAll(db, sql: "SELECT idx FROM speakers WHERE meeting_id = ? AND name_source = 'default'", arguments: [meetingId])
        let names = SpeakerTagging.names(for: tags.map(\.tag), in: segments, candidates: Set(candidates))
        var learnable: [(idx: Int, name: String)] = []
        for (idx, name) in names.sorted(by: { $0.key < $1.key }) {
            let key = name.lowercased()
            let flag = !((tagFlags[key] ?? []) + (oldFlags[key] ?? [])).contains(false)
            try db.execute(sql: "UPDATE speakers SET name = ?, name_source = 'tag', learn_voice = ? WHERE meeting_id = ? AND idx = ?",
                           arguments: [name, flag, meetingId, idx])
            if !flag { try db.execute(sql: "DELETE FROM voiceprints WHERE meeting_id = ? AND speaker_idx = ?", arguments: [meetingId, idx]) }
            if flag { learnable.append((idx, name)) }
        }
        return learnable
    }

    // MARK: 操作紀錄與回執

    /// 回執：這場正在執行、種類是 transcribe／rediarize 的工作（剛好一筆）；DEBUG 作用域的負數；其他是 NULL
    static func receipt(_ db: Database, _ meetingId: Int64) throws -> Receipt? {
        #if DEBUG
        if let debug = lock.withLock({ debugReceipts[Key(database: ObjectIdentifier(db), meetingId: meetingId)] }) { return Receipt(id: debug, started: nil) }
        #endif
        let rows = try Row.fetchAll(db, sql: """
            SELECT id, started_at FROM jobs WHERE meeting_id = ? AND status = 'running' AND kind IN ('transcribe', 'rediarize')
            """, arguments: [meetingId])
        return rows.count == 1 ? Receipt(id: rows[0]["id"], started: rows[0]["started_at"]) : nil
    }

    struct Candidate: Codable { var idx: Int; var name: String; var personId: Int64? }

    static func writeOp(_ db: Database, _ meetingId: Int64, kind: String, learnable: [(idx: Int, name: String)]) throws -> String {
        let op = UUID().uuidString
        let receipt = try receipt(db, meetingId)
        let personIds = Dictionary(try Row.fetchAll(db, sql: "SELECT idx, person_id FROM speakers WHERE meeting_id = ?", arguments: [meetingId])
            .map { ($0["idx"] as Int, $0["person_id"] as Int64?) }, uniquingKeysWith: { a, _ in a })
        let json = String(decoding: try JSONEncoder().encode(learnable.map { Candidate(idx: $0.idx, name: $0.name, personId: personIds[$0.idx] ?? nil) }), as: UTF8.self)
        try db.execute(sql: """
            INSERT OR REPLACE INTO ma_voice_rebuild (meeting_id, op_id, kind, fingerprint, tag_learn_json, job_id, job_started, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, arguments: [meetingId, op, kind, try ForkRetranscribe.fingerprint(db, meetingId), json, receipt?.id, receipt?.started, Clock.now()])
        return op
    }

    /// `learn(.tag(op:))` 第 2 步：同一代、同一個說話者狀態
    static func candidate(_ db: Database, meetingId: Int64, idx: Int, op: String, row: SpeakerName) throws -> Bool {
        guard let r = try Row.fetchOne(db, sql: "SELECT op_id, fingerprint, tag_learn_json FROM ma_voice_rebuild WHERE meeting_id = ?",
                                       arguments: [meetingId]),
              (r["op_id"] as String) == op, (r["fingerprint"] as String) == (try ForkRetranscribe.fingerprint(db, meetingId)),
              let list = try? JSONDecoder().decode([Candidate].self, from: Data((r["tag_learn_json"] as String).utf8)),
              let c = list.first(where: { $0.idx == idx }) else { return false }
        return row.name == c.name && row.nameSource == "tag" && row.learnVoice && row.personId == c.personId
    }

    /// 上游 afterTranscription 的接點（JobRunner.swift:511、595，帶 `job: job.id`）：交易之後學標記的聲音，再做 F12.15
    static func complete(_ app: AppDatabase, _ meetingId: Int64, receipt: Receipt?) {
        do {
            guard let receipt, let row = try app.pool.read({ db in
                try Row.fetchOne(db, sql: "SELECT op_id, job_id, job_started, tag_learn_json FROM ma_voice_rebuild WHERE meeting_id = ?", arguments: [meetingId])
            }), (row["job_id"] as Int64?) == receipt.id, (row["job_started"] as String?) == receipt.started else { return }   // 沒有回執或對不上：不認領別次
            let op: String = row["op_id"]
            if AppSettings.voiceprints, let list = try? JSONDecoder().decode([Candidate].self, from: Data((row["tag_learn_json"] as String).utf8)) {
                for c in list {
                    do { try ForkVoiceLearn.learn(app, meetingId, idx: c.idx, name: c.name, source: "tag", reason: .tag(op: op)) }
                    catch { log.error("tag voice learn failed: \(error.logSummary, privacy: .public)") }
                }
            }
            try app.pool.write { db in try db.execute(sql: "DELETE FROM ma_voice_rebuild WHERE meeting_id = ? AND op_id = ?", arguments: [meetingId, op]) }
            try ForkRetranscribe.after(app, meetingId, op: op)
        } catch {
            log.error("rebuild completion failed: \(error.logSummary, privacy: .public)")
        }
    }

    /// 啟動時（ForkStartup，排在 retryAll 之前）：留下來的標記學習佇列一律不學、清掉
    static func resume(_ app: AppDatabase) {
        do {
            let n = try app.pool.write { db -> Int in
                try db.execute(sql: "DELETE FROM ma_voice_rebuild")
                return db.changesCount
            }
            if n > 0 { log.info("rebuild queues dropped at launch: \(n)") }
        } catch {
            log.error("rebuild resume failed: \(error.logSummary, privacy: .public)")
        }
    }

    #if DEBUG
    /// `malearn pools`：兩個資料庫同一個 meeting id 時，暫存、作用域、DEBUG 回執不互相讀到（REV-F16impl P2-1 的回歸）
    static func debugPoolsCheck(_ a: AppDatabase, _ b: AppDatabase) throws -> [String: Bool] {
        var result: [String: Bool] = [:]
        let old = [SpeakerName(meetingId: 1, idx: 1, name: "Amy")]
        try a.pool.write { dbA in
            capture(dbA, 1, old: old, mapping: [1: 1])
            try b.pool.write { dbB in
                result["capturedIsolated"] = lock.withLock { captured[Key(database: ObjectIdentifier(dbB), meetingId: 1)] } == nil
            }
            result["capturedOwn"] = lock.withLock { captured[Key(database: ObjectIdentifier(dbA), meetingId: 1)] } != nil
        }
        result["capturedClearedOnCommit"] = try a.pool.write { dbA in lock.withLock { captured[Key(database: ObjectIdentifier(dbA), meetingId: 1)] } == nil }
        _ = try openInherit(a, 1)
        let other = try b.pool.write { dbB in try before(b, dbB, 1, inherited: [:]) }
        result["scopeIsolated"] = other.flags.isEmpty && lock.withLock { scopes[Key(database: ObjectIdentifier(a), meetingId: 1)] } != nil
        _ = try a.pool.write { dbA in try before(a, dbA, 1, inherited: [:]) }
        result["scopeConsumedByOwner"] = lock.withLock { scopes[Key(database: ObjectIdentifier(a), meetingId: 1)] } == nil
        try withDebugReceipt(a, 1) { r in
            result["debugReceiptIsolated"] = try b.pool.write { dbB in try receipt(dbB, 1) } == nil
            result["debugReceiptOwn"] = try a.pool.write { dbA in try receipt(dbA, 1) } == r
        }
        let first = try withDebugReceipt(a, 1) { $0 }, second = try withDebugReceipt(a, 1) { $0 }
        result["debugReceiptUnique"] = first != second
        return result
    }

    /// 每次呼叫給一個新的負數回執（同一個 token 不會給兩次，前一次留下的列認不到）；鍵是這個資料庫的寫入連線＋場
    static func withDebugReceipt<T>(_ app: AppDatabase, _ meetingId: Int64, _ body: (Receipt) throws -> T) throws -> T {
        let writer = try app.pool.writeWithoutTransaction { ObjectIdentifier($0) }
        let key = Key(database: writer, meetingId: meetingId)
        let token = lock.withLock { () -> Int64 in
            nextDebugToken -= 1
            debugReceipts[key] = nextDebugToken
            return nextDebugToken
        }
        defer { lock.withLock { _ = debugReceipts.removeValue(forKey: key) } }
        return try body(Receipt(id: token, started: nil))
    }
    #endif
}
