#!/usr/bin/env python3
"""標準答案的比對合約（fork design §F16.7）：DEBUG 版 dump-golden 的兩次輸出 vs shared/golden/expected/。

1. 兩次輸出根目錄的 result.json（GoldenDump 自己的執行回執）都存在、可以解析、ok == true；它不在 expected 裡，比清單時扣掉。
   llm/mac-requests.jsonl 由 fake-llm-server 另外錄，不是 dump-golden 產生的，比清單時也扣掉。
2. 兩次輸出逐檔相同（含根回執以外的所有檔）。
3. 檔案清單：扣掉根回執後，輸出和 expected 完全相同。
4. db/schema.sql 以外的每個檔（含 server/result.json）逐位元組相同；不同時只允許品牌替換（方案 A）：兩邊都是 JSON，
   逐值對照，字串不同時 expected 要符合 app 翻譯表裡含「拾音／Shiyin」的鍵，輸出要等於 brand.py 的 brand(expected, zh-Hant)。
5. db/schema.sql 按物件比：拆成每一句 CREATE，排除 manifest rules.forkSchemaObjects 精確列名的 fork 物件
   （表、索引、觸發器；用名稱和所屬的表判斷，不用前綴猜），其餘物件的集合、每一句的文字要跟 expected 相同。
6. 完整的 fork schema（被排除的那些句子）跟 scripts/fork/golden-fork-schema.sql 相同；--write-fork-schema 重新產生這個檔。

用法：golden-compare.py <輸出1> <輸出2> [--expected 資料夾] [--manifest 檔] [--fork-schema 檔] [--write-fork-schema]
exit 0：全部相符；1：有差異（印出每一項）；2：參數錯、讀不到檔
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RECEIPT = 'result.json'
SCHEMA = 'db/schema.sql'
NOT_DUMPED = {'llm/mac-requests.jsonl'}   # fake-llm-server 另外錄（design-windows.md:129、design.md:4056）
BRAND_LANG = 'zh-Hant'                    # check.sh 的 DEBUG 版用 zh-Hant 啟動

sys.path.insert(0, str(ROOT / 'scripts/fork'))
import brand as _brand  # noqa: E402  直接用 brand.py 的規則，不另寫


def localized_patterns(xcstrings=ROOT / 'Resources/Localizable.xcstrings'):
    """app 翻譯表裡含「拾音／Shiyin」的鍵（app 真的會替換的字串），格式碼當萬用字元"""
    keys = json.loads(Path(xcstrings).read_text())['strings'].keys()
    pats = []
    for k in keys:
        if not _brand.UPSTREAM.search(k):
            continue
        parts = _brand.FORMAT.split(k)
        pats.append(re.compile('(?s)' + '.+?'.join(re.escape(p) for p in parts)))
    return pats


def branded_equal(exp, got, patterns, lang=BRAND_LANG):
    """expected、輸出兩個 JSON 值：結構相同，字串不同時只允許 app 翻譯表字串的品牌替換"""
    if isinstance(exp, dict):
        return isinstance(got, dict) and exp.keys() == got.keys() and all(branded_equal(exp[k], got[k], patterns, lang) for k in exp)
    if isinstance(exp, list):
        return isinstance(got, list) and len(exp) == len(got) and all(branded_equal(a, b, patterns, lang) for a, b in zip(exp, got))
    if isinstance(exp, str) and isinstance(got, str) and exp != got:
        return any(p.fullmatch(exp) for p in patterns) and _brand.brand(exp, lang) == got
    return type(exp) is type(got) and exp == got


def json_branded_equal(exp_path, got_path, patterns):
    try:
        exp, got = json.loads(Path(exp_path).read_text()), json.loads(Path(got_path).read_text())
    except (ValueError, UnicodeDecodeError):
        return False
    return branded_equal(exp, got, patterns)


def files(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): p for p in sorted(root.rglob('*')) if p.is_file()}


def statements(text: str) -> list:
    """GoldenDump 寫成 `sql1;\\nsql2;\\n…`：用「;\\n」後面接著下一句的開頭切開（CREATE 內文不會有這個組合）"""
    parts = re.split(r';\n(?=CREATE |$)', text.strip())
    return [p.strip().rstrip(';') for p in parts if p.strip()]


NAME = re.compile(r'^CREATE\s+(?:UNIQUE\s+)?(?:VIRTUAL\s+)?(TABLE|INDEX|TRIGGER|VIEW)\s+(?:IF\s+NOT\s+EXISTS\s+)?'
                  r'["`\[\']?([^\s"`\]\'(]+)["`\]\']?', re.I)
ON = re.compile(r'\bON\s+["`\[\']?([^\s"`\]\'(]+)', re.I)


def parse(stmt: str):
    m = NAME.match(stmt)
    if not m:
        return ('?', stmt[:40], None)
    kind, name = m.group(1).upper(), m.group(2)
    table = name if kind in ('TABLE', 'VIEW') else (ON.search(stmt).group(1) if ON.search(stmt) else None)
    return (kind, name, table)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('out1', type=Path)
    ap.add_argument('out2', type=Path)
    ap.add_argument('--expected', type=Path, default=ROOT / 'shared/golden/expected')
    ap.add_argument('--manifest', type=Path, default=ROOT / 'docs/fork/manifest.json')
    ap.add_argument('--fork-schema', type=Path, default=ROOT / 'scripts/fork/golden-fork-schema.sql')
    ap.add_argument('--write-fork-schema', action='store_true')
    a = ap.parse_args()
    try:
        fork = json.loads(a.manifest.read_text())['rules']['forkSchemaObjects']
    except Exception as e:  # noqa: BLE001
        print(f'讀不到 manifest 的 rules.forkSchemaObjects：{e}')
        return 2
    fork_tables, fork_names = set(fork['tables']), set(fork['tables']) | set(fork.get('indexes', [])) | set(fork.get('triggers', []))
    problems = []

    # 1. 根回執
    for out in (a.out1, a.out2):
        p = out / RECEIPT
        try:
            r = json.loads(p.read_text())
            if r.get('ok') is not True:
                problems.append(f'{p}：ok 不是 true（{r.get("error", "")}）')
        except Exception as e:  # noqa: BLE001
            problems.append(f'{p}：沒有或解析不了（{e}）')
    f1, f2, fe = files(a.out1), files(a.out2), files(a.expected)
    for f in (f1, f2):
        f.pop(RECEIPT, None)
    for k in NOT_DUMPED:
        fe.pop(k, None)

    # 2. 兩次相同
    if f1.keys() != f2.keys():
        problems.append(f'兩次輸出的檔案清單不同：只在第一次 {sorted(f1.keys() - f2.keys())[:5]}，只在第二次 {sorted(f2.keys() - f1.keys())[:5]}')
    for k in sorted(f1.keys() & f2.keys()):
        if f1[k].read_bytes() != f2[k].read_bytes():
            problems.append(f'兩次輸出不同：{k}')

    # 3. 檔案清單
    if f1.keys() != fe.keys():
        problems.append(f'檔案清單跟 expected 不同：多 {sorted(f1.keys() - fe.keys())}，少 {sorted(fe.keys() - f1.keys())}')

    # 4. schema 以外逐位元組
    patterns = localized_patterns()
    branded = []
    for k in sorted((f1.keys() & fe.keys()) - {SCHEMA}):
        if f1[k].read_bytes() != fe[k].read_bytes():
            if k.endswith('.json') and json_branded_equal(fe[k], f1[k], patterns):
                branded.append(k)
            else:
                problems.append(f'跟 expected 不同：{k}')
    for k in branded:
        print(f'品牌替換（app 翻譯表的字串）：{k}')

    # 5、6. schema 按物件
    if SCHEMA in f1 and SCHEMA in fe:
        got = statements(f1[SCHEMA].read_text())
        exp = statements(fe[SCHEMA].read_text())
        def is_fork(stmt):
            kind, name, table = parse(stmt)
            return name in fork_names or (kind in ('INDEX', 'TRIGGER') and table in fork_tables)
        upstream_got = [s for s in got if not is_fork(s)]
        fork_got = [s for s in got if is_fork(s)]
        listed = {parse(s)[1] for s in fork_got}
        for name in sorted(fork_names - listed):
            problems.append(f'schema：manifest 登記的 fork 物件沒出現在輸出：{name}')
        got_map = {parse(s)[:2]: s for s in upstream_got}
        exp_map = {parse(s)[:2]: s for s in exp}
        for key in sorted(got_map.keys() - exp_map.keys()):
            problems.append(f'schema：輸出多了不在 expected、也不在 fork 清單的物件 {key}')
        for key in sorted(exp_map.keys() - got_map.keys()):
            problems.append(f'schema：輸出少了 expected 的物件 {key}')
        for key in sorted(got_map.keys() & exp_map.keys()):
            if got_map[key] != exp_map[key]:
                problems.append(f'schema：{key} 的定義不同')
        text = ';\n'.join(fork_got) + ';\n'
        if a.write_fork_schema:
            a.fork_schema.write_text(text)
            print(f'寫入 {a.fork_schema}（{len(fork_got)} 個 fork 物件）')
        elif not a.fork_schema.exists() or a.fork_schema.read_text() != text:
            problems.append(f'完整的 fork schema 跟 {a.fork_schema.name} 不同（fork 的 migration 改了就用 --write-fork-schema 更新）')

    for p in problems:
        print('FAIL', p)
    print(f'標準答案比對：{"沒有差異" if not problems else f"{len(problems)} 項差異"}（{len(f1)} 個檔，不含根回執）')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
