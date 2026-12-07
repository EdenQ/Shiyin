import CryptoKit
import Foundation
import GRDB

/// F16 說話者復原的附表（fork design §F16.4、§F16.6）：外鍵掛上游 `speaker_undo`，SHA-256 當額外的內容核對。
/// 上游快照（`SpeakerSnapshot`）沒有旗標和建議，格式不改（標準答案會傾印它）
enum ForkSpeakerUndo {
    struct Saved: Codable {
        var idx: Int
        var learn: Bool
        var suggestedName: String?
        var suggestionReason: String?
        var suggestionTime: String?
        var voiceHash: String?
    }

    struct Reject: Codable, Equatable {
        var idx: Int
        var name: String
        var personId: Int64?
        var voiceHash: String?
    }

    static func sha(_ text: String) -> String {
        SHA256.hash(data: Data(text.utf8)).map { String(format: "%02x", $0) }.joined()
    }

    static func capture(_ db: Database, meetingId: Int64) throws -> [Saved] {
        try SpeakerName.filter(Column("meeting_id") == meetingId).fetchAll(db).map {
            Saved(idx: $0.idx, learn: $0.learnVoice, suggestedName: $0.suggestedName, suggestionReason: $0.suggestionReason,
                  suggestionTime: $0.suggestionTime, voiceHash: ForkRetranscribe.voiceHash($0.embedding))
        }
    }

    static func encode<T: Encodable>(_ value: T) throws -> String { String(decoding: try JSONEncoder().encode(value), as: UTF8.self) }

    /// 上游 saveSpeakerUndo 寫完 speaker_undo 之後的接點（`// MA-FORK(F16)`），同一筆交易
    static func saved(_ db: Database, meetingId: Int64, snapshot json: String) throws {
        try db.execute(sql: """
            INSERT OR REPLACE INTO ma_speaker_undo_extra (meeting_id, snapshot_sha, speakers_json, created_at) VALUES (?, ?, ?, ?)
            """, arguments: [meetingId, sha(json), try encode(capture(db, meetingId: meetingId)), Clock.now()])
    }

    /// 這一刻的 speaker_undo 對應的附表（SHA 要相符）
    private static func currentExtra(_ db: Database, meetingId: Int64) throws -> Row? {
        guard let snapshot = try String.fetchOne(db, sql: "SELECT snapshot FROM speaker_undo WHERE meeting_id = ?", arguments: [meetingId]),
              let row = try Row.fetchOne(db, sql: "SELECT * FROM ma_speaker_undo_extra WHERE meeting_id = ?", arguments: [meetingId]),
              (row["snapshot_sha"] as String) == sha(snapshot) else { return nil }
        return row
    }

    /// 上游 mergeSpeakers 的接點之後（ForkVoiceLearn.merged）記合併的兩位、合併後的聲音雜湊
    static func noteMerge(_ db: Database, meetingId: Int64, from: Int, into: Int, mergedHash: String?) throws {
        guard try currentExtra(db, meetingId: meetingId) != nil else { return }
        try db.execute(sql: "UPDATE ma_speaker_undo_extra SET merge_from = ?, merge_into = ?, merge_hash = ? WHERE meeting_id = ?",
                       arguments: [from, into, mergedHash, meetingId])
    }

    /// 合併後重學存進去的混合樣本（只記本次合併的有效附表）
    static func noteMergeSample(_ db: Database, meetingId: Int64, idx: Int, voiceprintId: Int64) throws {
        guard let row = try currentExtra(db, meetingId: meetingId), (row["merge_into"] as Int?) == idx else { return }
        var ids = (try? JSONDecoder().decode([Int64].self, from: Data((row["merge_samples_json"] as String).utf8))) ?? []
        ids.append(voiceprintId)
        try db.execute(sql: "UPDATE ma_speaker_undo_extra SET merge_samples_json = ? WHERE meeting_id = ?", arguments: [try encode(ids), meetingId])
    }

    static func noteRejection(_ db: Database, _ speaker: SpeakerName) throws {
        guard let row = try currentExtra(db, meetingId: speaker.meetingId) else { return }
        var rejects = decodeRejects(row)
        let r = Reject(idx: speaker.idx, name: speaker.name, personId: speaker.personId, voiceHash: ForkRetranscribe.voiceHash(speaker.embedding))
        if !rejects.contains(r) { rejects.append(r) }
        try db.execute(sql: "UPDATE ma_speaker_undo_extra SET rejects_json = ? WHERE meeting_id = ?", arguments: [try encode(rejects), speaker.meetingId])
    }

    static func clearRejection(_ db: Database, _ speaker: SpeakerName) throws {
        guard let row = try currentExtra(db, meetingId: speaker.meetingId) else { return }
        let hash = ForkRetranscribe.voiceHash(speaker.embedding)
        let rejects = decodeRejects(row).filter {
            !ForkVoiceLearn.same(hashA: $0.voiceHash, idxA: $0.idx, nameA: $0.name, personA: $0.personId,
                                 hashB: hash, idxB: speaker.idx, nameB: speaker.name, personB: speaker.personId)
        }
        try db.execute(sql: "UPDATE ma_speaker_undo_extra SET rejects_json = ? WHERE meeting_id = ?", arguments: [try encode(rejects), speaker.meetingId])
    }

    private static func decodeRejects(_ row: Row) -> [Reject] {
        (try? JSONDecoder().decode([Reject].self, from: Data((row["rejects_json"] as String).utf8))) ?? []
    }

    /// 上游 undoSpeakerEdit 放回所有說話者之後、刪 speaker_undo 之前的接點（`// MA-FORK(F16)`）
    static func finish(_ db: Database, meetingId: Int64, snapshot json: String) throws {
        let restored = try SpeakerName.filter(Column("meeting_id") == meetingId).fetchAll(db)
        let row = try Row.fetchOne(db, sql: "SELECT * FROM ma_speaker_undo_extra WHERE meeting_id = ?", arguments: [meetingId])
        guard let row, (row["snapshot_sha"] as String) == sha(json),
              let saved = try? JSONDecoder().decode([Saved].self, from: Data((row["speakers_json"] as String).utf8)) else {
            // 沒有附表或 SHA 不合：保守值（Q2）
            log.error("speaker undo extra missing or mismatched for meeting \(meetingId)")
            for s in restored { try write(db, s, learn: false, suggestion: nil) }
            return
        }
        // 1. 拿掉合併時新學的混合樣本
        let samples = (try? JSONDecoder().decode([Int64].self, from: Data((row["merge_samples_json"] as String).utf8))) ?? []
        for id in samples {
            try db.execute(sql: "DELETE FROM voiceprints WHERE id = ? AND meeting_id = ? AND audio_source <> 'enroll'", arguments: [id, meetingId])
        }
        let byIdx = Dictionary(saved.map { ($0.idx, $0) }, uniquingKeysWith: { a, _ in a })
        let rejects = decodeRejects(row)
        let mergeFrom: Int? = row["merge_from"], mergeInto: Int? = row["merge_into"], mergeHash: String? = row["merge_hash"]
        // 復原的是合併：提交後換提示（§F16.4「復原的提示」）。升級前的合併沒有 merge_from，看上游的合併說明（只用在提示）
        if let label = try String.fetchOne(db, sql: "SELECT label FROM speaker_undo WHERE meeting_id = ?", arguments: [meetingId]),
           mergeFrom != nil || ForkUndoNotice.isLegacyMerge(label: label, speakers: restored.map { ($0.idx, $0.name) }) {
            ForkUndoNotice.schedule(db, meetingId: meetingId, label: label)
        }
        // 3. 合併後拒絕了混合聲音：兩位都不學
        let mixedRejected = mergeInto.map { into in
            rejects.contains { $0.idx == into && (mergeHash == nil || $0.voiceHash == mergeHash) }
        } ?? false
        for s in restored {
            let snap = byIdx[s.idx]
            var learn = snap?.learn ?? false
            if mixedRejected, s.idx == mergeFrom || s.idx == mergeInto { learn = false }
            // 5. 其他拒絕：同一位
            let hash = ForkRetranscribe.voiceHash(s.embedding)
            if rejects.contains(where: { r in
                !(mixedRejected && r.idx == mergeInto) &&
                ForkVoiceLearn.same(hashA: r.voiceHash, idxA: r.idx, nameA: r.name, personA: r.personId,
                                    hashB: hash, idxB: s.idx, nameB: s.name, personB: s.personId)
            }) { learn = false }
            try write(db, s, learn: learn, suggestion: snap.map { ($0.suggestedName, $0.suggestionReason, $0.suggestionTime) })
        }
    }

    private static func write(_ db: Database, _ s: SpeakerName, learn: Bool, suggestion: (String?, String?, String?)?) throws {
        try db.execute(sql: """
            UPDATE speakers SET learn_voice = ?, suggested_name = ?, suggestion_reason = ?, suggestion_time = ? WHERE meeting_id = ? AND idx = ?
            """, arguments: [learn, suggestion?.0, suggestion?.1, suggestion?.2, s.meetingId, s.idx])
        if !learn {
            try db.execute(sql: "DELETE FROM voiceprints WHERE meeting_id = ? AND speaker_idx = ?", arguments: [s.meetingId, s.idx])
        }
    }
}
