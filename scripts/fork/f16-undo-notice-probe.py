#!/usr/bin/env python3
"""F16 復原的提示（fork design §F16.4「復原的提示」、§F16.9 第 18 項，FIX-S9）的離線驗證：不開 app。

把真的 `UndoNotice.swift`、`SpeakerUndo.swift`、`ForkVoiceLearnMigration.swift`、`LockedValue.swift` 跟 GRDB 編成一個小程式，
AppModel 換成只有 noticeMessage、selection 的 Observation 替身，資料庫用記憶體裡的 SQLite。驗證：
- 中、英文介面：待換的提示換成加長版
- 交易回滾：不留待換（原本留著的也清掉）；交易提交前看不到待換
- 提示連續改成 nil、切到別場、別的提示：只清不換，之後同一句也不換
- 觀察的回呼不留住 model（弱引用）
- 升級前的合併（migration 補的附表沒有 merge_from）：中、英文說明都排待換，merge_from 仍是 NULL；
  升級前的非合併、名字不是快照裡的說話者、附表 SHA 不合：不排
用法：python3 scripts/fork/f16-undo-notice-probe.py [--scratch-path <swift build 的暫存>]（要先 swift build 過，用裡面的 GRDB.o）
exit 0 通過、1 不符
"""
import argparse
import json
import plistlib
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument('--scratch-path', type=Path, default=Path.home() / 'Library/Caches/ShiyinBuild')
args = ap.parse_args()
SRC = ROOT / 'Sources/Shiyin'
BUILD = args.scratch_path

STUBS = r'''
import Foundation
import Observation
import GRDB
import os

/// AppModel 的替身：只有 noticeMessage、selection（跟 @Observable 一樣，值相同時不通知）
@MainActor final class AppModel: Observable {
    private let registrar = ObservationRegistrar()
    private var notice: String?
    private var selected: Int64? = 1
    var noticeMessage: String? {
        get { registrar.access(self, keyPath: \AppModel.noticeMessage); return notice }
        set { if notice == newValue { return }; registrar.withMutation(of: self, keyPath: \AppModel.noticeMessage) { notice = newValue } }
    }
    var selection: Int64? {
        get { registrar.access(self, keyPath: \AppModel.selection); return selected }
        set { if selected == newValue { return }; registrar.withMutation(of: self, keyPath: \AppModel.selection) { selected = newValue } }
    }
}
let log = Logger(subsystem: "local.fork.undonotice", category: "probe")
enum Clock { static func now() -> String { "now" } }
struct SpeakerName: Codable, FetchableRecord, TableRecord {
    static let databaseTableName = "speakers"
    static let databaseColumnDecodingStrategy = DatabaseColumnDecodingStrategy.convertFromSnakeCase
    var idx: Int
    var meetingId: Int64
    var personId: Int64?
    var name: String
    var embedding: Data?
    var learnVoice: Bool
    var suggestedName: String?
    var suggestionReason: String?
    var suggestionTime: String?
}
enum ForkRetranscribe { static func voiceHash(_ data: Data?) -> String? { data.map(ForkVoiceLearnMigration.hex) } }
enum ForkVoiceLearn {
    static func same(hashA: String?, idxA: Int, nameA: String, personA: Int64?, hashB: String?, idxB: Int, nameB: String, personB: Int64?) -> Bool {
        ForkVoiceLearnMigration.same(hashA, idxA, nameA, personA, hashB, idxB, nameB, personB)
    }
}
'''

MAIN = r'''
import Foundation
import GRDB
import Observation

var failures = 0
func check(_ name: String, _ ok: Bool, _ detail: String = "") {
    print((ok ? "PASS " : "FAIL ") + name + (detail.isEmpty ? "" : "：\(detail)"))
    if !ok { failures += 1 }
}

let schema = """
    CREATE TABLE speaker_undo (meeting_id INTEGER PRIMARY KEY, snapshot TEXT, label TEXT);
    CREATE TABLE ma_speaker_undo_extra (meeting_id INTEGER PRIMARY KEY, snapshot_sha TEXT, speakers_json TEXT,
        created_at TEXT, merge_from INTEGER, merge_into INTEGER, merge_hash TEXT,
        merge_samples_json TEXT DEFAULT '[]', rejects_json TEXT DEFAULT '[]');
    CREATE TABLE speakers (idx INTEGER, meeting_id INTEGER, name TEXT, person_id INTEGER, embedding BLOB,
        learn_voice INTEGER, suggested_name TEXT, suggestion_reason TEXT, suggestion_time TEXT);
    CREATE TABLE voiceprints (id INTEGER, meeting_id INTEGER, audio_source TEXT, speaker_idx INTEGER);
    CREATE TABLE meeting_edits (meeting_id INTEGER);
    CREATE TABLE ma_retranscribe_pending (op_id TEXT);
    CREATE TABLE ma_retranscribe_suggestion (sid TEXT);
    """

/// 升級前留下的一筆復原：快照有 a、b 兩位，說明 label；現在（復原放回之後）兩位都在；跑真的 migration 補值
func legacy(_ label: String, names: (String, String) = ("Dee", "Cy"), breakSha: Bool = false) throws -> (DatabaseQueue, String) {
    let dbq = try DatabaseQueue()
    let snap = #"{"speakers":[{"idx":1,"name":"\#(names.0)","personId":1},{"idx":2,"name":"\#(names.1)","personId":2}]}"#
    try dbq.write { db in
        try db.execute(sql: schema)
        try db.execute(sql: "INSERT INTO speakers (idx, meeting_id, name, person_id, learn_voice) VALUES (1, 1, ?, 1, 1), (2, 1, ?, 2, 1)",
                       arguments: [names.0, names.1])
        try db.execute(sql: "INSERT INTO speaker_undo VALUES (1, ?, ?)", arguments: [snap, label])
        try ForkVoiceLearnMigration.backfill(db)
        if breakSha { try db.execute(sql: "UPDATE ma_speaker_undo_extra SET snapshot_sha = 'x'") }
    }
    return (dbq, snap)
}

@main struct Probe {
    @MainActor
    static func main() async throws {
        let en = CommandLine.arguments.contains("en")
        let tick = { try await Task.sleep(for: .milliseconds(40)) }
        let label = String(localized: "把「\("Bob")」合併到「\("Amy")」")
        let original = String(localized: "已復原：\(label)")
        let long = String(localized: "已復原：\(label)。這場合併時刪掉的聲音樣本不會回來。")
        check("[\(en ? "en" : "zh")] 翻譯：原句、加長版是這個介面語言", en ? original.hasPrefix("Undone: Merge") && long.hasSuffix("won't come back.")
                                                              : original.hasPrefix("已復原：把") && long.hasSuffix("聲音樣本不會回來。"), long)
        let model = AppModel()
        ForkUndoNotice.install(model)

        // 1. 正常：提交後的待換 → 換成加長版、待換清掉
        ForkUndoNotice.pending.value = .init(meetingId: 1, label: label)
        model.noticeMessage = original
        try await tick()
        check("待換 → 換成加長版、待換清掉", model.noticeMessage == long && ForkUndoNotice.pending.value == nil, model.noticeMessage ?? "nil")

        // 2. 連續通知：同一輪改成原句又改成 nil → 只清不換；之後同一句不換
        ForkUndoNotice.pending.value = .init(meetingId: 1, label: label)
        model.noticeMessage = original
        model.noticeMessage = nil
        try await tick()
        check("提示連續改成 nil：待換清掉", ForkUndoNotice.pending.value == nil)
        model.noticeMessage = original
        try await tick()
        check("提示連續改成 nil 之後：同一句不換", model.noticeMessage == original, model.noticeMessage ?? "nil")
        model.noticeMessage = nil; try await tick()

        // 3. 切到別場：清掉；切回來同一句不換
        ForkUndoNotice.pending.value = .init(meetingId: 1, label: label)
        model.selection = 2
        try await tick()
        check("切到別場：待換清掉", ForkUndoNotice.pending.value == nil)
        model.selection = 1; try await tick()
        model.noticeMessage = original
        try await tick()
        check("切回來：同一句不換", model.noticeMessage == original, model.noticeMessage ?? "nil")
        model.noticeMessage = nil; try await tick()

        // 4. 別的提示：清掉、不換
        ForkUndoNotice.pending.value = .init(meetingId: 1, label: label)
        model.noticeMessage = "別的提示"
        try await tick()
        check("別的提示：待換清掉、提示不動", ForkUndoNotice.pending.value == nil && model.noticeMessage == "別的提示")
        model.noticeMessage = nil; try await tick()

        // 5. 弱引用：觀察不留住 model
        weak var weakModel: AppModel?
        do {
            let transient = AppModel()
            weakModel = transient
            ForkUndoNotice.install(transient)
        }
        check("觀察的回呼不留住 model", weakModel == nil)

        // 6. 新的合併：交易提交前看不到待換，提交後才有；回滾不留（原本留著的也清掉）
        let (dbq, snap) = try legacy(label, names: ("Amy", "Bob"))
        try await dbq.write { db in
            try ForkSpeakerUndo.noteMerge(db, meetingId: 1, from: 2, into: 1, mergedHash: nil)
        }
        let emptyInside = LockedValue<Bool?>(nil)   // 交易裡看到的待換是不是空的
        try await dbq.write { db in
            try ForkSpeakerUndo.finish(db, meetingId: 1, snapshot: snap)
            emptyInside.value = ForkUndoNotice.pending.value == nil
        }
        check("新的合併：交易裡還沒有待換、提交後才有", emptyInside.value == true && ForkUndoNotice.pending.value == .init(meetingId: 1, label: label),
              "\(String(describing: ForkUndoNotice.pending.value))")
        enum Injected: Error { case rollback }
        do {
            try await dbq.write { db in
                try ForkSpeakerUndo.finish(db, meetingId: 1, snapshot: snap)
                throw Injected.rollback
            }
        } catch Injected.rollback {}
        check("交易回滾：不留待換（提交過的那筆也清掉）", ForkUndoNotice.pending.value == nil, "\(String(describing: ForkUndoNotice.pending.value))")
        model.noticeMessage = original
        try await tick()
        check("交易回滾之後：同一句不換", model.noticeMessage == original, model.noticeMessage ?? "nil")
        model.noticeMessage = nil; try await tick()

        // 7. 升級前的復原（migration 補的附表，merge_from 是 NULL）
        for (name, lbl, names, expect, breakSha) in [
            ("升級前的合併（中文說明）", "把「Cy」合併到「Dee」", ("Dee", "Cy"), true, false),
            ("升級前的合併（英文說明）", "Merge “Cy” into “Dee”", ("Dee", "Cy"), true, false),
            ("升級前的合併（簡中說明）", "把“Cy”合并到“Dee”", ("Dee", "Cy"), true, false),
            ("升級前的「這句是誰說的」", "把一句改成「新的說話者」說的", ("Dee", "Cy"), false, false),
            ("升級前：說明像合併、名字不是快照裡的說話者", "把「Zed」合併到「Dee」", ("Dee", "Cy"), false, false),
            ("升級前：說明像合併、兩個名字是同一位", "把「Dee」合併到「Dee」", ("Dee", "Cy"), false, false),
            ("升級前的合併、附表 SHA 不合", "把「Cy」合併到「Dee」", ("Dee", "Cy"), false, true),
        ] {
            ForkUndoNotice.pending.value = nil
            let (db2, snap2) = try legacy(lbl, names: names, breakSha: breakSha)
            let mergeFrom = try await db2.write { db -> Int? in
                try ForkSpeakerUndo.finish(db, meetingId: 1, snapshot: snap2)
                return try Int.fetchOne(db, sql: "SELECT merge_from FROM ma_speaker_undo_extra")
            }
            let got = ForkUndoNotice.pending.value
            check("\(name)：\(expect ? "排待換" : "不排")、merge_from 仍是 NULL",
                  (expect ? got == .init(meetingId: 1, label: lbl) : got == nil) && mergeFrom == nil, "\(String(describing: got)) merge_from=\(String(describing: mergeFrom))")
        }
        // 升級前的合併 → 提示換成加長版（說明是升級前存的語言）
        ForkUndoNotice.pending.value = .init(meetingId: 1, label: "把「Cy」合併到「Dee」")
        model.noticeMessage = String(localized: "已復原：\("把「Cy」合併到「Dee」")")
        try await tick()
        check("升級前的合併：提示換成加長版", model.noticeMessage == String(localized: "已復原：\("把「Cy」合併到「Dee」")。這場合併時刪掉的聲音樣本不會回來。"),
              model.noticeMessage ?? "nil")
        print("復原的提示 probe（\(en ? "en" : "zh")）：\(failures == 0 ? "PASS" : "FAIL \(failures) 項")")
        exit(failures == 0 ? 0 : 1)
    }
}
'''


def main():
    grdb = BUILD / 'debug/GRDB.o'
    if not grdb.exists():
        sys.exit(f'找不到 {grdb}：先 swift build（--scratch-path {BUILD}）')
    with tempfile.TemporaryDirectory(prefix='f16-undo-notice-probe-') as root:
        tmp = Path(root)
        app = tmp / 'Probe.app/Contents'
        (app / 'MacOS').mkdir(parents=True)
        keys = ['已復原：%@', '已復原：%@。這場合併時刪掉的聲音樣本不會回來。', '把「%@」合併到「%@」']
        entries = json.loads((ROOT / 'Resources/Localizable.xcstrings').read_text())['strings']
        for lang in ('en', 'zh-Hant'):
            res = app / f'Resources/{lang}.lproj'
            res.mkdir(parents=True)
            table = ({k: entries[k]['localizations'][lang]['stringUnit']['value'] for k in keys} if lang == 'en' else {k: k for k in keys})
            (res / 'Localizable.strings').write_bytes(plistlib.dumps(table))
        (app / 'Info.plist').write_bytes(plistlib.dumps({'CFBundleIdentifier': 'local.fork.undonotice.probe', 'CFBundlePackageType': 'APPL',
                                                         'CFBundleExecutable': 'Probe', 'CFBundleDevelopmentRegion': 'zh-Hant'}))
        (tmp / 'Main.swift').write_text(MAIN)
        (tmp / 'Stubs.swift').write_text(STUBS)
        subprocess.run(['xcrun', 'swiftc', '-swift-version', '5', '-parse-as-library', '-module-cache-path', str(tmp / 'modules'),
                        '-I', str(BUILD / 'debug'), '-I', str(BUILD / 'debug/Modules'),
                        '-I', str(BUILD / 'checkouts/GRDB.swift/Sources/GRDBSQLite'),
                        str(tmp / 'Main.swift'), str(tmp / 'Stubs.swift'), str(SRC / 'Fork/Voiceprints/UndoNotice.swift'),
                        str(SRC / 'Fork/Voiceprints/SpeakerUndo.swift'), str(SRC / 'Fork/Store/ForkVoiceLearnMigration.swift'),
                        str(SRC / 'Fork/DF5/LockedValue.swift'), str(grdb), '-lsqlite3', '-o', str(app / 'MacOS/Probe')], check=True)
        bad = 0
        for lang in ('zh-Hant', 'en'):
            bad |= subprocess.run([str(app / 'MacOS/Probe'), '-AppleLanguages', f'({lang})', 'en' if lang == 'en' else 'zh']).returncode
    print('PASS f16-undo-notice-probe' if not bad else 'FAIL f16-undo-notice-probe')
    sys.exit(1 if bad else 0)


main()
