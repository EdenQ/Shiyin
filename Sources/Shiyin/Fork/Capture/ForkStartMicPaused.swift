import Foundation

/// 開始錄音時先暫停麥克風（fork design §F25.2）：只用 Foundation，#28 的離線小程式直接編這個檔。
/// - 麥克風音源第一次讀 `deviceUID`（上游 `start()` 的第一行，引擎還沒開）時，`@ForkMicUID` 呼叫 `Slot.prepareOnce`：
///   這場要從 0 秒起暫停（`decide` 回 true）就把音源的 `onSamples` 包一層，「擋住」時送同樣長度的 0。
///   這時還沒有別的執行緒讀 `onSamples`（同 §F24.3），之後閉包不再換，只讀旗標。
/// - `onStarted` 時（`ForkStartMicPausedInstall`）先交給上游的暫停（`setMicPaused(true)`），再 `release()` 放開
enum ForkStartMicPaused {
    /// 設定鍵（F25.1，預設關）
    static let key = "maStartMicPaused"

    /// 第一次讀 UID 時問：nil 是「不是一場錄音開始的那一次」（不動 `armed`）；false 是開始但不擋；true 是擋。
    /// 只在主執行緒呼叫。`install` 設成看設定和 `Recorder`；離線小程式直接設
    static let decide = LockedValue<(() -> Bool?)?>(nil)
    /// 這場開始時擋住的那一個：`onStarted` 交給上游的暫停後放開、清掉；`onFinished` 也清掉
    static let armed = LockedValue<Hold?>(nil)

    #if DEBUG
    /// 失效對照：判斷要擋也不包 `onSamples`（只剩 `onStarted` 的暫停，開頭會漏一點）
    static let holdDisabled = LockedValue(false)
    /// 最後一個擋住的（`mastartmic state` 看擋了多少樣本）
    static let debugLastHold = LockedValue<Hold?>(nil)
    /// 判斷要擋之後、開始收音之前，立刻從這個音源送一段非零的樣本（1600 個＝0.1 秒、振幅 0.25 的 1 kHz 正弦波，壓成 AAC 也留得住）：
    /// 固定在 `onStarted` 之前到 writer，不靠模擬錄音解碼的快慢（#28 確定測得到擋住）
    static let debugEarlySamples = LockedValue(false)
    static let debugEarlyCount = 1600
    #endif

    /// 一場錄音開始時擋住的麥克風
    final class Hold: @unchecked Sendable {
        private let active = LockedValue(true)
        /// 擋成 0 的樣本數
        let zeroed = LockedValue(0)
        var isActive: Bool { active.value }
        func release() { active.value = false }

        /// 包過的 `onSamples` 呼叫：擋住時換成同樣長度的 0（時間照樣往前走）
        func pass(_ samples: [Float]) -> [Float] {
            guard active.value else { return samples }
            zeroed.value += samples.count
            return [Float](repeating: 0, count: samples.count)
        }
    }

    /// 每個麥克風音源一個（在 `@ForkMicUID` 裡）：只判斷一次
    final class Slot: @unchecked Sendable {
        private let lock = NSLock()
        private var done = false

        func prepareOnce(_ source: some MicrophoneInput) {
            let held: Bool = lock.withLock {
                // 錄音的音源：Recorder.begin 先設 onInterruption 才 start()；試錄聲音不設，不擋、之後讀時再看
                guard !done, source.onInterruption != nil else { return false }
                done = true
                // 一場錄音開始的那一次在主執行緒（Recorder.begin）；背景佇列是錄音中的重新連接
                guard Thread.isMainThread, let decide = ForkStartMicPaused.decide.value, let hold = decide() else { return false }
                guard hold else {
                    ForkStartMicPaused.armed.value = nil
                    return false
                }
                let created = Hold()
                ForkStartMicPaused.armed.value = created
                #if DEBUG
                ForkStartMicPaused.debugLastHold.value = created
                if ForkStartMicPaused.holdDisabled.value {
                    log.info("F25: microphone hold disabled (debug)")
                    return true
                }
                #endif
                let upstream = source.onSamples
                source.onSamples = { samples in upstream?(created.pass(samples)) }
                log.info("F25: microphone held from the start")
                return true
            }
            #if DEBUG
            // 鎖外送：onSamples 會進 writer 自己的鎖
            if held, ForkStartMicPaused.debugEarlySamples.value {
                source.onSamples?((0..<ForkStartMicPaused.debugEarlyCount).map { 0.25 * sin(2 * Float.pi * 1000 * Float($0) / 16000) })
            }
            #else
            _ = held
            #endif
        }
    }
}
