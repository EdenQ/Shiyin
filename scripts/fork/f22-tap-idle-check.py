#!/usr/bin/env python3
"""電腦沒在播聲音時不誤報重新連接（requirements F22、fork design §F22.3）。check.sh #24。

<SHIYIN_HOME> <shiyinctl>：對一個用暫存 SHIYIN_HOME、測試 bundle id 開著的 DEBUG 版，`record-sim <440 Hz> 1 1`（雙聲道，
電腦聲音是第 1 聲道），每個情境各錄一段：
  A 從沒送資料：matapidle silent on（fork 判斷時當成這次連接都沒收到電腦聲音）→ 20 秒沒有重新連接、沒有提示，fork 在等播放；
  B 送過後中斷：正常錄 5 秒後 recordstall 30 1 → 出現「電腦聲音的擷取中斷了」、重新連接（照上游）；重開後的新連接還沒資料就
    不再算中斷（提示收起、不再重開）；recordstall off 後資料回來；
  C 保底：silent on、matapidle playing on（假裝別的程式在播放）→ 10 秒之前不重開，之後當成中斷、重新連接、出現提示；
  --control：matapidle off（上游的行為）＋ silent on → 20 秒內重新連接 2 次以上、出現提示（A 的檢查會判成不符）。
用法：python3 scripts/fork/f22-tap-idle-check.py <SHIYIN_HOME> <shiyinctl> --out <資料夾> [--control] [--pid <DEBUG 版 pid>]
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

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument('home', type=Path)
ap.add_argument('ctl', type=Path)
ap.add_argument('--out', type=Path)
ap.add_argument('--control', action='store_true')
ap.add_argument('--pid', type=int, help='DEBUG 版的 pid：另外讀 log 的 audio source 1 stalled／restarted／recovered')
args = ap.parse_args()
OUT = (args.out or Path(tempfile.mkdtemp(prefix='f22-'))).resolve()
OUT.mkdir(parents=True, exist_ok=True)
LOG = open(OUT / 'f22.log', 'w')
results = []
seq = [0]
INTERRUPTED = '電腦聲音的擷取中斷了'
FLAPPING = '電腦聲音的擷取一直在重新連接'


def say(text):
    print(text); LOG.write(text + '\n'); LOG.flush()


def check(name, ok, detail=''):
    results.append((name, bool(ok), detail))
    say(f'{"PASS" if ok else "FAIL"} {name}' + (f'：{detail}' if detail else ''))
    return bool(ok)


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
    ctl('matapidle', 'state', path)
    if not wait(lambda: path.exists() and path.stat().st_size > 0, 10):
        return {}
    time.sleep(0.05)
    data = json.loads(path.read_text())
    path.unlink(missing_ok=True)
    return data


def restarts(s):
    return (s.get('restarts', {}).get('times', {}) or {}).get('1', [])


def tone(path, seconds=90, rate=16000):
    frames = b''.join(struct.pack('<h', int(6000 * math.sin(2 * math.pi * 440 * i / rate))) for i in range(seconds * rate))
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate); w.writeframes(frames)


def logs(since):
    """--pid 時：這段時間 DEBUG 版的 log 裡第 1 聲道的 stalled、restarted、recovered 各幾次"""
    if not args.pid:
        return None
    out = subprocess.run(['/usr/bin/log', 'show', '--start', since, '--info', '--style', 'compact', '--predicate',
                          f'processID == {args.pid} AND subsystem == "com.weiwei.shiyin"'], capture_output=True, text=True).stdout
    (OUT / f'log-{since[-8:].replace(":", "")}.txt').write_text(out)
    return {k: out.count(f'audio source 1 {k}') for k in ('stalled', 'restarted', 'recovered')} | {'waiting': out.count('F22: system audio waiting')}


def events(samples):
    return samples[-1][1].get('fork', {}).get('events', []) if samples else []


def record(sim, seconds, every=0.5, actions=None):
    """開始模擬錄音，錄 seconds 秒，每 every 秒取一次狀態；actions：{第幾秒: 函式}。回傳 [(秒數, 狀態)]"""
    record.since = time.strftime('%Y-%m-%d %H:%M:%S')
    ctl('record-sim', sim, 1, 1)
    if not wait(lambda: st().get('recording'), 20):
        return None
    t0 = time.monotonic()
    samples, done = [], set()
    last = {}
    while time.monotonic() - t0 < seconds:
        now = time.monotonic() - t0
        for at, fn in sorted((actions or {}).items()):
            if now >= at and at not in done:
                done.add(at); fn()
        last = st()
        samples.append((round(now, 1), last))
        time.sleep(every)
    ctl('record', 'stop')
    wait(lambda: not st().get('recording'), 20)
    time.sleep(1)
    return samples


def summary(samples):
    warnings = sorted({s.get('deviceWarning', '')[:14] for _, s in samples if s.get('deviceWarning')})
    last = samples[-1][1] if samples else {}
    return (f'重新連接 {restarts(last)}；提示 {warnings}；fork 的判斷 {[(e["t"], e["decision"]) for e in last.get("fork", {}).get("events", [])]}；'
            f'log {logs(record.since)}')


def reset():
    ctl('matapidle', 'on'); ctl('matapidle', 'silent', 'off'); ctl('matapidle', 'playing', 'auto')


def main():
    if not (args.home / 'shiyin.sqlite').exists():
        sys.exit('DEBUG 版要先用這個 SHIYIN_HOME 開著')
    sim = OUT / 'tone.wav'
    tone(sim)
    reset()

    say('--- A 從沒送資料（matapidle silent on）')
    ctl('matapidle', 'playing', 'off')
    ctl('matapidle', 'silent', 'on')
    a = record(sim, 20)
    if check('A／前置：模擬錄音開始', a is not None):
        (OUT / 'A.json').write_text(json.dumps(a, ensure_ascii=False, indent=1))
        last = a[-1][1]
        lg = logs(record.since)
        check('A 從沒送資料：20 秒沒有重新連接、沒有提示，fork 判斷「等播放」（F22.1）',
              not any(restarts(s) for _, s in a) and not any(s.get('deviceWarning') for _, s in a)
              and {e['decision'] for e in events(a)} <= {'starting', 'waiting'} and last.get('fork', {}).get('decision') == 'waiting'
              and (lg is None or (lg['stalled'] == 0 and lg['restarted'] == 0 and lg['waiting'] >= 1)), summary(a))
    reset()

    say('--- B 送過後中斷（recordstall 30 1）')
    ctl('matapidle', 'playing', 'off')
    b = record(sim, 26, actions={5: lambda: ctl('recordstall', 30, 1), 22: lambda: ctl('recordstall', 'off', 1)})
    if check('B／前置：模擬錄音開始', b is not None):
        (OUT / 'B.json').write_text(json.dumps(b, ensure_ascii=False, indent=1))
        ev = events(b)
        stalled_at = next((e['t'] for e in ev if e['decision'] == 'stalled'), None)
        waiting_after = [e for e in ev if stalled_at is not None and e['t'] > stalled_at and e['decision'] == 'waiting']
        mid = [s for t, s in b if 16 <= t < 22]
        lg = logs(record.since)
        check('B／前置：中斷前收到資料（fork 判斷「收到中」）', ev[:3] and any(e['decision'] == 'receiving' for e in ev if e['t'] < 5),
              f'{[(e["t"], e["decision"]) for e in ev]}')
        check('B 送過後中斷：3 秒多算中斷、照上游重新連接、出現提示（F22.2）',
              stalled_at is not None and 7.0 <= stalled_at <= 10.5 and mid and len(restarts(mid[0])) >= 1
              and (lg is None or (lg['stalled'] >= 1 and lg['restarted'] >= 1)), summary(b))
        check('B 重開後的新連接還沒資料：不再算中斷（提示收起、不再重開，F22.1）',
              waiting_after and mid and all(not s.get('deviceWarning') for s in mid)
              and all(len(restarts(s)) == len(restarts(mid[0])) for s in mid)
              and (lg is None or lg['recovered'] >= 1),
              f'中斷後的判斷 {[(e["t"], e["decision"]) for e in ev if stalled_at is not None and e["t"] >= stalled_at]}；16～22 秒的重新連接 {[len(restarts(s)) for s in mid][:1]}～{[len(restarts(s)) for s in mid][-1:]}')
        check('B 停止中斷後資料回來（fork 判斷「收到中」）', ev and ev[-1]['decision'] == 'receiving', f'{ev[-1:] }')
    reset()

    say('--- C 保底（silent on、playing on）')
    ctl('matapidle', 'silent', 'on')
    ctl('matapidle', 'playing', 'on')
    c = record(sim, 18)
    if check('C／前置：模擬錄音開始', c is not None):
        (OUT / 'C.json').write_text(json.dumps(c, ensure_ascii=False, indent=1))
        ev = events(c)
        backstop = next((e['t'] for e in ev if e['decision'] == 'backstop'), None)
        first = next((t for t, s in c if restarts(s)), None)
        lg = logs(record.since)
        check('C 保底：別的程式在播放 10 秒之前不重開，之後當成中斷、重新連接（F22.3）',
              backstop is not None and 12.5 <= backstop <= 15 and first is not None and first >= 12
              and (lg is None or (lg['stalled'] >= 1 and lg['restarted'] >= 1)), f'保底 {backstop} 秒；第一次重新連接 {first} 秒；{summary(c)}')
    reset()

    if args.control:
        say('--- 失效對照：matapidle off（上游的行為）＋ silent on')
        ctl('matapidle', 'off')
        ctl('matapidle', 'silent', 'on')
        d = record(sim, 20)
        if check('對照／前置：模擬錄音開始', d is not None):
            (OUT / 'control.json').write_text(json.dumps(d, ensure_ascii=False, indent=1))
            last = d[-1][1]
            lg = logs(record.since)
            check('失效對照：關掉 F22 時從沒送資料也一直重新連接（A 的檢查會判成不符）',
                  len(restarts(last)) >= 2 and (lg is None or lg['restarted'] >= 2), summary(d))
        reset()


try:
    main()
finally:
    try:
        reset()
    except subprocess.CalledProcessError:
        pass
failed = [n for n, ok, _ in results if not ok]
say(f'結果：{len(results) - len(failed)}/{len(results)} PASS' + (f'；FAIL：{failed}' if failed else ''))
(OUT / 'summary.json').write_text(json.dumps([{'name': n, 'pass': ok, 'detail': d} for n, ok, d in results], ensure_ascii=False, indent=2))
sys.exit(1 if failed else 0)
