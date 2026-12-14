import Foundation
import GRDB

/// IG2（fork design §F17.5）：一般錄音匯入的「這次匯入結束」＝這場的轉錄工作排好了。
/// 查資料庫的部分放這裡：`ForkImportGuard.swift` 不碰 `AppDatabase`（資料庫升級檢查只編那個檔）
extension ForkImportGuard {
    /// `Importer.importFile` 複製錄音那一行（`// MA-FORK(F17)`）：取代 `copyItem(at: url, to: meeting.audioURL)`
    static func installFile(from source: URL, to meeting: Meeting, db: AppDatabase) throws {
        let id = meeting.id ?? -1
        try installFile(from: source, to: meeting) {
            (try? db.pool.read { d in
                try Bool.fetchOne(d, sql: "SELECT EXISTS (SELECT 1 FROM jobs WHERE meeting_id = ?)", arguments: [id])
            }) == true
        }
    }
}
