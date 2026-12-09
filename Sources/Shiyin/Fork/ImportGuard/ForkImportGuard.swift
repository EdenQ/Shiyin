import Foundation

/// 匯入的防護（requirements F17、fork design §F17）：
/// - A1：`.shiyin` 封包的錄音先複製到獨占的暫存檔，改名之前從開著的描述子取身分，不覆寫地裝到目的檔；匯入到一半失敗時，
///   清理只刪有「這次成功安裝」證明、身分對得上的那一個檔，不會刪到 `audio/`、本來就在的同名檔、替代檔或別的會議的檔；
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

    /// 這次匯入裝上的錄音的證明：目的路徑、檔案身分（改名**之前**從開著的暫存檔 `fstat` 取）、開著的描述子
    /// （開著時 inode 不會被回收重用）、對解開封包的資料夾的監看（那個資料夾被刪＝這次匯入結束）
    private final class Proof: @unchecked Sendable {
        let path: String, device: dev_t, inode: ino_t, workDir: String
        private let lock = NSLock()
        private var fd: Int32
        private var watcher: DispatchSourceFileSystemObject?

        /// watcher：安裝之前就準備好、還沒啟動的監看（`prepareWatch`）。安裝成功後才建證明，建好就不會再失敗
        init(path: String, device: dev_t, inode: ino_t, fd: Int32, workDir: String, watcher: DispatchSourceFileSystemObject) {
            self.path = path; self.device = device; self.inode = inode; self.fd = fd; self.workDir = workDir
            self.watcher = watcher
        }

        var isOpen: Bool { lock.withLock { fd >= 0 } }

        /// 啟動監看：解開封包的資料夾被刪（上游 `importPackage` 的 defer）或改名時呼叫 ended。不會失敗
        func startWatching(_ ended: @escaping @Sendable () -> Void) {
            guard let source = lock.withLock({ watcher }) else { return }
            source.setEventHandler(handler: ended)
            source.resume()
        }

        /// 放掉：關描述子、收起監看。可以重複呼叫
        func close() {
            let (descriptor, source) = lock.withLock { () -> (Int32, DispatchSourceFileSystemObject?) in
                defer { fd = -1; watcher = nil }
                return (fd, watcher)
            }
            if descriptor >= 0 { Darwin.close(descriptor) }
            source?.cancel()
        }
    }

    private static let watchQueue = DispatchQueue(label: "ma.import-guard.watch")

    /// 監看的準備（可能失敗的部分）：`O_EVTONLY` 開解開封包的資料夾、建好還沒啟動的 `DispatchSource`。
    /// 在 `RENAME_EXCL` 安裝**之前**呼叫，開不了就丟出錯誤，走安裝失敗的路徑（REV5-A12 P2）
    private static func prepareWatch(_ workDir: String) throws -> DispatchSourceFileSystemObject {
        #if DEBUG
        if fault.value == "watchfail" { throw POSIXError(.EMFILE) }
        #endif
        let dirFD = open(workDir, O_EVTONLY)
        guard dirFD >= 0 else { throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO) }
        let source = DispatchSource.makeFileSystemObjectSource(fileDescriptor: dirFD, eventMask: [.delete, .rename], queue: watchQueue)
        source.setCancelHandler { Darwin.close(dirFD) }
        return source
    }

    private final class Records: @unchecked Sendable {
        private let lock = NSLock()
        private var byMeeting: [Int64: Proof] = [:]
        func put(_ id: Int64, _ proof: Proof) { let old = lock.withLock { byMeeting.updateValue(proof, forKey: id) }; old?.close() }
        func take(_ id: Int64) -> Proof? { lock.withLock { byMeeting.removeValue(forKey: id) } }
        /// 這次匯入結束：證明還是這一份才拿掉（同一場之後又有新的匯入時不動新的）
        func end(_ id: Int64, _ proof: Proof) {
            lock.withLock { if byMeeting[id] === proof { byMeeting[id] = nil } }
            proof.close()   // 已經被清理拿走、關掉的再關一次也沒關係
        }
        /// 解開的資料夾已經不在、卻還留著的證明（資料夾的刪除沒成功、監看沒收到）：放掉
        func pruneEnded() {
            let stale = lock.withLock { () -> [Proof] in
                let gone = byMeeting.filter { !FileManager.default.fileExists(atPath: $0.value.workDir) }
                gone.keys.forEach { byMeeting[$0] = nil }
                return Array(gone.values)
            }
            stale.forEach { $0.close() }
        }
        var counts: (proofs: Int, open: Int) { lock.withLock { (byMeeting.count, byMeeting.values.filter(\.isOpen).count) } }
    }
    private static let records = Records()

    #if DEBUG
    /// 故障注入（`maimport fault unreadable|vanish|partial|swap|watchfail|off`，check.sh #19）：unreadable＝複製前把來源改成 000（513）；
    /// vanish＝複製前刪掉來源（260）；partial＝暫存檔寫好之後、安裝之前丟出錯誤（模擬複製到一半失敗）；
    /// swap＝改名成功之後的第一步（建證明之前），把裝上的檔移到 `.ma-swapped-…`、在目的路徑放一個替代檔（模擬安裝後目的路徑被換檔）；
    /// watchfail＝監看的準備（開解開封包的資料夾）失敗，例如描述子用完。
    /// unreadable、vanish、swap 在失效對照（guard off）時也照做，才能重現修正前的情況。只在 DEBUG
    static let fault = LockedValue("")
    /// 替代檔的內容（#19 核對它還在）
    static let swapContent = Data("SUBSTITUTE-NOT-OURS".utf8)

    private static func injectSwap(_ destination: URL) {
        let moved = destination.deletingLastPathComponent().appendingPathComponent(".ma-swapped-" + UUID().uuidString)
        _ = renamex_np(destination.path, moved.path, UInt32(RENAME_EXCL))
        try? swapContent.write(to: destination, options: .withoutOverwriting)
    }

    /// `maimport proofs`：還留著的證明數、開著的描述子數
    static var proofCounts: (proofs: Int, open: Int) { records.counts }
    #endif

    /// 暫存名字：`tmp`＝這次複製中的暫存檔（失敗就刪）；`hold`＝清理時移開、比對中的檔（移不回去時留下，可能是別人的錄音）。
    /// 都在 `audio/` 裡（跟目的檔同一個磁碟區，才能原子地改名），都不做自動清掃
    static let tempPrefix = ".ma-import-tmp-", holdPrefix = ".ma-import-hold-"

    /// `MeetingPackage.importPackage` 複製錄音那一行（`// MA-FORK(F17)`）：取代 `copyItem(at: 來源, to: meeting.audioURL)`。
    /// 1. 複製到這次獨占的暫存檔；2. **改名之前** `open(O_NOFOLLOW)` 它、`fstat` 確認是一般檔，記下身分；
    /// 3. 準備監看（開解開封包的資料夾，可能失敗的部分都在安裝之前）；
    /// 4. `renamex_np(RENAME_EXCL)` 原子地裝到目的檔（目的檔已存在就失敗、不動原檔；改名不換 inode）；
    /// 5. 安裝之後只做不會失敗的事：建證明、啟動監看；描述子開著到這次匯入結束（解開封包的資料夾被刪）。
    /// 安裝之前任一步失敗都關描述子、收起監看、刪暫存檔再丟出錯誤
    static func installAudio(from source: URL, to meeting: Meeting) throws {
        let destination = meeting.audioURL
        #if DEBUG
        let injected = fault.value
        if injected == "unreadable" { _ = chmod(source.path, 0) }
        if injected == "vanish" { try? FileManager.default.removeItem(at: source) }
        #endif
        if off {
            try FileManager.default.copyItem(at: source, to: destination)
            #if DEBUG
            if injected == "swap" { injectSwap(destination) }
            #endif
            return
        }
        records.pruneEnded()
        guard let id = meeting.id, !meeting.audioFile.isEmpty else { throw CocoaError(.fileWriteInvalidFileName) }
        records.take(id)?.close()
        let ext = destination.pathExtension
        let temp = destination.deletingLastPathComponent()
            .appendingPathComponent(tempPrefix + UUID().uuidString + (ext.isEmpty ? "" : "." + ext))
        var fd: Int32 = -1
        var watcher: DispatchSourceFileSystemObject?
        do {
            try FileManager.default.copyItem(at: source, to: temp)   // 暫存檔名是新的 UUID：copyItem 不覆寫，等於獨占建立
            #if DEBUG
            if injected == "partial" { throw CocoaError(.fileWriteUnknown) }
            #endif
            fd = open(temp.path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC)
            guard fd >= 0 else { throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO) }
            var info = stat()
            guard fstat(fd, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG else { throw CocoaError(.fileReadUnknown) }
            let workDir = source.deletingLastPathComponent().path
            watcher = try prepareWatch(workDir)   // 可能失敗的監看準備在安裝之前做完
            guard renamex_np(temp.path, destination.path, UInt32(RENAME_EXCL)) == 0 else {
                let code = errno
                if code == EEXIST {
                    throw CocoaError(.fileWriteFileExists, userInfo: [NSFilePathErrorKey: destination.path])
                }
                throw POSIXError(POSIXErrorCode(rawValue: code) ?? .EIO)
            }
            // 安裝成功：之後只做不會失敗的事
            #if DEBUG
            if injected == "swap" { injectSwap(destination) }   // 改名成功之後的第一步、建證明之前（REV5-A12 P3）
            #endif
            let prepared = watcher!   // 上面 prepareWatch 成功才會到這裡
            let proof = Proof(path: destination.path, device: info.st_dev, inode: info.st_ino, fd: fd, workDir: workDir, watcher: prepared)
            fd = -1; watcher = nil   // 交給證明
            records.put(id, proof)
            proof.startWatching { records.end(id, proof) }
        } catch {
            if fd >= 0 { Darwin.close(fd) }
            if let watcher { watcher.resume(); watcher.cancel() }   // 還沒啟動的監看：取消時關掉資料夾的描述子
            if unlink(temp.path) != 0 {
                let code = errno
                if code != ENOENT { log.error("import: could not delete temp \(temp.lastPathComponent, privacy: .public): errno \(code)") }
            }
            throw error
        }
    }

    /// `MeetingPackage.importPackage` 失敗時的清理（`// MA-FORK(F17)`）：取代原本直接刪 `meeting.audioURL`。
    /// 只動有「這次成功安裝」證明的檔：先原子地移到 `hold` 名字，在那個名字上比對身分，對得上才 `unlink`（不遞迴、
    /// 不跟著符號連結），對不上就移回原名；移不回去就留在 `hold`，log 寫原名、留下的名字和原因。
    /// 沒有證明（沒帶錄音、複製或安裝失敗）就什麼都不刪。不管結果都放掉證明
    static func removeImportedAudio(_ meeting: Meeting) {
        if off { try? FileManager.default.removeItem(at: meeting.audioURL); return }
        guard let id = meeting.id, let proof = records.take(id) else { return }
        defer { proof.close() }
        guard proof.path == meeting.audioURL.path else { return }
        let name = (proof.path as NSString).lastPathComponent
        let hold = URL(fileURLWithPath: proof.path).deletingLastPathComponent()
            .appendingPathComponent(holdPrefix + UUID().uuidString).path
        let holdName = (hold as NSString).lastPathComponent
        guard renamex_np(proof.path, hold, UInt32(RENAME_EXCL)) == 0 else {
            let code = errno
            if code != ENOENT { log.error("import cleanup: could not move \(name, privacy: .public) aside: errno \(code)") }
            return
        }
        var info = stat()
        if lstat(hold, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG, info.st_dev == proof.device, info.st_ino == proof.inode {
            if unlink(hold) != 0 {
                log.error("import cleanup: could not delete \(holdName, privacy: .public) (was \(name, privacy: .public)): errno \(errno)")
            }
        } else if renamex_np(hold, proof.path, UInt32(RENAME_EXCL)) != 0 {
            log.error("import cleanup: kept \(holdName, privacy: .public) in audio/ (not ours, was \(name, privacy: .public)); could not move it back: errno \(errno)")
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
