import Foundation
import GRDB

/// F16：改名的原因怎麼來（fork design §F16.1）。UI 的改名視窗、防呆、待確認把原因放進這次呼叫的上下文，
/// 上游 `AppModel.renameSpeaker` 學習那一行拿走
extension ForkVoiceLearn {
    /// 改名視窗這一次打開（view 自己的 `@State`）
    struct Opened: Equatable {
        var meetingId: Int64
        var idx: Int
        var shown: Bool
        var serial: Int
    }
    @MainActor private static var serial = 0

    /// 兩個改名視窗預填勾選的那一行（`// MA-FORK(F16)`）：回傳原本的預填值，記下這一次顯示的值
    @MainActor
    static func open(_ opened: inout Opened?, _ detail: MeetingDetail, _ idx: Int) -> Bool {
        let shown = detail.speakerVoice[idx]?.learn ?? true
        serial += 1
        opened = detail.meeting.id.map { Opened(meetingId: $0, idx: idx, shown: shown, serial: serial) }
        return shown
    }

    /// 兩個改名視窗送出的那一行（`// MA-FORK(F16)`）：照這一次打開的資料分類，原因放進這次呼叫的上下文
    @MainActor
    static func rename(_ model: AppModel, _ idx: Int, to name: String, learnVoice: Bool?, opened: Opened?) {
        let visible = learnVoice != nil && (model.detail?.speakerVoice[idx]?.learnable ?? false) && LearnVoiceToggle.shows(for: name)
        var reason: Reason = .keepCurrent
        if visible, let learnVoice, let opened, opened.meetingId == model.selection, opened.idx == idx {
            reason = learnVoice == opened.shown ? .keepShown : (learnVoice ? .explicitOn : .explicitOff)
        }
        withUIReason(model.selection, idx, reason) { model.renameSpeaker(idx, to: name, learnVoice: learnVoice) }
    }

    /// 待確認回答「不是，是某某」（AppModel.swift:1933 的接點）：R130.3 明確的回答
    @MainActor
    static func asReviewAnswer(_ model: AppModel, _ idx: Int, _ body: () -> Void) {
        withUIReason(model.selection, idx, .reviewAnswer, body)
    }

    @MainActor private static var uiReasons: [Key: Reason] = [:]

    @MainActor
    private static func withUIReason(_ meetingId: Int64?, _ idx: Int, _ reason: Reason, _ body: () -> Void) {
        guard let meetingId else { body(); return }
        let key = Key(meetingId: meetingId, idx: idx)
        uiReasons[key] = reason
        defer { uiReasons.removeValue(forKey: key) }
        body()
    }

    /// `holds()` 進來時：這次改名的原本原因（UI、待確認給的；套用建議、DEBUG、選單各自分類）
    @MainActor
    static func baseReason(_ model: AppModel, meetingId: Int64, idx: Int, source: String, learnVoice: Bool?) -> Reason {
        if let ui = uiReasons[Key(meetingId: meetingId, idx: idx)] { return ui }
        if source == "suggestion" { return suggestionReason(model, meetingId: meetingId, idx: idx) }
        #if DEBUG
        if let learnVoice { return learnVoice ? .explicitOn : .explicitOff }   // DEBUG `speaker … learn=0|1`
        #endif
        return .keepCurrent
    }

    /// 套用建議：F12.15「重新轉錄前的名字」發核對票（改名寫入之前）；一般的 AI／聲紋建議是 `.suggestion(nil)`
    @MainActor
    static func suggestionReason(_ model: AppModel, meetingId: Int64, idx: Int, sid: String? = nil) -> Reason {
        guard let detail = model.detail, detail.meeting.id == meetingId, let shown = detail.speakerSuggestions[idx] else {
            return sid == nil ? .suggestion(nil) : .suggestionStale
        }
        // 畫面這一項的身分：present() 放進畫面時記的 sid（只有 F12.15「重新轉錄前的名字」才有）
        let displayedSid = detail.forkTags.suggestionSids[idx]
        if let sid {
            // 防呆放行：畫面上的那一項要還是原本那一筆（同名的 AI／聲紋建議換上來時 sid 不同或沒有；REV-F16impl P2-4）
            guard displayedSid == sid else { return .suggestionStale }
        } else if displayedSid == nil {
            // 畫面上不是帶身分的 F12.15 建議：原因是「重新轉錄前的名字」卻沒有 sid（升級前的舊列）→ 保守；其他是一般建議
            return ForkRetranscribe.isRetranscribeSuggestion(shown) ? .suggestionStale : .suggestion(nil)
        }
        guard let shownSid = sid ?? displayedSid else { return .suggestionStale }
        do {
            return try model.db.pool.read { db -> Reason in
                guard let row = try Row.fetchOne(db, sql: """
                        SELECT name, sid, speaker_hash, fingerprint, declined FROM ma_retranscribe_suggestion WHERE meeting_id = ? AND speaker_idx = ?
                        """, arguments: [meetingId, idx]),
                      (row["sid"] as String?) == shownSid, (row["name"] as String) == shown.name,
                      let speaker = try SpeakerName.filter(Column("meeting_id") == meetingId && Column("idx") == idx).fetchOne(db),
                      speaker.nameSource == "default" || speaker.nameSource == "voiceprint", speaker.suggestedName == shown.name,
                      // 資料庫現行的建議也要是這一筆：時間空、原因是「重新轉錄前的名字」（不是同名的 AI／聲紋建議）
                      speaker.suggestionTime == nil, let currentReason = speaker.suggestionReason,
                      ForkRetranscribe.isRetranscribeReason(currentReason, name: shown.name) else { return .suggestionStale }
                let hash: String? = row["speaker_hash"]
                if let hash { guard ForkRetranscribe.voiceHash(speaker.embedding) == hash else { return .suggestionStale } }
                else { guard (row["fingerprint"] as String) == (try ForkRetranscribe.fingerprint(db, meetingId)) else { return .suggestionStale } }
                if (row["declined"] as Int? ?? 0) != 0 { return .suggestionDeclined }
                let key = try voiceKey(db, meetingId: meetingId, row: speaker)
                let expect = AppDatabase.isDefaultSpeakerName(shown.name) ? "default" : "manual"
                return .suggestion(Ticket(sid: shownSid, voiceKey: key, name: shown.name, expectSource: expect, suggestionReason: currentReason))
            }
        } catch {
            return .suggestionStale
        }
    }

    /// 防呆放行（「仍要存」）：item 的原因照放行表換成這次的原因；建議用 item 的 sid 在改名前重驗、換新票
    @MainActor
    static func released(_ model: AppModel, item reason: Reason, meetingId: Int64, idx: Int) -> Reason {
        switch reason {
        case .explicitOn, .reviewAnswer: return reason
        case .explicitOff: return .explicitOff
        case .keepShown: return .keepShown
        case .keepCurrent:
            // 沒有勾選框：「仍要存」只確認名字、照目前的旗標（1 照 F15.8 存、記「提醒過」；0 不學，DF22）
            #if DEBUG
            if ForkVoiceLearn.debugLegacyReopen.value { return .explicitOn }
            #endif
            return .keepCurrent
        case .suggestionDeclined: return .suggestionDeclined
        case .suggestionStale: return .suggestionStale
        case .suggestion(let ticket?):
            let again = suggestionReason(model, meetingId: meetingId, idx: idx, sid: ticket.sid)
            if case .suggestion(let t?) = again, t.sid == ticket.sid { return again }
            return again == .suggestionDeclined ? .suggestionDeclined : .suggestionStale
        case .suggestion(nil): return .suggestion(nil)
        default: return reason
        }
    }
}
