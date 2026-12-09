#if DEBUG
import Foundation

/// F19 的 DEBUG 指令 `masubprocess`（fork design §F19.3）
@MainActor
extension ForkDebug {
    static func subprocess(_ args: [String], model: AppModel) -> Bool {
        guard args[0] == "masubprocess" else { return false }
        switch args.count > 1 ? args[1] : "" {
        case "off", "on":   // masubprocess off|on：off 是失效對照，Subprocess.run 走上游原本的寫法（修正前）
            ForkSubprocess.disabled.value = args[1] == "off"
        default:
            log.error("unknown masubprocess command")
        }
        return true
    }
}
#endif
