import Foundation

/// 只有輸出變了時麥克風重開的退避（fork design §F24.2，requirements F24；上游 GitHub #37、#34，UPFIX B2）。
/// 每個麥克風音源一份，在主執行緒用。時間是單調時鐘的秒數（`ProcessInfo.systemUptime`）。
/// 只用 Foundation（和 DEBUG 的 `LockedValue`），check.sh #27 直接拿這個檔編成小程式、用模擬的時間驗證。
/// 依問題描述自己寫，不看上游 5.5.1 以後（AGPL）的程式
struct ForkOutputRestartPolicy {
    /// 算幾次的時間範圍
    static let window = 60.0
    /// 範圍內前幾次照舊馬上交給上游（上游再等 0.3 秒重開）
    static let free = 3
    /// 之後每次等多久：第 4 次 1 秒，第 5 次起 2 秒（上限）
    static let holds = [1.0]
    static let maxHold = 2.0
    /// 交給上游後這段時間內的重複通知不另外交（上游的 0.3 秒還沒到，引擎本來就停著）
    static let coalesce = 0.3

    #if DEBUG
    /// 失效對照：每個通知都照原樣交給上游（上游的行為；`maoutput off`、check #27）
    static let disabled = LockedValue(false)
    #endif

    enum Action: Equatable {
        /// 馬上交給上游
        case forward
        /// 先等，到 `until` 再交給上游（呼叫的人排計時器，到點呼叫 `fire`）
        case hold(until: Double)
        /// 併進正在等的那一次，等待時間不變
        case joined(until: Double)
        /// 剛交給上游，不另外交
        case dropped
    }

    /// 範圍內交給上游的「只有輸出變了」的重開
    private(set) var restarts: [Double] = []
    /// 最後一次交給上游（含算次數的）
    private(set) var lastForward = -Double.infinity
    /// 正在等的那一次什麼時候交給上游
    private(set) var holdUntil: Double?

    /// 收到「只有輸出變了」（`counted` 是 false）
    mutating func output(at t: Double) -> Action {
        #if DEBUG
        if Self.disabled.value { return .forward }
        #endif
        restarts.removeAll { t - $0 >= Self.window }
        if let holdUntil { return .joined(until: holdUntil) }
        if t - lastForward < Self.coalesce { return .dropped }
        let n = restarts.count
        if n < Self.free {
            restarts.append(t)
            lastForward = t
            return .forward
        }
        let wait = n - Self.free < Self.holds.count ? Self.holds[n - Self.free] : Self.maxHold
        let until = t + min(wait, Self.maxHold)
        holdUntil = until
        return .hold(until: until)
    }

    /// 等的時間到了，交給上游
    mutating func fire(at t: Double) {
        holdUntil = nil
        restarts.append(t)
        lastForward = t
    }

    /// 收到算次數的（`counted` 是 true）：取消正在等的，照原樣交給上游。回傳原本有沒有在等（呼叫的人取消計時器）
    @discardableResult
    mutating func counted(at t: Double) -> Bool {
        let wasHolding = holdUntil != nil
        holdUntil = nil
        lastForward = t
        return wasHolding
    }

    /// 這一場結束、下一場開始：正在等的不要了
    mutating func cancel() {
        holdUntil = nil
    }
}
