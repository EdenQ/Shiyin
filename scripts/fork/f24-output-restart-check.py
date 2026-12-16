#!/usr/bin/env python3
"""只有輸出變了時麥克風的重開加退避（requirements F24、fork design §F24.4）。check.sh #27。

三段：
  上游的先後（不開 app，REV-UF2 P2）：從 AudioSources.swift、Recorder.swift 的原始碼核對 §F24.3 依賴的順序
    （讀 UID → 註冊通知、stop() 拿掉通知、restart() 先 stop、begin 先設 onInterruption 再 start()）；
    --control 時改錯順序的 7 份副本都要判成不符。閘門的停止（REV-UF2 P3）：真的 ForkOutputRestart.swift 編成小程式，
    等待中 recordingEnded() → 停止後不交給上游；--control 時 stopGuardDisabled 要判成不符。
  離線（不開 app）：ForkOutputRestartPolicy.swift、LockedValue.swift 跟模擬時間的小程式用 swiftc（-D DEBUG）編在一起，
    一個、偶爾、一陣、一直變、停 60 秒後、等的時候來了算次數的、逐次拉長；--control 時 disabled = true 再跑一次，
    「一陣」「一直變」「逐次拉長」要判成不符。
  app 內（<SHIYIN_HOME> <shiyinctl>，對一個用暫存 SHIYIN_HOME、測試 bundle id 開著的 DEBUG 版）：record-sim 只錄麥克風
    （FileSource），maoutput fire 在背景執行緒送「只有輸出變了」：1 個馬上重開；每 0.5 秒 1 個、共 30 個時重開 ≤ 10 次、
    錄音不停、資料回來、沒有提示、不算次數；等待中停止錄音之後不交給上游；--control 時 maoutput off（上游的行為）
    重開 ≥ 25 次、maoutput stopguard off 停止後照樣交給上游，判成不符。
    --pid 時從 log 數 audio source 0 restarted；沒給時只看 fork 交給上游的次數。
用法：python3 scripts/fork/f24-output-restart-check.py [<SHIYIN_HOME> <shiyinctl>] --out <資料夾> [--control] [--pid <pid>] [--offline-only]
exit 0 通過、1 不符、2 沒辦法跑。
"""
import argparse
import json
import math
import struct
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument('home', type=Path, nargs='?')
ap.add_argument('ctl', type=Path, nargs='?')
ap.add_argument('--out', type=Path)
ap.add_argument('--control', action='store_true')
ap.add_argument('--pid', type=int)
ap.add_argument('--offline-only', action='store_true')
args = ap.parse_args()
OUT = (args.out or Path(tempfile.mkdtemp(prefix='f24-'))).resolve()
OUT.mkdir(parents=True, exist_ok=True)
LOG = open(OUT / 'f24.log', 'w')
results = []
seq = [0]
EPS = 1e-6


def say(text):
    print(text); LOG.write(text + '\n'); LOG.flush()


def check(name, ok, detail=''):
    results.append((name, bool(ok), detail))
    say(f'{"PASS" if ok else "FAIL"} {name}' + (f'：{detail}' if detail else ''))
    return bool(ok)


# ---------------- 上游的先後（REV-UF2 P2） ----------------

def strip_code(text):
    """註解、字串的內容換成空白（位置不變），只留程式結構"""
    out, i, n, depth = list(text), 0, len(text), 0
    def blank(a, b):
        for k in range(a, b):
            if out[k] != '\n':
                out[k] = ' '
    while i < n:
        if text.startswith('//', i):
            j = text.find('\n', i); j = n if j < 0 else j
            blank(i, j); i = j
        elif text.startswith('/*', i):
            j, d = i + 2, 1
            while j < n and d:
                if text.startswith('/*', j): d += 1; j += 2
                elif text.startswith('*/', j): d -= 1; j += 2
                else: j += 1
            blank(i, j); i = j
        elif text.startswith('"""', i):
            j = text.find('"""', i + 3); j = n if j < 0 else j + 3
            blank(i + 3, j - 3); i = j
        elif text[i] == '"':
            j = i + 1
            while j < n and text[j] not in '"\n':
                j += 2 if text[j] == '\\' else 1
            blank(i + 1, j); i = j + 1
        else:
            i += 1
    return ''.join(out)


def block(code, start):
    """code[start:] 之後第一個 { 到對應的 }：回傳 (開頭的 {, 結尾 } 的下一個位置)；找不到回傳 None"""
    o = code.find('{', start)
    if o < 0:
        return None
    d = 0
    for k in range(o, len(code)):
        if code[k] == '{': d += 1
        elif code[k] == '}':
            d -= 1
            if d == 0:
                return o, k + 1
    return None


def region(code, pattern, within=(0, None)):
    import re
    a, b = within[0], within[1] if within[1] is not None else len(code)
    m = re.compile(pattern).search(code, a, b)
    if not m:
        return None
    return block(code, m.start())


def order_problems(audio, recorder):
    """§F24.3 依賴的上游先後；回傳不符的說明（空的＝符合）"""
    import re
    a, r, bad = strip_code(audio), strip_code(recorder), []
    uid_read = re.compile(r'\blet\s+\w+\s*=\s*deviceUID\b')

    def top_level_index(code, body, rx):
        """body 這一段裡、在函式本體第一層（不在閉包裡）第一次符合的位置"""
        o, e = body
        for m in rx.finditer(code, o, e):
            if code[o:m.start()].count('{') - code[o:m.start()].count('}') == 1:
                return m.start()
        return None

    mic = region(a, r'\bfinal\s+class\s+MicrophoneSource\b')
    if not mic:
        return ['找不到 MicrophoneSource']
    start = region(a, r'\bfunc\s+start\s*\(\s*\)\s*throws', mic)
    stop = region(a, r'\bfunc\s+stop\s*\(\s*\)', mic)
    if not start or not stop:
        return ['MicrophoneSource 找不到 start()／stop()']
    uid = top_level_index(a, start, uid_read)
    obs = [m.start() for m in re.finditer(r'addObserver\s*\(|AVAudioEngineConfigurationChange', a[start[0]:start[1]])]
    if uid is None:
        bad.append('MicrophoneSource.start() 的第一層沒有 let … = deviceUID')
    elif not obs:
        bad.append('MicrophoneSource.start() 找不到 addObserver／AVAudioEngineConfigurationChange')
    elif uid > start[0] + min(obs):
        bad.append('MicrophoneSource.start()：註冊通知在讀 deviceUID 之前')
    others = [m.start() for m in re.compile(r'addObserver\s*\(').finditer(a, mic[0], mic[1]) if not (start[0] <= m.start() < start[1])]
    if others:
        bad.append('MicrophoneSource 在 start() 以外註冊了通知')
    if 'removeObserver' not in a[stop[0]:stop[1]]:
        bad.append('MicrophoneSource.stop() 沒有 removeObserver')

    fs = region(a, r'\bfinal\s+class\s+FileSource\b')
    fstart = fs and region(a, r'\bfunc\s+start\s*\(\s*\)\s*throws', fs)
    if not fstart:
        bad.append('找不到 FileSource.start()')
    else:
        fuid = top_level_index(a, fstart, uid_read)
        first_int = a.find('onInterruption', fstart[0], fstart[1])
        if fuid is None or (first_int >= 0 and first_int < fuid):
            bad.append('FileSource.start()：讀 deviceUID 不在第一層、或在 onInterruption 之後')

    ext = region(a, r'\bextension\s+AudioSource\b')
    rs = ext and region(a, r'\bfunc\s+restart\s*\(\s*\)\s*throws', ext)
    if not rs:
        bad.append('找不到 extension AudioSource 的 restart()')
    else:
        body = a[rs[0]:rs[1]]
        st, sa = body.find('stop()'), body.find('start()')
        if st < 0 or sa < 0 or st > sa:
            bad.append('restart() 不是先 stop() 再 start()')

    begin = region(r, r'\bfunc\s+begin\s*\(')
    if not begin:
        bad.append('找不到 Recorder.begin')
    else:
        body = r[begin[0]:begin[1]]
        si = re.search(r'\.onInterruption\s*=', body)
        st = re.search(r'\b\w+\.start\s*\(\s*\)', body)
        if not si or not st or si.start() > st.start():
            bad.append('Recorder.begin：設 onInterruption 不在 start() 之前')
    sets = [m.start() for m in re.finditer(r'\bonInterruption\s*=(?!=)', r)]
    if begin and any(not (begin[0] <= x < begin[1]) for x in sets):
        bad.append('Recorder 在 begin 以外設了 onInterruption')
    return bad


def mutations(audio, recorder):
    """改錯順序的副本（失效對照）：名稱 → (audio, recorder)"""
    import re
    out = {}
    m0 = audio.index('final class MicrophoneSource')
    m1 = audio.index('final class FileSource') if 'final class FileSource' in audio else len(audio)
    mic = audio[m0:m1]

    def in_mic(new):
        return audio[:m0] + new + audio[m1:]

    uid_line = re.search(r'\n[ \t]*let uid = deviceUID\n', mic)
    prep = re.search(r'\n([ \t]*)engine\.prepare\(\)\n', mic)
    if uid_line and prep:
        moved = mic.replace(uid_line.group(0), '\n', 1)
        moved = moved.replace(prep.group(0), prep.group(0) + f'{prep.group(1)}let uid = deviceUID\n', 1)
        out['MicrophoneSource 先註冊通知、才讀 UID'] = (in_mic(moved), recorder)
    if uid_line:
        indent = re.match(r'\n([ \t]*)', uid_line.group(0)).group(1)
        early = mic.replace(uid_line.group(0), f'\n{indent}observer = NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange, object: engine, queue: nil) {{ _ in }}' + uid_line.group(0), 1)
        out['MicrophoneSource 第一層先註冊通知、再讀 UID'] = (in_mic(early), recorder)
    if 'NotificationCenter.default.removeObserver(observer)' in mic:
        out['MicrophoneSource.stop() 沒拿掉通知'] = (in_mic(mic.replace('NotificationCenter.default.removeObserver(observer)', 'print(observer)', 1)), recorder)
    init = re.search(r'\n([ \t]*)init\(deviceUID: String\) \{\n', mic)
    if init:
        out['MicrophoneSource 在 init 就註冊通知'] = (in_mic(mic.replace(init.group(0), init.group(0) + f'{init.group(1)}    observer = NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange, object: nil, queue: nil) {{ _ in }}\n', 1)), recorder)
    fs = audio.find('final class FileSource')
    if fs >= 0:
        k = audio.find('let uid = deviceUID', fs)
        if k >= 0:
            out['FileSource 先送通知、才讀 UID'] = (audio[:k] + 'onInterruption?(true); ' + audio[k:], recorder)
    rs = re.search(r'stop\(\)\n([ \t]*)try start\(\)', audio)
    if rs:
        out['restart() 先 start() 再 stop()'] = (audio[:rs.start()] + 'try start()\n' + rs.group(1) + 'stop()' + audio[rs.end():], recorder)
    b = re.search(r'audioSource\.onInterruption = \{', recorder)
    st = re.search(r'try audioSource\.start\(\)', recorder)
    if b and st:
        rec = recorder[:b.start()] + 'audioSource.onSamplesLater = {' + recorder[b.end():st.start()] + 'try audioSource.start(); audioSource.onInterruption = nil' + recorder[st.end():]
        out['Recorder.begin 先 start() 再設 onInterruption'] = (audio, rec)
    return out


def order():
    say('--- 上游的先後（§F24.3 依賴的順序，REV-UF2 P2）')
    audio = (ROOT / 'Sources/Shiyin/Capture/AudioSources.swift').read_text()
    recorder = (ROOT / 'Sources/Shiyin/Capture/Recorder.swift').read_text()
    bad = order_problems(audio, recorder)
    check('上游原始碼：讀 UID → 註冊通知、stop() 拿掉通知、restart() 先 stop、begin 先設 onInterruption 再 start()', not bad, '；'.join(bad))
    if args.control:
        muts = mutations(audio, recorder)
        hits = {name: order_problems(a, r) for name, (a, r) in muts.items()}
        missed = [n for n, p in hits.items() if not p]
        check(f'先後的失效對照：改錯順序的 {len(muts)} 份副本都判成不符', len(muts) == 7 and not missed,
              f'副本 {len(muts)}／7；沒抓到 {missed}；' + '；'.join(f'{n} → {p[:1]}' for n, p in hits.items()))


# ---------------- 離線 ----------------

HARNESS = r'''
import Foundation

/// 模擬時間：計時器到點（≤ 下一個事件的時間）先 fire，再處理事件；最後把還在等的 fire 掉
func simulate(_ events: [(Double, Bool)]) -> [String: Any] {
    var policy = ForkOutputRestartPolicy()
    var timer: Double? = nil
    var forwards: [Double] = [], holds: [Double] = [], kinds: [String] = []
    func fireIfDue(_ t: Double) {
        if let due = timer, due <= t { policy.fire(at: due); forwards.append(due); kinds.append("fire"); timer = nil }
    }
    for (t, counted) in events.sorted(by: { $0.0 < $1.0 }) {
        fireIfDue(t)
        if counted {
            if policy.counted(at: t) { timer = nil }
            forwards.append(t); kinds.append("counted")
            continue
        }
        switch policy.output(at: t) {
        case .forward: forwards.append(t); kinds.append("forward")
        case .hold(let until): holds.append(until - t); timer = until; kinds.append("hold")
        case .joined: kinds.append("joined")
        case .dropped: kinds.append("dropped")
        }
    }
    fireIfDue(.infinity)
    return ["forwards": forwards, "holds": holds, "kinds": kinds]
}

func out(_ events: [Double]) -> [(Double, Bool)] { events.map { ($0, false) } }
let flap = (0..<60).map { Double($0) * 0.5 }
let scenarios: [String: [(Double, Bool)]] = [
    "single": out([0]),
    "occasional": out([0, 20, 40, 100]),
    "burst": out([0, 0.08, 0.16, 0.24]),
    "flap": out(flap),
    "quietAfter": out(flap.filter { $0 <= 10 } + [75]),
    "countedDuringHold": out([0, 1, 2, 3]) + [(3.5, true)],
    "escalation": out([0, 1, 2, 3, 6, 10]),
]
ForkOutputRestartPolicy.disabled.value = CommandLine.arguments.contains("--disabled")
var result: [String: Any] = [:]
for (name, events) in scenarios { result[name] = simulate(events) }
let data = try! JSONSerialization.data(withJSONObject: result, options: [.sortedKeys])
print(String(data: data, encoding: .utf8)!)
'''


def build_harness():
    work = OUT / 'harness'
    work.mkdir(exist_ok=True)
    (work / 'main.swift').write_text(HARNESS)
    exe = work / 'policy-sim'
    srcs = [ROOT / 'Sources/Shiyin/Fork/Capture/ForkOutputRestartPolicy.swift', ROOT / 'Sources/Shiyin/Fork/DF5/LockedValue.swift', work / 'main.swift']
    r = subprocess.run(['xcrun', 'swiftc', '-D', 'DEBUG', '-swift-version', '5', '-o', str(exe), *map(str, srcs)],
                       capture_output=True, text=True)
    (work / 'build.log').write_text(r.stdout + r.stderr)
    return exe if r.returncode == 0 else None


def run_harness(exe, disabled):
    r = subprocess.run([str(exe)] + (['--disabled'] if disabled else []), capture_output=True, text=True, timeout=60)
    data = json.loads(r.stdout)
    (OUT / f'policy-{"disabled" if disabled else "fork"}.json').write_text(json.dumps(data, indent=1))
    return data


def offline_checks(d, label):
    """回傳 {名稱: (ok, 說明)}；label 只用在說明"""
    c = {}
    s = d['single']
    c['只有一個通知：馬上交給上游'] = (s['forwards'] == [0] and not s['holds'], f'{s}')
    o = d['occasional']
    c['偶爾（0、20、40、100 秒）：每個都馬上'] = (o['forwards'] == [0, 20, 40, 100] and not o['holds'], f'{o["forwards"]}')
    b = d['burst']
    c['一陣（0.25 秒內 4 個）：只交給上游 1 次'] = (b['forwards'] == [0], f'{b["forwards"]}')
    f = d['flap']
    events = [i * 0.5 for i in range(60)]
    fw = f['forwards']
    uncovered = [e for e in events if not any(e - 0.3 - EPS <= x <= e + 2.0 + EPS for x in fw)]
    c['一直變（每 0.5 秒、30 秒）：交給上游 ≤ 16 次、每個通知 2 秒內一定接回、每次等 ≤ 2 秒'] = (
        len(fw) <= 16 and not uncovered and all(h <= 2.0 + EPS for h in f['holds']),
        f'交給上游 {len(fw)} 次 {fw[:8]}…；等待 {sorted(set(f["holds"]))}；沒接回的通知 {uncovered[:5]}')
    q = d['quietAfter']
    c['停了 60 秒以上再來一個：馬上'] = (75 in q['forwards'] and q['kinds'][-1] == 'forward', f'最後 {q["kinds"][-1:]}，{q["forwards"][-3:]}')
    h = d['countedDuringHold']
    c['等的時候來了算次數的：取消等待、馬上交給上游'] = (h['forwards'] == [0, 1, 2, 3.5] and h['holds'] == [1.0], f'{h}')
    e = d['escalation']
    c['逐次拉長：第 4 次等 1 秒、第 5 次起 2 秒（上限）'] = (e['holds'] == [1.0, 2.0, 2.0] and e['forwards'] == [0, 1, 2, 4, 8, 12], f'{e}')
    return c


def offline():
    say('--- 離線：ForkOutputRestartPolicy（模擬時間）')
    exe = build_harness()
    if not check('離線／前置：swiftc 編成小程式', exe is not None, f'{OUT / "harness/build.log"}'):
        return
    for name, (ok, detail) in offline_checks(run_harness(exe, False), 'fork').items():
        check(f'離線 {name}', ok, detail)
    if args.control:
        bad = offline_checks(run_harness(exe, True), 'disabled')
        must_fail = ['一陣（0.25 秒內 4 個）：只交給上游 1 次', '一直變（每 0.5 秒、30 秒）：交給上游 ≤ 16 次、每個通知 2 秒內一定接回、每次等 ≤ 2 秒',
                     '逐次拉長：第 4 次等 1 秒、第 5 次起 2 秒（上限）']
        hits = [n for n in must_fail if not bad[n][0]]
        check(f'離線失效對照：disabled（上游的行為）時 {len(must_fail)} 條都判成不符', len(hits) == len(must_fail),
              f'命中 {len(hits)}/{len(must_fail)}；一直變時交給上游 {len(json.loads((OUT / "policy-disabled.json").read_text())["flap"]["forwards"])} 次')


# ---------------- 閘門的停止（REV-UF2 P3，真的 ForkOutputRestart.swift） ----------------

GATE_STUBS = r"""
import Foundation
import os
let log = Logger(subsystem: "f24-check", category: "gate")
protocol AudioSource: AnyObject {
    var onSamples: (([Float]) -> Void)? { get set }   // F25 的 ForkStartMicPaused 用到
    var onInterruption: ((_ counted: Bool) -> Void)? { get set }
}
protocol MicrophoneInput: AudioSource { var deviceUID: String { get set } }
"""

GATE_MAIN = r"""
import Foundation
final class FakeMic: MicrophoneInput {
    var onSamples: (([Float]) -> Void)?
    var onInterruption: ((_ counted: Bool) -> Void)?
    @ForkMicUID var deviceUID = ""
}
let noGuard = CommandLine.arguments.contains("--noguard")
ForkOutputRestart.stopGuardDisabled.value = noGuard
nonisolated(unsafe) var handed: [Double] = []
let t0 = ProcessInfo.processInfo.systemUptime
func now() -> Double { ProcessInfo.processInfo.systemUptime - t0 }
let mic = FakeMic()
mic.onInterruption = { counted in handed.append(now()) }   // 上游原本的閉包（主執行緒上被呼叫）
_ = mic.deviceUID   // 等於 start() 一開始讀 UID：接上閘門
let attached = ForkOutputRestart.current.value.gate != nil
// 背景執行緒送 4 個（0、0.4、0.8、1.2 秒）：前 3 個馬上交給上游，第 4 個等 1 秒（到 2.2 秒）
DispatchQueue.global().async {
    for i in 0..<4 { if i > 0 { Thread.sleep(forTimeInterval: 0.4) }; mic.onInterruption?(false) }
}
var stoppedAt = -1.0
DispatchQueue.main.asyncAfter(deadline: .now() + 1.7) {
    MainActor.assumeIsolated { ForkOutputRestart.recordingEnded() }
    stoppedAt = now()
}
// 停止之後再送一個
DispatchQueue.global().asyncAfter(deadline: .now() + 3.0) { mic.onInterruption?(false) }
RunLoop.main.run(until: Date().addingTimeInterval(4.5))
let gate = ForkOutputRestart.debugLastGate.value
let info = MainActor.assumeIsolated { gate?.debugInfo ?? [:] }
let result: [String: Any] = ["attached": attached, "handed": handed, "stoppedAt": stoppedAt,
                             "afterStop": info["afterStop"] ?? -1, "counts": info["counts"] ?? [:]]
print(String(data: try! JSONSerialization.data(withJSONObject: result, options: [.sortedKeys]), encoding: .utf8)!)
"""


def gate_offline():
    say('--- 閘門的停止（真的 ForkOutputRestart.swift，等待中停止錄音）')
    work = OUT / 'gate'
    work.mkdir(exist_ok=True)
    (work / 'stubs.swift').write_text(GATE_STUBS)
    (work / 'main.swift').write_text(GATE_MAIN)
    exe = work / 'gate-sim'
    # ForkMicUID 也帶著 F25 的 ForkStartMicPaused.Slot（只用 Foundation，decide 沒設就不做事）
    srcs = [ROOT / 'Sources/Shiyin/Fork/Capture/ForkOutputRestart.swift', ROOT / 'Sources/Shiyin/Fork/Capture/ForkOutputRestartPolicy.swift',
            ROOT / 'Sources/Shiyin/Fork/Capture/ForkStartMicPaused.swift',
            ROOT / 'Sources/Shiyin/Fork/DF5/LockedValue.swift', work / 'stubs.swift', work / 'main.swift']
    r = subprocess.run(['xcrun', 'swiftc', '-D', 'DEBUG', '-swift-version', '5', '-o', str(exe), *map(str, srcs)], capture_output=True, text=True)
    (work / 'build.log').write_text(r.stdout + r.stderr)
    if not check('閘門／前置：swiftc 編成小程式（真的 ForkOutputRestart.swift）', r.returncode == 0, f'{work / "build.log"}'):
        return

    def run(noguard):
        out = subprocess.run([str(exe)] + (['--noguard'] if noguard else []), capture_output=True, text=True, timeout=30)
        data = json.loads(out.stdout)
        (OUT / f'gate-{"noguard" if noguard else "fork"}.json').write_text(json.dumps(data, indent=1))
        return data

    def ok(d):
        after = [t for t in d['handed'] if t > d['stoppedAt']]
        return (d['attached'] and len(d['handed']) == 3 and not after and d['afterStop'] == 0
                and d['counts'].get('stopped') == 1 and d['counts'].get('hold') == 1), after

    d = run(False)
    good, after = ok(d)
    check('閘門：等待中停止錄音 → 停止後不交給上游（等待的那一次、之後的通知都不交）', good,
          f'交給上游 {[round(t, 2) for t in d["handed"]]}、停止 {round(d["stoppedAt"], 2)}、停止後 {after}、afterStop {d["afterStop"]}、{d["counts"]}')
    if args.control:
        c = run(True)
        bad, after = ok(c)
        check('閘門失效對照：stopGuardDisabled 時停止後照樣交給上游（上面那條判成不符）', not bad and c['afterStop'] >= 1,
              f'交給上游 {[round(t, 2) for t in c["handed"]]}、停止後 {after}、afterStop {c["afterStop"]}')


# ---------------- app 內 ----------------

def ctl(*a):
    subprocess.run([str(args.ctl), *map(str, a)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def wait(pred, timeout=30):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if pred():
                return True
        except (KeyError, TypeError, IndexError, ValueError):
            pass
        time.sleep(0.2)
    return False


def st():
    seq[0] += 1
    path = OUT / f'state-{seq[0]}.json'
    path.unlink(missing_ok=True)
    ctl('maoutput', 'state', path)
    if not wait(lambda: path.exists() and path.stat().st_size > 0, 10):
        return {}
    time.sleep(0.05)
    data = json.loads(path.read_text())
    path.unlink(missing_ok=True)
    return data


def tone(path, seconds=120, rate=16000):
    frames = b''.join(struct.pack('<h', int(6000 * math.sin(2 * math.pi * 440 * i / rate))) for i in range(seconds * rate))
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate); w.writeframes(frames)


def restarted(since):
    if not args.pid:
        return None
    out = subprocess.run(['/usr/bin/log', 'show', '--start', since, '--info', '--style', 'compact', '--predicate',
                          f'processID == {args.pid} AND subsystem == "com.weiwei.shiyin"'], capture_output=True, text=True).stdout
    (OUT / f'log-{since[-8:].replace(":", "")}.txt').write_text(out)
    return {'restarted': out.count('audio source 0 restarted'), 'stalled': out.count('audio source 0 stalled'),
            'attached': out.count('F24: output restart backoff attached')}


def received(s):
    r = s.get('capture', {}).get('received', [])
    return r[0] if r else 0


def scenario(sim, name, times, interval, settle):
    """開始模擬錄音 → 等 2 秒 → maoutput fire → 等送完＋settle 秒，期間每 0.5 秒取狀態；回傳 (樣本, 送完後的狀態, log)"""
    since = time.strftime('%Y-%m-%d %H:%M:%S')
    ctl('record-sim', sim, 1, 0)
    if not wait(lambda: st().get('recording'), 20):
        return None
    time.sleep(2)
    first = st()
    ctl('maoutput', 'fire', times, interval)
    t0 = time.monotonic()
    samples = []
    end = (times - 1) * interval + settle
    while time.monotonic() - t0 < end:
        samples.append((round(time.monotonic() - t0, 1), st()))
        time.sleep(0.5)
    after = st()
    time.sleep(2)
    later = st()
    ctl('record', 'stop')
    wait(lambda: not st().get('recording'), 20)
    time.sleep(1.5)
    lg = restarted(since)
    (OUT / f'{name}.json').write_text(json.dumps({'first': first, 'samples': samples, 'after': after, 'later': later, 'log': lg},
                                                 ensure_ascii=False, indent=1))
    return first, samples, after, later, lg



def stop_during_hold(sim, name):
    """送 5 個（間隔 0.4 秒）讓第 4、5 個在等（約 1.2～2.2 秒），1.8 秒時停止錄音；回傳 (最後的閘門紀錄, log)"""
    since = time.strftime('%Y-%m-%d %H:%M:%S')
    ctl('record-sim', sim, 1, 0)
    if not wait(lambda: st().get('recording'), 20):
        return None
    time.sleep(2)
    ctl('maoutput', 'fire', 5, 0.4)
    time.sleep(1.8)
    ctl('record', 'stop')
    wait(lambda: not st().get('recording'), 20)
    time.sleep(3)
    last = st().get('last', {})
    lg = restarted(since)
    (OUT / f'{name}.json').write_text(json.dumps({'last': last, 'log': lg}, ensure_ascii=False, indent=1))
    return last, lg


def app():
    if not (args.home and args.ctl and (args.home / 'shiyin.sqlite').exists()):
        check('app／前置：DEBUG 版要先用這個 SHIYIN_HOME 開著', False, f'{args.home}')
        return
    sim = OUT / 'tone.wav'
    tone(sim)
    ctl('maoutput', 'on')
    ctl('maoutput', 'stopguard', 'on')

    say('--- app：1 個「只有輸出變了」')
    r = scenario(sim, 'single', 1, 0.5, 2.5)
    if check('app／前置：模擬錄音開始', r is not None):
        first, samples, after, later, lg = r
        counts = after.get('fork', {}).get('counts', {})
        check('app：錄音開始時接上了（installed）', first.get('installed') is True and (lg is None or lg['attached'] >= 1), f'{first.get("installed")}；log {lg}')
        check('app：1 個照舊馬上交給上游、重開 1 次', counts.get('forward') == 1 and not counts.get('hold')
              and (lg is None or lg['restarted'] == 1), f'fork {counts}；log {lg}')

    say('--- app：每 0.5 秒 1 個、共 30 個')
    r = scenario(sim, 'flap', 30, 0.5, 4)
    if check('app／前置：模擬錄音開始（一直變）', r is not None):
        first, samples, after, later, lg = r
        counts = after.get('fork', {}).get('counts', {})
        upstream = counts.get('forward', 0) + counts.get('fire', 0)
        warnings = sorted({s.get('deviceWarning', '') for _, s in samples if s.get('deviceWarning')})
        check('app：交給上游 ≤ 10 次、每次等 ≤ 2 秒，重開 ≤ 10 次', upstream <= 10 and after.get('fork', {}).get('maxHold', 9) <= 2.0
              and (lg is None or 1 <= lg['restarted'] <= 10), f'fork {counts}、最長等 {after.get("fork", {}).get("maxHold")}；log {lg}')
        check('app：錄音沒停、沒有提示、不算重新連接的次數', all(s.get('recording') for _, s in samples) and not warnings
              and not (after.get('restarts', {}).get('times', {}) or {}).get('0') and (lg is None or lg['stalled'] == 0),
              f'提示 {warnings}；restarts {after.get("restarts")}')
        check('app：通知停了之後麥克風的資料回來', received(later) > received(after) > received(first), f'{received(first)} → {received(after)} → {received(later)}')

    say('--- app：等待中停止錄音（REV-UF2 P3）')
    r = stop_during_hold(sim, 'stop')
    if check('app／前置：模擬錄音開始（等待中停止）', r is not None):
        last, lg = r
        counts = last.get('counts', {})
        check('app：等待中停止錄音 → 停止後沒有交給上游、沒有再重開', counts.get('hold', 0) >= 1 and counts.get('stopped') == 1
              and last.get('afterStop') == 0 and not counts.get('fire') and (lg is None or lg['restarted'] == 3),
              f'fork {counts}、afterStop {last.get("afterStop")}；log {lg}')
        if args.control:
            ctl('maoutput', 'stopguard', 'off')
            r = stop_during_hold(sim, 'stop-control')
            ctl('maoutput', 'stopguard', 'on')
            if check('app 對照／前置：模擬錄音開始（stopguard off）', r is not None):
                last, lg = r
                check('app 失效對照：stopguard off 時停止後照樣交給上游（afterStop ≥ 1，上面那條判成不符）', last.get('afterStop', 0) >= 1,
                      f'fork {last.get("counts")}、afterStop {last.get("afterStop")}；log {lg}')

    if args.control:
        say('--- app 失效對照：maoutput off（上游的行為）')
        ctl('maoutput', 'off')
        r = scenario(sim, 'control', 30, 0.5, 4)
        ctl('maoutput', 'on')
        if check('app 對照／前置：模擬錄音開始', r is not None):
            first, samples, after, later, lg = r
            counts = after.get('fork', {}).get('counts', {})
            n = lg['restarted'] if lg else counts.get('forward', 0)
            check('app 失效對照：關掉 F24 時 30 個通知重開 ≥ 25 次（上面「≤ 10 次」會判成不符）', n >= 25, f'重開 {n}；fork {counts}；log {lg}')


try:
    order()
    offline()
    gate_offline()
    if not args.offline_only:
        app()
finally:
    if args.ctl and not args.offline_only:
        try:
            ctl('maoutput', 'on')
            ctl('maoutput', 'stopguard', 'on')
        except (subprocess.CalledProcessError, FileNotFoundError):
            pass
failed = [n for n, ok, _ in results if not ok]
say(f'結果：{len(results) - len(failed)}/{len(results)} PASS' + (f'；FAIL：{failed}' if failed else ''))
(OUT / 'summary.json').write_text(json.dumps([{'name': n, 'pass': ok, 'detail': d} for n, ok, d in results], ensure_ascii=False, indent=2))
sys.exit(1 if failed else 0)
