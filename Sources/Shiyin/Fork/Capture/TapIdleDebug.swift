#if DEBUG
import Foundation

/// F22 的 DEBUG 指令 `matapidle`（fork design §F22.2）
@MainActor
extension ForkDebug {
    static func tapIdle(_ args: [String], model: AppModel) -> Bool {
        guard args[0] == "matapidle" else { return false }
        let sub = args.count > 1 ? args[1] : ""
        let flag = args.count > 2 ? args[2] : ""
        switch sub {
        case "off", "on":   // matapidle off|on：off 是失效對照，回到上游（3 秒沒資料就算中斷）
            ForkTapIdle.disabled.value = sub == "off"
        case "silent":   // matapidle silent on|off：判斷時把電腦聲音當成從這次連接開始都沒收到資料（擷取還沒開始送）
            ForkTapIdle.simulateSilent.value = flag == "on"
        case "playing":   // matapidle playing on|off|auto：保底用的「別的程式在播放」固定成有、沒有，或照真的查
            ForkTapIdle.forcePlaying.value = flag == "on" ? true : flag == "off" ? false : nil
        case "state":   // matapidle state <輸出.json>
            guard args.count > 2 else { log.error("matapidle state <out>"); return true }
            write(["fork": ForkTapIdle.debugInfo, "disabled": ForkTapIdle.disabled.value, "silent": ForkTapIdle.simulateSilent.value,
                   "recording": model.recorder.isRecording, "deviceWarning": model.recorder.deviceWarning ?? "",
                   "restarts": model.recorder.restartInfo, "probeNow": ForkTapIdle.queryOthersPlaying().map { $0 ? "playing" : "silent" } ?? "unknown"],
                  to: args[2])
        default:
            log.error("unknown matapidle command")
        }
        return true
    }
}
#endif
