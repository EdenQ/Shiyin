#!/usr/bin/env python3
"""F16 重新辨識的繼承作用域（fork design §F16.3「暫存的分域」）：不開 app，把 VoiceRebuild.swift、VoiceScopeCheck.swift
跟最小的替身一起編譯，兩個暫存資料庫、兩個執行緒交錯走 openInherit／inheritCandidates／noteInherit／before。

用法：python3 scripts/fork/f16-scope-check.py [--scratch-path <建置暫存>] [--rev <git 版本>]
  --rev 只換 VoiceRebuild.swift 的版本（例如修正前的 d469564a），用來看修正前會失敗。先完成 DEBUG 建置（要 GRDB.o）。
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
    let pool: DatabasePool
    init(path: String) throws {
        pool = try DatabasePool(path: path)
        try pool.write { db in
            try db.execute(sql: """
                CREATE TABLE meetings (id INTEGER PRIMARY KEY, title TEXT, meeting_date TEXT, source_filename TEXT, audio_file TEXT, created_at TEXT, updated_at TEXT);
                CREATE TABLE speakers (meeting_id INTEGER, idx INTEGER, name TEXT, name_source TEXT DEFAULT 'default', person_id INTEGER,
                                       embedding BLOB, learn_voice INTEGER DEFAULT 1, PRIMARY KEY (meeting_id, idx));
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
let data = try JSONSerialization.data(withJSONObject: result, options: [.sortedKeys])
print(String(decoding: data, as: UTF8.self))
'''

with tempfile.TemporaryDirectory(prefix='ma-f16-scope-') as w:
    work = Path(w)
    rebuild = ((subprocess.run(['git', '-C', str(ROOT), 'show', f'{args.rev}:Sources/Shiyin/Fork/Voiceprints/VoiceRebuild.swift'],
                               check=True, capture_output=True, text=True).stdout) if args.rev
               else (ROOT / 'Sources/Shiyin/Fork/Voiceprints/VoiceRebuild.swift').read_text())
    # 只要作用域相關的部分：relearnInherited 等在別的檔，DEBUG 的 pools／回執也一起編
    (work / 'VoiceRebuild.swift').write_text(rebuild)
    (work / 'Stubs.swift').write_text(STUBS)
    (work / 'main.swift').write_text(MAIN)
    products = args.scratch_path / 'debug'
    grdb = args.scratch_path / 'checkouts/GRDB.swift/Sources/GRDBSQLite'
    obj = products / 'GRDB.o'
    if not obj.exists():
        raise SystemExit('Missing DEBUG GRDB.o; run the DEBUG build first')
    exe = work / 'scope-check'
    subprocess.run(['xcrun', 'swiftc', '-swift-version', '5', '-D', 'DEBUG', '-module-cache-path', str(work / 'modules'),
                    '-I', str(products), '-I', str(grdb),
                    str(work / 'main.swift'), str(work / 'Stubs.swift'), str(work / 'VoiceRebuild.swift'),
                    str(ROOT / 'Sources/Shiyin/Fork/Voiceprints/VoiceScopeCheck.swift'),
                    str(ROOT / 'Sources/Shiyin/Fork/SpeakerTags/SpeakerTagging.swift'),
                    str(obj), '-lsqlite3', '-o', str(exe)], check=True, timeout=600)
    try:
        run = subprocess.run([str(exe), str(work)], capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired as e:   # 同步點卡住：保留已經印出的內容（REV3-F16impl P3）
        raise SystemExit(f'FAIL 驗證程式逾時（120 秒）：{(e.stdout or b"")!r} {(e.stderr or b"")!r}')
    if run.returncode != 0:
        raise SystemExit(f'FAIL 驗證程式 exit {run.returncode}：{run.stderr.strip()[-2000:]}')
    out = run.stdout
    result = json.loads(out.strip().splitlines()[-1])
    bad = sorted(k for k, v in result.items() if v is not True)
    for k in sorted(result):
        print(('ok   ' if result[k] is True else 'FAIL ') + k)
    if bad:
        raise SystemExit(f'FAIL 繼承作用域與回執：{", ".join(bad)}')
    print(f'PASS 繼承作用域與回執：{len(result)} 項（兩庫交錯、手動另立、同名、沒有作用域的執行緒、中途放棄；同秒回滾、兩次提交後的舊回呼、同秒同 job 先 A 後 B、同代只認一次）')
