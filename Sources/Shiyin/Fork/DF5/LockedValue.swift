import Foundation

/// 跨執行緒讀寫的小值（fork design DF5）：每次讀寫只短暫拿鎖，不會等正在進行的重新連接。
/// 換麥克風在主執行緒寫 UID、重新連接在背景佇列讀，沒有鎖就是資料競態（2026-11-16 審查用 TSan 證實）。
/// 用在上游 AudioSources 的 MicrophoneSource、FileSource（`// MA-FORK(DF5)`）；上游哪天自己加鎖就刪掉
final class LockedValue<Value>: @unchecked Sendable {
    private let lock = NSLock()
    private var stored: Value
    init(_ value: Value) { stored = value }
    var value: Value {
        get { lock.withLock { stored } }
        set { lock.withLock { stored = newValue } }
    }
    /// 同一次拿鎖裡換成新值、回傳舊值（取出並清除用；F16 復原的提示）
    func exchange(_ newValue: Value) -> Value {
        lock.withLock {
            let old = stored
            stored = newValue
            return old
        }
    }
}

/// `LockedValue` 的屬性包裝（fork design §F0.7 第七次整併）：上游 AudioSources 的屬性宣告前只加 `@ForkLocked`，
/// 每次讀寫照樣經過 `LockedValue` 的鎖。包裝是 struct，裡面的 `LockedValue` 參照只在建構時設定（`nonmutating set`）
@propertyWrapper
struct ForkLocked<Value>: @unchecked Sendable {
    private let storage: LockedValue<Value>
    init(wrappedValue: Value) { storage = LockedValue(wrappedValue) }
    var wrappedValue: Value {
        get { storage.value }
        nonmutating set { storage.value = newValue }
    }
}
