import Foundation

/// 匯入的防護（requirements F17、fork design §F17）：
/// - A1：`.shiyin` 封包的錄音先複製到獨占的暫存檔、不覆寫地裝到目的檔；匯入到一半失敗時，清理只刪有「這次成功安裝」
///   證明、身分對得上的那一個檔，不會刪到 `audio/`、本來就在的同名檔或別的會議的檔；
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

    /// 這次匯入裝上的錄音：路徑和檔案身分（`st_dev`、`st_ino`）。只有在這裡有紀錄的檔，清理才會動
    private struct Installed { let path: String; let device: dev_t; let inode: ino_t }

    private final class Records: @unchecked Sendable {
        private let lock = NSLock()
        private var byMeeting: [Int64: Installed] = [:]
        func set(_ id: Int64, _ value: Installed?) { lock.withLock { byMeeting[id] = value } }
        func take(_ id: Int64) -> Installed? { lock.withLock { byMeeting.removeValue(forKey: id) } }
    }
    private static let records = Records()

    #if DEBUG
    /// 故障注入（`maimport fault unreadable|vanish|partial|off`，check.sh #19）：unreadable＝複製前把來源改成 000（Foundation 回 513）；
    /// vanish＝複製前刪掉來源（260）；partial＝暫存檔寫好之後、安裝之前丟出錯誤（模擬複製到一半失敗）。
    /// unreadable、vanish 在失效對照（guard off）時也照做，才能重現修正前「來源失敗、目的檔本來就在」的情況。只在 DEBUG
    static let fault = LockedValue("")
    #endif

    /// 暫存檔的前綴（`audio/` 裡，跟目的檔同一個磁碟區，才能原子地改名）
    static let tempPrefix = ".ma-import-"

    /// `MeetingPackage.importPackage` 複製錄音那一行（`// MA-FORK(F17)`）：取代 `copyItem(at: 來源, to: meeting.audioURL)`。
    /// 先複製到這次獨占的暫存檔，再 `renamex_np(RENAME_EXCL)` 原子地裝到目的檔：目的檔已存在就失敗、不動原檔。
    /// 裝好後記下檔案身分；複製或安裝失敗時刪掉自己的暫存檔再丟出錯誤（目的檔一律沒被碰過）
    static func installAudio(from source: URL, to meeting: Meeting) throws {
        let destination = meeting.audioURL
        #if DEBUG
        let injected = fault.value
        if injected == "unreadable" { _ = chmod(source.path, 0) }
        if injected == "vanish" { try? FileManager.default.removeItem(at: source) }
        #endif
        if off { try FileManager.default.copyItem(at: source, to: destination); return }
        guard let id = meeting.id, !meeting.audioFile.isEmpty else { throw CocoaError(.fileWriteInvalidFileName) }
        records.set(id, nil)
        let ext = destination.pathExtension
        let temp = destination.deletingLastPathComponent()
            .appendingPathComponent(tempPrefix + UUID().uuidString + (ext.isEmpty ? "" : "." + ext))
        do {
            try FileManager.default.copyItem(at: source, to: temp)   // 暫存檔名是新的 UUID：copyItem 不覆寫，等於獨占建立
            #if DEBUG
            if injected == "partial" { throw CocoaError(.fileWriteUnknown) }
            #endif
            guard renamex_np(temp.path, destination.path, UInt32(RENAME_EXCL)) == 0 else {
                let code = errno
                if code == EEXIST {
                    throw CocoaError(.fileWriteFileExists, userInfo: [NSFilePathErrorKey: destination.path])
                }
                throw POSIXError(POSIXErrorCode(rawValue: code) ?? .EIO)
            }
        } catch {
            _ = unlink(temp.path)
            throw error
        }
        var info = stat()
        guard lstat(destination.path, &info) == 0 else { return }   // 裝好卻讀不到身分：不記，清理就不動它（寧可留著）
        records.set(id, Installed(path: destination.path, device: info.st_dev, inode: info.st_ino))
    }

    /// `MeetingPackage.importPackage` 失敗時的清理（`// MA-FORK(F17)`）：取代原本直接刪 `meeting.audioURL`。
    /// 只動有「這次成功安裝」紀錄的檔：先原子地移到獨占的名字，在那個名字上比對身分，對得上才 `unlink`（不遞迴、
    /// 不跟著符號連結），對不上就移回原名。沒有紀錄（沒帶錄音、複製或安裝失敗）就什麼都不刪
    static func removeImportedAudio(_ meeting: Meeting) {
        if off { try? FileManager.default.removeItem(at: meeting.audioURL); return }
        guard let id = meeting.id, let record = records.take(id), record.path == meeting.audioURL.path else { return }
        let aside = URL(fileURLWithPath: record.path).deletingLastPathComponent()
            .appendingPathComponent(tempPrefix + "remove-" + UUID().uuidString).path
        guard renamex_np(record.path, aside, UInt32(RENAME_EXCL)) == 0 else { return }
        var info = stat()
        if lstat(aside, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG, info.st_dev == record.device, info.st_ino == record.inode {
            _ = unlink(aside)
        } else if renamex_np(aside, record.path, UInt32(RENAME_EXCL)) != 0 {
            log.error("import cleanup: could not move back a file that is not ours")
        }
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
