#!/usr/bin/env python3
"""F16 聲紋學習照使用者的選擇的自動化驗證（fork design §F16.9，check.sh 第 17 項）。

對一個已經開著、用暫存 SHIYIN_HOME、測試 bundle id 的 DEBUG 版跑。跑的是真的 Swift 流程（shiyinctl、mavoice、malearn），
每一步之後直接讀暫存資料庫，逐筆核對旗標、人物、聲紋 id、來源紀錄。不用使用者的資料。
用法：python3 scripts/fork/f16-voice-learn-check.py <SHIYIN_HOME> <shiyinctl> --out <資料夾> [--fixtures …] [--phase …]
exit 0 通過、1 不符
"""
import argparse
import json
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
ap.add_argument('--phase', choices=('all', 'restart-seed', 'restart-check'), default='all')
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
    settle()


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
    ctl('malearn', 'review', M, 1, 'Amy'); settle()
    p = prints(M, 1)
    check('待確認回答「不是，是某某」（R130.3）：0 也打開、學', row(M, 1)[3] == 1 and len(p) == 1, str(row(M, 1)))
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
    # 名字選單（沒有勾選框）被擋 → 仍要存 → 學（F15.8）
    ctl('mavoice', 'rename', M, 2, '說話者 2'); settle()
    ctl('mavoice', 'rename', M, 2, 'Ben'); settle()
    ctl('mavoice', 'choose', 'keep'); settle()
    p = prints(M, 2)
    check('防呆：名字選單被擋、仍要存 → 學（記「提醒過」）', row(M, 2)[3] == 1 and len(p) == 1 and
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
    ctl('mavoice', 'apply', M, target); settle(1.2)
    r = row(M, target)
    check('套用宣告不學的建議：名字照套、旗標 0、沒有新 id', r[0] == 'Amy' and r[3] == 0 and max_print_id() == before, str(r))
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


def snapshot_rebuild(M):
    return (q('SELECT op_id, job_id FROM ma_voice_rebuild WHERE meeting_id = ?', (M,)),
            q('SELECT op_id, payload FROM ma_retranscribe_pending WHERE meeting_id = ?', (M,)),
            q('SELECT id FROM voiceprints ORDER BY id'), q('SELECT voiceprint_id, source FROM ma_voiceprint_source ORDER BY voiceprint_id'))


def case_receipt(M):
    """A 存檔成功但沒完成（留下這一代）；B 存檔回滾、照樣呼叫完成 → B 帶自己的回執，認不到 A（REV-F16impl P2-2）"""
    reset(M, 3)
    win(M, 1, 'Amy', 1)
    v = {str(i): unit((M * 10 + i) % DIM) for i in (1, 2, 3)}
    retranscribe(M, {'map': {'1': 2, '2': 1}, 'vectors': {'1': v['2'], '2': v['1'], '3': v['3']}, 'skipComplete': True})
    a = snapshot_rebuild(M)
    check('A 存檔後沒完成：留下這一代的操作紀錄', bool(a[0]), str(a[0]))
    retranscribe(M, {'vectors': v, 'failSave': True})
    b = snapshot_rebuild(M)
    check('B 回滾後執行 B 的完成：A 的操作紀錄、pending、樣本、來源逐筆不變', a == b, f'{a[0]} {a[1][:1]} → {b[0]} {b[1][:1]}')
    ctl('mavoice', 'retranscribe-retry', M); settle(1.2)   # 收尾：復原入口消耗 A 的 F12.15
    ctl('malearn', 'resetflags', M)


def case_pools(M):
    path = OUT / 'pools.json'
    path.unlink(missing_ok=True)
    ctl('malearn', 'pools', path)
    ok = wait_until(path.exists)
    res = json.loads(path.read_text()) if ok else {}
    keys = ('capturedIsolated', 'capturedOwn', 'capturedClearedOnCommit', 'scopeIsolated', 'scopeConsumedByOwner',
            'debugReceiptIsolated', 'debugReceiptOwn', 'debugReceiptUnique')
    check('兩個資料庫同一個 meeting id：暫存、作用域、DEBUG 回執互不讀到、用完就清', ok and all(res.get(k) is True for k in keys), str(res))


def suggestion_of(M, idx):
    r = q('SELECT name, sid, declined, speaker_hash FROM ma_retranscribe_suggestion WHERE meeting_id = ? AND speaker_idx = ?', (M, idx))
    return r[0] if r else None


def case_tickets(M):
    """F12.15 建議的核對票（REV-F16impl P2-4）：正對照、同名換來源、等待防呆期間撤換"""
    reset(M, 3)
    win(M, 1, 'Ben', 1)
    win(M, 2, 'Zoe', 1)
    win(M, 3, 'Kim', 1)
    vben = unit((M * 10 + 1) % DIM)
    # 說話者 2 換成 Ben 的聲音、說話者 3 換成全新的聲音 → Zoe、Kim 都對不上，各自存成「重新轉錄前的名字」建議
    retranscribe(M, {'vectors': {'1': vben, '2': vben, '3': unit(230)}})
    s2, s3 = suggestion_of(M, 2), suggestion_of(M, 3)
    if not check('重新轉錄：Zoe、Kim 存成有 sid 的建議', s2 and s3 and s2[0] == 'Zoe' and s3[0] == 'Kim' and s2[1] and s3[1], f'{s2} {s3}'):
        return
    before = max_print_id()
    ctl('mavoice', 'apply', M, 3)
    wait_until(lambda: row(M, 3)[0] == 'Kim')
    p = prints(M, 3)
    check('F12.15 正對照（本次改名寫成 manual）：照常學、來源 suggestion', row(M, 3)[3] == 1 and len(p) == 1 and p[0] > before and source_of(p[0]) == 'suggestion',
          f'{row(M, 3)} {p}')
    # 等待防呆期間撤換：Zoe 的聲音是 Ben 的 → 套用被擋；等待中附表那一筆被刪 → 仍要存 → 只接受名字、不學
    ctl('mavoice', 'apply', M, 2); settle()
    held = row(M, 2)[0] != 'Zoe'
    write_db('DELETE FROM ma_retranscribe_suggestion WHERE meeting_id = ? AND speaker_idx = 2', (M,))
    before = max_print_id()
    ctl('mavoice', 'choose', 'keep')
    wait_until(lambda: row(M, 2)[0] == 'Zoe')
    check('等待防呆期間建議被撤換：仍要存 → 只接受名字、不學、沒有新 id', held and row(M, 2)[0] == 'Zoe' and max_print_id() == before,
          f'擋下 {held} {row(M, 2)}')
    # 同名換來源：再做一次重新轉錄產生 Kim2 的建議，畫面沒重讀前資料庫的建議換成同名的 AI 建議 → 套用不學
    win(M, 3, 'Kim2', 1)
    retranscribe(M, {'vectors': {'1': vben, '2': unit(231), '3': unit(232)}})
    s3 = suggestion_of(M, 3)
    if s3 and s3[0] == 'Kim2':
        write_db("UPDATE speakers SET suggestion_reason = '依內容猜：他說了…', suggestion_time = '00:01' WHERE meeting_id = ? AND idx = 3", (M,))
        before = max_print_id()
        ctl('mavoice', 'apply', M, 3)
        wait_until(lambda: row(M, 3)[0] == 'Kim2')
        check('同名但已換成 AI 建議：套用不學、沒有新 id', max_print_id() == before, str(row(M, 3)))
    invariant('核對票')


def case_split(M):
    """分割後只在新場的說話者：F12.15 建議和 declined 一起轉到新場、換新 sid；套用不學（REV-F16impl P2-3）"""
    reset(M, 3)
    win(M, 3, 'Ann', 0)
    retranscribe(M, {'vectors': {'1': unit((M * 10 + 1) % DIM), '2': unit((M * 10 + 2) % DIM), '3': unit(240)}})
    s = suggestion_of(M, 3)
    if not check('分割前：說話者 3 有 declined 的 Ann 建議', s and s[0] == 'Ann' and s[2] == 1, str(s)):
        return
    segs = q("SELECT id, seq, start FROM segments WHERE meeting_id = ? AND kind = 'final' ORDER BY seq", (M,))
    last = segs[-1]
    write_db("UPDATE segments SET speaker = 1 WHERE meeting_id = ? AND speaker = 3 AND id <> ?", (M, last[0]))
    write_db("UPDATE segments SET speaker = 3 WHERE id = ?", (last[0],))
    before_ids = {r[0] for r in q('SELECT id FROM meetings')}
    ctl('editmeeting', M, f'split={last[2]}')
    wait_until(lambda: {r[0] for r in q('SELECT id FROM meetings')} - before_ids, timeout=15)
    new = sorted({r[0] for r in q('SELECT id FROM meetings')} - before_ids)
    if not check('分割出新的一場', bool(new), str(new)):
        return
    N = new[0]
    sn = suggestion_of(N, 3)
    check('只在新場的說話者 3：建議、declined 轉到新場、換新 sid', sn and sn[0] == 'Ann' and sn[2] == 1 and sn[1] != s[1], f'{s} → {sn}')
    before = max_print_id()
    ctl('mavoice', 'apply', N, 3)
    wait_until(lambda: row(N, 3) and row(N, 3)[0] == 'Ann')
    check('新場套用 declined 的建議：名字照套、不學、沒有新 id', row(N, 3) and row(N, 3)[0] == 'Ann' and row(N, 3)[3] == 0 and max_print_id() == before, str(row(N, 3)))


def restart_seed(M):
    """重建已提交、還沒完成就結束 app：Amy 學（1）、Bob 不學（0），對調編號"""
    reset(M, 3)
    win(M, 1, 'Amy', 1)
    win(M, 2, 'Bob', 0)
    v = {i: unit((M * 10 + i) % DIM) for i in (1, 2, 3)}
    retranscribe(M, {'map': {'1': 2, '2': 1}, 'vectors': {'1': v[2], '2': v[1], '3': v[3]}, 'skipComplete': True})
    state = {'meeting': M, 'before': max_print_id(), 'rebuild': q('SELECT op_id FROM ma_voice_rebuild WHERE meeting_id = ?', (M,)),
             'pending': q('SELECT op_id FROM ma_retranscribe_pending WHERE meeting_id = ?', (M,))}
    (OUT / 'restart-state.json').write_text(json.dumps(state))
    check('重啟前：留下標記佇列和 F12.15 pending', bool(state['rebuild']) and bool(state['pending']), str(state))


def restart_check():
    state = json.loads((OUT / 'restart-state.json').read_text())
    M = state['meeting']
    wait_until(lambda: not q('SELECT 1 FROM ma_retranscribe_pending WHERE meeting_id = ?', (M,)), timeout=15)
    check('重開：標記佇列被清掉（不學）', not q('SELECT 1 FROM ma_voice_rebuild WHERE meeting_id = ?', (M,)))
    check('重開：F12.15 pending 由復原入口消耗', not q('SELECT 1 FROM ma_retranscribe_pending WHERE meeting_id = ?', (M,)))
    amy = q("SELECT idx, learn_voice FROM speakers WHERE meeting_id = ? AND name = 'Amy'", (M,))
    bob = q("SELECT idx, learn_voice FROM speakers WHERE meeting_id = ? AND name = 'Bob'", (M,))
    amy_p = prints(M, amy[0][0]) if amy else []
    check('重開：Amy（學）照新聲音重學、來源 retranscribe', amy and amy[0][1] == 1 and amy_p and amy_p[-1] > state['before'] and source_of(amy_p[-1]) == 'retranscribe',
          f'{amy} {amy_p}')
    check('重開：Bob（不學）旗標 0、沒有聲紋', bob and bob[0][1] == 0 and not prints(M, bob[0][0]), str(bob))
    invariant('重開')


def main():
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
    for case in (case_rename, case_guard, case_merge, case_undo, case_people_and_delete, case_global_off_rename,
                 case_retranscribe_declined, case_tag_rebuild, case_tickets, case_split, case_receipt, case_pools, case_rediarize):
        try:
            case(M)
        except Exception as e:  # noqa: BLE001
            check(f'{case.__name__} 跑完', False, repr(e))
    ctl('malearn', 'global', 'on')


if __name__ == '__main__':
    try:
        main()
    finally:
        (OUT / f'results-{args.phase}.json').write_text(json.dumps(results, ensure_ascii=False, indent=1))
    bad = [r for r in results if not r['ok']]
    print(f'F16：{len(results) - len(bad)}/{len(results)} 通過')
    sys.exit(1 if bad else 0)
