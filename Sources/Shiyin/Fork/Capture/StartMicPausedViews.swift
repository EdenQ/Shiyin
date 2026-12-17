import SwiftUI

/// 設定「錄音與轉錄」的 fork 列（`ForkRecordingSettingsRows`）：開始錄音時先暫停麥克風（fork design §F25.3）
struct ForkStartMicPausedRow: View {
    @AppStorage(ForkStartMicPaused.key) private var enabled = false

    var body: some View {
        Toggle("開始錄音時先暫停麥克風", isOn: $enabled)
        Text("只在錄「麥克風＋電腦聲音」時有用：開始錄音時麥克風先暫停、只錄電腦聲音，要說話時按麥克風圖示或 ⇧⌘M 繼續。")
            .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
    }
}
