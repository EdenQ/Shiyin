#!/usr/bin/env python3
"""f16-voice-learn-check.py（check.sh 第 17 項）的自我檢查：不開 app，把 app 和資料庫的 I/O 換成替身，
「好的世界」案例要全部 PASS；讓某一個關鍵動作失效（B 指令沒作用、回滾的 B 認領了 A、Kim2 沒產生、改名沒做完…）時，
那個案例一定要出現 FAIL（REV2-F16impl P2-3：關鍵動作沒發生時也報通過的反例）。

用法：python3 scripts/fork/f16-voice-learn-check-test.py
"""
import importlib.util
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load():
    tmp = tempfile.mkdtemp(prefix='f16-selftest-')
    argv = sys.argv
    sys.argv = ['f16', tmp, '/usr/bin/true', '--out', tmp]
    try:
        spec = importlib.util.spec_from_file_location('f16check', ROOT / 'scripts/fork/f16-voice-learn-check.py')
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.argv = argv
    return mod


def noop(*a, **k):
    return None


def common(m):
    for name in ('reset', 'win', 'write_db', 'invariant', 'settle'):
        setattr(m, name, noop)
    m.wait_until = lambda cond, timeout=10, step=0.25: bool(cond())
    m.results.clear()


# ---------- case_receipt ----------

def receipt_world(m, mutate):
    st = {'row': None, 'n': 0}

    def run(M, spec, name):
        if name == 'B' and mutate == 'b-noop':
            return {}
        fixed = spec.get('fixedReceipt')
        receipt = fixed if fixed is not None else -(10 + st['n'])
        st['n'] += 1
        if spec.get('failSave'):
            if mutate in ('b-claims', 'd2-claims') and ((name == 'B' and mutate == 'b-claims') or (name == 'D2' and mutate == 'd2-claims')):
                st['row'] = None
            if mutate == 'b-not-rolled-back' and name == 'B':
                return {'receipt': receipt, 'saved': True, 'completed': True}
            return {'receipt': receipt, 'saved': False, 'completed': mutate != 'b-no-complete' or name != 'B'}
        st['row'] = (f'op{st["n"]}', receipt, '[{"idx":3,"name":"Tia"}]')
        st['attempt'] = f'att{st["n"]}'
        return {'receipt': receipt, 'saved': True, 'completed': False, 'attempt': st['attempt']}

    def ctl(*a):
        if a[:2] == ('mavoice', 'complete') and st['row'] is not None:
            attempt_ok = len(a) < 5 or a[4] == st.get('attempt') or mutate == 'same-second-old-claims'
            if (a[3] == st['row'][1] and attempt_ok) or mutate == 'old-callback-claims':
                st['row'] = None

    m.run_retranscribe = run
    m.ctl = ctl
    m.add_tag = lambda M, s, n: True
    m.rebuild_row = lambda M: st['row']
    m.q = lambda sql, p=(): [(3,)] if "name = 'Tia'" in sql else ([(1,)] if 'ma_retranscribe_pending' in sql else [])
    m.prints = lambda M, i: []
    m.max_print_id = lambda: 0
    m.sources = lambda: []
    m.snapshot_full = lambda M: (st['row'],)


# ---------- case_tickets ----------

def tickets_world(m, mutate):
    st = {'rt': 0, 'speakers': {1: ['Ben', 'manual', 6, 1, None], 2: ['Zoe', 'manual', 7, 1, None], 3: ['Kim', 'manual', 8, 1, None]},
          'guard': [], 'maxid': 10,
          'prints': {3: []}, 'sources': [], 'sug': {2: ('Zoe', 'sid2', 0, 'h2'), 3: ('Kim', 'sid3', 0, 'h3')}}

    def retranscribe(M, spec):
        st['rt'] += 1
        if st['rt'] == 1:
            st['speakers'][2] = ['說話者 2', 'default', None, 1, 'Zoe']
            st['speakers'][3] = ['說話者 3', 'default', None, 1, 'Kim']
        if st['rt'] == 2:
            if mutate == 'no-kim2':
                st['sug'].pop(3, None)
                st['speakers'][3][4] = None
            else:
                st['sug'][3] = ('Kim2', 'sid4', 0, 'h4')
                st['speakers'][3] = ['說話者 3', 'default', None, 1, 'Kim2']

    def win(M, idx, name, learn):
        st['speakers'][idx][0] = name

    def ctl(*a):
        if a[:2] == ('mavoice', 'apply'):
            idx = a[3]
            if idx == 2:
                st['guard'] = [{'idx': 2, 'meetingId': a[2]}]
                return
            if mutate == 'apply-unfinished':
                return
            s = st['speakers'][idx]
            s[0], s[4] = s[4], None
            if st['rt'] == 1 or mutate == 'stale-learns':
                st['maxid'] += 1
                st['prints'][3] = [st['maxid']]
                st['sources'] = st['sources'] + [(st['maxid'], 'suggestion')]
        if a[:3] == ('mavoice', 'choose', 'keep'):
            st['guard'] = []
            s = st['speakers'][2]
            s[0], s[4] = 'Zoe', None

    def vstate():
        return {'speakers': [{'idx': i, 'suggestion': {'sid': 'other' if mutate == 'sid-mismatch' else st['sug'][i][1]}}
                             for i in st['sug']], 'guard': st['guard']}

    def wdc(sql, p=()):
        if mutate == 'sql-noop':
            return 0
        if 'DELETE FROM ma_retranscribe_suggestion' in sql:
            st['sug'].pop(2, None)
        return 1

    m.retranscribe = retranscribe
    m.win = win
    m.ctl = ctl
    m.vstate = vstate
    m.write_db_count = wdc
    m.suggestion_of = lambda M, idx: st['sug'].get(idx)
    m.row = lambda M, idx: tuple(st['speakers'][idx]) if idx in st['speakers'] else None
    m.prints = lambda M, idx: st['prints'].get(idx, [])
    m.max_print_id = lambda: st['maxid']
    m.sources = lambda: list(st['sources'])
    m.source_of = lambda vid: 'suggestion'
    m.q = lambda sql, p=(): [('依內容猜', '00:01')] if 'suggestion_reason, suggestion_time' in sql else []
    m.applied = lambda M, idx, name, timeout=10: st['speakers'][idx][0] == name and st['speakers'][idx][4] is None


CASES = [
    ('case_receipt', receipt_world, [None, 'b-noop', 'b-claims', 'b-not-rolled-back', 'b-no-complete', 'd2-claims', 'old-callback-claims',
                                       'same-second-old-claims']),
    ('case_tickets', tickets_world, [None, 'no-kim2', 'apply-unfinished', 'sid-mismatch', 'sql-noop', 'stale-learns']),
]


def must_fail_semantics():
    """must_fail 本身（REV5-F16impl P3）：指定的斷言失敗才算負對照成功；只有別的斷言失敗、或案例丟例外（環境錯誤）都算失效對照 FAIL"""
    out = []
    for label, body, want in (
        ('指定的斷言失敗', lambda m: m.check('關鍵：結果', m.state['hit']), True),
        ('只有別的斷言失敗', lambda m: (m.check('關鍵：結果', True), m.check('旁支：別的', m.state['hit'])), False),
        ('案例丟例外', lambda m: (_ for _ in ()).throw(RuntimeError('環境錯誤')), False),
    ):
        m = load()
        m.results.clear()
        m.state = {'hit': False}
        m._ctl_real = lambda *a: m.state.__setitem__('hit', True)
        m.cleanup_after_trial = noop

        def case(M, m=m, body=body):
            m.ctl('key')
            body(m)
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()):
            m.must_fail(case, 1, [('key',)], label, ['關鍵：'])
        got = bool(m.results) and m.results[-1]['ok']
        ok = got == want
        print(('ok   ' if ok else 'FAIL ') + f'must_fail {label}：失效對照 {"通過" if got else "FAIL"}（應該 {"通過" if want else "FAIL"}）')
        if not ok:
            out.append(f'must_fail {label}')
    # 逐條（AllOf，P3-KEEP0）：列出的斷言全部 FAIL 才算命中；只有一部分 FAIL 時整組 FAIL
    for label, failing, want in (('逐條全部失敗', ('甲', '乙', '丙'), True), ('逐條只有兩條失敗', ('甲', '乙'), False),
                                 ('逐條只有一條失敗', ('甲',), False)):
        m = load()
        m.results.clear()
        m._ctl_real = noop
        m.cleanup_after_trial = noop

        def case(M, m=m, failing=failing):
            for k in ('甲', '乙', '丙'):
                m.check(f'結果（{k}）：說明', k not in failing)
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()):
            m.must_fail(case, 1, [], label, m.AllOf(f'結果（{k}）' for k in ('甲', '乙', '丙')))
        got = bool(m.results) and m.results[-1]['ok']
        ok = got == want
        print(('ok   ' if ok else 'FAIL ') + f'must_fail {label}：失效對照 {"通過" if got else "FAIL"}（應該 {"通過" if want else "FAIL"}）')
        if not ok:
            out.append(f'must_fail {label}')
    m = load()
    df22 = [e for _, _, _, e in m.POST if e is m.DF22_KEPT]
    ok = len(df22) == 2 and len(m.DF22_KEPT) == 6
    print(('ok   ' if ok else 'FAIL ') + 'DF22、legacyreopen 的失效對照逐條列出 6 個具名斷言')
    if not ok:
        out.append('DF22 逐條')
    # S9FIX：復原的提示有失效對照（malearn undonotice off），逐條列出合併復原（全域開、關）兩個斷言
    notice = [(c, e) for c, _, _, e in m.POST if getattr(c, 'entry', None) == 'undonotice']
    ok = (len(notice) == 1 and isinstance(notice[0][1], m.AllOf) and len(notice[0][1]) == 2
          and getattr(notice[0][0], 'of', None) == 'case_undo_notice')
    print(('ok   ' if ok else 'FAIL ') + '復原的提示：失效對照逐條列出合併復原的 2 個斷言')
    if not ok:
        out.append('復原的提示 逐條')
    return out


def review_probes():
    """REV-VP2post 的反例：原本會漏的情況現在一定被抓到"""
    import contextlib
    import io
    import sqlite3
    out = []

    def report(name, ok):
        print(('ok   ' if ok else 'FAIL ') + name)
        if not ok:
            out.append(name)

    # P2-1：防呆矩陣只有「擋下」前置失敗、沒跑到任何「仍要存」的結果 → 失效對照不能算成功
    m = load()
    common(m)
    m.retranscribe = noop
    m.suggestion_of = lambda M, idx: ('Zoe', 'sid', 0, 'h')
    m.row = lambda M, idx: ('說話者 2', 'default', None, 1, None)
    m.vstate = lambda: {'guard': []}
    m.person = lambda name: None
    m._ctl_real = noop
    m.cleanup_after_trial = noop
    with contextlib.redirect_stdout(io.StringIO()):
        m.must_fail(m.case_guard_matrix.trial, 1, [('mavoice', 'choose')], 'probe', ['防呆矩陣結果（applyall'])
    report('P2-1 防呆矩陣：只有擋下的前置失敗時，失效對照 FAIL', m.results and m.results[-1]['ok'] is False)

    # P2-2：沒有聲音的建議是 L9（任兩個條件的組合都出現），每個入口各自一組只跑那個入口的失效對照
    m = load()
    rows = m.NO_VOICE
    pairs_ok = all(len({(r[a], r[b]) for r in rows}) == 9 for a in range(4) for b in range(a + 1, 4))
    report('P2-2 沒有聲音：9 組、任兩個條件的 9 種組合都出現', len(rows) == 9 and pairs_ok)
    calls = {}
    for entry in ('apply', 'applyall', 'reviewyes'):
        ctl = next((c for c, skip, _, _ in m.POST if getattr(c, 'entry', None) == entry), None)
        seen = []
        m.case_no_voice_more = lambda M, variants=None, seen=seen: seen.extend(variants)
        if ctl:
            ctl(1)
        calls[entry] = seen
    report('P2-2 沒有聲音：三個入口各自有失效對照、只跑自己入口的 3 組',
           all(len(v) == 3 and all(r[1] == e for r in v) for e, v in calls.items()))

    # P2-4：防呆取消的快照抓得到 voiceprints.embedding、ma_voiceprint_source.warned 的改變
    m = load()
    con = sqlite3.connect(m.DB)
    for t, mine in m.GUARD_TABLES:
        con.execute(f'CREATE TABLE "{t}" (meeting_id INTEGER, a, b)' if mine else f'CREATE TABLE "{t}" (id INTEGER, embedding, warned)')
    con.execute("INSERT INTO voiceprints VALUES (1, x'01', 0)")
    con.execute("INSERT INTO ma_voiceprint_source VALUES (1, NULL, 0)")
    con.commit()
    snap = m.guard_snapshot(1)
    caught = []
    for sql in ("UPDATE voiceprints SET embedding = x'02'", "UPDATE ma_voiceprint_source SET warned = 1"):
        con.execute(sql); con.commit()
        caught.append(m.guard_snapshot(1) != snap)
        snap = m.guard_snapshot(1)
    con.close()
    report('P2-4 防呆取消：快照抓得到聲紋向量、來源的 warned 被改', all(caught))

    # P2-5：已升級庫三個「成功但沒有資料」的回覆、子程序異常結束都不能通過；有對應資料才通過
    m = load()
    known = {'meeting': 7, 'sentence': 'hello there', 'word': 'budget', 'wordMeeting': 8}
    empty = [{'content': [{'text': t}], 'isError': False} for t in ('No meetings found.', 'No transcript.', 'No matching meetings.')]
    good = [{'content': [{'text': t}], 'isError': False} for t in
            ('- id 7 · 2026 · x', '[00:01] A: hello there', '"budget" found in 1 meeting.\n\n## id 8 · 2026 · y\n- transcript 00:03 A: the [budget] plan · shiyin://open')]
    title_only = good[:2] + [{'content': [{'text': '"budget" found in 1 meeting.\n\n## id 8 · 2026 · y\n- title: weekly sync'}], 'isError': False}]
    other_block = good[:2] + [{'content': [{'text': '"budget" found in 2 meetings.\n\n## id 8 · 2026 · y\n- title: x\n\n## id 9 · 2026 · z\n- transcript 00:01 B: budget'}], 'isError': False}]
    report('P3 MCP：搜尋只有標題的 id、沒有含那個詞的命中片段不通過', m.mcp_new_ok(title_only, 0, known)[0] is False)
    report('P3 MCP：命中片段在別場的區塊不算', m.mcp_new_ok(other_block, 0, known)[0] is False)
    report('P2-5 MCP：空的成功回覆不通過', m.mcp_new_ok(empty, 0, known)[0] is False)
    report('P2-5 MCP：子程序異常結束不通過', m.mcp_new_ok(good, 1, known)[0] is False)
    report('P2-5 MCP：三個回覆各有對應資料才通過', m.mcp_new_ok(good, 0, known)[0] is True)
    return out


def main():
    bad = must_fail_semantics() + review_probes()
    for case, world, mutations in CASES:
        for mutate in mutations:
            m = load()
            common(m)
            world(m, mutate)
            import contextlib
            import io
            with contextlib.redirect_stdout(io.StringIO()):
                getattr(m, case)(1)
            fails = [r['check'] for r in m.results if not r['ok']]
            label = mutate or '好的世界'
            if mutate is None:
                ok = not fails and m.results
            else:
                ok = bool(fails)
            print(('ok   ' if ok else 'FAIL ') + f'{case} {label}：{len(m.results)} 項，失敗 {fails[:2]}')
            if not ok:
                bad.append(f'{case} {label}')
    if bad:
        sys.exit('FAIL ' + '、'.join(bad))
    print('PASS f16-voice-learn-check 自我檢查：關鍵動作失效時案例一定 FAIL')


if __name__ == '__main__':
    main()
