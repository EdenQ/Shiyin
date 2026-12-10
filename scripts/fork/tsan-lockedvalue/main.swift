// DF5 的資料競態檢查（fork design §F-UP 的 §50.2、DF5；PLAN-fork-5.0 §8.1 第 11 項）。
// LockedValue 由 run.sh 從 Sources/Shiyin/Capture/AudioSources.swift 原樣取出（LockedValue.swift），不碰硬體：
// 背景佇列（同 Recorder 的 deviceQueue）一直 start()（讀 UID、寫 current），主執行緒同時一直換 UID、讀 current。
// 參數 locked：照 MicrophoneSource、FileSource 的寫法用 LockedValue 存；plain：改回普通屬性（對照組，TSan 應該報告競態）。
// run.sh 另外用拿掉 lock.withLock 的 LockedValue 編一份跑 locked（nolock 對照組）。要用 -O -wmo 編：泛型特化後 TSan 才看得到 LockedValue 裡的讀寫
import Foundation

struct Device: Equatable { var uid: String; var name: String }

protocol Source: AnyObject {
    var deviceUID: String { get set }
    var current: Device? { get set }
}

/// 照 AudioSources.swift 的 MicrophoneSource：uidState、currentState 是 LockedValue，對外是計算屬性
final class LockedSource: Source {
    private let uidState = LockedValue("")
    private let currentState = LockedValue<Device?>(nil)
    var deviceUID: String {
        get { uidState.value }
        set { uidState.value = newValue }
    }
    var current: Device? {
        get { currentState.value }
        set { currentState.value = newValue }
    }
}

/// 對照組：4.7.6 以前的寫法（普通屬性）
final class PlainSource: Source {
    var deviceUID = ""
    var current: Device?
}

let mode = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "locked"
// DF5FLAKY（2026-12-10）：原本一段 30,000 輪。機器忙（CI runner）時對照組 plain 偶爾沒被 TSan 報告（本機忙碌時 15/20）：
// 一個執行緒自己跑很久時，TSan 會回收較早的存取紀錄，另一邊之後的存取就比對不到。
// 改成 15 段、每段 2,000 輪（總輪數一樣），每段用新的物件、有起跑屏障，兩邊在同一段裡一定一起跑。
// 屏障只在每段開始前建立先後關係，段裡的讀寫照樣沒有同步：locked 靠 LockedValue、plain 照樣是競態
let episodes = 15
let rounds = 2_000
let deviceQueue = DispatchQueue(label: "deviceQueue")
var seen = 0

for episode in 0..<episodes {
    let source: Source = mode == "plain" ? PlainSource() : LockedSource()
    let ready = DispatchSemaphore(value: 0)
    let go = DispatchSemaphore(value: 0)
    let done = DispatchSemaphore(value: 0)
    deviceQueue.async {
        ready.signal()
        go.wait()
        for i in 0..<rounds {
            let uid = source.deviceUID                                       // start() 一開始讀一次 UID 當快照
            source.current = Device(uid: uid, name: "mic \(episode)-\(i)")   // 開始收音後寫正在收音的裝置
        }
        done.signal()
    }
    ready.wait()   // 背景已經在 deviceQueue 上跑起來、等在起跑線
    go.signal()
    for i in 0..<rounds {
        source.deviceUID = "uid-\(i % 7)"                                    // 換麥克風
        if source.current != nil { seen += 1 }                               // 更新畫面時讀
    }
    done.wait()
}
print("\(mode): \(episodes)×\(rounds) rounds done, current seen \(seen) times")
