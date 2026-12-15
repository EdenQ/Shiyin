#if DEBUG
import Foundation

/// F24 的 DEBUG 指令 `maoutput`（fork design §F24.4）
@MainActor
extension ForkDebug {
    static func outputRestart(_ args: [String], model: AppModel) -> Bool {
        guard args[0] == "maoutput" else { return false }
        let sub = args.count > 1 ? args[1] : ""
        switch sub {
        case "off", "on":   // maoutput off|on：off 是失效對照，每個通知照原樣交給上游（上游的行為）
            ForkOutputRestartPolicy.disabled.value = sub == "off"
        case "stopguard":   // maoutput stopguard off|on：off 是失效對照，停止錄音時不讓閘門失效（REV-UF2 P3）
            ForkOutputRestart.stopGuardDisabled.value = args.count > 2 && args[2] == "off"
        case "fire":   // maoutput fire <次數> <間隔秒數>：在背景執行緒對最新接上的麥克風音源送「只有輸出變了」（onInterruption(false)）
            let times = args.count > 2 ? Int(args[2]) ?? 1 : 1
            let interval = args.count > 3 ? Double(args[3]) ?? 0.5 : 0.5
            guard let source = ForkOutputRestart.debugSource.value.source else { log.error("maoutput fire: no source"); return true }
            let box = ForkOutputRestart.WeakSource(source)
            DispatchQueue.global().async {
                for i in 0..<max(0, times) {
                    if i > 0 { Thread.sleep(forTimeInterval: interval) }
                    box.source?.onInterruption?(false)
                }
            }
        case "state":   // maoutput state <輸出.json>
            guard args.count > 2 else { log.error("maoutput state <out>"); return true }
            let gate = ForkOutputRestart.current.value.gate
            write(["installed": gate != nil, "disabled": ForkOutputRestartPolicy.disabled.value,
                   "fork": gate?.debugInfo ?? [:], "last": ForkOutputRestart.debugLastGate.value?.debugInfo ?? [:],
                   "stopGuardDisabled": ForkOutputRestart.stopGuardDisabled.value, "recording": model.recorder.isRecording,
                   "deviceWarning": model.recorder.deviceWarning ?? "", "restarts": model.recorder.restartInfo,
                   "capture": model.recorder.captureInfo],
                  to: args[2])
        default:
            log.error("unknown maoutput command")
        }
        return true
    }
}
#endif
