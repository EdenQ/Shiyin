import Foundation

/// 合併上游 5.5.0 時 fork 的決定（fork design §F15、DF18、DF19）。由 `ForkStartup.install` 呼叫，不另外加接點。
@MainActor
enum ForkUpstream55 {
    /// F3 退場後設定只搬一次（fork 自己的鍵，§F15.1）
    static let muteMigratedKey = "maMuteHotKeyMigrated"
    /// F3 的「錄音中按 ⌃⌥⌘M 靜音」開關（4.7.x～5.1.2 的設定鍵，留著不刪：降回 5.1.2 時照舊）
    static let legacyMuteHotKeyKey = "muteHotKey"

    static func install(_ defaults: UserDefaults = .standard) {
        migrateMuteHotKey(defaults)
        ForkCloud.markAccountPromptSeen(defaults)
    }

    /// F15.1：F3 的 ⌃⌥⌘M 關掉過的使用者，上游的暫停麥克風快捷鍵也設成關（只做一次，之後照上游的設定）
    static func migrateMuteHotKey(_ defaults: UserDefaults) {
        guard !defaults.bool(forKey: muteMigratedKey) else { return }
        if defaults.object(forKey: legacyMuteHotKeyKey) != nil, !defaults.bool(forKey: legacyMuteHotKeyKey) {
            defaults.set(false, forKey: AppSettings.micHotKeyKey)
        }
        defaults.set(true, forKey: muteMigratedKey)
    }
}

/// 上游的「拾音雲端」（R136）在會議助手不顯示（F15.4、DF19）
enum ForkCloud {
    /// 帳號的雲端那一格（引導、設定、彈窗共用的 `AccountChooser.visibleRows`，`// MA-FORK(F15)` 1 行）
    nonisolated static let hidden = true

    /// 舊用戶的「帳號」彈窗（R136.4）當成已經看過；`accountPromptCloud` 也設成 true，上游以後打開雲端時不會再跳
    @MainActor
    static func markAccountPromptSeen(_ defaults: UserDefaults) {
        if !defaults.bool(forKey: AppSettings.accountPromptShownKey) { defaults.set(true, forKey: AppSettings.accountPromptShownKey) }
        if !defaults.bool(forKey: AppSettings.accountPromptCloudKey) { defaults.set(true, forKey: AppSettings.accountPromptCloudKey) }
    }
}

extension Brand {
    /// 上游在一段文字前面接 "\n\n" 的那一段（`ShareMailText` 的「還沒有拾音：<官網>」，`// MA-FORK(F15)` 1 行）：
    /// 品牌把整句換成空字串時（F15.5）連空行一起拿掉，內文最後不多出空行
    nonisolated static func paragraph(_ text: String) -> String {
        text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? "" : "\n\n" + text
    }
}
