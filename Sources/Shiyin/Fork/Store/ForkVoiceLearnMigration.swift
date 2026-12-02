import Foundation
import GRDB

/// migration `ma_voice_learn_v1` 的補值（fork design §F16.6）：不假定之後會再跑
enum ForkVoiceLearnMigration {
    /// 上游 SpeakerSnapshot.SpeakerState 的 JSON（只讀需要的欄位）
    private struct SnapSpeaker: Decodable { var idx: Int; var name: String; var personId: Int64?; var embedding: Data? }
    private struct Snap: Decodable { var speakers: [SnapSpeaker] }

    static func backfill(_ db: Database) throws {
        // 1. speaker_undo 補附表：快照裡每位跟現在的說話者是「同一位」→ 用現在的旗標和建議；對不上、或好幾位而旗標不一致 → 0、建議空（Q2）
        for row in try Row.fetchAll(db, sql: "SELECT meeting_id, snapshot FROM speaker_undo") {
            let meetingId: Int64 = row["meeting_id"], json: String = row["snapshot"]
            guard let snap = try? JSONDecoder().decode(Snap.self, from: Data(json.utf8)) else { continue }
            let current = try SpeakerName.filter(Column("meeting_id") == meetingId).fetchAll(db)
            let saved = snap.speakers.map { s -> ForkSpeakerUndo.Saved in
                let hash = ForkRetranscribe.voiceHash(s.embedding)
                let matches = current.filter {
                    ForkVoiceLearn.same(hashA: hash, idxA: s.idx, nameA: s.name, personA: s.personId,
                                        hashB: ForkRetranscribe.voiceHash($0.embedding), idxB: $0.idx, nameB: $0.name, personB: $0.personId)
                }
                guard !matches.isEmpty, Set(matches.map(\.learnVoice)).count == 1 else {
                    return ForkSpeakerUndo.Saved(idx: s.idx, learn: false, voiceHash: hash)
                }
                let one = matches.count == 1 ? matches[0] : nil
                return ForkSpeakerUndo.Saved(idx: s.idx, learn: matches[0].learnVoice, suggestedName: one?.suggestedName,
                                             suggestionReason: one?.suggestionReason, suggestionTime: one?.suggestionTime, voiceHash: hash)
            }
            try db.execute(sql: """
                INSERT OR REPLACE INTO ma_speaker_undo_extra (meeting_id, snapshot_sha, speakers_json, created_at) VALUES (?, ?, ?, ?)
                """, arguments: [meetingId, ForkSpeakerUndo.sha(json), try ForkSpeakerUndo.encode(saved), Clock.now()])
        }
        // 2. meeting_edits 補拒絕：現在所有不學的說話者
        try db.execute(sql: """
            INSERT INTO ma_meeting_edit_rejects (meeting_id, idx, name, person_id, voice_hash, recorded_at)
            SELECT s.meeting_id, s.idx, s.name, s.person_id, NULL, ? FROM speakers s JOIN meeting_edits e ON e.meeting_id = s.meeting_id
            WHERE s.learn_voice = 0
            """, arguments: [Clock.now()])
        for row in try Row.fetchAll(db, sql: """
            SELECT r.id, s.embedding FROM ma_meeting_edit_rejects r JOIN speakers s ON s.meeting_id = r.meeting_id AND s.idx = r.idx
            """) {
            try db.execute(sql: "UPDATE ma_meeting_edit_rejects SET voice_hash = ? WHERE id = ?",
                           arguments: [ForkRetranscribe.voiceHash(row["embedding"] as Data?), row["id"] as Int64])
        }
        // 3. 代號、身分補 UUID
        for (table, column) in [("ma_retranscribe_pending", "op_id"), ("ma_retranscribe_suggestion", "sid")] {
            for rowid in try Int64.fetchAll(db, sql: "SELECT rowid FROM \(table) WHERE \(column) IS NULL") {
                try db.execute(sql: "UPDATE \(table) SET \(column) = ? WHERE rowid = ?", arguments: [UUID().uuidString, rowid])
            }
        }
    }
}
