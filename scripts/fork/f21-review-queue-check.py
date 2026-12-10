#!/usr/bin/env python3
"""待確認可以連續回答（requirements F21、fork design §F21.3）。check.sh #23。

<SHIYIN_HOME> <shiyinctl>：對一個用暫存 SHIYIN_HOME、測試 bundle id 開著的 DEBUG 版（-llmProvider none 啟動，這裡用
llmprovider、llmkey、llmurl 只放記憶體地改成假整理工具 scripts/dev/fake-llm-server.py，每次回應等幾秒）：
  - 示範會議放 4 題待確認（Q3 是是非題）；回答 Q1（第 1 個修正開始），修正中回答 Q2、確認 Q3、回答 Q4、再送一次 Q2：
    都不被「還在處理中」擋下；排成第 2、3 個修正；Q1、Q2、Q4 算修正中；Q3 馬上拿掉、第 1 個修正存回（假整理工具故意回舊的、
    還有 Q3 的紀錄）後也不會回來；假整理工具依序收到 Q1、Q2、Q4 的回答各一次；全部做完、沒有失敗；
  - 取消：修正中、排隊中按「取消」，兩個都取消，題目回到待確認，不再送整理工具；
  - --control：mareviewqueue off（上游的行為）時，修正中回答 Q2 被「還在處理中」擋下、只有 1 個修正；
    mareviewqueue reapply off 時，修正中確認的 Q3 被第 1 個修正存回的舊紀錄蓋回來。
  - --phase crash-*（FIX-UF4，fork design §F21.3；check.sh 依序換階段、重開同一個 SHIYIN_HOME）：修正存回紀錄後、回呼前連續意外結束，
    上游啟動時標 failed、不經 onFinished：
    crash-seed：回答 Q1、修正中確認 Q3（記進 payload）後 kill -9（--kill-pid，核對是 --app 的程序）；
    crash-prepare：app 關著，紀錄改回還有 Q3 的舊紀錄（等於已經存回）、crashes 設 1（等於前一次意外結束）；
    crash-control：帶 -maReviewQueueStartupOff YES 開（失效對照）：工作 failed、Q3 回來了；
    crash-fix：一般開：Q3 拿掉、payload 有 maReapplied；再把 Q3 放回紀錄（之後的修正又問了同一題）；
    crash-idem：重開：Q3 留著、沒有再做（冪等）。
用法：python3 scripts/fork/f21-review-queue-check.py <SHIYIN_HOME> <shiyinctl> --out <資料夾> [--control] [--fixtures <fixtures.json>]
      [--phase crash-seed|crash-prepare|crash-control|crash-fix|crash-idem] [--kill-pid <pid> --app <測試 app 路徑>]
exit 0 通過、1 不符、2 沒辦法跑。
"""
import argparse
import json
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument('home', type=Path)
ap.add_argument('ctl', type=Path)
ap.add_argument('--out', type=Path)
ap.add_argument('--control', action='store_true')
ap.add_argument('--fixtures', type=Path, default=ROOT / 'shared/golden/fixtures.json')
ap.add_argument('--phase', default='main', choices=['main', 'crash-seed', 'crash-prepare', 'crash-control', 'crash-fix', 'crash-idem'])
ap.add_argument('--kill-pid', type=int)
ap.add_argument('--app')
args = ap.parse_args()
OUT = (args.out or Path(tempfile.mkdtemp(prefix='f21-'))).resolve()
OUT.mkdir(parents=True, exist_ok=True)
LOG = open(OUT / ('f21.log' if args.phase == 'main' else 'f21-crash.log'), 'w' if args.phase in ('main', 'crash-seed') else 'a')
results = []
seq = [0]
DELAY = 5
Q = ['F21 測試題一：負責人是誰？', 'F21 測試題二：截止日是哪天？', 'F21 測試題三：預算是一百萬嗎？', 'F21 測試題四：下次開會在哪裡？']
A = {0: 'F21 回答一：王小明', 1: 'F21 回答二：五月一日', 3: 'F21 回答四：三樓會議室'}
BUSY = '還在處理中'
QUEUED = '已排在目前的修正之後'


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


def wait(pred, timeout=30):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if pred():
                return True
        except (KeyError, TypeError, IndexError):
            pass
        time.sleep(0.3)
    return False


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


CRASH = OUT / 'crash.json'
PORT = free_port()
REQ_LOG = OUT / 'llm-requests.jsonl'
MODE_FILE = OUT / 'llm-mode.json'
MODE_FILE.write_text('{}')
server = subprocess.Popen([sys.executable, str(ROOT / 'scripts/dev/fake-llm-server.py'), str(REQ_LOG), str(PORT), '--mode-file', str(MODE_FILE)],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def mode(obj):
    """假整理工具的行為：寫模式檔（假伺服器每個請求前看 mtime；腳本可能在連不到 127.0.0.1 的沙箱裡跑）"""
    tmp = MODE_FILE.with_suffix('.tmp')
    tmp.write_text(json.dumps(obj, ensure_ascii=False))
    tmp.replace(MODE_FILE)
    time.sleep(0.05)


def requests_with_answers():
    """送整理工具的修正請求：每個請求裡出現哪幾個回答（照收到的順序）"""
    out = []
    if not REQ_LOG.exists():
        return out
    for line in REQ_LOG.read_text().splitlines():
        try:
            text = json.dumps(json.loads(line).get('body'), ensure_ascii=False)
        except ValueError:
            continue
        found = [k for k, v in sorted(A.items()) if v in text]
        if found or 'F21 回答' in text:
            out.append(found)
    return out


def state(M):
    return read_json(['mareviewqueue', 'state', M, ], 'state') or {}


def notes_json(M):
    con = sqlite3.connect(f'file:{args.home / "shiyin.sqlite"}?mode=ro', uri=True)
    row = con.execute('SELECT notes FROM meetings WHERE id = ?', (M,)).fetchone()
    con.close()
    return json.loads(row[0]) if row and row[0] else None


def with_items(base, questions):
    n = json.loads(json.dumps(base))
    n['reviewItems'] = [{'time': f'00:0{i + 1}', 'question': q, 'yesNo': q == Q[2]} for i, q in enumerate(Q) if q in questions]
    return n


def reset(M, base):
    ctl('editnotes', M, json.dumps(with_items(base, Q), ensure_ascii=False))
    return wait(lambda: [r['question'] for r in (notes_json(M) or {}).get('reviewItems', [])] == Q, 15)


def idle(M):
    return wait(lambda: all(j['status'] not in ('queued', 'running') for j in state(M).get('jobs', [])), 90)


def review(M, qi, text):
    """回答第 qi 題：照畫面的做法用現在紀錄裡的題號（確認、略過後題號會往前移）"""
    items = [r['question'] for r in (notes_json(M) or {}).get('reviewItems', [])]
    index = items.index(Q[qi]) if Q[qi] in items else -1
    ctl('review', M, json.dumps({str(index): text}, ensure_ascii=False), '')


def fmt_jobs(st):
    return [f'#{j["id"]} {j["status"]} {[a["question"][:9] for a in j["answers"]]} 確認{[q[:9] for q in j["confirmed"]]}' for j in st.get('jobs', [])]


def main():
    if not (args.home / 'shiyin.sqlite').exists():
        sys.exit('DEBUG 版要先用這個 SHIYIN_HOME 開著')
    time.sleep(1)   # 假整理工具起來
    ctl('seedfixtures', args.fixtures, 'zh')
    time.sleep(3)
    con = sqlite3.connect(f'file:{args.home / "shiyin.sqlite"}?mode=ro', uri=True)
    ids = [r[0] for r in con.execute("SELECT id FROM meetings WHERE deleted_at IS NULL AND notes IS NOT NULL ORDER BY id")]
    con.close()
    if not check('前置／有會議紀錄的示範會議', ids, f'{ids}'):
        return
    M = ids[0]
    base = notes_json(M)
    ctl('llmkey', 'anthropic', 'sk-ant-f21-test')
    ctl('llmprovider', 'anthropic')
    ctl('llmurl', 'anthropic', f'http://127.0.0.1:{PORT}')
    ctl('mareviewqueue', 'on')
    ctl('mareviewqueue', 'clear')
    if not check('前置／示範會議放 4 題待確認', reset(M, base) and idle(M)):
        return

    # 修正中連續回答（假整理工具：第 1 個修正回舊的、還有 Q2～Q4 的紀錄；第 2 個回只剩 Q4；第 3 個回沒有待確認）
    mode({'delay': DELAY, 'notes_sequence': [with_items(base, Q[1:]), with_items(base, [Q[3]]), with_items(base, [])]})
    before = len(requests_with_answers())
    review(M, 0, A[0])
    if not check('前置／回答 Q1：第 1 個修正開始', wait(lambda: any(j['status'] == 'running' for j in state(M)['jobs']), 15),
                 f'{fmt_jobs(state(M))}'):
        return
    notices = []
    review(M, 1, A[1]); s1 = state(M); notices.append(s1.get('notice', ''))
    review(M, 2, '是'); s2 = state(M); notices.append(s2.get('notice', ''))
    review(M, 3, A[3]); s3 = state(M); notices.append(s3.get('notice', ''))
    review(M, 1, 'F21 重複送出的回答')   # 同一題再送一次（還在排隊）
    s4 = state(M)
    active = [j for j in s4.get('jobs', []) if j['status'] in ('queued', 'running')]
    check('修正中連續回答：都沒有被「還在處理中」擋下，送出要改內容的回答時提示已排隊（F21.1、F21.2）',
          not any(BUSY in n for n in notices) and QUEUED in notices[0] and QUEUED in notices[2], f'{notices}')
    check('排成 3 個修正，照送出的順序（Q1、Q2、Q4 各一個），同一題重複送出沒有多排（F21.1）',
          [[a['question'] for a in j['answers']] for j in active] == [[Q[0]], [Q[1]], [Q[3]]], f'{fmt_jobs(s4)}')
    check('確認 Q3 馬上從紀錄拿掉，並記在執行中的修正（F21.1）',
          Q[2] not in s2.get('reviewItems', []) and any(Q[2] in j['confirmed'] for j in s2.get('jobs', []) if j['status'] == 'running'),
          f'紀錄 {[q[:9] for q in s2.get("reviewItems", [])]}；{fmt_jobs(s2)}')
    check('Q1、Q2、Q4 都算修正中（不出現在待確認，F21.2）',
          set(s4.get('revisingQuestions', [])) == {Q[0], Q[1], Q[3]}, f'{[q[:9] for q in s4.get("revisingQuestions", [])]}')
    # 第 1 個做完、存回舊的紀錄之後：Q3 不會回來
    first = active[0]['id'] if active else -1
    got = wait(lambda: next(j for j in state(M)['jobs'] if j['id'] == first)['status'] in ('done', 'failed'), DELAY * 4)
    after_first = notes_json(M) or {}
    check('第 1 個修正存回（假整理工具回了還有 Q3 的舊紀錄）後，Q3 沒有回來（F21.1）',
          got and Q[2] not in [r['question'] for r in after_first.get('reviewItems', [])],
          f'紀錄 {[r["question"][:9] for r in after_first.get("reviewItems", [])]}')
    done = idle(M)
    final = state(M)
    news = requests_with_answers()[before:]
    check('全部做完、沒有失敗；最後沒有待確認', done and all(j['status'] == 'done' for j in final['jobs'] if j['id'] >= first)
          and final.get('reviewItems') == [], f'{fmt_jobs(final)}；紀錄 {final.get("reviewItems")}')
    check('假整理工具依序收到 Q1、Q2、Q4 的回答各一次，沒有重複、沒有少（F21.1）', news == [[0], [1], [3]], f'{news}')

    # 取消：修正中、排隊中一起取消，題目回到待確認
    if check('取消／前置：重新放 4 題', reset(M, base) and idle(M)):
        mode({'delay': DELAY, 'notes_sequence': [with_items(base, Q[1:]), with_items(base, Q[2:])]})
        before = len(requests_with_answers())
        review(M, 0, A[0])
        wait(lambda: any(j['status'] == 'running' for j in state(M)['jobs']), 15)
        review(M, 1, A[1])
        queued = [j for j in state(M)['jobs'] if j['status'] in ('queued', 'running')]
        ctl('cancel', M)
        ok = wait(lambda: all(j['status'] not in ('queued', 'running') for j in state(M)['jobs']), 15)
        time.sleep(DELAY + 2)
        st = state(M)
        check('取消：修正中、排隊中的修正都取消，題目回到待確認，排著的不再送整理工具（F21.3）',
              ok and len(queued) == 2 and all(j['status'] == 'cancelled' for j in st['jobs'] if j['id'] in {q['id'] for q in queued})
              and st.get('revisingQuestions') == [] and st.get('reviewItems') == Q and len(requests_with_answers()) - before <= 1,
              f'{fmt_jobs(st)}；修正中 {st.get("revisingQuestions")}；送出 {requests_with_answers()[before:]}')

    if args.control:
        say('--- 失效對照：mareviewqueue off（上游的行為）時修正中再回答被擋下')
        ctl('mareviewqueue', 'off')
        if check('對照／前置：重新放 4 題', reset(M, base) and idle(M)):
            mode({'delay': DELAY, 'notes_sequence': [with_items(base, Q[1:])]})
            review(M, 0, A[0])
            wait(lambda: any(j['status'] == 'running' for j in state(M)['jobs']), 15)
            review(M, 1, A[1])
            st = state(M)
            active = [j for j in st['jobs'] if j['status'] in ('queued', 'running')]
            check('失效對照：Q2 被「還在處理中」擋下、只有 1 個修正（新測試會判成不符）',
                  BUSY in st.get('notice', '') and len(active) == 1, f'提示 {st.get("notice")}；{fmt_jobs(st)}')
            idle(M)
        ctl('mareviewqueue', 'on')
        say('--- 失效對照：mareviewqueue reapply off 時，修正中確認的題目被存回的舊紀錄蓋回來')
        ctl('mareviewqueue', 'reapply', 'off')
        if check('對照／前置：重新放 4 題（reapply off）', reset(M, base) and idle(M)):
            mode({'delay': DELAY, 'notes_sequence': [with_items(base, Q[1:])]})
            review(M, 0, A[0])
            wait(lambda: any(j['status'] == 'running' for j in state(M)['jobs']), 15)
            review(M, 2, '是')
            idle(M)
            items = [r['question'] for r in (notes_json(M) or {}).get('reviewItems', [])]
            check('失效對照：不再拿掉時 Q3 回來了（新測試的「Q3 沒有回來」會判成不符）', Q[2] in items, f'{[q[:9] for q in items]}')
        ctl('mareviewqueue', 'reapply', 'on')
    mode({})


def db_rw():
    return sqlite3.connect(str(args.home / 'shiyin.sqlite'), timeout=10)


def job_row(job):
    con = sqlite3.connect(f'file:{args.home / "shiyin.sqlite"}?mode=ro', uri=True)
    row = con.execute('SELECT status, crashes, error, payload FROM jobs WHERE id = ?', (job,)).fetchone()
    con.close()
    return row and {'status': row[0], 'crashes': row[1], 'error': row[2] or '', 'payload': json.loads(row[3] or '{}')}


def items(M):
    return [r['question'] for r in (notes_json(M) or {}).get('reviewItems', [])]


def owned(pid, app):
    out = subprocess.run(['ps', '-o', 'command=', '-p', str(pid)], capture_output=True, text=True).stdout
    return bool(app) and f'{app}/Contents/MacOS/Shiyin' in out


def crash_seed():
    if not (args.home / 'shiyin.sqlite').exists():
        sys.exit('DEBUG 版要先用這個 SHIYIN_HOME 開著')
    time.sleep(1)
    ctl('seedfixtures', args.fixtures, 'zh')
    time.sleep(3)
    con = sqlite3.connect(f'file:{args.home / "shiyin.sqlite"}?mode=ro', uri=True)
    ids = [r[0] for r in con.execute("SELECT id FROM meetings WHERE deleted_at IS NULL AND notes IS NOT NULL ORDER BY id")]
    con.close()
    if not check('意外結束／前置：有會議紀錄的示範會議', ids, f'{ids}'):
        return
    M = ids[0]
    base = notes_json(M)
    ctl('llmkey', 'anthropic', 'sk-ant-f21-test')
    ctl('llmprovider', 'anthropic')
    ctl('llmurl', 'anthropic', f'http://127.0.0.1:{PORT}')
    if not check('意外結束／前置：放 4 題待確認', reset(M, base) and idle(M)):
        return
    mode({'delay': 600, 'notes_sequence': [with_items(base, Q[1:])]})   # 修正一直做不完：在執行中 kill
    review(M, 0, A[0])
    if not check('意外結束／前置：回答 Q1，修正開始', wait(lambda: any(j['status'] == 'running' for j in state(M)['jobs']), 15)):
        return
    review(M, 2, '是')
    st = state(M)
    running = [j for j in st['jobs'] if j['status'] == 'running']
    ok = check('意外結束／前置：修正中確認 Q3，馬上拿掉、記進執行中修正的 payload',
               len(running) == 1 and Q[2] in running[0]['confirmed'] and Q[2] not in items(M), f'{fmt_jobs(st)}；紀錄 {[q[:9] for q in items(M)]}')
    if not ok:
        return
    if not (args.kill_pid and owned(args.kill_pid, args.app)):
        check('意外結束／kill -9 的對象是這次的測試版', False, f'pid {args.kill_pid}')
        return
    os.kill(args.kill_pid, signal.SIGKILL)
    gone = wait(lambda: not owned(args.kill_pid, args.app), 10)
    row = job_row(running[0]['id']) if gone else None
    check('意外結束／kill -9：app 結束、修正停在執行中', gone and row and row['status'] == 'running', f'{row and row["status"]}')
    CRASH.write_text(json.dumps({'meeting': M, 'job': running[0]['id'], 'saved': with_items(base, Q[1:])}, ensure_ascii=False))


def crash_prepare():
    c = json.loads(CRASH.read_text())
    con = db_rw()
    con.execute('UPDATE meetings SET notes = ? WHERE id = ?', (json.dumps(c['saved'], ensure_ascii=False), c['meeting']))
    con.execute('UPDATE jobs SET crashes = 1 WHERE id = ? AND status = ?', (c['job'], 'running'))
    con.commit(); con.close()
    row = job_row(c['job'])
    check('意外結束／準備：紀錄改回還有 Q3 的舊紀錄（等於已經存回）、crashes=1（等於前一次意外結束）',
          row['status'] == 'running' and row['crashes'] == 1 and Q[2] in items(c['meeting']), f'{row["status"]} crashes={row["crashes"]}；紀錄 {[q[:9] for q in items(c["meeting"])]}')


def crash_after_start(phase):
    c = json.loads(CRASH.read_text())
    M, job = c['meeting'], c['job']
    time.sleep(2)
    row = job_row(job)
    st = state(M)
    startup = [h for h in st.get('history', []) if h.get('startup')]
    now = items(M)
    detail = f'工作 {row["status"]} crashes={row["crashes"]} 記號 {row["payload"].get("maReapplied")}；紀錄 {[q[:9] for q in now]}；啟動處理 {startup}'
    if phase == 'crash-control':
        check('失效對照（-maReviewQueueStartupOff YES）：上游標 failed（意外結束 2 次）、Q3 回來了（新測試會判成不符）',
              row['status'] == 'failed' and '意外結束了 2 次' in row['error'] and Q[2] in now and 'maReapplied' not in row['payload'], detail)
    elif phase == 'crash-fix':
        ok = check('意外結束達上限：重開後 Q3 拿掉、Q2、Q4 留著，payload 記 maReapplied（FIX-UF4）',
                   row['status'] == 'failed' and now == [Q[1], Q[3]] and row['payload'].get('maReapplied') == job
                   and any(h.get('job') == job and h.get('reapplied') == 1 for h in startup), detail)
        if ok:   # 之後的修正又問了同一題：放回 Q3
            ctl('editnotes', M, json.dumps(c['saved'], ensure_ascii=False))
            check('冪等／前置：把 Q3 放回紀錄', wait(lambda: Q[2] in items(M), 15), f'{[q[:9] for q in items(M)]}')
    elif phase == 'crash-idem':
        check('冪等：再重開不再拿掉（Q3 留著、啟動時沒有處理任何工作）',
              row['status'] == 'failed' and Q[2] in now and row['payload'].get('maReapplied') == job and not startup, detail)


try:
    if args.phase == 'main':
        main()
    elif args.phase == 'crash-seed':
        crash_seed()
    elif args.phase == 'crash-prepare':
        crash_prepare()
    else:
        crash_after_start(args.phase)
finally:
    server.terminate()
failed = [n for n, ok, _ in results if not ok]
say(f'結果：{len(results) - len(failed)}/{len(results)} PASS' + (f'；FAIL：{failed}' if failed else ''))
(OUT / ('summary.json' if args.phase == 'main' else f'summary-{args.phase}.json')).write_text(json.dumps([{'name': n, 'pass': ok, 'detail': d} for n, ok, d in results], ensure_ascii=False, indent=2))
sys.exit(1 if failed else 0)
