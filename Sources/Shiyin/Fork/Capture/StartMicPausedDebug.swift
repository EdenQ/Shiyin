#if DEBUG
import Foundation

/// F25 的 DEBUG 指令 `mastartmic`（fork design §F25.5）
@MainActor
extension ForkDebug {
    static func startMicPaused(_ args: [String], model: AppModel) -> Bool {
        guard args[0] == "mastartmic" else { return false }
        let sub = args.count > 1 ? args[1] : ""
        switch sub {
        case "setting":   // mastartmic setting on|off|default：只在記憶體蓋過設定（不寫 defaults）
            let value = args.count > 2 ? args[2] : "default"
            ForkStartMicPaused.debugSetting.value = value == "on" ? true : value == "off" ? false : nil
        case "off", "on":   // mastartmic off|on：off 是失效對照，整個 F25 不做（上游的行為）
            ForkStartMicPaused.debugOff.value = sub == "off"
        case "hold":   // mastartmic hold off|on：off 是失效對照，不擋開頭、只在 onStarted 暫停
            ForkStartMicPaused.holdDisabled.value = args.count > 2 && args[2] == "off"
        case "early":   // mastartmic early on|off：要擋時先從麥克風送 0.1 秒非零樣本（固定在 onStarted 之前，#28）
            ForkStartMicPaused.debugEarlySamples.value = args.count > 2 && args[2] == "on"
        case "state":   // mastartmic state <輸出.json>
            guard args.count > 2 else { log.error("mastartmic state <out>"); return true }
            let hold = ForkStartMicPaused.debugLastHold.value
            write(["enabled": ForkStartMicPaused.enabled, "off": ForkStartMicPaused.debugOff.value,
                   "holdDisabled": ForkStartMicPaused.holdDisabled.value, "early": ForkStartMicPaused.debugEarlySamples.value,
                   "armed": ForkStartMicPaused.armed.value != nil,
                   "last": hold.map { ["active": $0.isActive, "zeroed": $0.zeroed.value] as [String: Any] } ?? [:],
                   "recording": model.recorder.isRecording, "micPaused": model.recorder.micPaused,
                   "micPauses": model.recorder.micPauses.map { ["start": $0.start, "end": $0.end ?? -1] }],
                  to: args[2])
        default:
            log.error("unknown mastartmic command")
        }
        return true
    }
}
#endif
