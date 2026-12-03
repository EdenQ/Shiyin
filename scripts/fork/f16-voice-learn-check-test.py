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
    return out


def main():
    bad = must_fail_semantics()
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
