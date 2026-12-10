import CoreAudio
import Foundation

/// F22：電腦沒在播聲音時不誤報重新連接（fork design §F22、DF30）。
/// 電腦聲音的擷取（process tap 的聚合裝置，autostart）在沒有程式播放聲音時不送資料；上游的看門狗把「3 秒沒資料」當成斷線一直重開。
/// 這次連接還沒收過資料就不算中斷；收過之後中斷照上游；還沒收過但別的程式在播放連續 10 秒以上才算（保底）。
/// 接點：`Recorder.watchdog` 判斷中斷的那一行（`// MA-FORK(F22)`）。依問題描述自己寫（上游 5.5.1 起是 AGPL）
@MainActor
enum ForkTapIdle {
    /// 上游看門狗的門檻：超過幾秒沒資料算中斷
    nonisolated static let stallSeconds: Double = 3
    /// 保底：還沒收過資料，但別的程式在播放連續這麼久，才算中斷
    nonisolated static let playingSeconds: Double = 10
    /// 背景查「別的程式在播放」的最短間隔
    nonisolated static let probeInterval: Double = 2

    /// DEBUG `matapidle off`：失效對照，回到上游（`secondsSinceSamples > 3`）
    nonisolated static let disabled = LockedValue(false)
    /// DEBUG `matapidle silent on`：判斷時把電腦聲音當成從這次連接開始都沒收到資料（擷取還沒開始送；寫檔照樣）
    nonisolated static let simulateSilent = LockedValue(false)
    /// DEBUG `matapidle playing on|off`：保底用的「別的程式在播放」固定成有、沒有；nil 照真的查
    nonisolated static let forcePlaying = LockedValue<Bool?>(nil)

    /// 一次錄音（一個 writer）的狀態，只在主執行緒（看門狗）讀寫
    private struct State {
        var writer: ObjectIdentifier
        /// 開始錄音那一次連接的開始時間（systemUptime）：fork 第一次看到這個 writer 的時間
        var firstSeen: Double
        /// 這次連接的開始時間（systemUptime）；換了連接就重設下面兩個
        var connection: Double
        /// 這次連接已經記過「等播放」
        var waitingLogged = false
        /// 保底：別的程式從什麼時候開始一直在播放（systemUptime）；nil 是沒在播或不知道
        var playingSince: Double?
        var lastDecision = ""
        var heard = false
        #if DEBUG
        /// 判斷改變的時間（開始錄音後幾秒）和新的判斷
        var events: [[String: Any]] = []
        #endif
    }
    private static var state: State?
    /// 背景查詢的結果：有程式在播放（nil 是不知道），查的時間
    private nonisolated static let probe = LockedValue<(playing: Bool?, at: Double)>((nil, -1))
    private nonisolated static let probing = LockedValue(false)
    private nonisolated static let probeQueue = DispatchQueue(label: "com.weiwei.shiyin.fork.tapidle", qos: .utility)

    /// 看門狗：這個聲道算不算中斷（上游原本是 `writer.secondsSinceSamples(channel) > 3`）
    /// - system：這個聲道是電腦聲音；since：上游記的這個聲道最近一次重新連接完的時間（nil 是開始錄音那一次）
    static func stalled(_ writer: RecordingWriter, _ channel: Int, system: Bool, since: Date?) -> Bool {
        let elapsed = writer.secondsSinceSamples(channel)
        guard system else { return elapsed > stallSeconds }   // 麥克風：上游原樣
        let now = ProcessInfo.processInfo.systemUptime
        let id = ObjectIdentifier(writer)
        if state?.writer != id { state = State(writer: id, firstSeen: now, connection: now) }
        guard var st = state else { return elapsed > stallSeconds }
        let connection = since.map { now - Date().timeIntervalSince($0) } ?? st.firstSeen
        if abs(connection - st.connection) > 0.001 {   // 重新連接過：新的連接從頭算
            st.connection = connection
            st.waitingLogged = false
            st.playingSince = nil
        }
        let gap = effective(elapsed, now: now, connection: st.connection)
        st.heard = now - gap > st.connection
        let result: Bool
        if disabled.value {   // 失效對照：上游
            result = gap > stallSeconds
            st.lastDecision = "upstream"
        } else if st.heard {
            result = gap > stallSeconds   // 收過之後中斷：照上游
            st.lastDecision = result ? "stalled" : "receiving"
        } else if gap <= stallSeconds {
            result = false
            st.lastDecision = "starting"
        } else {
            // 還沒收過：等播放；別的程式在播放連續 10 秒以上才算中斷（保底）
            let playing = othersPlaying(now: now)
            if playing == true {
                if st.playingSince == nil { st.playingSince = max(now, st.connection) }
            } else {
                st.playingSince = nil
            }
            result = st.playingSince.map { now - $0 >= playingSeconds } ?? false
            st.lastDecision = result ? "backstop" : "waiting"
            if !result && !st.waitingLogged {
                st.waitingLogged = true
                log.info("F22: system audio waiting for playback (channel \(channel)), not treated as interrupted")
            } else if result {
                log.info("F22: system audio silent while another app plays for \(Int(now - (st.playingSince ?? now))) s, reconnecting")
            }
        }
        #if DEBUG
        if (st.events.last?["decision"] as? String) != st.lastDecision {
            st.events.append(["t": ((now - st.firstSeen) * 10).rounded() / 10, "decision": st.lastDecision])
        }
        #endif
        state = st
        return result
    }

    /// 判斷用的「多久沒收到資料」：DEBUG `matapidle silent` 時當成從這次連接開始都沒收到
    private static func effective(_ elapsed: Double, now: Double, connection: Double) -> Double {
        #if DEBUG
        if simulateSilent.value { return now - connection }
        #endif
        return elapsed
    }

    /// 別的程式（不算自己）有沒有在播放聲音：用上一次背景查的結果，需要時再排一次查詢（不在主執行緒讀 HAL，§50.2）
    private static func othersPlaying(now: Double) -> Bool? {
        #if DEBUG
        if let forced = forcePlaying.value { return forced }
        #endif
        let last = probe.value
        if now - last.at >= probeInterval, !probing.exchange(true) {
            probeQueue.async {
                let playing = queryOthersPlaying()
                probe.value = (playing, ProcessInfo.processInfo.systemUptime)
                probing.value = false
            }
        }
        return last.at < 0 ? nil : last.playing
    }

    /// HAL 的 process 物件裡，PID 不是自己、正在跑輸出的有沒有；讀不到回 nil
    nonisolated static func queryOthersPlaying() -> Bool? {
        var address = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyProcessObjectList,
                                                 mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
        var size: UInt32 = 0
        let system = AudioObjectID(kAudioObjectSystemObject)
        guard AudioObjectGetPropertyDataSize(system, &address, 0, nil, &size) == noErr else { return nil }
        var objects = [AudioObjectID](repeating: 0, count: Int(size) / MemoryLayout<AudioObjectID>.size)
        guard AudioObjectGetPropertyData(system, &address, 0, nil, &size, &objects) == noErr else { return nil }
        let own = ProcessInfo.processInfo.processIdentifier
        for object in objects.prefix(Int(size) / MemoryLayout<AudioObjectID>.size) {
            var pid: pid_t = 0
            var pidSize = UInt32(MemoryLayout<pid_t>.size)
            var pidAddress = AudioObjectPropertyAddress(mSelector: kAudioProcessPropertyPID,
                                                        mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
            guard AudioObjectGetPropertyData(object, &pidAddress, 0, nil, &pidSize, &pid) == noErr, pid != own else { continue }
            var running: UInt32 = 0
            var runSize = UInt32(MemoryLayout<UInt32>.size)
            var runAddress = AudioObjectPropertyAddress(mSelector: kAudioProcessPropertyIsRunningOutput,
                                                        mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
            if AudioObjectGetPropertyData(object, &runAddress, 0, nil, &runSize, &running) == noErr, running != 0 { return true }
        }
        return false
    }

    #if DEBUG
    /// `matapidle state`：這次錄音 fork 的狀態
    static var debugInfo: [String: Any] {
        guard let st = state else { return ["active": false] }
        let now = ProcessInfo.processInfo.systemUptime
        return ["active": true, "connectionAge": now - st.connection, "heard": st.heard, "waitingLogged": st.waitingLogged,
                "playingFor": st.playingSince.map { now - $0 } ?? -1, "decision": st.lastDecision,
                "probe": probe.value.playing.map { $0 ? "playing" : "silent" } ?? "unknown", "events": st.events]
    }
    #endif
}
