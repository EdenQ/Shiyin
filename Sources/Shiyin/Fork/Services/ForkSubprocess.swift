import Foundation

/// F19：外部程式（claude、codex…）結束後最多再等管線 2 秒；取消、逾時時結束它的整個程序群組（fork design §F19、DF27）。
/// 上游 `Subprocess.run` 開頭一行接點交給這裡；只用 `Subprocess.process`，自己建管線、讀、收結果，
/// 回傳同樣的 `SubprocessResult`、逾時丟同樣的 `SubprocessError.timeout`。依問題描述自己寫（上游 5.5.1 起是 AGPL，不看、不抄）
enum ForkSubprocess {
    /// CLI 結束後，管線還沒讀到結尾時最多再等幾秒（§F19.2：CLI 寫的東西在它結束時都已經在管線緩衝區裡，停之前會讀完）
    static let drainGrace: TimeInterval = 2
    /// SIGTERM 之後幾秒還在就 SIGKILL（跟上游 `terminate()` 一樣）
    static let killGrace: TimeInterval = 3
    /// DEBUG `masubprocess off`：走上游原本的寫法（失效對照）
    static let disabled = LockedValue(false)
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
        init(_ pipe: Pipe) { handle = pipe.fileHandleForReading }
        var fd: Int32 { handle.fileDescriptor }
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
        private var launched = false, exited = false, finished = false, timedOut = false, cancelled = false, abandoned = false
        private var status: Int32 = 0
        private var reason: Process.TerminationReason = .exit
        private var pid: pid_t = 0
        /// 子程序自己是群組組長時才用 killpg（不會送到 app 自己的群組）
        private var ownsGroup = false

        init(_ process: Process, onLine: (@Sendable (String) -> Void)?) {
            self.process = process
            self.onLine = onLine
        }

        func start(input: Data?, timeout: TimeInterval?) async throws -> SubprocessResult {
            let outPipe = Pipe(), errPipe = Pipe()
            process.standardOutput = outPipe
            process.standardError = errPipe
            let inPipe = input == nil ? nil : Pipe()
            process.standardInput = inPipe ?? FileHandle.nullDevice
            return try await withCheckedThrowingContinuation { continuation in
                queue.sync {
                    self.continuation = continuation
                    self.timeout = timeout
                    self.out = Stream(outPipe)
                    self.err = Stream(errPipe)
                    // 讀取端先開始監看：還沒啟動時不會有資料，也不會有 EOF（寫入端還在這裡）
                    for stream in [self.out!, self.err!] { self.watch(stream) }
                }
                process.terminationHandler = { [self] process in
                    let status = process.terminationStatus, reason = process.terminationReason
                    queue.async { self.didExit(status: status, reason: reason) }
                }
                do {
                    try process.run()
                } catch {
                    process.terminationHandler = nil
                    try? outPipe.fileHandleForWriting.close()
                    try? errPipe.fileHandleForWriting.close()
                    queue.async { self.fail(error) }
                    return
                }
                let pid = process.processIdentifier
                let ownsGroup = getpgid(pid) == pid
                queue.async {
                    self.pid = pid
                    self.ownsGroup = ownsGroup
                    self.launched = true
                    if self.cancelled { self.stopGroup() }   // 還沒啟動就取消了
                }
                if let input, let inPipe {
                    // 子程序先結束時寫入只回傳錯誤，不送 SIGPIPE（同上游，design §20.1）
                    _ = fcntl(inPipe.fileHandleForWriting.fileDescriptor, F_SETNOSIGPIPE, 1)
                    DispatchQueue.global().async {
                        try? inPipe.fileHandleForWriting.write(contentsOf: input)
                        try? inPipe.fileHandleForWriting.close()
                    }
                }
                if let timeout {
                    queue.asyncAfter(deadline: .now() + timeout) {
                        guard self.launched, !self.exited, !self.finished else { return }
                        self.timedOut = true
                        self.stopGroup()
                    }
                }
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

        // MARK: 讀管線（都在 queue 上）

        private func watch(_ stream: Stream) {
            let flags = fcntl(stream.fd, F_GETFL)
            if flags >= 0 { _ = fcntl(stream.fd, F_SETFL, flags | O_NONBLOCK) }
            let source = DispatchSource.makeReadSource(fileDescriptor: stream.fd, queue: queue)
            source.setEventHandler { [weak self] in self?.readAvailable(stream, limit: 16) }
            // 讀取端只在 cancel handler 裡關：DispatchSource 不會再碰這個描述子之後才關
            source.setCancelHandler { try? stream.handle.close() }
            stream.source = source
            source.resume()
        }

        /// 讀到沒有資料（EAGAIN）或結尾為止；`limit` 是最多讀幾次（nil 表示讀到停）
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
            if let source = stream.source { source.cancel() } else { try? stream.handle.close() }
            finishIfDone()
        }

        // MARK: 結束

        private func didExit(status: Int32, reason: Process.TerminationReason) {
            exited = true
            self.status = status
            self.reason = reason
            if cancelled {   // 取消時不再等背景程序
                abandonPipes()
                return
            }
            finishIfDone()
            guard !finished else { return }
            queue.asyncAfter(deadline: .now() + ForkSubprocess.drainGrace) { [self] in
                guard !finished else { return }
                log.info("subprocess exited, pipes still held; stopped waiting after \(Int(ForkSubprocess.drainGrace)) s")
                abandonPipes()
            }
        }

        /// 不再等 EOF：先把管線裡剩下的讀完（非阻塞，一定會停），再關掉讀取端
        private func abandonPipes() {
            guard !finished else { return }
            for stream in [out!, err!] where stream.open {
                readAvailable(stream, limit: nil)
                if stream.open { abandoned = true; close(stream) }
            }
            finishIfDone()
        }

        private func finishIfDone() {
            guard exited, !finished, !out.open, !err.open, let continuation else { return }
            finished = true
            self.continuation = nil
            if onLine != nil, !lineBuffer.isEmpty {
                let rest = String(decoding: lineBuffer, as: UTF8.self)
                lineBuffer.removeAll()
                onLine?(rest)
            }
            if timedOut, let timeout {
                continuation.resume(throwing: SubprocessError.timeout(Int(timeout / 60)))
            } else {
                continuation.resume(returning: SubprocessResult(status: status, reason: reason, stdout: out.data,
                                                                stderr: String(decoding: err.data, as: UTF8.self)))
            }
        }

        private func fail(_ error: Error) {
            guard !finished, let continuation else { return }
            finished = true
            self.continuation = nil
            for stream in [out!, err!] where stream.open {
                stream.open = false
                stream.source?.cancel()
            }
            continuation.resume(throwing: error)
        }

        /// SIGTERM 給 CLI 的程序群組（不是群組組長時只給 CLI 本身），killGrace 秒後再 SIGKILL
        private func stopGroup() {
            guard pid > 0 else { return }
            send(SIGTERM)
            queue.asyncAfter(deadline: .now() + ForkSubprocess.killGrace) { [self] in send(SIGKILL) }
        }

        private func send(_ sig: Int32) {
            if ownsGroup {
                _ = killpg(pid, sig)   // 群組已經沒有程序時是 ESRCH，不影響
            } else if !exited {
                _ = kill(pid, sig)
            }
        }
    }
}
