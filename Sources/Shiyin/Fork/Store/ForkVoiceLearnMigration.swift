import CryptoKit
import Foundation
import GRDB

/// migration `ma_voice_learn_v1` 的補值（fork design §F16.6）。只用 Foundation、GRDB、CryptoKit（`check-fork-migrations.py`
/// 單獨編 ForkMigrations.swift 加這個檔）：聲音雜湊、「同一位」、附表的 JSON 欄位名稱跟 `ForkRetranscribe.voiceHash`、
/// `ForkVoiceLearn.same`、`ForkSpeakerUndo.Saved` 相同（改那邊要一起改）
enum ForkVoiceLearnMigration {
    /// 上游 SpeakerSnapshot.SpeakerState 的 JSON（只讀需要的欄位）
    private struct SnapSpeaker: Decodable { var idx: Int; var name: String; var personId: Int64?; var embedding: Data? }
    private struct Snap: Decodable { var speakers: [SnapSpeaker] }
    /// 同 ForkSpeakerUndo.Saved
    private struct Saved: Encodable {
        var idx: Int
        var learn: Bool
        var suggestedName: String?
        var suggestionReason: String?
        var suggestionTime: String?
        var voiceHash: String?
    }
    private struct Current {
        var idx: Int, name: String, personId: Int64?, hash: String?, learn: Bool
        var suggestedName: String?, suggestionReason: String?, suggestionTime: String?
    }

    static func hex(_ data: Data) -> String { SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined() }

    /// 「同一位」（§F16.4）：非空的聲音雜湊相同；或同編號、同名、同一個非 NULL 人物
    static func same(_ hashA: String?, _ idxA: Int, _ nameA: String, _ personA: Int64?,
                     _ hashB: String?, _ idxB: Int, _ nameB: String, _ personB: Int64?) -> Bool {
        if let hashA, hashA == hashB { return true }
        return idxA == idxB && nameA == nameB && personA != nil && personA == personB
    }

    static func backfill(_ db: Database) throws {
        let now = ISO8601DateFormatter().string(from: Date())
        // 1. speaker_undo 補附表：快照裡每位跟現在的說話者是「同一位」→ 用現在的旗標和建議；對不上、或好幾位而旗標不一致 → 0、建議空（Q2）
        for row in try Row.fetchAll(db, sql: "SELECT meeting_id, snapshot FROM speaker_undo") {
            let meetingId: Int64 = row["meeting_id"], json: String = row["snapshot"]
            guard let snap = try? JSONDecoder().decode(Snap.self, from: Data(json.utf8)) else { continue }
            let current = try Row.fetchAll(db, sql: """
                SELECT idx, name, person_id, embedding, learn_voice, suggested_name, suggestion_reason, suggestion_time FROM speakers WHERE meeting_id = ?
                """, arguments: [meetingId]).map {
                    Current(idx: $0["idx"], name: $0["name"], personId: $0["person_id"], hash: ($0["embedding"] as Data?).map(hex),
                            learn: ($0["learn_voice"] as Int? ?? 1) != 0, suggestedName: $0["suggested_name"],
                            suggestionReason: $0["suggestion_reason"], suggestionTime: $0["suggestion_time"])
                }
            let saved = snap.speakers.map { s -> Saved in
                let hash = s.embedding.map(hex)
                let matches = current.filter { same(hash, s.idx, s.name, s.personId, $0.hash, $0.idx, $0.name, $0.personId) }
                guard !matches.isEmpty, Set(matches.map(\.learn)).count == 1 else { return Saved(idx: s.idx, learn: false, voiceHash: hash) }
                let one = matches.count == 1 ? matches[0] : nil
                return Saved(idx: s.idx, learn: matches[0].learn, suggestedName: one?.suggestedName, suggestionReason: one?.suggestionReason,
                             suggestionTime: one?.suggestionTime, voiceHash: hash)
            }
            try db.execute(sql: """
                INSERT OR REPLACE INTO ma_speaker_undo_extra (meeting_id, snapshot_sha, speakers_json, created_at) VALUES (?, ?, ?, ?)
                """, arguments: [meetingId, hex(Data(json.utf8)), String(decoding: try JSONEncoder().encode(saved), as: UTF8.self), now])
        }
        // 2. meeting_edits 補拒絕：現在所有不學的說話者（聲音雜湊空的就留 NULL，不當身分）
        for row in try Row.fetchAll(db, sql: """
            SELECT s.meeting_id, s.idx, s.name, s.person_id, s.embedding FROM speakers s JOIN meeting_edits e ON e.meeting_id = s.meeting_id
            WHERE s.learn_voice = 0
            """) {
            try db.execute(sql: """
                INSERT INTO ma_meeting_edit_rejects (meeting_id, idx, name, person_id, voice_hash, recorded_at) VALUES (?, ?, ?, ?, ?, ?)
                """, arguments: [row["meeting_id"] as Int64, row["idx"] as Int, row["name"] as String, row["person_id"] as Int64?,
                                 (row["embedding"] as Data?).map(hex), now])
        }
        // 3. 代號、身分補 UUID
        for (table, column) in [("ma_retranscribe_pending", "op_id"), ("ma_retranscribe_suggestion", "sid")] {
            for rowid in try Int64.fetchAll(db, sql: "SELECT rowid FROM \(table) WHERE \(column) IS NULL") {
                try db.execute(sql: "UPDATE \(table) SET \(column) = ? WHERE rowid = ?", arguments: [UUID().uuidString, rowid])
            }
        }
    }
}
