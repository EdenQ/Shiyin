import Foundation
import GRDB
import Observation

/// 復原合併說話者時的提示（requirements F16.4、fork design §F16.4「復原的提示」）：
/// 上游 `undoSpeakerEdit` 的「已復原：<說明>」換成多一句「這場合併時刪掉的聲音樣本不會回來。」。
/// 不加接點：`ForkSpeakerUndo.finish`（既有接點）確定是合併時排一筆待換（交易提交後才生效），這裡看 `AppModel.noticeMessage`、
/// `selection`，變了就取出並清掉待換，等於上游那一句才換
enum ForkUndoNotice {
    struct Pending: Equatable {
        var meetingId: Int64
        var label: String
    }

    /// 交易提交後由 `schedule` 設定（資料庫的佇列，不在主執行緒保證之內，用鎖）；觀察器取出時同時清掉
    static let pending = LockedValue<Pending?>(nil)
    /// DEBUG `malearn undonotice off`：失效對照，不換提示（fork design §F16.9 第 18 項）
    static let debugOff = LockedValue(false)

    /// 在復原的交易裡呼叫：提交後才記成待換；回滾時清掉（REV-S9FIX P3-1）
    static func schedule(_ db: Database, meetingId: Int64, label: String) {
        let p = Pending(meetingId: meetingId, label: label)
        db.afterNextTransaction(onCommit: { _ in pending.value = p }, onRollback: { _ in pending.value = nil })
    }

    /// 升級前的合併（附表由 migration 補、沒有 merge_from）：說明是上游合併的寫法，而且兩個名字是快照裡不同編號的說話者。
    /// 只用來決定提示，不補寫 merge_from（§F16.4「復原的提示」，FIX-S9）
    static func isLegacyMerge(label: String, speakers: [(idx: Int, name: String)]) -> Bool {
        for a in speakers {
            for b in speakers where a.idx != b.idx && mergeLabels(from: a.name, into: b.name).contains(label) {
                return true
            }
        }
        return false
    }

    /// 上游 `mergeSpeaker` 的說明：目前介面語言的翻譯，加上翻譯表歷來的三種寫法（繁中原文、英文、簡中）
    static func mergeLabels(from: String, into: String) -> Set<String> {
        [String(localized: "把「\(from)」合併到「\(into)」"),
         "把「\(from)」合併到「\(into)」",   // l10n-skip
         "Merge “\(from)” into “\(into)”",
         "把“\(from)”合并到“\(into)”"]   // l10n-skip
    }

    @MainActor
    static func install(_ model: AppModel) { observe(model) }

    @MainActor
    private static func observe(_ model: AppModel) {
        withObservationTracking {
            _ = model.noticeMessage
            _ = model.selection
        } onChange: { [weak model] in
            // onChange 在值改之前呼叫：下一輪主執行緒再讀新的值，順便重新註冊；model 不在了就停
            Task { @MainActor [weak model] in
                guard let model else { return }
                replace(model)
                observe(model)
            }
        }
    }

    @MainActor
    static func replace(_ model: AppModel) {
        // 取出並清掉：一次復原只用一次。提示是 nil、切到別場、對不上（回滾、別的提示）都只清不換
        guard let p = pending.exchange(nil), let message = model.noticeMessage,
              model.selection == p.meetingId, message == String(localized: "已復原：\(p.label)"), !debugOff.value else { return }
        model.noticeMessage = String(localized: "已復原：\(p.label)。這場合併時刪掉的聲音樣本不會回來。")
    }
}
