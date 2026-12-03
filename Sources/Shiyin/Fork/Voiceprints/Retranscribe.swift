import CryptoKit
import Foundation
import GRDB

/// F12.15 重新轉錄後名字跟著聲音（fork design §F12.9、DF15）。上游 `saveTranscript` 照編號沿用舊名字、不動這場的聲紋；
/// 重新分群會重新編號，同一個編號可能是別人。這裡改成用聲紋對應；存檔後重新學、刪對不上的舊聲紋、對不上的名字存成建議。
/// 待處理的結果、建議都存在 fork 的表（`ma_retranscribe_pending`、`ma_retranscribe_suggestion`），用說話者指紋確認是同一批說話者
enum ForkRetranscribe {
    /// 舊、新說話者雙向最像而且 ≥ 這個值才沿用名字：同一場重新轉錄前後同一個聲音 0.88～0.98，使用者的資料裡不同人最高 0.56～0.60（DF15）
    static let voiceThreshold = 0.80
    /// 對不上的名字要建議給「舊聲音最像的新說話者」的最低相似度（同上游 voiceprintThreshold）
    static let suggestThreshold = AppDatabase.voiceprintThreshold

    /// `ma_retranscribe_pending.payload`
    struct Payload: Codable {
        /// 存檔後預期的名字、來源、人物、聲音雜湊：重試前核對，使用者後來改過就跳過（REV2-F12c P2-1）
        struct Mapped: Codable { var idx: Int; var name: String; var source: String; var personId: Int64?; var voiceHash: String? }
        struct Unmatched: Codable { var name: String; var oldIdx: Int; var best: Int?; var score: Double; var declined: Bool? }   // F16：declined 是舊說話者不學
        var mapped: [Mapped] = []
        var unmatched: [Unmatched] = []
    }

    struct DebugFailure: Error {}
    /// 重新學時，說話者已經不是存檔後預期的樣子（使用者改過）：`ForkVoiceSources.willStore` 丟這個，讓那筆學習整個回滾
    struct Stale: Error {}
    /// 啟動時一次最多重試幾場
    static let retryLimit = 20
    /// DEBUG 的模擬失敗（`mavoice retranscribe` 的 failSave、failLearn）
    static let debugFailSave = LockedValue(false)
    static let debugFailLearn = LockedValue(false)
    /// DEBUG：`after` 比過之後、學之前，把這一位的 learn_voice 改成 0（模擬使用者剛好在這時關掉「用這段聲音認得他」）
    static let debugOptOutBeforeLearn = LockedValue<Int?>(nil)

    // MARK: 同代（F16，fork design §F16.3）

    /// `learn(.retranscribeRetry)` 第 2 步：pending 仍是這一代（op_id 相同），而且這位的項目還在 payload 的 mapped 裡
    static func stillCurrent(_ db: Database, meetingId: Int64, idx: Int, op: String?) throws -> Bool {
        guard let op, let row = try Row.fetchOne(db, sql: "SELECT op_id, payload FROM ma_retranscribe_pending WHERE meeting_id = ?",
                                                arguments: [meetingId]),
              (row["op_id"] as String?) == op,
              let payload = try? JSONDecoder().decode(Payload.self, from: Data((row["payload"] as String).utf8)) else { return false }
        return payload.mapped.contains { $0.idx == idx }
    }

    private static func current(_ db: Database, _ meetingId: Int64, op: String) throws -> Bool {
        try String.fetchOne(db, sql: "SELECT op_id FROM ma_retranscribe_pending WHERE meeting_id = ?", arguments: [meetingId]) == op
    }

    // MARK: 說話者指紋

    /// 這場所有說話者照編號排，「編號:聲紋的 base64（沒有就 -）」接起來的 SHA-256：改名不會變，重新轉錄、重新辨識、合併、編輯會議會變
    static func fingerprint(_ entries: [(idx: Int, embedding: Data?)]) -> String {
        let text = entries.sorted { $0.idx < $1.idx }.map { "\($0.idx):\($0.embedding?.base64EncodedString() ?? "-")" }.joined(separator: "\n")
        return SHA256.hash(data: Data(text.utf8)).map { String(format: "%02x", $0) }.joined()
    }

    static func fingerprint(_ db: Database, _ meetingId: Int64) throws -> String {
        let rows = try Row.fetchAll(db, sql: "SELECT idx, embedding FROM speakers WHERE meeting_id = ?", arguments: [meetingId])
        return fingerprint(rows.map { (idx: $0["idx"] as Int, embedding: $0["embedding"] as Data?) })
    }

    static func fingerprint(_ rows: [SpeakerName]) -> String {
        fingerprint(rows.map { (idx: $0.idx, embedding: $0.embedding) })
    }

    /// 一位說話者的聲音雜湊（聲紋的 SHA-256）；沒有聲紋是 nil
    static func voiceHash(_ embedding: Data?) -> String? {
        embedding.map { SHA256.hash(data: $0).map { String(format: "%02x", $0) }.joined() }
    }

    // MARK: 存檔時（上游 saveTranscript 的交易裡）

    /// 上游 `saveTranscript` 算 `named` 的那一行（`// MA-FORK(F12)`）。回傳 [新編號: 舊說話者]，上游照這個沿用名字、name_source、person_id。
    /// db 是 saveTranscript 自己的寫入交易：待處理的結果跟著它一起提交或回滾（REV-F12c P2-2）
    static func named(_ db: Database, _ existing: [SpeakerName], voices: [Int: SpeakerVoice], count: Int) throws -> [Int: SpeakerName] {
        // 沒有舊說話者（匯入封包、匯入逐字稿、第一次轉錄）：跟上游一樣，不記錄
        guard let meetingId = existing.first?.meetingId else { return [:] }
        let keep = existing.filter { !AppDatabase.isDefaultSpeakerName($0.name) && $0.nameSource != "tag" }   // F2：標記的名字存完用標記重新對（F2.3）
        func oldVector(_ s: SpeakerName) -> [Float]? {
            guard let data = s.embedding, s.speechSeconds >= AppDatabase.voiceprintMinimumSeconds else { return nil }
            let v = Voiceprint.vector(data)
            return ForkVoiceSources.isValid(v) ? v : nil
        }
        let olds = existing.compactMap { s in oldVector(s).map { (s, $0) } }
        let news = voices.compactMap { idx, voice -> (Int, [Float])? in
            voice.seconds >= AppDatabase.voiceprintMinimumSeconds && ForkVoiceSources.isValid(voice.embedding) ? (idx, voice.embedding) : nil
        }
        var result: [Int: SpeakerName] = [:]
        var payload = Payload()
        var fallback: [SpeakerName] = []
        for old in keep {
            guard let vector = oldVector(old), !news.isEmpty else { fallback.append(old); continue }
            let scored = news.compactMap { idx, v in ForkVoiceSources.similarity(vector, v).map { (idx, $0) } }
            guard let best = scored.max(by: { $0.1 < $1.1 }) else { fallback.append(old); continue }
            let newVector = news.first { $0.0 == best.0 }!.1
            let back = olds.compactMap { s, v in ForkVoiceSources.similarity(v, newVector).map { (s.idx, $0) } }.max(by: { $0.1 < $1.1 })
            if best.1 >= voiceThreshold, back?.0 == old.idx, result[best.0] == nil {
                result[best.0] = old
                payload.mapped.append(.init(idx: best.0, name: old.name, source: old.nameSource, personId: old.personId,
                                            voiceHash: voices[best.0].map { voiceHash(Voiceprint.data($0.embedding)) } ?? nil))
            } else {
                payload.unmatched.append(.init(name: old.name, oldIdx: old.idx, best: best.0, score: best.1, declined: !old.learnVoice))
            }
        }
        // 沒有聲紋可比的照編號（上游）；那個編號已經被聲音對應用掉時不沿用
        for old in fallback where result[old.idx] == nil { result[old.idx] = old }
        // F16：這筆交易的舊說話者、舊新對應交給 `ForkVoiceRebuild.rebuilt`（同一筆交易，插完新說話者後）
        ForkVoiceRebuild.capture(db, meetingId, old: existing, mapping: result.mapValues(\.idx))
        // 存檔後的說話者指紋：上游接著照 1…count 重建說話者，聲紋是 voices 的
        let expected = fingerprint(stride(from: 1, through: count, by: 1).map { idx in
            (idx: idx, embedding: voices[idx].map { Voiceprint.data($0.embedding) })
        })
        let json = String(decoding: try JSONEncoder().encode(payload), as: UTF8.self)
        // 舊編號的建議不算數了；這次的結果等存檔後處理
        try db.execute(sql: "DELETE FROM ma_retranscribe_suggestion WHERE meeting_id = ?", arguments: [meetingId])
        try db.execute(sql: """
            INSERT OR REPLACE INTO ma_retranscribe_pending (meeting_id, fingerprint, payload, created_at) VALUES (?, ?, ?, ?)
            """, arguments: [meetingId, expected, json, Clock.now()])
        #if DEBUG
        if debugFailSave.value { debugFailSave.value = false; throw DebugFailure() }
        #endif
        return result
    }

    // MARK: 存檔後

    /// 存檔後的處理（fork design §F16.3）。正常完成（`ForkVoiceRebuild.complete`）帶這次重建的 op；op 是 nil 只給復原入口
    /// （`retryAll`、DEBUG `retranscribe-retry`）：認領目前的 pending（op_id 是 NULL 時在認領的交易裡補新的 UUID）。
    /// 沒有 pending、代號不合、或指紋跟現在的說話者不合：不做事（不刪別代的 pending）。
    /// 刪對不上的舊聲紋 → 重新學 → 存建議並消耗 pending，各自一筆交易、每一筆開頭核對同一代；pending 到最後才消耗（REV-F12c P2-3）
    static func after(_ app: AppDatabase, _ meetingId: Int64, op: String?) throws {
        let loaded = try app.pool.write { db -> (payload: Payload, stored: String, current: String, op: String)? in
            guard let row = try Row.fetchOne(db, sql: "SELECT fingerprint, payload, op_id FROM ma_retranscribe_pending WHERE meeting_id = ?",
                                             arguments: [meetingId]) else { return nil }
            var rowOp: String? = row["op_id"]
            if let op {
                guard rowOp == op else { return nil }   // 正常完成只認自己這一代
            } else if rowOp == nil {
                let claimed = UUID().uuidString        // 復原入口：NULL（降版後舊程式寫的）原子認領
                try db.execute(sql: "UPDATE ma_retranscribe_pending SET op_id = ? WHERE meeting_id = ? AND op_id IS NULL", arguments: [claimed, meetingId])
                rowOp = claimed
            }
            let payload = try JSONDecoder().decode(Payload.self, from: Data((row["payload"] as String).utf8))
            return (payload, row["fingerprint"], try fingerprint(db, meetingId), rowOp!)
        }
        guard let loaded else { return }
        guard loaded.stored == loaded.current else {
            try app.pool.write { db in
                try db.execute(sql: "DELETE FROM ma_retranscribe_pending WHERE meeting_id = ? AND op_id = ?", arguments: [meetingId, loaded.op])
            }
            log.info("retranscribe names: pending for meeting \(meetingId) is for other speakers, dropped")
            return
        }
        // 1. 刪掉跟同編號新說話者對不上的舊聲紋（只比有效的向量；來源紀錄由外鍵一起刪）
        let removed = try app.pool.write { db -> Int in
            guard try current(db, meetingId, op: loaded.op), try fingerprint(db, meetingId) == loaded.stored else { return 0 }
            var removed = 0
            for row in try Row.fetchAll(db, sql: """
                SELECT v.id, v.embedding AS print, s.embedding AS current FROM voiceprints v
                JOIN speakers s ON s.meeting_id = v.meeting_id AND s.idx = v.speaker_idx WHERE v.meeting_id = ?
                """, arguments: [meetingId]) {
                guard let current = row["current"] as Data? else { continue }
                if let score = ForkVoiceSources.similarity(Voiceprint.vector(row["print"] as Data), Voiceprint.vector(current)),
                   score < ForkVoiceSources.unlikeThreshold {
                    try db.execute(sql: "DELETE FROM voiceprints WHERE id = ?", arguments: [row["id"] as Int64])
                    removed += 1
                }
            }
            return removed
        }
        // 2. 跟著聲音沿用的使用者取名，用新聲音重新學（同 rediarize；自動帶入的不學）。核對在學習交易的最前面（F16 的 retranscribeRetry）
        var relearned = 0, skipped = 0
        if AppSettings.voiceprints {
            for item in loaded.payload.mapped.sorted(by: { $0.idx < $1.idx }) where item.source == "manual" || item.source == "suggestion" {
                #if DEBUG
                if debugOptOutBeforeLearn.value == item.idx {
                    debugOptOutBeforeLearn.value = nil
                    try app.pool.write { db in
                        try db.execute(sql: "UPDATE speakers SET learn_voice = 0 WHERE meeting_id = ? AND idx = ?", arguments: [meetingId, item.idx])
                    }
                }
                #endif
                let expect = ForkVoiceLearn.Expect(op: loaded.op, name: item.name, source: item.source, personId: item.personId, voiceHash: item.voiceHash)
                do {
                    try ForkVoiceLearn.learn(app, meetingId, idx: item.idx, name: item.name, source: item.source, reason: .retranscribeRetry(expect))
                } catch is Stale {
                    skipped += 1
                    continue
                }
                relearned += 1
                #if DEBUG
                if debugFailLearn.value { debugFailLearn.value = false; throw DebugFailure() }
                #endif
            }
        }
        // 3. 一筆交易：存對不上的名字建議（F16：declined、身分 sid）、消耗 pending（同一代才刪）
        let suggested = try app.pool.write { db -> Int in
            guard try current(db, meetingId, op: loaded.op), try fingerprint(db, meetingId) == loaded.stored else { return 0 }
            let language = try Meeting.fetchOne(db, key: meetingId)?.meetingLanguage ?? .zh
            let speakers = Dictionary(try SpeakerName.filter(Column("meeting_id") == meetingId).fetchAll(db).map { ($0.idx, $0) },
                                      uniquingKeysWith: { a, _ in a })
            var chosen = Set<Int>()
            func free(_ idx: Int?) -> Bool {
                guard let idx, let s = speakers[idx], !chosen.contains(idx) else { return false }
                return s.nameSource == "default" || s.nameSource == "voiceprint"
            }
            for item in loaded.payload.unmatched {
                let target = (item.score >= suggestThreshold && free(item.best)) ? item.best : (free(item.oldIdx) ? item.oldIdx : nil)
                guard let target else { continue }
                chosen.insert(target)
                try db.execute(sql: """
                    UPDATE speakers SET suggested_name = ?, suggestion_reason = ?, suggestion_time = NULL WHERE meeting_id = ? AND idx = ?
                    """, arguments: [item.name, reason(item.name, language: language), meetingId, target])
                try db.execute(sql: """
                    INSERT OR REPLACE INTO ma_retranscribe_suggestion (meeting_id, speaker_idx, name, fingerprint, created_at, speaker_hash, declined, sid)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """, arguments: [meetingId, target, item.name, loaded.stored, Clock.now(), voiceHash(speakers[target]?.embedding),
                                     item.declined == true ? 1 : 0, UUID().uuidString])
            }
            try db.execute(sql: "DELETE FROM ma_retranscribe_pending WHERE meeting_id = ? AND op_id = ?", arguments: [meetingId, loaded.op])
            return chosen.count
        }
        log.info("retranscribe names: \(loaded.payload.mapped.count) by voice, \(loaded.payload.unmatched.count) unmatched (\(suggested) suggested), \(removed) stale voiceprints removed, \(relearned) relearned, \(skipped) skipped (changed or opted out)")
    }

    /// 啟動時（`ForkStartup.install`）：上次沒處理完的逐場再做（復原入口，認領目前的 pending）
    static func retryAll(_ app: AppDatabase) {
        // 從最舊的開始，一次最多 retryLimit 場，其他的下次啟動再做（不拖慢啟動）
        let ids = (try? app.pool.read { db in
            try Int64.fetchAll(db, sql: "SELECT meeting_id FROM ma_retranscribe_pending ORDER BY created_at, meeting_id LIMIT ?", arguments: [retryLimit])
        }) ?? []
        for id in ids {
            do { try after(app, id, op: nil) } catch { log.error("retranscribe names retry failed: \(error.logSummary, privacy: .public)") }
        }
    }

    // MARK: 顯示（ForkVoiceScores.annotate，上游 loadSpeakers 的接點）

    /// 對不上的舊名字建議：說話者換了（指紋不合）、使用者套用或改名、略過（suggested_name 清掉）就刪紀錄，不再出現；
    /// 被上游 matchVoiceprints 換成別人的建議時寫回；高信心自動帶名（name_source = voiceprint）時照樣放進建議清單（REV-F12c P2-1）
    static func present(_ detail: inout MeetingDetail, _ rows: [SpeakerName], app: AppDatabase) {
        guard let meetingId = detail.meeting.id else { return }
        detail.forkTags.suggestionSids = [:]
        do {
            let saved = try app.pool.read { db in
                try Row.fetchAll(db, sql: "SELECT speaker_idx, name, fingerprint, speaker_hash, sid FROM ma_retranscribe_suggestion WHERE meeting_id = ?",
                                 arguments: [meetingId])
            }
            guard !saved.isEmpty else { return }
            let current = fingerprint(rows)
            let language = detail.meeting.meetingLanguage
            var drop: [(idx: Int, name: String, sid: String?)] = []
            var restore: [(Int, String)] = []
            for row in saved {
                let idx: Int = row["speaker_idx"], name: String = row["name"], stored: String = row["fingerprint"], sid: String? = row["sid"]
                let speaker = rows.first { $0.idx == idx }
                // 同一個人：那位說話者的聲音雜湊相同（REV2-F12c P2-2；沒有記雜湊的舊紀錄才比整場指紋）
                let same = (row["speaker_hash"] as String?).map { $0 == voiceHash(speaker?.embedding) } ?? (stored == current)
                guard same, let speaker,
                      speaker.nameSource == "default" || speaker.nameSource == "voiceprint",
                      speaker.suggestedName != nil else {
                    drop.append((idx, name, sid))
                    // F16：畫面上這一項只有在仍是這一筆（同名、F12.15 的原因）時才拿掉，後來的 AI／聲紋建議保留（§F16.3）
                    if let shown = detail.speakerSuggestions[idx], shown.name == name, isRetranscribeSuggestion(shown) {
                        detail.speakerSuggestions.removeValue(forKey: idx)
                    }
                    continue
                }
                if speaker.suggestedName != name { restore.append((idx, name)) }
                detail.speakerSuggestions[idx] = SpeakerNaming.Suggestion(speaker: idx, name: name, reason: reason(name, language: language), time: "")
                if let sid { detail.forkTags.suggestionSids[idx] = sid }
            }
            if !drop.isEmpty || !restore.isEmpty {
                try app.pool.write { db in
                    for item in drop {
                        // writer 裡再比一次身分（sid）：不用先前讀到的資料刪掉後來換上的列
                        try db.execute(sql: "DELETE FROM ma_retranscribe_suggestion WHERE meeting_id = ? AND speaker_idx = ? AND sid IS ? AND name = ?",
                                       arguments: [meetingId, item.idx, item.sid, item.name])
                        guard db.changesCount > 0 else { continue }
                        // 說話者的建議欄只在仍是這一筆（同名、時間空、原因是任何會議語言的「重新轉錄前的名字」）時才清
                        let reasons = MeetingLanguage.allCases.map { reason(item.name, language: $0) }
                        let marks = reasons.map { _ in "?" }.joined(separator: ",")
                        try db.execute(sql: """
                            UPDATE speakers SET suggested_name = NULL, suggestion_reason = NULL, suggestion_time = NULL
                            WHERE meeting_id = ? AND idx = ? AND suggested_name = ? AND suggestion_time IS NULL AND suggestion_reason IN (\(marks))
                            """, arguments: StatementArguments([meetingId, item.idx, item.name] as [any DatabaseValueConvertible] + reasons))
                    }
                    for (idx, name) in restore {
                        try db.execute(sql: """
                            UPDATE speakers SET suggested_name = ?, suggestion_reason = ?, suggestion_time = NULL WHERE meeting_id = ? AND idx = ?
                            """, arguments: [name, reason(name, language: language), meetingId, idx])
                    }
                }
            }
        } catch {
            log.error("retranscribe suggestions failed: \(error.logSummary, privacy: .public)")
        }
    }

    /// 使用者在 pending 期間自己取名（不是重新轉錄自己的重新學）：在那筆學習交易裡，pending 裡這個編號的沿用項目失效，
    /// 之後 after、retryAll 不再學這一位；同批其他項目照常（REV3-F12c P2-1：同名「只改名」也算）
    static func supersede(_ db: Database, meetingId: Int64, idx: Int) throws {
        guard let json = try String.fetchOne(db, sql: "SELECT payload FROM ma_retranscribe_pending WHERE meeting_id = ?", arguments: [meetingId]),
              var payload = try? JSONDecoder().decode(Payload.self, from: Data(json.utf8)),
              payload.mapped.contains(where: { $0.idx == idx }) else { return }
        payload.mapped.removeAll { $0.idx == idx }
        let updated = String(decoding: try JSONEncoder().encode(payload), as: UTF8.self)
        try db.execute(sql: "UPDATE ma_retranscribe_pending SET payload = ? WHERE meeting_id = ?", arguments: [updated, meetingId])
    }

    // MARK: 編輯會議（REV2-F12c P2-2；由 ForkSpeakerTags 的編輯入口呼叫，同一筆交易）

    struct EditSnapshot: Codable {
        struct Suggestion: Codable { var idx: Int; var name: String; var fingerprint: String; var createdAt: String; var speakerHash: String?; var declined: Bool? }   // F16：declined（舊快照 nil）
        struct Pending: Codable { var fingerprint: String; var payload: String; var createdAt: String }
        var suggestions: [Suggestion]
        var pending: Pending?
    }

    /// 第一次編輯前：存下這場的建議、pending（跟著上游的 meeting_edits 刪）
    static func snapshot(_ db: Database, meetingId: Int64) throws {
        let suggestions = try Row.fetchAll(db, sql: """
            SELECT speaker_idx, name, fingerprint, created_at, speaker_hash, declined FROM ma_retranscribe_suggestion WHERE meeting_id = ? ORDER BY speaker_idx
            """, arguments: [meetingId]).map {
                EditSnapshot.Suggestion(idx: $0["speaker_idx"], name: $0["name"], fingerprint: $0["fingerprint"], createdAt: $0["created_at"],
                                        speakerHash: $0["speaker_hash"], declined: ($0["declined"] as Int? ?? 0) != 0)
            }
        let pending = try Row.fetchOne(db, sql: "SELECT fingerprint, payload, created_at FROM ma_retranscribe_pending WHERE meeting_id = ?", arguments: [meetingId])
            .map { EditSnapshot.Pending(fingerprint: $0["fingerprint"], payload: $0["payload"], createdAt: $0["created_at"]) }
        let json = String(decoding: try JSONEncoder().encode(EditSnapshot(suggestions: suggestions, pending: pending)), as: UTF8.self)
        try db.execute(sql: "INSERT OR REPLACE INTO ma_meeting_edit_retranscribe (meeting_id, snapshot_json) VALUES (?, ?)", arguments: [meetingId, json])
    }

    /// 裁切、刪中間一段、合併：pending 失效（存檔後的狀態已經不成立）；建議照留，present 用聲音雜湊判斷
    static func invalidatePending(_ db: Database, meetingId: Int64) throws {
        try db.execute(sql: "DELETE FROM ma_retranscribe_pending WHERE meeting_id = ?", arguments: [meetingId])
    }

    /// 分割（F16，fork design §F16.3）：上游照原編號把整筆說話者（含建議欄）複製到新的那場。附表列有效、新場那位是上游剛複製的同一筆
    /// （編號、名字、聲音雜湊相同，雜湊可以都是 NULL）→ 連 declined 轉過去、身分換新的、指紋換成新場的；證實不了 → 清掉新場這位的建議欄。
    /// 兩場的 pending 失效
    static func split(_ db: Database, from id: Int64, to newId: Int64) throws {
        let olds = Dictionary(try SpeakerName.filter(Column("meeting_id") == id).fetchAll(db).map { ($0.idx, $0) }, uniquingKeysWith: { a, _ in a })
        let newFingerprint = try fingerprint(db, newId)
        // 分割前那一場的說話者 = 兩場的聯集（上游複製同一筆；兩邊同編號的聲紋相同）：沒有 hash 的建議跟它比，確認分割前仍有效
        var union = olds
        for s in try SpeakerName.filter(Column("meeting_id") == newId).fetchAll(db) where union[s.idx] == nil { union[s.idx] = s }
        let preSplit = fingerprint(Array(union.values))
        let rows = Dictionary(try Row.fetchAll(db, sql: "SELECT * FROM ma_retranscribe_suggestion WHERE meeting_id = ?", arguments: [id])
            .map { ($0["speaker_idx"] as Int, $0) }, uniquingKeysWith: { a, _ in a })
        for s in try SpeakerName.filter(Column("meeting_id") == newId).fetchAll(db) {
            guard let suggested = s.suggestedName, s.suggestionTime == nil,
                  MeetingLanguage.allCases.contains(where: { s.suggestionReason == reason(suggested, language: $0) }) else { continue }
            let hash = voiceHash(s.embedding)
            // 來源：分割前的那一位（兩場聯集；全部句子都移到新場時，原場的列已被上游刪掉，聯集裡就是新場這一筆複本；REV-F16impl P2-3）
            if let row = rows[s.idx], (row["name"] as String) == suggested, let source = union[s.idx],
               source.name == s.name, voiceHash(source.embedding) == hash,
               source.suggestedName == suggested, source.suggestionTime == nil, source.suggestionReason == s.suggestionReason,
               // 來源的建議要先有效：有 hash 比 hash；沒有 hash 比分割前的整場指紋（不讓已失效的建議靠新指紋復活）
               (row["speaker_hash"] as String?).map({ $0 == hash }) ?? ((row["fingerprint"] as String) == preSplit) {
                try db.execute(sql: """
                    INSERT OR REPLACE INTO ma_retranscribe_suggestion (meeting_id, speaker_idx, name, fingerprint, created_at, speaker_hash, declined, sid)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """, arguments: [newId, s.idx, suggested, newFingerprint, row["created_at"] as String, hash, row["declined"] as Int? ?? 0, UUID().uuidString])
            } else {
                try db.execute(sql: "UPDATE speakers SET suggested_name = NULL, suggestion_reason = NULL, suggestion_time = NULL WHERE meeting_id = ? AND idx = ?",
                               arguments: [newId, s.idx])
            }
        }
        try invalidatePending(db, meetingId: id)
        try invalidatePending(db, meetingId: newId)
    }

    /// 還原編輯前：從快照放回這場的建議、pending，換掉編輯後的
    static func restore(_ db: Database, meetingId: Int64) throws {
        guard let json = try String.fetchOne(db, sql: "SELECT snapshot_json FROM ma_meeting_edit_retranscribe WHERE meeting_id = ?", arguments: [meetingId]),
              let saved = try? JSONDecoder().decode(EditSnapshot.self, from: Data(json.utf8)) else { return }
        try db.execute(sql: "DELETE FROM ma_retranscribe_suggestion WHERE meeting_id = ?", arguments: [meetingId])
        try db.execute(sql: "DELETE FROM ma_retranscribe_pending WHERE meeting_id = ?", arguments: [meetingId])
        for s in saved.suggestions {   // F16：還原給新的身分（sid）
            try db.execute(sql: """
                INSERT INTO ma_retranscribe_suggestion (meeting_id, speaker_idx, name, fingerprint, created_at, speaker_hash, declined, sid)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """, arguments: [meetingId, s.idx, s.name, s.fingerprint, s.createdAt, s.speakerHash, s.declined == true ? 1 : 0, UUID().uuidString])
        }
        if let p = saved.pending {   // F16：還原算新的一代（新的 op_id），還原前開始的 after 不能消耗它
            try db.execute(sql: "INSERT INTO ma_retranscribe_pending (meeting_id, fingerprint, payload, created_at, op_id) VALUES (?, ?, ?, ?, ?)",
                           arguments: [meetingId, p.fingerprint, p.payload, p.createdAt, UUID().uuidString])
        }
    }

    /// 建議的原因（會議語言）
    static func reason(_ name: String, language: MeetingLanguage) -> String {
        language.format(zh: "重新轉錄前的名字：%@（聲音對不上，請確認）", en: "Name before re-transcribing: %@ (the voice didn't match; please check)",
                        ja: "再文字起こし前の名前：%@（声が一致しません。確認してください）", name)  // l10n-skip：會議語言的原因
    }

    /// 原因是任何一種會議語言寫的「重新轉錄前的名字：<name>」
    static func isRetranscribeReason(_ text: String, name: String) -> Bool {
        MeetingLanguage.allCases.contains { text == reason(name, language: $0) }
    }

    /// 這種建議：時間空的，原因等於任何一種會議語言寫的那一句（改了會議語言也認得）
    static func isRetranscribeSuggestion(_ suggestion: SpeakerNaming.Suggestion) -> Bool {
        guard suggestion.time.isEmpty else { return false }
        return MeetingLanguage.allCases.contains { suggestion.reason == reason(suggestion.name, language: $0) }
    }
}
