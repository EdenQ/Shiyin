import AVFoundation

/// 多聲道收音降成單聲道（requirements F18、fork design §F18）。
/// `StreamConverter.convert` 開頭的接點（`// MA-FORK(F18)`）：AVAudioConverter 的 downmix 遇到 3 聲道以上輸出全是 0
/// （會議軟體在內建麥克風開語音處理時就是 3 聲道），所以超過 2 聲道時先在這裡把有聲音的聲道平均成單聲道；
/// 1、2 聲道原樣回傳同一個 buffer，後面的轉換跟以前一模一樣
enum ForkMicDownmix {
    #if DEBUG
    /// 失效對照（`maaudio downmix off`）：回到修正前，多聲道原樣交給 AVAudioConverter
    static let disabled = LockedValue(false)
    #endif

    /// 平均能量大於這個值的聲道算有聲音（約 -100 dBFS）
    static let silenceEnergy = 1e-10

    static func monoIfNeeded(_ buffer: AVAudioPCMBuffer) -> AVAudioPCMBuffer {
        let format = buffer.format
        let channels = Int(format.channelCount)
        guard channels > 2 else { return buffer }
        #if DEBUG
        if disabled.value { return buffer }
        #endif
        guard let read = reader(buffer),
              let mono = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: format.sampleRate, channels: 1, interleaved: false),
              let out = AVAudioPCMBuffer(pcmFormat: mono, frameCapacity: max(buffer.frameLength, 1)),
              let dst = out.floatChannelData?[0] else { return buffer }   // 不支援的格式照原樣（不比修改前差）
        let frames = Int(buffer.frameLength)
        out.frameLength = buffer.frameLength
        // 有聲音的聲道：語音處理多出來的聲道可能是空的，全部平均會讓音量掉成 1/N
        let active = (0..<channels).filter { c in
            guard frames > 0 else { return false }
            var energy = 0.0
            for f in 0..<frames { let v = Double(read(c, f)); energy += v * v }
            return energy / Double(frames) > silenceEnergy
        }
        if active.isEmpty {
            for f in 0..<frames { dst[f] = 0 }
            return out
        }
        let scale = 1 / Float(active.count)
        for f in 0..<frames {
            var sum: Float = 0
            for c in active { sum += read(c, f) }
            dst[f] = sum * scale
        }
        return out
    }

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
