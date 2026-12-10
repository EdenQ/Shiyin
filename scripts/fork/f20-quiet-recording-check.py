#!/usr/bin/env python3
"""錄音中 app 不出聲（requirements F20、fork design §F20.3）。check.sh #22。

<SHIYIN_HOME> <shiyinctl>：對一個用暫存 SHIYIN_HOME、測試 bundle id、`-maDebugDrySounds YES`（試跑，不真的出聲）、
`-debugQuietPrompts YES`（通知不發到畫面）開著的 DEBUG 版：
  - 不在錄音時：maquiet sound Tink、maquiet notify → 有聲音（照舊）；
  - record-sim 雙聲道錄音中：hotkey bookmark（Tink）、hotkey mic（暫停，Pop）、暫停中的 notify、maquiet sound Pop（截圖的音效）、
    hotkey mic（繼續，Pop）、notify → 都沒有聲音；選單列星號、暫停狀態照舊；
  - record-sim 單聲道錄音中：hotkey mic → 錯誤提示音沒有聲音、沒有暫停；第一段錄音的轉錄在這段錄音中完成時，那則通知沒有聲音；
  - 停止後：又有聲音；
  - 跨錄音邊界（假通知中心 maquiet center，不碰系統）：通知卡在查權限（或第一次授權）時開始／停止錄音，放行後交給系統時照當下狀態；
  - 切回真實（maquiet center real）時卡住的工作：以取消完成、在出口被攔下（blocked:*），沒有 real:*；
  - --control：maquiet guard off 時同樣的時序有 real:*（只記下，不真的呼叫系統）；maquiet off 時錄音中的 Tink、Pop、通知、錯誤提示音都有聲音（試跑，只記下）；maquiet early on（修正前在 post 開頭判斷）
    時跨錄音邊界的兩個方向都判錯；
  - 整個過程沒有一筆真的播出聲音。
用法：python3 scripts/fork/f20-quiet-recording-check.py <SHIYIN_HOME> <shiyinctl> --out <資料夾> [--control] [--fixtures <fixtures.json>]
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
ap.add_argument('home', type=Path)
ap.add_argument('ctl', type=Path)
ap.add_argument('--out', type=Path)
ap.add_argument('--control', action='store_true')
ap.add_argument('--fixtures', type=Path, default=ROOT / 'shared/golden/fixtures.json')
args = ap.parse_args()
OUT = (args.out or Path(tempfile.mkdtemp(prefix='f20-'))).resolve()
OUT.mkdir(parents=True, exist_ok=True)
LOG = open(OUT / 'f20.log', 'w')
results = []
seq = [0]


def say(text):
    print(text); LOG.write(text + '\n'); LOG.flush()


def check(name, ok, detail=''):
    results.append((name, bool(ok), detail))
    say(f'{"PASS" if ok else "FAIL"} {name}' + (f'：{detail}' if detail else ''))
    return bool(ok)


def ctl(*a):
    subprocess.run([str(args.ctl), *map(str, a)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def read_json(cmd, name):
    seq[0] += 1
    path = OUT / f'{name}-{seq[0]}.json'
    path.unlink(missing_ok=True)
    ctl(*cmd, path)
    end = time.monotonic() + 15
    while time.monotonic() < end:
        if path.exists() and path.stat().st_size > 0:
            time.sleep(0.1)
            try:
                return json.loads(path.read_text())
            except ValueError:
                pass
        time.sleep(0.1)
    return None


def state():
    return read_json(['state'], 'state') or {}


def events():
    return (read_json(['maquiet', 'events'], 'events') or {}).get('events', [])


def wait(pred, timeout=30):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if pred():
                return True
        except (KeyError, TypeError):
            pass
        time.sleep(0.3)
    return False


def tone(path, seconds, channels):
    rate = 16000
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(channels); w.setsampwidth(2); w.setframerate(rate)
        frame = lambda i: struct.pack('<h', int(8000 * math.sin(2 * math.pi * 440 * i / rate)))
        w.writeframes(b''.join(frame(i) * channels for i in range(rate * seconds)))


def recording():
    return state().get('recorder', {}).get('recording')


def start(wav, both):
    ctl('record-sim', wav, 1, 1 if both else 0)
    return wait(lambda: state()['recorder']['recording'] and state()['recorder']['elapsed'] > 1, 30)


def stop():
    ctl('record', 'stop')
    return wait(lambda: not recording(), 30)


def fmt(evs):
    return [f'{e["kind"]}:{e["name"]}:{"有聲" if e["sound"] else "無聲"}{"（暫停中）" if e.get("micPaused") else ""}' for e in evs]


def quiet_info():
    return read_json(['maquiet', 'events'], 'events') or {}


def boundary(M, wav, recording_first, auth):
    """假通知中心卡住等待，等待中切換錄音狀態，放行後回傳交給系統的那一筆（stage add）和經過的等待"""
    ctl('maquiet', 'center', 'fake', auth)
    ctl('maquiet', 'center', 'hold', 'on')
    if recording_first and not start(wav, True):
        return None, 'record-sim 開始錄音失敗'
    ctl('maquiet', 'clear')
    ctl('maquiet', 'notify', M)
    if not wait(lambda: quiet_info().get('pending', 0) >= 1, 15):
        return None, '沒有卡在查權限'
    before = recording()
    ok = stop() if recording_first else start(wav, True)
    if not ok:
        return None, '切換錄音狀態失敗'
    after = recording()
    if auth == 'notDetermined':
        ctl('maquiet', 'center', 'release')   # 放行查權限，接著卡在授權詢問
        if not wait(lambda: any(e['kind'] == 'center' and e['name'] == 'request' for e in events()), 15):
            return None, '沒有走到授權詢問'
    ctl('maquiet', 'center', 'hold', 'off')
    ctl('maquiet', 'center', 'release')
    want = f'#{M}'
    wait(lambda: any(e['kind'] == 'notification' and e.get('stage') == 'add' and e['name'].endswith(want) for e in events()), 15)
    evs = events()
    adds = [e for e in evs if e['kind'] == 'notification' and e.get('stage') == 'add' and e['name'].endswith(want)]
    steps = [f'{e["name"]}({e["stage"]})' for e in evs if e['kind'] == 'center']
    if not recording_first:
        stop()
    drained = wait(lambda: quiet_info().get('pending', 1) == 0, 15)   # 切回真實前，卡住的回呼都已放行
    ctl('maquiet', 'center', 'real')
    if not drained:
        return None, f'切回真實前還有卡住的回呼；等待 {steps}'
    if len(adds) != 1:
        return None, f'交出 {len(adds)} 筆；等待 {steps}'
    return adds[0], f'post 時錄音 {before}→交出時 {after}；交出時{"有聲" if adds[0]["sound"] else "無聲"}；等待 {steps}'


def switch_real(M, label):
    """卡在查權限時直接切回真實（審查指出的時序）：卡住的回呼以取消完成，收尾的工作走到出口被攔下，不可有 real:*"""
    ctl('maquiet', 'center', 'fake', 'authorized')
    ctl('maquiet', 'center', 'hold', 'on')
    ctl('maquiet', 'clear')
    ctl('maquiet', 'notify', M)
    if not wait(lambda: quiet_info().get('pending', 0) >= 1, 15):
        ctl('maquiet', 'center', 'real')
        return None, '沒有卡在查權限'
    ctl('maquiet', 'center', 'real')
    exits = lambda: [e['name'] for e in events() if e['kind'] == 'center' and e['name'].split(':')[0] in ('blocked', 'real')]
    wait(lambda: exits(), 10)
    time.sleep(2)   # 再等一下，看有沒有晚到的
    evs = events()
    names = [e['name'] for e in evs if e['kind'] == 'center']
    info = quiet_info()
    out = {'cancelled': [n for n in names if n.startswith('cancelled:')], 'blocked': [n for n in names if n.startswith('blocked:')],
           'real': [n for n in names if n.startswith('real:')], 'pending': info.get('pending'), 'fake': info.get('fake')}
    say(f'{label}：{names}；pending {out["pending"]}、fake {out["fake"]}')
    return out, f'{names}'


def boundaries(M, wav, label):
    out = {}
    for key, first, auth in (('start', False, 'authorized'), ('stop', True, 'authorized'), ('first-auth', False, 'notDetermined')):
        add, detail = boundary(M, wav, first, auth)
        out[key] = (add, detail)
        say(f'{label} {key}：{detail}')
    return out


def main():
    if not (args.home / 'shiyin.sqlite').exists():
        sys.exit('DEBUG 版要先用這個 SHIYIN_HOME 開著')
    ctl('maquiet', 'dry', 'on')   # 啟動參數已經是試跑；再開一次保險
    ctl('maquiet', 'on')
    ev = read_json(['maquiet', 'events'], 'events') or {}
    if not check('前置／試跑模式開著（不真的出聲）', ev.get('dryRun') is True, f'{ev.get("dryRun")}'):
        return
    import sqlite3
    ctl('seedfixtures', args.fixtures, 'zh')
    time.sleep(3)
    con = sqlite3.connect(f'file:{args.home / "shiyin.sqlite"}?mode=ro', uri=True)
    ids = [r[0] for r in con.execute('SELECT id FROM meetings WHERE deleted_at IS NULL ORDER BY id')]
    con.close()
    if not check('前置／示範會議', ids, f'{ids}'):
        return
    M = ids[0]
    both_wav, mono_wav = OUT / 'tone-both.wav', OUT / 'tone-mono.wav'
    tone(both_wav, 40, 2)
    tone(mono_wav, 90, 1)

    # 不在錄音時：照舊有聲音
    ctl('maquiet', 'clear')
    ctl('maquiet', 'sound', 'Tink')
    ctl('maquiet', 'notify', M)
    evs = events()
    check('不在錄音時：提示音、通知照舊有聲音（F20.4）',
          len(evs) == 2 and all(e['sound'] and not e['recording'] for e in evs), f'{fmt(evs)}')

    # 雙聲道錄音中
    if not check('前置／record-sim 雙聲道開始錄音', start(both_wav, True)):
        return
    ctl('maquiet', 'clear')
    ctl('hotkey', 'bookmark')
    star = state().get('menuBarSymbol')
    ctl('hotkey', 'mic')
    paused = state().get('recorder', {}).get('micPaused')
    ctl('maquiet', 'notify', M)
    ctl('maquiet', 'sound', 'Pop')
    ctl('hotkey', 'mic')
    resumed = state().get('recorder', {}).get('micPaused')
    ctl('maquiet', 'notify', M)
    evs = events()
    kinds = [(e['kind'], e['name']) for e in evs]
    want = [('sound', 'Tink'), ('sound', 'Pop'), ('notification', '轉錄完成'), ('sound', 'Pop'), ('sound', 'Pop'), ('notification', '轉錄完成')]
    check('錄音中：⌃⌥⌘B、⌃⌥⌘M（暫停、繼續）、截圖的音效、通知（含暫停中）都沒有聲音（F20.1、F20.2）',
          kinds == want and all(not e['sound'] and e['recording'] for e in evs) and evs[2].get('micPaused'), f'{fmt(evs)}')
    check('錄音中：畫面回饋照舊（標記後選單列是星號、⌃⌥⌘M 暫停再繼續）（F20.3）',
          star == 'star.circle.fill' and paused is True and resumed is False, f'選單列 {star}、暫停 {paused}、繼續後 {resumed}')
    if not check('前置／第一段停止', stop()):
        return

    # 單聲道錄音中：錯誤提示音；第一段的轉錄在這段錄音中完成
    if not check('前置／record-sim 單聲道開始錄音（第二段）', start(mono_wav, False)):
        return
    ctl('maquiet', 'clear')
    ctl('hotkey', 'mic')
    s = state().get('recorder', {})
    evs = events()
    beeps = [e for e in evs if e['kind'] == 'beep']
    check('錄音中只有一個音源：⌃⌥⌘M 的錯誤提示音沒有聲音、沒有暫停（F20.1）',
          len(beeps) == 1 and not beeps[0]['sound'] and s.get('micPaused') is False, f'{fmt(evs)}、暫停 {s.get("micPaused")}')
    got = wait(lambda: any(e['kind'] == 'notification' and e['recording'] for e in events()), 60)
    evs = [e for e in events() if e['kind'] == 'notification']
    if got:
        check('真的別場轉錄完成（第一段的轉錄在第二段錄音中完成）：通知沒有聲音（F20.2）',
              all(not e['sound'] for e in evs if e['recording']), f'{fmt(evs)}')
    else:
        import sqlite3
        con = sqlite3.connect(f'file:{args.home / "shiyin.sqlite"}?mode=ro', uri=True)
        jobs = con.execute("SELECT meeting_id, kind, status, COALESCE(error_kind, '') FROM jobs ORDER BY id").fetchall()
        con.close()
        say(f'略過：第一段的轉錄沒在第二段錄音中完成（60 秒內），通知 {fmt(evs)}；工作 {jobs}')
    if not check('前置／第二段停止', stop()):
        return

    # 停止後：又有聲音
    ctl('maquiet', 'clear')
    ctl('maquiet', 'sound', 'Tink')
    ctl('maquiet', 'notify', M)
    evs = [e for e in events() if e['name'] in ('Tink', '轉錄完成') and not e['recording']]
    check('停止後：提示音、通知又有聲音', len(evs) >= 2 and all(e['sound'] for e in evs), f'{fmt(evs)}')

    # 跨錄音邊界（REV-UF5）：交給系統的那一刻才判斷
    b = boundaries(M, both_wav, '跨錄音邊界')
    add, detail = b['start']
    check('跨錄音邊界：不在錄音時發出、等查權限時開始錄音 → 交出時沒有聲音（F20.2）',
          add is not None and not add['sound'] and add['recording'], detail)
    add, detail = b['stop']
    check('跨錄音邊界：錄音中發出、等查權限時停止錄音 → 交出時有聲音（F20.2、F20.4）',
          add is not None and add['sound'] and not add['recording'], detail)
    add, detail = b['first-auth']
    check('跨錄音邊界：第一次授權（查權限、授權詢問都等過），等待中開始錄音 → 交出時沒有聲音（F20.2）',
          add is not None and not add['sound'] and add['recording'] and 'request(held)' in detail, detail)

    # 切回真實時的進行中工作（REV2-UF5）
    r, detail = switch_real(M, '切回真實')
    check('切回真實：卡住的回呼以取消完成，收尾的工作在授權詢問／送出被攔下，沒有任何一筆交給真的系統（§F20.2 DEBUG）',
          r is not None and r['cancelled'] and r['blocked'] and not r['real'] and r['pending'] == 0 and r['fake'] == -1, detail)

    if args.control:
        say('--- 失效對照：maquiet guard off（拿掉出口防護；只記 real:*，不真的呼叫系統）')
        ctl('maquiet', 'guard', 'off')
        r, detail = switch_real(M, '對照 切回真實')
        ctl('maquiet', 'guard', 'on')
        check('失效對照：拿掉出口防護時，切回真實後進行中的工作會走到真的系統（有 real:*，新測試會判成不符）',
              r is not None and r['real'] and not r['blocked'], detail)
        say('--- 失效對照：maquiet early on（修正前在 post 開頭判斷）時跨錄音邊界判錯')
        ctl('maquiet', 'early', 'on')
        b = boundaries(M, both_wav, '對照')
        ctl('maquiet', 'early', 'off')
        (a1, d1), (a2, d2) = b['start'], b['stop']
        check('失效對照：判斷時間退回 post 開頭時，開始錄音的方向交出時有聲音、停止錄音的方向沒有聲音（新測試會判成不符）',
              a1 is not None and a1['sound'] and a2 is not None and not a2['sound'], f'{d1}；{d2}')
        say('--- 失效對照：maquiet off（修正前）時錄音中照舊有聲音（試跑，只記下）')
        ctl('maquiet', 'off')
        if check('對照／前置：record-sim 雙聲道開始錄音', start(both_wav, True)):
            ctl('maquiet', 'clear')
            ctl('hotkey', 'bookmark')
            ctl('hotkey', 'mic')
            ctl('maquiet', 'notify', M)
            ctl('hotkey', 'mic')
            evs = [e for e in events() if e['recording']]
            check('失效對照：錄音中的 Tink、Pop、通知都有聲音', len(evs) == 4 and all(e['sound'] for e in evs), f'{fmt(evs)}')
            stop()
        if check('對照／前置：record-sim 單聲道開始錄音', start(mono_wav, False)):
            ctl('maquiet', 'clear')
            ctl('hotkey', 'mic')
            evs = [e for e in events() if e['kind'] == 'beep']
            check('失效對照：錄音中只有一個音源時錯誤提示音有聲音', len(evs) == 1 and evs[0]['sound'], f'{fmt(evs)}')
            stop()
        ctl('maquiet', 'on')

    all_events = []
    for path in sorted(OUT.glob('events-*.json')):
        try:
            all_events += json.loads(path.read_text()).get('events', [])
        except ValueError:
            pass
    check('整個過程沒有一筆真的播出聲音（試跑模式）', all_events and not any(e.get('actuallyPlayed') for e in all_events),
          f'紀錄 {len(all_events)} 筆')


main()
failed = [n for n, ok, _ in results if not ok]
say(f'結果：{len(results) - len(failed)}/{len(results)} PASS' + (f'；FAIL：{failed}' if failed else ''))
(OUT / 'summary.json').write_text(json.dumps([{'name': n, 'pass': ok, 'detail': d} for n, ok, d in results], ensure_ascii=False, indent=2))
sys.exit(1 if failed else 0)
