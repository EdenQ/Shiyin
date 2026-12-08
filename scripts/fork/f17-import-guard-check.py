#!/usr/bin/env python3
"""匯入的防護（requirements F17、fork design §F17）。check.sh #19。

對一個已經開著、用暫存 SHIYIN_HOME、測試 bundle id 的 DEBUG 版跑真的匯入流程（shiyinctl import／export／exporttranscript）：
  A1（F17.1）：在暫存資料庫加觸發器，讓 `.shiyin` 封包匯入寫逐字稿時失敗（模擬匯入到一半出錯）：
    - 沒帶錄音的封包：`audio/`、`audio/recording/`、別場的錄音檔都還在，沒有多出半場會議；
    - 帶錄音的封包：只刪這次複製進來的那個錄音檔，別場的檔還在；
    - 拿掉觸發器後同一個封包照常匯入（錄音在）。
  A2（F17.2）：
    - 匯入時間碼有 inf、nan、負數、太大的 srt：app 不當掉；正常的句子照收，inf／nan／負的那幾句略過，太大的夾到 1e9；
    - 匯入時間是 1e300、-5 的封包：時間夾到 1e9、0；
    - 資料庫裡已經有 1e300 的句子（直接寫進暫存資料庫，模擬舊資料）時匯出 srt：app 不當掉、檔案寫出來。
  失效對照（--control，排在最後）：`maimport guard off` 回到修正前，三條一定 FAIL：
    - A1 沒帶錄音的封包失敗 → 整個 audio/ 被刪；
    - A2 封包的 1e300、-5 沒夾；沒有 inf 的 srt（負數、太大）沒擋、沒夾。
    會當掉的情況（inf 的 srt、匯出 1e300）不拿來當對照：當掉會在使用者畫面上跳出系統的「意外結束」視窗。
用法：python3 scripts/fork/f17-import-guard-check.py <SHIYIN_HOME> <shiyinctl> --out <資料夾> [--control]
只讀寫 <SHIYIN_HOME>；同時只能開一個 DEBUG 版（shiyinctl 是廣播）。exit 0 通過、1 不符。
"""
import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import zipfile
from pathlib import Path

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument('home', type=Path)
ap.add_argument('ctl', type=Path)
ap.add_argument('--out', type=Path, required=True)
ap.add_argument('--control', action='store_true', help='最後跑失效對照（maimport guard off）')
args = ap.parse_args()
HOME, CTL, OUT = args.home.resolve(), args.ctl, args.out.resolve()
DB = HOME / 'shiyin.sqlite'
AUDIO = HOME / 'audio'
OUT.mkdir(parents=True, exist_ok=True)
if HOME == (Path.home() / 'Library/Application Support/Shiyin').resolve():
    sys.exit('不能對正式的資料夾跑')
if not DB.exists():
    sys.exit(f'{DB} 不存在：DEBUG 版要先用這個 SHIYIN_HOME 開著')

results = []   # (名稱, 通過, 說明)
LOG = open(OUT / 'f17.log', 'w')


def say(text):
    print(text); LOG.write(text + '\n'); LOG.flush()


def check(name, ok, detail=''):
    results.append((name, bool(ok), detail))
    say(f'{"PASS" if ok else "FAIL"} {name}' + (f'：{detail}' if detail else ''))
    return ok


def ctl(*a):
    subprocess.run([str(CTL), *map(str, a)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def wait(pred, timeout=15, step=0.2):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if pred():
                return True
        except (sqlite3.Error, OSError, ValueError):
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
    """開著這個暫存資料庫的程序（DEBUG 版）"""
    r = subprocess.run(['lsof', '-t', str(DB)], capture_output=True, text=True)
    pids = [p for p in r.stdout.split() if p.isdigit()]
    return int(pids[0]) if pids else None


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def state():
    path = OUT / 'state-raw.json'
    path.unlink(missing_ok=True)
    ctl('state', path)
    if not wait(lambda: path.exists() and path.stat().st_size > 0, 5):
        return {}
    time.sleep(0.2)
    return json.loads(path.read_text())


def meeting_ids():
    return {r[0] for r in query('SELECT id FROM meetings')}


def audio_listing():
    if not AUDIO.exists():
        return None
    return sorted(p.name + ('/' if p.is_dir() else '') for p in AUDIO.iterdir())


def sentinels():
    """別場的錄音（假的檔）和錄音中的暫存資料夾"""
    AUDIO.mkdir(exist_ok=True)
    (AUDIO / 'recording').mkdir(exist_ok=True)
    (AUDIO / '990001.wav').write_bytes(b'RIFF-other-meeting-1' * 100)
    (AUDIO / '990002.m4a').write_bytes(b'other-meeting-2' * 100)


def sentinels_ok():
    return (AUDIO.is_dir() and (AUDIO / 'recording').is_dir()
            and (AUDIO / '990001.wav').is_file() and (AUDIO / '990002.m4a').is_file())


def import_and_wait(path, expect_error):
    """匯入一個封包；expect_error：等提示裡出現這段字（觸發器的訊息）。回傳 (新的會議 id 集合, errorMessage)"""
    before = meeting_ids()
    ctl('import', path)
    if expect_error:
        wait(lambda: expect_error in state().get('errorMessage', ''), 15, 0.5)
    else:
        wait(lambda: meeting_ids() - before, 15, 0.5)
    time.sleep(0.5)
    return meeting_ids() - before, state().get('errorMessage', '')


def make_package(src, dst, audio=None, times=None):
    """拿匯出的封包改：audio＝加一個錄音檔（manifest.audio 指到它）；times＝把 transcript.json 的時間換掉"""
    work = OUT / f'pkg-{dst.stem}'
    shutil.rmtree(work, ignore_errors=True)
    with zipfile.ZipFile(src) as z:
        z.extractall(work)
    if audio:
        (work / 'audio.wav').write_bytes(audio)
        m = json.loads((work / 'manifest.json').read_text())
        m['audio'] = 'audio.wav'
        (work / 'manifest.json').write_text(json.dumps(m))
    if times:
        t = json.loads((work / 'transcript.json').read_text())
        for seg, (start, end) in zip(t, times):
            seg['start'], seg['end'] = start, end
        (work / 'transcript.json').write_text(json.dumps(t))
    dst.unlink(missing_ok=True)
    with zipfile.ZipFile(dst, 'w') as z:
        for f in sorted(work.iterdir()):
            z.write(f, f.name)
    return dst


def trigger(message):
    write_db(f"""DROP TRIGGER IF EXISTS f17_fail;
        CREATE TRIGGER f17_fail BEFORE INSERT ON segments
        WHEN (SELECT source FROM meetings WHERE id = NEW.meeting_id) = 'package'
        BEGIN SELECT RAISE(ABORT, '{message}'); END;""")


def no_trigger():
    write_db('DROP TRIGGER IF EXISTS f17_fail;')


# ---------- 準備 ----------
pid = app_pid()
if not pid:
    sys.exit('找不到開著這個資料庫的 DEBUG 版')
ctl('maimport', 'guard', 'on')
srt = OUT / 'base.srt'
srt.write_text('1\n00:00:01,000 --> 00:00:03,000\nHello there.\n\n2\n00:00:04,000 --> 00:00:06,000\nSecond line.\n')
before = meeting_ids()
ctl('import', srt)
wait(lambda: meeting_ids() - before, 10)
base = max(meeting_ids() - before)
pkg = OUT / 'plain.shiyin'
ctl('export', 'package', 'shiyin', pkg, 1, 1, base)
wait(lambda: pkg.exists() and (OUT / 'plain.shiyin.progress.json').exists(), 15)
with_audio = make_package(pkg, OUT / 'with-audio.shiyin', audio=b'RIFF-imported-audio' * 200)
big_times = make_package(pkg, OUT / 'big-times.shiyin', times=[(1e300, 1e300), (-5, -1)])
say(f'準備：基準會議 {base}、封包 {pkg.name}（{zipfile.ZipFile(pkg).namelist()}）')


def case_a1(prefix=''):
    """沒帶錄音的封包匯入到一半失敗（F17.1）。回傳錄音資料夾還在不在"""
    sentinels()
    listing = audio_listing()
    trigger('F17 A1 plain')
    new, err = import_and_wait(pkg, 'F17 A1 plain')
    check(f'{prefix}前置／A1 沒帶錄音：匯入真的失敗', 'F17 A1 plain' in err, err[:120])
    ok = sentinels_ok()
    check(f'{prefix}A1 沒帶錄音的封包失敗後，錄音資料夾和別場的檔都還在', ok,
          f'前 {listing} → 後 {audio_listing()}')
    check(f'{prefix}A1 沒有留下半場會議', not new, f'多出 {sorted(new)}')
    no_trigger()
    return ok


# ---------- A1 ----------
case_a1()

sentinels()
trigger('F17 A1 audio')
new, err = import_and_wait(with_audio, 'F17 A1 audio')
check('前置／A1 帶錄音：匯入真的失敗', 'F17 A1 audio' in err, err[:120])
extra = [n for n in (audio_listing() or []) if n not in ('recording/', '990001.wav', '990002.m4a')]
check('A1 帶錄音的封包失敗後，只刪這次複製進來的錄音檔', sentinels_ok() and not extra and not new,
      f'audio/ = {audio_listing()}，多出的會議 {sorted(new)}')
no_trigger()

new, err = import_and_wait(with_audio, None)
files = [r[0] for r in query(f'SELECT audio_file FROM meetings WHERE id IN ({",".join(map(str, new)) or "0"})')]
check('A1 拿掉觸發器後同一個封包照常匯入、錄音在', len(new) == 1 and files and files[0] and (AUDIO / files[0]).is_file(),
      f'新會議 {sorted(new)}、錄音 {files}')

# ---------- A2 ----------
bad = OUT / 'bad-times.srt'
bad.write_text('1\n00:00:01,000 --> 00:00:03,000\nNormal line.\n\n'
               '2\ninf --> inf\nInf line.\n\n'
               '3\nnan:00:00,000 --> nan:00:01,000\nNaN line.\n\n'
               '4\n00:-01:00,000 --> 00:00:02,000\nNegative line.\n\n'
               '5\n99999999:00:00,000 --> 99999999:00:01,000\nHuge line.\n')
before = meeting_ids()
ctl('import', bad)
wait(lambda: meeting_ids() - before, 5)
time.sleep(1.5)
check('A2 匯入時間碼有 inf、nan、負數、太大的 srt：app 還在', alive(pid))
if alive(pid):
    new = meeting_ids() - before
    rows = query(f'SELECT start, "end", text FROM segments WHERE meeting_id IN ({",".join(map(str, new)) or "0"}) ORDER BY seq')
    texts = [r[2] for r in rows]
    check('A2 正常的句子照收、inf／nan／負的略過', texts == ['Normal line.', 'Huge line.'], f'{rows}')
    huge = [r for r in rows if r[2] == 'Huge line.']
    check('A2 太大的時間夾到 1e9', huge and huge[0][0] == 1e9 and huge[0][1] == 1e9, f'{huge}')

    new, err = import_and_wait(big_times, None)
    rows = query(f'SELECT start, "end" FROM segments WHERE meeting_id IN ({",".join(map(str, new)) or "0"}) ORDER BY seq')
    check('A2 封包的時間 1e300、-5 夾到 1e9、0', rows == [(1e9, 1e9), (0.0, 0.0)], f'{rows}')

    # 舊資料：直接把一句改成 1e300（模擬修正前、或別的路徑存進去的怪時間），匯出 srt
    write_db(f'UPDATE segments SET start = 1e300, "end" = 1e300 WHERE meeting_id = {base} AND seq = 1;')
    out = OUT / 'export.srt'
    out.unlink(missing_ok=True)
    ctl('exporttranscript', base, 'srt', out)
    wait(lambda: (OUT / 'export.srt.result.json').exists() or not alive(pid), 10)
    time.sleep(0.5)
    check('A2 資料庫裡有 1e300 的句子時匯出 srt：app 還在、檔案寫出來', alive(pid) and out.exists(),
          out.read_text()[:200].replace('\n', ' ') if out.exists() else '沒有檔案')

# ---------- 失效對照 ----------
# 不用會讓 app 當掉的案例當對照（當掉會在使用者的畫面上跳出系統的「意外結束」視窗）：A2 用封包和沒有 inf 的 srt
if args.control and alive(pid):
    say('--- 失效對照：maimport guard off（回到修正前），下面三條一定要 FAIL')
    ctl('maimport', 'guard', 'off')
    hit = 0
    if not case_a1('對照／'):
        hit += 1
    AUDIO.mkdir(exist_ok=True); (AUDIO / 'recording').mkdir(exist_ok=True)
    new, err = import_and_wait(big_times, None)
    rows = query(f'SELECT start, "end" FROM segments WHERE meeting_id IN ({",".join(map(str, new)) or "0"}) ORDER BY seq')
    if not check('對照／A2 封包的時間 1e300、-5 夾到 1e9、0', rows == [(1e9, 1e9), (0.0, 0.0)], f'{rows}'):
        hit += 1
    neg = OUT / 'control.srt'
    neg.write_text('1\n00:00:01,000 --> 00:00:03,000\nNormal line.\n\n'
                   '2\n00:-01:00,000 --> 00:00:02,000\nNegative line.\n\n'
                   '3\n99999999:00:00,000 --> 99999999:00:01,000\nHuge line.\n')
    before = meeting_ids()
    ctl('import', neg)
    wait(lambda: meeting_ids() - before, 5)
    time.sleep(1)
    new = meeting_ids() - before
    rows = query(f'SELECT start, "end", text FROM segments WHERE meeting_id IN ({",".join(map(str, new)) or "0"}) ORDER BY seq')
    ok = alive(pid) and [r[2] for r in rows] == ['Normal line.', 'Huge line.'] and all(r[0] <= 1e9 for r in rows)
    if not check('對照／A2 srt 負的略過、太大的夾住', ok, f'{rows}'):
        hit += 1
    ctl('maimport', 'guard', 'on')
    say(f'失效對照：逐條 {hit}/3')
    # 對照裡的 FAIL 是預期的：結果只看主案例和對照命中數
    results[:] = [r for r in results if not r[0].startswith('對照／')]
    check('失效對照：拿掉修正時 A1、A2 的斷言都 FAIL（3/3）', hit == 3, f'{hit}/3')
elif args.control:
    check('失效對照：app 在主案例後就不在了，跑不了', False)

failed = [n for n, ok, _ in results if not ok]
say(f'結果：{len(results) - len(failed)}/{len(results)} PASS' + (f'；FAIL：{failed}' if failed else ''))
(OUT / 'summary.json').write_text(json.dumps([{'name': n, 'pass': ok, 'detail': d} for n, ok, d in results], ensure_ascii=False, indent=2))
sys.exit(1 if failed else 0)
