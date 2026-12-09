#if DEBUG
import AppKit

/// F20 的 DEBUG 指令 `maquiet`（fork design §F20.2）
@MainActor
extension ForkDebug {
    static func quietRecording(_ args: [String], model: AppModel) -> Bool {
        guard args[0] == "maquiet" else { return false }
        let sub = args.count > 1 ? args[1] : ""
        switch sub {
        case "off", "on":   // maquiet off|on：off 是失效對照，錄音中照舊出聲
            ForkQuietRecording.disabled.value = sub == "off"
        case "dry":   // maquiet dry on|off：試跑，只記下、不真的出聲
            ForkQuietRecording.dryFlag.value = args.count > 2 && args[2] == "on"
        case "sound":   // maquiet sound <名稱>：主執行緒上 NSSound(named:)?.play()（截圖的 Pop 走同一個 play）
            if args.count > 2 { _ = NSSound(named: NSSound.Name(args[2]))?.play() }
        case "notify":   // maquiet notify <會議 id>：真的 Notifier.jobFinished（轉錄完成）
            if args.count > 2, let id = Int64(args[2]), let meeting = try? model.db.meeting(id) {
                let job = Job(meetingId: id, kind: .transcribe, status: .done)
                model.notifier.jobFinished(job, meeting: meeting, error: nil)
            }
        case "events":   // maquiet events <輸出.json>
            if args.count > 2 {
                write(["events": ForkQuietRecording.events, "dryRun": ForkQuietRecording.dryRun,
                       "disabled": ForkQuietRecording.disabled.value], to: args[2])
            }
        case "clear":
            ForkQuietRecording.clearEvents()
        default:
            log.error("unknown maquiet command")
        }
        return true
    }
}
#endif
