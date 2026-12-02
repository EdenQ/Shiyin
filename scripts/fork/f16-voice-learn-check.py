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


def main():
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
    for case in (case_rename, case_guard, case_merge, case_undo, case_people_and_delete, case_global_off_rename,
                 case_retranscribe_declined, case_tag_rebuild, case_rediarize):
        try:
            case(M)
        except Exception as e:  # noqa: BLE001
            check(f'{case.__name__} 跑完', False, repr(e))
    ctl('malearn', 'global', 'on')


if __name__ == '__main__':
    try:
        main()
    finally:
        (OUT / 'results.json').write_text(json.dumps(results, ensure_ascii=False, indent=1))
    bad = [r for r in results if not r['ok']]
    print(f'F16：{len(results) - len(bad)}/{len(results)} 通過')
    sys.exit(1 if bad else 0)
