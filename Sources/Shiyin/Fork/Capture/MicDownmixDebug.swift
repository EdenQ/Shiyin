#if DEBUG
import AVFoundation

/// F18 的 DEBUG 指令 `maaudio`（fork design §F18.3）
@MainActor
extension ForkDebug {
    static func micDownmix(_ args: [String], model: AppModel) -> Bool {
        guard args[0] == "maaudio" else { return false }
        guard args.count > 2, args[1] == "downmix" else { log.error("unknown maaudio command"); return true }
        switch args[2] {
        case "off", "on":   // maaudio downmix off|on：off 是失效對照，多聲道原樣交給 AVAudioConverter（修正前）
            ForkMicDownmix.disabled.value = args[2] == "off"
        case "nocancel", "cancel":   // maaudio downmix nocancel|cancel：nocancel 是抵消保護的失效對照，一律平均（REV-B1）
            ForkMicDownmix.cancelGuardDisabled.value = args[2] == "nocancel"
        default:   // maaudio downmix <音檔> <輸出.json>：把多聲道音檔一段一段交給真的 StreamConverter，回報輸出
            guard args.count > 3 else { break }
            write(downmixFile(URL(fileURLWithPath: args[2])), to: args[3])
        }
        return true
    }

    private static func downmixFile(_ url: URL) -> [String: Any] {
        guard let file = try? AVAudioFile(forReading: url),
              let buffer = AVAudioPCMBuffer(pcmFormat: file.processingFormat, frameCapacity: 4096) else { return ["error": "open"] }
        let converter = StreamConverter()
        var count = 0, peak: Float = 0
        while (try? file.read(into: buffer, frameCount: 4096)) != nil, buffer.frameLength > 0 {
            let samples = converter.convert(buffer)
            count += samples.count
            peak = max(peak, samples.map { abs($0) }.max() ?? 0)
        }
        let format = file.processingFormat
        return ["channels": format.channelCount, "sampleRate": format.sampleRate, "interleaved": format.isInterleaved,
                "layout": format.channelLayout.map { Int($0.layoutTag) } ?? -1, "frames": file.length,
                "samples": count, "peak": peak, "disabled": ForkMicDownmix.disabled.value,
                "cancelGuardDisabled": ForkMicDownmix.cancelGuardDisabled.value,
                "switches": ForkMicDownmix.debugState(for: converter).switches]
    }
}
#endif
