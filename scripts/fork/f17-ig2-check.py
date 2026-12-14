#!/usr/bin/env python3
"""F17 的後續 IG2（fork design §F17.5）與第八次整併（§F0.7）。check.sh 第 25 項。

對一個用暫存 SHIYIN_HOME、測試 bundle id 開著的 DEBUG 版（-llmProvider none）：
  1. 一般錄音匯入（`import <wav>`，走 Importer.importFile）：先放「下一個會議 id.wav」再匯入（來源可讀、讀不到、消失）→ 匯入失敗、
     原檔逐位元組不變、沒有半場會議、沒有 .ma-import-* 暫存檔；排轉錄工作失敗（觸發器）→ 只刪這次裝上的檔；安裝後換檔 → 替代檔還在；
     成功 → 證明在轉錄工作排好後放掉。失敗的案例都不會排轉錄工作（DEBUG 版沒有模型時不能下載）。
  2. 壓縮（`maimport compress <id>`）：先放同名的 `<id>.m4a` → 原檔不被刪，壓縮寫到 `<id>-1.m4a`、會議的錄音改指它、wav 刪掉。
  3. 解開封包的資料夾刪不掉（`maimport fault keepdir`：tmp/ 改 555；`keepall`：資料夾也 555＋`maimport deadline 3`）
     → 成功匯入後證明、描述子在幾秒內放掉，log 有那個資料夾的位置。
  4. 重點標記 1e300：選那場、`seek 1e300`（播放器載入前、後）→ app 還在、播放位置是 0～會議長度。
  5. 第八次整併：`maimport topicband` 用 PlayerBar 傳給議題帶的同一個 onSeek 點一段 → 從那段開始播放、紀錄頁收到捲動的請求（F4.10）。
  2 的競態（REV-IG2 P2，`maimport fault compressrace`）：決定輸出名字之後、上游刪除之前，別人用 RENAME_EXCL 裝同名檔 → 那個檔不被刪。
--control：`maimport guard off` 時 1（可讀、讀不到）、2、2 的競態一定 FAIL；`maimport compressclaim off`（上一版）時 2 的競態一定 FAIL；`maimport release legacy` 時 3 一定 FAIL；
  `topicband … upstream`（上游原本的閉包）時 5 一定 FAIL。4 沒有改程式，沒有對照（§F17.5）。
--phase recover-seed｜recover-check：復原當掉的錄音（Importer 的 move）撞名。seed 在 app 關著時放 recording/<不存在的 id>-x.wav
  和「下一個會議 id.wav」，重開後 check：原檔不變、錄音檔留在 recording/、沒有新會議。
用法：python3 scripts/fork/f17-ig2-check.py <SHIYIN_HOME> <shiyinctl> --out <資料夾> [--control] [--phase …] [--pid <pid>]
exit 0 通過、1 不符、2 沒辦法跑。
"""
import argparse
import json
import math
import os
import shutil
import sqlite3
import struct
import subprocess
import sys
import time
import wave
import zipfile
from pathlib import Path

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument('home', type=Path)
ap.add_argument('ctl', type=Path)
ap.add_argument('--out', type=Path, required=True)
ap.add_argument('--control', action='store_true')
ap.add_argument('--phase', choices=['main', 'recover-seed', 'recover-check'], default='main')
args = ap.parse_args()
HOME, CTL, OUT = args.home.resolve(), args.ctl, args.out.resolve()
DB, AUDIO, TMP = HOME / 'shiyin.sqlite', HOME / 'audio', HOME / 'tmp'
OUT.mkdir(parents=True, exist_ok=True)
if HOME == (Path.home() / 'Library/Application Support/Shiyin').resolve():
    sys.exit('不能對正式的資料夾跑')
if not DB.exists():
    print(f'{DB} 不存在：DEBUG 版要先用這個 SHIYIN_HOME 開過'); sys.exit(2)
results = []
LOG = open(OUT / f'ig2-{args.phase}.log', 'w')
EXISTING = b'RIFF-EXISTING-NOT-OURS' * 64
FOREIGN_M4A = b'FOREIGN-M4A-NOT-OURS' * 64
SUBSTITUTE = b'SUBSTITUTE-NOT-OURS'


def say(text):
    print(text); LOG.write(text + '\n'); LOG.flush()


def check(name, ok, detail=''):
    results.append((name, bool(ok), detail))
    say(f'{"PASS" if ok else "FAIL"} {name}' + (f'：{detail}' if detail else ''))
    return bool(ok)


def ctl(*a):
    subprocess.run([str(CTL), *map(str, a)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def wait(pred, timeout=15, step=0.2):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if pred():
                return True
        except (sqlite3.Error, OSError, ValueError, KeyError, TypeError):
            pass
        time.sleep(step)
    return False


def query(sql, a=()):
    con = sqlite3.connect(f'file:{DB}?mode=ro', uri=True, timeout=5)
    try:
        return con.execute(sql, a).fetchall()
    finally:
        con.close()


def write_db(sql):
    con = sqlite3.connect(DB, timeout=10)
    try:
        con.executescript(sql)
    finally:
        con.close()


def app_pid():
    r = subprocess.run(['lsof', '-t', str(DB)], capture_output=True, text=True)
    pids = [p for p in r.stdout.split() if p.isdigit()]
    return int(pids[0]) if pids else None


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def read_json(path, timeout=10):
    path = Path(path)
    if not wait(lambda: path.exists() and path.stat().st_size > 0, timeout):
        return None
    time.sleep(0.2)
    return json.loads(path.read_text())


seq = [0]


def debug_json(*a, timeout=10):
    """DEBUG 指令寫 JSON 到暫存檔再讀回"""
    seq[0] += 1
    path = OUT / f'out-{seq[0]}.json'
    path.unlink(missing_ok=True)
    ctl(*a[:-1], path, *a[-1]) if isinstance(a[-1], tuple) else ctl(*a, path)
    data = read_json(path, timeout) or {}
    path.unlink(missing_ok=True)
    return data


def state():
    return debug_json('state')


def proofs():
    return debug_json('maimport', 'proofs')


def meeting_ids():
    return {r[0] for r in query('SELECT id FROM meetings')}


def next_meeting_id():
    s = query("SELECT seq FROM sqlite_sequence WHERE name = 'meetings'")
    return max(s[0][0] if s else 0, max(meeting_ids() or {0})) + 1


def temps():
    return sorted(p.name for p in AUDIO.glob('.ma-import-*')) if AUDIO.exists() else []


def tone(path, seconds=3, rate=16000):
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(b''.join(struct.pack('<h', int(3000 * math.sin(2 * math.pi * 440 * i / rate))) for i in range(seconds * rate)))
    return path


def sentinels():
    AUDIO.mkdir(exist_ok=True)
    (AUDIO / 'recording').mkdir(exist_ok=True)
    (AUDIO / '990001.wav').write_bytes(b'RIFF-other-meeting-1' * 100)


def sentinels_ok():
    a = AUDIO / '990001.wav'
    return (AUDIO / 'recording').is_dir() and a.is_file() and a.read_bytes() == b'RIFF-other-meeting-1' * 100


def jobs_trigger(on, message='IG2 enqueue'):
    write_db('DROP TRIGGER IF EXISTS ig2_fail;' + (f"""
        CREATE TRIGGER ig2_fail BEFORE INSERT ON jobs
        WHEN (SELECT source FROM meetings WHERE id = NEW.meeting_id) = 'import'
        BEGIN SELECT RAISE(ABORT, '{message}'); END;""" if on else ''))


def log_lines(pid, since, needle):
    out = subprocess.run(['/usr/bin/log', 'show', '--start', since, '--info', '--style', 'compact', '--predicate',
                          f'processID == {pid} AND subsystem == "com.weiwei.shiyin"'], capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if needle in line]


def import_file(src, expect_failure):
    """`import <檔案>`（Importer.importFile）：失敗時等 errorMessage 出現這個檔名，成功時等新的會議。回傳 (新會議, 錯誤, 前置成立)"""
    before = meeting_ids()
    ctl('import', src)
    if expect_failure:
        ok = wait(lambda: src.name in (state().get('errorMessage') or ''), 15, 0.5)
    else:
        ok = wait(lambda: meeting_ids() - before, 15, 0.5)
    time.sleep(0.5)
    return meeting_ids() - before, state().get('errorMessage') or '', ok


def import_package(path):
    before = meeting_ids()
    ctl('import', path)
    ok = wait(lambda: meeting_ids() - before, 20, 0.5)
    time.sleep(0.5)
    new = meeting_ids() - before
    return (max(new) if new else None), ok


def make_package(src, dst, audio_path, meeting=None):
    work = OUT / f'pkg-{dst.stem}'
    shutil.rmtree(work, ignore_errors=True)
    with zipfile.ZipFile(src) as z:
        z.extractall(work)
    shutil.copy(audio_path, work / 'audio.wav')
    m = json.loads((work / 'manifest.json').read_text())
    m['audio'] = 'audio.wav'
    (work / 'manifest.json').write_text(json.dumps(m))
    if meeting:
        mt = json.loads((work / 'meeting.json').read_text())
        mt.update(meeting)
        (work / 'meeting.json').write_text(json.dumps(mt))
    dst.unlink(missing_ok=True)
    with zipfile.ZipFile(dst, 'w') as z:
        for f in sorted(work.iterdir()):
            z.write(f, f.name)
    return dst


def selected(mid, timeout=8):
    return wait(lambda: (lambda st: st.get('selection') == mid and st.get('detailMeetingId') == mid)(state()), timeout, 0.3)


def unlock_tmp():
    """keepdir、keepall 改的權限改回來、刪掉留下的解開資料夾"""
    if TMP.exists():
        os.chmod(TMP, 0o755)
        for d in TMP.iterdir():
            if d.is_dir():
                os.chmod(d, 0o755)
                shutil.rmtree(d, ignore_errors=True)


# ---------- 1. 一般錄音匯入 ----------

def case_collision(kind, pid, control=False):
    """先放「下一個會議 id.wav」再匯入：kind＝readable｜unreadable｜vanish。回傳 (前置成立, 原檔還在)"""
    nid = next_meeting_id()
    dest = AUDIO / f'{nid}.wav'
    dest.write_bytes(EXISTING)
    src = tone(OUT / f'ig2-{"ctl-" if control else ""}{kind}-{nid}.wav')
    if kind != 'readable':
        ctl('maimport', 'fault', kind)
    new, err, ok = import_file(src, True)
    ctl('maimport', 'fault', 'off')
    prefix = '對照／' if control else ''
    pre = check(f'{prefix}前置／1 目的檔已存在（{kind}）：匯入真的失敗', ok and not new, f'{err[:90]}，新會議 {sorted(new)}')
    kept = dest.is_file() and dest.read_bytes() == EXISTING
    check(f'{prefix}1 目的檔已存在（{kind}）：{dest.name} 逐位元組不變、沒有半場會議、沒有暫存檔',
          kept and not new and not temps(), f'存在 {dest.exists()}、暫存 {temps()}')
    dest.unlink(missing_ok=True)
    os.chmod(src, 0o644) if src.exists() else None
    return pre, kept


def importer_cases(pid):
    say('--- 1 一般錄音匯入（Importer.importFile）')
    sentinels()
    for kind in ('readable', 'unreadable', 'vanish'):
        case_collision(kind, pid)
    # 排轉錄工作失敗：只刪這次裝上的檔
    nid = next_meeting_id()
    jobs_trigger(True)
    src = tone(OUT / f'ig2-enqueue-{nid}.wav')
    new, err, ok = import_file(src, True)
    jobs_trigger(False)
    if check('前置／1 排轉錄工作失敗：匯入真的因觸發器失敗', ok and 'IG2 enqueue' in err, err[:90]):
        check('1 排轉錄工作失敗：這次裝上的錄音刪掉、別的檔在、沒有暫存檔、沒有半場會議',
              not (AUDIO / f'{nid}.wav').exists() and sentinels_ok() and not temps() and not new, f'{temps()} {sorted(new)}')
    # 安裝之後目的路徑被換檔
    nid = next_meeting_id()
    jobs_trigger(True, 'IG2 swap')
    ctl('maimport', 'fault', 'swap')
    src = tone(OUT / f'ig2-swap-{nid}.wav')
    new, err, ok = import_file(src, True)
    ctl('maimport', 'fault', 'off')
    jobs_trigger(False)
    swapped = sorted(AUDIO.glob('.ma-swapped-*'))
    dest = AUDIO / f'{nid}.wav'
    if check('前置／1 安裝後換檔：匯入真的失敗、安裝的檔真的被換走', ok and 'IG2 swap' in err and bool(swapped), f'{err[:60]} {[p.name for p in swapped]}'):
        check('1 安裝後換檔：清理比對不上、替代檔還在、沒有暫存檔、沒有半場會議',
              dest.is_file() and dest.read_bytes() == SUBSTITUTE and not temps() and not new, f'{dest.name} 存在 {dest.exists()}')
    for p in swapped:
        p.unlink()
    dest.unlink(missing_ok=True)
    # 成功：證明在轉錄工作排好後放掉。工作一排好就改成 cancelled（觸發器），不真的轉錄、不接著壓縮
    write_db("""DROP TRIGGER IF EXISTS ig2_hold;
        CREATE TRIGGER ig2_hold AFTER INSERT ON jobs WHEN (SELECT source FROM meetings WHERE id = NEW.meeting_id) = 'import'
        BEGIN UPDATE jobs SET status = 'cancelled' WHERE id = NEW.id; END;""")
    src = tone(OUT / 'ig2-ok.wav')
    new, err, ok = import_file(src, False)
    write_db('DROP TRIGGER IF EXISTS ig2_hold;')
    if check('前置／1 成功匯入：有新會議、轉錄工作排好了（改成 cancelled，不真的轉錄）', ok and new
             and query('SELECT status FROM jobs WHERE meeting_id = ?', (max(new),)) == [('cancelled',)], f'{sorted(new)}'):
        mid = max(new)
        audio = query('SELECT audio_file FROM meetings WHERE id = ?', (mid,))
        path = AUDIO / audio[0][0] if audio else None
        released = wait(lambda: proofs().get('proofs') == 0 and proofs().get('open') == 0, 5, 0.3)
        check('1 成功匯入：錄音內容對、證明和描述子在轉錄工作排好後放掉',
              path and path.is_file() and path.read_bytes() == src.read_bytes() and released, f'{proofs()}')
    check('1 別場的錄音、recording/ 都在', sentinels_ok())


# ---------- 2. 壓縮 ----------

def compress_case(mid, control=False):
    prefix = '對照／' if control else ''
    other = AUDIO / f'{mid}.m4a'
    other.write_bytes(FOREIGN_M4A)
    wav = query('SELECT audio_file FROM meetings WHERE id = ?', (mid,))[0][0]
    ctl('maimport', 'compress', mid)
    done = wait(lambda: query('SELECT audio_file FROM meetings WHERE id = ?', (mid,))[0][0].endswith('.m4a'), 40, 0.5)
    audio = query('SELECT audio_file FROM meetings WHERE id = ?', (mid,))[0][0]
    pre = check(f'{prefix}前置／2 壓縮真的做完（會議的錄音改成 m4a）', done, f'{wav} → {audio}')
    kept = other.is_file() and other.read_bytes() == FOREIGN_M4A
    check(f'{prefix}2 壓縮：同名的 {other.name} 不被刪、內容不變；寫到別的名字、檔案在、wav 刪掉',
          kept and audio != other.name and (AUDIO / audio).is_file() and (AUDIO / audio).stat().st_size > 1000
          and not (AUDIO / wav).exists(), f'會議的錄音 {audio}、{other.name} 存在 {other.exists()}')
    return pre, kept


RACE = b'RACE-NOT-OURS'


def race_files():
    return sorted(p.name for p in AUDIO.iterdir() if p.is_file() and p.stat().st_size == len(RACE) and p.read_bytes() == RACE)


def compress_race_case(mid, label=''):
    """maimport fault compressrace：決定輸出名字之後、上游刪除之前，別人用 RENAME_EXCL 把一個檔裝到同一個名字（REV-IG2 P2）。
    回傳 (前置成立, 那個檔還在)"""
    prefix = f'對照（{label}）／' if label else ''
    wav = query('SELECT audio_file FROM meetings WHERE id = ?', (mid,))[0][0]
    before = race_files()
    ctl('maimport', 'fault', 'compressrace')
    ctl('maimport', 'compress', mid)
    done = wait(lambda: query('SELECT audio_file FROM meetings WHERE id = ?', (mid,))[0][0].endswith('.m4a'), 40, 0.5)
    ctl('maimport', 'fault', 'off')
    audio = query('SELECT audio_file FROM meetings WHERE id = ?', (mid,))[0][0]
    pre = check(f'{prefix}前置／2 競態：壓縮真的做完（會議的錄音改成 m4a）', done, f'{wav} → {audio}')
    after = race_files()
    kept = len(after) == len(before) + 1
    check(f'{prefix}2 競態：決定名字之後別人裝的同名檔不被刪；壓縮裝到佔下的名字、檔案在、wav 刪掉（REV-IG2 P2）',
          kept and (AUDIO / audio).is_file() and (AUDIO / audio).stat().st_size > 1000 and not (AUDIO / wav).exists(),
          f'會議的錄音 {audio}；那個檔 {sorted(set(after) - set(before)) or "不見了"}')
    for name in set(after) - set(before):
        (AUDIO / name).unlink(missing_ok=True)
    return pre, kept


# ---------- 3. 解開的資料夾刪不掉 ----------

def keep_case(pkg, mode, pid, control=False):
    """mode＝keepdir｜keepall。回傳 (前置成立, 證明放掉)"""
    prefix = '對照／' if control else ''
    since = time.strftime('%Y-%m-%d %H:%M:%S')
    ctl('maimport', 'fault', mode)
    if mode == 'keepall':
        ctl('maimport', 'deadline', 3)
    mid, ok = import_package(pkg)
    ctl('maimport', 'fault', 'off')
    left = [d for d in TMP.iterdir() if d.is_dir()] if TMP.exists() else []
    pre = check(f'{prefix}前置／3 {mode}：匯入成功、解開的資料夾真的刪不掉', ok and mid and len(left) == 1, f'{mid} {[d.name for d in left]}')
    if mode == 'keepall':
        early = proofs()
        check(f'{prefix}前置／3 keepall：時間到之前證明還在（只剩時間到會放掉）', early.get('proofs') == 1, f'{early}')
    released = wait(lambda: (lambda p: p.get('proofs') == 0 and p.get('open') == 0 and any(str(d) in p.get('leftDirs', []) for d in left))(proofs()),
                    12, 0.5)
    lines = log_lines(pid, since, 'temp folder was not removed') if pid else []
    logged = any(left and str(left[0]) in line for line in lines) if pid else True
    check(f'{prefix}3 {mode}：證明、描述子在幾秒內放掉，log 寫了資料夾的位置',
          released and logged, f'{proofs()}；log {len(lines)} 行')
    ctl('maimport', 'deadline', 0)
    unlock_tmp()
    return pre, released


# ---------- 主流程 ----------

def main_phase():
    pid = app_pid()
    if not pid:
        print('找不到開著這個資料庫的 DEBUG 版'); sys.exit(2)
    ctl('maimport', 'guard', 'on'); ctl('maimport', 'release', 'on'); ctl('maimport', 'fault', 'off'); ctl('maimport', 'deadline', 0)
    ctl('maimport', 'compressclaim', 'on')
    AUDIO.mkdir(exist_ok=True)
    # 準備：基準 srt → 匯出封包 → 帶 3 秒錄音、1e300 的重點、兩個議題的封包
    srt = OUT / 'base.srt'
    srt.write_text('1\n00:00:00,500 --> 00:00:02,500\nHello there.\n')
    before = meeting_ids()
    ctl('import', srt)
    if not wait(lambda: meeting_ids() - before, 10):
        print('準備：匯入基準的 srt 失敗'); sys.exit(2)
    base = max(meeting_ids() - before)
    plain = OUT / 'plain.shiyin'
    ctl('export', 'package', 'shiyin', plain, 1, 1, base)
    receipt = read_json(OUT / 'plain.shiyin.progress.json', 15)
    if not receipt or receipt.get('result') != 'ok':
        print(f'準備：匯出封包沒有完成：{receipt}'); sys.exit(2)
    wav = tone(OUT / 'pkg-audio.wav')
    notes = {'title': 'IG2', 'topics': [{'title': '第一個議題', 'start': '00:00:00', 'points': [{'text': '一', 'time': '00:00:00'}]},
                                        {'title': '第二個議題', 'start': '00:00:02', 'points': [{'text': '二', 'time': '00:00:02'}]}]}
    pkg = make_package(plain, OUT / 'ig2.shiyin', wav, {'bookmarks': [{'time': 1e300, 'label': 'far'}], 'notes': notes, 'durationSeconds': 3})

    importer_cases(pid)

    say('--- 2 壓縮的同名輸出')
    mid, ok = import_package(pkg)
    if check('前置／2 匯入帶 wav 的封包', ok and mid):
        compress_case(mid)
    mid, ok = import_package(pkg)
    if check('前置／2 競態：匯入帶 wav 的封包', ok and mid):
        compress_race_case(mid)
    check('2 app 還在', alive(pid))

    say('--- 3 解開封包的資料夾刪不掉')
    keep_case(pkg, 'keepdir', pid)
    keep_case(pkg, 'keepall', pid)

    say('--- 4 重點標記 1e300')
    mid, ok = import_package(pkg)
    if check('前置／4 重點標記 1e300 照存', ok and query('SELECT time FROM bookmarks WHERE meeting_id = ?', (mid,)) == [(1e300,)]):
        ctl('select', mid)
        ctl('seek', '1e300', 'play')   # 選了馬上 seek：播放器可能還沒載入（長度 0，CMTime 變成無限）
        time.sleep(1.5)
        early = state().get('player', {})
        check('4 選了馬上 seek 1e300：app 還在、播放位置在 0～會議長度', alive(pid) and selected(mid)
              and 0 <= early.get('time', -1) <= max(early.get('duration', 0), 3) + 0.5, f'{early}')
        wait(lambda: state().get('player', {}).get('duration', 0) > 0, 8)
        ctl('seek', '1e300')
        time.sleep(1)
        p = state().get('player', {})
        check('4 載入後 seek 1e300：app 還在、播放位置夾到結尾（會議長度）', alive(pid) and p.get('loaded')
              and abs(p.get('time', -1) - p.get('duration', -9)) < 0.05, f'{p}')
        ctl('toggle'); time.sleep(0.5); ctl('toggle')
        check('4 之後照常播放、暫停：app 還在', alive(pid))

    say('--- 5 第八次整併：議題帶的 onSeek（F4.10）')
    ctl('tab', 'summary')
    time.sleep(0.5)
    band = debug_json('maimport', 'topicband', 1, ())
    check('前置／5 議題帶有兩段（同 PlayerBar 的算法）', band.get('count') == 2, f'{band}')
    check('5 點第二段：從那段開始播放、紀錄頁收到捲到那個議題的請求（F4.10）',
          band.get('requested') is True and band.get('requestBranch') == band.get('branch') == 1
          and abs(band.get('time', -1) - band.get('start', -2)) < 0.05, f'{band}')
    ctl('tab', 'transcript')
    time.sleep(0.5)
    other = debug_json('maimport', 'topicband', 0, ())
    check('5 不在紀錄分頁時只播放、不捲（F4.10）', other.get('requested') is False and abs(other.get('time', -1) - other.get('start', -2)) < 0.05,
          f'{other}')
    ctl('tab', 'summary')

    if args.control:
        control_phase(pid, pkg)
    ctl('maimport', 'guard', 'on'); ctl('maimport', 'release', 'on'); ctl('maimport', 'fault', 'off'); ctl('maimport', 'deadline', 0)


def control_phase(pid, pkg):
    """拿掉修正時，指定的斷言一定 FAIL（前置要成立才算命中）"""
    say('--- 失效對照')
    hits = []
    n = len(results)
    ctl('maimport', 'guard', 'off')
    for kind in ('readable', 'unreadable'):
        pre, kept = case_collision(kind, pid, control=True)
        hits.append(pre and not kept)
    mid, ok = import_package(pkg)
    if ok and mid:
        pre, kept = compress_case(mid, control=True)
        hits.append(pre and not kept)
    else:
        hits.append(False)
    mid, ok = import_package(pkg)
    pre, kept = compress_race_case(mid, 'guard off') if ok and mid else (False, True)
    hits.append(pre and not kept)
    ctl('maimport', 'guard', 'on')
    ctl('maimport', 'compressclaim', 'off')   # 上一版：lstat 找空的名字、不佔
    mid, ok = import_package(pkg)
    pre, kept = compress_race_case(mid, '上一版') if ok and mid else (False, True)
    hits.append(pre and not kept)
    ctl('maimport', 'compressclaim', 'on')
    ctl('maimport', 'release', 'legacy')
    pre, released = keep_case(pkg, 'keepdir', pid, control=True)
    hits.append(pre and not released)
    ctl('maimport', 'release', 'on')
    time.sleep(1)
    ctl('tab', 'summary')
    band = debug_json('maimport', 'topicband', 1, ('upstream',))
    ok = band.get('requested') is True and band.get('requestBranch') == 1
    say(f'{"PASS" if ok else "FAIL"} 對照／5 上游原本的閉包：紀錄頁收到捲動的請求：{band}')
    hits.append(band.get('count') == 2 and not ok)
    control = results[n:]
    del results[n:]   # 對照裡的 FAIL 是預期的，不算進主結果
    names = ['1 可讀', '1 讀不到', '2 壓縮', '2 競態（guard off）', '2 競態（上一版 lstat）', '3 keepdir（legacy）', '5 議題帶']
    check(f'失效對照：拿掉修正時 {len(names)} 條都 FAIL（前置都成立）', all(hits),
          '、'.join(f'{n}={"命中" if h else "沒命中"}' for n, h in zip(names, hits)) + f'（對照裡 {sum(1 for r in control if not r[1])} 項 FAIL）')


def recover_seed():
    """app 關著時：放 recording/<不存在的會議 id>-x.wav 和「下一個會議 id.wav」"""
    if app_pid():
        print('recover-seed 要在 app 關著時跑'); sys.exit(2)
    (AUDIO / 'recording').mkdir(parents=True, exist_ok=True)
    nid = next_meeting_id()
    (AUDIO / f'{nid}.wav').write_bytes(EXISTING)
    rec = AUDIO / 'recording' / '987654-ig2.wav'
    tone(rec)
    (OUT / 'recover.json').write_text(json.dumps({'nid': nid, 'rec': str(rec), 'ids': sorted(meeting_ids()),
                                                  'since': time.strftime('%Y-%m-%d %H:%M:%S')}))
    check('前置／復原撞名：放好下一個會議 id 的錄音和 recording/ 裡沒有會議的錄音', (AUDIO / f'{nid}.wav').exists() and rec.exists(),
          f'{nid}.wav、{rec.name}')


def recover_check():
    seed = json.loads((OUT / 'recover.json').read_text())
    pid = app_pid()
    if not pid:
        print('找不到開著這個資料庫的 DEBUG 版'); sys.exit(2)
    time.sleep(2)
    dest, rec = AUDIO / f'{seed["nid"]}.wav', Path(seed['rec'])
    new = meeting_ids() - set(seed['ids'])
    tried = log_lines(pid, seed['since'], 'recover recording failed')
    prefix = '對照／' if args.control else ''
    pre = check(f'{prefix}前置／復原撞名：app 啟動時真的試著復原、因為撞名失敗（log）', bool(tried), f'{len(tried)} 行')
    kept = dest.is_file() and dest.read_bytes() == EXISTING
    ok = kept and rec.is_file() and rec.stat().st_size > 1000 and not new and not temps()
    detail = f'{dest.name} 存在 {dest.exists()}、{rec.name} 存在 {rec.exists()}、新會議 {sorted(new)}'
    if args.control:   # -maImportGuardOff YES 啟動：修正前會刪掉原檔
        say(f'{"PASS" if ok else "FAIL"} 對照／復原撞名：原檔不變：{detail}')
        check('失效對照：修正前（-maImportGuardOff YES）復原撞名會刪掉原檔（前置成立）', pre and not kept, detail)
    else:
        check('復原撞名（Importer 的 move）：原檔逐位元組不變、錄音檔留在 recording/、沒有新會議、沒有暫存檔', ok, detail)
    rec.unlink(missing_ok=True)
    dest.unlink(missing_ok=True)


try:
    {'main': main_phase, 'recover-seed': recover_seed, 'recover-check': recover_check}[args.phase]()
finally:
    if args.phase == 'main':
        try:
            jobs_trigger(False)
            write_db('DROP TRIGGER IF EXISTS ig2_hold;')
            unlock_tmp()
        except (sqlite3.Error, OSError):
            pass
failed = [n for n, ok, _ in results if not ok]
say(f'結果：{len(results) - len(failed)}/{len(results)} PASS' + (f'；FAIL：{failed}' if failed else ''))
(OUT / f'summary-{args.phase}.json').write_text(json.dumps([{'name': n, 'pass': ok, 'detail': d} for n, ok, d in results],
                                                            ensure_ascii=False, indent=2))
sys.exit(1 if failed else 0)
