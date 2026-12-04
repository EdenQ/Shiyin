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
    /// 重新辨識：`openInherit` 開啟的作用域（場、舊說話者指紋、這次工作的回執、記下的繼承）。鍵是 AppDatabase＋場；
    /// 記錄只寫進「這個執行緒上這一次 openInherit 開的那一個」（世代相同），不看全域的「目前作用域」（REV2-F16impl P2-1）
    struct InheritScope {
        var generation: UUID
        var fingerprint: String
        var receipt: Receipt?
        var candidates: [SpeakerName] = []
        var manual: [Int: Int] = [:]   // 新編號 → 手動句子另立時的舊編號（JobRunner.swift:584 的 o）
    }
    nonisolated(unsafe) private static var scopes: [Key: InheritScope] = [:]
    /// 這個執行緒持有的作用域（鍵＋世代）。上游從 openInherit 到 inheritNames、手動另立是同一段同步程式（中間沒有 await），
    /// 一定在同一個執行緒；別的執行緒（另一個 pool 的工作、GoldenDump）拿不到
    private final class Held: NSObject {
        let key: Key, generation: UUID
        init(_ key: Key, _ generation: UUID) { self.key = key; self.generation = generation }
    }
    private static let heldKey = "ma.f16.inheritScope"
    private static var held: Held? {
        get { Thread.current.threadDictionary[heldKey] as? Held }
        set { Thread.current.threadDictionary[heldKey] = newValue }
    }
    /// 嘗試代號（fork design §F16.3，REV3-F16impl P2、REV4-F16impl P2-1）：每一次重建一開始（writer 交易的最前面：`capture`、
    /// `before`；沒有 capture 的首次轉錄在 `rebuilt`）配發一個程序內唯一的 UUID，同時交給 writer（`attempts`，寫操作紀錄時綁上）
    /// 和這一次的呼叫端：放進呼叫端執行緒的**排隊**（GRDB 的同步 write 在呼叫端的執行緒上跑區塊，存檔到回呼之間沒有 await），
    /// 帶著開始時讀到的回執。回呼照自己的回執從排隊取**最早**那一個（同一個 job id、同一秒的兩次，照開始的先後各拿各的），
    /// 認領時要跟提交的那一筆相同。拿不到代號時一律不認領（標記不學，F12.15 交給啟動時的復原）
    nonisolated(unsafe) private static var attempts: [Key: UUID] = [:]
    /// 提交後、還沒認領的（寫入連線＋場 → 操作代號、嘗試代號）；下一次重建開始、回滾都清掉；重開 app 就沒有
    nonisolated(unsafe) private static var committed: [Key: (op: String, attempt: UUID)] = [:]
    /// 呼叫端執行緒上的排隊：每一次開始的（鍵、回執、代號），照開始的順序
    private final class AttemptQueue: NSObject, @unchecked Sendable {
        struct Item { var key: Key; var receipt: Receipt?; var id: UUID }
        private let lock = NSLock()
        private var items: [Item] = []
        func push(_ item: Item) {
            lock.withLock {
                items.append(item)
                if items.count > 32 { items.removeFirst(items.count - 32) }   // 沒有回呼的（匯入、GoldenDump）不無限累積
            }
        }
        func remove(_ id: UUID) { lock.withLock { items.removeAll { $0.id == id } } }
        /// 同一個鍵、同一個回執裡最早的那一個；同一個鍵排在它前面的（沒有回呼的別次）一起丟掉
        func take(_ key: Key, _ receipt: Receipt?) -> UUID? {
            lock.withLock {
                guard let i = items.firstIndex(where: { $0.key == key && $0.receipt == receipt }) else { return nil }
                let id = items[i].id
                items = items.enumerated().filter { $0.offset > i || $0.element.key != key }.map(\.element)
                return id
            }
        }
        var last: UUID? { lock.withLock { items.last?.id } }
    }
    private static let attemptKey = "ma.f16.attempts"
    private static var attemptQueue: AttemptQueue {
        if let q = Thread.current.threadDictionary[attemptKey] as? AttemptQueue { return q }
        let q = AttemptQueue()
        Thread.current.threadDictionary[attemptKey] = q
        return q
    }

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
        beginAttempt(db, meetingId)
        let clear: @Sendable (Database) -> Void = { _ in _ = lock.withLock { captured.removeValue(forKey: key) } }
        db.afterNextTransaction(onCommit: clear, onRollback: clear)
    }

    /// 上游 saveTranscript 插完新說話者之後的接點（`// MA-FORK(F16)`），同一筆交易
    static func rebuilt(_ db: Database, _ meetingId: Int64) throws {
        let taken = lock.withLock { captured.removeValue(forKey: Key(database: ObjectIdentifier(db), meetingId: meetingId)) }
        if taken == nil { beginAttempt(db, meetingId) }   // 沒有舊說話者（首次轉錄、匯入）不會經過 capture：這一次的代號在這裡配發（REV4-F16impl P2-2）
        let (old, mapping) = taken ?? ([], [:])
        let tagFlags = flagsByName(old.filter { $0.nameSource == "tag" })
        let learnable = try applyTagsInRebuild(db, meetingId, oldFlags: flagsByName(old), tagFlags: tagFlags)
        try keepDeclinedAfterRetranscribe(db, meetingId, old: old, mapping: mapping)   // KEEP0：沒對應到、像不學那一位的聲音 → 0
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
        dropHeld()   // 這個執行緒前一次開了、中途出錯沒走到 before：先清掉
        let old = try app.speakers(meetingId)
        let currentReceipt: Receipt? = try app.pool.read { db -> Receipt? in try Self.receipt(db, meetingId) }
        let key = Key(database: ObjectIdentifier(app), meetingId: meetingId), generation = UUID()
        lock.withLock { scopes[key] = InheritScope(generation: generation, fingerprint: ForkRetranscribe.fingerprint(old), receipt: currentReceipt) }
        held = Held(key, generation)
        return old
    }

    /// 清掉這個執行緒持有、還沒被 before 取走的作用域
    static func dropHeld() {
        guard let h = held else { return }
        held = nil
        lock.withLock { if scopes[h.key]?.generation == h.generation { scopes.removeValue(forKey: h.key) } }
    }

    /// 只改這個執行緒持有的那一個作用域（同一場、同一世代）；沒有就什麼都不做
    private static func record(_ meetingId: Int64, _ body: (inout InheritScope) -> Void) {
        guard let h = held, h.key.meetingId == meetingId else { return }
        lock.withLock {
            guard var scope = scopes[h.key], scope.generation == h.generation else { return }
            body(&scope)
            scopes[h.key] = scope
        }
    }

    /// JobRunner.swift:631 的接點：上游 inheritNames 的具名舊說話者字典（原樣回傳）；這個執行緒的作用域開著、指紋相符才記
    static func inheritCandidates(_ old: [SpeakerName]) -> [Int: SpeakerName] {
        let named = Dictionary(old.filter { $0.nameSource != "default" && $0.nameSource != "tag" }.map { ($0.idx, $0) }, uniquingKeysWith: { a, _ in a })
        if let meetingId = old.first?.meetingId {
            let fp = ForkRetranscribe.fingerprint(old)
            record(meetingId) { if $0.fingerprint == fp { $0.candidates = Array(named.values) } }   // GoldenDump 直接呼叫時沒有作用域，不記
        }
        return named
    }

    /// JobRunner.swift:584 的接點：手動句子另立編號時記下舊編號；永遠回傳 true（放在 if 條件裡）
    static func noteInherit(_ speaker: SpeakerName, new: Int) -> Bool {
        record(speaker.meetingId) { $0.manual[new] = speaker.idx }
        return true
    }

    struct Before {
        var flags: [Int: Bool] = [:]       // 新編號 → 沿用的旗標
        var oldFlags: [String: [Bool]] = [:]
        var tagFlags: [String: [Bool]] = [:]
        /// KEEP0：上游更新段落之前的句子（id → 秒數、舊說話者）和旗標 0 的舊編號
        var oldSegments: [Int64: (seconds: Double, speaker: Int?)] = [:]
        var declined: Set<Int> = []
    }

    /// 上游 reassignSpeakers 刪說話者之前的接點（`// MA-FORK(F16)`）
    static func before(_ app: AppDatabase, _ db: Database, _ meetingId: Int64,
                       inherited: [Int: (name: String, source: String, personId: Int64?)]) throws -> Before {
        let old = try SpeakerName.filter(Column("meeting_id") == meetingId).fetchAll(db)
        let key = Key(database: ObjectIdentifier(app), meetingId: meetingId)
        beginAttempt(db, meetingId)
        let scope = lock.withLock { scopes.removeValue(forKey: key) }
        if held?.key == key { held = nil }
        // 指紋相同、而且是同一次工作開的（工作失敗後留下的作用域，下一次的回執不同，認不到）
        let current = try receipt(db, meetingId)
        let valid = scope.flatMap { $0.fingerprint == ForkRetranscribe.fingerprint(old) && $0.receipt == current ? $0 : nil }
        let byIdx = Dictionary(old.map { ($0.idx, $0) }, uniquingKeysWith: { a, _ in a })
        var result = Before(oldFlags: flagsByName(old), tagFlags: flagsByName(old.filter { $0.nameSource == "tag" }))
        result.declined = Set(old.filter { !$0.learnVoice }.map(\.idx))
        for row in try Row.fetchAll(db, sql: "SELECT id, start, \"end\", speaker FROM segments WHERE meeting_id = ? AND kind = 'final'", arguments: [meetingId]) {
            let start: Double = row["start"], end: Double = row["end"]
            result.oldSegments[row["id"]] = (max(0, end - start), row["speaker"])
        }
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
        try keepDeclinedAfterRediarize(db, meetingId, before)   // KEEP0：名字沒沿用、過半時間來自不學的 → 0
        // 重新辨識讓舊的重新轉錄 pending 失效（即使指紋相同）
        try db.execute(sql: "DELETE FROM ma_retranscribe_pending WHERE meeting_id = ?", arguments: [meetingId])
        _ = try writeOp(db, meetingId, kind: "rediarize", learnable: learnable)
    }

    // MARK: 名字沒沿用時保守保留「不學」（KEEP0，fork design §F16.3、DF21）

    /// 新說話者的「不學時間」要嚴格過半、而且至少這麼多秒（＝上游存聲紋的最短說話時間）
    static let keepMinimumSeconds: Double = AppDatabase.voiceprintMinimumSeconds

    /// 重新辨識：shares 是 新編號 → [舊編號（nil：那句沒有舊說話者）: 秒數]；candidates 是還是預設名稱的新編號。
    /// 回傳要記成 0 的新編號（不學的舊說話者的時間合計 / 總時間 > 0.5，而且合計 ≥ 8 秒）
    static func keepDeclinedByTime(_ shares: [Int: [Int?: Double]], declined: Set<Int>, candidates: Set<Int>) -> Set<Int> {
        var result = Set<Int>()
        for (new, byOld) in shares where candidates.contains(new) {
            let total: Double = byOld.values.reduce(0, +)
            let zero: Double = byOld.reduce(0) { sum, item in
                guard let old = item.key, declined.contains(old) else { return sum }
                return sum + item.value
            }
            if total > 0, zero / total > 0.5, zero >= keepMinimumSeconds { result.insert(new) }
        }
        return result
    }

    struct VoiceItem { var idx: Int; var vector: [Float]; var seconds: Double; var learn: Bool }

    /// 重新轉錄：沒被聲音對應到、還是預設名稱、說話夠長的新說話者，最像的有效舊說話者是不學的、而且 ≥ 0.80（同一個聲音）→ 0
    static func keepDeclinedByVoice(new: [VoiceItem], old: [VoiceItem], candidates: Set<Int>) -> Set<Int> {
        let olds = old.filter { $0.seconds >= keepMinimumSeconds && usable($0.vector) }
        var result = Set<Int>()
        for n in new where candidates.contains(n.idx) && n.seconds >= keepMinimumSeconds && usable(n.vector) {
            let scored: [(item: VoiceItem, score: Double)] = olds.compactMap { o -> (item: VoiceItem, score: Double)? in
                o.vector.count == n.vector.count ? (o, cosine(o.vector, n.vector)) : nil
            }
            guard let top = scored.map(\.score).max() else { continue }
            // 同分時只要有不學的就算最像的是不學（保守，跟舊說話者的讀取順序無關；fork design §F16.3、REV-KEEP0 P3-1）
            let declinedAtTop = scored.contains { !$0.item.learn && $0.score == top }
            if declinedAtTop && top >= ForkRetranscribe.voiceThreshold { result.insert(n.idx) }
        }
        return result
    }

    private static func usable(_ v: [Float]) -> Bool { !v.isEmpty && v.allSatisfy(\.isFinite) && v.contains { $0 != 0 } }

    private static func cosine(_ a: [Float], _ b: [Float]) -> Double {
        var dot: Double = 0, na: Double = 0, nb: Double = 0
        for i in a.indices {
            dot += Double(a[i]) * Double(b[i]); na += Double(a[i]) * Double(a[i]); nb += Double(b[i]) * Double(b[i])
        }
        return na > 0 && nb > 0 ? dot / (na.squareRoot() * nb.squareRoot()) : 0
    }

    private static func floats(_ data: Data) -> [Float] { data.withUnsafeBytes { Array($0.bindMemory(to: Float.self)) } }

    /// 預設名稱的新說話者（標記套名之後）
    private static func defaultNamed(_ db: Database, _ meetingId: Int64) throws -> Set<Int> {
        Set(try Int.fetchAll(db, sql: "SELECT idx FROM speakers WHERE meeting_id = ? AND name_source = 'default' AND learn_voice = 1", arguments: [meetingId]))
    }

    private static func markDeclined(_ db: Database, _ meetingId: Int64, _ idxs: Set<Int>) throws {
        for idx in idxs.sorted() {
            try db.execute(sql: "UPDATE speakers SET learn_voice = 0 WHERE meeting_id = ? AND idx = ?", arguments: [meetingId, idx])
            try db.execute(sql: "DELETE FROM voiceprints WHERE meeting_id = ? AND speaker_idx = ?", arguments: [meetingId, idx])   // 不變量
        }
        if !idxs.isEmpty { log.info("rebuild kept decline for \(idxs.count) unnamed speakers in meeting \(meetingId)") }
    }

    /// `after` 套完標記之後：同一批句子，舊說話者 → 新說話者的時間
    static func keepDeclinedAfterRediarize(_ db: Database, _ meetingId: Int64, _ before: Before) throws {
        guard !before.declined.isEmpty else { return }
        var shares: [Int: [Int?: Double]] = [:]
        for row in try Row.fetchAll(db, sql: "SELECT id, speaker FROM segments WHERE meeting_id = ? AND kind = 'final'", arguments: [meetingId]) {
            guard let new = row["speaker"] as Int?, let old = before.oldSegments[row["id"] as Int64] else { continue }
            shares[new, default: [:]][old.speaker, default: 0] += old.seconds
        }
        let candidates = try defaultNamed(db, meetingId).subtracting(before.flags.keys)
        try markDeclined(db, meetingId, keepDeclinedByTime(shares, declined: before.declined, candidates: candidates))
    }

    /// `rebuilt` 套完標記之後：沒被聲音對應到的新說話者跟舊說話者比聲音
    static func keepDeclinedAfterRetranscribe(_ db: Database, _ meetingId: Int64, old: [SpeakerName], mapping: [Int: Int]) throws {
        guard old.contains(where: { !$0.learnVoice }) else { return }
        let olds: [VoiceItem] = old.compactMap { s -> VoiceItem? in
            s.embedding.map { VoiceItem(idx: s.idx, vector: floats($0), seconds: s.speechSeconds, learn: s.learnVoice) }
        }
        let rows = try SpeakerName.filter(Column("meeting_id") == meetingId).fetchAll(db)
        let news: [VoiceItem] = rows.compactMap { s -> VoiceItem? in
            s.embedding.map { VoiceItem(idx: s.idx, vector: floats($0), seconds: s.speechSeconds, learn: s.learnVoice) }
        }
        let candidates = try defaultNamed(db, meetingId).subtracting(mapping.keys)
        try markDeclined(db, meetingId, keepDeclinedByVoice(new: news, old: olds, candidates: candidates))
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
        let jobReceipt: Receipt? = try Self.receipt(db, meetingId)
        let personIds = Dictionary(try Row.fetchAll(db, sql: "SELECT idx, person_id FROM speakers WHERE meeting_id = ?", arguments: [meetingId])
            .map { ($0["idx"] as Int, $0["person_id"] as Int64?) }, uniquingKeysWith: { a, _ in a })
        let json = String(decoding: try JSONEncoder().encode(learnable.map { Candidate(idx: $0.idx, name: $0.name, personId: personIds[$0.idx] ?? nil) }), as: UTF8.self)
        try db.execute(sql: """
            INSERT OR REPLACE INTO ma_voice_rebuild (meeting_id, op_id, kind, fingerprint, tag_learn_json, job_id, job_started, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, arguments: [meetingId, op, kind, try ForkRetranscribe.fingerprint(db, meetingId), json, jobReceipt?.id, jobReceipt?.started, Clock.now()])
        let key = Key(database: ObjectIdentifier(db), meetingId: meetingId)
        let attempt = lock.withLock { attempts.removeValue(forKey: key) }   // 這一次開始時配發的；沒有開始過就是 nil，永遠認領不到
        db.afterNextTransaction(onCommit: { _ in lock.withLock { if let attempt { committed[key] = (op, attempt) } } },
                                onRollback: { _ in _ = lock.withLock { committed.removeValue(forKey: key) } })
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
    /// `attempt`：DEBUG 明確帶某一次的嘗試代號；正式呼叫不帶，用這個執行緒上這一次重建交給它的代號
    static func complete(_ app: AppDatabase, _ meetingId: Int64, receipt: Receipt?, attempt explicit: UUID? = nil) {
        do {
            let writer = app.pool.writeWithoutTransaction { ObjectIdentifier($0) }
            let key = Key(database: writer, meetingId: meetingId)
            let presented: UUID?
            if let explicit { attemptQueue.remove(explicit); presented = explicit } else { presented = attemptQueue.take(key, receipt) }
            guard let receipt, let row = try app.pool.read({ db in
                try Row.fetchOne(db, sql: "SELECT op_id, job_id, job_started, tag_learn_json FROM ma_voice_rebuild WHERE meeting_id = ?", arguments: [meetingId])
            }), (row["job_id"] as Int64?) == receipt.id, (row["job_started"] as String?) == receipt.started else { return }   // 沒有回執或對不上：不認領別次
            let op: String = row["op_id"]
            // 這個程序剛提交、還沒認領的那一代，而且是這一次呼叫端自己的嘗試才認（同一個 job id 同一秒的另一次、回滾過的都認不到）
            let attempt = lock.withLock { () -> Bool in
                let k = Key(database: writer, meetingId: meetingId)
                guard let presented, let c = committed[k], c.op == op, c.attempt == presented else { return false }
                committed.removeValue(forKey: k)
                return true
            }
            guard attempt else { return }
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

    /// 重建交易一開始：配發這一次的嘗試代號，交給 writer 和呼叫端執行緒的排隊；之前提交、還沒認領的不再能認領（即使這一次之後回滾）。
    /// 這筆交易回滾時，代號從兩邊都拿掉（REV4-F16impl P2-2）
    static func beginAttempt(_ db: Database, _ meetingId: Int64) {
        let key = Key(database: ObjectIdentifier(db), meetingId: meetingId), id = UUID()
        let started = try? receipt(db, meetingId)
        lock.withLock {
            committed.removeValue(forKey: key)
            attempts[key] = id
        }
        let queue = attemptQueue
        queue.push(.init(key: key, receipt: started ?? nil, id: id))
        db.afterNextTransaction(onCommit: { _ in }, onRollback: { _ in
            queue.remove(id)
            lock.withLock { if attempts[key] == id { attempts.removeValue(forKey: key) } }
        })
    }

    #if DEBUG
    /// DEBUG 的 report：這個執行緒上最後開始的那一次的嘗試代號（不拿掉）
    static func peekAttempt() -> String? { attemptQueue.last?.uuidString }
    #endif

    /// 啟動時（ForkStartup，排在 retryAll 之前）：留下來的標記學習佇列一律不學、清掉
    static func resume(_ app: AppDatabase) {
        do {
            let n = try app.pool.write { db -> Int in
                #if DEBUG
                // 啟動參數 -maDebugFailResume YES：清舊列失敗（fork design §F16.9 案例 4「啟動」）
                if UserDefaults.standard.bool(forKey: "maDebugFailResume") { throw DatabaseError(message: "debug: resume failed") }
                #endif
                try db.execute(sql: "DELETE FROM ma_voice_rebuild")
                return db.changesCount
            }
            if n > 0 { log.info("rebuild queues dropped at launch: \(n)") }
        } catch {
            log.error("rebuild resume failed: \(error.logSummary, privacy: .public)")
        }
    }

    #if DEBUG
    /// `malearn pools`：兩個資料庫同一個 meeting id 時，重新轉錄的暫存、DEBUG 回執不互相讀到（REV-F16impl P2-1 的回歸；
    /// 重新辨識的作用域在 ForkVoiceScopeCheck）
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
        try withDebugReceipt(a, 1) { r in
            result["debugReceiptIsolated"] = try b.pool.write { dbB in try receipt(dbB, 1) } == nil
            result["debugReceiptOwn"] = try a.pool.write { dbA in try receipt(dbA, 1) } == r
        }
        let first = try withDebugReceipt(a, 1) { $0 }, second = try withDebugReceipt(a, 1) { $0 }
        result["debugReceiptUnique"] = first != second
        return result
    }

    /// 每次呼叫給一個新的負數回執（同一個 token 不會給兩次，前一次留下的列認不到）；鍵是這個資料庫的寫入連線＋場
    /// `fixed`：用指定的回執（模擬同一個 job id、同一秒重跑），只有測試用
    static func withDebugReceipt<T>(_ app: AppDatabase, _ meetingId: Int64, fixed: Int64? = nil, _ body: (Receipt) throws -> T) throws -> T {
        let writer = app.pool.writeWithoutTransaction { ObjectIdentifier($0) }
        let key = Key(database: writer, meetingId: meetingId)
        let token = lock.withLock { () -> Int64 in
            let token: Int64
            if let fixed { token = fixed } else { nextDebugToken -= 1; token = nextDebugToken }
            debugReceipts[key] = token
            return token
        }
        defer { lock.withLock { _ = debugReceipts.removeValue(forKey: key) } }
        return try body(Receipt(id: token, started: nil))
    }
    #endif
}
