import Foundation

/// F24 接到 AppModel 的部分（fork design §F24.3）。跟 `ForkOutputRestart.swift` 分開：#27 的離線小程式只編那個檔，不用 AppModel
extension ForkOutputRestart {
    /// 啟動工作（`ForkStartup.install`，排在上游設好 `recorder.onFinished` 之後；REV-UF2 P3）：
    /// 錄音結束（上游 `stop()` 的 `cleanup()` 之後、開始失敗的 `abort`）時先讓閘門失效，再呼叫上游原本的回呼
    @MainActor
    static func install(_ model: AppModel) {
        guard !installed else { return }
        installed = true
        let upstream = model.recorder.onFinished
        model.recorder.onFinished = { result in
            MainActor.assumeIsolated { recordingEnded() }   // 上游的 onFinished 在主執行緒（Recorder 是 @MainActor）
            upstream?(result)
        }
    }
    @MainActor private static var installed = false
}
