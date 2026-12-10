import Foundation
import GRDB

/// F16 的各種操作（fork design §F16.4）：合併、人物頁的用／不要用這場、刪除並不再學、重新辨識沿用的重學
extension ForkVoiceLearn {
    /// 上游 mergeSpeakers 寫完合併聲紋之後的接點（`// MA-FORK(F16)`）：任一方不學 → 合併後不學、刪目標這場的聲紋（Q1）；
    /// 在這次合併的復原附表記兩位和合併後的聲音雜湊。不分名字來源、不分全域
    static func merged(_ db: Database, _ meetingId: Int64, into a: SpeakerName, from b: SpeakerName, mergedEmbedding: Data?) throws {
        let both = a.learnVoice && b.learnVoice
        try db.execute(sql: "UPDATE speakers SET learn_voice = ? WHERE meeting_id = ? AND idx = ?", arguments: [both, meetingId, a.idx])
        if !both {
            try db.execute(sql: "DELETE FROM voiceprints WHERE meeting_id = ? AND speaker_idx = ?", arguments: [meetingId, a.idx])
        }
        try ForkSpeakerUndo.noteMerge(db, meetingId: meetingId, from: b.idx, into: a.idx, mergedHash: ForkRetranscribe.voiceHash(mergedEmbedding))
    }

    /// 上游 setMeetingVoice 的內容（`// MA-FORK(F16)`）：全域關的 on 在任何刪寫之前丟 Disabled；off 明確撤回；
    /// 全域開的 on 照上游的順序：刪舊樣本 → 寫 1 → 拿掉拒絕 → supersede → 存 → 記來源 people
    static func meetingVoice(_ db: Database, personId: Int64, meetingId: Int64, on: Bool) throws {
        if on && !AppSettings.voiceprints { throw Disabled() }
        let idxs = try Int.fetchAll(db, sql: "SELECT idx FROM speakers WHERE meeting_id = ? AND person_id = ?", arguments: [meetingId, personId])
        for idx in idxs {
            try db.execute(sql: "DELETE FROM voiceprints WHERE meeting_id = ? AND speaker_idx = ?", arguments: [meetingId, idx])
            try db.execute(sql: "UPDATE speakers SET learn_voice = ? WHERE meeting_id = ? AND idx = ?", arguments: [on, meetingId, idx])
            if on { try clearRejection(db, meetingId: meetingId, idx: idx) } else { try noteRejection(db, meetingId: meetingId, idx: idx) }
            try ForkRetranscribe.supersede(db, meetingId: meetingId, idx: idx)
            if on, let id = try store(db, meetingId: meetingId, idx: idx, personId: personId) {
                try db.execute(sql: "INSERT INTO ma_voiceprint_source (voiceprint_id, source, warned, recorded_at) VALUES (?, 'people', 0, ?)",
                               arguments: [id, Clock.now()])
            }
        }
    }

    /// 人物頁「刪除這份，這場也不再學」（Q5）：同一筆交易；那份樣本現在仍對應同一位說話者（同一人、相似度 ≥ 0.50）才記成不學。
    /// 回傳有沒有改成不學
    @discardableResult
    static func deleteAndStop(_ app: AppDatabase, voiceprintId: Int64) throws -> Bool {
        try app.pool.write { db in
            guard let print = try Row.fetchOne(db, sql: """
                    SELECT person_id, meeting_id, speaker_idx, embedding FROM voiceprints WHERE id = ? AND audio_source <> 'enroll'
                    """, arguments: [voiceprintId]) else { return false }
            try db.execute(sql: "DELETE FROM voiceprints WHERE id = ?", arguments: [voiceprintId])
            guard let meetingId = print["meeting_id"] as Int64?, let idx = print["speaker_idx"] as Int?,
                  let speaker = try SpeakerName.filter(Column("meeting_id") == meetingId && Column("idx") == idx).fetchOne(db),
                  speaker.personId == (print["person_id"] as Int64), let current = speaker.embedding,
                  let score = ForkVoiceSources.similarity(Voiceprint.vector(print["embedding"] as Data), Voiceprint.vector(current)),
                  score >= ForkVoiceSources.unlikeThreshold else { return false }
            try db.execute(sql: "UPDATE speakers SET learn_voice = 0 WHERE meeting_id = ? AND idx = ?", arguments: [meetingId, idx])
            try db.execute(sql: "DELETE FROM voiceprints WHERE meeting_id = ? AND speaker_idx = ?", arguments: [meetingId, idx])
            try noteRejection(db, meetingId: meetingId, idx: idx)
            try ForkRetranscribe.supersede(db, meetingId: meetingId, idx: idx)
            return true
        }
    }
}

extension ForkVoiceRebuild {
    /// JobRunner 重新辨識寫回說話者之後（`// MA-FORK(F16)`，第六次整併：原本 F2、F16 兩行接點）：照原本的順序，
    /// 先照新的說話者重新對標記、學標記的聲音（F2.10、§F16.3），再照繼承的名字重新學
    static func afterRediarize(_ app: AppDatabase, _ meetingId: Int64, job: Job,
                               inherited: [Int: (name: String, source: String, personId: Int64?)]) throws {
        ForkSpeakerTags.afterTranscription(app, meetingId, job: job)
        try relearnInherited(app, meetingId, inherited: inherited)
    }

    /// 重新辨識沿用名字的重學（`afterRediarize` 呼叫，取代上游 598–602）：旗標以重建交易寫好的為唯一依據，沒有第二次同名裁決
    static func relearnInherited(_ app: AppDatabase, _ meetingId: Int64,
                                 inherited: [Int: (name: String, source: String, personId: Int64?)]) throws {
        for (idx, item) in inherited.sorted(by: { $0.key < $1.key }) where item.source != "voiceprint" {
            try ForkVoiceLearn.learn(app, meetingId, idx: idx, name: item.name, source: item.source, reason: .rebuildInherit)
        }
    }
}

/// DEBUG 注入合成的說話者分群（fork design §F16.8 接點 6）：JobRunner.rediarize 建立 Diarizer Task 那一行改呼叫這裡，
/// 有注入就回傳合成結果（不跑真的辨識），否則照常；release 版直接呼叫上游
enum ForkVoiceDebug {
    #if DEBUG
    static let injected = LockedValue<[Int64: Diarizer.Output]>([:])
    #endif

    static func diarize(meetingId: Int64, samples: [Float], minSpeakers: Int?,
                        onProgress: @escaping @Sendable (Double) -> Void) async throws -> Diarizer.Output {
        #if DEBUG
        var all = injected.value
        if let output = all.removeValue(forKey: meetingId) {
            injected.value = all
            return output
        }
        #endif
        return try await Diarizer.diarize(samples: samples, minSpeakers: minSpeakers, onProgress: onProgress)
    }
}

extension ForkVoiceLearn {
    /// 合併兩場會議（R81、Q6；既有接點 copyForMerge，帶上游原本的說話者對應）：另一場那位有句子實際移進來、對到這場的說話者時，
    /// 目標旗標 = 目標 AND 那一位；0 就刪目標這場的聲紋。新複製的說話者旗標本來就是那一位的，AND 自己不變
    static func mergedMeeting(_ db: Database, into id: Int64, from other: Int64, plan: EditPlan, speakers map: [Int: Int]) throws {
        let segments = try Segment.filter(Column("meeting_id") == other).fetchAll(db)
        for (from, to) in map {
            let moved = segments.contains { $0.speaker == from && plan.mapSentence(other, start: $0.start, end: $0.end) != nil }
            guard moved,
                  let source = try Bool.fetchOne(db, sql: "SELECT learn_voice FROM speakers WHERE meeting_id = ? AND idx = ?", arguments: [other, from]),
                  !source else { continue }
            try db.execute(sql: "UPDATE speakers SET learn_voice = 0 WHERE meeting_id = ? AND idx = ?", arguments: [id, to])
            try db.execute(sql: "DELETE FROM voiceprints WHERE meeting_id = ? AND speaker_idx = ?", arguments: [id, to])
        }
    }

    /// 還原編輯前（既有接點 ForkSpeakerTags.restore，restoreEdit 最後、同一筆交易）：編輯後的明確拒絕不被蓋掉（同一位；
    /// 對不到時同名），再清這場所有放回後是 0 的編號的樣本（來源跟外鍵刪）
    static func restoredEdit(_ db: Database, meetingId: Int64) throws {
        let rejects = try Row.fetchAll(db, sql: "SELECT idx, name, person_id, voice_hash FROM ma_meeting_edit_rejects WHERE meeting_id = ?",
                                       arguments: [meetingId])
        let restored = try SpeakerName.filter(Column("meeting_id") == meetingId).fetchAll(db)
        for r in rejects {
            let idx: Int = r["idx"], name: String = r["name"], person: Int64? = r["person_id"], hash: String? = r["voice_hash"]
            let same = restored.filter {
                ForkVoiceLearn.same(hashA: hash, idxA: idx, nameA: name, personA: person,
                                    hashB: ForkRetranscribe.voiceHash($0.embedding), idxB: $0.idx, nameB: $0.name, personB: $0.personId)
            }
            let targets = same.isEmpty ? restored.filter { $0.name.lowercased() == name.lowercased() } : same
            for s in targets {
                try db.execute(sql: "UPDATE speakers SET learn_voice = 0 WHERE meeting_id = ? AND idx = ?", arguments: [meetingId, s.idx])
            }
        }
        try db.execute(sql: """
            DELETE FROM voiceprints WHERE meeting_id = ? AND speaker_idx IN (SELECT idx FROM speakers WHERE meeting_id = ? AND learn_voice = 0)
            """, arguments: [meetingId, meetingId])
    }
}

#if DEBUG
extension ForkVoiceRebuild {
    /// shiyinctl applytags（F2.5）：一筆交易裡標記帶入的名字回到預設、照標記重新套名（同 `applyTagsInRebuild`），再用 DEBUG 回執學
    static func debugReapply(_ app: AppDatabase, _ meetingId: Int64) throws {
        let receipt = try withDebugReceipt(app, meetingId) { r -> Receipt in
            try app.pool.write { db in
                beginAttempt(db, meetingId)
                let old = try SpeakerName.filter(Column("meeting_id") == meetingId).fetchAll(db)
                let language = try Meeting.fetchOne(db, key: meetingId)?.meetingLanguage ?? .zh
                for s in old where s.nameSource == "tag" {
                    try db.execute(sql: "UPDATE speakers SET name = ?, name_source = 'default', person_id = NULL WHERE meeting_id = ? AND idx = ?",
                                   arguments: [language.defaultSpeaker(s.idx), meetingId, s.idx])  // l10n-skip
                }
                let learnable = try applyTagsInRebuild(db, meetingId, oldFlags: flagsByName(old), tagFlags: flagsByName(old.filter { $0.nameSource == "tag" }))
                _ = try writeOp(db, meetingId, kind: "debug", learnable: learnable)
            }
            return r
        }
        complete(app, meetingId, receipt: receipt)
    }
}
#endif
