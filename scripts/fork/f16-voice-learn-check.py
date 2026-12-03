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
ap.add_argument('--phase', choices=('all', 'restart-seed', 'restart-check', 'r81-seed', 'r81-downgrade', 'r81-check'), default='all')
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
            'receipt.callbackWithoutAttemptNotClaimed', 'receipt.firstTranscriptionClaims')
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


def must_fail(case, M, skip, label):
    """把 skip 裡的指令（開頭相符）變成沒有作用，再跑一次案例：那一次一定要有 FAIL，否則案例在關鍵動作沒發生時也會通過"""
    global ctl
    start = len(results)

    def filtered(*a):
        if any(tuple(map(str, a[:len(s)])) == s for s in skip):
            return
        _ctl_real(*a)
    ctl = filtered
    try:
        case(M)
    except Exception:  # noqa: BLE001
        results.append({'check': 'exception', 'ok': False, 'detail': ''})
    finally:
        ctl = _ctl_real
    trial = results[start:]
    del results[start:]
    fails = [r['check'] for r in trial if not r['ok']]
    print(f'  （失效對照 {label}：{len(trial)} 項，失敗 {len(fails)}）', flush=True)
    check(f'失效對照：{label} 沒作用時案例一定 FAIL', bool(fails), '、'.join(fails[:2]))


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


MUST = [
    (case_merge_global_off, [('mergespeaker',)], 'mergespeaker'),
    (case_quality, [('malearn', 'failsource')], 'malearn failsource'),
    (case_first_transcription, [('tagspeaker',)], 'tagspeaker（沒有標記）'),
    (case_no_voice, [('mavoice', 'apply')], 'mavoice apply'),
    (case_fingerprint_reload, [('select',)], 'select（沒有重讀）'),
    (case_guard_entries, [('mavoice', 'applyall'), ('malearn', 'reviewyes')], 'applyall／reviewyes'),
    (case_meeting_merge, [('editmeeting',)], 'editmeeting merge'),
]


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
    state = {'meeting': M, 'bob': prints(M, 2), 'amyPerson': person('Amy'), 'bobPerson': person('Bob')}
    (OUT / 'r81-state.json').write_text(json.dumps(state))
    check('R81：快照裡 Amy 是 1、現在是 0、沒有樣本；Bob 仍 1', flags.get(1) is True and row(M, 1)[3] == 0 and not prints(M, 1)
          and row(M, 2)[3] == 1, f'{flags} {row(M, 1)} {row(M, 2)}')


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
    got, want = schema(DB), schema(legacy)
    check('R81：退回後的結構跟 migrator 跑到 ma_retranscribe_v2 的舊庫相同（表、索引、欄、migration）', got == want,
          f'多 {sorted(got[0] - want[0])} 少 {sorted(want[0] - got[0])} 欄不同 {[n for n in want[1] if got[1].get(n) != want[1][n]]} '
          f'migration 差 {sorted(got[2] ^ want[2])}')
    M = json.loads((OUT / 'r81-state.json').read_text())['meeting']
    check('R81：舊庫裡有 R81 快照、Amy 現在 0', bool(q('SELECT 1 FROM meeting_edits WHERE meeting_id = ?', (M,))) and row(M, 1)[3] == 0)


def r81_check():
    state = json.loads((OUT / 'r81-state.json').read_text())
    M = state['meeting']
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
    phase = {'r81-seed': r81_seed, 'r81-downgrade': r81_downgrade, 'r81-check': r81_check}.get(args.phase)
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
    for case in (case_rename, case_guard, case_merge, case_undo, case_people_and_delete, case_global_off_rename,
                 case_retranscribe_declined, case_tag_rebuild, case_tickets, case_receipt, case_pools, case_rediarize,
                 *[c for c, _, _ in MUST]):
        try:
            case(M)
        except Exception as e:  # noqa: BLE001
            check(f'{case.__name__} 跑完', False, repr(e))
    for case, skip, label in MUST:   # 失效對照：關鍵動作沒作用時一定 FAIL（REV4-F16impl）
        try:
            must_fail(case, M, skip, label)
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
