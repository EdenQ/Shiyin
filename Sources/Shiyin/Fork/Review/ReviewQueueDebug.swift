#if DEBUG
import Foundation
import GRDB

/// F21 的 DEBUG 指令 `mareviewqueue`（fork design §F21.2）
@MainActor
extension ForkDebug {
    static func reviewQueue(_ args: [String], model: AppModel) -> Bool {
        guard args[0] == "mareviewqueue" else { return false }
        let sub = args.count > 1 ? args[1] : ""
        switch sub {
        case "off", "on":   // mareviewqueue off|on：off 是失效對照，回到上游（處理中就擋）
            ForkReviewQueue.disabled.value = sub == "off"
        case "reapply":   // mareviewqueue reapply off|on：off 是失效對照，修正做完時不再拿掉期間確認、略過的題目
            ForkReviewQueue.reapplyDisabled.value = args.count > 2 && args[2] == "off"
        case "clear":
            ForkReviewQueue.clearHistory()
        case "state":   // mareviewqueue state <會議 id> <輸出.json>
            guard args.count > 3, let id = Int64(args[2]) else { log.error("mareviewqueue state <id> <out>"); return true }
            let jobs = ((try? model.db.pool.read { d in
                try Job.filter(Column("meeting_id") == id && Column("kind") == JobKind.revise.rawValue).order(Column("id")).fetchAll(d)
            }) ?? []).map { job -> [String: Any] in
                let object = ForkReviewQueue.payloadObject(job.payload)
                return ["id": job.id ?? 0, "status": job.status.rawValue, "error": job.error ?? "",
                        "answers": (object["answers"] as? [[String: Any]] ?? []).map { ["question": $0["question"] ?? "", "answer": $0["answer"] ?? ""] },
                        "confirmed": object[ForkReviewQueue.confirmedKey] ?? [], "dismissed": object[ForkReviewQueue.dismissedKey] ?? [],
                        "reapplied": object[ForkReviewQueue.reappliedKey] ?? NSNull()]
            }
            let notes = ((try? model.db.meeting(id)) ?? nil)?.decodedNotes
            let shown = model.detail?.meeting.id == id ? model.detail : nil
            write(["meetingId": id, "jobs": jobs, "disabled": ForkReviewQueue.disabled.value,
                   "reviewItems": (notes?.reviewItems ?? []).map(\.question),
                   "revising": (shown?.revisingReviewItems ?? []).sorted(),
                   "revisingQuestions": (shown?.revisingReviewItems ?? []).sorted().compactMap { i in shown?.notes?.reviewItems.indices.contains(i) == true ? shown?.notes?.reviewItems[i].question : nil },
                   "notice": model.noticeMessage ?? "", "error": model.errorMessage ?? "",
                   "history": ForkReviewQueue.history], to: args[3])
        default:
            log.error("unknown mareviewqueue command")
        }
        return true
    }
}
#endif
