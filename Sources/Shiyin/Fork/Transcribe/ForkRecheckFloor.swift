import Foundation

/// F23：短句再確認（上游 R34、design §6.3.2）加最低相似度（fork design §F23、DF32）。
/// 上游只看「最像的另一位比目前的說話者像 0.15 以上」就改；fork 另外要求最像的那一位相似度 ≥ `floor`，
/// 跟誰都不像的短句維持說話者辨識的結果（使用者的會議 44：0.226 比 0.076 被改錯人）。
/// 接點：`SpeakerRecheck.refine` 的 `guard`（`// MA-FORK(F23)`）。依問題描述自己寫（上游 5.5.1 起是 AGPL）
enum ForkRecheckFloor {
    /// 最低相似度：R34FLOOR 評估（§F23.2）AMI 兩場改錯 9 → 3、改對 42 → 37、正確率最高
    static let floor = 0.3

    #if DEBUG
    /// 失效對照（check.sh #26）：true 時不看下限，回到上游
    static let disabled = LockedValue(false)
    #endif

    /// score：這一句跟最像的另一位說話者的相似度
    static func allows(_ score: Double) -> Bool {
        #if DEBUG
        if disabled.value { return true }
        #endif
        return score >= floor
    }
}
