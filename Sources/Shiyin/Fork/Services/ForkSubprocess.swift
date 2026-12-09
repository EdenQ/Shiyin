import Foundation

/// F19：外部程式（claude、codex…）結束後最多再等管線 2 秒；取消、逾時時結束它的整個程序群組（fork design §F19、DF27）。
/// 上游 `Subprocess.run` 開頭一行接點交給這裡；從 `Subprocess.process` 讀呼叫端設定的執行檔、參數、環境變數、工作目錄，
/// 自己用 `posix_spawn` 啟動（新的程序群組）、讀管線、收結果，回傳同樣的 `SubprocessResult`、逾時丟同樣的 `SubprocessError.timeout`。
/// 依問題描述自己寫（上游 5.5.1 起是 AGPL，不看、不抄）
enum ForkSubprocess {
    /// CLI 結束後，管線還沒讀到結尾時最多再等幾秒（§F19.2：CLI 寫的東西在它結束時都已經在管線緩衝區裡，停之前會讀完）
    static let drainGrace: TimeInterval = 2
    /// SIGTERM 之後幾秒還在就 SIGKILL（跟上游 `terminate()` 一樣）
    static let killGrace: TimeInterval = 3
    /// DEBUG `masubprocess off`：走上游原本的寫法（失效對照）
    static let disabled = LockedValue(false)
    /// 離線測試的失效對照（§F19.3）：最後排空讀到 EAGAIN（上一版）
    static let unboundedDrain = LockedValue(false)
    /// 離線測試的失效對照（§F19.3）：結束時馬上回收、送訊號時才用 getpgid 查群組（上一版的時序）
    static let lateGroupLookup = LockedValue(false)
    static var enabled: Bool { !disabled.value }

    static func run(_ subprocess: Subprocess, input: Data?, timeout: TimeInterval?,
                    onLine: (@Sendable (String) -> Void)?) async throws -> SubprocessResult {
        let runner = Runner(subprocess.process, onLine: onLine)
        return try await withTaskCancellationHandler {
            try await runner.start(input: input, timeout: timeout)
        } onCancel: {
            runner.cancel()
        }
    }

    /// 一條輸出管線（stdout 或 stderr）的讀取端；只在 Runner 的 queue 上碰
    private final class Stream {
        let handle: FileHandle
        var source: DispatchSourceRead?
        var open = true
        var data = Data()
        init(fd: Int32) { handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true) }
        var fd: Int32 { handle.fileDescriptor }
    }

    /// `FIONREAD`（`<sys/filio.h>` 的 `_IOR('f', 127, int)`）：Swift 匯入不了這個巨集，照定義算
    static let fionread: UInt = 0x4000_0000 | (UInt(MemoryLayout<Int32>.size) << 16) | (UInt(UInt8(ascii: "f")) << 8) | 127

    private static func posixError(_ code: Int32 = errno) -> NSError {
        NSError(domain: NSPOSIXErrorDomain, code: Int(code))
    }

    /// 建一條管線，兩端都設 FD_CLOEXEC；`nonblockingRead` 時讀取端設 O_NONBLOCK。失敗時兩端都關掉、丟錯誤
    private static func makePipe(nonblockingRead: Bool) throws -> (read: Int32, write: Int32) {
        var fds: [Int32] = [-1, -1]
        guard pipe(&fds) == 0 else { throw posixError() }
        func set(_ fd: Int32, _ get: Int32, _ setCmd: Int32, _ flag: Int32) -> Bool {
            let flags = fcntl(fd, get)
            return flags >= 0 && fcntl(fd, setCmd, flags | flag) == 0
        }
        guard set(fds[0], F_GETFD, F_SETFD, FD_CLOEXEC), set(fds[1], F_GETFD, F_SETFD, FD_CLOEXEC),
              !nonblockingRead || set(fds[0], F_GETFL, F_SETFL, O_NONBLOCK) else {
            let error = posixError()
            Darwin.close(fds[0]); Darwin.close(fds[1])
            throw error
        }
        return (fds[0], fds[1])
    }

    /// 一次執行的狀態。可變的狀態都只在 `queue`（序列）上讀寫
    private final class Runner: @unchecked Sendable {
        let process: Process
        let onLine: (@Sendable (String) -> Void)?
        let queue = DispatchQueue(label: "com.weiwei.shiyin.fork.subprocess")
        private var out: Stream!
        private var err: Stream!
        private var lineBuffer = Data()
        private var continuation: CheckedContinuation<SubprocessResult, Error>?
        private var timeout: TimeInterval?
        private var timeoutWork: DispatchWorkItem?
        private var exitSource: DispatchSourceProcess?
        private var launched = false, exited = false, finished = false, timedOut = false, cancelled = false
        private var reaped = false, signaling = false
        private var status: Int32 = 0
        private var reason: Process.TerminationReason = .exit
        /// 子程序的 pid，也是它的程序群組編號（POSIX_SPAWN_SETPGROUP）；回收之前不會被別的程序拿去用
        private var pid: pid_t = 0

        init(_ process: Process, onLine: (@Sendable (String) -> Void)?) {
            self.process = process
            self.onLine = onLine
        }

        func start(input: Data?, timeout: TimeInterval?) async throws -> SubprocessResult {
            try await withCheckedThrowingContinuation { continuation in
                queue.async { self.launch(input: input, timeout: timeout, continuation: continuation) }
            }
        }

        /// Task 被取消（JobRunner、提問的「取消」）：結束 CLI 的群組；CLI 已經結束、只剩管線被佔著時馬上停止等待
        func cancel() {
            queue.async {
                guard !self.finished else { return }
                self.cancelled = true
                if self.launched { self.stopGroup() }
                if self.exited { self.abandonPipes() }
            }
        }

        // MARK: 啟動（在 queue 上）

        private func launch(input: Data?, timeout: TimeInterval?, continuation: CheckedContinuation<SubprocessResult, Error>) {
            self.continuation = continuation
            self.timeout = timeout
            guard let executable = process.executableURL?.path else {
                return fail(posixError(ENOENT), closing: [])
            }
            var opened: [Int32] = []
            let outPipe: (read: Int32, write: Int32), errPipe: (read: Int32, write: Int32)
            var inPipe: (read: Int32, write: Int32)?
            do {
                outPipe = try makePipe(nonblockingRead: true); opened += [outPipe.read, outPipe.write]
                errPipe = try makePipe(nonblockingRead: true); opened += [errPipe.read, errPipe.write]
                if input != nil { inPipe = try makePipe(nonblockingRead: false); opened += [inPipe!.read, inPipe!.write] }
            } catch {
                return fail(error, closing: opened)
            }

            var actions: posix_spawn_file_actions_t?
            var attributes: posix_spawnattr_t?
            posix_spawn_file_actions_init(&actions)
            posix_spawnattr_init(&attributes)
            defer {
                posix_spawn_file_actions_destroy(&actions)
                posix_spawnattr_destroy(&attributes)
            }
            if let inPipe {
                posix_spawn_file_actions_adddup2(&actions, inPipe.read, 0)
            } else {
                posix_spawn_file_actions_addopen(&actions, 0, "/dev/null", O_RDONLY, 0)
            }
            posix_spawn_file_actions_adddup2(&actions, outPipe.write, 1)
            posix_spawn_file_actions_adddup2(&actions, errPipe.write, 2)
            if let directory = process.currentDirectoryURL?.path {
                posix_spawn_file_actions_addchdir(&actions, directory)
            }
            // 新的程序群組、子程序只拿到 0／1／2、訊號回到預設（app 忽略的 SIGPIPE 不傳下去）、不擋訊號
            posix_spawnattr_setflags(&attributes, Int16(POSIX_SPAWN_SETPGROUP | POSIX_SPAWN_CLOEXEC_DEFAULT
                                                        | POSIX_SPAWN_SETSIGDEF | POSIX_SPAWN_SETSIGMASK))
            posix_spawnattr_setpgroup(&attributes, 0)
            var all = sigset_t(), none = sigset_t()
            sigfillset(&all); sigemptyset(&none)
            posix_spawnattr_setsigdefault(&attributes, &all)
            posix_spawnattr_setsigmask(&attributes, &none)

            let argv = [executable] + (process.arguments ?? [])
            let env = (process.environment ?? ProcessInfo.processInfo.environment).map { "\($0.key)=\($0.value)" }
            var cArgv = argv.map { strdup($0) } + [nil]
            var cEnv = env.map { strdup($0) } + [nil]
            defer { (cArgv + cEnv).forEach { free($0) } }
            var child: pid_t = 0
            let spawned = posix_spawn(&child, executable, &actions, &attributes, &cArgv, &cEnv)
            guard spawned == 0 else { return fail(posixError(spawned), closing: opened) }

            // 子程序那一端在這裡關掉，EOF 才等得到
            Darwin.close(outPipe.write); Darwin.close(errPipe.write)
            if let inPipe { Darwin.close(inPipe.read) }
            pid = child
            launched = true
            out = Stream(fd: outPipe.read)
            err = Stream(fd: errPipe.read)
            for stream in [out!, err!] { watch(stream) }
            watchExit()
            if let input, let inPipe {
                // 子程序先結束時寫入只回傳錯誤，不送 SIGPIPE（同上游，design §20.1）
                let writer = FileHandle(fileDescriptor: inPipe.write, closeOnDealloc: true)
                _ = fcntl(inPipe.write, F_SETNOSIGPIPE, 1)
                DispatchQueue.global().async {
                    try? writer.write(contentsOf: input)
                    try? writer.close()
                }
            }
            if let timeout {
                let work = DispatchWorkItem { [weak self] in
                    guard let self, !self.exited, !self.finished else { return }
                    self.timedOut = true
                    self.stopGroup()
                }
                timeoutWork = work
                queue.asyncAfter(deadline: .now() + timeout, execute: work)
            }
            if cancelled { stopGroup() }   // 還沒啟動就取消了
        }

        private func watchExit() {
            let source = DispatchSource.makeProcessSource(identifier: pid, eventMask: .exit, queue: queue)
            source.setEventHandler { [weak self] in self?.checkExit() }
            exitSource = source
            source.resume()
            checkExit()   // 已經結束的也接得到
        }

        /// 用 WNOWAIT 取結束狀態、不回收：殭屍還在，群組編號就不會被重複使用（§F19.2）
        private func checkExit() {
            guard !exited else { return }
            var info = siginfo_t()
            var result: Int32
            repeat { result = waitid(P_PID, id_t(pid), &info, WEXITED | WNOHANG | WNOWAIT) } while result == -1 && errno == EINTR
            if result == 0 && info.si_pid == 0 { return }   // 還在跑
            if result == 0 {
                status = info.si_status
                reason = info.si_code == CLD_EXITED ? .exit : .uncaughtSignal
            } else {
                status = -1; reason = .exit   // ECHILD：被別人回收了（不該發生）
                reaped = true
            }
            if ForkSubprocess.lateGroupLookup.value { reap() }   // 失效對照：像 Foundation 一樣馬上回收
            didExit()
        }

        // MARK: 讀管線（都在 queue 上）

        private func watch(_ stream: Stream) {
            let source = DispatchSource.makeReadSource(fileDescriptor: stream.fd, queue: queue)
            source.setEventHandler { [weak self] in self?.readAvailable(stream, limit: 16) }
            // 讀取端只在 cancel handler 裡關：DispatchSource 不會再碰這個描述子之後才關
            source.setCancelHandler { try? stream.handle.close() }
            stream.source = source
            source.resume()
        }

        /// 一般的讀：讀到沒有資料（EAGAIN）或結尾為止，最多 `limit` 次（每次 64 KB），讓同一個 queue 上的其他事件有機會跑
        private func readAvailable(_ stream: Stream, limit: Int?) {
            guard stream.open else { return }
            var buffer = [UInt8](repeating: 0, count: 65536)
            var reads = 0
            while limit.map({ reads < $0 }) ?? true {
                let count = buffer.withUnsafeMutableBytes { read(stream.fd, $0.baseAddress, $0.count) }
                if count > 0 {
                    reads += 1
                    deliver(stream, Data(buffer[0..<count]))
                } else if count == 0 {
                    close(stream)
                    return
                } else if errno == EINTR {
                    continue
                } else if errno == EAGAIN || errno == EWOULDBLOCK {
                    return
                } else {
                    close(stream)
                    return
                }
            }
        }

        /// 截止時的最後排空（§F19.2，REV-UF3 P2-1）：只讀這一刻積著的位元組數（FIONREAD），工作量有上限；
        /// 管線先進先出，CLI 結束前寫的都在這些資料裡
        private func drainBacklog(_ stream: Stream) {
            guard stream.open else { return }
            if ForkSubprocess.unboundedDrain.value { return readAvailable(stream, limit: nil) }   // 失效對照：上一版
            var pending: Int32 = 0
            var left = ioctl(stream.fd, ForkSubprocess.fionread, &pending) == 0 ? Int(pending) : 0
            var buffer = [UInt8](repeating: 0, count: 65536)
            while left > 0 {
                let count = buffer.withUnsafeMutableBytes { read(stream.fd, $0.baseAddress, min(left, $0.count)) }
                if count > 0 {
                    left -= count
                    deliver(stream, Data(buffer[0..<count]))
                } else if count == -1 && errno == EINTR {
                    continue
                } else {
                    break   // EOF、EAGAIN（不該發生）或錯誤
                }
            }
        }

        private func deliver(_ stream: Stream, _ chunk: Data) {
            stream.data.append(chunk)
            guard stream === out, let onLine else { return }
            lineBuffer.append(chunk)
            while let newline = lineBuffer.firstIndex(of: 0x0A) {
                let line = String(decoding: lineBuffer[lineBuffer.startIndex..<newline], as: UTF8.self)
                lineBuffer.removeSubrange(lineBuffer.startIndex...newline)
                onLine(line)
            }
        }

        private func close(_ stream: Stream) {
            guard stream.open else { return }
            stream.open = false
            stream.source?.cancel()
            finishIfDone()
        }

        // MARK: 結束

        private func didExit() {
            exited = true
            exitSource?.cancel()
            exitSource = nil
            if cancelled {   // 取消時不再等背景程序
                abandonPipes()
                return
            }
            finishIfDone()
            guard !finished else { return }
            queue.asyncAfter(deadline: .now() + ForkSubprocess.drainGrace) { [weak self] in
                guard let self, !self.finished else { return }
                log.info("subprocess exited, pipes still held; stopped waiting after \(Int(ForkSubprocess.drainGrace)) s")
                self.abandonPipes()
            }
        }

        /// 不再等 EOF：有上限地讀完積著的資料，再關掉讀取端
        private func abandonPipes() {
            guard !finished else { return }
            for stream in [out!, err!] where stream.open {
                drainBacklog(stream)
                close(stream)
            }
            finishIfDone()
        }

        private func finishIfDone() {
            guard exited, !finished, !out.open, !err.open, let continuation else { return }
            finished = true
            self.continuation = nil
            timeoutWork?.cancel()
            timeoutWork = nil
            if onLine != nil, !lineBuffer.isEmpty {
                let rest = String(decoding: lineBuffer, as: UTF8.self)
                lineBuffer.removeAll()
                onLine?(rest)
            }
            if !signaling { reap() }
            if timedOut, let timeout {
                continuation.resume(throwing: SubprocessError.timeout(Int(timeout / 60)))
            } else {
                continuation.resume(returning: SubprocessResult(status: status, reason: reason, stdout: out.data,
                                                                stderr: String(decoding: err.data, as: UTF8.self)))
            }
        }

        private func fail(_ error: Error, closing fds: [Int32]) {
            fds.forEach { Darwin.close($0) }
            guard !finished, let continuation else { return }
            finished = true
            self.continuation = nil
            continuation.resume(throwing: error)
        }

        /// 回收殭屍。之後不再對這個群組送訊號
        private func reap() {
            guard launched, !reaped else { return }   // 只在知道已經結束之後呼叫
            var status: Int32 = 0
            var result: pid_t
            repeat { result = waitpid(pid, &status, 0) } while result == -1 && errno == EINTR
            reaped = true
        }

        /// SIGTERM 給 CLI 的程序群組，killGrace 秒後再 SIGKILL，送完才回收
        private func stopGroup() {
            guard launched, !signaling else { return }
            signaling = true
            send(SIGTERM)
            queue.asyncAfter(deadline: .now() + ForkSubprocess.killGrace) { [self] in
                send(SIGKILL)
                signaling = false
                if finished { reap() }
            }
        }

        private func send(_ sig: Int32) {
            if ForkSubprocess.lateGroupLookup.value {   // 失效對照：上一版的時序，送的時候才查（CLI 已經被回收時是 ESRCH）
                if getpgid(pid) == pid { _ = killpg(pid, sig) } else if !exited { _ = kill(pid, sig) }
                return
            }
            // 群組是啟動時建的（pid 就是群組編號）；還沒回收，編號不會被別的程序用。絕不送到 app 自己的群組
            guard !reaped, pid > 1, pid != getpgrp() else { return }
            _ = killpg(pid, sig)
        }
    }
}
