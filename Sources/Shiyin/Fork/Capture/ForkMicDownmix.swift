import AVFoundation
import ObjectiveC

/// 多聲道收音降成單聲道（requirements F18、fork design §F18、DF25、DF26）。
/// `StreamConverter.convert` 開頭的接點（`// MA-FORK(F18)`）：AVAudioConverter 的 downmix 遇到 3 聲道以上輸出全是 0
/// （會議軟體在內建麥克風開語音處理時就是 3 聲道），所以超過 2 聲道時先在這裡變成單聲道；
/// 1、2 聲道原樣回傳同一個 buffer，後面的轉換跟以前一模一樣。
/// 有聲音的聲道平均；平均會互相抵消時（反相）改用一條穩定的有聲聲道，模式或聲道換了時淡入，不會爆音
enum ForkMicDownmix {
    #if DEBUG
    /// 失效對照（`maaudio downmix off`）：回到修正前，多聲道原樣交給 AVAudioConverter
    static let disabled = LockedValue(false)
    /// 抵消保護的失效對照（`maaudio downmix nocancel`）：一律平均
    static let cancelGuardDisabled = LockedValue(false)
    /// 淡入的失效對照（只給離線測試用）：換模式時直接切
    static let crossfadeDisabled = LockedValue(false)
    /// N 校正的失效對照（只給離線測試用）：比值不乘有聲聲道數（REV2-B1 之前的寫法）
    static let channelScaleDisabled = LockedValue(false)
    /// 格式重設的失效對照（只給離線測試用）：格式改變、回到 1／2 聲道時沿用之前的模式（REV2-B1 之前的寫法）
    static let formatResetDisabled = LockedValue(false)
    #endif

    /// 平均能量大於這個值的聲道算有聲音（約 -100 dBFS）
    static let silenceEnergy = 1e-10
    /// q = 混音能量 ÷（有聲聲道平均能量 ÷ 有聲聲道數）：互不相關約 1、同相是聲道數、反相才小於 1。
    /// 小於 toSingle 改用單一聲道、大於 toMix 回到平均，中間照上一個 buffer（滯後）
    static let toSingle = 0.4, toMix = 0.6
    /// 換成單一聲道的 log，同一個 converter 最多每幾秒一行
    static let switchLogInterval: TimeInterval = 5
    /// 換模式或換聲道時，這個 buffer 開頭淡入的樣本數
    static let fadeFrames = 256

    enum Mode: Equatable { case mix, channel(Int) }

    /// 每個 `StreamConverter`（麥克風、電腦聲音各一個）自己的狀態：模式、重用的格式和輸出 buffer、上次 log 的格式
    final class State: @unchecked Sendable {
        let lock = NSLock()
        var mode: Mode = .mix
        var started = false
        var monoFormat: AVAudioFormat?
        var output: AVAudioPCMBuffer?
        /// 上一個多聲道 buffer 的格式（聲道數、取樣率、樣本格式、interleaved、layout）；nil＝重新開始
        var formatKey: String?
        var lastSwitchLog: Date?
        var switches = 0
    }

    /// 狀態用 associated object 掛在 owner（StreamConverter）上：owner 釋放時狀態跟著釋放（REV2-B1 P3）
    private static let stateKey = UnsafeRawPointer(UnsafeMutablePointer<UInt8>.allocate(capacity: 1))
    private static let createLock = NSLock()

    static func state(for owner: AnyObject) -> State {
        createLock.withLock {
            if let existing = objc_getAssociatedObject(owner, stateKey) as? State { return existing }
            let created = State()
            objc_setAssociatedObject(owner, stateKey, created, .OBJC_ASSOCIATION_RETAIN)
            return created
        }
    }

    /// 只查、不建立
    private static func existingState(for owner: AnyObject) -> State? {
        objc_getAssociatedObject(owner, stateKey) as? State
    }

    private static func formatKey(_ format: AVAudioFormat) -> String {
        "\(format.channelCount)|\(format.sampleRate)|\(format.commonFormat.rawValue)|\(format.isInterleaved)|\(format.channelLayout.map { Int($0.layoutTag) } ?? -1)"
    }

    static func monoIfNeeded(_ buffer: AVAudioPCMBuffer, for owner: AnyObject) -> AVAudioPCMBuffer {
        let format = buffer.format
        let channels = Int(format.channelCount)
        #if DEBUG
        let resetOff = formatResetDisabled.value
        #else
        let resetOff = false
        #endif
        guard channels > 2 else {
            // 離開多聲道：之後回到多聲道一律重新判斷（只查、不建立狀態；buffer 原樣回傳）
            if !resetOff, let st = existingState(for: owner) { st.lock.withLock { st.formatKey = nil } }
            return buffer
        }
        #if DEBUG
        if disabled.value { return buffer }
        let guardOff = cancelGuardDisabled.value, fadeOff = crossfadeDisabled.value, scaleOff = channelScaleDisabled.value
        #else
        let guardOff = false, fadeOff = false, scaleOff = false
        #endif
        guard let read = reader(buffer) else { return buffer }   // 不支援的格式照原樣（不比修改前差）
        let st = state(for: owner)
        st.lock.lock()
        defer { st.lock.unlock() }

        // 重用單聲道的格式和輸出 buffer（取樣率變了、容量不夠才重建）
        if st.monoFormat?.sampleRate != format.sampleRate {
            st.monoFormat = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: format.sampleRate, channels: 1, interleaved: false)
            st.output = nil
        }
        guard let mono = st.monoFormat else { return buffer }
        if (st.output?.frameCapacity ?? 0) < buffer.frameLength {
            st.output = AVAudioPCMBuffer(pcmFormat: mono, frameCapacity: max(buffer.frameLength, 4096))
        }
        guard let out = st.output, let dst = out.floatChannelData?[0] else { return buffer }
        out.frameLength = buffer.frameLength
        let frames = Int(buffer.frameLength)
        // 格式改變（或從 1／2 聲道回來）：重新開始，不沿用舊的模式、聲道編號，也不拿舊格式的值淡入
        let key = formatKey(format)
        if st.formatKey != key {
            if !resetOff || st.formatKey == nil {
                if !resetOff { st.mode = .mix; st.started = false }
                log.info("downmix \(channels, privacy: .public) channels at \(Int(format.sampleRate), privacy: .public) Hz")
            }
            st.formatKey = key
        }

        // 每個聲道的平均能量、有聲音的聲道
        var energies = [Double](repeating: 0, count: channels)
        if frames > 0 {
            for c in 0..<channels {
                var e = 0.0
                for f in 0..<frames { let v = Double(read(c, f)); e += v * v }
                energies[c] = e / Double(frames)
            }
        }
        let active = (0..<channels).filter { energies[$0] > silenceEnergy }
        if active.isEmpty {
            for f in 0..<frames { dst[f] = 0 }
            st.started = true
            return out
        }

        // 先平均有聲音的聲道，量平均後剩多少能量
        let scale = 1 / Float(active.count)
        var mixEnergy = 0.0
        for f in 0..<frames {
            var sum: Float = 0
            for c in active { sum += read(c, f) }
            dst[f] = sum * scale
            mixEnergy += Double(dst[f]) * Double(dst[f])
        }
        mixEnergy /= Double(max(frames, 1))
        let activeEnergy = active.reduce(0.0) { $0 + energies[$1] } / Double(active.count)
        // 互不相關時 mix 的能量是 activeEnergy ÷ N：除以這個基準，q 只看聲道之間的相關（REV2-B1 P2-1）
        let ratio = scaleOff ? mixEnergy / activeEnergy : mixEnergy / (activeEnergy / Double(active.count))

        // 這個 buffer 用平均還是單一聲道
        let previous = st.mode
        var loudest = active[0]
        for c in active where energies[c] > energies[loudest] { loudest = c }   // 一樣大聲時取編號小的
        func stableChannel() -> Int {
            if case .channel(let i) = previous, active.contains(i), energies[i] >= energies[loudest] / 4 { return i }
            return loudest
        }
        var mode = previous
        if guardOff || active.count == 1 || ratio > toMix {
            mode = .mix
        } else if ratio < toSingle {
            mode = .channel(stableChannel())
        } else if case .channel = previous {
            mode = .channel(stableChannel())   // 滯後區間：維持單一聲道（必要時換成還有聲音的那條）
        }
        if case .channel(let k) = mode {
            for f in 0..<frames { dst[f] = read(k, f) }
        }

        // 模式或聲道換了：開頭淡入，從上一個模式算出的值換到新的值
        if mode != previous {
            st.switches += 1
            if case .channel(let k) = mode, st.lastSwitchLog.map({ Date().timeIntervalSince($0) >= switchLogInterval }) ?? true {
                log.info("downmix uses channel \(k, privacy: .public) of \(channels, privacy: .public) (channels cancel out when averaged)")
                st.lastSwitchLog = Date()
            }
            if st.started && !fadeOff {
                let n = min(fadeFrames, frames)
                for f in 0..<n {
                    let old: Float
                    switch previous {
                    case .mix:
                        var sum: Float = 0
                        for c in active { sum += read(c, f) }
                        old = sum * scale
                    case .channel(let i):
                        old = i < channels ? read(i, f) : 0
                    }
                    let w = Float(f + 1) / Float(n + 1)
                    dst[f] = old * (1 - w) + dst[f] * w
                }
            }
        }
        st.mode = mode
        st.started = true
        return out
    }

    #if DEBUG
    /// 離線測試、DEBUG 讀狀態用：這個 converter 目前的模式、換了幾次
    static func debugState(for owner: AnyObject) -> (mode: Mode, switches: Int) {
        let st = state(for: owner)
        return st.lock.withLock { (st.mode, st.switches) }
    }
    #endif

    /// (聲道, 樣本) → -1～1 的值。Float32、Int16、Int32 的 interleaved（資料都在第 0 個指標、間隔是聲道數）和 non-interleaved
    private static func reader(_ buffer: AVAudioPCMBuffer) -> ((Int, Int) -> Float)? {
        let n = Int(buffer.format.channelCount)
        let interleaved = buffer.format.isInterleaved
        switch buffer.format.commonFormat {
        case .pcmFormatFloat32:
            guard let p = buffer.floatChannelData else { return nil }
            return interleaved ? { c, f in p[0][f * n + c] } : { c, f in p[c][f] }
        case .pcmFormatInt16:
            guard let p = buffer.int16ChannelData else { return nil }
            return interleaved ? { c, f in Float(p[0][f * n + c]) / 32768 } : { c, f in Float(p[c][f]) / 32768 }
        case .pcmFormatInt32:
            guard let p = buffer.int32ChannelData else { return nil }
            return interleaved ? { c, f in Float(p[0][f * n + c]) / 2_147_483_648 } : { c, f in Float(p[c][f]) / 2_147_483_648 }
        default:
            return nil
        }
    }
}
