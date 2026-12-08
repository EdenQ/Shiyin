import Foundation

/// 匯入的防護（requirements F17、fork design §F17）：
/// - A1：`.shiyin` 封包匯入到一半失敗時，清理只刪這次匯入建立的那一個錄音檔，不會刪到 `audio/` 或別的會議的檔；
/// - A2：外面來的時間（字幕檔、封包）不是有限的數字、負的就不收，太大的夾到上限；匯出字幕時再夾一次，`Int()` 不會當掉。
enum ForkImportGuard {
    /// 時間的上限（約 31 年），同上游 `TimeFormat.stamp` 的夾法（MeetingNotes.swift）
    static let maxSeconds = 1e9

    #if DEBUG
    /// 失效對照（`maimport guard off`）：回到修正前的行為，check.sh 第 19 項驗「拿掉修正時測試一定 FAIL」
    static let disabled = LockedValue(false)
    private static var off: Bool { disabled.value }
    #else
    private static var off: Bool { false }
    #endif

    // MARK: A1（F17.1）

    /// `MeetingPackage.importPackage` 失敗時的清理（`// MA-FORK(F17)`）：取代原本直接刪 `meeting.audioURL`。
    /// 沒帶錄音的封包建出來的會議 `audioFile` 是空的，`audioURL` 就是整個 `audio/`，不能刪
    static func removeImportedAudio(_ meeting: Meeting) {
        if off { try? FileManager.default.removeItem(at: meeting.audioURL); return }
        guard let url = importedAudio(meeting) else { return }
        try? FileManager.default.removeItem(at: url)
    }

    /// 這場會議自己的錄音檔：`audio/` 底下、檔名是「會議 id.副檔名」、不是資料夾。其他情況（沒有錄音、路徑不對）回 nil
    static func importedAudio(_ meeting: Meeting) -> URL? {
        guard let id = meeting.id, !meeting.audioFile.isEmpty else { return nil }
        let url = meeting.audioURL.standardizedFileURL
        let dir = Paths.audioDir.standardizedFileURL
        guard url.deletingLastPathComponent().path == dir.path,
              url.deletingPathExtension().lastPathComponent == String(id), !url.pathExtension.isEmpty else { return nil }
        var isDirectory: ObjCBool = false
        guard FileManager.default.fileExists(atPath: url.path, isDirectory: &isDirectory), !isDirectory.boolValue else { return nil }
        return url
    }

    // MARK: A2（F17.2）

    /// 外面來的一個時間：不是有限的數字、負的當 0，太大的夾到上限
    static func clamp(_ seconds: Double) -> Double {
        if off { return seconds }
        return seconds.isFinite ? min(max(0, seconds), maxSeconds) : 0
    }

    /// 字幕時間碼「時:分:秒.毫秒」拆開後的數字（`TranscriptImporter.seconds` 的接點，`// MA-FORK(F17)`）：
    /// 任一段不是有限的數字或是負的，這個時間碼不收（那一句略過）；加起來太大的夾到上限
    static func seconds(_ parts: [Double]) -> Double? {
        let total = parts.reduce(0) { $0 * 60 + $1 }
        if off { return total }
        guard parts.allSatisfy({ $0.isFinite && $0 >= 0 }) else { return nil }
        return clamp(total)
    }

    /// 匯出字幕的時間（`TimeFormat.subtitle` 的接點，`// MA-FORK(F17)`）：資料庫裡已經有的怪時間也不會讓 `Int()` 當掉
    static func subtitle(_ seconds: Double) -> Double {
        off ? max(0, seconds) : clamp(seconds)
    }
}
