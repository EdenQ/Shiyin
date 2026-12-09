import AppKit
import ObjectiveC
import UserNotifications

/// F20：錄音中 app 不出聲（fork design §F20、DF28）。錄音中（含暫停麥克風）不播提示音、通知不帶聲音，畫面回饋照舊。
/// 不新增接點：通知走 `Notifier.post` 既有的一行接點；`NSSound` 的 `play` 在啟動工作裡換成 fork 的版本；
/// `NSBeep`（只有一個音源時按 ⌃⌥⌘M 的錯誤提示音）換不掉，改包 `GlobalHotKey.shared.onMic`。依問題描述自己寫（上游 5.5.1 起是 AGPL）
@MainActor
enum ForkQuietRecording {
    /// DEBUG `maquiet off`：失效對照，錄音中照舊出聲
    nonisolated static let disabled = LockedValue(false)

    /// 現在要不要安靜：錄音中（含暫停麥克風），而且沒有關掉
    static var silencing: Bool { !disabled.value && recording }
    /// 錄音中（含暫停麥克風）。用 install 記下的 model，不碰 `AppModel.shared`（AppModel 初始化中讀它會卡住）
    static var recording: Bool { model?.recorder.isRecording ?? false }

    private static weak var model: AppModel?
    private static var installed = false

    /// 啟動工作（`ForkStartup.install`，排在上游設好 `GlobalHotKey` 的動作之後）
    static func install(_ model: AppModel) {
        guard !installed else { return }
        installed = true
        self.model = model
        swizzlePlay()
        let upstream = GlobalHotKey.shared.onMic
        GlobalHotKey.shared.onMic = { [weak model] in
            guard let model else { return }
            // 上游：錄音中只有一個音源時 NSSound.beep() 然後不做事（design §F20.1）。錄音中不響，照樣不做事
            if model.recorder.isRecording, !model.recorder.canPauseMic {
                let quiet = silencing
                record(kind: "beep", name: "beep", sound: !quiet)
                if !quiet && !dryRun { NSSound.beep() }
                return
            }
            upstream?()
        }
    }

    /// `Notifier.post` 的接點：錄音中拿掉聲音，其他欄位不變；DEBUG 的 `-debugQuietPrompts` 時記下後回 nil（不發）
    static func notification(_ content: UNNotificationContent) -> UNNotificationContent? {
        var out = content
        if content.sound != nil, silencing, let copy = content.mutableCopy() as? UNMutableNotificationContent {
            copy.sound = nil
            out = copy
        }
        record(kind: "notification", name: out.title, sound: out.sound != nil)
        return ForkDebugPrompts.quiet ? nil : out
    }

    // MARK: NSSound

    private static func swizzlePlay() {
        guard let original = class_getInstanceMethod(NSSound.self, #selector(NSSound.play)),
              let replacement = class_getInstanceMethod(NSSound.self, #selector(NSSound.ma_quietPlay)) else {
            log.error("F20: NSSound.play not found; sounds stay as upstream")
            return
        }
        method_exchangeImplementations(original, replacement)
    }

    /// 換過的 `play` 會呼叫這裡決定：回傳 true 表示照原本的播
    nonisolated static func shouldPlay(_ sound: NSSound) -> Bool {
        guard Thread.isMainThread else { return true }   // app 裡的提示音都在主執行緒；其他的照原樣，不跨執行緒讀錄音狀態
        return MainActor.assumeIsolated {
            let quiet = silencing
            record(kind: "sound", name: sound.name ?? "?", sound: !quiet)
            return !quiet && !dryRun
        }
    }

    // MARK: DEBUG 的試跑與紀錄（fork design §F20.2）

    #if DEBUG
    nonisolated static let dryFlag = LockedValue(false)
    static var dryRun: Bool { dryFlag.value || UserDefaults.standard.bool(forKey: "maDebugDrySounds") }
    private(set) static var events: [[String: Any]] = []
    static func clearEvents() { events.removeAll() }
    private static func record(kind: String, name: String, sound: Bool) {
        events.append(["kind": kind, "name": name, "recording": recording,
                       "micPaused": model?.recorder.micPaused ?? false, "sound": sound,
                       "actuallyPlayed": sound && !dryRun && kind != "notification", "disabled": disabled.value])
        if events.count > 200 { events.removeFirst(events.count - 200) }
    }
    #else
    static var dryRun: Bool { false }
    private static func record(kind: String, name: String, sound: Bool) {}
    #endif
}

extension NSSound {
    /// F20：跟 `play` 交換實作。這裡呼叫 `ma_quietPlay()` 其實是原本的 `play`
    @objc func ma_quietPlay() -> Bool {
        guard ForkQuietRecording.shouldPlay(self) else { return false }
        return ma_quietPlay()
    }
}
