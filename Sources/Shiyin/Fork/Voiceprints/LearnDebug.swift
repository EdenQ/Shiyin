#if DEBUG
import Foundation
import GRDB

/// F16 的 DEBUG 指令 `malearn`（fork design §F16.9）：模擬改名視窗的打開／送出、全域開關、刪除並不再學、注入合成分群的重新辨識
@MainActor
extension ForkDebug {
    /// 改名視窗這一次打開（模擬 view 的 `@State forkOpened`）
    private static var openedWindows: [String: ForkVoiceLearn.Opened] = [:]

    static func voiceLearn(_ args: [String], model: AppModel) -> Bool {
        guard args[0] == "malearn" else { return false }
        let sub = args.count > 1 ? args[1] : ""
        let meeting = args.count > 2 ? Int64(args[2]) : nil
        let idx = args.count > 3 ? Int(args[3]) : nil
        func select(_ id: Int64) { if model.selection != id { model.selection = id } }
        switch sub {
        case "resetflags":   // malearn resetflags <會議>：這場的學／不學都回到 1、刪這場的聲紋和復原（測試起點）
            if let meeting {
                try? model.db.pool.write { db in
                    try db.execute(sql: "UPDATE speakers SET learn_voice = 1 WHERE meeting_id = ?", arguments: [meeting])
                    try db.execute(sql: "DELETE FROM voiceprints WHERE meeting_id = ?", arguments: [meeting])
                    try db.execute(sql: "DELETE FROM speaker_undo WHERE meeting_id = ?", arguments: [meeting])
                }
                if model.selection == meeting { model.reloadDetail() }
            }
        case "open":   // malearn open <會議> <說話者>：等於打開改名視窗（記下這次顯示的勾選）
            if let meeting, let idx {
                select(meeting)
                if let detail = model.detail {
                    var opened: ForkVoiceLearn.Opened?
                    _ = ForkVoiceLearn.open(&opened, detail, idx)
                    openedWindows["\(meeting)-\(idx)"] = opened
                }
            }
        case "submit":   // malearn submit <會議> <說話者> <名字> <0|1|nil>：等於在改名視窗按儲存（nil：勾選框沒顯示）
            if let meeting, let idx, args.count > 5 {
                select(meeting)
                let learn: Bool? = args[5] == "nil" ? nil : args[5] == "1"
                let opened = openedWindows.removeValue(forKey: "\(meeting)-\(idx)")
                ForkVoiceLearn.rename(model, idx, to: args[4], learnVoice: learn, opened: opened)
            }
        case "cancel":   // malearn cancel <會議> <說話者>：改名視窗按取消（這次打開的記錄丟掉，什麼都不改）
            if let meeting, let idx { openedWindows.removeValue(forKey: "\(meeting)-\(idx)") }
        case "opened":   // malearn opened <會議> <說話者> <輸出.json>：這次打開的紀錄還在不在、記下的顯示值（測取消有沒有清掉）
            if let meeting, let idx, args.count > 4 {
                let record = openedWindows["\(meeting)-\(idx)"]
                write(["open": record != nil, "shown": record.map { $0.shown as Any } ?? NSNull()], to: args[4])
            }
        case "submitas":   // malearn submitas <開窗的會議> <開窗的說話者> <會議> <說話者> <名字> <0|1>：用別場／別位打開時記下的資料送出（換場、換人後的舊視窗）
            if let meeting, let idx, args.count > 7, let target = Int64(args[4]), let targetIdx = Int(args[5]) {
                let opened = openedWindows.removeValue(forKey: "\(meeting)-\(idx)")
                select(target)
                ForkVoiceLearn.rename(model, targetIdx, to: args[6], learnVoice: args[7] == "1", opened: opened)
            }
        case "review":   // malearn review <會議> <說話者> <名字>：待確認回答「不是，是某某」
            if let meeting, let idx, args.count > 4 {
                select(meeting)
                ForkVoiceLearn.asReviewAnswer(model, idx) { model.renameSpeaker(idx, to: args[4], learnVoice: true) }
            }
        case "failsource":   // malearn failsource：下一次寫聲紋來源紀錄時失敗（整筆學習回滾）
            ForkVoiceLearn.debugFailSource.value = true
        case "legacyreopen":   // malearn legacyreopen on|off：失效對照，回到 DF22 之前的打開規則（fork design §F16.9 第 17 項）
            ForkVoiceLearn.debugLegacyReopen.value = args.count > 2 && args[2] == "on"
        case "reviewyes":   // malearn reviewyes <會議> <說話者,說話者…>：待確認的說話者題目回答「是」（上游 answerSpeakerQuestions）
            if let meeting, args.count > 3 {
                select(meeting)
                let yes = model.detail?.meeting.meetingLanguage.text(zh: "是", en: "Yes", ja: "はい") ?? "是"  // l10n-skip
                let answers = Dictionary(uniqueKeysWithValues: args[3].split(separator: ",").compactMap { Int($0) }.map { ($0, yes) })
                model.answerSpeakerQuestions(answers, skipped: [])
            }
        case "undonotice":   // malearn undonotice on|off：off 是失效對照，復原合併時不換提示（fork design §F16.9 第 18 項）
            ForkUndoNotice.debugOff.value = !(args.count > 2 && args[2] == "on")
        case "global":   // malearn global on|off：「記住說話者的聲音」（測試版的設定網域）
            UserDefaults.standard.set(args.count > 2 && args[2] == "on", forKey: AppSettings.voiceprintsKey)
        case "deletestop":   // malearn deletestop <聲紋 id> <輸出.json>：人物頁「刪除這份，這場也不再學」
            guard let id = meeting, args.count > 3 else { return true }
            let stopped = (try? ForkVoiceLearn.deleteAndStop(model.db, voiceprintId: id)) ?? false
            ForkVoiceprintsUI.afterDelete(model)
            write(["stopped": stopped], to: args[3])
        case "rediarize":   // malearn rediarize <會議> <設定.json>：注入合成分群，排真的重新辨識工作（JobRunner.rediarize 下游照正式路徑）
            guard let meeting, args.count > 3, let data = FileManager.default.contents(atPath: args[3]),
                  let spec = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return true }
            injectRediarize(model, meeting, spec)
        case "pools":   // malearn pools <輸出.json>：兩個暫存資料庫、同一個 meeting id 的隔離（不碰這個 app 的資料庫）
            guard args.count > 2 else { return true }
            do {
                let dir = FileManager.default.temporaryDirectory.appendingPathComponent("malearn-pools-\(UUID().uuidString)")
                try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
                defer { try? FileManager.default.removeItem(at: dir) }
                let a = try AppDatabase(path: dir.appendingPathComponent("a.sqlite").path)
                let b = try AppDatabase(path: dir.appendingPathComponent("b.sqlite").path)
                var result = try ForkVoiceRebuild.debugPoolsCheck(a, b)
                let c = try AppDatabase(path: dir.appendingPathComponent("c.sqlite").path)
                let d = try AppDatabase(path: dir.appendingPathComponent("d.sqlite").path)
                for (k, v) in try ForkVoiceScopeCheck.run(c, d) { result["scope." + k] = v }
                let e = try AppDatabase(path: dir.appendingPathComponent("e.sqlite").path)
                try e.pool.write { db in
                    try db.execute(sql: "INSERT INTO meetings (id, title, meeting_date, source_filename, audio_file, created_at, updated_at) VALUES (1, 'r', 'x', 'r.wav', 'r.wav', 'x', 'x')")
                }
                for (k, v) in try ForkVoiceScopeCheck.receipts(e) { result["receipt." + k] = v }
                for (k, v) in ForkVoiceScopeCheck.keep0() { result["keep0." + k] = v }
                write(result, to: args[2])
            } catch {
                write(["error": error.logSummary], to: args[2])
            }
        default:
            break
        }
        return true
    }

    /// {"turns": [[說話者, 開始, 結束], …], "vectors": {"編號": [向量]}, "seconds": {"編號": 秒數}}
    private static func injectRediarize(_ model: AppModel, _ meetingId: Int64, _ spec: [String: Any]) {
        let turns = (spec["turns"] as? [[Double]] ?? []).map { Diarizer.Turn(speaker: Int($0[0]), start: $0[1], end: $0[2]) }
        let vectors = (spec["vectors"] as? [String: [Double]] ?? [:]).reduce(into: [Int: [Float]]()) { r, kv in if let k = Int(kv.key) { r[k] = kv.value.map(Float.init) } }
        let seconds = (spec["seconds"] as? [String: Double] ?? [:]).reduce(into: [Int: Double]()) { r, kv in if let k = Int(kv.key) { r[k] = kv.value } }
        var all = ForkVoiceDebug.injected.value
        all[meetingId] = Diarizer.Output(turns: turns, voiceprints: vectors, speechSeconds: seconds)
        ForkVoiceDebug.injected.value = all
        // 上游先讀錄音檔：測試會議沒有錄音時放一個無聲的 16 kHz WAV（只在暫存的 SHIYIN_HOME）
        do {
            guard var meeting = try model.db.meeting(meetingId) else { return }
            if !meeting.hasAudio {
                let length = (turns.map(\.end).max() ?? 10) + 1
                let file = "\(meetingId).wav"
                try silentWav(seconds: length).write(to: Paths.audioDir.appendingPathComponent(file))
                meeting.audioFile = file
                try model.db.pool.write { db in try meeting.update(db) }
            }
        } catch {
            log.error("malearn rediarize audio failed: \(error.logSummary, privacy: .public)")
        }
        model.rediarize(meetingId: meetingId, minSpeakers: nil)
    }

    private static func silentWav(seconds: Double) -> Data {
        let rate = 16000, frames = Int(seconds * Double(rate)), bytes = frames * 2
        var d = Data()
        func u32(_ v: Int) { var x = UInt32(v).littleEndian; d.append(Data(bytes: &x, count: 4)) }
        func u16(_ v: Int) { var x = UInt16(v).littleEndian; d.append(Data(bytes: &x, count: 2)) }
        d.append(contentsOf: Array("RIFF".utf8)); u32(36 + bytes); d.append(contentsOf: Array("WAVE".utf8))
        d.append(contentsOf: Array("fmt ".utf8)); u32(16); u16(1); u16(1); u32(rate); u32(rate * 2); u16(2); u16(16)
        d.append(contentsOf: Array("data".utf8)); u32(bytes); d.append(Data(count: bytes))
        return d
    }
}
#endif
