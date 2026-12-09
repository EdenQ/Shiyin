import AVFoundation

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
    #endif

    /// 平均能量大於這個值的聲道算有聲音（約 -100 dBFS）
    static let silenceEnergy = 1e-10
    /// 混音能量 / 有聲聲道平均能量：小於 toSingle 改用單一聲道、大於 toMix 回到平均，中間照上一個 buffer（滯後）
    static let toSingle = 0.2, toMix = 0.3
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
        var logged: (channels: Int, rate: Double) = (0, 0)
        var switches = 0
    }

    private static let tableLock = NSLock()
    nonisolated(unsafe) private static let states = NSMapTable<AnyObject, State>.weakToStrongObjects()

    static func state(for owner: AnyObject) -> State {
        tableLock.withLock {
            if let existing = states.object(forKey: owner) { return existing }
            let created = State()
            states.setObject(created, forKey: owner)
            return created
        }
    }

    static func monoIfNeeded(_ buffer: AVAudioPCMBuffer, for owner: AnyObject) -> AVAudioPCMBuffer {
        let format = buffer.format
        let channels = Int(format.channelCount)
        guard channels > 2 else { return buffer }
        #if DEBUG
        if disabled.value { return buffer }
        let guardOff = cancelGuardDisabled.value, fadeOff = crossfadeDisabled.value
        #else
        let guardOff = false, fadeOff = false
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
        if st.logged.channels != channels || st.logged.rate != format.sampleRate {
            log.info("downmix \(channels, privacy: .public) channels at \(Int(format.sampleRate), privacy: .public) Hz")
            st.logged = (channels, format.sampleRate)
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
        let ratio = mixEnergy / activeEnergy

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
            if case .channel(let k) = mode {
                log.info("downmix uses channel \(k, privacy: .public) of \(channels, privacy: .public) (channels cancel out when averaged)")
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
