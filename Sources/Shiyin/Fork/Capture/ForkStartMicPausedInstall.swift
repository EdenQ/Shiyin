import Foundation

/// F25 接到 AppModel、Recorder 的部分（fork design §F25.2、§F25.3）。跟 `ForkStartMicPaused.swift` 分開：#28 的離線小程式只編那個檔
extension ForkStartMicPaused {
    /// 設定開著（F25.1）。DEBUG 的 `mastartmic setting on|off` 只在記憶體蓋過（不寫 defaults）
    static var enabled: Bool {
        #if DEBUG
        if let value = debugSetting.value { return value }
        #endif
        return UserDefaults.standard.bool(forKey: key)
    }
    #if DEBUG
    static let debugSetting = LockedValue<Bool?>(nil)
    /// 失效對照：整個 F25 不做（上游的行為）
    static let debugOff = LockedValue(false)
    #endif

    /// 啟動工作（`ForkStartup.install`，排在上游設好 `recorder.onStarted`、`onFinished` 之後）
    @MainActor
    static func install(_ model: AppModel) {
        guard !installed else { return }
        installed = true
        let recorder = model.recorder
        decide.value = { [weak recorder] in
            MainActor.assumeIsolated {
                // isRecording 在 Recorder.begin 把音源都開了之後才設：false 表示這是一場錄音開始的那一次
                guard let recorder, !recorder.isRecording else { return nil }
                #if DEBUG
                if debugOff.value { return false }
                #endif
                return enabled && recorder.source == "both"
            }
        }
        let started = recorder.onStarted
        recorder.onStarted = { [weak recorder] in
            // 先交給上游的暫停（writer 寫 0、micPaused、micPauses 從 elapsed = 0 開始），再放開擋住，中間沒有空隙
            if let hold = armed.exchange(nil) {
                MainActor.assumeIsolated { recorder?.setMicPaused(true) }
                hold.release()
                log.info("F25: microphone paused from the start")
            }
            started?()
        }
        let finished = recorder.onFinished
        recorder.onFinished = { result in
            armed.exchange(nil)?.release()   // 開始失敗（abort）時沒有 onStarted：不帶到下一場
            finished?(result)
        }
    }
    @MainActor private static var installed = false
}
