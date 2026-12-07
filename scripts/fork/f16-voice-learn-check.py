#!/usr/bin/env python3
"""F16 聲紋學習照使用者的選擇的自動化驗證（fork design §F16.9，check.sh 第 17 項）。

對一個已經開著、用暫存 SHIYIN_HOME、測試 bundle id 的 DEBUG 版跑。跑的是真的 Swift 流程（shiyinctl、mavoice、malearn），
每一步之後直接讀暫存資料庫，逐筆核對旗標、人物、聲紋 id、來源紀錄。不用使用者的資料。
用法：python3 scripts/fork/f16-voice-learn-check.py <SHIYIN_HOME> <shiyinctl> --out <資料夾> [--fixtures …] [--phase …]
exit 0 通過、1 不符
"""
import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument('home', type=Path)
ap.add_argument('ctl', type=Path)
ap.add_argument('--out', type=Path, required=True)
ap.add_argument('--fixtures', type=Path, default=ROOT / 'shared/golden/fixtures.json')
ap.add_argument('--phase', choices=('all', 'restart-seed', 'restart-check', 'restart2-seed', 'restart2-check', 'restart2-control',
                                    'r81-seed', 'r81-downgrade', 'r81-check', 'mcp'), default='all')
ap.add_argument('--exe', type=Path, help='mcp：測試 bundle id 的 DEBUG 版執行檔（Shiyin --mcp）')
ap.add_argument('--scratch-path', type=Path, default=Path.home() / 'Library/Caches/ShiyinBuild', help='r81-downgrade 編 migration 工具用的建置暫存')
args = ap.parse_args()
HOME, CTL, OUT = args.home.resolve(), args.ctl, args.out.resolve()
if HOME == (Path.home() / 'Library/Application Support/Shiyin').resolve():
    sys.exit('不能對正式的資料夾跑')
DB = HOME / 'shiyin.sqlite'
OUT.mkdir(parents=True, exist_ok=True)
results = []
DIM = 256


def check(name, ok, detail=''):
    results.append({'check': name, 'ok': bool(ok), 'detail': detail})
    print(('PASS ' if ok else 'FAIL ') + name + (f'：{detail}' if detail else ''), flush=True)
    return ok


def ctl(*a):
    subprocess.run([str(CTL), *map(str, a)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def settle(t=0.8):
    time.sleep(t)


def q(sql, params=()):
    con = sqlite3.connect(f'file:{DB}?mode=ro', uri=True, timeout=10)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


def unit(k):
    v = [0.0] * DIM
    v[k] = 1.0
    return v


def setvoice(meeting, idx, vector, seconds=30):
    path = OUT / f'vec-{meeting}-{idx}.json'
    path.write_text(json.dumps(vector))
    ctl('mavoice', 'setvoice', meeting, idx, seconds, path)
    settle()


def row(m, idx):
    r = q('SELECT name, name_source, person_id, learn_voice, suggested_name FROM speakers WHERE meeting_id = ? AND idx = ?', (m, idx))
    return r[0] if r else None


def prints(m, idx):
    return [r[0] for r in q('SELECT id FROM voiceprints WHERE meeting_id = ? AND speaker_idx = ? ORDER BY id', (m, idx))]


def source_of(vid):
    r = q('SELECT source FROM ma_voiceprint_source WHERE voiceprint_id = ?', (vid,))
    return r[0][0] if r else None


def max_print_id():
    return q('SELECT coalesce(max(id), 0) FROM voiceprints')[0][0]


def invariant(label):
    bad = q('''SELECT s.meeting_id, s.idx FROM speakers s JOIN voiceprints v ON v.meeting_id = s.meeting_id AND v.speaker_idx = s.idx
               WHERE s.learn_voice = 0''')
    check(f'不變量（{label}）：不學的說話者那場沒有聲紋', not bad, str(bad))


# ---------- 案例 ----------

def reset(M, n):
    """這場的說話者 1..n 給正交的聲音、預設名稱；旗標 1；清掉這場的聲紋、復原（setvoice 也清人物連結和建議）"""
    for i in range(1, n + 1):
        setvoice(M, i, unit((M * 10 + i) % DIM))
    ctl('malearn', 'resetflags', M)
    settle()


def win(M, idx, name, learn):
    ctl('malearn', 'open', M, idx)
    ctl('malearn', 'submit', M, idx, name, learn)
    # 等送出的結果真的寫進資料庫（第一個案例剛開 app 時固定等待不夠）；被防呆擋下時不會相符，等到上限
    wait_until(lambda: (r := row(M, idx)) is not None and r[0] == name and r[3] == int(learn), timeout=3)
    settle(0.3)


def person(name):
    r = q('SELECT id FROM people WHERE name = ? COLLATE NOCASE', (name,))
    return r[0][0] if r else None


def last_job(M, kind):
    r = q("SELECT coalesce(max(id), 0) FROM jobs WHERE meeting_id = ? AND kind = ?", (M, kind))
    return r[0][0]


def wait_job(M, kind, after, timeout=90):
    """等 id 大於 after 的那一筆工作做完（不拿到上一次的）"""
    end = time.time() + timeout
    while time.time() < end:
        r = q("SELECT status FROM jobs WHERE meeting_id = ? AND kind = ? AND id > ? ORDER BY id DESC LIMIT 1", (M, kind, after))
        if r and r[0][0] in ('done', 'failed', 'cancelled'):
            return r[0][0]
        time.sleep(0.5)
    return None


def case_rename(M):
    reset(M, 3)
    win(M, 1, 'Amy', 0)
    check('改名視窗取消勾選：旗標 0、沒有樣本', row(M, 1)[3] == 0 and not prints(M, 1), str(row(M, 1)))
    ctl('mavoice', 'rename', M, 1, 'Amy'); settle()
    check('名字選單（沒有勾選框）沿用 0：不學', row(M, 1)[3] == 0 and not prints(M, 1))
    win(M, 1, 'Amy', 1)
    p = prints(M, 1)
    check('改名視窗明確勾上：旗標 1、新樣本、來源 manual', row(M, 1)[3] == 1 and len(p) == 1 and source_of(p[0]) == 'manual', str(p))
    ctl('malearn', 'open', M, 1)
    ctl('meetingvoice', row(M, 1)[2], M, 'off'); settle()
    before = max_print_id()
    ctl('malearn', 'submit', M, 1, 'Amy', 1); settle()
    check('視窗打開後資料庫改成 0、勾選沒動（keepShown）：仍是 0、沒有新 id', row(M, 1)[3] == 0 and max_print_id() == before, str(row(M, 1)))
    before = max_print_id()
    ctl('malearn', 'review', M, 1, 'Amy'); settle()
    check('待確認回答「不是，是某某」（R130.3）：原本 0 → 名字照套、仍 0、沒有新 id（DF22）',
          row(M, 1)[0] == 'Amy' and row(M, 1)[3] == 0 and max_print_id() == before and not prints(M, 1), str(row(M, 1)))
    win(M, 1, 'Amy', 1)
    p = prints(M, 1)
    check('之後改名視窗明確勾上：旗標 1、學（DF22 唯一打開的路）', row(M, 1)[3] == 1 and len(p) == 1 and source_of(p[0]) == 'manual', str(p))
    invariant('改名')


def case_guard(M):
    """防呆：說話者 2 的聲音跟 Amy 一樣、取名 Ben（Ben 有別的聲音）→ 擋下"""
    reset(M, 3)
    win(M, 1, 'Amy', 1)
    setvoice(M, 3, unit(200)); win(M, 3, 'Ben', 1)
    setvoice(M, 2, unit((M * 10 + 1) % DIM))   # 跟 Amy 同一個聲音
    # 先用「只改名」把說話者 2 取名 Tmp（旗標 0）；再打開視窗，原本沒勾、沒動，改成 Ben 被擋 → 仍要存 → 沿用 0
    win(M, 2, 'Tmp', 0)
    ctl('mavoice', 'choose', 'nameonly'); settle()
    check('防呆：只改名 → 旗標 0', row(M, 2)[0] == 'Tmp' and row(M, 2)[3] == 0, str(row(M, 2)))
    ctl('malearn', 'open', M, 2); ctl('malearn', 'submit', M, 2, 'Ben', 0); settle()
    held = q('SELECT name FROM speakers WHERE meeting_id = ? AND idx = 2', (M,))[0][0]
    before = max_print_id()
    ctl('mavoice', 'choose', 'keep'); settle()
    check('防呆：視窗原本沒勾、沒動，仍要存 → 沿用 0、沒有新 id', row(M, 2)[0] == 'Ben' and row(M, 2)[3] == 0 and max_print_id() == before,
          f'擋下時名字 {held}，之後 {row(M, 2)}')
    # 名字選單（沒有勾選框）被擋 → 仍要存：原本 0 只改名、照 0（DF22）；原本 1 照 F15.8 存、記「提醒過」
    ctl('mavoice', 'rename', M, 2, '說話者 2'); settle()
    before = max_print_id()
    ctl('mavoice', 'rename', M, 2, 'Ben'); settle()
    ctl('mavoice', 'choose', 'keep'); settle()
    check('防呆：名字選單被擋、仍要存、原本 0 → 名字照改、仍 0、沒有新 id（DF22）', row(M, 2)[0] == 'Ben' and row(M, 2)[3] == 0
          and max_print_id() == before and not prints(M, 2), str(row(M, 2)))
    ctl('malearn', 'resetflags', M); settle()
    win(M, 1, 'Amy', 1)
    ctl('mavoice', 'rename', M, 2, '說話者 2'); settle()
    ctl('mavoice', 'rename', M, 2, 'Ben'); settle()
    ctl('mavoice', 'choose', 'keep'); settle()
    p = prints(M, 2)
    check('防呆：名字選單被擋、仍要存、原本 1 → 學（記「提醒過」）', row(M, 2)[3] == 1 and len(p) == 1 and
          q('SELECT warned FROM ma_voiceprint_source WHERE voiceprint_id = ?', (p[0],))[0][0] == 1 if p else False, str(row(M, 2)))
    invariant('防呆')


def case_merge(M):
    for a, b, expect in ((1, 1, 1), (0, 1, 0), (1, 0, 0), (0, 0, 0)):
        reset(M, 3)
        win(M, 1, 'Amy', a)
        win(M, 2, 'Bob', b)
        ctl('mergespeaker', M, 2, 1); settle(1.2)
        r = row(M, 1)
        p = prints(M, 1)
        ok = r[3] == expect and bool(p) == bool(expect) and (not p or source_of(p[0]) == 'merge')
        check(f'合併：目標 {a}、來源 {b} → {expect}', ok, f'{r} {p}')
        ctl('undospeaker', M); settle(1.2)   # 復原：說話者 2 回來（下一組、之後的案例要用）
        check(f'合併後復原：說話者 2 回來（目標 {a}、來源 {b}）', row(M, 2) is not None and row(M, 1)[3] == a and row(M, 2)[3] == b,
              f'{row(M, 1)} {row(M, 2)}')
    invariant('合併')


def case_undo(M):
    reset(M, 3)
    win(M, 1, 'Amy', 1)
    win(M, 2, 'Bob', 1)
    ctl('mavoice', 'suggest', M, 3, 'Cid', '00:01', '依內容猜'); settle()
    ctl('mergespeaker', M, 2, 1); settle(1.2)
    mixed = prints(M, 1)
    ctl('meetingvoice', row(M, 1)[2], M, 'off'); settle()
    ctl('undospeaker', M); settle(1.2)
    check('合併後停用混合聲音 → 復原：兩位都不學、混合樣本拿掉', row(M, 1)[3] == 0 and row(M, 2)[3] == 0 and not prints(M, 1) and mixed,
          f'{row(M, 1)} {row(M, 2)} mixed={mixed}')
    check('復原：沒參與的第 3 位建議回來', row(M, 3)[4] == 'Cid', str(row(M, 3)))
    # 來源不學造成的 AND=0 → 復原 → 目標回到 1
    reset(M, 3)
    win(M, 1, 'Amy', 1)
    win(M, 2, 'Bob', 0)
    ctl('mergespeaker', M, 2, 1); settle(1.2)
    and0 = row(M, 1)[3]
    ctl('undospeaker', M); settle(1.2)
    check('來源不學造成的 AND=0 → 復原：目標回到 1、來源仍 0', and0 == 0 and row(M, 1)[3] == 1 and row(M, 2)[3] == 0, f'{row(M, 1)} {row(M, 2)}')
    invariant('復原')


UNDO_TAIL = '這場合併時刪掉的聲音樣本不會回來。'


def notice_now(tag):
    """app 目前的提示（state 的 noticeMessage；畫面上 3 秒後消失，讀之前不要等太久）"""
    path = OUT / f'notice-{tag}.json'
    if path.exists():
        path.unlink()
    ctl('state', path)
    wait_until(lambda: path.exists(), timeout=5)
    return json.loads(path.read_text()).get('noticeMessage', '') if path.exists() else ''


def merge_undo_notice(M, frm, into, tag, label, expect_tail=True):
    """合併 frm → into、復原，先確認資料庫真的合併過、真的復原了，再讀提示。回傳讀到的提示（前置不成立時 None）。
    前置的名稱用「前置／」開頭：不能用 label 開頭，否則失效對照（AllOf 用開頭比對）會把前置失敗算成命中"""
    ctl('mergespeaker', M, frm, into)
    merged = wait_until(lambda: row(M, frm) is None and q('SELECT merge_from FROM ma_speaker_undo_extra WHERE meeting_id = ?', (M,)) == [(frm,)],
                        timeout=5)
    if not check(f'前置／{label}：合併寫進資料庫（來源不見、附表 merge_from = {frm}）', merged,
                 f'{row(M, frm)} {q("SELECT merge_from FROM ma_speaker_undo_extra WHERE meeting_id = ?", (M,))}'):
        return None
    ctl('undospeaker', M)
    undone = wait_until(lambda: row(M, frm) is not None and not q('SELECT 1 FROM speaker_undo WHERE meeting_id = ?', (M,)), timeout=5)
    if not check(f'前置／{label}：復原寫進資料庫（來源回來、speaker_undo 刪掉）', undone, f'{row(M, frm)}'):
        return None
    settle(0.6)
    return notice_now(tag)


def case_undo_notice(M):
    """復原的提示（requirements F16.4、design §F16.4「復原的提示」、§F16.9 第 18 項，S9FIX、FIX-S9）：
    復原合併 → 多一句「這場合併時刪掉的聲音樣本不會回來。」（全域開、關都一樣）；復原「這句是誰說的」→ 照上游本次的短句、沒有這句。
    斷言提示前先確認資料庫的合併、復原真的發生（等不到直接 FAIL）"""
    for glob, label in (('on', '復原的提示（合併）'), ('off', '復原的提示（合併、全域關）')):
        reset(M, 3)
        win(M, 1, 'Amy', 1)
        win(M, 2, 'Bob', 1)
        ctl('malearn', 'global', glob); settle(0.3)
        n = merge_undo_notice(M, 2, 1, glob, label)
        if n is not None:
            check(f'{label}：「已復原：把「Bob」合併到「Amy」。{UNDO_TAIL}」', n == f'已復原：把「Bob」合併到「Amy」。{UNDO_TAIL}', n)
        ctl('malearn', 'global', 'on'); settle(0.3)
    reset(M, 3)
    seg = q("SELECT id FROM segments WHERE meeting_id = ? AND kind = 'final' AND speaker IS NOT NULL ORDER BY seq DESC LIMIT 1", (M,))
    if not check('前置／復原的提示（這句是誰說的）：有句子', seg, str(seg)):
        return
    before = q('SELECT speaker FROM segments WHERE id = ?', (seg[0][0],))[0][0]
    ctl('reassign', M, 'new', seg[0][0])
    moved = wait_until(lambda: q("SELECT 1 FROM speaker_undo WHERE meeting_id = ? AND label = '把一句改成「新的說話者」說的'", (M,))
                       and q('SELECT speaker FROM segments WHERE id = ?', (seg[0][0],))[0][0] != before, timeout=5)
    if not check('前置／復原的提示（這句是誰說的）：改句子寫進資料庫（說明、句子的說話者換了）', moved):
        return
    ctl('undospeaker', M)
    undone = wait_until(lambda: not q('SELECT 1 FROM speaker_undo WHERE meeting_id = ?', (M,))
                        and q('SELECT speaker FROM segments WHERE id = ?', (seg[0][0],))[0][0] == before, timeout=5)
    if not check('前置／復原的提示（這句是誰說的）：復原寫進資料庫（句子回到原本的說話者）', undone):
        return
    settle(0.6)
    n = notice_now('reassign')
    check('復原的提示（這句是誰說的）：照上游本次的短句「已復原：把一句改成「新的說話者」說的」', n == '已復原：把一句改成「新的說話者」說的', n)


def undo_notice_trial(M):
    """失效對照：DEBUG 不換提示（malearn undonotice off），合併復原的提示斷言一定要 FAIL"""
    _ctl_real('malearn', 'undonotice', 'off'); settle(0.3)
    try:
        case_undo_notice(M)
    finally:
        _ctl_real('malearn', 'undonotice', 'on'); settle(0.3)


undo_notice_trial.entry = 'undonotice'
undo_notice_trial.of = 'case_undo_notice'   # F16_CASES 選這個案例時一起跑


def case_people_and_delete(M):
    reset(M, 3)
    win(M, 1, 'Amy', 1)
    pid = row(M, 1)[2]
    ctl('malearn', 'global', 'off'); settle()
    ids_before = prints(M, 1)
    ctl('meetingvoice', pid, M, 'on'); settle()
    check('全域關的人物頁 on：旗標、原本的樣本 id 都不變', row(M, 1)[3] == 1 and prints(M, 1) == ids_before, f'{row(M, 1)} {prints(M, 1)}')
    ctl('malearn', 'global', 'on'); settle()
    ctl('meetingvoice', pid, M, 'off'); settle()
    ctl('meetingvoice', pid, M, 'on'); settle()
    p = prints(M, 1)
    check('人物頁 on：舊樣本換成新 id、來源 people', p and p != ids_before and source_of(p[0]) == 'people', f'{ids_before} → {p}')
    path = OUT / 'deletestop.json'
    path.unlink(missing_ok=True)
    ctl('malearn', 'deletestop', p[0], path); settle()
    res = json.loads(path.read_text()) if path.exists() else {}
    check('刪除並不再學：同一位 → 記成不學', res.get('stopped') is True and row(M, 1)[3] == 0 and not prints(M, 1), f'{res} {row(M, 1)}')
    invariant('人物頁')


def case_global_off_rename(M):
    reset(M, 3)
    win(M, 1, 'Amy', 1)
    ctl('malearn', 'global', 'off'); settle()
    ctl('mavoice', 'rename', M, 1, 'amy'); settle()
    check('全域關閉：只差大小寫不清', prints(M, 1) and row(M, 1)[2] is not None)
    ctl('mavoice', 'rename', M, 1, 'Zed'); settle()
    check('全域關閉：改成別人 → 清這場這位的樣本和連結，不建 Zed', not prints(M, 1) and row(M, 1)[2] is None and person('Zed') is None, str(row(M, 1)))
    ctl('malearn', 'global', 'on'); settle()


def case_rediarize(M):
    reset(M, 3)
    win(M, 1, 'Amy', 0)
    win(M, 2, 'Bob', 1)
    segs = q("SELECT id, start, \"end\", speaker FROM segments WHERE meeting_id = ? AND kind = 'final' ORDER BY seq", (M,))
    # 合成分群：舊說話者 1、2 對調成 2、1（同一段時間），聲音不變
    turns = [[{1: 2, 2: 1}.get(s[3], s[3] or 1), s[1], s[2]] for s in segs]
    vectors = {str({1: 2, 2: 1}.get(i, i)): unit((M * 10 + i) % DIM) for i in (1, 2, 3)}
    spec = OUT / f'rediarize-{M}.json'
    spec.write_text(json.dumps({'turns': turns, 'vectors': vectors, 'seconds': {k: 30 for k in vectors}}))
    for phase in ('on', 'off'):
        before = max_print_id()
        if phase == 'off':
            ctl('malearn', 'global', 'off'); settle()
        prev = last_job(M, 'rediarize')
        ctl('malearn', 'rediarize', M, spec); settle(1)
        status = wait_job(M, 'rediarize', prev)
        names = {r[0]: r for r in q('SELECT name, idx, learn_voice FROM speakers WHERE meeting_id = ?', (M,))}
        amy, bob = names.get('Amy'), names.get('Bob')
        check(f'重新辨識（全域 {phase}）：工作完成、Amy 照舊不學、Bob 沿用', status == 'done' and amy and amy[2] == 0 and bob is not None,
              f'{status} {names}')
        if phase == 'off':
            new = q('SELECT v.id, v.speaker_idx, p.name, s.source FROM voiceprints v JOIN people p ON p.id = v.person_id '
                    'LEFT JOIN ma_voiceprint_source s ON s.voiceprint_id = v.id WHERE v.id > ?', (before,))
            check('重新辨識（全域關）：沒有新的聲紋 id', not new, str(new))
            ctl('malearn', 'global', 'on'); settle()
    invariant('重新辨識')


def retranscribe(M, spec):
    path = OUT / f'retranscribe-{M}-{time.time_ns()}.json'
    path.write_text(json.dumps(spec))
    ctl('mavoice', 'retranscribe', M, path)
    settle(1.5)


def case_retranscribe_declined(M):
    """重新轉錄後聲音對不上的舊名字：來自不學的說話者 → 建議記 declined；套用只接受名字、不學"""
    reset(M, 3)
    win(M, 1, 'Amy', 0)
    retranscribe(M, {'vectors': {'1': unit(250), '2': unit((M * 10 + 2) % DIM), '3': unit((M * 10 + 3) % DIM)}})
    sug = q('SELECT speaker_idx, name, declined, sid FROM ma_retranscribe_suggestion WHERE meeting_id = ?', (M,))
    check('重新轉錄：不學的舊名字存成建議、declined=1、有 sid', any(r[1] == 'Amy' and r[2] == 1 and r[3] for r in sug), str(sug))
    target = next((r[0] for r in sug if r[1] == 'Amy'), None)
    if target is None:
        return
    before = max_print_id()
    ctl('mavoice', 'apply', M, target)
    done = applied(M, target, 'Amy')
    r = row(M, target)
    check('套用宣告不學的建議：改名做完、名字照套、旗標 0、沒有新 id', done and r[0] == 'Amy' and r[3] == 0 and max_print_id() == before, str(r))
    invariant('重新轉錄的建議')


def case_tag_rebuild(M):
    """F2 標記的名字：人物頁不要用這場後重新轉錄、標記對到新編號 → 仍不學（候選 4、N1）"""
    reset(M, 3)
    seg = q("SELECT start, \"end\" FROM segments WHERE meeting_id = ? AND kind = 'final' AND speaker = 2 ORDER BY seq LIMIT 1", (M,))
    if not check('有說話者 2 的句子可以標記', bool(seg)):
        return
    ctl('tagspeaker', 'add', M, seg[0][0], seg[0][1], 'Tagged'); settle()
    ctl('applytags', M); settle(1.5)
    r = row(M, 2)
    check('套用標記：說話者 2 是 Tagged（tag）', r[0] == 'Tagged' and r[1] == 'tag', str(r))
    pid = r[2] or person('Tagged')
    if pid:
        ctl('meetingvoice', pid, M, 'off'); settle()
    check('人物頁不要用這場：0', row(M, 2)[3] == 0)
    v1, v2 = unit((M * 10 + 1) % DIM), unit((M * 10 + 2) % DIM)
    retranscribe(M, {'map': {'1': 2, '2': 1}, 'vectors': {'1': v2, '2': v1}})
    tagged = q("SELECT idx, learn_voice FROM speakers WHERE meeting_id = ? AND name = 'Tagged'", (M,))
    check('重新轉錄、標記對到新編號：仍不學、那一位沒有聲紋', tagged and all(t[1] == 0 and not prints(M, t[0]) for t in tagged), str(tagged))
    invariant('標記重建')


def wait_until(cond, timeout=10, step=0.25):
    """限時輪詢：等資料庫裡看得到這次操作的結果（不只等指令送出）"""
    end = time.time() + timeout
    while time.time() < end:
        try:
            if cond():
                return True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(step)
    return False


def write_db(sql, params=()):
    """只寫暫存 SHIYIN_HOME 的測試資料庫：模擬「同時」發生的外部變化"""
    con = sqlite3.connect(DB, timeout=10)
    try:
        con.execute(sql, params)
        con.commit()
    finally:
        con.close()


















def mix(k1, k2, a=0.95):
    """跟 k1 的相似度是 a（明確低於完全相同的 1.0，又高於防呆的 0.88）"""
    v = [0.0] * DIM
    v[k1] = a
    v[k2] = (1 - a * a) ** 0.5
    return v


def vstate():
    path = OUT / f'state-{time.time_ns()}.json'
    ctl('mavoice', 'state', path)
    wait_until(path.exists, timeout=5)
    return json.loads(path.read_text()) if path.exists() else {}


def shown(st, idx):
    return next((s for s in st.get('speakers', []) if s['idx'] == idx), {})


def applied(M, idx, name, timeout=10):
    """改名和學習都做完：名字換了、建議欄清掉（上游在學習之後才清建議欄，AppModel.renameSpeaker）"""
    return wait_until(lambda: (r := row(M, idx)) is not None and r[0] == name and r[4] is None, timeout=timeout)


def sources():
    return q('SELECT voiceprint_id, source FROM ma_voiceprint_source ORDER BY voiceprint_id')


def suggestion_of(M, idx):
    r = q('SELECT name, sid, declined, speaker_hash FROM ma_retranscribe_suggestion WHERE meeting_id = ? AND speaker_idx = ?', (M, idx))
    return r[0] if r else None


def write_db_count(sql, params=()):
    con = sqlite3.connect(DB, timeout=10)
    try:
        n = con.execute(sql, params).rowcount
        con.commit()
        return n
    finally:
        con.close()


def snapshot_full(M):
    return (q('SELECT op_id, kind, fingerprint, tag_learn_json, job_id, job_started FROM ma_voice_rebuild WHERE meeting_id = ?', (M,)),
            q('SELECT op_id, fingerprint, payload FROM ma_retranscribe_pending WHERE meeting_id = ?', (M,)),
            q('SELECT idx, name, name_source, learn_voice, person_id FROM speakers WHERE meeting_id = ? ORDER BY idx', (M,)),
            q('SELECT id, meeting_id, speaker_idx, person_id FROM voiceprints ORDER BY id'), sources())


def rebuild_row(M):
    r = q('SELECT op_id, job_id, tag_learn_json FROM ma_voice_rebuild WHERE meeting_id = ?', (M,))
    return r[0] if r else None


def run_retranscribe(M, spec, name):
    """跑一次模擬重新轉錄，等 app 寫出這一次的回報（回執、有沒有提交、有沒有走完成流程）"""
    path = OUT / f'report-{name}-{time.time_ns()}.json'
    retranscribe(M, {**spec, 'report': str(path)})
    wait_until(path.exists, timeout=10)
    return json.loads(path.read_text()) if path.exists() else {}


def add_tag(M, speaker, name):
    seg = q("SELECT start, \"end\" FROM segments WHERE meeting_id = ? AND kind = 'final' AND speaker = ? ORDER BY seq LIMIT 1", (M, speaker))
    if not seg:
        return False
    ctl('tagspeaker', 'add', M, seg[0][0], seg[0][1], name)
    return wait_until(lambda: q('SELECT 1 FROM speaker_tags WHERE meeting_id = ? AND name = ?', (M, name)), timeout=5)


def case_receipt(M):
    """回執（fork design §F16.3、REV2-F16impl P2-3）：每一步先確認關鍵動作真的發生，再比結果"""
    reset(M, 3)
    win(M, 1, 'Amy', 1)
    if not check('回執：說話者 3 加一個標記 Tia（給這一代標記候選）', add_tag(M, 3, 'Tia')):
        return
    v = {str(i): unit((M * 10 + i) % DIM) for i in (1, 2, 3)}
    swap = {'map': {'1': 2, '2': 1}, 'vectors': {'1': v['2'], '2': v['1'], '3': v['3']}}
    # A：存檔提交、不走完成流程
    a = run_retranscribe(M, {**swap, 'skipComplete': True}, 'A')
    ra = rebuild_row(M)
    tia = q("SELECT idx FROM speakers WHERE meeting_id = ? AND name = 'Tia'", (M,))
    ok = check('A：有回執、已提交、沒走完成；操作紀錄的回執是 A 的、標記候選有 Tia、F12.15 pending 在',
               a.get('receipt') is not None and a.get('saved') is True and a.get('completed') is False and ra is not None
               and ra[1] == a['receipt'] and 'Tia' in (ra[2] or '') and bool(q('SELECT 1 FROM ma_retranscribe_pending WHERE meeting_id = ?', (M,)))
               and bool(tia) and not prints(M, tia[0][0]), f'{a} {ra} tia={tia}')
    if not ok:
        return
    snap = snapshot_full(M)
    # B：存檔回滾、照樣送 B 的完成
    b = run_retranscribe(M, {'vectors': v, 'failSave': True}, 'B')
    check('B：回執跟 A 不同、確實回滾（沒提交）、完成流程有跑', b.get('receipt') is not None and b['receipt'] != a['receipt']
          and b.get('saved') is False and b.get('completed') is True, str(b))
    check('B 的完成之後：A 的操作紀錄、標記候選、pending、說話者、樣本、來源逐筆不變（Tia 沒學）', snapshot_full(M) == snap,
          f'{snap[0]} → {snapshot_full(M)[0]}')
    # 兩次都成功提交之後才送 A' 的回呼
    c1 = run_retranscribe(M, {**swap, 'skipComplete': True}, 'C1')
    c2 = run_retranscribe(M, {**swap, 'skipComplete': True}, 'C2')
    r2 = rebuild_row(M)
    if check('兩次提交：回執不同、操作紀錄是第二次的', c1.get('saved') and c2.get('saved') and c1.get('receipt') != c2.get('receipt')
             and r2 is not None and r2[1] == c2['receipt'], f'{c1} {c2} {r2}'):
        before, src = max_print_id(), sources()
        ctl('mavoice', 'complete', M, c1['receipt'], c1.get('attempt', ''))
        wait_until(lambda: rebuild_row(M) != r2, timeout=2)
        check('兩次提交後才送第一次的回呼：第二次的操作紀錄不動、沒有新 id、來源不變',
              rebuild_row(M) == r2 and max_print_id() == before and sources() == src, str(rebuild_row(M)))
        ctl('mavoice', 'complete', M, c2['receipt'], c2.get('attempt', ''))
        check('第二次自己的回呼：認領（操作紀錄刪掉）', wait_until(lambda: rebuild_row(M) is None, timeout=5), str(rebuild_row(M)))
    # 同一個 job id、不同嘗試：固定同一個回執，D1 提交、D2 在寫操作紀錄前失敗，送 D2 的完成
    d1 = run_retranscribe(M, {**swap, 'skipComplete': True, 'fixedReceipt': -777777}, 'D1')
    rd = rebuild_row(M)
    snap = snapshot_full(M)
    d2 = run_retranscribe(M, {'vectors': v, 'failSave': True, 'fixedReceipt': -777777}, 'D2')
    check('同一個回執的兩次嘗試：D1 提交、D2 回滾而且完成流程有跑', d1.get('saved') is True and d2.get('saved') is False
          and d2.get('completed') is True and d1.get('receipt') == d2.get('receipt') == -777777 and rd is not None and rd[1] == -777777,
          f'{d1} {d2} {rd}')
    check('同一個回執的下一次嘗試：認不到 D1（操作紀錄、樣本、來源逐筆不變）', snapshot_full(M) == snap, str(rebuild_row(M)))
    # 同一個 job id、同一秒，兩次都提交，先送 E1 再送 E2（REV3-F16impl P2）：E1 送完時 E2 的列、pending、樣本、來源原樣，最後由 E2 認領
    e1 = run_retranscribe(M, {**swap, 'skipComplete': True, 'fixedReceipt': -888888}, 'E1')
    e2 = run_retranscribe(M, {**swap, 'skipComplete': True, 'fixedReceipt': -888888}, 'E2')
    re2 = rebuild_row(M)
    if check('同一個回執的兩次都提交：回執相同、嘗試代號不同、操作紀錄是 E2 的', e1.get('saved') and e2.get('saved')
             and e1.get('receipt') == e2.get('receipt') == -888888 and e1.get('attempt') and e2.get('attempt')
             and e1['attempt'] != e2['attempt'] and re2 is not None and re2[1] == -888888, f'{e1} {e2} {re2}'):
        snap = snapshot_full(M)
        ctl('mavoice', 'complete', M, -888888, e1['attempt'])
        wait_until(lambda: snapshot_full(M) != snap, timeout=2)
        check('同秒同 job 先送 E1：E2 的操作紀錄、pending、說話者、樣本、來源逐筆不變', snapshot_full(M) == snap, str(rebuild_row(M)))
        ctl('mavoice', 'complete', M, -888888, e2['attempt'])
        check('再送 E2 自己的：認領（操作紀錄刪掉）', wait_until(lambda: rebuild_row(M) is None, timeout=5), str(rebuild_row(M)))
    # 收尾：復原入口消耗 F12.15、拿掉標記
    ctl('mavoice', 'retranscribe-retry', M)
    wait_until(lambda: not q('SELECT 1 FROM ma_retranscribe_pending WHERE meeting_id = ?', (M,)), timeout=5)
    write_db('DELETE FROM speaker_tags WHERE meeting_id = ?', (M,))
    write_db('DELETE FROM ma_voice_rebuild WHERE meeting_id = ?', (M,))
    invariant('回執')


def case_pools(M):
    path = OUT / 'pools.json'
    path.unlink(missing_ok=True)
    ctl('malearn', 'pools', path)
    ok = wait_until(path.exists, timeout=15)
    res = json.loads(path.read_text()) if ok else {}
    keys = ('capturedIsolated', 'capturedOwn', 'capturedClearedOnCommit', 'debugReceiptIsolated', 'debugReceiptOwn', 'debugReceiptUnique',
            'scope.manualOwnA', 'scope.manualOwnB', 'scope.sameNameA', 'scope.sameNameB', 'scope.strayIgnoredA', 'scope.strayIgnoredB',
            'scope.abandonedDropped', 'receipt.rolledBackSameSecondNotClaimed', 'receipt.failedBeforeOpNotClaimed',
            'receipt.olderCallbackAfterTwoCommits', 'receipt.ownCallbackClaims', 'receipt.sameSecondOlderCallbackLeavesNewer',
            'receipt.sameSecondNewerClaims', 'receipt.sameAttemptClaimedOnce', 'receipt.sameThreadOlderCallbackLeavesNewer',
            'receipt.sameThreadNewerClaims', 'receipt.rollbackBeforeOpClearsAttempt', 'receipt.queuedJobNotReceipt',
            'receipt.callbackWithoutAttemptNotClaimed', 'receipt.firstTranscriptionClaims', 'receipt.otherKindNotReceipt',
            'receipt.twoRunningNotReceipt', 'receipt.cancelledJobNotReceipt', 'receipt.failedJobNotReceipt',
            'receipt.cancelledAfterCommitLeavesNext', 'receipt.rollbackAfterOpLeavesCommitted',
            *[f'keep0.{k}' for k in ('timeSplitBoth', 'timeMergeOverHalf', 'timeShortNotTriggered', 'timeEightTriggered', 'timeHalfNotTriggered',
                                     'timeSeveralDeclinedSummed', 'timeUnassignedCountsInTotal', 'timeNotCandidateUnchanged', 'timeNoDeclinedNothing',
                                     'voiceSameDeclined', 'voiceUnlikeNotTriggered', 'voiceBestIsLearnable', 'voiceShortNotTriggered',
                                     'voiceMappedNotCandidate')])
    check('兩個資料庫：暫存、交錯的繼承作用域、DEBUG 回執、嘗試代號（在 app 裡用真的 AppDatabase）', ok and all(res.get(k) is True for k in keys),
          str({k: res.get(k) for k in keys if res.get(k) is not True} or 'all'))


def case_tickets(M):
    """F12.15 建議的核對票（REV-F16impl P2-4、REV2 P2-3）：每一步先確認前置條件，等改名和學習都做完再比"""
    reset(M, 3)
    win(M, 1, 'Ben', 1)
    win(M, 2, 'Zoe', 1)
    win(M, 3, 'Kim', 1)
    kb = (M * 10 + 1) % DIM
    # 說話者 1 還是 Ben 的聲音（1.0）；說話者 2 跟 Ben 0.95（夠觸發防呆、又明確低於說話者 1）；說話者 3 全新
    retranscribe(M, {'vectors': {'1': unit(kb), '2': mix(kb, 233), '3': unit(230)}})
    s2, s3 = suggestion_of(M, 2), suggestion_of(M, 3)
    st = vstate()
    if not check('重新轉錄：Zoe、Kim 存成有 sid 的建議，畫面上那一項的 sid 相同', s2 and s3 and s2[0] == 'Zoe' and s3[0] == 'Kim'
                 and s2[1] and s3[1] and shown(st, 2).get('suggestion', {}).get('sid') == s2[1]
                 and shown(st, 3).get('suggestion', {}).get('sid') == s3[1], f'{s2} {s3} {[shown(st, i).get("suggestion") for i in (2, 3)]}'):
        return
    before = max_print_id()
    ctl('mavoice', 'apply', M, 3)
    done = applied(M, 3, 'Kim')
    p = prints(M, 3)
    check('F12.15 正對照（本次改名寫成 manual）：改名和學習都做完、照常學、來源 suggestion',
          done and row(M, 3)[3] == 1 and len(p) == 1 and p[0] > before and source_of(p[0]) == 'suggestion', f'{row(M, 3)} {p}')
    # 等待防呆期間撤換
    ctl('mavoice', 'apply', M, 2)
    held = wait_until(lambda: any(g['idx'] == 2 and g['meetingId'] == M for g in vstate().get('guard', [])), timeout=5)
    if check('Zoe 的聲音像 Ben（0.95）→ 套用被防呆擋下、名字沒改', held and row(M, 2)[0] != 'Zoe', str(row(M, 2))):
        n = write_db_count('DELETE FROM ma_retranscribe_suggestion WHERE meeting_id = ? AND speaker_idx = 2', (M,))
        before, src = max_print_id(), sources()
        ctl('mavoice', 'choose', 'keep')
        done = applied(M, 2, 'Zoe')
        check('等待防呆期間建議被撤換（刪掉 1 列）：仍要存 → 改名做完、只接受名字、沒有新 id、來源不變',
              n == 1 and done and max_print_id() == before and sources() == src and all(x <= before for x in prints(M, 2)), f'刪 {n} {row(M, 2)}')
    # 同名換來源：再做一次重新轉錄產生 Kim2 的建議；畫面沒重讀前，資料庫的建議換成同名的 AI 建議
    win(M, 3, 'Kim2', 1)
    retranscribe(M, {'vectors': {'1': unit(kb), '2': unit(231), '3': unit(232)}})
    s3 = suggestion_of(M, 3)
    st = vstate()
    if check('第二次重新轉錄：Kim2 存成有 sid 的建議、畫面上那一項的 sid 相同',
             s3 and s3[0] == 'Kim2' and s3[1] and shown(st, 3).get('suggestion', {}).get('sid') == s3[1], f'{s3} {shown(st, 3)}'):
        n = write_db_count("UPDATE speakers SET suggestion_reason = '依內容猜：他說了…', suggestion_time = '00:01' "
                           "WHERE meeting_id = ? AND idx = 3 AND suggested_name = 'Kim2'", (M,))
        changed = q('SELECT suggestion_reason, suggestion_time FROM speakers WHERE meeting_id = ? AND idx = 3', (M,))
        before, src, flag = max_print_id(), sources(), row(M, 3)[3]
        ctl('mavoice', 'apply', M, 3)
        done = applied(M, 3, 'Kim2')
        check('同名但已換成 AI 建議（改了 1 列）：改名做完、不學、沒有新 id、來源不變',
              n == 1 and changed and changed[0][1] == '00:01' and done and max_print_id() == before and sources() == src
              and all(x <= before for x in prints(M, 3)), f'改 {n} 旗標 {flag}→{row(M, 3)}')
    invariant('核對票')


def case_split(M):
    """分割（REV-F16impl P2-3、REV2）：只在新場的說話者——有 hash 的（Ann、declined）、hash 是 NULL 而指紋仍有效的（Cal）照樣轉、
    換新 sid；建議已失效的（hash 對不上）不轉、新場的建議欄清掉。分割會改這場的結構，排在最後"""
    reset(M, 3)
    win(M, 2, 'Cal', 1)
    win(M, 3, 'Ann', 0)
    retranscribe(M, {'vectors': {'1': unit((M * 10 + 1) % DIM), '2': unit(241), '3': unit(240)}})
    s2, s3 = suggestion_of(M, 2), suggestion_of(M, 3)
    if not check('分割前：Cal（說話者 2）、Ann（說話者 3、declined）有建議', s2 and s3 and s2[0] == 'Cal' and s3[0] == 'Ann' and s3[2] == 1,
                 f'{s2} {s3}'):
        return
    write_db('UPDATE ma_retranscribe_suggestion SET speaker_hash = NULL WHERE meeting_id = ? AND speaker_idx = 2', (M,))
    segs = q("SELECT id, start FROM segments WHERE meeting_id = ? AND kind = 'final' ORDER BY seq", (M,))
    if not check('至少 3 句', len(segs) >= 3, str(len(segs))):
        return
    # 最後兩句是說話者 2、3，其他都是 1：在倒數第二句切開 → 2、3 只在新場
    write_db("UPDATE segments SET speaker = 1 WHERE meeting_id = ? AND kind = 'final'", (M,))
    write_db('UPDATE segments SET speaker = 2 WHERE id = ?', (segs[-2][0],))
    write_db('UPDATE segments SET speaker = 3 WHERE id = ?', (segs[-1][0],))
    before_ids = {r[0] for r in q('SELECT id FROM meetings')}
    ctl('editmeeting', M, f'split={segs[-2][1]}')
    wait_until(lambda: {r[0] for r in q('SELECT id FROM meetings')} - before_ids, timeout=20)
    new = sorted({r[0] for r in q('SELECT id FROM meetings')} - before_ids)
    if not check('分割出新的一場', bool(new), str(new)):
        return
    N = new[0]
    wait_until(lambda: suggestion_of(N, 3) is not None, timeout=5)
    check('原場已經沒有說話者 2、3', row(M, 2) is None and row(M, 3) is None, f'{row(M, 2)} {row(M, 3)}')
    n2, n3 = suggestion_of(N, 2), suggestion_of(N, 3)
    check('只在新場、有 hash 的 Ann：建議、declined 轉到新場、新 sid 非空而且不同', n3 and n3[0] == 'Ann' and n3[2] == 1 and n3[1] and n3[1] != s3[1],
          f'{s3} → {n3}')
    check('只在新場、hash 是 NULL 但分割前的指紋有效的 Cal：轉到新場、新 sid、declined 0', n2 and n2[0] == 'Cal' and n2[2] == 0 and n2[1] and n2[1] != s2[1],
          f'{s2} → {n2}')
    check('新場的建議欄還在（Cal、Ann）', row(N, 2) and row(N, 2)[4] == 'Cal' and row(N, 3) and row(N, 3)[4] == 'Ann', f'{row(N, 2)} {row(N, 3)}')
    # 失效對照：新場的 Ann 那一筆 hash 改成對不上，再把新場切開（Ann 只在更新的那一場）→ 不轉、建議欄清掉
    write_db("UPDATE ma_retranscribe_suggestion SET speaker_hash = 'stale' WHERE meeting_id = ? AND speaker_idx = 3", (N,))
    nsegs = q("SELECT id, start, speaker FROM segments WHERE meeting_id = ? AND kind = 'final' ORDER BY seq", (N,))
    last3 = [s for s in nsegs if s[2] == 3]
    if not check('新場有說話者 3 的句子、而且不是第一句', bool(last3) and nsegs[0][2] != 3, str(nsegs)):
        return
    before_ids = {r[0] for r in q('SELECT id FROM meetings')}
    ctl('editmeeting', N, f'split={last3[0][1]}')
    wait_until(lambda: {r[0] for r in q('SELECT id FROM meetings')} - before_ids, timeout=20)
    new2 = sorted({r[0] for r in q('SELECT id FROM meetings')} - before_ids)
    if not check('再分割出一場', bool(new2), str(new2)):
        return
    N2 = new2[0]
    wait_until(lambda: row(N2, 3) is not None, timeout=5)
    check('建議已失效（hash 對不上）的 Ann：不轉、新場的建議欄清掉', suggestion_of(N2, 3) is None and row(N2, 3) and row(N2, 3)[4] is None,
          f'{suggestion_of(N2, 3)} {row(N2, 3)}')


def restart_seed(M):
    """重建已提交、還沒完成就結束 app：Amy 學（1）、Bob 不學（0），對調編號；說話者 3 有一個品質足夠的標記 Tia（候選非空）"""
    reset(M, 3)
    win(M, 1, 'Amy', 1)
    win(M, 2, 'Bob', 0)
    if not check('重啟前：說話者 3 加標記 Tia', add_tag(M, 3, 'Tia')):
        return
    v = {i: unit((M * 10 + i) % DIM) for i in (1, 2, 3)}
    rep = run_retranscribe(M, {'map': {'1': 2, '2': 1}, 'vectors': {'1': v[2], '2': v[1], '3': v[3]}, 'seconds': {'3': 60},
                               'skipComplete': True}, 'restart')
    r = rebuild_row(M)
    tia = q("SELECT idx, name_source, learn_voice FROM speakers WHERE meeting_id = ? AND name = 'Tia'", (M,))
    state = {'meeting': M, 'before': max_print_id(), 'rebuild': r[0] if r else None,
             'pending': q('SELECT op_id FROM ma_retranscribe_pending WHERE meeting_id = ?', (M,)),
             'tia': tia[0] if tia else None, 'sources': sources()}
    (OUT / 'restart-state.json').write_text(json.dumps(state))
    check('重啟前：重建已提交、沒走完成；同代佇列的標記候選有 Tia（tag、旗標 1）、還沒有 Tia 的樣本；F12.15 pending 在',
          rep.get('saved') is True and rep.get('completed') is False and r is not None and 'Tia' in (r[2] or '')
          and tia and tia[0][1] == 'tag' and tia[0][2] == 1 and not prints(M, tia[0][0]) and bool(state['pending']), f'{rep} {state}')


def restart_check():
    state = json.loads((OUT / 'restart-state.json').read_text())
    M = state['meeting']
    wait_until(lambda: not q('SELECT 1 FROM ma_retranscribe_pending WHERE meeting_id = ?', (M,)), timeout=20)
    check('重開：標記佇列被清掉（不學）', not q('SELECT 1 FROM ma_voice_rebuild WHERE meeting_id = ?', (M,)))
    check('重開：F12.15 pending 由復原入口消耗', not q('SELECT 1 FROM ma_retranscribe_pending WHERE meeting_id = ?', (M,)))
    tia = q("SELECT idx, name_source, learn_voice FROM speakers WHERE meeting_id = ? AND name = 'Tia'", (M,))
    tag_src = [s for s in sources() if s[1] == 'tag']
    check('重開：Tia 名字、旗標照舊（tag、1），沒有 Tia 的樣本、沒有來源 tag 的新樣本',
          tia and list(tia[0]) == list(state['tia']) and not prints(M, tia[0][0]) and not tag_src, f'{tia} tag={tag_src}')
    amy = q("SELECT idx, learn_voice FROM speakers WHERE meeting_id = ? AND name = 'Amy'", (M,))
    bob = q("SELECT idx, learn_voice FROM speakers WHERE meeting_id = ? AND name = 'Bob'", (M,))
    amy_p = prints(M, amy[0][0]) if amy else []
    check('重開：Amy（學）照新聲音重學、來源 retranscribe', amy and amy[0][1] == 1 and amy_p and amy_p[-1] > state['before']
          and source_of(amy_p[-1]) == 'retranscribe', f'{amy} {amy_p}')
    check('重開：Bob（不學）旗標 0、沒有聲紋', bob and bob[0][1] == 0 and not prints(M, bob[0][0]), str(bob))
    invariant('重開')


# ---------- 合併前必補（REV4-F16impl 表的左欄）：每個案例另外跑一次「關鍵動作失效」的對照，必定要 FAIL ----------

_ctl_real = ctl


class AllOf(tuple):
    """失效對照的「逐條」：列出的每一個具名斷言都要 FAIL（只要有一條沒失敗，整組失效對照就 FAIL；P3-KEEP0）。
    一般的 expect（list）是「任一條」：至少一條指定的斷言 FAIL"""


def must_fail(case, M, skip, label, expect):
    """把 skip 裡的指令（開頭相符）變成沒有作用，再跑一次案例：expect 指定的斷言（名稱包含其中一段）至少一條要 FAIL，
    否則案例在關鍵動作沒發生時也會通過。案例丟出例外是環境錯誤，不算負對照成功（REV5-F16impl P3）"""
    global ctl
    start = len(results)

    def filtered(*a):
        if any(tuple(map(str, a[:len(s)])) == s for s in skip):
            return
        _ctl_real(*a)
    ctl = filtered
    error = None
    try:
        case(M)
    except Exception as e:  # noqa: BLE001
        error = e
    finally:
        ctl = _ctl_real
        cleanup_after_trial()
    trial = results[start:]
    del results[start:]
    fails = [r['check'] for r in trial if not r['ok']]
    hit = [f for f in fails if any(e in f for e in expect)]
    missed = [e for e in expect if not any(f.startswith(e) for f in fails)] if isinstance(expect, AllOf) else []
    print(f'  （失效對照 {label}：{len(trial)} 項，失敗 {len(fails)}，指定的失敗 {len(hit)}'
          + (f'／逐條 {len(expect) - len(missed)}/{len(expect)}' if isinstance(expect, AllOf) else '') + '）', flush=True)
    if error is not None:
        check(f'失效對照：{label} 沒作用時案例跑完（沒有丟例外）', False, repr(error))
        return
    if isinstance(expect, AllOf):
        check(f'失效對照：{label} 沒作用時列出的 {len(expect)} 個斷言逐條 FAIL', not missed,
              f'沒失敗的：{missed}' if missed else f'{len(expect)} 條都 FAIL')
        return
    check(f'失效對照：{label} 沒作用時指定的斷言一定 FAIL', bool(hit), '、'.join(hit[:2]) or f'失敗的是 {fails[:2]}')


def cleanup_after_trial():
    """失效對照跑完：收掉留下的防呆、編輯中的會議（下一個案例從乾淨的狀態開始）"""
    try:
        _ctl_real('mavoice', 'choose', 'cancel')
        for (mid,) in q('SELECT DISTINCT meeting_id FROM meeting_edits'):
            _ctl_real('select', mid); settle(0.5)
            _ctl_real('restoreedit', mid)
            wait_until(lambda: not q('SELECT 1 FROM meeting_edits WHERE meeting_id = ?', (mid,)), timeout=30)
        _ctl_real('malearn', 'global', 'on'); settle(0.3)
        _ctl_real('malearn', 'legacyreopen', 'off')
        _ctl_real('malearn', 'undonotice', 'on')
    except Exception:  # noqa: BLE001
        pass


def fingerprint_now(M):
    import base64
    import hashlib
    rows = q('SELECT idx, embedding FROM speakers WHERE meeting_id = ? ORDER BY idx', (M,))
    text = '\n'.join(f'{i}:{base64.b64encode(e).decode() if e is not None else "-"}' for i, e in rows)
    return hashlib.sha256(text.encode()).hexdigest()


def reload_detail(M):
    """切到別場再切回來：上游重讀這場（loadSpeakers → F12.15 present() 清失效的建議）"""
    other = next((r[0] for r in q('SELECT id FROM meetings WHERE deleted_at IS NULL AND id <> ? ORDER BY id', (M,))), None)
    if other is not None:
        ctl('select', other); settle(0.6)
    ctl('select', M); settle(0.8)


def declined_suggestion(M, idx, name):
    """說話者 idx 取名 name、不學，重新轉錄換掉他的聲音 → 存成 declined 的「重新轉錄前的名字」建議"""
    win(M, idx, name, 0)
    vectors = {str(i): unit((M * 10 + i) % DIM) for i in (1, 2, 3)}
    vectors[str(idx)] = unit(200 + idx)
    retranscribe(M, {'vectors': vectors})
    return suggestion_of(M, idx)


def case_merge_global_off(M):
    """合併說話者（案例 2）：全域關、兩人都允許 → 沒有新 id；任一不學、目標原有樣本 → 目標樣本清掉（全域開、關各一次）"""
    reset(M, 3)
    ctl('malearn', 'global', 'off'); settle()
    win(M, 1, 'Amy', 1)
    win(M, 2, 'Bob', 1)
    before = max_print_id()
    ctl('mergespeaker', M, 2, 1)
    merged = wait_until(lambda: row(M, 2) is None, timeout=5)
    check('全域關：合併兩位都允許 → 說話者 2 併進來、旗標 1、沒有新 id', merged and row(M, 1)[3] == 1 and max_print_id() == before, f'{row(M, 1)} {row(M, 2)}')
    ctl('undospeaker', M); wait_until(lambda: row(M, 2) is not None, timeout=5)
    ctl('malearn', 'global', 'on'); settle()
    for glob in ('on', 'off'):
        reset(M, 3)
        win(M, 1, 'Amy', 1)
        win(M, 2, 'Bob', 0)
        had = prints(M, 1)
        if glob == 'off':
            ctl('malearn', 'global', 'off'); settle()
        ctl('mergespeaker', M, 2, 1)
        merged = wait_until(lambda: row(M, 2) is None, timeout=5)
        check(f'全域{glob}：來源不學、目標原本有樣本 → 合併後目標 0、樣本清掉', bool(had) and merged and row(M, 1)[3] == 0 and not prints(M, 1),
              f'had={had} {row(M, 1)} {prints(M, 1)}')
        ctl('undospeaker', M); wait_until(lambda: row(M, 2) is not None, timeout=5)
        ctl('malearn', 'global', 'on'); settle()
    invariant('合併說話者（全域關）')


def case_quality(M):
    """品質與 id（案例 9）：來源紀錄寫入失敗 → 同一筆學習整筆回滾（樣本、人物、旗標、sqlite_sequence）；不注入時照常學"""
    reset(M, 3)
    seq = lambda: (q("SELECT seq FROM sqlite_sequence WHERE name = 'voiceprints'") or [(0,)])[0][0]
    before, s0, src = max_print_id(), seq(), sources()
    ctl('malearn', 'failsource')
    ctl('malearn', 'open', M, 1)
    ctl('malearn', 'submit', M, 1, 'Qin', 1)
    wait_until(lambda: row(M, 1)[0] == 'Qin', timeout=5); settle(0.6)
    check('來源紀錄寫入失敗：名字照改，這次學習整筆回滾（沒有新 id、sqlite_sequence 不變、沒有來源）',
          row(M, 1)[0] == 'Qin' and max_print_id() == before and seq() == s0 and sources() == src and not prints(M, 1), f'{row(M, 1)} seq {s0}→{seq()}')
    win(M, 1, 'Qin', 1)
    p = prints(M, 1)
    check('不注入、明確勾上：照常學（新 id、來源 manual）', len(p) == 1 and p[0] > before and source_of(p[0]) == 'manual', str(p))


def first_transcription(M, spec_extra, tag='Tia'):
    """首次轉錄（沒有舊說話者，不經過 capture）：刪掉這場的說話者，說話者 3 的句子有標記，再模擬轉錄存檔、完成"""
    write_db('DELETE FROM speakers WHERE meeting_id = ?', (M,))
    write_db('DELETE FROM speaker_tags WHERE meeting_id = ?', (M,))
    ok = add_tag(M, 3, tag)
    vectors = {str(i): unit((M * 10 + i) % DIM) for i in (1, 2, 3)}
    rep = run_retranscribe(M, {'vectors': vectors, 'seconds': {'3': 60}, **spec_extra}, 'first')
    t = q('SELECT idx, name_source, learn_voice, person_id FROM speakers WHERE meeting_id = ? AND name = ?', (M, tag))
    return ok, rep, (t[0] if t else None)


def case_first_transcription(M):
    """首次轉錄的標記學習（REV4-F16impl P2-2）：正對照學到（旗標、人物、新 id、來源 tag）；全域關、合併風險、沒有配對的匯入都不學"""
    before = max_print_id()
    ok, rep, t = first_transcription(M, {})
    tid = q("SELECT id FROM voiceprints WHERE meeting_id = ? AND speaker_idx = ? AND id > ?", (M, t[0], before)) if t else []
    check('首次轉錄、有標記、可學：Tia（tag、1、有人物）學到新 id、來源 tag，操作紀錄被認領',
          ok and rep.get('saved') and rep.get('completed') and t and t[1] == 'tag' and t[2] == 1 and t[3] is not None
          and len(tid) == 1 and source_of(tid[0][0]) == 'tag' and rebuild_row(M) is None, f'{rep} {t} {tid}')
    for label, extra, setup in (('全域關', {}, 'global'), ('合併風險（speaker_check 高）', {}, 'risk'), ('沒有配對的匯入（沒有回執）', {'noReceipt': True}, None)):
        if setup == 'global':
            ctl('malearn', 'global', 'off'); settle()
        if setup == 'risk':
            write_db('UPDATE meetings SET speaker_check = 0.99 WHERE id = ?', (M,))
        before, src = max_print_id(), sources()
        ok, rep, t = first_transcription(M, extra)
        # 重建會照規則刪掉重用編號上的舊樣本（上一輪的 Tia），所以只比「沒有新 id、沒有新的來源」
        new_src = [x for x in sources() if x[0] > before]
        check(f'首次轉錄的負對照（{label}）：Tia 套上名字、沒有新 id、沒有新的來源', ok and rep.get('saved') and t and t[1] == 'tag'
              and not q('SELECT id FROM voiceprints WHERE id > ?', (before,)) and not new_src, f'{rep} {t} {new_src}')
        if setup == 'global':
            ctl('malearn', 'global', 'on'); settle()
        if setup == 'risk':
            write_db('UPDATE meetings SET speaker_check = NULL WHERE id = ?', (M,))
    write_db('DELETE FROM speaker_tags WHERE meeting_id = ?', (M,))
    write_db('DELETE FROM ma_voice_rebuild WHERE meeting_id = ?', (M,))


def case_no_voice(M):
    """沒有聲音的建議（案例 5）：declined、speaker_hash NULL 的建議照常套用 → 旗標 0、沒有新 id；之後目標有了聲音，舊建議也不打開學習"""
    reset(M, 3)
    s = declined_suggestion(M, 3, 'Ned')
    if not check('前置：Ned 是 declined 的建議', s and s[0] == 'Ned' and s[2] == 1, str(s)):
        return
    write_db('UPDATE speakers SET embedding = NULL WHERE meeting_id = ? AND idx = 3', (M,))
    write_db('UPDATE ma_retranscribe_suggestion SET speaker_hash = NULL, fingerprint = ? WHERE meeting_id = ? AND speaker_idx = 3', (fingerprint_now(M), M))
    reload_detail(M)
    st = vstate()
    if not check('前置：目標沒有聲音、hash NULL，畫面上仍有這一項', shown(st, 3).get('suggestion', {}).get('sid') == suggestion_of(M, 3)[1]
                 and suggestion_of(M, 3)[3] is None, f'{suggestion_of(M, 3)} {shown(st, 3)}'):
        return
    before, src = max_print_id(), sources()
    ctl('mavoice', 'apply', M, 3)
    done = applied(M, 3, 'Ned')
    check('套用 declined、沒有聲音的建議：名字照套、旗標 0、沒有新 id、來源不變', done and row(M, 3)[3] == 0 and max_print_id() == before and sources() == src,
          str(row(M, 3)))
    # 目標之後有了聲音（直接寫向量，旗標不動），再跑聲紋比對、F12.15 的重試：仍不學
    import struct
    write_db('UPDATE speakers SET embedding = ?, speech_seconds = 60 WHERE meeting_id = ? AND idx = 3', (struct.pack('<256f', *unit(205)), M))
    ctl('mavoice', 'match', M); ctl('mavoice', 'retranscribe-retry', M); settle(1)
    check('目標有了聲音之後：仍是 0、沒有新 id', row(M, 3)[3] == 0 and max_print_id() == before and not prints(M, 3), str(row(M, 3)))
    invariant('沒有聲音的建議')


def case_fingerprint_reload(M):
    """整場指紋改變（案例 5）：已顯示的 declined 建議失效 → 重讀這場時 present() 清掉資料庫和畫面的建議 → 再按舊項沒有新 id；
    同一組資料，建議換成後來同名的 AI 建議 → 重讀時保留（不被當成 F12.15 撤掉）"""
    import struct
    for variant in ('withdraw', 'keep-ai'):
        reset(M, 3)
        s = declined_suggestion(M, 3, 'Ann')
        st = vstate()
        if not check(f'前置（{variant}）：Ann 的 declined 建議顯示在畫面上', s and s[0] == 'Ann' and s[2] == 1
                     and shown(st, 3).get('suggestion', {}).get('sid') == s[1], f'{s} {shown(st, 3)}'):
            return
        # 沒有記雜湊的建議才比整場指紋（present()：有 speaker_hash 時比那一位的聲音）
        write_db('UPDATE ma_retranscribe_suggestion SET speaker_hash = NULL, fingerprint = ? WHERE meeting_id = ? AND speaker_idx = 3', (fingerprint_now(M), M))
        if variant == 'keep-ai':
            # 同一位後來有了同名的 AI 建議（上游的 AI 建議欄：原因、時間）；附表那一筆還在
            write_db("UPDATE speakers SET suggestion_reason = '依內容猜：他說了…', suggestion_time = '00:01' WHERE meeting_id = ? AND idx = 3", (M,))
            if not check('前置（keep-ai）：附表仍有 F12.15 那一筆、說話者列換成 AI 建議', suggestion_of(M, 3) is not None
                         and q('SELECT suggestion_time FROM speakers WHERE meeting_id = ? AND idx = 3', (M,))[0][0] == '00:01'):
                return
        # 別的說話者換了聲音：整場指紋改變
        write_db('UPDATE speakers SET embedding = ? WHERE meeting_id = ? AND idx = 1', (struct.pack('<256f', *unit(207)), M))
        if not check(f'前置（{variant}）：整場指紋跟建議存的不同', q('SELECT fingerprint FROM ma_retranscribe_suggestion WHERE meeting_id = ? AND speaker_idx = 3', (M,))[0][0]
                     != fingerprint_now(M)):
            return
        reload_detail(M)
        r = q('SELECT suggested_name, suggestion_reason, suggestion_time FROM speakers WHERE meeting_id = ? AND idx = 3', (M,))[0]
        st = vstate()
        if variant == 'withdraw':
            check('指紋改變後重讀：附表、說話者列的建議欄、畫面那一項都清掉', suggestion_of(M, 3) is None and r[0] is None
                  and not shown(st, 3).get('suggestion'), f'{suggestion_of(M, 3)} {r} {shown(st, 3)}')
            before, src, flag = max_print_id(), sources(), row(M, 3)[3]
            ctl('mavoice', 'apply', M, 3); settle(1)
            check('再按舊項：沒有新 id、來源和旗標不變', max_print_id() == before and sources() == src and row(M, 3)[3] == flag, str(row(M, 3)))
        else:
            check('後來同名的 AI 建議：重讀時附表那一筆撤下、AI 建議保留（建議名、原因、時間都在）', suggestion_of(M, 3) is None and r[0] == 'Ann'
                  and r[2] == '00:01' and shown(st, 3).get('suggestion', {}).get('name') == 'Ann', f'{suggestion_of(M, 3)} {r} {shown(st, 3)}')
    invariant('指紋改變')


def case_guard_entries(M):
    """防呆與入口（REV5-F16spec）：換代的代表反例、「全部套用」同批有效的正對照、待確認「是」的 declined 負對照"""
    # 1. 全部套用：兩筆有效的 F12.15 建議（可學）一起套用 → 兩位都學、來源 suggestion
    reset(M, 3)
    win(M, 2, 'Zoe', 1)
    win(M, 3, 'Kim', 1)
    retranscribe(M, {'vectors': {'1': unit((M * 10 + 1) % DIM), '2': unit(211), '3': unit(212)}})
    if check('前置：Zoe、Kim 都是可學的建議', all(suggestion_of(M, i) and suggestion_of(M, i)[2] == 0 for i in (2, 3)), f'{suggestion_of(M, 2)} {suggestion_of(M, 3)}'):
        before = max_print_id()
        ctl('mavoice', 'applyall', M)
        done = applied(M, 2, 'Zoe') and applied(M, 3, 'Kim')
        p2, p3 = prints(M, 2), prints(M, 3)
        check('全部套用（同一批兩筆有效）：兩位都學到新 id、來源 suggestion', done and len(p2) == 1 and len(p3) == 1 and p2[0] > before and p3[0] > before
              and source_of(p2[0]) == source_of(p3[0]) == 'suggestion', f'{p2} {p3}')
    # 2. 待確認「是」：同一批一筆 declined（Ann）、一筆可學（Kim）→ Ann 不學、Kim 照學
    reset(M, 3)
    win(M, 2, 'Ann', 0)
    win(M, 3, 'Kim', 1)
    retranscribe(M, {'vectors': {'1': unit((M * 10 + 1) % DIM), '2': unit(213), '3': unit(214)}})
    s2, s3 = suggestion_of(M, 2), suggestion_of(M, 3)
    if check('前置：Ann declined、Kim 可學', s2 and s2[2] == 1 and s3 and s3[2] == 0, f'{s2} {s3}'):
        before = max_print_id()
        ctl('malearn', 'reviewyes', M, '2,3')
        done = applied(M, 2, 'Ann') and applied(M, 3, 'Kim')
        p3 = prints(M, 3)
        check('待確認「是」：declined 的 Ann 名字照套、旗標 0、沒有樣本；同一批的 Kim 照學', done and row(M, 2)[3] == 0 and not prints(M, 2)
              and len(p3) == 1 and p3[0] > before and source_of(p3[0]) == 'suggestion', f'{row(M, 2)} {row(M, 3)} {p3}')
    # 3. 換代：畫面上是 declined 的 Ann（舊 sid），資料庫換成同名、可學的新一代（新 sid）→ 按舊項不學
    reset(M, 3)
    s = declined_suggestion(M, 3, 'Ann')
    if check('前置：Ann 的 declined 建議顯示中', s and s[2] == 1 and shown(vstate(), 3).get('suggestion', {}).get('sid') == s[1], str(s)):
        n = write_db_count("UPDATE ma_retranscribe_suggestion SET declined = 0, sid = 'next-generation' WHERE meeting_id = ? AND speaker_idx = 3", (M,))
        before, src = max_print_id(), sources()
        ctl('mavoice', 'apply', M, 3)
        done = applied(M, 3, 'Ann')
        check('換代（同名、改成可學、新 sid；畫面還是舊 sid）：名字照套、不學、沒有新 id', n == 1 and done and max_print_id() == before
              and sources() == src and not prints(M, 3), f'改 {n} {row(M, 3)}')
    invariant('防呆與入口')


def case_meeting_merge(M):
    """合併兩場會議（R81、案例 10）：另一場 declined 的那位句子留下、對到目標的同一位 → 目標 0、樣本刪；
    那一位的句子全部裁掉 → 目標不動；目標的第三人、來源場都不變"""
    cands = [m for (m,) in q('SELECT id FROM meetings WHERE deleted_at IS NULL AND id <> ? ORDER BY id', (M,))
             if q('SELECT count(*) FROM speakers WHERE meeting_id = ?', (m,))[0][0] >= 2]
    if not check('前置：另外兩場至少各 2 位說話者', len(cands) >= 2, str(cands)):
        return
    T, O = cands[0], cands[1]
    for trimmed in (False, True):
        reset(T, 2)
        reset(O, 2)
        win(T, 1, 'Amy', 1)
        win(T, 2, 'Bob', 1)
        win(O, 1, 'Amy', 0)   # 另一場的 Amy：不學
        win(O, 2, 'Cid', 1)
        segs = q("SELECT id, start, \"end\" FROM segments WHERE meeting_id = ? AND kind = 'final' ORDER BY seq", (O,))
        write_db("UPDATE segments SET speaker = 2 WHERE meeting_id = ? AND kind = 'final'", (O,))
        write_db('UPDATE segments SET speaker = 1 WHERE id = ?', (segs[-1][0],))   # 只有最後一句是 Amy
        # 前置：送出改名是非同步的（win 只等 3 秒、不斷言），沒寫進去時合併不會帶旗標，會被誤判成合併的錯
        ready = wait_until(lambda: (a := row(O, 1)) is not None and a[0] == 'Amy' and a[3] == 0
                           and (b := row(T, 1)) is not None and b[0] == 'Amy' and b[3] == 1
                           and (c := row(T, 2)) is not None and c[0] == 'Bob' and c[3] == 1, timeout=10)
        if not check(f'前置（合併兩場{"裁掉" if trimmed else "留下"}）：另一場 Amy 0、目標 Amy、Bob 都 1', ready,
                     f'{row(O, 1)} {row(T, 1)} {row(T, 2)}'):
            continue
        had, bob = prints(T, 1), prints(T, 2)
        o_before = q('SELECT idx, name, learn_voice FROM speakers WHERE meeting_id = ? ORDER BY idx', (O,))
        rng = f'0-{segs[-1][1] - 0.01}' if trimmed else f'0-{segs[-1][2] + 1}'
        ctl('editmeeting', T, f'merge={O}:{rng}')
        moved = wait_until(lambda: q('SELECT deleted_at FROM meetings WHERE id = ?', (O,))[0][0] is not None, timeout=30)
        amy = q("SELECT idx, learn_voice FROM speakers WHERE meeting_id = ? AND name = 'Amy'", (T,))
        if not trimmed:
            check('合併兩場、另一場不學的 Amy 句子留下：目標 Amy 0、原本的樣本刪掉', moved and bool(had) and amy and all(a[1] == 0 for a in amy)
                  and not any(prints(T, a[0]) for a in amy), f'had={had} {amy}')
        else:
            check('合併兩場、另一場的 Amy 句子全部裁掉：目標 Amy 仍 1、樣本還在', moved and bool(had) and amy and amy[0][1] == 1 and prints(T, 1) == had,
                  f'had={had} {amy} {prints(T, 1)}')
        check(f'合併兩場（{"裁掉" if trimmed else "留下"}）：目標的 Bob、來源場的說話者都不變', prints(T, 2) == bob and row(T, 2)[3] == 1
              and q('SELECT idx, name, learn_voice FROM speakers WHERE meeting_id = ? ORDER BY idx', (O,)) == o_before, f'{row(T, 2)}')
        ctl('select', T); settle(0.5)
        ctl('restoreedit', T)
        wait_until(lambda: q('SELECT deleted_at FROM meetings WHERE id = ?', (O,))[0][0] is None, timeout=30)
    invariant('合併兩場')


MUST = [   # (案例, 讓它沒作用的指令, 標籤, 一定要 FAIL 的斷言名稱片段)
    (case_merge_global_off, [('mergespeaker',)], 'mergespeaker', ['全域關：合併兩位都允許', '來源不學、目標原本有樣本']),
    (case_quality, [('malearn', 'failsource')], 'malearn failsource', ['來源紀錄寫入失敗']),
    (case_first_transcription, [('tagspeaker',)], 'tagspeaker（沒有標記）', ['首次轉錄、有標記、可學']),
    (case_no_voice, [('mavoice', 'apply')], 'mavoice apply', ['套用 declined、沒有聲音的建議']),
    (case_fingerprint_reload, [('select',)], 'select（沒有重讀）', ['指紋改變後重讀', '後來同名的 AI 建議']),
    (case_guard_entries, [('mavoice', 'applyall'), ('malearn', 'reviewyes')], 'applyall／reviewyes', ['全部套用（同一批兩筆有效）', '待確認「是」']),
    (case_meeting_merge, [('editmeeting',)], 'editmeeting merge', ['合併兩場、另一場不學的 Amy', '合併兩場、另一場的 Amy 句子全部裁掉']),
]


# ---------- 合併後補（tasks.md「VP2 合併後補的案例」、REV4-F16impl 表的右欄）：每個案例另有失效對照（POST） ----------

def emb(v):
    import struct
    return struct.pack(f'<{DIM}f', *v)


def other_meeting(M, n=2, skip=()):
    return next((m for (m,) in q('SELECT id FROM meetings WHERE deleted_at IS NULL AND id <> ? ORDER BY id', (M,))
                 if m not in skip and q('SELECT count(*) FROM speakers WHERE meeting_id = ?', (m,))[0][0] >= n), None)


def cleanup_meeting(M):
    write_db('DELETE FROM speaker_tags WHERE meeting_id = ?', (M,))
    write_db('UPDATE meetings SET speaker_check = NULL WHERE id = ?', (M,))
    write_db('DELETE FROM ma_voice_rebuild WHERE meeting_id = ?', (M,))


MERGE_SOURCES = ('manual', 'suggestion', 'tag', 'tag-risk', 'voiceprint', 'default')


def name_target(M, src, O):
    """說話者 1 用 src 的方式取名（旗標 1）；回傳名字、預期的 name_source"""
    if src == 'manual':
        win(M, 1, 'Amy', 1)
        return 'Amy', 'manual'
    if src == 'suggestion':   # AI 建議（上游的建議欄，不是 F12.15）→ 套用
        ctl('mavoice', 'suggest', M, 1, 'Amy', '00:01', '依內容猜'); settle()
        ctl('mavoice', 'apply', M, 1)
        applied(M, 1, 'Amy')
        return 'Amy', 'suggestion'
    if src in ('tag', 'tag-risk'):   # F2 標記 → applytags（同代學到 tag 樣本）；合併風險在套用之後才設
        add_tag(M, 1, 'Amy')
        ctl('applytags', M)
        wait_until(lambda: row(M, 1)[1] == 'tag', timeout=5); settle(1)
        if src == 'tag-risk':
            write_db('UPDATE meetings SET speaker_check = 0.99 WHERE id = ?', (M,))
        return 'Amy', 'tag'
    if src == 'voiceprint':   # 另一場的 Vic 有同一個聲音 → 上游聲紋比對自動帶入
        setvoice(M, 1, unit(150)); setvoice(O, 1, unit(150))
        win(O, 1, 'Vic', 1)
        ctl('mavoice', 'match', M)
        wait_until(lambda: row(M, 1)[0] == 'Vic', timeout=5); settle(0.5)
        return 'Vic', 'voiceprint'
    return row(M, 1)[0], 'default'


def case_merge_matrix(M, srcs=MERGE_SOURCES, globs=('on', 'off'), flags=(1, 0)):
    """合併說話者（案例 2）：名字來源 × 全域 × 來源的旗標。旗標一律 AND、0 就清目標樣本；
    只有全域開、兩人都 1、來源是 manual／suggestion／tag（沒有 F2 合併風險）才用合併後的聲音重學（來源 merge），
    default／voiceprint 照上游「自動帶入的名字不學」（fork design §F16.4）"""
    O = other_meeting(M)
    if not check('前置：另一場有至少 2 位說話者（自動帶入用）', O is not None):
        return
    for src in srcs:
        for glob in globs:
            for b in flags:
                reset(M, 3)
                cleanup_meeting(M)
                name, want_src = name_target(M, src, O)
                win(M, 2, 'Bob', b)
                tag = f'{src}、全域{glob}、來源旗標 {b}'
                r1 = row(M, 1)
                if not check(f'前置（{tag}）：目標 {name}（{want_src}、1）、來源 Bob（{b}）', r1[0] == name and r1[1] == want_src and r1[3] == 1
                             and row(M, 2)[0] == 'Bob' and row(M, 2)[3] == b, f'{r1} {row(M, 2)}'):
                    continue
                had = prints(M, 1)
                if glob == 'off':
                    ctl('malearn', 'global', 'off'); settle()
                before = max_print_id()
                ctl('mergespeaker', M, 2, 1)
                merged = wait_until(lambda: row(M, 2) is None, timeout=5)
                settle(0.5)
                r = row(M, 1)
                new = q('SELECT v.id, v.meeting_id, v.speaker_idx, s.source FROM voiceprints v LEFT JOIN ma_voiceprint_source s '
                        'ON s.voiceprint_id = v.id WHERE v.id > ?', (before,))
                learn = glob == 'on' and b == 1 and src in ('manual', 'suggestion', 'tag')
                ok = merged and r[3] == b and (b == 1 or not prints(M, 1))
                ok = ok and (bool(new) and all(n[1] == M and n[2] == 1 and n[3] == 'merge' for n in new) if learn else not new)
                check(f'合併矩陣：{tag} → 旗標 {b}、' + ('合併後的聲音重學（merge）' if learn else '沒有新 id') + ('' if b else '、目標樣本清掉'),
                      ok, f'merged={merged} {r} had={had} new={new}')
                ctl('malearn', 'global', 'on'); settle(0.3)
                ctl('undospeaker', M); wait_until(lambda: row(M, 2) is not None, timeout=5)
    cleanup_meeting(M)
    ctl('malearn', 'resetflags', O); settle()
    invariant('合併矩陣')


def case_quality_bounds(M):
    """品質與 id（案例 9）：整個資料庫第一份（sqlite_sequence 沒有這一列）、8 秒門檻、> 0.95 去重、第 31 份"""
    reset(M, 3)
    seq = lambda: q("SELECT seq FROM sqlite_sequence WHERE name = 'voiceprints'")
    con = sqlite3.connect(DB, timeout=10)
    try:   # 外鍵打開：來源紀錄、復原附表跟著刪（id 會從 1 開始重用）
        con.executescript('PRAGMA foreign_keys = ON; DELETE FROM speaker_undo; DELETE FROM voiceprints; '
                          "DELETE FROM sqlite_sequence WHERE name = 'voiceprints';")
    finally:
        con.close()
    check('前置：沒有任何聲紋、sqlite_sequence 沒有 voiceprints 這一列', not q('SELECT 1 FROM voiceprints') and not seq())
    setvoice(M, 1, unit(160))
    win(M, 1, 'Fir', 1)
    p = prints(M, 1)
    check('品質：整個資料庫第一份 → id 1、來源 manual、sqlite_sequence 從無到 1', row(M, 1)[0] == 'Fir' and p == [1]
          and source_of(1) == 'manual' and seq() == [(1,)], f'{row(M, 1)} {p} seq={seq()}')
    # 8 秒門檻：7.9 秒不存（名字、旗標照寫）、8 秒存
    setvoice(M, 1, unit(160), seconds=7.9)
    before = max_print_id()
    win(M, 1, 'Qa', 1)
    check('品質：7.9 秒 → 名字改好、旗標 1、沒有新 id', row(M, 1)[0] == 'Qa' and row(M, 1)[3] == 1 and max_print_id() == before
          and not prints(M, 1), str(row(M, 1)))
    setvoice(M, 1, unit(160), seconds=8)
    win(M, 1, 'Qa', 1)
    p = prints(M, 1)
    check('品質：8 秒 → 新 id、來源 manual', row(M, 1)[0] == 'Qa' and len(p) == 1 and p[0] > before and source_of(p[0]) == 'manual', str(p))
    # > 0.95 去重：說話者 2 跟 Qa 已有的那份 0.97 → 不存；0.93 → 存
    setvoice(M, 2, mix(160, 161, 0.97))
    before = max_print_id()
    win(M, 2, 'Qa', 1)
    check('品質：跟同一人既有的 0.97（> 0.95）→ 名字改好、旗標 1、沒有新 id', row(M, 2)[0] == 'Qa' and row(M, 2)[3] == 1
          and max_print_id() == before, str(row(M, 2)))
    setvoice(M, 2, mix(160, 161, 0.93))
    win(M, 2, 'Qa', 1)
    p2 = prints(M, 2)
    check('品質：0.93（≤ 0.95）→ 新 id、來源 manual', row(M, 2)[0] == 'Qa' and len(p2) == 1 and p2[0] > before and source_of(p2[0]) == 'manual', str(p2))
    # 第 31 份：Qa 補到 30 份，再學一份 → 新 id 和來源在、最舊的那份被淘汰、仍是 30 份
    pid = person('Qa')
    if not check('前置：Qa 這個人在（上面的學習有做）', pid is not None):
        return
    have = q('SELECT count(*) FROM voiceprints WHERE person_id = ?', (pid,))[0][0]
    for k in range(30 - have):
        write_db("INSERT INTO voiceprints (person_id, embedding, audio_source, meeting_id, speaker_idx, created_at) VALUES (?, ?, 'mix', NULL, NULL, 'x')",
                 (pid, emb(unit(100 + k))))
    ids = [r[0] for r in q('SELECT id FROM voiceprints WHERE person_id = ? ORDER BY id', (pid,))]
    if not check('前置：Qa 有 30 份', len(ids) == 30, str(len(ids))):
        return
    setvoice(M, 3, unit(162))
    before = max_print_id()
    win(M, 3, 'Qa', 1)
    p3 = prints(M, 3)
    after = [r[0] for r in q('SELECT id FROM voiceprints WHERE person_id = ? ORDER BY id', (pid,))]
    check('品質：第 31 份 → 新 id、來源 manual，最舊的那份被淘汰，仍是 30 份', len(p3) == 1 and p3[0] > before and source_of(p3[0]) == 'manual'
          and ids[0] not in after and len(after) == 30 and after[-1] == p3[0], f'{p3} 最舊 {ids[0]} 還在={ids[0] in after} 共 {len(after)}')
    write_db('DELETE FROM voiceprints WHERE person_id = ? AND meeting_id IS NULL', (pid,))
    invariant('品質與 id')


def case_meeting_merge_more(M):
    """合併兩場會議（案例 10）：沒有堪用的樣本（沒有聲音）的那位照樣決定 AND；新複製的說話者旗標跟著那一位、不學"""
    cands = [m for (m,) in q('SELECT id FROM meetings WHERE deleted_at IS NULL AND id <> ? ORDER BY id', (M,))
             if q('SELECT count(*) FROM speakers WHERE meeting_id = ?', (m,))[0][0] >= 2]
    if not check('前置（合併兩場補）：另外兩場至少各 2 位說話者', len(cands) >= 2, str(cands)):
        return
    T, O = cands[0], cands[1]
    for flag in (0, 1):
        reset(T, 2)
        reset(O, 2)
        win(T, 1, 'Amy', 1)
        win(T, 2, 'Bob', 1)
        new_name = 'Dan' if flag == 0 else 'Eve'
        # 另一場的兩位用沒人用過的聲音（不然可能被防呆擋下、名字沒改）
        setvoice(O, 1, unit(170)); setvoice(O, 2, unit(171))
        win(O, 1, 'Amy', flag)
        win(O, 2, new_name, flag)
        write_db('UPDATE speakers SET embedding = NULL, speech_seconds = 0 WHERE meeting_id = ? AND idx = 1', (O,))   # 沒有堪用的樣本
        o_rows = q('SELECT idx, name, learn_voice, embedding IS NULL FROM speakers WHERE meeting_id = ? ORDER BY idx', (O,))
        if not check(f'前置（合併兩場補，旗標 {flag}）：另一場是 Amy（{flag}、沒有聲音）、{new_name}（{flag}）；目標 Amy、Bob 都 1',
                     o_rows[:2] == [(1, 'Amy', flag, 1), (2, new_name, flag, 0)] and row(T, 1)[0] == 'Amy' and row(T, 1)[3] == 1
                     and row(T, 2)[0] == 'Bob', f'{o_rows} {row(T, 1)} {row(T, 2)}'):
            continue
        segs = q("SELECT id, start, \"end\" FROM segments WHERE meeting_id = ? AND kind = 'final' ORDER BY seq", (O,))
        write_db("UPDATE segments SET speaker = 2 WHERE meeting_id = ? AND kind = 'final'", (O,))
        write_db('UPDATE segments SET speaker = 1 WHERE id = ?', (segs[-1][0],))
        had, bob = prints(T, 1), prints(T, 2)
        before = max_print_id()
        ctl('editmeeting', T, f'merge={O}:0-{segs[-1][2] + 1}')
        moved = wait_until(lambda: q('SELECT deleted_at FROM meetings WHERE id = ?', (O,))[0][0] is not None, timeout=30)
        settle(0.5)
        amy = q("SELECT idx, learn_voice FROM speakers WHERE meeting_id = ? AND name = 'Amy'", (T,))
        copied = q('SELECT idx, learn_voice, name_source FROM speakers WHERE meeting_id = ? AND name = ?', (T, new_name))
        if flag == 0:
            check('合併兩場（補）：另一場不學、沒有聲音的 Amy 句子留下 → 目標 Amy 0、原本的樣本刪掉', moved and bool(had)
                  and amy and all(a[1] == 0 for a in amy) and not any(prints(T, a[0]) for a in amy), f'moved={moved} had={had} {amy}')
        else:
            check('合併兩場（補）：另一場可學、沒有聲音的 Amy → 目標 Amy 仍 1、樣本原樣', moved and bool(had) and amy and amy[0][1] == 1
                  and prints(T, amy[0][0]) == had, f'moved={moved} had={had} {amy}')
        check(f'合併兩場（補）：新複製的 {new_name} 是新的編號、旗標 {flag}、沒有樣本；目標的 Bob 不變、沒有新 id', moved and len(copied) == 1
              and copied[0][0] > 2 and copied[0][1] == flag and not prints(T, copied[0][0]) and prints(T, 2) == bob
              and max_print_id() == before, f'{copied} bob={prints(T, 2)}')
        ctl('select', T); settle(0.5)
        ctl('restoreedit', T)
        wait_until(lambda: q('SELECT deleted_at FROM meetings WHERE id = ?', (O,))[0][0] is None, timeout=30)
    invariant('合併兩場（補）')


def pending_row(M):
    r = q('SELECT op_id, fingerprint, payload FROM ma_retranscribe_pending WHERE meeting_id = ?', (M,))
    return r[0] if r else None


def case_restore_old_callback(M):
    """還原編輯前（案例 5）：重新轉錄 A 存檔後還沒完成 → 編輯會議（pending 失效）→ 還原（放回 pending、新的 op_id）
    → 才送 A 的完成：A 只認領自己的標記佇列，不消耗還原後的 pending；之後復原入口照常認領"""
    reset(M, 3)
    win(M, 1, 'Amy', 1)
    win(M, 2, 'Bob', 1)
    v = {i: unit((M * 10 + i) % DIM) for i in (1, 2, 3)}
    a = run_retranscribe(M, {'map': {'1': 2, '2': 1}, 'vectors': {'1': v[2], '2': v[1], '3': v[3]}, 'skipComplete': True}, 'restore-A')
    pa, ra = pending_row(M), rebuild_row(M)
    if not check('前置（還原）：A 存檔提交、沒走完成，pending 有 A 的 op_id、操作紀錄在', a.get('saved') is True and a.get('completed') is False
                 and pa and pa[0] and ra is not None and ra[0] == pa[0], f'{a} {pa} {ra}'):
        return
    end = q('SELECT max("end") FROM segments WHERE meeting_id = ?', (M,))[0][0]
    ctl('editmeeting', M, f'keep=0-{end}')
    edited = wait_until(lambda: q('SELECT 1 FROM meeting_edits WHERE meeting_id = ?', (M,)) and pending_row(M) is None, timeout=30)
    ctl('select', M); settle(0.5)
    ctl('restoreedit', M)
    restored = wait_until(lambda: not q('SELECT 1 FROM meeting_edits WHERE meeting_id = ?', (M,)) and pending_row(M) is not None, timeout=30)
    pr = pending_row(M)
    check('還原後：pending 放回、內容相同、op_id 是新的', edited and restored and pr and pr[0] and pr[0] != pa[0] and pr[1:] == pa[1:],
          f'edited={edited} restored={restored} {pa and pa[0]} → {pr and pr[0]}')
    if not pr:
        return
    before, src = max_print_id(), sources()
    ctl('mavoice', 'complete', M, a['receipt'], a['attempt'])
    ran = wait_until(lambda: rebuild_row(M) is None, timeout=5)
    settle(0.5)
    check('還原前開始的 A 的回呼：有跑（認領了自己的標記佇列），還原後的 pending 逐字不變、沒有新 id、來源不變',
          ran and pending_row(M) == pr and max_print_id() == before and sources() == src, f'ran={ran} {pending_row(M)}')
    ctl('mavoice', 'retranscribe-retry', M)
    done = wait_until(lambda: pending_row(M) is None, timeout=10)
    relearned = q("SELECT v.id FROM voiceprints v JOIN ma_voiceprint_source s ON s.voiceprint_id = v.id WHERE v.meeting_id = ? AND v.id > ? "
                  "AND s.source = 'retranscribe'", (M, before))
    check('復原入口認領還原後的 pending：消耗、Amy、Bob 照新聲音重學（來源 retranscribe）', done and len(relearned) == 2, f'{relearned}')
    invariant('還原後的舊回呼')


NV_WHY, NV_ENTRY, NV_LANG, NV_SRC = ('null', 'short', 'zero'), ('apply', 'applyall', 'reviewyes'), ('zh', 'en', 'ja'), ('manual', 'suggestion', 'voiceprint')
# L9 直交表（fork design §F16.9 第 15 項）：9 組裡任兩個條件的每一種組合都至少出現一次
NO_VOICE = [(NV_WHY[i], NV_ENTRY[j], NV_LANG[(i + j) % 3], NV_SRC[(i + 2 * j) % 3]) for i in range(3) for j in range(3)]


def declined_from(M, idx, name, src, O):
    """說話者 idx 用 src 的方式得到名字 name，再改成不學（旗標 0）。設定用的指令一律真的送（失效對照只讓入口沒作用）"""
    if src == 'manual':
        win(M, idx, name, 0)
        return
    if src == 'suggestion':   # 套用 AI 建議（name_source suggestion）→ 人物頁「不要用這場」
        _ctl_real('mavoice', 'suggest', M, idx, name, '00:01', '依內容猜'); settle()
        _ctl_real('mavoice', 'apply', M, idx)
        applied(M, idx, name)
    else:   # 另一場的 name 有同一個聲音 → 聲紋比對自動帶入（name_source voiceprint）→ 人物頁「不要用這場」
        setvoice(O, 1, unit((M * 10 + idx) % DIM))
        win(O, 1, name, 1)
        _ctl_real('mavoice', 'match', M)
        wait_until(lambda: row(M, idx)[0] == name and row(M, idx)[1] == 'voiceprint', timeout=5)
        _ctl_real('malearn', 'resetflags', O); settle()
    if row(M, idx)[2] is not None:
        _ctl_real('meetingvoice', row(M, idx)[2], M, 'off')
        wait_until(lambda: row(M, idx)[3] == 0, timeout=5)


def case_no_voice_more(M, variants=NO_VOICE):
    """沒有聲音的建議（案例 5）：沒有聲音的原因 × 入口 × 會議語言 × 原本的名字來源（L9，兩兩組合）：declined 的套用一律不學"""
    lang0 = q('SELECT language FROM meetings WHERE id = ?', (M,))[0][0]
    O = other_meeting(M)
    for why, entry, lang, src in variants:
        tag = f'{why}、{entry}、{lang}、{src}'
        reset(M, 3)
        _ctl_real('select', M); settle(0.5)
        if lang != q('SELECT language FROM meetings WHERE id = ?', (M,))[0][0]:
            _ctl_real('language', M, lang)
            wait_until(lambda: q('SELECT language FROM meetings WHERE id = ?', (M,))[0][0] == lang, timeout=5)
        declined_from(M, 3, 'Ned', src, O)
        r0 = row(M, 3)
        if not check(f'前置（沒有聲音補 {tag}）：Ned（{src}、0）', r0[0] == 'Ned' and r0[1] == src and r0[3] == 0, str(r0)):
            continue
        vectors = {str(i): unit((M * 10 + i) % DIM) for i in (1, 2)}
        vectors['3'] = unit(203)
        retranscribe(M, {'vectors': vectors})
        s = suggestion_of(M, 3)
        if not check(f'前置（沒有聲音補 {tag}）：Ned 是 declined 的建議、會議語言 {lang}', s and s[0] == 'Ned' and s[2] == 1
                     and q('SELECT language FROM meetings WHERE id = ?', (M,))[0][0] == lang, str(s)):
            continue
        if why == 'null':
            write_db('UPDATE speakers SET embedding = NULL WHERE meeting_id = ? AND idx = 3', (M,))
            write_db('UPDATE ma_retranscribe_suggestion SET speaker_hash = NULL, fingerprint = ? WHERE meeting_id = ? AND speaker_idx = 3', (fingerprint_now(M), M))
        elif why == 'short':
            write_db('UPDATE speakers SET speech_seconds = 3 WHERE meeting_id = ? AND idx = 3', (M,))
        else:
            import hashlib
            zero = emb([0.0] * DIM)
            write_db('UPDATE speakers SET embedding = ? WHERE meeting_id = ? AND idx = 3', (zero, M))
            write_db('UPDATE ma_retranscribe_suggestion SET speaker_hash = ? WHERE meeting_id = ? AND speaker_idx = 3', (hashlib.sha256(zero).hexdigest(), M))
        reload_detail(M)
        st = vstate()
        if not check(f'前置（沒有聲音補 {tag}）：畫面上仍有這一項', shown(st, 3).get('suggestion', {}).get('sid') == suggestion_of(M, 3)[1],
                     f'{suggestion_of(M, 3)} {shown(st, 3)}'):
            continue
        before, src_rows = max_print_id(), sources()
        if entry == 'apply':
            ctl('mavoice', 'apply', M, 3)
        elif entry == 'applyall':
            ctl('mavoice', 'applyall', M)
        else:
            ctl('malearn', 'reviewyes', M, '3')
        done = applied(M, 3, 'Ned')
        check(f'沒有聲音補結果（{tag}）：名字照套、旗標 0、沒有新 id、來源不變', done and row(M, 3)[3] == 0 and max_print_id() == before
              and sources() == src_rows and not prints(M, 3), str(row(M, 3)))
    _ctl_real('select', M); settle(0.5)
    _ctl_real('language', M, lang0)
    wait_until(lambda: q('SELECT language FROM meetings WHERE id = ?', (M,))[0][0] == lang0, timeout=5)
    invariant('沒有聲音的建議（補）')


def two_declined(M, extra=None):
    """說話者 2（Ann）、3（Cat）都取名、不學，重新轉錄換掉兩位的聲音 → 兩筆 declined 的建議"""
    win(M, 2, 'Ann', 0)
    win(M, 3, 'Cat', 0)
    retranscribe(M, {'vectors': {'1': unit((M * 10 + 1) % DIM), '2': unit(202), '3': unit(203)}, **(extra or {})})
    return suggestion_of(M, 2), suggestion_of(M, 3)


def sug_cols(M, idx):
    return q('SELECT suggested_name, suggestion_reason, suggestion_time FROM speakers WHERE meeting_id = ? AND idx = ?', (M, idx))[0]


def case_fingerprint_more(M):
    """整場指紋改變（案例 5）：有記那一位聲音雜湊的建議，別人換了聲音仍保留；更多編輯方式（合併說話者）；
    保留後來的建議：同名的聲紋建議（時間空、原因不同）、別的會議語言；載入時序（還沒打開這場就換了指紋）"""
    lang0 = q('SELECT language FROM meetings WHERE id = ?', (M,))[0][0]
    # 1. 雜湊仍相同 → 保留；同一次重讀裡沒有雜湊的那一筆照整場指紋撤下（證明真的重讀了）
    reset(M, 3)
    s2, s3 = two_declined(M)
    if check('前置（指紋補 1）：Ann、Cat 都是 declined 的建議、都有雜湊', s2 and s3 and s2[3] and s3[3], f'{s2} {s3}'):
        write_db('UPDATE ma_retranscribe_suggestion SET speaker_hash = NULL, fingerprint = ? WHERE meeting_id = ? AND speaker_idx = 2', (fingerprint_now(M), M))
        write_db('UPDATE speakers SET embedding = ? WHERE meeting_id = ? AND idx = 1', (emb(unit(207)), M))
        reload_detail(M)
        st = vstate()
        check('指紋補 1：別人換了聲音、重讀 → Cat（有雜湊、雜湊相同）的建議和畫面都保留；Ann（沒有雜湊）撤下',
              suggestion_of(M, 3) == s3 and sug_cols(M, 3)[0] == 'Cat' and shown(st, 3).get('suggestion', {}).get('sid') == s3[1]
              and suggestion_of(M, 2) is None and sug_cols(M, 2)[0] is None and not shown(st, 2).get('suggestion'),
              f'{suggestion_of(M, 3)} {sug_cols(M, 3)} {suggestion_of(M, 2)} {sug_cols(M, 2)}')
    # 2. 更多編輯方式：合併說話者 1 到 2（說話者 2 的聲音、整場指紋都變）→ 沒有雜湊的 Cat 撤下
    reset(M, 3)
    s2, s3 = two_declined(M)
    if check('前置（指紋補 2）：Cat 是 declined 的建議', s3 and s3[0] == 'Cat', str(s3)):
        write_db('UPDATE ma_retranscribe_suggestion SET speaker_hash = NULL, fingerprint = ? WHERE meeting_id = ? AND speaker_idx = 3', (fingerprint_now(M), M))
        ctl('mergespeaker', M, 1, 2)
        merged = wait_until(lambda: row(M, 1) is None, timeout=5)
        reload_detail(M)
        check('指紋補 2：合併說話者讓整場指紋改變 → Cat 的建議、建議欄、畫面都撤下', merged and suggestion_of(M, 3) is None
              and sug_cols(M, 3)[0] is None and not shown(vstate(), 3).get('suggestion'), f'merged={merged} {suggestion_of(M, 3)} {sug_cols(M, 3)}')
        ctl('undospeaker', M); wait_until(lambda: row(M, 1) is not None, timeout=5)
    # 3. 別的會議語言：中文寫的原因，會議改成英文後撤下照樣清建議欄；同名的聲紋建議（原因不同、時間空）保留
    reset(M, 3)
    s2, s3 = two_declined(M)
    if check('前置（指紋補 3）：Ann、Cat 是 declined 的建議', s2 and s3, f'{s2} {s3}'):
        for i in (2, 3):
            write_db('UPDATE ma_retranscribe_suggestion SET speaker_hash = NULL, fingerprint = ? WHERE meeting_id = ? AND speaker_idx = ?', (fingerprint_now(M), M, i))
        write_db("UPDATE speakers SET suggestion_reason = '聲音像 Cat（82%）' WHERE meeting_id = ? AND idx = 3", (M,))   # 後來的聲紋建議
        ctl('select', M); settle(0.5)
        ctl('language', M, 'en' if lang0 != 'en' else 'ja')
        wait_until(lambda: q('SELECT language FROM meetings WHERE id = ?', (M,))[0][0] != lang0, timeout=5)
        write_db('UPDATE speakers SET embedding = ? WHERE meeting_id = ? AND idx = 1', (emb(unit(208)), M))
        reload_detail(M)
        st = vstate()
        check('指紋補 3：會議語言換了 → 原本語言寫的 Ann 建議欄照樣清；Cat 換成同名的聲紋建議 → 建議欄保留、附表那一筆撤下',
              suggestion_of(M, 2) is None and sug_cols(M, 2)[0] is None and suggestion_of(M, 3) is None
              and sug_cols(M, 3)[:2] == ('Cat', '聲音像 Cat（82%）') and shown(st, 3).get('suggestion', {}).get('name') == 'Cat',
              f'{sug_cols(M, 2)} {sug_cols(M, 3)} {shown(st, 3).get("suggestion")}')
        ctl('select', M); settle(0.5)
        ctl('language', M, lang0)
        wait_until(lambda: q('SELECT language FROM meetings WHERE id = ?', (M,))[0][0] == lang0, timeout=5)
    # 4. 載入時序：轉錄完還沒打開這場（noselect）就換了指紋 → 第一次打開時撤下，從來沒顯示過
    reset(M, 3)
    O = other_meeting(M)
    win(M, 2, 'Ann', 0)
    win(M, 3, 'Cat', 0)
    ctl('select', O); settle(0.5)
    retranscribe(M, {'vectors': {'1': unit((M * 10 + 1) % DIM), '2': unit(202), '3': unit(203)}, 'noselect': True})
    s3 = suggestion_of(M, 3)
    if check('前置（指紋補 4）：建議存好、這場還沒打開', s3 and vstate().get('meeting') == O, f'{s3} {vstate().get("meeting")}'):
        write_db('UPDATE ma_retranscribe_suggestion SET speaker_hash = NULL WHERE meeting_id = ? AND speaker_idx = 3', (M,))
        write_db('UPDATE speakers SET embedding = ? WHERE meeting_id = ? AND idx = 1', (emb(unit(209)), M))
        ctl('select', M); settle(0.8)
        check('指紋補 4：第一次打開這場 → Cat 的建議、建議欄撤下、畫面上沒有', suggestion_of(M, 3) is None and sug_cols(M, 3)[0] is None
              and vstate().get('meeting') == M and not shown(vstate(), 3).get('suggestion'), f'{suggestion_of(M, 3)} {sug_cols(M, 3)}')
    invariant('指紋改變（補）')


GUARD_VARIANTS = ('valid', 'withdrawn', 'voice-changed', 'declined-replaced', 'declined-then-learnable')


def case_guard_matrix(M, entries=('apply', 'applyall', 'reviewyes'), variants=GUARD_VARIANTS, extra=True):
    """F12.15 建議經過防呆（案例 5，REV5-F16spec）：五種情況 × 三個入口。Zoe 的新聲音像 Ben（0.95）→ 擋下 → 等待期間的變化 → 仍要存"""
    kb = (M * 10 + 1) % DIM
    runs = [(e, v) for e in entries for v in variants] + ([('apply', 'voiceprint-source')] if extra else [])
    for entry, variant in runs:
        reset(M, 3)
        win(M, 1, 'Ben', 1)
        declined = variant == 'declined-then-learnable'
        win(M, 2, 'Zoe', 0 if declined else 1)
        retranscribe(M, {'vectors': {'1': unit(kb), '2': mix(kb, 233), '3': unit(230)}})
        s2 = suggestion_of(M, 2)
        tag = f'{entry}、{variant}'
        if not check(f'前置（防呆矩陣 {tag}）：Zoe 的建議、declined {int(declined)}', s2 and s2[0] == 'Zoe' and s2[2] == int(declined), str(s2)):
            continue
        if variant == 'voiceprint-source':   # 原本是聲紋自動帶入的說話者（name_source voiceprint）
            write_db("UPDATE speakers SET name = 'Ben', name_source = 'voiceprint', person_id = ? WHERE meeting_id = ? AND idx = 2", (person('Ben'), M))
            reload_detail(M)
        flag0 = row(M, 2)[3]
        if entry == 'apply':
            ctl('mavoice', 'apply', M, 2)
        elif entry == 'applyall':
            ctl('mavoice', 'applyall', M)
        else:
            ctl('malearn', 'reviewyes', M, '2')
        held = wait_until(lambda: any(g['idx'] == 2 and g['meetingId'] == M for g in vstate().get('guard', [])), timeout=5)
        if not check(f'前置（防呆矩陣擋下 {tag}）：擋下、名字沒改', held and row(M, 2)[0] != 'Zoe', str(row(M, 2))):
            ctl('mavoice', 'choose', 'cancel')
            continue
        n = 1
        if variant == 'withdrawn':
            n = write_db_count('DELETE FROM ma_retranscribe_suggestion WHERE meeting_id = ? AND speaker_idx = 2', (M,))
        elif variant == 'voice-changed':   # 等待期間外部重建換了聲音
            n = write_db_count('UPDATE speakers SET embedding = ? WHERE meeting_id = ? AND idx = 2', (emb(unit(234)), M))
        elif variant == 'declined-replaced':   # 等待期間重新轉錄：同編號同名、declined 的 B 取代 A
            n = write_db_count("UPDATE ma_retranscribe_suggestion SET declined = 1, sid = 'B-' || sid WHERE meeting_id = ? AND speaker_idx = 2", (M,))
        elif variant == 'declined-then-learnable':   # 原本 declined，之後換成可學的列
            n = write_db_count("UPDATE ma_retranscribe_suggestion SET declined = 0, sid = 'L-' || sid WHERE meeting_id = ? AND speaker_idx = 2", (M,))
        before, src = max_print_id(), sources()
        ctl('mavoice', 'choose', 'keep')
        done = applied(M, 2, 'Zoe')
        r = row(M, 2)
        p = prints(M, 2)
        if variant in ('valid', 'voiceprint-source'):
            ok = done and r[3] == 1 and len(p) == 1 and p[0] > before and source_of(p[0]) == 'suggestion' \
                and q('SELECT warned FROM ma_voiceprint_source WHERE voiceprint_id = ?', (p[0],))[0][0] == 1
            what = '學（來源 suggestion、記「提醒過」）'
        else:
            want_flag = 0 if declined else flag0
            ok = n == 1 and done and r[3] == want_flag and max_print_id() == before and sources() == src and not p
            what = f'不學、旗標 {want_flag}、沒有新 id'
        check(f'防呆矩陣結果（{tag}）：仍要存 → 名字套上、{what}', ok, f'改 {n} done={done} {r} {p}')
    invariant('防呆矩陣')


case_guard_matrix.trial = lambda M: case_guard_matrix(M, entries=('applyall',), extra=False)


def opened(M, idx):
    path = OUT / f'opened-{M}-{idx}-{time.time_ns()}.json'
    _ctl_real('malearn', 'opened', M, idx, path)
    wait_until(path.exists, timeout=5)
    return json.loads(path.read_text()) if path.exists() else {}


def case_rename_window(M):
    """改名視窗（案例 1；看得到的勾選狀態留給場次 9）：取消後再開記新的顯示值；換場、換人之後的舊視窗不當成明確的選擇"""
    reset(M, 3)
    win(M, 1, 'Amy', 1)
    ctl('malearn', 'open', M, 1)       # 這次顯示 1
    rec = opened(M, 1)
    ctl('malearn', 'cancel', M, 1)
    gone = opened(M, 1)
    check('改名視窗：打開時記下顯示 1，按取消後這次的紀錄清掉', rec.get('open') is True and rec.get('shown') is True and gone.get('open') is False,
          f'{rec} → {gone}')
    ctl('meetingvoice', row(M, 1)[2], M, 'off')
    wait_until(lambda: row(M, 1)[3] == 0, timeout=5)
    reload_detail(M)
    ctl('malearn', 'open', M, 1)       # 再開：顯示 0
    before = max_print_id()
    ctl('malearn', 'submit', M, 1, 'Amy', 1)   # 從 0 勾成 1：明確打開
    learned = wait_until(lambda: row(M, 1)[3] == 1 and prints(M, 1), timeout=5)
    p = prints(M, 1)
    check('改名視窗：取消後資料庫改成 0、再開（顯示 0）勾上 → 明確打開、學到新 id', learned and p and p[0] > before and source_of(p[0]) == 'manual',
          f'{row(M, 1)} {p}')
    # 換場：在 M 的說話者 1 打開（顯示 1），換到 N 的說話者 1 送出「不學」→ 不是這一場的視窗，不當成明確關掉
    N = other_meeting(M)
    reset(N, 2)
    win(N, 1, 'Wil', 1)
    ctl('malearn', 'open', M, 1)
    ctl('malearn', 'submitas', M, 1, N, 1, 'Wil', 0)
    settle(1)
    check('改名視窗：換場後的舊視窗送出 0 → 不當成明確關掉（Wil 仍 1、樣本還在）', row(N, 1)[0] == 'Wil' and row(N, 1)[3] == 1 and prints(N, 1),
          f'{row(N, 1)} {prints(N, 1)}')
    ctl('malearn', 'open', N, 1)
    ctl('malearn', 'submitas', N, 1, N, 1, 'Wil', 0)
    off = wait_until(lambda: row(N, 1)[3] == 0, timeout=5)
    check('改名視窗：同一場、同一位的視窗送出 0 → 明確關掉（對照）', off and not prints(N, 1), str(row(N, 1)))
    # 換人：在 M 的說話者 1 打開，送到說話者 2 → 不當成明確的選擇
    win(M, 2, 'Bob', 1)
    ctl('malearn', 'open', M, 1)
    ctl('malearn', 'submitas', M, 1, M, 2, 'Bob', 0)
    settle(1)
    check('改名視窗：別位的視窗送出 0 → 不當成明確關掉（Bob 仍 1）', row(M, 2)[0] == 'Bob' and row(M, 2)[3] == 1 and prints(M, 2), str(row(M, 2)))
    ctl('malearn', 'resetflags', N); settle()
    invariant('改名視窗')


# 防呆取消時規格承諾逐筆不變的表（True：只取這場）；每張表全部欄位、排序穩定（REV-VP2post P2-4）
GUARD_TABLES = (('speakers', True), ('voiceprints', False), ('ma_voiceprint_source', False), ('people', False),
                ('ma_retranscribe_pending', True), ('ma_voice_rebuild', True), ('speaker_undo', True), ('ma_speaker_undo_extra', True),
                ('ma_retranscribe_suggestion', True), ('ma_meeting_edit_rejects', True), ('speaker_tags', True))


def guard_snapshot(M):
    return {t: sorted(q(f'SELECT * FROM "{t}"' + (' WHERE meeting_id = ?' if mine else ''), (M,) if mine else ()), key=repr)
            for t, mine in GUARD_TABLES}


def case_guard_cancel(M):
    """防呆的取消（案例 1）：擋下後按取消 → 說話者、聲紋、來源、F12.15 pending、標記佇列、復原（含附表）、人物、建議逐筆不變"""
    reset(M, 3)
    win(M, 1, 'Amy', 1)
    setvoice(M, 3, unit(200)); win(M, 3, 'Ben', 1)
    v = {i: unit((M * 10 + i) % DIM) for i in (1, 2)}
    add_tag(M, 2, 'Tia')   # 標記佇列要有候選
    a = run_retranscribe(M, {'vectors': {'1': v[1], '2': v[2]}, 'skipComplete': True}, 'guard-cancel')   # 留下 pending、標記佇列
    seg = q("SELECT id FROM segments WHERE meeting_id = ? AND kind = 'final' AND speaker IS NOT NULL ORDER BY seq DESC LIMIT 1", (M,))
    if seg:   # 復原紀錄（「這句是誰說的」→ 新的說話者）：留下 speaker_undo 和附表；最後復原回去
        ctl('reassign', M, 'new', seg[0][0])
        wait_until(lambda: q('SELECT 1 FROM speaker_undo WHERE meeting_id = ?', (M,)), timeout=5)
    write_db('UPDATE speakers SET embedding = ?, speech_seconds = 30 WHERE meeting_id = ? AND idx = 2', (emb(v[1]), M))   # 說話者 2 的聲音跟 Amy 一樣
    rb = rebuild_row(M)
    own_sources = q('SELECT s.* FROM ma_voiceprint_source s JOIN voiceprints v ON v.id = s.voiceprint_id WHERE v.meeting_id = ?', (M,))
    if not check('前置（防呆取消）：有 pending、標記佇列（候選 Tia）、復原紀錄和附表、這場的聲紋和來源紀錄',
                 a.get('saved') and pending_row(M) and rb is not None and 'Tia' in (rb[2] or '')
                 and q('SELECT 1 FROM speaker_undo WHERE meeting_id = ?', (M,)) and q('SELECT 1 FROM ma_speaker_undo_extra WHERE meeting_id = ?', (M,))
                 and own_sources, f'{a} {pending_row(M)} {rb} sources={len(own_sources)}'):
        return
    for label, start in (('名字選單', lambda: ctl('mavoice', 'rename', M, 2, 'Ben')),
                         ('改名視窗勾上', lambda: (ctl('malearn', 'open', M, 2), ctl('malearn', 'submit', M, 2, 'Ben', 1)))):
        snap = guard_snapshot(M)
        start()
        held = wait_until(lambda: any(g['idx'] == 2 and g['meetingId'] == M for g in vstate().get('guard', [])), timeout=5)
        ctl('mavoice', 'choose', 'cancel')
        cleared = wait_until(lambda: not vstate().get('guard'), timeout=5)
        settle(0.5)
        after = guard_snapshot(M)
        diff = [t for t in snap if snap[t] != after[t]]
        check(f'防呆取消（{label}）：擋下 → 取消 → 防呆清單清空，說話者、聲紋、來源、pending、標記佇列、復原、人物、建議逐筆不變',
              held and cleared and not diff, f'held={held} cleared={cleared} 不同的表 {diff}')
    ctl('mavoice', 'retranscribe-retry', M); settle()
    if seg:
        _ctl_real('undospeaker', M); settle(1)   # 「這句是誰說的」復原回去（失效對照時也要做，不留新的說話者給後面的案例）
    cleanup_meeting(M)
    invariant('防呆取消')


# ---------- KEEP0：重建後名字沒沿用時保守保留「不學」（fork design §F16.3、§F16.9 第 16 項、DF21） ----------

KEEP0_LAYOUT = [(f'a{i}', 10, 1) for i in range(6)] + [(f'd{i}', 10, 2) for i in range(8)] + [('n0', 5, 2)] + [(f'c{i}', 10, 3) for i in range(4)]


def keep0_setup(K):
    """K 的句子換成固定的格子：Amy（1、學）60 秒、Dan（2、不學）80 秒＋5 秒短句 n0、說話者 3（預設）40 秒。回傳 標籤 → (句子 id, 開始, 結束)"""
    write_db('DELETE FROM segments WHERE meeting_id = ?', (K,))
    write_db('DELETE FROM speaker_tags WHERE meeting_id = ?', (K,))
    write_db('DELETE FROM speakers WHERE meeting_id = ? AND idx > 3', (K,))
    for i in (1, 2, 3):
        write_db('INSERT OR IGNORE INTO speakers (meeting_id, idx, name) VALUES (?, ?, ?)', (K, i, f'Speaker {i}'))
    t, out = 0.0, {}
    for seq, (label, dur, spk) in enumerate(KEEP0_LAYOUT):
        write_db("INSERT INTO segments (meeting_id, seq, start, \"end\", text, speaker, kind) VALUES (?, ?, ?, ?, 'x', ?, 'final')", (K, seq, t, t + dur, spk))
        out[label] = (q('SELECT max(id) FROM segments WHERE meeting_id = ?', (K,))[0][0], t, t + dur)
        t += dur
    reset(K, 3)
    for idx, name, learn in ((1, 'Amy', 1), (2, 'Dan', 0)):   # 設定用的改名一律真的送（失效對照只讓關鍵動作沒作用）
        _ctl_real('malearn', 'open', K, idx)
        _ctl_real('malearn', 'submit', K, idx, name, learn)
        wait_until(lambda: (r := row(K, idx)) is not None and r[0] == name and r[3] == learn, timeout=3)
    return out


def keep0_rediarize(K, segs, groups, tag=None):
    """注入合成分群（新標籤 → 舊句子標籤），跑真的重新辨識工作；回傳 舊句子標籤 → 重建後那句的說話者列"""
    turns = [[new, segs[l][1], segs[l][2]] for new, labels in groups.items() for l in labels]
    vectors = {str(n): unit(170 + n) for n in groups}
    spec = OUT / f'keep0-{K}-{time.time_ns()}.json'
    spec.write_text(json.dumps({'turns': sorted(turns, key=lambda x: x[1]), 'vectors': vectors, 'seconds': {k: 30 for k in vectors}}))
    if tag:
        add_tag_at(K, segs[tag][1], segs[tag][2], 'Tia')
    prev = last_job(K, 'rediarize')
    ctl('malearn', 'rediarize', K, spec)
    status = wait_job(K, 'rediarize', prev)
    settle(1)
    who = {}
    for label, (sid, _, _) in segs.items():
        sp = q('SELECT speaker FROM segments WHERE id = ?', (sid,))
        who[label] = (sp[0][0], row(K, sp[0][0])) if sp and sp[0][0] else (None, None)
    return status, who


def add_tag_at(M, start, end, name):
    ctl('tagspeaker', 'add', M, start, end, name)
    return wait_until(lambda: q('SELECT 1 FROM speaker_tags WHERE meeting_id = ? AND name = ?', (M, name)), timeout=5)


def keep0_meeting(M):
    return other_meeting(M, n=2)


def case_keep0(M):
    """KEEP0（重新辨識）：拆成兩群、合成一群、短句、一半、名字沿用的、標記套上的、別場不變"""
    K = keep0_meeting(M)
    if not check('前置（KEEP0）：有另一場會議', K is not None):
        return
    other = q('SELECT idx, name, learn_voice FROM speakers WHERE meeting_id = ? ORDER BY idx', (M,))
    split = {1: [f'a{i}' for i in range(6)], 2: ['d0', 'd1', 'd2', 'd3', 'n0'], 4: ['d4', 'd5', 'd6', 'd7'], 3: [f'c{i}' for i in range(4)]}
    cases = [
        ('拆成兩群', split, None, 'd4', 'default', 0, 'd0'),
        ('兩群合成一群（Dan 57.9%，名字不沿用）', {1: [f'a{i}' for i in range(6)], 2: ['d0', 'd1', 'd2', 'd3', 'd4', 'n0', 'c0', 'c1', 'c2', 'c3'],
                                         4: ['d5', 'd6', 'd7']}, None, 'c0', 'default', 0, None),
        ('短句雜訊（5 秒）不觸發', {1: [f'a{i}' for i in range(6)], 2: [f'd{i}' for i in range(8)], 4: ['n0'], 3: [f'c{i}' for i in range(4)]},
         None, 'n0', 'default', 1, 'd0'),
        ('剛好一半不觸發', {1: [f'a{i}' for i in range(6)], 2: ['d0', 'd1', 'd2', 'd3', 'c0', 'c1', 'c2', 'c3'], 4: ['d4', 'd5', 'd6', 'd7', 'n0']},
         None, 'c0', 'default', 1, 'd4'),
        ('名字沿用的不動（Amy 66.7%、Dan 33.3%）', {1: [f'a{i}' for i in range(6)] + ['d0', 'd1', 'd2'], 2: ['d3', 'd4', 'd5', 'd6', 'd7', 'n0'],
                                         3: [f'c{i}' for i in range(4)]}, None, 'd0', 'manual', 1, 'd3'),
        ('標記套上的不受影響', split, 'd5', 'd4', 'tag', 1, 'd0'),
    ]
    for label, groups, tag, probe, want_src, want_flag, dan_probe in cases:
        segs = keep0_setup(K)
        if not check(f'前置（KEEP0 {label}）：Amy 1、Dan 0', row(K, 1)[:1] == ('Amy',) and row(K, 1)[3] == 1 and row(K, 2)[0] == 'Dan' and row(K, 2)[3] == 0,
                     f'{row(K, 1)} {row(K, 2)}'):
            continue
        status, who = keep0_rediarize(K, segs, groups, tag)
        idx, r = who.get(probe, (None, None))
        dan_ok = dan_probe is None or (who[dan_probe][1] and who[dan_probe][1][0] == 'Dan' and who[dan_probe][1][3] == 0)
        amy = next((w[1] for l, w in who.items() if l.startswith('a') and w[1]), None)
        ok = status == 'done' and r is not None and r[1] == want_src and r[3] == want_flag and dan_ok and amy and amy[3] == 1
        ok = ok and (want_flag == 1 or not prints(K, idx))
        if dan_probe and want_src != 'manual':
            ok = ok and idx != who[dan_probe][0]   # 是另外一位（不是沿用 Dan 的那位）
        check(f'KEEP0 結果（{label}）：{probe} 那句的說話者 {want_src}、旗標 {want_flag}' + ('、沒有聲紋' if want_flag == 0 else '') + '；Dan、Amy 照沿用',
              ok, f'{status} {probe}→{idx} {r} Dan={who.get(dan_probe or "d0")} Amy={amy}')
        invariant(f'KEEP0 {label}')
    # 手動句子另立（REV-KEEP0 P2-2、2026-12-04 使用者決定）：舊說話者的句子全部手動指派 → 上游另立一群（新編號 > 4）。
    # 舊的是預設名、0（前一次 KEEP0 留下的）→ 名字不沿用、時間 100% 來自 0 → 記 0；舊的是 Amy（manual、1）→ 沿用名字的手動群照沿用
    for label, spk, probe, want_name, want_src, want_flag in (('手動另立、沒有沿用名字', 3, 'c0', None, 'default', 0),
                                                               ('手動另立、沿用了名字', 1, 'a0', 'Amy', 'manual', 1)):
        segs = keep0_setup(K)
        if spk == 3:
            write_db('UPDATE speakers SET learn_voice = 0 WHERE meeting_id = ? AND idx = 3', (K,))
        write_db("UPDATE segments SET speaker_manual = 1 WHERE meeting_id = ? AND kind = 'final' AND speaker = ?", (K, spk))
        pre = row(K, spk)
        manual = q("SELECT count(*) FROM segments WHERE meeting_id = ? AND speaker = ? AND speaker_manual = 1", (K, spk))[0][0]
        if not check(f'前置（KEEP0 {label}）：舊說話者 {spk} 的句子全部手動、旗標 {0 if spk == 3 else 1}',
                     manual > 0 and pre and pre[3] == (0 if spk == 3 else 1) and (spk != 3 or pre[1] == 'default'), f'{pre} 手動 {manual}'):
            continue
        status, who = keep0_rediarize(K, segs, split)
        idx, r = who.get(probe, (None, None))
        ok = status == 'done' and idx is not None and idx > 4 and r is not None and r[1] == want_src and r[3] == want_flag
        ok = ok and (want_name is None or r[0] == want_name) and (want_flag == 1 or not prints(K, idx))
        check(f'KEEP0 結果（{label}）：{probe} 那句另立成新的編號、{want_src}、旗標 {want_flag}' + ('、沒有聲紋' if want_flag == 0 else ''),
              ok, f'{status} {probe}→{idx} {r}')
        invariant(f'KEEP0 {label}')
    check('KEEP0：別場會議的說話者、旗標不變', q('SELECT idx, name, learn_voice FROM speakers WHERE meeting_id = ? ORDER BY idx', (M,)) == other,
          str(other))


def case_keep0_rename(M):
    """KEEP0（全域關）：全域關時重新辨識也照寫 0；全域打開後，名字選單改回原名、改名視窗沒動勾選都不學，明確勾上才學"""
    K = keep0_meeting(M)
    segs = keep0_setup(K)
    split = {1: [f'a{i}' for i in range(6)], 2: ['d0', 'd1', 'd2', 'd3', 'n0'], 4: ['d4', 'd5', 'd6', 'd7'], 3: [f'c{i}' for i in range(4)]}
    ctl('malearn', 'global', 'off'); settle()
    status, who = keep0_rediarize(K, segs, split)
    ctl('malearn', 'global', 'on'); settle()
    idx, r = who['d4']
    if not check('KEEP0 結果（全域關）：拆出的那一半預設名、旗標 0', status == 'done' and r and r[1] == 'default' and r[3] == 0, f'{status} {idx} {r}'):
        return
    before = max_print_id()
    ctl('mavoice', 'rename', K, idx, 'Dan')
    wait_until(lambda: row(K, idx)[0] == 'Dan', timeout=5); settle(0.5)
    check('KEEP0 結果（改名）：名字選單改回原名 Dan → 旗標仍 0、沒有新 id', row(K, idx)[0] == 'Dan' and row(K, idx)[3] == 0 and max_print_id() == before,
          str(row(K, idx)))
    rec = opened_view(K, idx)
    ctl('malearn', 'submit', K, idx, 'Dan', 0); settle(1)
    check('KEEP0 結果（改名視窗）：打開時勾選顯示 0，沒動就存 → 不學', rec.get('shown') is False and row(K, idx)[3] == 0 and max_print_id() == before,
          f'{rec} {row(K, idx)}')
    ctl('malearn', 'open', K, idx)
    ctl('malearn', 'submit', K, idx, 'Dan', 1)
    learned = wait_until(lambda: row(K, idx)[3] == 1 and prints(K, idx), timeout=5)
    p = prints(K, idx)
    check('KEEP0 結果（明確勾上）：改名視窗勾上 → 旗標 1、學到新 id（來源 manual）', learned and p and p[0] > before and source_of(p[0]) == 'manual',
          f'{row(K, idx)} {p}')
    invariant('KEEP0 改名')


def opened_view(K, idx):
    ctl('malearn', 'open', K, idx)
    path = OUT / f'opened-{K}-{idx}-{time.time_ns()}.json'
    _ctl_real('malearn', 'opened', K, idx, path)
    wait_until(path.exists, timeout=5)
    return json.loads(path.read_text()) if path.exists() else {}


def case_keep0_retranscribe(M):
    """KEEP0（重新轉錄，聲音版）：拆出的同一個聲音（0.9）記 0、不像的（0.7）不動；F12.15 照常（Amy 用新聲音重學）"""
    K = keep0_meeting(M)
    for sim, want in ((0.9, 0), (0.7, 1)):
        keep0_setup(K)
        # 這個案例專用、別的案例沒用過的聲音（170 段在合併兩場（補）已經學給 Eve，Amy 會被防呆擋下、名字沒改）
        v = {i: unit(195 + i) for i in (1, 2, 3)}
        for i in (1, 2, 3):
            setvoice(K, i, v[i])
        win(K, 1, 'Amy', 1)
        win(K, 2, 'Dan', 0)
        a, d = row(K, 1), row(K, 2)
        if not check(f'前置（KEEP0 重新轉錄 {sim}）：Amy 1、Dan 0', a and a[0] == 'Amy' and a[3] == 1 and d and d[0] == 'Dan' and d[3] == 0, f'{a} {d}'):
            continue
        before = max_print_id()
        rep = run_retranscribe(K, {'vectors': {'1': v[1], '2': v[2], '3': v[3], '4': mix(197, 199, sim)}, 'seconds': {'4': 30}}, f'keep0-{sim}')
        wait_until(lambda: not q('SELECT 1 FROM ma_retranscribe_pending WHERE meeting_id = ?', (K,)), timeout=10)
        r4, r2 = row(K, 4), row(K, 2)
        amy_pid = person('Amy')
        amy_new = [s for s in sources() if s[0] > before and s[1] == 'retranscribe'
                   and q('SELECT meeting_id, speaker_idx, person_id FROM voiceprints WHERE id = ?', (s[0],)) == [(K, 1, amy_pid)]]
        amy_new = amy_new if rep.get('completed') is True and rep.get('receipt') is not None else []   # 這次工作的完成回執（REV-KEEP0 P3-2）
        check(f'KEEP0 結果（重新轉錄，跟 Dan 的聲音 {sim}）：新的說話者 4 預設名、旗標 {want}；Dan 沿用 0；F12.15 照常（這次工作完成、Amy 這一位重學、pending 消耗）',
              rep.get('saved') and r4 and r4[1] == 'default' and r4[3] == want and (want == 1 or not prints(K, 4)) and r2[0] == 'Dan' and r2[3] == 0
              and amy_new and not q('SELECT 1 FROM ma_retranscribe_pending WHERE meeting_id = ?', (K,)), f'{rep} {r4} {r2} {amy_new}')
    invariant('KEEP0 重新轉錄')


def no_voice_trial(entry):
    """沒有聲音補的失效對照：只跑這個入口的 3 組（這個入口的指令沒作用）"""
    def trial(M):
        case_no_voice_more(M, variants=[v for v in NO_VOICE if v[1] == entry])
    trial.entry = entry
    return trial


# DF22 的 6 個入口各自的結果斷言（失效對照逐條要求 FAIL，P3-KEEP0）
DF22_KEPT = AllOf(f'維持不學結果（{e}）' for e in ('AI 建議單筆套用', 'AI 建議全部套用', '待確認「是」', '待確認「不是，是某某」',
                                                 'F12.15 可學的建議', '名字選單被擋下「仍要存」'))


def case_reopen_only_explicit(M):
    """DF22（FIX-KEEP0，2026-12-04 使用者決定）：旗標 0 的說話者，套用建議、待確認回答、名字選單的「仍要存」都只改名、維持 0；
    改名視窗明確勾上（被擋下後「仍要存」）才打開。聲音用這個案例專用的 186～188（別的案例沒用過）"""
    entries = ('AI 建議單筆套用', 'AI 建議全部套用', '待確認「是」', '待確認「不是，是某某」')
    for entry in entries:
        reset(M, 3)
        setvoice(M, 3, unit(186))
        # 預設名、0 的說話者（跟 KEEP0 記 0 的那位一樣；AI 只對預設名的說話者給名字建議）
        write_db('UPDATE speakers SET learn_voice = 0 WHERE meeting_id = ? AND idx = 3', (M,))
        _ctl_real('mavoice', 'suggest', M, 3, 'Ola', '00:01', '依內容猜'); settle()
        if not check(f'前置（維持不學 {entry}）：說話者 3（預設名、0）、AI 建議 Ola', row(M, 3)[1] == 'default' and row(M, 3)[3] == 0
                     and row(M, 3)[4] == 'Ola', str(row(M, 3))):
            continue
        before, src = max_print_id(), sources()
        if entry == 'AI 建議單筆套用':
            ctl('mavoice', 'apply', M, 3)
        elif entry == 'AI 建議全部套用':
            ctl('mavoice', 'applyall', M)
        elif entry == '待確認「是」':
            ctl('malearn', 'reviewyes', M, '3')
        else:
            ctl('malearn', 'review', M, 3, 'Ola')
        done = applied(M, 3, 'Ola')
        check(f'維持不學結果（{entry}）：名字照套、旗標 0、沒有新 id、來源不變', done and row(M, 3)[3] == 0 and max_print_id() == before
              and sources() == src and not prints(M, 3), str(row(M, 3)))
    # F12.15 可學的「重新轉錄前的名字」：建議的那一位現在是 0（例如 KEEP0 記成 0）→ 套用只改名
    reset(M, 3)
    setvoice(M, 3, unit(186))
    win(M, 3, 'Kim', 1)
    retranscribe(M, {'vectors': {'1': unit((M * 10 + 1) % DIM), '2': unit((M * 10 + 2) % DIM), '3': unit(187)}})
    s3 = suggestion_of(M, 3)
    if check('前置（維持不學 F12.15 可學的建議）：Kim 的建議 declined 0', s3 and s3[0] == 'Kim' and s3[2] == 0, str(s3)):
        write_db('UPDATE speakers SET learn_voice = 0 WHERE meeting_id = ? AND idx = 3', (M,))
        reload_detail(M)
        before, src = max_print_id(), sources()
        ctl('mavoice', 'apply', M, 3)
        done = applied(M, 3, 'Kim')
        check('維持不學結果（F12.15 可學的建議）：名字照套、旗標 0、沒有新 id、來源不變', done and row(M, 3)[3] == 0 and max_print_id() == before
              and sources() == src and not prints(M, 3), str(row(M, 3)))
    # 防呆：說話者 2 的聲音跟 Amy 一樣。只改名成 Tmp（0）→ 名字選單改 Ben 被擋、仍要存 → 0；改名視窗明確勾上改 Cid 被擋、仍要存 → 1
    reset(M, 3)
    setvoice(M, 1, unit(188)); setvoice(M, 2, unit(188))
    win(M, 1, 'Amy', 1)
    win(M, 2, 'Tmp', 0)
    _ctl_real('mavoice', 'choose', 'nameonly'); settle()
    if check('前置（維持不學 名字選單的仍要存）：Amy 有聲紋、說話者 2 Tmp（0）', prints(M, 1) and row(M, 2)[0] == 'Tmp' and row(M, 2)[3] == 0,
             f'{prints(M, 1)} {row(M, 2)}'):
        before, src = max_print_id(), sources()
        ctl('mavoice', 'rename', M, 2, 'Ben')
        held = wait_until(lambda: any(g['idx'] == 2 and g['meetingId'] == M for g in vstate().get('guard', [])), timeout=5)
        ctl('mavoice', 'choose', 'keep')
        done = applied(M, 2, 'Ben')
        check('維持不學結果（名字選單被擋下「仍要存」）：擋下過、名字照改、旗標 0、沒有新 id、來源不變', held and done and row(M, 2)[3] == 0
              and max_print_id() == before and sources() == src and not prints(M, 2), f'held={held} {row(M, 2)}')
        ctl('malearn', 'open', M, 2)
        ctl('malearn', 'submit', M, 2, 'Cid', 1)
        held = wait_until(lambda: any(g['idx'] == 2 and g['meetingId'] == M for g in vstate().get('guard', [])), timeout=5)
        ctl('mavoice', 'choose', 'keep')
        learned = wait_until(lambda: row(M, 2)[0] == 'Cid' and row(M, 2)[3] == 1 and prints(M, 2), timeout=5)
        p = prints(M, 2)
        check('明確勾上結果（改名視窗勾上、被擋下「仍要存」）：旗標 1、學到新 id、來源 manual、記「提醒過」', held and learned and p and p[0] > before
              and source_of(p[0]) == 'manual' and q('SELECT warned FROM ma_voiceprint_source WHERE voiceprint_id = ?', (p[0],))[0][0] == 1,
              f'held={held} {row(M, 2)} {p}')
    invariant('只有明確勾上才打開')


def legacy_reopen_trial(M):
    """失效對照：DEBUG 回到 DF22 之前的規則（建議、待確認、名字選單的仍要存會打開），維持不學的結果斷言一定要 FAIL"""
    _ctl_real('malearn', 'legacyreopen', 'on'); settle(0.3)
    try:
        case_reopen_only_explicit(M)
    finally:
        _ctl_real('malearn', 'legacyreopen', 'off'); settle(0.3)


legacy_reopen_trial.entry = 'legacyreopen'
legacy_reopen_trial.of = 'case_reopen_only_explicit'   # F16_CASES 選這個案例時一起跑


POST = [   # (案例, 讓它沒作用的指令, 標籤, 一定要 FAIL 的斷言名稱片段)；case.trial 是失效對照跑的縮小版
    (case_merge_matrix, [('mergespeaker',)], 'mergespeaker（合併矩陣）', ['合併矩陣：']),
    (case_quality_bounds, [('malearn', 'submit')], 'malearn submit（品質與 id）', ['品質：整個資料庫第一份', '品質：8 秒', '品質：7.9 秒']),
    (case_meeting_merge_more, [('editmeeting',)], 'editmeeting merge（補）', ['合併兩場（補）：']),
    (case_restore_old_callback, [('restoreedit',)], 'restoreedit（還原後的 pending）', ['還原後：pending 放回']),
    (case_restore_old_callback, [('mavoice', 'complete')], 'mavoice complete（A 的回呼）', ['還原前開始的 A 的回呼']),
    *[(no_voice_trial(e), [cmd], f'{" ".join(cmd)}（沒有聲音補，只跑 {e} 的 3 組）', [f'沒有聲音補結果（'])
      for e, cmd in (('apply', ('mavoice', 'apply')), ('applyall', ('mavoice', 'applyall')), ('reviewyes', ('malearn', 'reviewyes')))],
    (case_fingerprint_more, [('select',), ('mergespeaker',)], 'select／mergespeaker（指紋補）', ['指紋補 1', '指紋補 2', '指紋補 4']),
    (case_guard_matrix, [('mavoice', 'choose')], 'mavoice choose（防呆矩陣）', ['防呆矩陣結果（applyall']),
    (case_rename_window, [('malearn', 'open')], 'malearn open（改名視窗）', ['取消後資料庫改成 0、再開']),
    (case_rename_window, [('malearn', 'cancel')], 'malearn cancel（改名視窗）', ['按取消後這次的紀錄清掉']),
    (case_guard_cancel, [('mavoice', 'choose')], 'mavoice choose cancel（防呆取消）', ['防呆取消（']),
    (case_keep0, [('malearn', 'rediarize')], 'malearn rediarize（KEEP0）', ['KEEP0 結果（']),
    (case_keep0_rename, [('malearn', 'rediarize')], 'malearn rediarize（KEEP0 改名）', ['KEEP0 結果（全域關）']),
    (case_keep0_rename, [('malearn', 'submit')], 'malearn submit（KEEP0 明確勾上）', ['KEEP0 結果（明確勾上）']),
    (case_keep0_retranscribe, [('mavoice', 'retranscribe')], 'mavoice retranscribe（KEEP0）', ['KEEP0 結果（重新轉錄']),
    (case_reopen_only_explicit, [('mavoice', 'apply'), ('mavoice', 'applyall'), ('malearn', 'reviewyes'), ('malearn', 'review'),
                                 ('mavoice', 'rename'), ('mavoice', 'choose', 'keep')],
     'apply／applyall／reviewyes／review／rename／仍要存（DF22）', DF22_KEPT),
    (legacy_reopen_trial, [], 'malearn legacyreopen（DF22 之前的規則）', DF22_KEPT),
    (undo_notice_trial, [], 'malearn undonotice off（復原的提示）', AllOf(('復原的提示（合併）', '復原的提示（合併、全域關）'))),
]
case_merge_matrix.trial = lambda M: case_merge_matrix(M, srcs=('manual', 'tag', 'default'), globs=('on',), flags=(1,))


# ---------- 啟動：清舊列失敗、上游第二次當掉（check.sh：restart2-seed → 帶 -maDebugFailResume YES 重開 → restart2-check
# → 不帶重開 → restart2-control：同一組斷言在沒有注入時一定 FAIL） ----------

def restart2_seed(M):
    """重建已提交、還沒完成；這場有一筆執行中、已經當過一次的轉錄工作（crashes 1），操作紀錄的回執是它"""
    reset(M, 3)
    win(M, 1, 'Amy', 1)
    if not check('重啟 2 前：說話者 3 加標記 Tia', add_tag(M, 3, 'Tia')):
        return
    v = {i: unit((M * 10 + i) % DIM) for i in (1, 2, 3)}
    rep = run_retranscribe(M, {'map': {'1': 2, '2': 1}, 'vectors': {'1': v[2], '2': v[1], '3': v[3]}, 'seconds': {'3': 60},
                               'skipComplete': True}, 'restart2')
    write_db("INSERT INTO jobs (meeting_id, kind, status, created_at, started_at, crashes) VALUES (?, 'transcribe', 'running', ?, ?, 1)",
             (M, '2026-12-03T00:00:00Z', '2026-12-03T00:00:01Z'))
    job = q("SELECT id, started_at FROM jobs WHERE meeting_id = ? AND status = 'running' ORDER BY id DESC LIMIT 1", (M,))[0]
    write_db('UPDATE ma_voice_rebuild SET job_id = ?, job_started = ? WHERE meeting_id = ?', (job[0], job[1], M))
    r = rebuild_row(M)
    state = {'meeting': M, 'before': max_print_id(), 'job': job[0], 'jobStarted': job[1], 'rebuild': r[0] if r else None}
    (OUT / 'restart2-state.json').write_text(json.dumps(state))
    check('重啟 2 前：重建已提交、沒走完成；標記候選有 Tia、操作紀錄的回執是那筆執行中（當過一次）的工作；F12.15 pending 在',
          rep.get('saved') is True and rep.get('completed') is False and r is not None and r[1] == job[0] and 'Tia' in (r[2] or '')
          and pending_row(M) is not None, f'{rep} {r} {job}')


def restart2_check(control=False):
    state = json.loads((OUT / 'restart2-state.json').read_text())
    M, job = state['meeting'], state['job']
    label = '重開 2（沒有注入的對照）' if control else '重開 2（清舊列失敗）'
    wait_until(lambda: pending_row(M) is None, timeout=20)
    st = q('SELECT status, crashes FROM jobs WHERE id = ?', (job,))
    check(f'{label}：上游第二次當掉 → 工作標失敗（crashes 2）、沒有重排', st and st[0][0] == 'failed' and st[0][1] == 2, str(st))
    r = rebuild_row(M)
    check(f'{label}：清舊列失敗 → 操作紀錄還在（注入真的發生）', r is not None and r[0] == state['rebuild'], str(r))
    ctl('mavoice', 'complete', M, job); settle(1)   # 舊工作的回執（重開後的程序沒有它的嘗試代號）
    tia = q("SELECT idx FROM speakers WHERE meeting_id = ? AND name = 'Tia'", (M,))
    tag_new = [s for s in sources() if s[1] == 'tag' and s[0] > state['before']]
    check(f'{label}：留下的列、舊工作的回呼都不授權學習（Tia 沒有樣本、沒有新的 tag 來源）', tia and not prints(M, tia[0][0]) and not tag_new,
          f'{tia} {tag_new}')
    amy = q("SELECT idx FROM speakers WHERE meeting_id = ? AND name = 'Amy'", (M,))
    amy_new = [s for s in sources() if s[1] == 'retranscribe' and s[0] > state['before']]
    check(f'{label}：F12.15 照樣由復原入口處理（pending 消耗、Amy 重學）', pending_row(M) is None and amy and amy_new, f'{amy} {amy_new}')
    invariant(label)


def restart2_control():
    """第三次啟動（沒有 -maDebugFailResume）：同一組斷言，「操作紀錄還在」一定 FAIL（列被清掉）"""
    start = len(results)
    restart2_check(control=True)
    trial = results[start:]
    del results[start:]
    fails = [r['check'] for r in trial if not r['ok']]
    print(f'  （失效對照 清舊列沒有失敗：{len(trial)} 項，失敗 {fails}）', flush=True)
    check('失效對照：沒有注入清舊列失敗時，「操作紀錄還在」一定 FAIL', any('操作紀錄還在' in f for f in fails), '、'.join(fails))
    check('對照：沒有注入時這次啟動把留下的列清掉', rebuild_row(json.loads((OUT / 'restart2-state.json').read_text())['meeting']) is None)


# ---------- MCP 唯讀（案例：舊庫回覆需升級、已升級庫前後讀回；不開 app，用測試 bundle id 的 Shiyin --mcp） ----------

def mcp_call(home, calls):
    """回傳 (每個工具的 result, 子程序的 exit code)"""
    lines = [{'jsonrpc': '2.0', 'id': 0, 'method': 'initialize', 'params': {'protocolVersion': '2025-06-18'}}]
    lines += [{'jsonrpc': '2.0', 'id': i + 1, 'method': 'tools/call', 'params': {'name': n, 'arguments': a}} for i, (n, a) in enumerate(calls)]
    env = {'HOME': str(Path.home()), 'PATH': '/usr/bin:/bin', 'SHIYIN_HOME': str(home)}
    run = subprocess.run([str(args.exe), '--mcp', '-mcpEnabled', 'YES'], input='\n'.join(json.dumps(x) for x in lines) + '\n',
                         capture_output=True, text=True, env=env, timeout=60)
    out = {}
    for line in run.stdout.splitlines():
        try:
            m = json.loads(line)
        except ValueError:
            continue
        out[m.get('id')] = m
    return [out.get(i + 1, {}).get('result', {}) for i in range(len(calls))], run.returncode


def db_dump(path):
    """每張表逐列（排序）加上 sqlite_master（表、索引、觸發器的定義）"""
    con = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    try:
        tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
        # 有的表沒有 rowid（WITHOUT ROWID、FTS）：整張讀出來再排序比對
        dump = {t: sorted(con.execute(f'SELECT * FROM "{t}"').fetchall(), key=repr) for t in tables if t != 'sqlite_stat1'}
        dump['sqlite_master'] = sorted(con.execute("SELECT type, name, tbl_name, sql FROM sqlite_master WHERE name <> 'sqlite_stat1'").fetchall(), key=repr)
        return dump
    finally:
        con.close()


def mcp_known(path):
    """已升級庫裡已知的資料：一場會議的 id、它逐字稿的第一句、一個可搜尋的英文詞和它所在的會議"""
    import re
    con = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    try:
        mid, text = con.execute("""SELECT s.meeting_id, s.text FROM segments s JOIN meetings m ON m.id = s.meeting_id
                                   WHERE m.deleted_at IS NULL AND s.kind = 'final' AND length(trim(s.text)) >= 4 ORDER BY s.meeting_id, s.seq LIMIT 1""").fetchone()
        word, wid = None, None
        for m2, t in con.execute("""SELECT s.meeting_id, s.text FROM segments s JOIN meetings m ON m.id = s.meeting_id
                                    WHERE m.deleted_at IS NULL AND s.kind = 'final' ORDER BY s.meeting_id, s.seq"""):
            hit = re.search(r'[A-Za-z]{6,}', t or '')
            if hit:
                word, wid = hit.group(0), m2
                break
        return {'meeting': mid, 'sentence': text.strip(), 'word': word, 'wordMeeting': wid}
    finally:
        con.close()


def mcp_new_ok(results, rc, known):
    """已升級庫的讀回（REV-VP2post P2-5）：子程序正常結束；列表有那一場的 id、逐字稿有那一句、搜尋有那個詞所在的會議"""
    texts = [(r.get('content') or [{}])[0].get('text', '') for r in results]
    if rc != 0 or len(results) != 3 or any(r.get('isError') is not False for r in results) or not known.get('word'):
        return False, texts
    # 搜尋：那個詞所在會議的區塊（「## id M · …」到下一個區塊）裡，要有一行命中片段含那個詞（只看標題的 id 不算，REV2-VP2post P3）
    block = next((b for b in texts[2].split('\n## ')[1:] if b.startswith(f"id {known['wordMeeting']} ·")), '')
    hit = any(line.startswith('- ') and known['word'].lower() in line.lower() for line in block.splitlines()[1:])
    return (f"id {known['meeting']} ·" in texts[0] and known['sentence'] in texts[1] and hit), texts


def mcp_phase():
    if not check('MCP：有測試版的執行檔', args.exe and args.exe.exists(), str(args.exe)):
        return
    old_home, new_home = OUT / 'mcp-old', OUT / 'mcp-new'
    # 已升級庫：app 結束後備份這次的資料庫（含 F16 的表和資料）
    new_home.mkdir(exist_ok=True)
    src, dst = sqlite3.connect(f'file:{DB}?mode=ro', uri=True), sqlite3.connect(new_home / 'shiyin.sqlite')
    try:
        src.backup(dst)
    finally:
        src.close(); dst.close()
    for home, label in ((old_home, '舊庫（F16 之前，r81-downgrade 存的）'), (new_home, '已升級庫')):
        path = home / 'shiyin.sqlite'
        if not check(f'MCP 前置：{label}在', path.exists(), str(path)):
            continue
        before = db_dump(path)
        known = mcp_known(path)
        if not check(f'MCP 前置：{label}有已知的會議、逐字稿的一句、可搜尋的英文詞', known['meeting'] and known['sentence'] and known['word'],
                     f"會議 {known['meeting']}、詞所在的會議 {known['wordMeeting']}"):   # 不把逐字稿內容寫進結果
            continue
        res, rc = mcp_call(home, [('list_meetings', {}), ('get_transcript', {'meeting_id': known['meeting']}),
                                  ('search_meetings', {'query': known['word']})])
        after = db_dump(path)
        texts = [(r.get('content') or [{}])[0].get('text', '') for r in res]
        if home == old_home:
            ok = rc == 0 and len(res) == 3 and all(r.get('isError') is True and 'needs a one-time upgrade' in t for r, t in zip(res, texts))
            ok = ok and 'ma_voice_learn_v1' not in {x[0] for x in after.get('grdb_migrations', [])} and 'ma_voice_rebuild' not in after
            check(f'MCP：{label} → 子程序正常結束、三個工具都回「需要升級」，沒有跑 migration（沒有 ma_voice_learn_v1、沒有 F16 的表）', ok,
                  f'exit {rc} ' + str([t[:80] for t in texts]))
        else:
            ok, _ = mcp_new_ok(res, rc, known)
            check(f'MCP：{label} → 子程序正常結束；列表有會議 {known["meeting"]}、它的逐字稿有已知的那一句、搜尋那個詞找到會議 {known["wordMeeting"]}、區塊裡有含那個詞的命中片段',
                  ok, f'exit {rc}、各回覆字數 {[len(t) for t in texts]}、錯誤 {[r.get("isError") for r in res]}')
        changed = sorted(t for t in set(before) | set(after) if before.get(t) != after.get(t))
        check(f'MCP：{label}讀完前後 sqlite_master 和每張表逐列相同（含 F16 的表、grdb_migrations）', not changed and before, f'不同 {changed}')


# ---------- 舊資料＋R81 端到端（REV2-F16impl「舊資料與 R81」） ----------
# r81-seed（app 開著）→ 結束 app → r81-downgrade（不開 app：拿掉 F16 的表、欄、migration 紀錄，結構要跟 migrator 跑到
# ma_retranscribe_v2 的一樣）→ 同一個 SHIYIN_HOME 重開（跑 ma_voice_learn_v1 的補值）→ r81-check（restoreedit、重新辨識）

def r81_seed():
    ctl('seedfixtures', args.fixtures, 'zh', 'en', 'ja')
    wait_until(lambda: q('SELECT count(*) FROM meetings')[0][0] >= 3, timeout=15)
    ctl('peopledeleteall'); settle()
    counts = {m: q('SELECT count(*) FROM speakers WHERE meeting_id = ?', (m,))[0][0] for (m,) in q('SELECT id FROM meetings WHERE deleted_at IS NULL')}
    M = next((m for m, n in counts.items() if n >= 3), None)
    if not check('R81：有一場至少 3 位說話者', M is not None, str(counts)):
        return
    ctl('malearn', 'global', 'on'); settle()
    reset(M, 3)
    win(M, 1, 'Amy', 1)
    win(M, 2, 'Bob', 1)
    if not check('R81：Amy、Bob 都學、各有樣本', row(M, 1)[3] == 1 and prints(M, 1) and row(M, 2)[3] == 1 and prints(M, 2), f'{row(M, 1)} {row(M, 2)}'):
        return
    end = q("SELECT max(\"end\") FROM segments WHERE meeting_id = ?", (M,))[0][0]
    ctl('editmeeting', M, f'keep=0-{end}')
    if not check('R81：編輯會議存下快照（meeting_edits）', wait_until(lambda: q('SELECT 1 FROM meeting_edits WHERE meeting_id = ?', (M,)), timeout=30)):
        return
    snap = json.loads(q('SELECT snapshot FROM meeting_edits WHERE meeting_id = ?', (M,))[0][0])
    flags = {s['idx']: s.get('learnVoice', True) for s in snap['speakers']}
    # 編輯之後，人物頁「不要用這場」：現在 Amy 是 0（快照裡是 1）
    ctl('meetingvoice', row(M, 1)[2], M, 'off')
    wait_until(lambda: row(M, 1)[3] == 0, timeout=5)
    state = {'meeting': M, 'bob': prints(M, 2), 'amyPerson': person('Amy'), 'bobPerson': person('Bob'), **legacy_undo_seed(M)}
    (OUT / 'r81-state.json').write_text(json.dumps(state))
    check('R81：快照裡 Amy 是 1、現在是 0、沒有樣本；Bob 仍 1', flags.get(1) is True and row(M, 1)[3] == 0 and not prints(M, 1)
          and row(M, 2)[3] == 1, f'{flags} {row(M, 1)} {row(M, 2)}')


def legacy_undo_seed(M):
    """FIX-S9（REV-S9FIX P2-1）：升級前留下的復原紀錄。另外兩場各留一筆：合併（Cy → Dee）、「這句是誰說的」。
    退回 F16 之前時附表整張拿掉，升級補值後附表沒有 merge_from"""
    others = [m for (m,) in q('SELECT id FROM meetings WHERE deleted_at IS NULL AND id <> ? ORDER BY id', (M,))
              if q('SELECT count(*) FROM speakers WHERE meeting_id = ?', (m,))[0][0] >= 2]
    if not check('升級前的復原：另外有兩場至少 2 位說話者', len(others) >= 2, str(others)):
        return {}
    LM, LR = others[:2]
    reset(LM, 2)
    win(LM, 1, 'Dee', 1)
    win(LM, 2, 'Cy', 1)
    ctl('mergespeaker', LM, 2, 1)
    ok = wait_until(lambda: row(LM, 2) is None and q('SELECT label FROM speaker_undo WHERE meeting_id = ?', (LM,)) == [('把「Cy」合併到「Dee」',)], timeout=5)
    check('升級前的復原：合併留下 speaker_undo（說明「把「Cy」合併到「Dee」」）', ok, str(q('SELECT label FROM speaker_undo WHERE meeting_id = ?', (LM,))))
    reset(LR, 2)
    seg = q("SELECT id, speaker FROM segments WHERE meeting_id = ? AND kind = 'final' AND speaker IS NOT NULL ORDER BY seq DESC LIMIT 1", (LR,))
    if check('升級前的復原：非合併那場有句子', seg, str(seg)):
        ctl('reassign', LR, 'new', seg[0][0])
        ok = wait_until(lambda: q("SELECT 1 FROM speaker_undo WHERE meeting_id = ? AND label = '把一句改成「新的說話者」說的'", (LR,)), timeout=5)
        check('升級前的復原：「這句是誰說的」留下 speaker_undo', ok)
    return {'legacyMerge': LM, 'legacyReassign': LR, 'legacySeg': seg[0] if seg else None}


def legacy_undo_check(state):
    """升級後復原升級前留下的紀錄：合併 → 有 F16.4 那句；非合併 → 照上游本次的短句（§F16.4「復原的提示」）"""
    LM, LR = state.get('legacyMerge'), state.get('legacyReassign')
    if not check('升級前的復原：seed 留下兩場', LM and LR, str(state)):
        return
    extra = q('SELECT meeting_id, merge_from FROM ma_speaker_undo_extra WHERE meeting_id IN (?, ?) ORDER BY meeting_id', (LM, LR))
    check('升級前的復原：補值寫了兩場的附表、merge_from 都是 NULL（不補寫）', sorted(extra) == sorted([(LM, None), (LR, None)]), str(extra))
    ctl('select', LM); settle()
    ctl('undospeaker', LM)
    ok = wait_until(lambda: row(LM, 2) is not None and not q('SELECT 1 FROM speaker_undo WHERE meeting_id = ?', (LM,)), timeout=5)
    if check('前置／升級前的復原（合併）：復原寫進資料庫（Cy 回來、speaker_undo 刪掉）', ok, str(row(LM, 2))):
        settle(0.6)
        n = notice_now('legacy-merge')
        check(f'升級前的復原（合併）：「已復原：把「Cy」合併到「Dee」。{UNDO_TAIL}」', n == f'已復原：把「Cy」合併到「Dee」。{UNDO_TAIL}', n)
    if not check('前置／升級前的復原（這句是誰說的）：seed 有那一句', state.get('legacySeg'), str(state.get('legacySeg'))):
        return
    sid, before = state['legacySeg']
    ctl('select', LR); settle()
    ctl('undospeaker', LR)
    ok = wait_until(lambda: not q('SELECT 1 FROM speaker_undo WHERE meeting_id = ?', (LR,))
                    and q('SELECT speaker FROM segments WHERE id = ?', (sid,))[0][0] == before, timeout=5)
    if check('前置／升級前的復原（這句是誰說的）：復原寫進資料庫（句子回到原本的說話者）', ok):
        settle(0.6)
        n = notice_now('legacy-reassign')
        check('升級前的復原（這句是誰說的）：照上游本次的短句、沒有合併那句', n == '已復原：把一句改成「新的說話者」說的', n)


def schema(path):
    con = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    try:
        objs = {(t, n) for t, n in con.execute("SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")}
        cols = {n: con.execute(f'PRAGMA table_info("{n}")').fetchall() for t, n in objs if t == 'table'}
        migs = {r[0] for r in con.execute('SELECT identifier FROM grdb_migrations')}
        return objs, cols, migs
    finally:
        con.close()


def r81_downgrade():
    """app 結束後執行：把升級過的資料庫退回 F16 之前（ma_voice_learn_v1 只新增，照著拿掉就是舊的結構）"""
    legacy = OUT / 'legacy.sqlite'
    legacy.unlink(missing_ok=True)
    subprocess.run([sys.executable, str(ROOT / 'scripts/dev/check-fork-migrations.py'), '--scratch-path', str(args.scratch_path),
                    '--emit-f16-legacy', str(legacy)], check=True, stdout=subprocess.DEVNULL)
    con = sqlite3.connect(DB)
    try:
        con.executescript('''
            DROP TABLE ma_voice_rebuild; DROP TABLE ma_speaker_undo_extra; DROP TABLE ma_meeting_edit_rejects;
            ALTER TABLE ma_retranscribe_suggestion DROP COLUMN declined; ALTER TABLE ma_retranscribe_suggestion DROP COLUMN sid;
            ALTER TABLE ma_retranscribe_pending DROP COLUMN op_id;
            DELETE FROM grdb_migrations WHERE identifier = 'ma_voice_learn_v1';
            ''')
        con.commit()
    finally:
        con.close()
    mcp_old = OUT / 'mcp-old'   # MCP 唯讀用：F16 之前的舊庫（含資料）存一份
    mcp_old.mkdir(exist_ok=True)
    src, dst = sqlite3.connect(DB), sqlite3.connect(mcp_old / 'shiyin.sqlite')
    try:
        src.backup(dst)
    finally:
        src.close(); dst.close()
    got, want = schema(DB), schema(legacy)
    check('R81：退回後的結構跟 migrator 跑到 ma_retranscribe_v2 的舊庫相同（表、索引、欄、migration）', got == want,
          f'多 {sorted(got[0] - want[0])} 少 {sorted(want[0] - got[0])} 欄不同 {[n for n in want[1] if got[1].get(n) != want[1][n]]} '
          f'migration 差 {sorted(got[2] ^ want[2])}')
    M = json.loads((OUT / 'r81-state.json').read_text())['meeting']
    check('R81：舊庫裡有 R81 快照、Amy 現在 0', bool(q('SELECT 1 FROM meeting_edits WHERE meeting_id = ?', (M,))) and row(M, 1)[3] == 0)


def r81_check():
    state = json.loads((OUT / 'r81-state.json').read_text())
    M = state['meeting']
    legacy_undo_check(state)   # 先做：R81 的還原、重新辨識不碰這兩場
    rejects = q('SELECT idx, name FROM ma_meeting_edit_rejects WHERE meeting_id = ?', (M,))
    check('R81：升級補值寫了 Amy 的拒絕', any(r[1] == 'Amy' for r in rejects), str(rejects))
    ctl('select', M); settle()
    ctl('restoreedit', M)
    if not check('R81：restoreedit 走完（meeting_edits 刪掉）', wait_until(lambda: not q('SELECT 1 FROM meeting_edits WHERE meeting_id = ?', (M,)), timeout=30)):
        return
    amy = q("SELECT idx, learn_voice FROM speakers WHERE meeting_id = ? AND name = 'Amy'", (M,))
    bob = q("SELECT idx, learn_voice FROM speakers WHERE meeting_id = ? AND name = 'Bob'", (M,))
    amy_vp = q('SELECT id FROM voiceprints WHERE meeting_id = ? AND person_id = ?', (M, state['amyPerson']))
    check('R81：還原後 Amy 仍 0（快照的 1 沒放回來）、沒有樣本', amy and amy[0][1] == 0 and not amy_vp and not prints(M, amy[0][0]), f'{amy} {amy_vp}')
    check('R81：父列、附表都刪了', not q('SELECT 1 FROM ma_meeting_edit_rejects WHERE meeting_id = ?', (M,)))
    check('R81：對照 Bob 不受影響（1、原本的樣本還在）', bob and bob[0][1] == 1 and q('SELECT 1 FROM voiceprints WHERE meeting_id = ? AND person_id = ?',
                                                                              (M, state['bobPerson'])), f'{bob}')
    invariant('R81 還原')
    # 下一次自動流程：用合成分群真的重新辨識一次
    segs = q("SELECT id, start, \"end\", speaker FROM segments WHERE meeting_id = ? AND kind = 'final' ORDER BY seq", (M,))
    turns = [[s[3] or 1, s[1], s[2]] for s in segs]
    vectors = {str(i): unit((M * 10 + i) % DIM) for i in (1, 2, 3)}
    spec = OUT / 'r81-rediarize.json'
    spec.write_text(json.dumps({'turns': turns, 'vectors': vectors, 'seconds': {k: 30 for k in vectors}}))
    before = max_print_id()
    prev = last_job(M, 'rediarize')
    ctl('malearn', 'rediarize', M, spec)
    status = wait_job(M, 'rediarize', prev)
    amy = q("SELECT idx, learn_voice FROM speakers WHERE meeting_id = ? AND name = 'Amy'", (M,))
    new_amy = q('SELECT id FROM voiceprints WHERE id > ? AND person_id = ?', (before, state['amyPerson']))
    new_bob = q('SELECT id FROM voiceprints WHERE id > ? AND person_id = ?', (before, state['bobPerson']))
    check('R81：之後的重新辨識完成；Amy 仍 0、沒有新的聲紋 id；對照 Bob 有重學（證明真的走了學習）',
          status == 'done' and amy and amy[0][1] == 0 and not new_amy and new_bob, f'{status} {amy} amy={new_amy} bob={new_bob}')
    invariant('R81 重新辨識')


def main():
    phase = {'r81-seed': r81_seed, 'r81-downgrade': r81_downgrade, 'r81-check': r81_check, 'mcp': mcp_phase,
             'restart2-check': restart2_check, 'restart2-control': restart2_control}.get(args.phase)
    if phase:
        phase()
        return
    if args.phase == 'restart-check':
        restart_check()
        return
    ctl('seedfixtures', args.fixtures, 'zh', 'en', 'ja')
    time.sleep(3)
    ctl('peopledeleteall'); settle()
    ids = {lang: mid for mid, lang in q("SELECT id, language FROM meetings WHERE deleted_at IS NULL ORDER BY id")}
    counts = {m: q('SELECT count(*) FROM speakers WHERE meeting_id = ?', (m,))[0][0] for m in ids.values()}
    M = next((m for m in ids.values() if counts[m] >= 3), None)
    if not check('示範會議：有一場至少 3 位說話者', M is not None, f'{ids} {counts}'):
        return
    tables = {r[0] for r in q("SELECT name FROM sqlite_master WHERE type = 'table'")}
    check('migration ma_voice_learn_v1：三張表', {'ma_voice_rebuild', 'ma_speaker_undo_extra', 'ma_meeting_edit_rejects'} <= tables)
    ctl('malearn', 'global', 'on'); settle()
    if args.phase == 'restart-seed':
        restart_seed(M)
        return
    if args.phase == 'restart2-seed':
        restart2_seed(M)
        return
    only = [c for c in os.environ.get('F16_CASES', '').split(',') if c]   # 開發時只跑幾個案例（和它們的失效對照）；check.sh 正常不設
    if only:
        for name in only:
            try:
                globals()[name](M)
            except Exception as e:  # noqa: BLE001
                check(f'{name} 跑完', False, repr(e))
        for case, skip, label, expect in MUST + POST:
            if case.__name__ in only or getattr(case, 'of', None) in only:
                must_fail(getattr(case, 'trial', case), M, skip, label, expect)
        check('F16_CASES 只跑了部分案例（正式驗收不能設）', False, ','.join(only))
        return
    for case in (case_rename, case_guard, case_merge, case_undo, case_undo_notice, case_people_and_delete, case_global_off_rename,
                 case_retranscribe_declined, case_tag_rebuild, case_tickets, case_receipt, case_pools, case_rediarize,
                 *[c for c, _, _, _ in MUST], *dict.fromkeys(c for c, _, _, _ in POST if not hasattr(c, 'entry')), case_no_voice_more):
        try:
            case(M)
        except Exception as e:  # noqa: BLE001
            check(f'{case.__name__} 跑完', False, repr(e))
    for case, skip, label, expect in MUST + POST:   # 失效對照：關鍵動作沒作用時指定的斷言一定 FAIL（REV4、REV5-F16impl）
        try:
            must_fail(getattr(case, 'trial', case), M, skip, label, expect)
        except Exception as e:  # noqa: BLE001
            check(f'失效對照 {label} 跑完', False, repr(e))
    try:
        case_split(M)   # 分割會改這場的結構，排最後
    except Exception as e:  # noqa: BLE001
        check('case_split 跑完', False, repr(e))
    ctl('malearn', 'global', 'on')


if __name__ == '__main__':
    try:
        main()
    finally:
        (OUT / f'results-{args.phase}.json').write_text(json.dumps(results, ensure_ascii=False, indent=1))
    bad = [r for r in results if not r['ok']]
    print(f'F16：{len(results) - len(bad)}/{len(results)} 通過')
    sys.exit(1 if bad else 0)
