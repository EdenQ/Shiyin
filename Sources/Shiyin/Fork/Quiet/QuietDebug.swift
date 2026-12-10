#if DEBUG
import AppKit

/// F20 的 DEBUG 指令 `maquiet`（fork design §F20.2）
@MainActor
extension ForkDebug {
    static func quietRecording(_ args: [String], model: AppModel) -> Bool {
        guard args[0] == "maquiet" else { return false }
        let sub = args.count > 1 ? args[1] : ""
        switch sub {
        case "off", "on":   // maquiet off|on：off 是失效對照，錄音中照舊出聲
            ForkQuietRecording.disabled.value = sub == "off"
        case "dry":   // maquiet dry on|off：試跑，只記下、不真的出聲
            ForkQuietRecording.dryFlag.value = args.count > 2 && args[2] == "on"
        case "sound":   // maquiet sound <名稱>：主執行緒上 NSSound(named:)?.play()（截圖的 Pop 走同一個 play）
            if args.count > 2 { _ = NSSound(named: NSSound.Name(args[2]))?.play() }
        case "notify":   // maquiet notify <會議 id>：真的 Notifier.jobFinished（轉錄完成）
            if args.count > 2, let id = Int64(args[2]), let meeting = try? model.db.meeting(id) {
                let job = Job(meetingId: id, kind: .transcribe, status: .done)
                model.notifier.jobFinished(job, meeting: meeting, error: nil)
            }
        case "guard":   // maquiet guard off|on：失效對照，拿掉 -debugQuietPrompts 的出口防護（只記 real:*，不真的呼叫系統）
            ForkQuietFakeCenter.guardDisabled.value = args.count > 2 && args[2] == "off"
        case "early":   // maquiet early on|off：失效對照，改回修正前在 post 開頭判斷通知的聲音
            ForkQuietRecording.earlyDecision.value = args.count > 2 && args[2] == "on"
        case "center":   // maquiet center fake <authorized|notDetermined>|real|hold on|off|release：假通知中心（§F20.2）
            let op = args.count > 2 ? args[2] : ""
            switch op {
            case "fake": ForkQuietFakeCenter.set(args.count > 3 && args[3] == "notDetermined" ? .notDetermined : .authorized)
            case "real": ForkQuietFakeCenter.set(nil)
            case "hold": ForkQuietFakeCenter.hold = args.count > 3 && args[3] == "on"
            case "release": ForkQuietFakeCenter.release()
            default: log.error("unknown maquiet center command")
            }
        case "events":   // maquiet events <輸出.json>
            if args.count > 2 {
                write(["events": ForkQuietRecording.events, "dryRun": ForkQuietRecording.dryRun,
                       "disabled": ForkQuietRecording.disabled.value, "early": ForkQuietRecording.earlyDecision.value,
                       "fake": ForkQuietFakeCenter.status.value ?? -1, "hold": ForkQuietFakeCenter.hold,
                       "pending": ForkQuietFakeCenter.pendingCount], to: args[2])
            }
        case "clear":
            ForkQuietRecording.clearEvents()
        default:
            log.error("unknown maquiet command")
        }
        return true
    }
}
#endif

#if DEBUG
import UserNotifications
import ObjectiveC

/// F20 的假通知中心（DEBUG，fork design §F20.2）：通知走完 `Notifier.post` 的整條路（查權限、第一次授權、`add`），但都不碰系統。
/// 查權限照樣呼叫系統（不跳畫面）、權限狀態換成假的；`requestAuthorization` 不呼叫系統；`add` 只記下（`ForkQuietRecording` 的交換版本判斷）。
/// `hold` 開著時查權限、授權詢問的回覆先卡住，`release` 才放行，用來在等待中切換錄音狀態
@MainActor
enum ForkQuietFakeCenter {
    /// 假的權限狀態（`UNAuthorizationStatus` 的 rawValue）；nil 是沒開假通知中心
    nonisolated static let status = LockedValue<Int?>(nil)
    static var active: Bool { status.value != nil }
    static var hold = false
    /// `maquiet guard off`：失效對照，拿掉 `-debugQuietPrompts` 的出口防護
    nonisolated static let guardDisabled = LockedValue(false)
    private static var pending: [(step: String, fire: () -> Void, cancel: () -> Void)] = []
    static var pendingCount: Int { pending.count }
    private static var installed = false

    static func install() {
        guard !installed else { return }
        installed = true
        let pairs: [(AnyClass, Selector, Selector)] = [
            (UNUserNotificationCenter.self, #selector(UNUserNotificationCenter.getNotificationSettings(completionHandler:)),
             #selector(UNUserNotificationCenter.ma_fakeGetSettings(completionHandler:))),
            (UNUserNotificationCenter.self, #selector(UNUserNotificationCenter.requestAuthorization(options:completionHandler:)),
             #selector(UNUserNotificationCenter.ma_fakeRequestAuthorization(options:completionHandler:))),
            (UNNotificationSettings.self, #selector(getter: UNNotificationSettings.authorizationStatus),
             #selector(UNNotificationSettings.ma_fakeAuthorizationStatus)),
        ]
        for (cls, a, b): (AnyClass, Selector, Selector) in pairs {
            guard let m = class_getInstanceMethod(cls, a), let r = class_getInstanceMethod(cls, b) else {
                log.error("F20 fake center: \(NSStringFromSelector(a), privacy: .public) not found"); continue
            }
            method_exchangeImplementations(m, r)
        }
    }

    /// 切回真實（nil）時先清掉假狀態，再把卡住的回呼以取消完成（不丟掉：async 的呼叫要收尾）；
    /// 收尾的工作走到授權詢問、送出時由 `-debugQuietPrompts` 的出口防護攔下（`realExit`）
    static func set(_ value: UNAuthorizationStatus?) {
        status.value = value?.rawValue
        guard value == nil else { return }
        hold = false
        let held = pending
        pending.removeAll()
        for entry in held {
            ForkQuietRecording.record(kind: "center", name: "cancelled:\(entry.step)", sound: false)
            entry.cancel()
        }
    }

    static func gate(_ step: String, _ fire: @escaping () -> Void, cancel: @escaping () -> Void) {
        ForkQuietRecording.record(kind: "center", name: step, sound: false, stage: hold ? "held" : "pass")
        if hold { pending.append((step, fire, cancel)) } else { fire() }
    }

    static func release() {
        let held = pending
        pending.removeAll()
        held.forEach { $0.fire() }
    }

    static func added(_ request: UNNotificationRequest, _ completion: ((Error?) -> Void)?) {
        completion?(nil)
    }

    /// `-debugQuietPrompts` 的出口防護：假通知中心沒開、要交給真的系統（授權詢問、送出）之前。
    /// 回傳 true 表示攔下（呼叫端自己以取消／錯誤完成回呼）；quiet 沒開時回 false，照常交給系統
    nonisolated static func realExit(_ what: String) -> Bool {
        guard ForkDebugPrompts.quiet else { return false }
        let name = guardDisabled.value ? "real:\(what)" : "blocked:\(what)"   // guard off 時只記下「這裡會交給系統」，為了安全也不真的呼叫
        if Thread.isMainThread { MainActor.assumeIsolated { ForkQuietRecording.record(kind: "center", name: name, sound: false) } }
        else { DispatchQueue.main.async { MainActor.assumeIsolated { ForkQuietRecording.record(kind: "center", name: name, sound: false) } } }
        return true
    }

    static let blockedError = NSError(domain: "ForkQuietFakeCenter", code: 1,
                                      userInfo: [NSLocalizedDescriptionKey: "blocked by -debugQuietPrompts"])
}

extension UNUserNotificationCenter {
    @objc func ma_fakeGetSettings(completionHandler: @escaping (UNNotificationSettings) -> Void) {
        guard ForkQuietFakeCenter.status.value != nil else { return ma_fakeGetSettings(completionHandler: completionHandler) }
        ma_fakeGetSettings { settings in
            DispatchQueue.main.async {
                MainActor.assumeIsolated {
                    ForkQuietFakeCenter.gate("settings:\(settings.authorizationStatus.rawValue)",
                                             { completionHandler(settings) }, cancel: { completionHandler(settings) })
                }
            }
        }
    }

    @objc func ma_fakeRequestAuthorization(options: UNAuthorizationOptions, completionHandler: @escaping (Bool, Error?) -> Void) {
        guard ForkQuietFakeCenter.status.value != nil else {
            if ForkQuietFakeCenter.realExit("request") { return completionHandler(false, nil) }   // -debugQuietPrompts：不跳詢問
            return ma_fakeRequestAuthorization(options: options, completionHandler: completionHandler)
        }
        DispatchQueue.main.async {   // 不呼叫系統、不跳詢問：回答允許
            MainActor.assumeIsolated {
                ForkQuietFakeCenter.gate("request", {
                    ForkQuietFakeCenter.status.value = UNAuthorizationStatus.authorized.rawValue
                    completionHandler(true, nil)
                }, cancel: { completionHandler(false, nil) })
            }
        }
    }
}

extension UNNotificationSettings {
    @objc func ma_fakeAuthorizationStatus() -> UNAuthorizationStatus {
        if let raw = ForkQuietFakeCenter.status.value, let fake = UNAuthorizationStatus(rawValue: raw) { return fake }
        return ma_fakeAuthorizationStatus()
    }
}
#endif
