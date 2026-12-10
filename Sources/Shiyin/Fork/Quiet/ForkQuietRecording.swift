import AppKit
import ObjectiveC
import UserNotifications

/// F20：錄音中 app 不出聲（fork design §F20、DF28）。錄音中（含暫停麥克風）不播提示音、通知不帶聲音，畫面回饋照舊。
/// 不新增接點：通知在交給系統的那一刻（`UNUserNotificationCenter` 的 `add` 換成 fork 的版本）依當下錄音狀態判斷，
/// `Notifier.post` 既有的一行接點只留 DEBUG 的 `-debugQuietPrompts`；`NSSound` 的 `play` 在啟動工作裡換成 fork 的版本；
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
        swizzle(NSSound.self, #selector(NSSound.play), #selector(NSSound.ma_quietPlay))
        swizzle(UNUserNotificationCenter.self, #selector(UNUserNotificationCenter.add(_:withCompletionHandler:)),
                #selector(UNUserNotificationCenter.ma_quietAdd(_:withCompletionHandler:)))
        #if DEBUG
        ForkQuietFakeCenter.install()
        #endif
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

    /// `Notifier.post` 的接點（查權限之前）：DEBUG 的 `-debugQuietPrompts` 時記下「如果現在交出」的判斷後回 nil（不查權限、不發）。
    /// 帶不帶聲音不在這裡決定：`post` 之後還要等查權限、第一次授權，可能跨過錄音起訖，交給系統時（`submitting`）才判斷
    static func notification(_ content: UNNotificationContent) -> UNNotificationContent? {
        #if DEBUG
        let quiet = ForkDebugPrompts.quiet && !ForkQuietFakeCenter.active
        if earlyDecision.value {   // 失效對照：修正前在這裡就決定
            let out = stripped(content) ?? content
            if quiet { record(kind: "notification", name: out.title, sound: out.sound != nil, stage: "post") }
            return quiet ? nil : out
        }
        if quiet {
            record(kind: "notification", name: content.title, sound: content.sound != nil && !silencing, stage: "post")
            return nil
        }
        #endif
        return content
    }

    /// 交給系統的那一刻（換過的 `add`，主執行緒）：錄音中拿掉聲音，其他欄位、identifier、trigger 不變
    static func submitting(_ request: UNNotificationRequest) -> UNNotificationRequest {
        var out = request
        if !early, let copy = stripped(request.content) {
            out = UNNotificationRequest(identifier: request.identifier, content: copy, trigger: request.trigger)
        }
        let id = (out.content.userInfo["meetingId"] as? NSNumber)?.int64Value ?? 0
        record(kind: "notification", name: "\(out.content.title)#\(id)", sound: out.content.sound != nil, stage: "add")
        return out
    }

    /// 錄音中、內容有聲音時回傳只設 `sound = nil` 的複本；其他情形 nil
    private static func stripped(_ content: UNNotificationContent) -> UNNotificationContent? {
        guard content.sound != nil, silencing, let copy = content.mutableCopy() as? UNMutableNotificationContent else { return nil }
        copy.sound = nil
        return copy
    }

    // MARK: 交換實作

    private static func swizzle(_ cls: AnyClass, _ original: Selector, _ replacement: Selector) {
        guard let a = class_getInstanceMethod(cls, original), let b = class_getInstanceMethod(cls, replacement) else {
            log.error("F20: \(NSStringFromSelector(original), privacy: .public) not found; stays as upstream")
            return
        }
        method_exchangeImplementations(a, b)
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
    /// `maquiet early on`：失效對照，改回修正前在 `post` 開頭判斷、交出時不再判斷
    nonisolated static let earlyDecision = LockedValue(false)
    static var early: Bool { earlyDecision.value }
    static var dryRun: Bool { dryFlag.value || UserDefaults.standard.bool(forKey: "maDebugDrySounds") }
    private(set) static var events: [[String: Any]] = []
    static func clearEvents() { events.removeAll() }
    static func record(kind: String, name: String, sound: Bool, stage: String = "") {
        events.append(["kind": kind, "name": name, "stage": stage, "recording": recording,
                       "micPaused": model?.recorder.micPaused ?? false, "sound": sound,
                       "actuallyPlayed": sound && !dryRun && kind != "notification", "disabled": disabled.value])
        if events.count > 200 { events.removeFirst(events.count - 200) }
    }
    #else
    static var dryRun: Bool { false }
    static var early: Bool { false }
    private static func record(kind: String, name: String, sound: Bool, stage: String = "") {}
    #endif
}

extension NSSound {
    /// F20：跟 `play` 交換實作。這裡呼叫 `ma_quietPlay()` 其實是原本的 `play`
    @objc func ma_quietPlay() -> Bool {
        guard ForkQuietRecording.shouldPlay(self) else { return false }
        return ma_quietPlay()
    }
}

extension UNUserNotificationCenter {
    /// F20：跟 `add(_:withCompletionHandler:)` 交換實作（async 的 `add` 也是同一個方法）。這裡呼叫 `ma_quietAdd` 其實是原本的 `add`
    @objc func ma_quietAdd(_ request: UNNotificationRequest, withCompletionHandler completion: ((Error?) -> Void)?) {
        let submit = { @MainActor in
            let out = ForkQuietRecording.submitting(request)
            #if DEBUG
            if ForkQuietFakeCenter.active { ForkQuietFakeCenter.added(out, completion); return }   // 假通知中心：不交給系統
            if ForkQuietFakeCenter.realExit("add") { completion?(ForkQuietFakeCenter.blockedError); return }   // -debugQuietPrompts：不發到畫面
            #endif
            self.ma_quietAdd(out, withCompletionHandler: completion)
        }
        if Thread.isMainThread { MainActor.assumeIsolated { submit() } }
        else { DispatchQueue.main.async { MainActor.assumeIsolated { submit() } } }   // 錄音狀態在主執行緒上讀
    }
}
