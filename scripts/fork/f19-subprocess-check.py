#!/usr/bin/env python3
"""外部程式結束後不再等背景程序（requirements F19、fork design §F19.3）。check.sh #21。

--offline：從 repo 抽出真的 Subprocess.swift（含 MA-FORK(F19) 接點）、Fork/Services/ForkSubprocess.swift，加上最小的
  Paths.subprocessEnvironment 編成小程式，用 /bin/sh 腳本當子程序：
  - (a) 馬上以 exit 1 結束、背景程序佔著管線：2 秒左右回報、stderr 完整；
  - (b) stdout 4 MB、stderr 1 MB（最後一行沒有換行），沒有／有背景程序：逐位元組完整、onLine 的行對得上；
  - (c) 取消（照 JobRunner：terminate() 再 task.cancel()）：CLI 在跑、CLI 已經結束只剩背景程序、不理 SIGTERM、還沒啟動就取消；
  - 逾時、啟動失敗、同時 40 個；TSan 再編一次跑 (a)(b)(c)；
  - 持續寫入的背景程序（每 10 ms、寫得比讀快）、CLI 馬上結束後取消（20 次）、跨讀取段落的 UTF-8（REV-UF3）；
  - 失效對照（--disabled，上游的寫法）：(a)、CLI 結束後才取消，都要等到背景程序結束；
    unboundedDrain：寫得比讀快的案例超過期限；lateGroupLookup：快速退出後取消，背景程序活下來；
    lateCancelOnLaunch＋exitBeforeWatch：啟動前取消＋CLI 馬上結束，背景程序活下來（REV2-UF3）。
<SHIYIN_HOME> <shiyinctl> --tools <資料夾>：對一個用 -debugToolDirectory <資料夾> 開著的 DEBUG 版（暫存 SHIYIN_HOME、測試 bundle id），
  資料夾裡放假的 claude，`llmprovider claude`，示範會議 resummarize：(a) 失敗、(b) 大量輸出成功、(c) 取消；
  --control 時 `masubprocess off` 做 (a) 的失效對照（再 on 回來）。
用法：python3 scripts/fork/f19-subprocess-check.py --offline [--out <資料夾>] [--control]
      python3 scripts/fork/f19-subprocess-check.py <SHIYIN_HOME> <shiyinctl> --tools <資料夾> --out <資料夾> [--control]
exit 0 通過、1 不符、2 沒辦法跑。
"""
import argparse
import json
import os
import signal
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument('home', type=Path, nargs='?')
ap.add_argument('ctl', type=Path, nargs='?')
ap.add_argument('--tools', type=Path)
ap.add_argument('--out', type=Path)
ap.add_argument('--offline', action='store_true')
ap.add_argument('--control', action='store_true')
ap.add_argument('--fixtures', type=Path, default=ROOT / 'shared/golden/fixtures.json')
args = ap.parse_args()
OUT = (args.out or Path(tempfile.mkdtemp(prefix='f19-'))).resolve()
OUT.mkdir(parents=True, exist_ok=True)
LOG = open(OUT / 'f19.log', 'w')
results = []
GRACE = 2.0


def say(text):
    print(text); LOG.write(text + '\n'); LOG.flush()


def check(name, ok, detail=''):
    results.append((name, bool(ok), detail))
    say(f'{"PASS" if ok else "FAIL"} {name}' + (f'：{detail}' if detail else ''))
    return bool(ok)


HARNESS = r"""// F19 離線小程式（scripts/fork/f19-subprocess-check.py 寫出、編譯）：真的 Subprocess.swift＋ForkSubprocess.swift
import Foundation
import os

let log = Logger(subsystem: "com.weiwei.shiyin.f19-harness", category: "f19")
enum Paths { static func subprocessEnvironment() -> [String: String] { ProcessInfo.processInfo.environment } }

let argv = CommandLine.arguments
let outPath = argv[1], dir = argv[2]
let only = Set(argv.count > 3 ? argv[3].split(separator: ",").map(String.init) : [])
let hold = argv.count > 4 ? argv[4] : "40"   // 背景程序佔著管線幾秒
ForkSubprocess.disabled.value = argv.contains("--disabled")
ForkSubprocess.unboundedDrain.value = argv.contains("--unbounded")
ForkSubprocess.lateGroupLookup.value = argv.contains("--late-group")
ForkSubprocess.lateCancelOnLaunch.value = argv.contains("--late-cancel")

nonisolated(unsafe) var results: [[String: Any]] = []
func want(_ name: String) -> Bool { only.isEmpty || only.contains(name) }
func sh(_ script: String) -> Subprocess {
    Subprocess(URL(fileURLWithPath: "/bin/sh"), ["-c", script], directory: URL(fileURLWithPath: dir))
}
func pidIn(_ file: String) -> Int32? {
    (try? String(contentsOfFile: dir + "/" + file, encoding: .utf8)).flatMap { Int32($0.trimmingCharacters(in: .whitespacesAndNewlines)) }
}
/// 還在跑（殭屍不算：F19 送完訊號才回收 CLI，回收前它是殭屍）
func running(_ p: pid_t) -> Bool {
    var info = kinfo_proc()
    var size = MemoryLayout<kinfo_proc>.stride
    var mib: [Int32] = [CTL_KERN, KERN_PROC, KERN_PROC_PID, p]
    guard sysctl(&mib, 4, &info, &size, nil, 0) == 0, size > 0 else { return false }
    return info.kp_proc.p_stat != 5   // SZOMB
}
func alive(_ file: String) -> Bool { pidIn(file).map(running) ?? false }
func cleanup(_ files: [String]) { for f in files { if let p = pidIn(f) { kill(p, SIGKILL) }; unlink(dir + "/" + f) } }
func describe(_ r: SubprocessResult) -> [String: Any] {
    ["status": r.status, "signal": r.reason == .uncaughtSignal, "stdoutBytes": r.stdout.count, "stderrBytes": r.stderr.utf8.count,
     "stderrTail": r.stderrTail(200)]
}
func record(_ name: String, _ fields: [String: Any]) {
    var row = fields; row["name"] = name; results.append(row)
    FileHandle.standardError.write(Data("\(name): \(fields)\n".utf8))
}
final class Lines: @unchecked Sendable {
    let lock = NSLock(); var items: [String] = []
    func add(_ s: String) { lock.withLock { items.append(s) } }
}

// (a) 馬上失敗、背景程序佔著管線
if want("fail-held") {
    cleanup(["bg.pid"])
    let start = Date()
    let r = try await sh("cat > /dev/null; sleep \(hold) & echo $! > bg.pid; echo 'fake claude failed' >&2; exit 1").run(input: Data(repeating: 65, count: 200_000))
    record("fail-held", describe(r).merging(["elapsed": Date().timeIntervalSince(start), "bgAliveAfter": alive("bg.pid")]) { $1 })
    cleanup(["bg.pid"])
}
// 正常、沒有背景程序：不多等
if want("fast") {
    let start = Date()
    let r = try await sh("echo hi; echo warn >&2").run()
    record("fast", describe(r).merging(["elapsed": Date().timeIntervalSince(start), "stdout": String(decoding: r.stdout, as: UTF8.self)]) { $1 })
}
// (b) 大量輸出（stdout 4 MB、stderr 1 MB，最後一行沒有換行），沒有／有背景程序
for (name, prefix) in [("big", ""), ("big-held", "sleep \(hold) & echo $! > bg.pid; ")] where want(name) {
    cleanup(["bg.pid"])
    let lines = Lines()
    let start = Date()
    let r = try await sh(prefix + "cat big-out.txt; cat big-err.txt >&2; exit 0").run(onLine: { lines.add($0) })
    let expected = try Data(contentsOf: URL(fileURLWithPath: dir + "/big-out.txt"))
    let expectedErr = try String(contentsOfFile: dir + "/big-err.txt", encoding: .utf8)
    let joined = lines.lock.withLock { lines.items.joined(separator: "\n") }
    record(name, describe(r).merging(["elapsed": Date().timeIntervalSince(start),
                                      "stdoutSame": r.stdout == expected, "stderrSame": r.stderr == expectedErr,
                                      "lines": lines.lock.withLock { lines.items.count },
                                      "linesSame": joined == String(decoding: expected, as: UTF8.self)]) { $1 })
    cleanup(["bg.pid"])
}
// (c) 取消：照 JobRunner 的 cancelAction（terminate() 再 task.cancel()）
func cancelCase(_ name: String, script: String, after: Double) async {
    cleanup(["bg.pid", "main.pid"])
    let sub = sh(script)
    let task = Task { try await sub.run(input: Data("x".utf8)) }
    try? await Task.sleep(for: .seconds(after))
    let cancelAt = Date()
    sub.terminate(); task.cancel()
    var fields: [String: Any] = [:]
    do { fields = describe(try await task.value) } catch { fields["error"] = "\(error)" }
    fields["sinceCancel"] = Date().timeIntervalSince(cancelAt)
    try? await Task.sleep(for: .milliseconds(500))
    fields["mainAliveAfter"] = alive("main.pid"); fields["bgAliveAfter"] = alive("bg.pid")
    try? await Task.sleep(for: .seconds(3.5))   // SIGKILL 之後
    fields["bgAliveAfter4s"] = alive("bg.pid")
    fields["mainReapedAfter4s"] = pidIn("main.pid").map { kill($0, 0) == -1 } ?? true   // 殭屍也回收了
    record(name, fields)
    cleanup(["bg.pid", "main.pid"])
}
if want("cancel-running") {
    await cancelCase("cancel-running", script: "echo $$ > main.pid; sleep \(hold) & echo $! > bg.pid; sleep 30", after: 1)
}
if want("cancel-held") {   // CLI 已經結束、只剩背景程序佔著管線時取消（在 2 秒等待裡）
    await cancelCase("cancel-held", script: "sleep \(hold) & echo $! > bg.pid; exit 3", after: 0.6)
}
if want("cancel-ignoreterm") {   // 不理 SIGTERM 的 CLI：3 秒後 SIGKILL
    await cancelCase("cancel-ignoreterm", script: "trap '' TERM; echo $$ > main.pid; sleep \(hold) & echo $! > bg.pid; while :; do sleep 1; done", after: 1)
}
if want("cancel-before") {
    cleanup(["main.pid"])
    let sub = sh("echo $$ > main.pid; sleep 30")
    let start = Date()
    let task = Task { () -> SubprocessResult in
        while !Task.isCancelled { try? await Task.sleep(for: .milliseconds(10)) }
        return try await sub.run()
    }
    task.cancel()
    var fields: [String: Any] = [:]
    do { fields = describe(try await task.value) } catch { fields["error"] = "\(error)" }
    fields["elapsed"] = Date().timeIntervalSince(start)
    try? await Task.sleep(for: .milliseconds(500))
    fields["mainAliveAfter"] = alive("main.pid")
    record("cancel-before", fields)
    cleanup(["main.pid"])
}
// 逾時：timeout 1 秒，背景程序也結束
if want("timeout") {
    cleanup(["bg.pid"])
    let start = Date()
    var fields: [String: Any] = [:]
    do { fields = describe(try await sh("sleep \(hold) & echo $! > bg.pid; sleep 30").run(timeout: 1)) }
    catch let error as SubprocessError { fields["timeoutError"] = true; fields["error"] = error.localizedDescription }
    catch { fields["error"] = "\(error)" }
    fields["elapsed"] = Date().timeIntervalSince(start)
    try? await Task.sleep(for: .seconds(3.5))
    fields["bgAliveAfter4s"] = alive("bg.pid")
    record("timeout", fields)
    cleanup(["bg.pid"])
}
// 啟動失敗：找不到程式時丟出錯誤，不會卡住
if want("launch-fail") {
    let start = Date()
    var fields: [String: Any] = [:]
    do { _ = try await Subprocess(URL(fileURLWithPath: dir + "/no-such-tool"), []).run(); fields["threw"] = false }
    catch { fields["threw"] = true }
    fields["elapsed"] = Date().timeIntervalSince(start)
    record("launch-fail", fields)
}
// 持續寫入的背景程序（REV-UF3 P2-1）：CLI 先寫尾端再開背景程序、exit 1；背景程序每 10 ms 寫一行
func tails(_ r: SubprocessResult) -> [String: Any] {
    ["stdoutHasTail": String(decoding: r.stdout, as: UTF8.self).hasPrefix("TAIL-OUT\n"), "stderrHasTail": r.stderr.hasPrefix("TAIL-ERR\n")]
}
if want("persist-10ms") {
    cleanup(["bg.pid"])
    let start = Date()
    let r = try await sh("printf 'TAIL-OUT\\n'; printf 'TAIL-ERR\\n' >&2; ( while :; do echo out; echo err >&2; sleep 0.01; done ) & echo $! > bg.pid; exit 1").run()
    record("persist-10ms", describe(r).merging(tails(r)) { $1 }.merging(["elapsed": Date().timeIntervalSince(start)]) { $1 })
    cleanup(["bg.pid"])
}
// 背景程序用最快速度寫（yes 的 1 KB 行），onLine 每行 50 µs 讓讀的一方追不上（管線一直有資料）；6 秒時結束寫的程序（讓上一版停得下來）
if want("persist-fast") {
    cleanup(["bg.pid"])
    let start = Date()
    let watchdog = DispatchWorkItem { if let p = pidIn("bg.pid") { kill(p, SIGKILL) } }
    DispatchQueue.global().asyncAfter(deadline: .now() + 6, execute: watchdog)
    let r = try await sh("printf 'TAIL-OUT\\n'; printf 'TAIL-ERR\\n' >&2; yes \"$(printf '%01000d' 0)\" & echo $! > bg.pid; exit 1")
        .run(onLine: { _ in usleep(50) })
    let elapsed = Date().timeIntervalSince(start)
    watchdog.cancel()
    record("persist-fast", describe(r).merging(tails(r)) { $1 }.merging(["elapsed": elapsed, "bgAliveAfter": alive("bg.pid")]) { $1 })
    cleanup(["bg.pid"])
}
// CLI 開背景程序後馬上結束，在 2 秒等待裡取消，重複 20 次（REV-UF3 P2-2）
if want("fastexit-cancel") {
    var survived = 0, slow = 0
    for _ in 0..<20 {
        cleanup(["bg.pid"])
        let sub = sh("sleep 30 & echo $! > bg.pid; exit 0")
        let task = Task { try await sub.run() }
        try? await Task.sleep(for: .milliseconds(300))
        let at = Date()
        sub.terminate(); task.cancel()
        _ = try? await task.value
        if Date().timeIntervalSince(at) > 1 { slow += 1 }
        try? await Task.sleep(for: .milliseconds(300))
        if alive("bg.pid") { survived += 1 }
        cleanup(["bg.pid"])
    }
    record("fastexit-cancel", ["runs": 20, "bgSurvived": survived, "slowReturns": slow])
}
// 啟動前就取消＋CLI 開背景程序後馬上結束（REV2-UF3 P2），20 次；stress 時先等 CLI 結束才開始監看
func cancelBeforeFastExit(_ name: String, stress: Bool) async {
    ForkSubprocess.exitBeforeWatch.value = stress
    defer { ForkSubprocess.exitBeforeWatch.value = false }
    var survived = 0, slow = 0, errors = 0, exited4 = 0, signaled = 0, bgStarted = 0
    for _ in 0..<20 {
        cleanup(["bg.pid"])
        let sub = sh("sleep 30 & echo $! > bg.pid; exit 4")
        let start = Date()
        let task = Task { () -> SubprocessResult in
            while !Task.isCancelled { try? await Task.sleep(for: .milliseconds(5)) }
            return try await sub.run()
        }
        task.cancel()
        do {
            let r = try await task.value
            if r.reason == .exit && r.status == 4 { exited4 += 1 } else if r.reason == .uncaughtSignal { signaled += 1 }
        } catch { errors += 1 }
        if Date().timeIntervalSince(start) > 3 { slow += 1 }
        try? await Task.sleep(for: .milliseconds(400))
        if pidIn("bg.pid") != nil { bgStarted += 1 }
        if alive("bg.pid") { survived += 1 }
        cleanup(["bg.pid"])
    }
    record(name, ["runs": 20, "bgSurvived": survived, "bgStarted": bgStarted, "slowReturns": slow, "errors": errors,
                  "exited4": exited4, "signaled": signaled])
}
if want("cancel-before-fastexit") { await cancelBeforeFastExit("cancel-before-fastexit", stress: false) }
if want("cancel-before-fastexit-stress") { await cancelBeforeFastExit("cancel-before-fastexit-stress", stress: true) }
// UTF-8 多位元組字元跨讀取段落：很長的中文行（3 位元組的字，64 KB 一定切在字中間）
if want("utf8") {
    let lines = Lines()
    let r = try await sh("cat utf8-out.txt; cat utf8-err.txt >&2").run(onLine: { lines.add($0) })
    let expected = try String(contentsOfFile: dir + "/utf8-out.txt", encoding: .utf8)
    let expectedErr = try String(contentsOfFile: dir + "/utf8-err.txt", encoding: .utf8)
    let joined = lines.lock.withLock { lines.items.joined(separator: "\n") }
    record("utf8", ["linesSame": joined + "\n" == expected, "lines": lines.lock.withLock { lines.items.count },
                    "stderrSame": r.stderr == expectedErr, "stdoutSame": r.stdout == Data(expected.utf8)])
}
// 一次跑很多個（同時）：資料都對、描述子沒有漏
if want("many") {
    let before = (try? FileManager.default.contentsOfDirectory(atPath: "/dev/fd").count) ?? -1
    let start = Date()
    let oks = await withTaskGroup(of: Bool.self) { group in
        for i in 0..<40 {
            group.addTask {
                guard let r = try? await sh("printf 'n%d\\n' \(i); printf 'e%d' \(i) >&2; exit \(i % 3)").run() else { return false }
                return String(decoding: r.stdout, as: UTF8.self) == "n\(i)\n" && r.stderr == "e\(i)" && r.status == Int32(i % 3)
            }
        }
        var all = true
        for await ok in group { all = all && ok }
        return all
    }
    try? await Task.sleep(for: .milliseconds(300))
    let after = (try? FileManager.default.contentsOfDirectory(atPath: "/dev/fd").count) ?? -1
    record("many", ["allOk": oks, "elapsed": Date().timeIntervalSince(start), "fdBefore": before, "fdAfter": after])
}

let data = try JSONSerialization.data(withJSONObject: ["disabled": ForkSubprocess.disabled.value, "rows": results], options: [.prettyPrinted])
try data.write(to: URL(fileURLWithPath: outPath))
"""


def build(work, sanitize=False):
    src = (ROOT / 'Sources/Shiyin/Services/Subprocess.swift').read_text()
    if '// MA-FORK(F19)' not in src:
        check('前置／Subprocess.swift 有 F19 的接點', False)
        return None
    (work / 'main.swift').write_text(HARNESS)
    exe = work / ('harness-tsan' if sanitize else 'harness')
    files = [work / 'main.swift', ROOT / 'Sources/Shiyin/Services/Subprocess.swift',
             ROOT / 'Sources/Shiyin/Fork/Services/ForkSubprocess.swift', ROOT / 'Sources/Shiyin/Fork/DF5/LockedValue.swift']
    cmd = ['xcrun', 'swiftc', '-D', 'DEBUG', '-module-cache-path', str(work / 'mc'), '-o', str(exe), *map(str, files)]
    cmd[2:2] = ['-sanitize=thread'] if sanitize else ['-O']
    r = subprocess.run(cmd, capture_output=True, text=True)
    (work / f'build{"-tsan" if sanitize else ""}.log').write_text(r.stdout + r.stderr)
    ok = check(f'前置／離線小程式編得過（真的 Subprocess.swift、ForkSubprocess{"，TSan" if sanitize else ""}）', r.returncode == 0, r.stderr[-400:])
    return exe if ok else None


def harness(exe, run_dir, tag, only='', hold='40', disabled=False, env=None, extra=()):
    out = OUT / f'offline-{tag}.json'
    cmd = [str(exe), str(out), str(run_dir), only, hold] + (['--disabled'] if disabled else []) + list(extra)
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600, env=env)
    (OUT / f'offline-{tag}.stderr.txt').write_text(r.stderr)
    if r.returncode != 0 or not out.exists():
        check(f'前置／離線小程式（{tag}）跑完', False, r.stderr[-400:])
        return None, r.stderr
    return {row['name']: row for row in json.loads(out.read_text())['rows']}, r.stderr


def offline():
    work = OUT / 'harness'
    work.mkdir(exist_ok=True)
    run_dir = work / 'run'
    run_dir.mkdir(exist_ok=True)
    (run_dir / 'big-out.txt').write_text(''.join(f'line {i} ' + 'x' * 40 + '\n' for i in range(85000)) + 'last line without newline')
    (run_dir / 'big-err.txt').write_text(''.join(f'err {i} ' + 'y' * 40 + '\n' for i in range(21000)))
    (run_dir / 'utf8-out.txt').write_text(''.join(f'第{i}行' + '中文字測試，' * 6000 + '\n' for i in range(6)), encoding='utf-8')
    (run_dir / 'utf8-err.txt').write_text(''.join(f'錯誤{i}' + '標準錯誤輸出。' * 5000 + '\n' for i in range(4)), encoding='utf-8')
    exe = build(work)
    if not exe:
        return
    rows, _ = harness(exe, run_dir, 'fixed')
    if rows:
        a = rows['fail-held']
        check('(a) CLI 馬上失敗、背景程序（sleep 40）佔著管線：2 秒左右回報 exit 1、stderr 完整',
              a['status'] == 1 and a['stderrTail'] == 'fake claude failed' and GRACE - 0.2 <= a['elapsed'] <= GRACE + 2,
              f'{a["elapsed"]:.2f} 秒、exit {a["status"]}、stderr「{a["stderrTail"]}」；背景程序照舊在跑（正常結束不去結束它）：{a["bgAliveAfter"]}')
        f = rows['fast']
        check('正常、沒有背景程序：讀到結尾就回報，不多等', f['status'] == 0 and f['stdout'] == 'hi\n' and f['stderrTail'] == 'warn' and f['elapsed'] < 1,
              f'{f["elapsed"]:.3f} 秒')
        for name, held in (('big', False), ('big-held', True)):
            b = rows[name]
            ok = b['status'] == 0 and b['stdoutSame'] and b['stderrSame'] and b['linesSame'] and b['lines'] == 85001
            ok = ok and (GRACE - 0.2 <= b['elapsed'] <= GRACE + 2 if held else b['elapsed'] < 2)
            check(f'(b) stdout 4 MB、stderr 1 MB{"＋背景程序佔著管線" if held else ""}：逐位元組完整、onLine 85001 行對得上'
                  + ('、2 秒左右回報（不截掉 CLI 寫的輸出）' if held else '、不多等'), ok,
                  f'{b["elapsed"]:.2f} 秒、stdout {b["stdoutBytes"]} B、stderr {b["stderrBytes"]} B、行 {b["lines"]}')
        c = rows['cancel-running']
        check('(c) CLI 在跑時取消：馬上回報（被訊號結束），CLI 和背景程序都結束', c['signal'] and c['sinceCancel'] < 1.5 and not c['mainAliveAfter'] and not c['bgAliveAfter'],
              f'取消後 {c["sinceCancel"]:.3f} 秒回報、status {c["status"]}；0.5 秒後 CLI {c["mainAliveAfter"]}、背景 {c["bgAliveAfter"]}')
        check('(c) 送完 SIGKILL 後 CLI 的殭屍有回收（不在程序表裡）', c['mainReapedAfter4s'] and rows['cancel-ignoreterm']['mainReapedAfter4s'],
              f'在跑時取消 {c["mainReapedAfter4s"]}、不理 SIGTERM {rows["cancel-ignoreterm"]["mainReapedAfter4s"]}')
        c = rows['cancel-held']
        check('(c) CLI 已經結束、背景程序佔著管線時取消：馬上回報、背景程序結束（F19.3）', c['status'] == 3 and c['sinceCancel'] < 0.5 and not c['bgAliveAfter'],
              f'取消後 {c["sinceCancel"]:.3f} 秒、背景 {c["bgAliveAfter"]}')
        c = rows['cancel-ignoreterm']
        check('(c) 不理 SIGTERM 的 CLI：3 秒後 SIGKILL 給整個群組', c['signal'] and c['status'] == 9 and 2.5 <= c['sinceCancel'] <= 5 and not c['bgAliveAfter4s'],
              f'取消後 {c["sinceCancel"]:.2f} 秒、signal {c["status"]}、4 秒後背景 {c["bgAliveAfter4s"]}')
        c = rows['cancel-before']
        check('(c) 還沒啟動就取消：啟動後馬上結束', c.get('signal') and c['elapsed'] < 1.5 and not c['mainAliveAfter'], f'{c}')
        t = rows['timeout']
        check('逾時：丟 SubprocessError.timeout，背景程序也結束', t.get('timeoutError') and 0.9 <= t['elapsed'] <= 2.5 and not t['bgAliveAfter4s'],
              f'{t["elapsed"]:.2f} 秒、{t.get("error")}、4 秒後背景 {t["bgAliveAfter4s"]}')
        l = rows['launch-fail']
        check('找不到程式：丟出錯誤、不會卡住', l['threw'] and l['elapsed'] < 1, f'{l}')
        for name, what in (('persist-10ms', '每 10 ms 寫一行'), ('persist-fast', '寫得比讀快（yes 1 KB 行、onLine 每行 50 µs）')):
            s = rows[name]
            check(f'持續寫入的背景程序（{what}）：2 秒＋誤差內回報，CLI 結束前的 stdout 尾行、stderr 尾端都在（REV-UF3 P2-1）',
                  s['status'] == 1 and s['stdoutHasTail'] and s['stderrHasTail'] and GRACE - 0.2 <= s['elapsed'] <= GRACE + 1,
                  f'{s["elapsed"]:.2f} 秒、stdout {s["stdoutBytes"]} B、stderr {s["stderrBytes"]} B、尾端 {s["stdoutHasTail"]}／{s["stderrHasTail"]}')
        fc = rows['fastexit-cancel']
        check('CLI 開背景程序後馬上結束、在 2 秒等待裡取消（20 次）：背景程序每次都結束、馬上回報（REV-UF3 P2-2）',
              fc['bgSurvived'] == 0 and fc['slowReturns'] == 0, f'{fc}')
        for name, what in (('cancel-before-fastexit', '一般時序'), ('cancel-before-fastexit-stress', 'exitBeforeWatch：CLI 一定比監看早結束')):
            cb = rows[name]
            ok = cb['bgSurvived'] == 0 and cb['slowReturns'] == 0 and cb['errors'] == 0 and cb['exited4'] + cb['signaled'] == 20
            if name.endswith('stress'):
                ok = ok and cb['bgStarted'] == 20 and cb['exited4'] == 20
            check(f'啟動前就取消＋CLI 馬上結束、有同群組背景程序（{what}，20 次）：背景程序都結束、回報正確（REV2-UF3 P2）', ok, f'{cb}')
        u = rows['utf8']
        check('UTF-8：很長的中文行跨讀取段落，onLine 每行、stdout、stderr 都跟原文一樣', u['linesSame'] and u['stdoutSame'] and u['stderrSame'] and u['lines'] == 6, f'{u}')
        m = rows['many']
        check('同時 40 個：結果都對、描述子沒有漏', m['allOk'] and m['fdBefore'] == m['fdAfter'], f'{m}')
    texe = build(work, sanitize=True)
    if texe:
        rows, err = harness(texe, run_dir, 'tsan', 'fail-held,big-held,cancel-running,cancel-held,timeout,many,persist-10ms,fastexit-cancel,cancel-before-fastexit,cancel-before-fastexit-stress,utf8', '3',
                            env={**os.environ, 'TSAN_OPTIONS': 'halt_on_error=0'})
        check('TSan：(a)(b)(c)、逾時、同時 40 個、持續寫入、快速退出取消、啟動前取消、UTF-8 沒有 data race 的報告', rows is not None and 'ThreadSanitizer' not in err and all(
            r.get('status', 0) is not None for r in (rows or {}).values()), f'報告 {err.count("WARNING: ThreadSanitizer")} 則')
    if args.control:
        say('--- 失效對照：上游的寫法（ForkSubprocess.disabled）一定要等到背景程序（sleep 8）結束')
        rows, _ = harness(exe, run_dir, 'control', 'fail-held,cancel-held', '8', disabled=True)
        if rows:
            a = rows['fail-held']
            check('失效對照：(a) 上游的寫法等到背景程序結束（≥ 7 秒）', a['elapsed'] >= 7, f'{a["elapsed"]:.2f} 秒')
            c = rows['cancel-held']
            check('失效對照：CLI 結束後才取消，上游的寫法也要等到背景程序結束（≥ 6 秒）', c['sinceCancel'] >= 6, f'取消後 {c["sinceCancel"]:.2f} 秒')
        say('--- 失效對照：拿掉有界排空（unboundedDrain，上一版）時寫得比讀快的案例停不下來（6 秒時才結束寫的程序）')
        rows, _ = harness(exe, run_dir, 'control-unbounded', 'persist-fast', '40', extra=['--unbounded'])
        if rows:
            s = rows['persist-fast']
            check('失效對照：最後排空讀到 EAGAIN 時，持續寫入的案例超過期限（≥ 5.5 秒）', s['elapsed'] >= 5.5, f'{s["elapsed"]:.2f} 秒')
        say('--- 失效對照：啟動前的取消排在監看之後（lateCancelOnLaunch，FIX-UF3 的順序）＋exitBeforeWatch')
        rows, _ = harness(exe, run_dir, 'control-latecancel', 'cancel-before-fastexit-stress', '40', extra=['--late-cancel'])
        if rows:
            cb = rows['cancel-before-fastexit-stress']
            check('失效對照：FIX-UF3 的順序時，CLI 先被回收、群組訊號被擋，背景程序活下來（20 次都是）', cb['bgSurvived'] == 20 and cb['bgStarted'] == 20, f'{cb}')
        say('--- 失效對照：拿掉啟動時的群組（lateGroupLookup：結束時馬上回收、送訊號時才 getpgid，上一版的時序）')
        rows, _ = harness(exe, run_dir, 'control-lategroup', 'fastexit-cancel', '40', extra=['--late-group'])
        if rows:
            fc = rows['fastexit-cancel']
            check('失效對照：CLI 已經回收後才查群組，取消時背景程序活下來（20 次都是）', fc['bgSurvived'] == 20, f'{fc}')


FAKE_CLAUDE = r"""#!/usr/bin/python3
# F19 的假 claude（check.sh #21）：照同一個資料夾的 mode 檔決定行為；把自己和背景程序的 pid 寫進同一個資料夾
import json, os, subprocess, sys, time
here = os.path.dirname(os.path.abspath(__file__))
mode = open(os.path.join(here, 'mode')).read().strip()
sys.stdin.read()
open(os.path.join(here, 'main.pid'), 'w').write(str(os.getpid()))
def held(seconds):   # 背景程序：繼承 stdout、stderr，佔著管線
    p = subprocess.Popen(['/bin/sleep', str(seconds)])
    open(os.path.join(here, 'bg.pid'), 'w').write(str(p.pid))
def sample(s):
    t = s.get('type')
    if isinstance(t, list): t = next((x for x in t if x != 'null'), 'string')
    if 'enum' in s: return s['enum'][0]
    if 'anyOf' in s or 'oneOf' in s: return sample((s.get('anyOf') or s.get('oneOf'))[0])
    if t == 'object' or 'properties' in s:
        return {k: sample(v) for k, v in s.get('properties', {}).items()}
    if t == 'array': return [sample(s.get('items', {})) for _ in range(s.get('minItems', 0))]
    if t == 'integer': return 0
    if t == 'number': return 0
    if t == 'boolean': return False
    return '測試'
args = sys.argv[1:]
schema = json.loads(args[args.index('--json-schema') + 1]) if '--json-schema' in args else {}
if mode.startswith('fail'):
    held(int(mode.split(':')[1]))
    sys.stderr.write('fake claude failed\n'); sys.stderr.flush()
    os._exit(1)
if mode == 'ok-big':
    held(40)
    for i in range(60000):
        sys.stdout.write(f'progress {i} ' + 'x' * 40 + '\n')
    for i in range(20000):
        sys.stderr.write(f'note {i} ' + 'y' * 40 + '\n')
    sys.stdout.write(json.dumps({'type': 'result', 'is_error': False, 'structured_output': sample(schema)}, ensure_ascii=False) + '\n')
    sys.stdout.flush(); sys.stderr.flush()
    os._exit(0)
if mode == 'hang':
    held(60)
    time.sleep(60)
    os._exit(0)
os._exit(2)
"""


def in_app():
    db = args.home / 'shiyin.sqlite'
    tools = args.tools.resolve()
    tools.mkdir(parents=True, exist_ok=True)
    claude = tools / 'claude'
    claude.write_text(FAKE_CLAUDE)
    claude.chmod(claude.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    def ctl(*a):
        subprocess.run([str(args.ctl), *map(str, a)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def q(sql, a=()):
        con = sqlite3.connect(f'file:{db}?mode=ro', uri=True, timeout=5)
        try:
            return con.execute(sql, a).fetchall()
        finally:
            con.close()

    def pid(name):
        try:
            return int((tools / name).read_text().strip())
        except (OSError, ValueError):
            return None

    def alive(name):
        p = pid(name)
        if not p:
            return False
        # 殭屍不算（F19 送完訊號才回收 CLI）
        r = subprocess.run(['/bin/ps', '-o', 'stat=', '-p', str(p)], capture_output=True, text=True)
        return r.returncode == 0 and bool(r.stdout.strip()) and not r.stdout.strip().startswith('Z')

    def cleanup():
        for name in ('main.pid', 'bg.pid'):
            p = pid(name)
            if p:
                try:
                    os.kill(p, signal.SIGKILL)
                except OSError:
                    pass
            (tools / name).unlink(missing_ok=True)

    def last_job():
        rows = q("SELECT id, status, COALESCE(error, '') FROM jobs WHERE kind = 'summarize' AND meeting_id = ? ORDER BY id DESC LIMIT 1", (M,))
        return rows[0] if rows else (0, '', '')

    def summarize(mode, timeout=60, until=('done', 'failed', 'cancelled')):
        cleanup()
        (tools / 'mode').write_text(mode)
        before = last_job()[0]
        start = time.monotonic()
        ctl('resummarize', M)
        job = None
        while time.monotonic() - start < timeout:
            job = last_job()
            if job[0] > before and job[1] in until:
                break
            time.sleep(0.1)
        return job if job and job[0] > before else None, time.monotonic() - start

    ctl('seedfixtures', args.fixtures, 'zh')
    time.sleep(3)
    ids = [r[0] for r in q("SELECT id FROM meetings WHERE deleted_at IS NULL ORDER BY id")]
    if not check('前置／示範會議（zh）', ids, f'{ids}'):
        return
    M = ids[0]
    ctl('select', M)
    ctl('llmprovider', 'claude')
    ctl('masubprocess', 'on')
    time.sleep(1)

    job, secs = summarize('fail:40')
    check('app 內 (a) 假 claude 馬上失敗、背景程序（sleep 40）佔著管線：6 秒內 failed、錯誤是假 claude 的 stderr',
          job and job[1] == 'failed' and 'fake claude failed' in job[2] and secs <= 6, f'{secs:.1f} 秒、{job}')
    cleanup()

    job, secs = summarize('ok-big')
    check('app 內 (b) 假 claude 輸出 3 MB＋stderr 1 MB、背景程序佔著管線：整理 done（最後一行 JSON 有讀到）',
          job and job[1] == 'done' and secs <= 20, f'{secs:.1f} 秒、{job}')
    cleanup()

    (tools / 'mode').write_text('hang')
    before = last_job()[0]
    ctl('resummarize', M)
    end = time.monotonic() + 20
    while time.monotonic() < end and not (alive('main.pid') and alive('bg.pid')):
        time.sleep(0.1)
    started = alive('main.pid') and alive('bg.pid') and last_job()[1] == 'running'
    if check('前置／app 內 (c) 假 claude 在跑（還有背景程序）、工作 running', started, f'{last_job()}'):
        time.sleep(1)
        t0 = time.monotonic()
        ctl('cancel', M)
        while time.monotonic() - t0 < 10 and (alive('main.pid') or alive('bg.pid')):
            time.sleep(0.1)
        gone = time.monotonic() - t0
        job = last_job()
        check('app 內 (c) 取消：工作 cancelled，假 claude 和背景程序 5 秒內都結束',
              job[0] > before and job[1] == 'cancelled' and not alive('main.pid') and not alive('bg.pid') and gone <= 5,
              f'{gone:.1f} 秒、{job}')
        nxt, secs = summarize('fail:40')
        check('app 內 (c) 取消後執行位置空出來：下一個整理工作 6 秒內跑完（failed）', nxt and nxt[1] == 'failed' and secs <= 6, f'{secs:.1f} 秒、{nxt}')
    cleanup()

    if args.control:
        say('--- 失效對照：masubprocess off（上游的寫法）時 (a) 要等到背景程序（sleep 15）結束')
        ctl('masubprocess', 'off')
        time.sleep(0.5)
        job, secs = summarize('fail:15', timeout=40)
        ctl('masubprocess', 'on')
        check('失效對照：上游的寫法 (a) 等到背景程序結束才 failed（≥ 12 秒）', job and job[1] == 'failed' and secs >= 12, f'{secs:.1f} 秒、{job}')
        cleanup()


if args.offline:
    offline()
elif args.home and args.ctl and args.tools:
    if not (args.home / 'shiyin.sqlite').exists():
        sys.exit('DEBUG 版要先用這個 SHIYIN_HOME 開著')
    offline()
    in_app()
else:
    ap.print_usage(); sys.exit(2)
failed = [n for n, ok, _ in results if not ok]
say(f'結果：{len(results) - len(failed)}/{len(results)} PASS' + (f'；FAIL：{failed}' if failed else ''))
(OUT / 'summary.json').write_text(json.dumps([{'name': n, 'pass': ok, 'detail': d} for n, ok, d in results], ensure_ascii=False, indent=2))
sys.exit(1 if failed else 0)
