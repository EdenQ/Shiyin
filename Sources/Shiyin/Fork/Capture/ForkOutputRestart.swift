import Foundation

/// 麥克風音源 `deviceUID` 的屬性包裝（fork design §F24.3）：上游 AudioSources 的 `MicrophoneSource`、`FileSource`
/// 原本是 `@ForkLocked var deviceUID`（DF5），換成 `@ForkMicUID`，行數不變（`// MA-FORK(F24)`）。
/// - 讀寫照樣經過 `ForkLocked`（`LockedValue` 的鎖，DF5 不變）。
/// - 讀的時候（上游 `start()` 一開始 `let uid = deviceUID`）順便把 F24 的退避接到這個音源的 `onInterruption`，每個音源只接一次。
///   這時這個音源的 AVAudioEngine 還沒註冊設定改變的通知（第一次 `start()`；`restart()` 是先 `stop()` 拿掉通知再 `start()`），
///   沒有別的執行緒在讀 `onInterruption`，換掉它不會有資料競態。上游 `Recorder.begin` 在第一次 `start()` 之前就設好 `onInterruption`；
///   還沒設（試錄聲音的 `VoiceEnrollment` 不設）就不接，之後再讀時再看。
/// 用 Swift 屬性包裝的 `_enclosingInstance` 寫法（`@Published` 也是）才拿得到音源本身
@propertyWrapper
struct ForkMicUID: @unchecked Sendable {
    private let locked: ForkLocked<String>
    private let gate = ForkOutputRestart.Slot()
    /// F25：開始錄音時先暫停麥克風（fork design §F25.2），同一個讀 UID 的時間點把 `onSamples` 包一層
    private let startHold = ForkStartMicPaused.Slot()

    init(wrappedValue: String) { locked = ForkLocked(wrappedValue: wrappedValue) }

    @available(*, unavailable, message: "@ForkMicUID is only for a microphone source's deviceUID")
    var wrappedValue: String {
        get { fatalError() }
        set { fatalError() }
    }

    static subscript<Source: MicrophoneInput>(
        _enclosingInstance source: Source,
        wrapped wrappedKeyPath: ReferenceWritableKeyPath<Source, String>,
        storage storageKeyPath: ReferenceWritableKeyPath<Source, ForkMicUID>
    ) -> String {
        get {
            let wrapper = source[keyPath: storageKeyPath]
            wrapper.gate.attachOnce(source)
            wrapper.startHold.prepareOnce(source)
            return wrapper.locked.wrappedValue
        }
        set { source[keyPath: storageKeyPath].locked.wrappedValue = newValue }
    }
}

/// 只有輸出變了時麥克風重開的退避接到上游（fork design §F24.3）。規則在 `ForkOutputRestartPolicy`
enum ForkOutputRestart {
    /// 每個音源一個：接過了沒有、接上的閘門
    final class Slot: @unchecked Sendable {
        private let lock = NSLock()
        private var gate: Gate?

        func attachOnce(_ source: some MicrophoneInput) {
            lock.withLock {
                guard gate == nil, let upstream = source.onInterruption else { return }
                let created = Gate(upstream: upstream)
                gate = created
                // 通知在 AVAudioEngine 自己的執行緒送來；跟上游一樣轉到主執行緒再決定
                source.onInterruption = { counted in
                    DispatchQueue.main.async { MainActor.assumeIsolated { created.receive(counted: counted) } }
                }
                ForkOutputRestart.current.value = Weak(created)
                #if DEBUG
                ForkOutputRestart.debugLastGate.value = created
                ForkOutputRestart.debugSource.value = WeakSource(source)
                #endif
                log.info("F24: output restart backoff attached")
            }
        }
    }

    struct Weak: @unchecked Sendable { weak var gate: Gate? ; init(_ gate: Gate?) { self.gate = gate } }

    /// 這場錄音結束：取消正在等的那一次、閘門失效（之後的通知、到點的計時器都不交給上游）
    @MainActor
    static func recordingEnded() {
        guard let gate = current.value.gate else { return }
        gate.end()
        if guarding { current.value = Weak(nil) }
    }

    /// 停止時要不要讓閘門失效（正式版一定是；DEBUG 的 `maoutput stopguard off` 是失效對照）
    static var guarding: Bool {
        #if DEBUG
        return !stopGuardDisabled.value
        #else
        return true
        #endif
    }
    #if DEBUG
    static let stopGuardDisabled = LockedValue(false)
    #endif
    /// 最新一場錄音的閘門：上一場還在等的那一次到點時已經不是它，就不交給上游（`Recorder` 是同一個，會重開到新的錄音）
    static let current = LockedValue(Weak(nil))

    /// 一個麥克風音源的閘門：「只有輸出變了」照 `ForkOutputRestartPolicy` 決定什麼時候交給上游原本的閉包
    final class Gate: @unchecked Sendable {
        private let upstream: (Bool) -> Void
        // 下面這些只在主執行緒碰
        private var policy = ForkOutputRestartPolicy()
        private var timer: DispatchWorkItem?
        /// 這場錄音結束了（`recordingEnded`）
        private var ended = false
        #if DEBUG
        private let born = ProcessInfo.processInfo.systemUptime
        private(set) var events: [[String: Any]] = []
        private(set) var counts: [String: Int] = [:]
        private(set) var maxHold = 0.0
        /// 結束之後還交給上游的次數（應該一直是 0；失效對照時會增加）
        private(set) var afterStop = 0
        #endif

        init(upstream: @escaping (Bool) -> Void) { self.upstream = upstream }

        /// 錄音結束：取消正在等的那一次，之後都不交給上游（REV-UF2 P3）
        @MainActor
        func end() {
            ended = true
            note("stopped", ProcessInfo.processInfo.systemUptime)
            guard ForkOutputRestart.guarding else { return }
            timer?.cancel()
            timer = nil
            policy.cancel()
        }

        /// 結束了而且有守著：不交給上游
        @MainActor
        private var closed: Bool { ended && ForkOutputRestart.guarding }

        @MainActor
        private func handOff(_ counted: Bool) {
            #if DEBUG
            if ended { afterStop += 1 }
            #endif
            upstream(counted)
        }

        @MainActor
        func receive(counted: Bool) {
            let now = ProcessInfo.processInfo.systemUptime
            if closed {
                note("afterEnd", now)
                return
            }
            if counted {
                if policy.counted(at: now) {
                    timer?.cancel()
                    timer = nil
                }
                note("counted", now)
                handOff(true)
                return
            }
            switch policy.output(at: now) {
            case .forward:
                note("forward", now)
                handOff(false)
            case .hold(let until):
                note("hold", now, until - now)
                let item = DispatchWorkItem { [weak self] in
                    MainActor.assumeIsolated { self?.fire() }
                }
                timer = item
                DispatchQueue.main.asyncAfter(deadline: .now() + max(0, until - now), execute: item)
            case .joined:
                note("joined", now)
            case .dropped:
                note("dropped", now)
            }
        }

        @MainActor
        private func fire() {
            timer = nil
            let now = ProcessInfo.processInfo.systemUptime
            policy.fire(at: now)
            if closed {
                note("afterEnd", now)
                return
            }
            guard ForkOutputRestart.current.value.gate === self else {
                note("stale", now)
                return
            }
            note("fire", now)
            handOff(false)
        }

        @MainActor
        private func note(_ kind: String, _ now: Double, _ hold: Double? = nil) {
            #if DEBUG
            counts[kind, default: 0] += 1
            if let hold { maxHold = max(maxHold, hold) }
            if events.count < 400 {
                var event: [String: Any] = ["t": ((now - born) * 1000).rounded() / 1000, "kind": kind]
                if let hold { event["hold"] = (hold * 1000).rounded() / 1000 }
                events.append(event)
            }
            #endif
        }

        #if DEBUG
        @MainActor
        var debugInfo: [String: Any] {
            ["counts": counts, "maxHold": maxHold, "events": events, "holding": timer != nil, "ended": ended, "afterStop": afterStop]
        }
        #endif
    }

    #if DEBUG
    struct WeakSource: @unchecked Sendable { weak var source: AudioSource?; init(_ source: AudioSource?) { self.source = source } }
    /// 最新接上的音源（`maoutput fire` 用）
    static let debugSource = LockedValue(WeakSource(nil))
    /// 最新接上的閘門（強參考，錄音停止後也讀得到它的紀錄；只在 DEBUG）
    static let debugLastGate = LockedValue<Gate?>(nil)
    #endif
}
