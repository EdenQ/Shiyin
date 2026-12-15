#!/usr/bin/env python3
"""只有輸出變了時麥克風的重開加退避（requirements F24、fork design §F24.4）。check.sh #27。

兩段：
  離線（不開 app）：ForkOutputRestartPolicy.swift、LockedValue.swift 跟模擬時間的小程式用 swiftc（-D DEBUG）編在一起，
    一個、偶爾、一陣、一直變、停 60 秒後、等的時候來了算次數的、逐次拉長；--control 時 disabled = true 再跑一次，
    「一陣」「一直變」「逐次拉長」要判成不符。
  app 內（<SHIYIN_HOME> <shiyinctl>，對一個用暫存 SHIYIN_HOME、測試 bundle id 開著的 DEBUG 版）：record-sim 只錄麥克風
    （FileSource），maoutput fire 在背景執行緒送「只有輸出變了」：1 個馬上重開；每 0.5 秒 1 個、共 30 個時重開 ≤ 10 次、
    錄音不停、資料回來、沒有提示、不算次數；--control 時 maoutput off（上游的行為）重開 ≥ 25 次，判成不符。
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


def app():
    if not (args.home and args.ctl and (args.home / 'shiyin.sqlite').exists()):
        check('app／前置：DEBUG 版要先用這個 SHIYIN_HOME 開著', False, f'{args.home}')
        return
    sim = OUT / 'tone.wav'
    tone(sim)
    ctl('maoutput', 'on')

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
    offline()
    if not args.offline_only:
        app()
finally:
    if args.ctl and not args.offline_only:
        try:
            ctl('maoutput', 'on')
        except (subprocess.CalledProcessError, FileNotFoundError):
            pass
failed = [n for n, ok, _ in results if not ok]
say(f'結果：{len(results) - len(failed)}/{len(results)} PASS' + (f'；FAIL：{failed}' if failed else ''))
(OUT / 'summary.json').write_text(json.dumps([{'name': n, 'pass': ok, 'detail': d} for n, ok, d in results], ensure_ascii=False, indent=2))
sys.exit(1 if failed else 0)
