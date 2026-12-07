import Foundation
import Observation

/// 復原合併說話者時的提示（requirements F16.4、fork design §F16.4「復原的提示」）：
/// 上游 `undoSpeakerEdit` 的「已復原：<說明>」換成多一句「這場合併時刪掉的聲音樣本不會回來。」。
/// 不加接點：`ForkSpeakerUndo.finish`（既有接點）確定是合併時記下待換，這裡看 `AppModel.noticeMessage`，
/// 等於上游那一句才換（交易回滾時上游顯示錯誤訊息，對不上就不換）
enum ForkUndoNotice {
    struct Pending: Equatable {
        var meetingId: Int64
        var label: String
    }

    /// 由 `ForkSpeakerUndo.finish` 在資料庫交易裡設定（不在主執行緒保證之內，用鎖）
    static let pending = LockedValue<Pending?>(nil)
    /// DEBUG `malearn undonotice off`：失效對照，不換提示（fork design §F16.9 第 18 項）
    static let debugOff = LockedValue(false)

    @MainActor
    static func install(_ model: AppModel) { observe(model) }

    @MainActor
    private static func observe(_ model: AppModel) {
        withObservationTracking { _ = model.noticeMessage } onChange: {
            // onChange 在值改之前呼叫：下一輪主執行緒再讀新的值，順便重新註冊
            Task { @MainActor in
                replace(model)
                observe(model)
            }
        }
    }

    @MainActor
    static func replace(_ model: AppModel) {
        guard let p = pending.value, let message = model.noticeMessage else { return }
        pending.value = nil   // 只看復原後的下一句提示：對不上（回滾、別的提示）就丟掉，不留給之後
        guard model.selection == p.meetingId, message == String(localized: "已復原：\(p.label)"), !debugOff.value else { return }
        model.noticeMessage = String(localized: "已復原：\(p.label)。這場合併時刪掉的聲音樣本不會回來。")
    }
}
