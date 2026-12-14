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
        case "fault":   // maimport fault unreadable|vanish|partial|swap|watchfail|keepdir|keepall|compressrace|off：A1 的故障注入（壓縮的競態，複製前來源讀不到、消失，暫存檔寫好後安裝前失敗，安裝後換檔，監看準備失敗，解開的資料夾刪不掉）
            ForkImportGuard.fault.value = args.count > 2 && args[2] != "off" ? args[2] : ""
        case "proofs":   // maimport proofs <輸出.json>：還留著的安裝證明、開著的描述子（F17.1：成功、失敗之後都要是 0）、放掉證明時還在的解開資料夾（§F17.5）
            guard args.count > 2 else { break }
            let counts = ForkImportGuard.proofCounts
            write(["proofs": counts.proofs, "open": counts.open, "leftDirs": ForkImportGuard.leftDirs], to: args[2])
        case "release":   // maimport release legacy|on：legacy 是 IG2 的失效對照，封包的證明只在解開的資料夾被刪時放掉（§F17.5）
            ForkImportGuard.legacyRelease.value = args.count > 2 && args[2] == "legacy"
        case "compressclaim":   // maimport compressclaim off|on：off 是 FIX-IG2 的失效對照，壓縮的輸出名字用上一版（lstat 找空的、不佔）
            ForkImportGuard.claimOutput.value = !(args.count > 2 && args[2] == "off")
        case "deadline":   // maimport deadline <秒>：證明最多留多久（0＝照正式的 10 分鐘、1 分鐘）
            ForkImportGuard.debugDeadline.value = args.count > 2 ? Double(args[2]) ?? 0 : 0
        case "compress":   // maimport compress <會議 id>：排一個壓縮工作（上游轉錄完、設定開著時才排；§F17.5 的同名輸出）
            guard args.count > 2, let id = Int64(args[2]) else { break }
            _ = try? model.db.enqueue(id, kind: .compress)
            model.runner.wake()
        case "topicband":   // maimport topicband <第幾段> <輸出.json> [upstream]：等於點播放條議題帶的那一段（§F0.7 第八次整併）；upstream 用上游原本的閉包（只播放）當失效對照
            guard args.count > 3, let index = Int(args[2]) else { break }
            write(topicBand(index, upstream: args.count > 4 && args[4] == "upstream", model: model), to: args[3])
        case "seconds":   // maimport seconds <文字> <輸出.json>：上游 TimeFormat.seconds 對這段文字的結果（F17.2 的文字時間）
            guard args.count > 3 else { break }
            let value = TimeFormat.seconds(args[2])
            write(["text": args[2], "seconds": value.map { $0 as Any } ?? NSNull()], to: args[3])
        case "topics":   // maimport topics <議題數> <輸出.json>：F4 的議題篩選跟上游等價、花多久（DF23 整併的回歸）
            guard args.count > 3, let count = Int(args[2]) else { break }
            write(topicsCheck(count), to: args[3])
        default:
            log.error("unknown maimport command")
        }
        return true
    }

    /// 跟 PlayerBar 一樣算議題帶，用 PlayerBar 傳給 `TopicBand` 的同一個 `onSeek` 點第 index 段
    private static func topicBand(_ index: Int, upstream: Bool, model: AppModel) -> [String: Any] {
        guard let detail = model.detail, let notes = detail.notes else { return ["error": "no notes"] }
        let player = model.player
        let duration = max(player.duration, Double(detail.meeting.durationSeconds ?? 0))
        let topics = model.topicSegments(notes: notes, duration: duration)
        guard topics.indices.contains(index) else { return ["error": "no segment", "count": topics.count] }
        let before = model.topicScrollRequest?.id
        let onSeek: (Double) -> Void = upstream ? { seconds in player.seek(to: seconds, play: true) }
            : ForkTopics.seeker(model, player: player, topics: topics)
        onSeek(topics[index].start)
        let request = model.topicScrollRequest
        return ["count": topics.count, "start": topics[index].start, "branch": topics[index].branch,
                "requested": request.map { $0.id != before } ?? false, "requestBranch": request?.branch ?? -1,
                "time": player.currentTime, "playing": player.isPlaying]
    }

    /// 合成 count 個議題（四種：空標題空重點、空標題但重點只有空白、標題只有換行但有重點、正常的），
    /// 比 fork 的 `forkShownTopics`、`topicBranches` 跟逐一問上游公開的 `shownTopic(_:branch:)` 的結果
    private static func topicsCheck(_ count: Int) -> [String: Any] {
        let topics: [[String: Any]] = (0..<count).map { i in
            switch i % 4 {
            case 0: return ["title": "", "start": "", "points": []]
            case 1: return ["title": "  ", "start": "", "points": [["text": " \n ", "time": ""]]]
            case 2: return ["title": "\r\n", "start": "00:0\(i % 10)", "points": [["text": "重點 \(i)", "time": ""]]]   // l10n-skip：測試資料
            default: return ["title": "議題 \(i)\n第二行", "start": "", "points": []]   // l10n-skip：測試資料
            }
        }
        guard let data = try? JSONSerialization.data(withJSONObject: ["topics": topics]),
              let notes = try? JSONDecoder().decode(MeetingNotes.self, from: data) else { return ["error": "decode"] }
        func time(_ body: () -> Void) -> Double {
            let start = DispatchTime.now().uptimeNanoseconds
            body()
            return Double(DispatchTime.now().uptimeNanoseconds - start) / 1e6
        }
        var fork: [MeetingNotes.Topic] = [], upstream: [MeetingNotes.Topic] = [], branches: [Int: Int] = [:]
        let forkMs = time { for _ in 0..<10 { fork = MindMap.forkShownTopics(notes) } } / 10
        let upstreamMs = time { upstream = (0..<notes.topics.count).compactMap { MindMap.shownTopic(notes, branch: $0) } }
        branches = MindMap.topicBranches(notes)
        // topicBranches 的位置要正好是上游列出的那幾個議題、依序編號
        let branchTopics = branches.sorted { $0.value < $1.value }.map { notes.topics[$0.key] }
        return ["count": count, "shown": fork.count, "equal": fork == upstream, "branchesEqual": branchTopics == upstream,
                "forkMs": forkMs, "upstreamLoopMs": upstreamMs]
    }
}
#endif
