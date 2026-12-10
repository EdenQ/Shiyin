import Foundation
import GRDB

/// F16 聲紋學習照使用者的選擇（fork design §F16、DF20）：每一次會寫聲紋的操作帶一個原因，
/// 在那筆寫入交易的最前面用資料庫當下的值決定人物連結、刪舊樣本、旗標、能不能新增樣本
enum ForkVoiceLearn {
    /// F12.15「重新轉錄前的名字」建議的核對票（§F16.1）：改名寫入之前發，學習的交易裡比
    struct Ticket: Equatable {
        var sid: String
        /// 說話者的聲音雜湊；沒有聲音時是整場指紋（前面加「fp:」）
        var voiceKey: String
        var name: String
        /// 本次改名之後預期的 name_source（上游 db.renameSpeaker 對一般名字寫 manual）
        var expectSource: String
        /// 發票時資料庫現行的建議原因（「重新轉錄前的名字」）：學習交易裡建議欄要還是這一筆（上游在學習之後才清建議欄）
        var suggestionReason: String
    }

    /// F12.15 存檔後重學的核對（§F16.3）
    struct Expect: Equatable {
        var op: String?
        var name: String
        var source: String
        var personId: Int64?
        var voiceHash: String?
    }

    /// 這一次寫聲紋的原因（§F16.1）
    #if DEBUG
    /// `malearn failsource`：下一次寫來源紀錄時失敗（整筆學習交易要回滾；fork design §F16.9 案例 9）
    static let debugFailSource = LockedValue(false)
    /// `malearn legacyreopen on|off`：失效對照用，回到 DF22 之前的規則（套用建議、待確認回答、沒有勾選框的「仍要存」會把 0 打開）
    static let debugLegacyReopen = LockedValue(false)
    #endif

    enum Reason: Equatable {
        case explicitOn, explicitOff, reviewAnswer
        case suggestion(Ticket?)          // nil：一般的 AI／聲紋建議
        case suggestionDeclined, suggestionStale
        case keepShown, keepCurrent
        case tag(op: String)
        case merge, rebuildInherit
        case retranscribeRetry(Expect)

        /// 明確的拒絕（記拒絕紀錄）
        var rejects: Bool { self == .explicitOff || self == .suggestionDeclined }
        /// 明確打開或回答名字：寫入後的旗標是 1 才清拒絕紀錄（只有 explicitOn 會把 0 改成 1，DF22）
        var opens: Bool {
            switch self {
            case .explicitOn, .reviewAnswer: return true
            case .suggestion: return true
            default: return false
            }
        }
    }

    enum Result: Equatable { case done(inserted: Int64?), noSpeaker, skipped }

    struct Disabled: LocalizedError {
        var errorDescription: String? { String(localized: "記住說話者的聲音已關閉") }
    }

    // MARK: 這一次呼叫的原因（同步呼叫的作用域）

    struct Key: Hashable { var meetingId: Int64; var idx: Int }
    static let lock = NSLock()
    nonisolated(unsafe) private static var context: [Key: (reason: Reason, warned: Bool)] = [:]

    /// `holds()` 設定這次改名的原因（進來時先清掉上一個；只活在同一個同步呼叫裡）
    static func setReason(_ meetingId: Int64, _ idx: Int, _ reason: Reason?, warned: Bool = false) {
        let key = Key(meetingId: meetingId, idx: idx)
        lock.withLock { if let reason { context[key] = (reason, warned) } else { context.removeValue(forKey: key) } }
    }

    /// 上游 `AppModel.renameSpeaker` 學習那一行（`// MA-FORK(F16)`）：拿走這次的原因；沒有就是沒有勾選框的入口
    static func takeReason(_ meetingId: Int64, _ idx: Int) -> (reason: Reason, warned: Bool) {
        lock.withLock { context.removeValue(forKey: Key(meetingId: meetingId, idx: idx)) } ?? (.keepCurrent, false)
    }

    /// 上游 `AppModel.renameSpeaker` 學習那一行（`// MA-FORK(F16)`）
    static func renamed(_ app: AppDatabase, _ meetingId: Int64, idx: Int, name: String, source: String) throws {
        let taken = takeReason(meetingId, idx)
        try learn(app, meetingId, idx: idx, name: name, source: source, reason: taken.reason, warned: taken.warned)
    }

    /// 上游 `AppModel.mergeSpeaker` 的「用合併後的聲紋重新學」（`// MA-FORK(F16)`，第六次整併：上游的 `if`、`learnVoiceprint`、`}`
    /// 換成這一個呼叫）：全域聲紋開著、名字是使用者取的（manual、suggestion）或標記帶入的（tag，F2.9）才學，自動帶入的不學（design §21.4）
    static func learnAfterMerge(_ app: AppDatabase, _ meetingId: Int64, into: Int, name: String, source: String?) throws {
        guard AppSettings.voiceprints, source == "manual" || source == "suggestion" || source == "tag" else { return }
        try learn(app, meetingId, idx: into, name: name, source: source ?? "manual", reason: .merge)
    }

    // MARK: 學（§F16.2）

    /// 唯一的生產入口：一筆寫入交易。回傳有沒有新增樣本（實際插入的 id）
    @discardableResult
    static func learn(_ app: AppDatabase, _ meetingId: Int64, idx: Int, name: String, source: String, reason: Reason,
                      warned: Bool = false) throws -> Result {
        try app.pool.write { db in try learn(db, meetingId, idx: idx, name: name, source: source, reason: reason, warned: warned) }
    }

    static func learn(_ db: Database, _ meetingId: Int64, idx: Int, name: String, source: String, reason: Reason,
                      warned: Bool = false) throws -> Result {
        // 1. 讀這位
        guard let row = try SpeakerName.filter(Column("meeting_id") == meetingId && Column("idx") == idx).fetchOne(db) else {
            if case .retranscribeRetry = reason { throw ForkRetranscribe.Stale() }
            return .noSpeaker
        }
        // 2. 帶代號、核對票的原因先核對（什麼都還沒改）
        var reason = reason
        switch reason {
        case .retranscribeRetry(let e):
            guard try ForkRetranscribe.stillCurrent(db, meetingId: meetingId, idx: idx, op: e.op),
                  row.name == e.name, row.nameSource == e.source, row.personId == e.personId,
                  ForkRetranscribe.voiceHash(row.embedding) == e.voiceHash, row.learnVoice else { throw ForkRetranscribe.Stale() }
        case .tag(let op):
            guard try ForkVoiceRebuild.candidate(db, meetingId: meetingId, idx: idx, op: op, row: row) else { return .skipped }
        case .suggestion(let ticket?):
            if try !ticketHolds(db, meetingId: meetingId, row: row, ticket: ticket) { reason = .suggestionStale }
        default:
            break
        }
        let global = AppSettings.voiceprints
        // 3. 決定：旗標。只有改名視窗明確勾上能把 0 打開；套用建議、待確認回答只接受名字、照目前的旗標（DF22）
        var flag = row.learnVoice
        switch reason {
        case .explicitOn: flag = true
        case .explicitOff, .suggestionDeclined: flag = false
        default: break
        }
        #if DEBUG
        if debugLegacyReopen.value {
            switch reason {
            case .reviewAnswer, .suggestion: flag = true
            default: break
            }
        }
        #endif
        let mayInsert: Bool = {
            guard global, flag else { return false }
            switch reason {
            case .explicitOff, .suggestionDeclined, .suggestionStale: return false
            default: return true
            }
        }()
        // 4. 照決定：刪樣本 → 連人 → 寫旗標
        if AppDatabase.isDefaultSpeakerName(name) {
            try db.execute(sql: "DELETE FROM voiceprints WHERE meeting_id = ? AND speaker_idx = ?", arguments: [meetingId, idx])
            try db.execute(sql: "UPDATE speakers SET person_id = NULL WHERE meeting_id = ? AND idx = ?", arguments: [meetingId, idx])
            try AppDatabase.deleteOrphanPeople(db)
            try ForkRetranscribe.supersede(db, meetingId: meetingId, idx: idx)
            return .done(inserted: nil)
        }
        var personId = row.personId
        if global {
            try db.execute(sql: "DELETE FROM voiceprints WHERE meeting_id = ? AND speaker_idx = ?", arguments: [meetingId, idx])
            var person = try Person.filter(sql: "name = ? COLLATE NOCASE", arguments: [name]).fetchOne(db)
            if person == nil {
                var created = Person(name: name)
                try created.insert(db)
                person = created
            }
            personId = person?.id
        }
        try db.execute(sql: "UPDATE speakers SET person_id = ?, name_source = ?, learn_voice = ? WHERE meeting_id = ? AND idx = ?",
                       arguments: [personId, source, flag, meetingId, idx])
        if !flag {   // 不變量：0 的說話者那場沒有聲紋
            try db.execute(sql: "DELETE FROM voiceprints WHERE meeting_id = ? AND speaker_idx = ?", arguments: [meetingId, idx])
        }
        // 5. F12.15 pending 裡這位失效（重學自己除外）
        if case .retranscribeRetry = reason {} else { try ForkRetranscribe.supersede(db, meetingId: meetingId, idx: idx) }
        // 6. 拒絕紀錄：明確拒絕記、明確打開拿掉；沿用不動
        if reason.rejects { try noteRejection(db, meetingId: meetingId, idx: idx) } else if reason.opens && flag { try clearRejection(db, meetingId: meetingId, idx: idx) }
        // 7. 新增：F2.9 → 上游共用的 storeVoiceprint（8 秒、重複、30 份）→ 實際的 id → 同一筆交易記來源
        guard mayInsert, let personId else { return .done(inserted: nil) }
        if row.nameSource == "tag" || source == "tag", try Meeting.fetchOne(db, key: meetingId)?.mayHaveMergedSpeakers ?? false {
            return .done(inserted: nil)
        }
        guard let id = try store(db, meetingId: meetingId, idx: idx, personId: personId) else { return .done(inserted: nil) }
        #if DEBUG
        if debugFailSource.value { debugFailSource.value = false; throw DatabaseError(message: "debug: source write failed") }   // malearn failsource
        #endif
        try db.execute(sql: "INSERT INTO ma_voiceprint_source (voiceprint_id, source, warned, recorded_at) VALUES (?, ?, ?, ?)",
                       arguments: [id, label(reason, source: source), warned ? 1 : 0, Clock.now()])
        if reason == .merge { try ForkSpeakerUndo.noteMergeSample(db, meetingId: meetingId, idx: idx, voiceprintId: id) }
        return .done(inserted: id)
    }

    /// 上游 storeVoiceprint（經過接點 `forkStoreVoiceprint`），回傳實際插入的 id：AUTOINCREMENT 的 sqlite_sequence 前後比
    static func store(_ db: Database, meetingId: Int64, idx: Int, personId: Int64) throws -> Int64? {
        func seq() throws -> Int64 { try Int64.fetchOne(db, sql: "SELECT seq FROM sqlite_sequence WHERE name = 'voiceprints'") ?? 0 }
        let before = try seq()
        try AppDatabase.forkStoreVoiceprint(db, meetingId: meetingId, idx: idx, personId: personId)
        let after = try seq()
        guard after > before else { return nil }
        // 回查：那一列的場、編號、人物要相符
        guard try Bool.fetchOne(db, sql: """
            SELECT EXISTS (SELECT 1 FROM voiceprints WHERE id = ? AND meeting_id = ? AND speaker_idx = ? AND person_id = ?)
            """, arguments: [after, meetingId, idx, personId]) == true else {
            throw DatabaseError(message: "voiceprint id check failed")
        }
        return after
    }

    /// 來源紀錄的值（F12.13 的分類，加上 F16 的 people）
    static func label(_ reason: Reason, source: String) -> String {
        switch reason {
        case .tag: return "tag"
        case .merge: return "merge"
        case .rebuildInherit: return "rediarize"
        case .retranscribeRetry: return "retranscribe"
        case .suggestion: return "suggestion"
        default: return source
        }
    }

    // MARK: 拒絕紀錄（§F16.4）

    static func noteRejection(_ db: Database, meetingId: Int64, idx: Int) throws {
        guard let row = try SpeakerName.filter(Column("meeting_id") == meetingId && Column("idx") == idx).fetchOne(db) else { return }
        try ForkSpeakerUndo.noteRejection(db, row)
        if try Bool.fetchOne(db, sql: "SELECT EXISTS (SELECT 1 FROM meeting_edits WHERE meeting_id = ?)", arguments: [meetingId]) == true {
            try db.execute(sql: """
                INSERT INTO ma_meeting_edit_rejects (meeting_id, idx, name, person_id, voice_hash, recorded_at) VALUES (?, ?, ?, ?, ?, ?)
                """, arguments: [meetingId, idx, row.name, row.personId, ForkRetranscribe.voiceHash(row.embedding), Clock.now()])
        }
    }

    static func clearRejection(_ db: Database, meetingId: Int64, idx: Int) throws {
        guard let row = try SpeakerName.filter(Column("meeting_id") == meetingId && Column("idx") == idx).fetchOne(db) else { return }
        try ForkSpeakerUndo.clearRejection(db, row)
        let hash = ForkRetranscribe.voiceHash(row.embedding)
        try db.execute(sql: """
            DELETE FROM ma_meeting_edit_rejects WHERE meeting_id = ? AND
              ((voice_hash IS NOT NULL AND voice_hash = ?) OR (idx = ? AND name = ? AND person_id IS NOT NULL AND person_id IS ?))
            """, arguments: [meetingId, hash, idx, row.name, row.personId])
    }

    /// 「同一位」（§F16.4）：非空的聲音雜湊相同；或同編號、同名、同一個非 NULL 人物
    static func same(hashA: String?, idxA: Int, nameA: String, personA: Int64?, hashB: String?, idxB: Int, nameB: String, personB: Int64?) -> Bool {
        if let hashA, hashA == hashB { return true }
        return idxA == idxB && nameA == nameB && personA != nil && personA == personB
    }

    // MARK: 全域關閉時改名（Q3，上游 db.renameSpeaker 的交易）

    static func renaming(_ db: Database, _ meetingId: Int64, idx: Int, to name: String) throws {
        guard !AppSettings.voiceprints,
              let row = try SpeakerName.filter(Column("meeting_id") == meetingId && Column("idx") == idx).fetchOne(db) else { return }
        let hasPrints = try Bool.fetchOne(db, sql: "SELECT EXISTS (SELECT 1 FROM voiceprints WHERE meeting_id = ? AND speaker_idx = ?)",
                                          arguments: [meetingId, idx]) ?? false
        guard row.personId != nil || hasPrints else { return }
        let changes = AppDatabase.isDefaultSpeakerName(name) || name.lowercased() != row.name.lowercased()
            || AppDatabase.isDefaultSpeakerName(row.name)
        guard changes else { return }
        try db.execute(sql: "DELETE FROM voiceprints WHERE meeting_id = ? AND speaker_idx = ?", arguments: [meetingId, idx])
        try db.execute(sql: "UPDATE speakers SET person_id = NULL WHERE meeting_id = ? AND idx = ?", arguments: [meetingId, idx])
        try AppDatabase.deleteOrphanPeople(db)
        try ForkRetranscribe.supersede(db, meetingId: meetingId, idx: idx)
    }

    // MARK: 核對票（§F16.1）

    static func ticketHolds(_ db: Database, meetingId: Int64, row: SpeakerName, ticket: Ticket) throws -> Bool {
        guard let sid = try String.fetchOne(db, sql: "SELECT sid FROM ma_retranscribe_suggestion WHERE meeting_id = ? AND speaker_idx = ?",
                                             arguments: [meetingId, row.idx]), sid == ticket.sid else { return false }
        // 本次改名（db.renameSpeaker）只改名字和 name_source（manual，預期內）；建議欄要還是本次綁定的那一筆（REV-F16impl P2-4）
        return try voiceKey(db, meetingId: meetingId, row: row) == ticket.voiceKey && row.name == ticket.name && row.nameSource == ticket.expectSource
            && row.suggestedName == ticket.name && row.suggestionTime == nil && row.suggestionReason == ticket.suggestionReason
    }

    static func voiceKey(_ db: Database, meetingId: Int64, row: SpeakerName) throws -> String {
        if let hash = ForkRetranscribe.voiceHash(row.embedding) { return hash }
        return "fp:" + (try ForkRetranscribe.fingerprint(db, meetingId))
    }
}
