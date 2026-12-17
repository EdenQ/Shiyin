import SwiftUI

/// fork 的共用入口（fork design §F0.2、§F10.6）：上游檔各只有 1 行接點，以後的 fork 功能加在這裡、不再加接點。
/// AppModel 啟動時：`ForkStartup.install(self)   // MA-FORK(F0)`（原本是 F3 的靜音，位置不變；F3 在 5.5.1 退場，DF18）
@MainActor
enum ForkStartup {
    static func install(_ model: AppModel) {
        ForkUpstream55.install()    // F15：F3 退場的設定搬移、不跳拾音雲端的帳號彈窗
        ForkBackup.install(model)   // F10：定期備份資料庫
        ForkIsland.install(model)   // F11：記下主視窗所在的螢幕（錄音島放在哪個螢幕）
        ForkVoiceScores.install(model)   // F12：聲紋的分數、來源紀錄用的資料庫
        ForkUndoNotice.install(model)    // F16：復原合併時的提示多一句「合併時刪掉的聲音樣本不會回來」
        ForkQuietRecording.install(model)   // F20：錄音中不播提示音（通知的聲音在 Notifier.post 的接點）
        ForkReviewQueue.install(model)      // F21：依回答修正做完時，再拿掉期間確認、略過的題目
        ForkOutputRestart.install(model)    // F24：錄音結束時讓「只有輸出變了」的閘門失效（REV-UF2 P3）
        ForkStartMicPaused.install(model)   // F25：開始錄音時先暫停麥克風（onStarted 交給上游的暫停）
    }
}

/// 「MA」選單（AppCommands 的 `ForkAppMenuCommands(model: model)   // MA-FORK(F0)`，原本是 F7 的 `BrandAboutCommand()`）
struct ForkAppMenuCommands: Commands {
    let model: AppModel

    var body: some Commands {
        BrandAboutCommand()                   // F7：關於 MA
        ForkBackupMenuCommands(model: model)  // F10：立即備份、打開備份資料夾
    }
}

/// 設定「錄音與轉錄 → 提醒與快捷鍵」最後的 fork 列（SettingsView 的 `ForkRecordingSettingsRows()   // MA-FORK(F0)`，
/// 原本是 F3 的靜音快捷鍵開關；fork design §F0.7）。以後這一段的 fork 設定加在這裡、不再加接點
struct ForkRecordingSettingsRows: View {
    var body: some View {
        ForkIslandScreenRow()   // F11：錄音島放在哪個螢幕
        ForkStartMicPausedRow()   // F25：開始錄音時先暫停麥克風
    }
}
