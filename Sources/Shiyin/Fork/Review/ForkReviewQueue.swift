import Foundation
import GRDB

/// F21：待確認可以連續回答（fork design §F21、DF29）。前一批回答還在依回答修正（`revise`）時，後來的回答不擋：
/// 要改內容的排成下一個 `revise`（整理工具一次一個，照 id 依序），確認、略過照上游馬上做，並記在執行中那個 `revise` 的 payload，
/// 它做完存回紀錄時（`runner.onFinished`）依題目文字再拿掉。依問題描述自己寫（上游 5.5.1 起是 AGPL）
@MainActor
enum ForkReviewQueue {
    /// DEBUG `mareviewqueue off`：失效對照，`submit` 一律回 nil（回到上游：處理中就擋）
    nonisolated static let disabled = LockedValue(false)
    /// DEBUG `mareviewqueue reapply off`：失效對照，修正做完時不再拿掉期間確認、略過的題目
    nonisolated static let reapplyDisabled = LockedValue(false)
    /// `asked` 在 `MeetingDetail.linkReviewItems` 裡呼叫，不跨執行緒碰 model：資料庫參照另外存
    nonisolated static let database = LockedValue<AppDatabase?>(nil)

    private static weak var model: AppModel?
    private static var installed = false
    #if DEBUG
    /// 最近一次 `submit` 接手的結果（DEBUG 紀錄）
    private(set) static var history: [[String: Any]] = []
    #endif

    /// payload 裡 fork 自己的欄位（上游的 `RevisePayload` 解碼時忽略）
    nonisolated static let confirmedKey = "maConfirmed"
    nonisolated static let dismissedKey = "maDismissed"
    /// 已經依這個工作再拿掉過（值是工作 id；「重試」複製 payload 成新工作時 id 不同，照樣處理）
    nonisolated static let reappliedKey = "maReapplied"

    /// 啟動工作（`ForkStartup.install`，排在上游設好 `runner.onFinished` 之後）
    static func install(_ model: AppModel) {
        guard !installed else { return }
        installed = true
        self.model = model
        database.value = model.db
        let upstream = model.runner.onFinished
        model.runner.onFinished = { job, error in
            if job.kind == .revise, !reapplyDisabled.value, let jobId = job.id {   // 存回的紀錄把確認、略過的題目蓋回來了：再拿掉
                reapplyResolved(model.db, jobId: jobId, meetingId: job.meetingId, startup: false)
            }
            upstream?(job, error)
        }
        recoverCrashed(model.db)
    }

    /// 意外結束達上限的修正（fork design §F21.2，FIX-UF4）：上游 `requeueRunning` 直接標 failed、不經 `onFinished`，
    /// 已經存回的紀錄裡確認、略過的題目會留著。`install` 在 `runner.start()`（`requeueRunning`）之後、同一輪主執行緒裡呼叫，
    /// 工作迴圈還沒開始取工作；還沒處理過（沒有 `maReapplied` 記號）的再拿掉一次
    private static func recoverCrashed(_ app: AppDatabase) {
        #if DEBUG
        if UserDefaults.standard.bool(forKey: "maReviewQueueStartupOff") { log.info("F21: startup reapply off (debug)"); return }   // 失效對照
        #endif
        let jobs = (try? app.pool.read { d in
            try Job.filter(Column("kind") == JobKind.revise.rawValue && Column("status") == JobStatus.failed.rawValue
                           && (Column("payload").like("%\(confirmedKey)%") || Column("payload").like("%\(dismissedKey)%")))
                .order(Column("id")).fetchAll(d)
        }) ?? []
        for job in jobs {
            guard let jobId = job.id, (payloadObject(job.payload)[reappliedKey] as? NSNumber)?.int64Value != jobId else { continue }
            reapplyResolved(app, jobId: jobId, meetingId: job.meetingId, startup: true)
        }
    }

    // MARK: 送出（接點：`AppModel.submitReview` 開頭）

    /// 可以排時接手、回傳送出成功與否；其他情形回 nil，照上游（`readyForAction` 擋下、整理工具的檢查…）
    static func submit(_ model: AppModel, answers: [Int: String], dismissed: Set<Int>) -> Bool? {
        guard !disabled.value, let id = model.selection, let detail = model.detail, detail.meeting.id == id,
              let notes = detail.notes, detail.meeting.deletedAt == nil,
              !(model.recorder.isRecording && model.recorder.meetingId == id) else { return nil }
        let active = (try? activeJobs(model.db, id)) ?? []
        // 有排隊中或執行中的依回答修正，而且沒有別的處理（轉錄、重新整理…：照上游擋）
        guard active.contains(where: { $0.kind == .revise }), active.allSatisfy({ $0.kind == .revise }) else { return nil }

        // 分類跟上游 submitReview 一樣（design §31.3）
        let language = detail.meeting.meetingLanguage
        let pending = Set(active.flatMap { questions(of: $0) })   // 已經在修正或排隊的題目：不重複
        var confirmed: Set<Int> = []
        var duplicates: [String] = []
        var dismissed = dismissed.filter { notes.reviewItems.indices.contains($0) }
        for index in dismissed where pending.contains(notes.reviewItems[index].question) {
            duplicates.append(notes.reviewItems[index].question)
            dismissed.remove(index)
        }
        var modified: [(Int, ReviewAnswer)] = []
        for (index, text) in answers {
            let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty, !dismissed.contains(index), notes.reviewItems.indices.contains(index) else { continue }
            let item = notes.reviewItems[index]
            guard !pending.contains(item.question) else { duplicates.append(item.question); continue }
            if let choice = YesNoAnswer(trimmed, language: language), choice.isYes == true {
                confirmed.insert(index)
            } else if let choice = YesNoAnswer(trimmed, language: language), choice.isYes == false, choice.correction.isEmpty {
                dismissed.insert(index)
            } else {
                modified.append((index, ReviewAnswer(time: item.time, question: item.question, answer: trimmed)))
            }
        }
        let answered = modified.sorted { $0.0 < $1.0 }.map(\.1)
        if !answered.isEmpty && AppSettings.provider == .none {
            model.errorMessage = AppSettings.needsProviderSetup
                ? String(localized: "還沒設定整理工具，沒辦法依回答修正。請先到設定選擇 Claude、Codex 或 API")
                : String(localized: "整理工具設定為「不整理」，沒辦法依回答修正。請先到設定改成 Claude、Codex 或 API")
            return false
        }
        if !answered.isEmpty, let problem = AppSettings.summarizerProblem {
            model.errorMessage = problem.message
            return false
        }
        let resolvedConfirmed = confirmed.map { notes.reviewItems[$0].question }
        let resolvedDismissed = dismissed.map { notes.reviewItems[$0].question }
        model.perform {
            if !confirmed.isEmpty || !dismissed.isEmpty {
                try model.db.resolveReviewItems(id, confirmed: confirmed, dismissed: dismissed)
                // 執行中的修正存回時會把這些題目蓋回來：記在它的 payload，做完再拿掉
                try record(model.db, id, confirmed: resolvedConfirmed, dismissed: resolvedDismissed)
            }
            if !answered.isEmpty {
                let payload = String(decoding: try JSONEncoder().encode(RevisePayload(answers: answered)), as: UTF8.self)
                try model.db.enqueue(id, kind: .revise, payload: payload)
            }
        }
        model.runner.wake()
        model.reviewFinished.insert(id)
        UsageStats.shared.reviewed(answered: answered.count, confirmed: confirmed.count, skipped: dismissed.count)
        if !answered.isEmpty { model.noticeMessage = String(localized: "已排在目前的修正之後，完成後接著處理") }
        #if DEBUG
        history.append(["meetingId": id, "answered": answered.map(\.question), "confirmed": resolvedConfirmed,
                        "dismissed": resolvedDismissed, "duplicates": duplicates])
        #endif
        return true
    }

    // MARK: 修正中的題目（接點：`MeetingDetail.linkReviewItems`）

    /// 最新那個 `revise` 的題目，加上這場其他排隊中、執行中的 `revise` 的題目和確認、略過的題目
    nonisolated static func asked(_ meetingId: Int64?, _ payload: RevisePayload) -> Set<String> {
        var asked = Set(payload.answers.map(\.question))
        guard let meetingId, let db = database.value, let active = try? activeJobs(db, meetingId) else { return asked }
        for job in active where job.kind == .revise { asked.formUnion(questions(of: job)) }
        return asked
    }

    // MARK: 共用

    nonisolated static func activeJobs(_ db: AppDatabase, _ meetingId: Int64) throws -> [Job] {
        let auxiliary = JobKind.allCases.filter(\.isAuxiliary).map(\.rawValue)
        return try db.pool.read { d in
            try Job.filter(Column("meeting_id") == meetingId && !auxiliary.contains(Column("kind"))
                           && [JobStatus.queued.rawValue, JobStatus.running.rawValue].contains(Column("status")))
                .order(Column("id")).fetchAll(d)
        }
    }

    /// 一個 `revise` 的回答題目，加上記在它 payload 的確認、略過
    nonisolated static func questions(of job: Job) -> [String] {
        let object = payloadObject(job.payload)
        let answers = (object["answers"] as? [[String: Any]] ?? []).compactMap { $0["question"] as? String }
        return answers + (object[confirmedKey] as? [String] ?? []) + (object[dismissedKey] as? [String] ?? [])
    }

    nonisolated static func payloadObject(_ payload: String?) -> [String: Any] {
        (try? JSONSerialization.jsonObject(with: Data((payload ?? "{}").utf8))) as? [String: Any] ?? [:]
    }

    /// 確認、略過的題目記進這場執行中的 `revise`（排隊中的還沒讀紀錄，開始時讀到的已經拿掉了）
    private static func record(_ app: AppDatabase, _ meetingId: Int64, confirmed: [String], dismissed: [String]) throws {
        try app.pool.write { d in
            let running = try Job.filter(Column("meeting_id") == meetingId && Column("kind") == JobKind.revise.rawValue
                                         && Column("status") == JobStatus.running.rawValue).fetchAll(d)
            for job in running {
                var object = payloadObject(job.payload)
                object[confirmedKey] = (object[confirmedKey] as? [String] ?? []) + confirmed
                object[dismissedKey] = (object[dismissedKey] as? [String] ?? []) + dismissed
                let data = try JSONSerialization.data(withJSONObject: object, options: [.sortedKeys])
                try d.execute(sql: "UPDATE jobs SET payload = ? WHERE id = ?", arguments: [String(decoding: data, as: UTF8.self), job.id])
            }
        }
    }

    /// `revise` 做完或失敗時（`onFinished`），或啟動時發現意外結束達上限（`recoverCrashed`）：payload 記的確認、略過
    /// 依題目文字從現在的紀錄拿掉（上游的 `resolveReviewItems`，留一個版本），再記 `maReapplied`（以後不再做）
    private static func reapplyResolved(_ app: AppDatabase, jobId: Int64, meetingId: Int64, startup: Bool) {
        guard let fresh = try? app.pool.read({ try Job.fetchOne($0, key: jobId) }) else { return }
        let object = payloadObject(fresh.payload)
        let confirmed = Set((object[confirmedKey] as? [String] ?? []).map(MeetingNotes.questionKey))
        let dismissed = Set((object[dismissedKey] as? [String] ?? []).map(MeetingNotes.questionKey))
        guard !confirmed.isEmpty || !dismissed.isEmpty else { return }
        var count = 0
        if let items = (try? app.meeting(meetingId))?.decodedNotes?.reviewItems {
            let keys = items.map { MeetingNotes.questionKey($0.question) }
            let c = Set(keys.indices.filter { confirmed.contains(keys[$0]) })
            let d = Set(keys.indices.filter { dismissed.contains(keys[$0]) && !c.contains($0) })
            if !c.isEmpty || !d.isEmpty {
                do { try app.resolveReviewItems(meetingId, confirmed: c, dismissed: d); count = c.count + d.count }
                catch { log.error("F21: reapply resolved review items failed: \(error.localizedDescription)"); return }
            }
        }
        // 記號：找不到題目也記（已經處理過）；之後的修正又問了同一題文字時，舊工作不會再拿掉它
        do {
            try app.pool.write { d in
                guard let job = try Job.fetchOne(d, key: jobId) else { return }
                var current = payloadObject(job.payload)
                current[reappliedKey] = jobId
                let data = try JSONSerialization.data(withJSONObject: current, options: [.sortedKeys])
                try d.execute(sql: "UPDATE jobs SET payload = ? WHERE id = ?", arguments: [String(decoding: data, as: UTF8.self), jobId])
            }
        } catch { log.error("F21: mark reapplied failed: \(error.localizedDescription)") }
        if startup { log.info("F21: startup reapply job \(jobId) removed \(count) items") }
        #if DEBUG
        history.append(["meetingId": meetingId, "reapplied": count, "job": jobId, "startup": startup])
        #endif
    }

    #if DEBUG
    static func clearHistory() { history.removeAll() }
    #endif
}
