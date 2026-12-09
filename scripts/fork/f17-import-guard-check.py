#!/usr/bin/env python3
"""匯入的防護（requirements F17、fork design §F17）與接點第二次整併的回歸（DF23）。check.sh #19。

對一個已經開著、用暫存 SHIYIN_HOME、測試 bundle id 的 DEBUG 版跑真的匯入流程（shiyinctl import／export／exporttranscript）。
每個斷言前都先核對前置（動作真的發生：匯入真的失敗、真的有新會議、匯出真的回報完成），前置的名稱用「前置／」開頭。

A1（F17.1）：
  - 在暫存資料庫加觸發器，讓 `.shiyin` 封包匯入寫逐字稿時失敗：沒帶錄音的封包 → audio/、audio/recording/、別場的檔都在、
    沒有半場會議；帶錄音的封包 → 只刪這次複製進來的檔；拿掉觸發器後照常匯入。
  - 目的檔已存在（下一個會議 id 的同名錄音本來就在）：匯入失敗、原檔內容不變、沒有半場會議。
A1 也驗監看準備失敗（maimport fault watchfail）：匯入失敗、沒有留下錄音、暫存、會議、證明。
A2（F17.2）：
  - srt、vtt 的時間碼有 inf、nan、負數、太大、溢位：app 不當掉；正常的照收，inf／nan／負的那幾句略過，太大和溢位的飽和到 1e9；
    倒退、零長度的 cue 照收不調整（政策見 design §F17.2）。
  - 封包逐字稿 1e300、-5 → 1e9、0；重點標記 1e300 照存（只保證顯示安全，§F17.2）；
  - 封包會議紀錄的文字時間（摘要、議題、待確認）是會讓 Int 溢位的大數字：匯入、重讀、選回這場都不當掉；
    `maimport seconds` 核對上游 TimeFormat.seconds：一般格式、範圍、全形冒號照舊，溢位與太大的飽和到 1e9；
  - 資料庫裡已經有異常的紀錄時間、1e300 的句子（直接寫進暫存資料庫，模擬舊資料）：選這場不當掉；匯出 srt 回報完成、內容是夾過的時間。
DF23 整併的回歸：`maimport topics 100/300/600`：F4 的議題篩選跟逐一問上游 `shownTopic` 的結果相同、topicBranches 對得上；
  花的時間是線性的（600 個不超過 100 個的 12 倍，也不超過 50 ms）。
失效對照（--control，排在最後）：`maimport guard off` 回到修正前，六條一定 FAIL（各自前置成立才算命中）：
  A1 沒帶錄音 → audio/ 被刪；A1 目的檔已存在（來源 513）→ 原檔被刪；A1 安裝後換檔 → 替代檔被刪；A2 封包時間沒夾；A2 srt 負數、太大沒擋沒夾；A2 文字時間不飽和。
  會讓 app 當掉的情況（inf 的 srt、溢位的文字時間、匯出 1e300）不拿來當對照：當掉會在使用者畫面上跳出系統的「意外結束」視窗，
  它們由主案例的「app 還在」守住。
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

MAX = 1e9
HUGE_TEXT = '9223372036854775807:00'   # 每一段都轉得成 Int，乘 60 就溢位
results = []   # (名稱, 通過, 說明)
LOG = open(OUT / 'f17.log', 'w')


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


def write_db(sql, a=()):
    con = sqlite3.connect(DB, timeout=10)
    try:
        if a:
            con.execute(sql, a); con.commit()
        else:
            con.executescript(sql)
    finally:
        con.close()


def app_pid():
    r = subprocess.run(['lsof', '-t', str(DB)], capture_output=True, text=True)
    pids = [p for p in r.stdout.split() if p.isdigit()]
    return int(pids[0]) if pids else None


def alive():
    try:
        os.kill(PID, 0)
        return True
    except OSError:
        return False


def read_json(path, timeout=10):
    """DEBUG 指令寫的 JSON：等它出現（完成回執）；等不到回 None"""
    path = Path(path)
    if not wait(lambda: path.exists() and path.stat().st_size > 0, timeout):
        return None
    time.sleep(0.2)
    return json.loads(path.read_text())


def state():
    path = OUT / 'state-raw.json'
    path.unlink(missing_ok=True)
    ctl('state', path)
    return read_json(path, 5) or {}


def error_message():
    return state().get('errorMessage', '')


def meeting_ids():
    return {r[0] for r in query('SELECT id FROM meetings')}


def next_meeting_id():
    seq = query("SELECT seq FROM sqlite_sequence WHERE name = 'meetings'")
    return max(seq[0][0] if seq else 0, max(meeting_ids() or {0})) + 1


def audio_listing():
    if not AUDIO.exists():
        return None
    return sorted(p.name + ('/' if p.is_dir() else '') for p in AUDIO.iterdir())


def sentinels():
    AUDIO.mkdir(exist_ok=True)
    (AUDIO / 'recording').mkdir(exist_ok=True)
    (AUDIO / '990001.wav').write_bytes(b'RIFF-other-meeting-1' * 100)
    (AUDIO / '990002.m4a').write_bytes(b'other-meeting-2' * 100)


def sentinels_ok():
    if not (AUDIO.is_dir() and (AUDIO / 'recording').is_dir()):
        return False
    a, b = AUDIO / '990001.wav', AUDIO / '990002.m4a'
    return (a.is_file() and a.read_bytes() == b'RIFF-other-meeting-1' * 100
            and b.is_file() and b.read_bytes() == b'other-meeting-2' * 100)


def import_package(path, expect_failure):
    """匯入一個封包：expect_failure 時等 errorMessage 變成新的一句（匯入真的失敗），否則等新的會議。回傳 (新會議, 錯誤, 前置成立)"""
    before_ids, before_err = meeting_ids(), error_message()
    ctl('import', path)
    if expect_failure:
        ok = wait(lambda: error_message() not in ('', before_err), 15, 0.5)
    else:
        ok = wait(lambda: meeting_ids() - before_ids, 15, 0.5)
    time.sleep(0.5)
    return meeting_ids() - before_ids, error_message(), ok


def import_transcript(path):
    """匯入字幕檔（同步）：回傳 (新會議, 前置成立)"""
    before = meeting_ids()
    ctl('import', path)
    ok = wait(lambda: meeting_ids() - before, 8)
    time.sleep(1)
    return meeting_ids() - before, ok


def in_ids(ids):
    return ','.join(map(str, ids)) or '0'


def segments_of(ids):
    return query(f'SELECT start, "end", text FROM segments WHERE meeting_id IN ({in_ids(ids)}) ORDER BY meeting_id, seq')


def make_package(src, dst, audio=None, times=None, meeting=None):
    """拿匯出的封包改：audio＝加一個錄音檔；times＝換 transcript.json 的時間；meeting＝合併進 meeting.json 的欄位"""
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
    if meeting:
        m = json.loads((work / 'meeting.json').read_text())
        m.update(meeting)
        (work / 'meeting.json').write_text(json.dumps(m))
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


def selected(meeting_id, timeout=8):
    """讀回 state：選取的會議和畫面上 detail 的會議都是這一場（fork 的 detailMeetingId）"""
    return wait(lambda: (lambda st: st.get('selection') == meeting_id and st.get('detailMeetingId') == meeting_id)(state()), timeout, 0.3)


def select_and_survive(meeting_id):
    """選這場（載入會議、算待確認的對應），再換到別場、選回來；每次都讀回選取和 detail 的會議 ID"""
    ctl('select', meeting_id)
    first = selected(meeting_id)
    ctl('select', BASE)
    other = selected(BASE)
    ctl('select', meeting_id)
    back = selected(meeting_id)
    say(f'  選取讀回：{meeting_id} {first}、{BASE} {other}、{meeting_id} {back}')
    return alive() and first and other and back


def text_seconds(text, tag):
    """maimport seconds 的回執：沒有檔或沒有 seconds 欄位回 'missing'（不會跟 nil 的 None 混在一起）"""
    out = OUT / f'seconds-{tag}.json'
    out.unlink(missing_ok=True)
    ctl('maimport', 'seconds', text, out)
    r = read_json(out, 5)
    return 'missing' if r is None or 'seconds' not in r or r.get('text') != text else r['seconds']


def temps():
    """匯入的暫存（.ma-import-tmp-）和清理時移開的檔（.ma-import-hold-）"""
    return sorted(p.name for p in AUDIO.glob('.ma-import-*')) if AUDIO.is_dir() else []


def proofs_released(tag):
    """F17.1：這次匯入結束後，安裝證明和開著的描述子都放掉了（maimport proofs 都是 0）"""
    def read():
        out = OUT / f'proofs-{tag}.json'
        out.unlink(missing_ok=True)
        ctl('maimport', 'proofs', out)
        return read_json(out, 5)
    last = {}
    def zero():
        nonlocal last
        last = read() or {}
        return last.get('proofs') == 0 and last.get('open') == 0
    return wait(zero, 8, 0.5), last


SUBSTITUTE = b'SUBSTITUTE-NOT-OURS'


def case_a1_swap(prefix=''):
    """安裝之後、清理之前目的路徑被換成別的檔（maimport fault swap），再讓匯入失敗：替代檔要還在。回傳 (前置成立, 替代檔還在)"""
    nid = next_meeting_id()
    dest = AUDIO / f'{nid}.wav'
    trigger(f'F17 A1 swap {prefix or "main"}')
    ctl('maimport', 'fault', 'swap')
    new, err, _ = import_package(with_audio, True)
    ctl('maimport', 'fault', 'off')
    no_trigger()
    swapped = sorted(AUDIO.glob('.ma-swapped-*'))
    pre = check(f'{prefix}前置／A1 安裝後換檔：匯入真的因觸發器失敗、安裝的檔真的被換走', f'F17 A1 swap {prefix or "main"}' in err and bool(swapped),
                f'{err[:80]}，換走的 {[p.name for p in swapped]}')
    ok = dest.is_file() and dest.read_bytes() == SUBSTITUTE
    check(f'{prefix}A1 安裝後換檔：清理比對不上、替代檔 {dest.name} 還在、內容不變', ok, f'{dest.name} 存在：{dest.exists()}')
    check(f'{prefix}A1 安裝後換檔：沒有留下 tmp／hold、沒有半場會議', not temps() and not new, f'{temps()} {sorted(new)}')
    for p in swapped:
        p.unlink()
    if dest.exists():
        dest.unlink()
    return pre, ok


# ---------- 準備 ----------
PID = app_pid()
if not PID:
    sys.exit('找不到開著這個資料庫的 DEBUG 版')
ctl('maimport', 'guard', 'on')
srt = OUT / 'base.srt'
srt.write_text('1\n00:00:01,000 --> 00:00:03,000\nHello there.\n\n2\n00:00:04,000 --> 00:00:06,000\nSecond line.\n')
new, ok = import_transcript(srt)
if not ok:
    sys.exit('準備：匯入基準的 srt 失敗')
BASE = max(new)
pkg = OUT / 'plain.shiyin'
ctl('export', 'package', 'shiyin', pkg, 1, 1, BASE)
receipt = read_json(OUT / 'plain.shiyin.progress.json', 15)
if not receipt or receipt.get('result') != 'ok':
    sys.exit(f'準備：匯出封包沒有完成：{receipt}')
with_audio = make_package(pkg, OUT / 'with-audio.shiyin', audio=b'RIFF-imported-audio' * 200)
big_times = make_package(pkg, OUT / 'big-times.shiyin', times=[(1e300, 1e300), (-5, -1)],
                         meeting={'bookmarks': [{'time': 1e300, 'label': 'far'}]})
notes_pkg = make_package(pkg, OUT / 'notes-times.shiyin', meeting={'notes': {
    'title': 'x', 'summary': [{'text': '摘要', 'time': HUGE_TEXT}], 'decisions': [{'text': '決議', 'time': '00:01:02'}],
    'topics': [{'title': '議題', 'start': HUGE_TEXT, 'points': [{'text': '重點', 'time': HUGE_TEXT}]}],
    'reviewItems': [{'time': HUGE_TEXT, 'question': '問題？'}]}})
say(f'準備：基準會議 {BASE}、封包 {pkg.name}（{zipfile.ZipFile(pkg).namelist()}）')


def case_a1_plain(prefix=''):
    """沒帶錄音的封包匯入到一半失敗。回傳 (前置成立, 錄音資料夾和別場的檔都在)"""
    sentinels()
    listing = audio_listing()
    trigger(f'F17 A1 plain {prefix or "main"}')
    new, err, _ = import_package(pkg, True)
    pre = check(f'{prefix}前置／A1 沒帶錄音：匯入真的因觸發器失敗', f'F17 A1 plain {prefix or "main"}' in err, err[:100])
    ok = sentinels_ok()
    check(f'{prefix}A1 沒帶錄音的封包失敗後，錄音資料夾和別場的檔都還在', ok, f'前 {listing} → 後 {audio_listing()}')
    check(f'{prefix}A1 沒帶錄音的封包失敗後，沒有半場會議', not new, f'多出 {sorted(new)}')
    no_trigger()
    return pre, ok


def case_a1_collision(prefix='', source='readable'):
    """下一個會議 id 的同名錄音本來就在：匯入失敗、原檔不變、沒有暫存檔。source：readable／unreadable（DEBUG 在複製前把來源
    改成 000，Foundation 回 513）／vanish（DEBUG 在複製前刪掉來源，260）。前置要求錯誤訊息正是這個來源狀態的那一種。
    回傳 (前置成立, 原檔還在而且內容不變)"""
    AUDIO.mkdir(exist_ok=True)
    nid = next_meeting_id()
    victim = AUDIO / f'{nid}.wav'
    content = f'OLD-RECORDING-{nid}-{source}'.encode() * 50
    victim.write_bytes(content)
    if source != 'readable':
        ctl('maimport', 'fault', source)
    new, err, failed = import_package(with_audio, True)
    ctl('maimport', 'fault', 'off')
    # readable：已存在（新寫法是安裝時 EEXIST、修正前是 516）；unreadable：沒有權限（513）；vanish：沒有此檔案（260）
    want = {'readable': '已存在', 'unreadable': '權限', 'vanish': '沒有此檔案'}[source]
    pre = check(f'{prefix}前置／A1 目的檔已存在（來源 {source}）：匯入真的失敗、錯誤是「{want}」、沒有新會議',
                failed and not new and want in err, f'錯誤 {err[:90]}，新會議 {sorted(new)}')
    ok = victim.is_file() and victim.read_bytes() == content
    left = temps()
    check(f'{prefix}A1 目的檔已存在（來源 {source}）時，原本的 {victim.name} 還在、內容不變', ok, f'{victim.name} 存在：{victim.exists()}')
    check(f'{prefix}A1 目的檔已存在（來源 {source}）：沒有留下暫存檔', not left, f'{left}')
    if victim.exists():
        victim.unlink()   # 讓之後的案例不再撞名
    return pre, ok


# ---------- A1 ----------
case_a1_plain()

sentinels()
trigger('F17 A1 audio')
new, err, _ = import_package(with_audio, True)
check('前置／A1 帶錄音：匯入真的因觸發器失敗', 'F17 A1 audio' in err, err[:100])
extra = [n for n in (audio_listing() or []) if n not in ('recording/', '990001.wav', '990002.m4a')]
check('A1 安裝之後才失敗（寫逐字稿）：只刪這次裝上的錄音檔、沒有暫存檔、沒有半場會議', sentinels_ok() and not extra and not new,
      f'audio/ = {audio_listing()}，多出的會議 {sorted(new)}')
no_trigger()

for source in ('readable', 'unreadable', 'vanish'):
    case_a1_collision(source=source)

case_a1_swap()

# 監看準備失敗（開解開封包的資料夾失敗，例如描述子用完）：要在安裝之前失敗，不能裝好之後才丟掉證明
nid = next_meeting_id()
ctl('maimport', 'fault', 'watchfail')
new, err, failed = import_package(with_audio, True)
ctl('maimport', 'fault', 'off')
check('前置／A1 監看準備失敗：匯入真的失敗、沒有新會議', failed and not new, f'錯誤 {err[:80]}')
released, counts = proofs_released('watchfail')
check('A1 監看準備失敗：目的檔沒有出現、沒有 tmp／hold、別場的檔在、證明和描述子都是 0',
      not (AUDIO / f'{nid}.wav').exists() and not temps() and sentinels_ok() and released,
      f'audio/ = {audio_listing()}，{counts}')

# 複製到一半失敗：暫存檔寫好之後、安裝之前丟出錯誤
nid = next_meeting_id()
ctl('maimport', 'fault', 'partial')
new, err, failed = import_package(with_audio, True)
ctl('maimport', 'fault', 'off')
check('前置／A1 複製到一半失敗：匯入真的失敗', failed and not new, f'錯誤 {err[:80]}')
check('A1 複製到一半失敗：暫存檔清掉、目的檔沒有出現、別場的檔在', not temps() and not (AUDIO / f'{nid}.wav').exists() and sentinels_ok(),
      f'audio/ = {audio_listing()}')

new, err, ok = import_package(with_audio, False)
files = [r[0] for r in query(f'SELECT audio_file FROM meetings WHERE id IN ({in_ids(new)})')]
check('A1 拿掉觸發器、沒有撞名時同一個封包照常匯入、錄音在',
      ok and len(new) == 1 and files and files[0] and (AUDIO / files[0]).read_bytes() == b'RIFF-imported-audio' * 200,
      f'新會議 {sorted(new)}、錄音 {files}')
released, counts = proofs_released('after-all')
check('A1 成功、失敗的匯入之後，安裝證明和描述子都放掉了（proofs 0、open 0）', released, f'{counts}')

# ---------- A2：字幕 ----------
CUES_BAD = ('2\ninf --> inf\nInf line.\n\n'
            '3\nnan:00:00{0}000 --> nan:00:01{0}000\nNaN line.\n\n'
            '4\n00:-01:00{0}000 --> 00:00:02{0}000\nNegative line.\n\n'
            '5\n99999999:00:00{0}000 --> 99999999:00:01{0}000\nHuge line.\n\n'
            '6\n1e308:1e308:00{0}000 --> 1e308:1e308:01{0}000\nOverflow line.\n\n'
            '7\n00:00:05{0}000 --> 00:00:04{0}000\nBackward line.\n\n'
            '8\n00:00:07{0}000 --> 00:00:07{0}000\nZero line.\n')
WANT = [(1.0, 3.0, 'Normal line.'), (MAX, MAX, 'Huge line.'), (MAX, MAX, 'Overflow line.'),
        (5.0, 4.0, 'Backward line.'), (7.0, 7.0, 'Zero line.')]
for ext, sep, head in (('srt', ',', ''), ('vtt', '.', 'WEBVTT\n\n')):
    bad = OUT / f'bad-times.{ext}'
    bad.write_text(head + f'1\n00:00:01{sep}000 --> 00:00:03{sep}000\nNormal line.\n\n' + CUES_BAD.format(sep))
    new, ok = import_transcript(bad)
    if not check(f'A2 匯入時間有 inf、nan、負數、太大、溢位的 {ext}：app 還在', alive()):
        break
    check(f'前置／A2 {ext}：有新會議', ok, f'{sorted(new)}')
    rows = segments_of(new)
    check(f'A2 {ext}：正常、倒退、零長度照收，inf／nan／負的略過，太大和溢位的飽和到 1e9', rows == WANT, f'{rows}')

# ---------- A2：封包、紀錄的文字時間、舊資料、匯出 ----------
if alive():
    new, err, ok = import_package(big_times, False)
    check('前置／A2 封包時間：有新會議', ok and len(new) == 1, f'{sorted(new)} {err[:60]}')
    rows = query(f'SELECT start, "end" FROM segments WHERE meeting_id IN ({in_ids(new)}) ORDER BY seq')
    check('A2 封包逐字稿的 1e300、-5 夾到 1e9、0', rows == [(MAX, MAX), (0.0, 0.0)], f'{rows}')
    marks = query(f'SELECT time FROM bookmarks WHERE meeting_id IN ({in_ids(new)})')
    check('A2 封包的重點標記 1e300 照存、選這場不當掉（只保證顯示安全，§F17.2）',
          marks == [(1e300,)] and bool(new) and select_and_survive(max(new)), f'{marks}')

    new, err, ok = import_package(notes_pkg, False)
    check('前置／A2 紀錄時間：封包匯入、有新會議', ok and len(new) == 1, f'{sorted(new)} {err[:60]}')
    stored = query(f'SELECT notes FROM meetings WHERE id IN ({in_ids(new)})')
    check('前置／A2 紀錄時間：溢位的時間字串真的存進去了', bool(stored) and HUGE_TEXT in (stored[0][0] or ''))
    check('A2 封包的紀錄時間會讓 Int 溢位：匯入、重讀、選回這場都不當掉', alive() and bool(new) and select_and_survive(max(new)))
    cases = {'01:02:03': 3723.0, '03:15–05:20': 195.0, '[12：34]': 754.0, HUGE_TEXT: MAX, '99999999:00:00': MAX, 'abc': None}
    got = {t: text_seconds(t, f'on-{i}') for i, t in enumerate(cases)}
    check('A2 TimeFormat.seconds：一般格式、範圍、全形冒號照舊，溢位與太大的飽和到 1e9、不是時間的照舊回 nil', got == cases, f'{got}')

    # 舊資料：直接把基準會議的紀錄改成溢位的時間、一句改成 1e300
    write_db('UPDATE meetings SET notes = ? WHERE id = ?',
             (json.dumps({'title': 'x', 'summary': [{'text': '舊', 'time': HUGE_TEXT}], 'reviewItems': [{'time': HUGE_TEXT, 'question': 'q'}]}), BASE))
    write_db(f'UPDATE segments SET start = 1e300, "end" = 1e300 WHERE meeting_id = {BASE} AND seq = 1;')
    check('A2 資料庫裡已經有溢位的紀錄時間：選這場不當掉', select_and_survive(BASE))
    out = OUT / 'export.srt'
    out.unlink(missing_ok=True)
    ctl('exporttranscript', BASE, 'srt', out)
    receipt = read_json(OUT / 'export.srt.result.json', 10)
    check('前置／A2 匯出 srt：回報完成', receipt is not None and receipt.get('result') == 'ok', f'{receipt}')
    text = out.read_text() if out.exists() else ''
    check('A2 資料庫裡有 1e300 的句子時匯出 srt：app 還在、第一句照原樣、1e300 那句是夾過的 1e9 秒',
          alive() and '00:00:01,000 --> 00:00:03,000' in text and '277777:46:40,000 --> 277777:46:40,000' in text,
          text[:200].replace('\n', ' '))

# ---------- DF23：F4 議題篩選 ----------
if alive():
    timing = {}
    for n in (100, 300, 600):
        out = OUT / f'topics-{n}.json'
        out.unlink(missing_ok=True)
        ctl('maimport', 'topics', n, out)
        r = read_json(out, 60)
        check(f'前置／DF23 {n} 個議題：回報完成', r is not None and 'equal' in r, f'{r}')
        if r and 'equal' in r:
            timing[n] = r['forkMs']
            check(f'DF23 {n} 個議題（含空標題、空重點）：F4 篩選跟上游 shownTopic 逐一相同、topicBranches 對得上',
                  r['equal'] and r['branchesEqual'] and r['shown'] == n // 2,
                  f'顯示 {r["shown"]}、fork {r["forkMs"]:.3f} ms、逐一問上游 {r["upstreamLoopMs"]:.1f} ms')
    if len(timing) == 3:
        check('DF23 F4 篩選是線性的：600 個不超過 100 個的 12 倍、不超過 50 ms',
              timing[600] <= max(timing[100] * 12, 1.0) and timing[600] < 50, f'{timing}')

# ---------- DF23 第三次整併：F2 標記改了之後畫面上的 detail 跟著換 ----------
if alive():
    ctl('select', BASE)
    check('前置／DF23 標記：選取讀回基準會議', selected(BASE))
    ctl('tagspeaker', 'add', BASE, 1, 3, 'F17甲')
    db_tags = lambda: [r[0] for r in query('SELECT name FROM speaker_tags WHERE meeting_id = ? ORDER BY start', (BASE,))]
    ok = wait(lambda: state().get('speakerTags') == db_tags() == ['F17甲'], 8, 0.3)
    check('DF23 tagspeaker add 之後，畫面上 detail 的標記跟資料庫一樣', ok, f'畫面 {state().get("speakerTags")}、資料庫 {db_tags()}')
    tid = query('SELECT id FROM speaker_tags WHERE meeting_id = ? AND name = ?', (BASE, 'F17甲'))
    if tid:
        ctl('tagspeaker', 'delete', tid[0][0])
        ok = wait(lambda: state().get('speakerTags') == db_tags() == [], 8, 0.3)
        check('DF23 tagspeaker delete 之後，畫面上 detail 的標記跟資料庫一樣（空的）', ok, f'畫面 {state().get("speakerTags")}、資料庫 {db_tags()}')

# ---------- 失效對照 ----------
hits, total = 0, 0


def hit(pre, ok):
    global hits, total
    total += 1
    if pre and not ok:
        hits += 1


if args.control and alive():
    say('--- 失效對照：maimport guard off（回到修正前），下面六條一定要 FAIL（前置成立才算命中）')
    # 先拿掉主案例留下的溢位紀錄時間：guard off 時重讀到它們就是修正前的當掉（由主案例守住），不是這裡要的對照
    ctl('select', BASE); time.sleep(0.5)
    write_db("UPDATE meetings SET notes = NULL WHERE notes LIKE ?", (f'%{HUGE_TEXT}%',))
    left = query("SELECT count(*) FROM meetings WHERE notes LIKE ?", (f'%{HUGE_TEXT}%',))[0][0]
    check('前置／失效對照：主案例的溢位紀錄時間已清掉', left == 0, f'剩 {left} 場')
    ctl('select', BASE); time.sleep(1)
    ctl('maimport', 'guard', 'off')
    hit(*case_a1_plain('對照／'))
    AUDIO.mkdir(exist_ok=True); (AUDIO / 'recording').mkdir(exist_ok=True)
    hit(*case_a1_collision('對照／', 'unreadable'))
    hit(*case_a1_swap('對照／'))

    new, err, ok = import_package(big_times, False)
    pre = check('對照／前置／A2 封包時間：有新會議', ok and len(new) == 1, f'{sorted(new)}')
    rows = query(f'SELECT start, "end" FROM segments WHERE meeting_id IN ({in_ids(new)}) ORDER BY seq')
    hit(pre, check('對照／A2 封包逐字稿的 1e300、-5 夾到 1e9、0', rows == [(MAX, MAX), (0.0, 0.0)], f'{rows}'))

    neg = OUT / 'control.srt'
    neg.write_text('1\n00:00:01,000 --> 00:00:03,000\nNormal line.\n\n'
                   '2\n00:-01:00,000 --> 00:00:02,000\nNegative line.\n\n'
                   '3\n99999999:00:00,000 --> 99999999:00:01,000\nHuge line.\n')
    new, ok = import_transcript(neg)
    pre = check('對照／前置／A2 srt：有新會議、app 還在', ok and alive(), f'{sorted(new)}')
    rows = segments_of(new)
    hit(pre, check('對照／A2 srt 負的略過、太大的夾住', rows == [(1.0, 3.0, 'Normal line.'), (MAX, MAX, 'Huge line.')], f'{rows}'))

    v = text_seconds('99999999:00:00', 'off')
    pre = check('對照／前置／A2 文字時間：回執有 seconds 欄位、正好是修正前的值 359999996400', v == 359999996400, f'{v}')
    hit(pre, check('對照／A2 文字時間太大的飽和到 1e9', v == MAX, f'{v}'))

    ctl('maimport', 'guard', 'on')
    say(f'失效對照：逐條 {hits}/{total}')
    # 對照裡的 FAIL 是預期的：結果只看主案例和對照命中數（前置沒成立的不算命中，命中數就不夠）
    results[:] = [r for r in results if not r[0].startswith('對照／')]
    check(f'失效對照：拿掉修正時 A1、A2 的斷言都 FAIL（{hits}/{total}）', total == 6 and hits == 6, f'{hits}/{total}')
elif args.control:
    check('失效對照：app 在主案例後就不在了，跑不了', False)

check('最後 app 還在', alive())
failed = [n for n, ok, _ in results if not ok]
say(f'結果：{len(results) - len(failed)}/{len(results)} PASS' + (f'；FAIL：{failed}' if failed else ''))
(OUT / 'summary.json').write_text(json.dumps([{'name': n, 'pass': ok, 'detail': d} for n, ok, d in results], ensure_ascii=False, indent=2))
sys.exit(1 if failed else 0)
