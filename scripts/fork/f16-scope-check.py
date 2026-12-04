#!/usr/bin/env python3
"""F16 重新辨識的繼承作用域（fork design §F16.3「暫存的分域」）：不開 app，把 VoiceRebuild.swift、VoiceScopeCheck.swift
跟最小的替身一起編譯，兩個暫存資料庫、兩個執行緒交錯走 openInherit／inheritCandidates／noteInherit／before。

用法：python3 scripts/fork/f16-scope-check.py [--scratch-path <建置暫存>] [--rev <git 版本>] [--no-mutate]
  --rev 只換 VoiceRebuild.swift 的版本（例如修正前的 d469564a），用來看修正前會失敗。先完成 DEBUG 建置（要 GRDB.o）。
  沒有 --rev 時，通過後再跑失效對照（MUTATIONS）：把 VoiceRebuild.swift 的關鍵條件拿掉，指定的項目一定要 FAIL。
"""
import argparse
import json
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ap = argparse.ArgumentParser(description=__doc__)
ap.add_argument('--scratch-path', type=Path, default=Path.home() / 'Library/Caches/ShiyinBuild')
ap.add_argument('--rev')
ap.add_argument('--no-mutate', action='store_true')
args = ap.parse_args()

STUBS = r'''
import Foundation
import GRDB
import CryptoKit
import os

let log = Logger(subsystem: "ma.f16.scope-check", category: "check")
extension Error { var logSummary: String { String(describing: self) } }
enum Clock { static func now() -> String { ISO8601DateFormatter().string(from: Date()) } }
enum AppSettings { static var voiceprints = false }

struct SpeakerName: Codable, FetchableRecord, PersistableRecord, Hashable {
    static let databaseTableName = "speakers"
    static let databaseColumnDecodingStrategy = DatabaseColumnDecodingStrategy.convertFromSnakeCase
    static let databaseColumnEncodingStrategy = DatabaseColumnEncodingStrategy.convertToSnakeCase
    var meetingId: Int64
    var idx: Int
    var name: String
    var nameSource: String = "default"
    var personId: Int64?
    var embedding: Data?
    var learnVoice: Bool = true
    var speechSeconds: Double = 0
}
struct SpeakerTag: Codable, FetchableRecord, TableRecord {
    static let databaseTableName = "speaker_tags"
    static let databaseColumnDecodingStrategy = DatabaseColumnDecodingStrategy.convertFromSnakeCase
    var id: Int64?; var meetingId: Int64; var start: Double; var end: Double; var name: String
    var tag: SpeakerTagging.Tag { SpeakerTagging.Tag(start: start, end: end, name: name) }
}
struct Segment: Codable, FetchableRecord, TableRecord, SpeakerSpan {
    static let databaseTableName = "segments"
    var id: Int64?; var start: Double; var end: Double; var speaker: Int?
}
enum ForkRetranscribe {
    static let voiceThreshold = 0.80
    static func fingerprint(_ entries: [(idx: Int, embedding: Data?)]) -> String {
        let text = entries.sorted { $0.idx < $1.idx }.map { "\($0.idx):\($0.embedding?.base64EncodedString() ?? "-")" }.joined(separator: "\n")
        return SHA256.hash(data: Data(text.utf8)).map { String(format: "%02x", $0) }.joined()
    }
    static func fingerprint(_ db: Database, _ meetingId: Int64) throws -> String {
        let rows = try Row.fetchAll(db, sql: "SELECT idx, embedding FROM speakers WHERE meeting_id = ?", arguments: [meetingId])
        return fingerprint(rows.map { (idx: $0["idx"] as Int, embedding: $0["embedding"] as Data?) })
    }
    static func fingerprint(_ rows: [SpeakerName]) -> String { fingerprint(rows.map { (idx: $0.idx, embedding: $0.embedding) }) }
    static func after(_ app: AppDatabase, _ meetingId: Int64, op: String?) throws {}
}
enum ForkVoiceLearn {
    enum Reason { case tag(op: String) }
    static func learn(_ app: AppDatabase, _ meetingId: Int64, idx: Int, name: String, source: String, reason: Reason) throws {}
}
final class AppDatabase: @unchecked Sendable {
    static let voiceprintMinimumSeconds = 8.0
    let pool: DatabasePool
    init(path: String) throws {
        pool = try DatabasePool(path: path)
        try pool.write { db in
            try db.execute(sql: """
                CREATE TABLE meetings (id INTEGER PRIMARY KEY, title TEXT, meeting_date TEXT, source_filename TEXT, audio_file TEXT, created_at TEXT, updated_at TEXT);
                CREATE TABLE speakers (meeting_id INTEGER, idx INTEGER, name TEXT, name_source TEXT DEFAULT 'default', person_id INTEGER,
                                       embedding BLOB, learn_voice INTEGER DEFAULT 1, speech_seconds REAL DEFAULT 0, PRIMARY KEY (meeting_id, idx));
                CREATE TABLE speaker_tags (id INTEGER PRIMARY KEY, meeting_id INTEGER, start REAL, end REAL, name TEXT, kind TEXT, created_at TEXT);
                CREATE TABLE segments (id INTEGER PRIMARY KEY, meeting_id INTEGER, seq INTEGER, start REAL, end REAL, text TEXT, speaker INTEGER, kind TEXT);
                CREATE TABLE jobs (id INTEGER PRIMARY KEY, meeting_id INTEGER, kind TEXT, status TEXT, created_at TEXT NOT NULL, started_at TEXT);
                CREATE TABLE people (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL);
                CREATE TABLE voiceprints (id INTEGER PRIMARY KEY, person_id INTEGER NOT NULL, embedding BLOB NOT NULL, audio_source TEXT NOT NULL,
                                          meeting_id INTEGER, speaker_idx INTEGER, created_at TEXT NOT NULL);
                CREATE TABLE ma_retranscribe_pending (meeting_id INTEGER PRIMARY KEY, fingerprint TEXT NOT NULL, payload TEXT NOT NULL,
                                                      created_at TEXT NOT NULL, op_id TEXT);
                CREATE TABLE ma_voice_rebuild (meeting_id INTEGER PRIMARY KEY, op_id TEXT, kind TEXT, fingerprint TEXT, tag_learn_json TEXT,
                                               job_id INTEGER, job_started TEXT, created_at TEXT);
                """)
        }
    }
    func speakers(_ meetingId: Int64) throws -> [SpeakerName] {
        try pool.read { db in try SpeakerName.filter(Column("meeting_id") == meetingId).order(Column("idx")).fetchAll(db) }
    }
}
'''

MAIN = r'''
import Foundation
let dir = URL(fileURLWithPath: CommandLine.arguments[1])
let a = try AppDatabase(path: dir.appendingPathComponent("a.sqlite").path)
let b = try AppDatabase(path: dir.appendingPathComponent("b.sqlite").path)
var result = try ForkVoiceScopeCheck.run(a, b)
let c = try AppDatabase(path: dir.appendingPathComponent("c.sqlite").path)
try c.pool.write { db in try db.execute(sql: "INSERT INTO meetings (id, title) VALUES (1, 'r')") }
for (k, v) in try ForkVoiceScopeCheck.receipts(c) { result["receipt." + k] = v }
for (k, v) in ForkVoiceScopeCheck.keep0() { result["keep0." + k] = v }
let data = try JSONSerialization.data(withJSONObject: result, options: [.sortedKeys])
print(String(decoding: data, as: UTF8.self))
'''

# 失效對照（fork design §F16.9 合併後補「排隊」）：(名稱, [(原文, 換成)], 一定要 FAIL 的項目)
MUTATIONS = [
    ('不看工作狀態', [("AND status = 'running' AND kind IN", "AND kind IN")],
     ['receipt.queuedJobNotReceipt', 'receipt.cancelledJobNotReceipt', 'receipt.failedJobNotReceipt']),
    ('不看工作種類', [("AND status = 'running' AND kind IN ('transcribe', 'rediarize')", "AND status = 'running'")],
     ['receipt.otherKindNotReceipt']),
    ('不止一筆也給回執', [('return rows.count == 1 ? Receipt(', 'return !rows.isEmpty ? Receipt(')],
     ['receipt.twoRunningNotReceipt']),
    ('認領不核對回執和嘗試代號', [('(row["job_id"] as Int64?) == receipt.id, (row["job_started"] as String?) == receipt.started else { return }',
                                 'true else { return }'),
                                ('            guard attempt else { return }\n', '')],
     ['receipt.cancelledAfterCommitLeavesNext', 'receipt.rollbackAfterOpLeavesCommitted']),
    # KEEP0（fork design §F16.3、§F16.9 第 16 項）
    ('KEEP0 一半也觸發', [('zero / total > 0.5', 'zero / total >= 0.5')], ['keep0.timeHalfNotTriggered']),
    ('KEEP0 不看最短秒數', [('zero / total > 0.5, zero >= keepMinimumSeconds', 'zero / total > 0.5'),
                         ('where candidates.contains(n.idx) && n.seconds >= keepMinimumSeconds && usable(n.vector)', 'where candidates.contains(n.idx) && usable(n.vector)')],
     ['keep0.timeShortNotTriggered', 'keep0.voiceShortNotTriggered']),
    ('KEEP0 不看候選（名字沿用的也改）', [('for (new, byOld) in shares where candidates.contains(new) {', 'for (new, byOld) in shares {'),
                                    ('for n in new where candidates.contains(n.idx) && ', 'for n in new where ')],
     ['keep0.timeNotCandidateUnchanged', 'keep0.voiceMappedNotCandidate']),
    ('KEEP0 聲音不看門檻', [('if declinedAtTop && top >= ForkRetranscribe.voiceThreshold', 'if declinedAtTop')],
     ['keep0.voiceUnlikeNotTriggered']),
    # FIX-KEEP0（REV-KEEP0 P3-1）：改回只看 max(by:) 的那一位（同分時取第一個）→ 可學的在前面時漏掉
    ('KEEP0 同分照輸入順序', [('let declinedAtTop = scored.contains { !$0.item.learn && $0.score == top }',
                            'let declinedAtTop = scored.max(by: { $0.score < $1.score }).map { !$0.item.learn } ?? false')],
     ['keep0.voiceTieLearnableFirst']),
]


def build_and_run(rebuild, work, tag):
    (work / 'VoiceRebuild.swift').write_text(rebuild)
    products = args.scratch_path / 'debug'
    grdb = args.scratch_path / 'checkouts/GRDB.swift/Sources/GRDBSQLite'
    obj = products / 'GRDB.o'
    if not obj.exists():
        raise SystemExit('Missing DEBUG GRDB.o; run the DEBUG build first')
    exe = work / f'scope-check-{tag}'
    keep0 = [] if 'keepDeclinedByTime' in rebuild else ['-D', 'MA_NO_KEEP0']   # --rev 換成 KEEP0 之前的版本：那一組不編
    subprocess.run(['xcrun', 'swiftc', '-swift-version', '5', '-D', 'DEBUG', *keep0, '-module-cache-path', str(work / 'modules'),
                    '-I', str(products), '-I', str(grdb),
                    str(work / 'main.swift'), str(work / 'Stubs.swift'), str(work / 'VoiceRebuild.swift'),
                    str(ROOT / 'Sources/Shiyin/Fork/Voiceprints/VoiceScopeCheck.swift'),
                    str(ROOT / 'Sources/Shiyin/Fork/SpeakerTags/SpeakerTagging.swift'),
                    str(obj), '-lsqlite3', '-o', str(exe)], check=True, timeout=600)
    data = work / f'data-{tag}'
    data.mkdir()
    try:
        run = subprocess.run([str(exe), str(data)], capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired as e:   # 同步點卡住：保留已經印出的內容（REV3-F16impl P3）
        raise SystemExit(f'FAIL 驗證程式逾時（120 秒）：{(e.stdout or b"")!r} {(e.stderr or b"")!r}')
    if run.returncode != 0:
        raise SystemExit(f'FAIL 驗證程式 exit {run.returncode}：{run.stderr.strip()[-2000:]}')
    return json.loads(run.stdout.strip().splitlines()[-1])


with tempfile.TemporaryDirectory(prefix='ma-f16-scope-') as w:
    work = Path(w)
    rebuild = ((subprocess.run(['git', '-C', str(ROOT), 'show', f'{args.rev}:Sources/Shiyin/Fork/Voiceprints/VoiceRebuild.swift'],
                               check=True, capture_output=True, text=True).stdout) if args.rev
               else (ROOT / 'Sources/Shiyin/Fork/Voiceprints/VoiceRebuild.swift').read_text())
    # 只要作用域相關的部分：relearnInherited 等在別的檔，DEBUG 的 pools／回執也一起編
    (work / 'Stubs.swift').write_text(STUBS)
    (work / 'main.swift').write_text(MAIN)
    result = build_and_run(rebuild, work, 'main')
    bad = sorted(k for k, v in result.items() if v is not True)
    for k in sorted(result):
        print(('ok   ' if result[k] is True else 'FAIL ') + k)
    if bad:
        raise SystemExit(f'FAIL 繼承作用域與回執：{", ".join(bad)}')
    print(f'PASS 繼承作用域與回執：{len(result)} 項（兩庫交錯、手動另立、同名、沒有作用域的執行緒、中途放棄；同秒回滾、兩次提交後的舊回呼、'
          f'同秒同 job 先 A 後 B、同代只認一次；排隊的其他種類、取消時點）')
    if not args.rev and not args.no_mutate:
        missed = []
        for i, (label, edits, expect) in enumerate(MUTATIONS):
            mutated = rebuild
            for old, new in edits:
                if mutated.count(old) != 1:
                    raise SystemExit(f'FAIL 失效對照「{label}」：找不到要拿掉的原文（{old[:60]}）')
                mutated = mutated.replace(old, new)
            got = build_and_run(mutated, work, f'mut{i}')
            not_failed = [k for k in expect if got.get(k) is True]
            print(('ok   ' if not not_failed else 'FAIL ') + f'失效對照「{label}」：{", ".join(expect)} 都 FAIL'
                  + (f'（仍通過：{", ".join(not_failed)}）' if not_failed else ''))
            if not_failed:
                missed.append(label)
        if missed:
            raise SystemExit(f'FAIL 失效對照：{"、".join(missed)} 時指定的項目沒有 FAIL')
        print(f'PASS 失效對照：{len(MUTATIONS)} 組，拿掉關鍵條件時指定的項目都 FAIL')
