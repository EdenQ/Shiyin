#if DEBUG
import Foundation

/// F17 的 DEBUG 指令 `maimport`（fork design §F17.4）
@MainActor
extension ForkDebug {
    static func importGuard(_ args: [String], model: AppModel) -> Bool {
        guard args[0] == "maimport" else { return false }
        switch args.count > 1 ? args[1] : "" {
        case "guard":   // maimport guard off|on：off 是失效對照，回到修正前（A1 刪 audioURL、A2 不夾時間）
            ForkImportGuard.disabled.value = args.count > 2 && args[2] == "off"
        default:
            log.error("unknown maimport command")
        }
        return true
    }
}
#endif
