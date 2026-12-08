import Foundation

/// 匯入的防護（requirements F17、fork design §F17）：
/// - A1：`.shiyin` 封包匯入到一半失敗時，清理只刪這次匯入複製進來的那一個錄音檔，不會刪到 `audio/`、
///   本來就在的同名檔（複製因為目的檔已存在而失敗時）或別的會議的檔；
/// - A2：外面來的時間（字幕檔、封包、會議紀錄的文字時間）不是有限的數字、負的就不收，太大的飽和到上限；
///   匯出字幕時再夾一次，`Int()` 不會當掉。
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
    /// - 沒帶錄音的封包建出來的會議 `audioFile` 是空的，`audioURL` 就是整個 `audio/`，不能刪；
    /// - 失敗的原因是「複製錄音時目的檔已存在」（`fileWriteFileExists`，目的檔就是這場的錄音）：那個檔是本來就在的
    ///   （例如還原舊資料庫後，下一個會議 id 撞到留下來的錄音檔），`copyItem` 沒有寫它，不能刪；
    /// - 其他失敗：錄音已經由這次的 `copyItem` 建立（`copyItem` 不覆寫，目的檔存在就先失敗），刪它。
    /// 只用 `unlink` 刪一般檔，不遞迴
    static func removeImportedAudio(_ meeting: Meeting, after error: Error) {
        if off { try? FileManager.default.removeItem(at: meeting.audioURL); return }
        guard let url = importedAudio(meeting), !destinationExisted(error, url) else { return }
        _ = unlink(url.path)
    }

    /// 這個錯誤是不是「複製錄音時目的檔（url）已存在」
    static func destinationExisted(_ error: Error, _ url: URL) -> Bool {
        let e = error as NSError
        guard e.domain == NSCocoaErrorDomain, e.code == CocoaError.fileWriteFileExists.rawValue else { return false }
        guard let path = e.userInfo["NSDestinationFilePath"] as? String else { return true }   // 說不出是哪個檔：保守不刪
        return URL(fileURLWithPath: path).standardizedFileURL.path == url.path
    }

    /// 這場會議自己的錄音檔：`audio/` 底下、檔名是「會議 id.副檔名」、不是資料夾。其他情況（沒有錄音、路徑不對）回 nil
    static func importedAudio(_ meeting: Meeting) -> URL? {
        guard let id = meeting.id, !meeting.audioFile.isEmpty else { return nil }
        let url = meeting.audioURL.standardizedFileURL
        let dir = Paths.audioDir.standardizedFileURL
        guard url.deletingLastPathComponent().path == dir.path,
              url.deletingPathExtension().lastPathComponent == String(id), !url.pathExtension.isEmpty else { return nil }
        // lstat：不跟著符號連結走，只認一般檔
        var info = stat()
        guard lstat(url.path, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG else { return nil }
        return url
    }

    // MARK: A2（F17.2）

    /// 外面來的一個時間：不是有限的數字、負的當 0，太大的夾到上限
    static func clamp(_ seconds: Double) -> Double {
        if off { return seconds }
        return seconds.isFinite ? min(max(0, seconds), maxSeconds) : 0
    }

    /// 字幕時間碼「時:分:秒.毫秒」拆開後的數字（`TranscriptImporter.seconds` 的接點，`// MA-FORK(F17)`）：
    /// 任一段不是有限的數字或是負的，這個時間碼不收（那一句略過）；每一段都有限、加起來溢位成無限或太大的，飽和到上限
    static func seconds(_ parts: [Double]) -> Double? {
        let total = parts.reduce(0) { $0 * 60 + $1 }
        if off { return total }
        guard parts.allSatisfy({ $0.isFinite && $0 >= 0 }) else { return nil }
        return total.isFinite ? clamp(total) : maxSeconds
    }

    /// 會議紀錄的文字時間「時:分:秒」拆開後的整數（上游 `TimeFormat.seconds` 的接點，`// MA-FORK(F17)`）：
    /// 上游用 `Int` 乘 60 再加，數字很大時溢位會讓 app 當掉（封包、整理工具、舊資料的紀錄都會經過這裡）。
    /// 改成飽和累加：溢位或超過上限的都是上限；一般的值（含格式、範圍的分隔）結果不變
    static func textSeconds(_ parts: [Int]) -> Double {
        if off { return Double(parts.reduce(0) { $0 * 60 + $1 }) }
        var total = 0
        for part in parts {
            let (times, o1) = total.multipliedReportingOverflow(by: 60)
            let (sum, o2) = times.addingReportingOverflow(part)
            if o1 || o2 || sum > Int(maxSeconds) { return maxSeconds }
            total = sum
        }
        return Double(max(0, total))
    }

    /// 匯出字幕的時間（`TimeFormat.subtitle` 的接點，`// MA-FORK(F17)`）：資料庫裡已經有的怪時間也不會讓 `Int()` 當掉
    static func subtitle(_ seconds: Double) -> Double {
        off ? max(0, seconds) : clamp(seconds)
    }
}
