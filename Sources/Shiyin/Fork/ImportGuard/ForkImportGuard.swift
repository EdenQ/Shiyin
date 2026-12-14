import Foundation

/// 匯入的防護（requirements F17、fork design §F17）：
/// - A1：`.shiyin` 封包、一般錄音匯入的錄音先複製到獨占的暫存檔，改名之前從開著的描述子取身分，不覆寫地裝到目的檔；匯入到一半失敗時，
///   清理只刪有「這次成功安裝」證明、身分對得上的那一個檔，不會刪到 `audio/`、本來就在的同名檔、替代檔或別的會議的檔；
///   壓縮的輸出檔名被別的檔占用時改用沒人用的名字（IG2，§F17.5）；
/// - A2：外面來的時間（字幕檔、封包、會議紀錄的文字時間）不是有限的數字、負的就不收，太大的飽和到上限；
///   匯出字幕時再夾一次，`Int()` 不會當掉。
enum ForkImportGuard {
    /// 時間的上限（約 31 年），同上游 `TimeFormat.stamp` 的夾法（MeetingNotes.swift）
    static let maxSeconds = 1e9
    /// 證明最多留多久（§F17.5）：封包是「這次匯入結束」一直沒等到（解開的資料夾、來源錄音都刪不掉），一般錄音是一直沒看到排好的轉錄工作
    static let packageDeadline: Double = 600, fileDeadline: Double = 60
    /// 一般錄音匯入：多久看一次「轉錄工作排好了沒」；封包：來源錄音被刪之後多久再看解開的資料夾還在不在
    static let fileCheckInterval: Double = 0.25, leftoverDelay: Double = 2

    #if DEBUG
    /// 失效對照（`maimport guard off`，或啟動參數 `-maImportGuardOff YES`：啟動時復原當掉的錄音就用修正前的行為）：
    /// 回到修正前，check.sh 第 19、25 項驗「拿掉修正時測試一定 FAIL」
    static let disabled = LockedValue(UserDefaults.standard.bool(forKey: "maImportGuardOff"))
    private static var off: Bool { disabled.value }
    /// `maimport release legacy`：封包的證明只在解開的資料夾被刪、改名時放掉（IG2 之前），check.sh 第 25 項的失效對照
    static let legacyRelease = LockedValue(false)
    /// `maimport deadline <秒>`：證明最多留多久（0＝照正式的值）
    static let debugDeadline = LockedValue<Double>(0)
    #else
    private static var off: Bool { false }
    #endif

    // MARK: A1（F17.1、§F17.5）

    /// 這次匯入裝上的錄音的證明：目的路徑、檔案身分（改名**之前**從開著的暫存檔 `fstat` 取）、開著的描述子
    /// （開著時 inode 不會被回收重用）、「這次匯入結束」的訊號（封包：解開的資料夾或來源錄音被刪、改名、時間到；
    /// 一般錄音：轉錄工作排好了、時間到）
    private final class Proof: @unchecked Sendable {
        let path: String, device: dev_t, inode: ino_t
        /// 封包解開的資料夾；一般錄音匯入是 nil
        let workDir: String?
        private let lock = NSLock()
        private var fd: Int32
        private var sources: [DispatchSourceProtocol]

        /// sources：安裝之前就準備好、還沒啟動的訊號（`prepareSignals`）。安裝成功後才建證明，建好就不會再失敗
        init(path: String, device: dev_t, inode: ino_t, fd: Int32, workDir: String?, sources: [DispatchSourceProtocol]) {
            self.path = path; self.device = device; self.inode = inode; self.fd = fd; self.workDir = workDir
            self.sources = sources
        }

        var isOpen: Bool { lock.withLock { fd >= 0 } }

        /// 啟動訊號（不會失敗）：每個訊號的事件處理在 `prepareSignals` 設好
        func start() { lock.withLock { sources }.forEach { $0.resume() } }

        /// 放掉：關描述子、收起訊號。可以重複呼叫
        func close() {
            let (descriptor, pending) = lock.withLock { () -> (Int32, [DispatchSourceProtocol]) in
                defer { fd = -1; sources = [] }
                return (fd, sources)
            }
            if descriptor >= 0 { Darwin.close(descriptor) }
            pending.forEach { $0.cancel() }
        }
    }

    private static let watchQueue = DispatchQueue(label: "ma.import-guard.watch")

    /// 「這次匯入結束」的訊號從哪裡來
    private enum Ending {
        /// 封包：上游 `importPackage` 的 defer 刪解開的資料夾（資料夾、來源錄音被刪或改名），或時間到
        case package(workDir: String, source: String)
        /// 一般錄音匯入（`Importer.importFile`）：安裝之後只剩排轉錄工作會失敗，看到工作就是成功結束，或時間到。
        /// queued：這場的轉錄工作排好了沒（`ForkImportGuardJobs.swift` 查資料庫；這個檔不碰 `AppDatabase`，資料庫升級檢查也編它）
        case file(queued: @Sendable () -> Bool)
    }

    /// 訊號的準備（可能失敗的部分：開資料夾、來源錄音的描述子），在 `RENAME_EXCL` 安裝**之前**呼叫，開不了就丟出錯誤，
    /// 走安裝失敗的路徑（REV5-A12 P2）。回傳還沒啟動的訊號；ended 是事件處理，參數是原因（寫 log 用）
    private static func prepareSignals(_ ending: Ending, meetingId: Int64,
                                       ended: @escaping @Sendable (String) -> Void) throws -> [DispatchSourceProtocol] {
        var sources: [DispatchSourceProtocol] = []
        func watch(_ path: String, _ reason: String) throws {
            let fd = open(path, O_EVTONLY)
            guard fd >= 0 else { throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO) }
            let source = DispatchSource.makeFileSystemObjectSource(fileDescriptor: fd, eventMask: [.delete, .rename], queue: watchQueue)
            source.setCancelHandler { Darwin.close(fd) }
            source.setEventHandler { ended(reason) }
            sources.append(source)
        }
        do {
            switch ending {
            case .package(let workDir, let source):
                #if DEBUG
                if fault.value == "watchfail" { throw POSIXError(.EMFILE) }
                #endif
                try watch(workDir, "folder removed")
                #if DEBUG
                let legacy = legacyRelease.value
                #else
                let legacy = false
                #endif
                if !legacy {
                    try watch(source, "package audio removed")   // defer 的 removeItem 先刪資料夾裡的檔：資料夾本身刪不掉時也收得到
                    let timer = DispatchSource.makeTimerSource(queue: watchQueue)
                    timer.schedule(deadline: .now() + deadline(packageDeadline))
                    timer.setEventHandler { ended("deadline") }
                    sources.append(timer)
                }
            case .file(let queued):
                let limit = Date().addingTimeInterval(deadline(fileDeadline))
                let timer = DispatchSource.makeTimerSource(queue: watchQueue)
                timer.schedule(deadline: .now() + fileCheckInterval, repeating: fileCheckInterval)
                timer.setEventHandler {
                    if queued() {
                        ended("transcription queued")
                    } else if Date() >= limit {
                        ended("deadline")
                    }
                }
                sources.append(timer)
            }
        } catch {
            sources.forEach { $0.resume(); $0.cancel() }   // 還沒啟動的訊號：取消時關掉描述子
            throw error
        }
        return sources
    }

    private static func deadline(_ value: Double) -> Double {
        #if DEBUG
        if debugDeadline.value > 0 { return debugDeadline.value }
        #endif
        return value
    }

    private final class Records: @unchecked Sendable {
        private let lock = NSLock()
        private var byMeeting: [Int64: Proof] = [:]
        #if DEBUG
        /// 放掉證明時還在的解開資料夾（`maimport proofs` 的 leftDirs）
        private var dirs: [String] = []
        var leftDirs: [String] { lock.withLock { dirs } }
        #endif
        func put(_ id: Int64, _ proof: Proof) { let old = lock.withLock { byMeeting.updateValue(proof, forKey: id) }; old?.close() }
        func take(_ id: Int64) -> Proof? { lock.withLock { byMeeting.removeValue(forKey: id) } }
        /// 這次匯入結束：證明還是這一份才拿掉（同一場之後又有新的匯入時不動新的）。
        /// 不是因為資料夾被刪而結束的（來源錄音被刪、時間到），過 `leftoverDelay` 秒資料夾還在就是刪不掉（上游的 `try?`）：
        /// log 寫它的位置（§F17.5；下次啟動時上游會清 tmp/）。等一下再看，是因為 defer 先刪資料夾裡的檔、最後才刪資料夾
        func end(_ id: Int64, _ proof: Proof, reason: String) {
            let current = lock.withLock { () -> Bool in
                guard byMeeting[id] === proof else { return false }
                byMeeting[id] = nil
                return true
            }
            proof.close()   // 已經被清理拿走、關掉的再關一次也沒關係
            guard current, let dir = proof.workDir, reason != "folder removed" else { return }
            watchQueue.asyncAfter(deadline: .now() + ForkImportGuard.leftoverDelay) {
                guard FileManager.default.fileExists(atPath: dir) else { return }
                log.error("import: temp folder was not removed: \(dir, privacy: .public) (released the install proof: \(reason, privacy: .public))")
                #if DEBUG
                self.lock.withLock { self.dirs.append(dir) }
                #endif
            }
        }
        /// 解開的資料夾已經不在、卻還留著的證明（資料夾的刪除沒成功、監看沒收到）：放掉
        func pruneEnded() {
            let stale = lock.withLock { () -> [Proof] in
                let gone = byMeeting.filter { $0.value.workDir.map { !FileManager.default.fileExists(atPath: $0) } ?? false }
                gone.keys.forEach { byMeeting[$0] = nil }
                return Array(gone.values)
            }
            stale.forEach { $0.close() }
        }
        var counts: (proofs: Int, open: Int) { lock.withLock { (byMeeting.count, byMeeting.values.filter(\.isOpen).count) } }
    }
    private static let records = Records()

    #if DEBUG
    /// 故障注入（`maimport fault unreadable|vanish|partial|swap|watchfail|keepdir|keepall|off`，check.sh #19、#25）：
    /// unreadable＝複製前把來源改成 000（513）；vanish＝複製前刪掉來源（260）；partial＝暫存檔寫好之後、安裝之前丟出錯誤
    /// （模擬複製到一半失敗）；swap＝改名成功之後的第一步（建證明之前），把裝上的檔移到 `.ma-swapped-…`、在目的路徑放一個替代檔
    /// （模擬安裝後目的路徑被換檔）；watchfail＝封包的監看準備（開解開封包的資料夾）失敗，例如描述子用完；
    /// keepdir＝封包安裝成功後把 `tmp/` 改成 555（解開的資料夾裡的檔刪得掉、資料夾本身刪不掉）；
    /// keepall＝再把解開的資料夾也改成 555（裡面的檔也刪不掉，只剩時間到）。keepdir、keepall 由測試改回權限。
    /// unreadable、vanish、swap 在失效對照（guard off）時也照做，才能重現修正前的情況。只在 DEBUG
    static let fault = LockedValue("")
    /// 替代檔的內容（#19 核對它還在）
    static let swapContent = Data("SUBSTITUTE-NOT-OURS".utf8)

    private static func injectSwap(_ destination: URL) {
        let moved = destination.deletingLastPathComponent().appendingPathComponent(".ma-swapped-" + UUID().uuidString)
        _ = renamex_np(destination.path, moved.path, UInt32(RENAME_EXCL))
        try? swapContent.write(to: destination, options: .withoutOverwriting)
    }

    /// `maimport proofs`：還留著的證明數、開著的描述子數、放掉證明時還在的解開資料夾
    static var proofCounts: (proofs: Int, open: Int) { records.counts }
    static var leftDirs: [String] { records.leftDirs }
    #endif

    /// 暫存名字：`tmp`＝這次複製中的暫存檔（失敗就刪）；`hold`＝清理時移開、比對中的檔（移不回去時留下，可能是別人的錄音）。
    /// 都在 `audio/` 裡（跟目的檔同一個磁碟區，才能原子地改名），都不做自動清掃
    static let tempPrefix = ".ma-import-tmp-", holdPrefix = ".ma-import-hold-"

    /// `MeetingPackage.importPackage` 複製錄音那一行（`// MA-FORK(F17)`）：取代 `copyItem(at: 來源, to: meeting.audioURL)`。
    /// 「這次匯入結束」：解開的資料夾或資料夾裡的來源錄音被刪、改名，或 10 分鐘到（§F17.1、§F17.5）
    static func installAudio(from source: URL, to meeting: Meeting) throws {
        let workDir = source.deletingLastPathComponent().path
        try install(from: source, to: meeting, workDir: workDir) { id, ended in
            try prepareSignals(.package(workDir: workDir, source: source.path), meetingId: id, ended: ended)
        }
    }

    /// `Importer.importFile` 複製錄音那一行（`// MA-FORK(F17)`，IG2）：取代 `copyItem(at: url, to: meeting.audioURL)`，規則同封包。
    /// 「這次匯入結束」：這場的轉錄工作排好了（安裝之後只有排工作會失敗），或 1 分鐘到（§F17.5）。
    /// 搬移（復原當掉的錄音，`move: true`）照上游的 `moveItem`：它不覆寫，失敗時沒有證明，清理什麼都不刪
    static func installFile(from source: URL, to meeting: Meeting, queued: @escaping @Sendable () -> Bool) throws {
        try install(from: source, to: meeting, workDir: nil) { id, ended in
            try prepareSignals(.file(queued: queued), meetingId: id, ended: ended)
        }
    }

    /// 1. 複製到這次獨占的暫存檔；2. **改名之前** `open(O_NOFOLLOW)` 它、`fstat` 確認是一般檔，記下身分；
    /// 3. 準備「這次匯入結束」的訊號（可能失敗的部分都在安裝之前）；
    /// 4. `renamex_np(RENAME_EXCL)` 原子地裝到目的檔（目的檔已存在就失敗、不動原檔；改名不換 inode）；
    /// 5. 安裝之後只做不會失敗的事：建證明、啟動訊號；描述子開著到這次匯入結束。
    /// 安裝之前任一步失敗都關描述子、收起訊號、刪暫存檔再丟出錯誤
    private static func install(from source: URL, to meeting: Meeting, workDir: String?,
                                prepare: (Int64, @escaping @Sendable (String) -> Void) throws -> [DispatchSourceProtocol]) throws {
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
        var signals: [DispatchSourceProtocol] = []
        do {
            try FileManager.default.copyItem(at: source, to: temp)   // 暫存檔名是新的 UUID：copyItem 不覆寫，等於獨占建立
            #if DEBUG
            if injected == "partial" { throw CocoaError(.fileWriteUnknown) }
            #endif
            fd = open(temp.path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC)
            guard fd >= 0 else { throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO) }
            var info = stat()
            guard fstat(fd, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG else { throw CocoaError(.fileReadUnknown) }
            // 證明建好之前訊號不會啟動，事件處理拿得到的一定是建好的那一份
            let box = ProofBox()
            signals = try prepare(id) { reason in if let proof = box.proof { records.end(id, proof, reason: reason) } }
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
            let proof = Proof(path: destination.path, device: info.st_dev, inode: info.st_ino, fd: fd, workDir: workDir, sources: signals)
            fd = -1; signals = []   // 交給證明
            box.proof = proof
            records.put(id, proof)
            proof.start()
            #if DEBUG
            if let workDir, injected == "keepdir" || injected == "keepall" {
                _ = chmod((workDir as NSString).deletingLastPathComponent, 0o555)
                if injected == "keepall" { _ = chmod(workDir, 0o555) }
            }
            #endif
        } catch {
            if fd >= 0 { Darwin.close(fd) }
            signals.forEach { $0.resume(); $0.cancel() }   // 還沒啟動的訊號：取消時關掉描述子
            if unlink(temp.path) != 0 {
                let code = errno
                if code != ENOENT { log.error("import: could not delete temp \(temp.lastPathComponent, privacy: .public): errno \(code)") }
            }
            throw error
        }
    }

    /// 訊號的事件處理在證明建好之前就要設好：用這個盒子交接（啟動前一定已經放進去）
    private final class ProofBox: @unchecked Sendable {
        private let lock = NSLock()
        private var stored: Proof?
        var proof: Proof? {
            get { lock.withLock { stored } }
            set { lock.withLock { stored = newValue } }
        }
    }

    /// `MeetingPackage.importPackage`、`Importer.importFile` 失敗時的清理（`// MA-FORK(F17)`）：取代原本直接刪 `meeting.audioURL`。
    /// 只動有「這次成功安裝」證明的檔：先原子地移到 `hold` 名字，在那個名字上比對身分，對得上才 `unlink`（不遞迴、
    /// 不跟著符號連結），對不上就移回原名；移不回去就留在 `hold`，log 寫原名、留下的名字和原因。
    /// 沒有證明（沒帶錄音、複製或安裝失敗、目的檔本來就在）就什麼都不刪。不管結果都放掉證明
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

    /// `JobRunner.compress` 的輸出檔（`// MA-FORK(F17)`，IG2）：取代 `audio/<id>.m4a`。上游輸出前先刪這個名字，
    /// 名字被別的檔占用（例如還原舊資料庫後留下的錄音）時會刪到它。改成依序對 `<id>.m4a`、`<id>-1.m4a`…
    /// 用 `O_CREAT | O_EXCL` **原子地佔下**第一個沒人用的名字（空的佔位檔），上游接著刪的只會是這個佔位檔
    /// （REV-IG2 P2：先 `lstat` 再回傳，中間別人建的同名檔會被刪）。佔下之後別人不覆寫地建同名檔都會失敗；
    /// 上游刪掉佔位檔之後才建的，`AVAssetExportSession` 不覆寫、壓縮失敗，那個檔也留著（§F17.5）。
    /// 會議的錄音檔名寫在資料庫（`setAudioFile`），換名字不影響播放、匯出、刪除
    static func compressOutput(_ meetingId: Int64) -> URL {
        let name = "\(meetingId).m4a"
        let first = Paths.audioDir.appendingPathComponent(name)
        if off { return raced(first) }
        #if DEBUG
        if !claimOutput.value { return raced(legacyCompressOutput(meetingId)) }
        #endif
        for n in 0..<10_000 {
            let url = n == 0 ? first : Paths.audioDir.appendingPathComponent("\(meetingId)-\(n).m4a")
            let fd = open(url.path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0o644)
            if fd >= 0 {
                Darwin.close(fd)
                if n > 0 { log.notice("compress: \(name, privacy: .public) is already in audio/ (not this meeting's audio), writing \(url.lastPathComponent, privacy: .public) instead") }
                return raced(url)
            }
            let code = errno
            guard code == EEXIST else {   // 佔不下（例如 audio/ 不能寫）：給一個猜不到、沒人用的名字，上游的刪除刪不到別人的檔，輸出照樣會失敗
                log.error("compress: could not reserve \(url.lastPathComponent, privacy: .public): errno \(code)")
                break
            }
        }
        return Paths.audioDir.appendingPathComponent("\(meetingId)-\(UUID().uuidString).m4a")
    }

    #if DEBUG
    /// `maimport compressclaim off`：失效對照，回到上一版（`lstat` 找空的名字、不佔）
    static let claimOutput = LockedValue(true)
    /// `maimport fault compressrace` 裝上去的檔的內容（#25 找它還在不在）
    static let raceContent = Data("RACE-NOT-OURS".utf8)

    private static func legacyCompressOutput(_ meetingId: Int64) -> URL {
        var url = Paths.audioDir.appendingPathComponent("\(meetingId).m4a")
        var n = 0
        var info = stat()
        while lstat(url.path, &info) == 0 {
            n += 1
            url = Paths.audioDir.appendingPathComponent("\(meetingId)-\(n).m4a")
        }
        return url
    }
    #endif

    /// `maimport fault compressrace`：決定名字之後、上游刪除之前，模擬別人用不覆寫的方式（`RENAME_EXCL`，同 F17 的安裝）
    /// 把一個檔裝到同一個名字。裝不上（名字已經被佔下）時那個檔留在 `.ma-race-…`。只在 DEBUG
    private static func raced(_ url: URL) -> URL {
        #if DEBUG
        if fault.value == "compressrace" {
            let other = url.deletingLastPathComponent().appendingPathComponent(".ma-race-" + UUID().uuidString)
            if (try? raceContent.write(to: other, options: .withoutOverwriting)) != nil {
                _ = renamex_np(other.path, url.path, UInt32(RENAME_EXCL))
            }
        }
        #endif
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
