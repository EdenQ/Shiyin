#!/usr/bin/env python3
"""F23 短句再確認的最低相似度（fork design §F23.4，check.sh 第 26 項）。

不開 app、不用模型：從 Sources/Shiyin/Transcribe/SpeakerRecheck.swift 取出上游決定要不要改的那個 guard
（`guard let (best, score) = …` 到 `else { continue }`，第二行要是 F23 的接點），包進小程式的 decide()，
跟 ForkRecheckFloor.swift、LockedValue.swift 一起用 swiftc（-D DEBUG）編，用固定的聲紋驗證：
  - 夠像（own 0.32、score 0.49）→ 改
  - 不夠像（會議 44 的 36:28 跟說話者 1 只有 0.226；own 0.06，差距夠，只差在下限）→ 不改
  - 差距不足（own 0.40、score 0.50）→ 不改
  - 剛好在下限（own 0.10、score 0.30）→ 改
--control：失效對照，`ForkRecheckFloor.disabled = true`、上游原本的那一行（main 的版本），「不夠像」那句會被改，要判成不符。

用法：f23-recheck-floor-check.py [--out <資料夾>] [--control]
exit 0：全部 PASS（含失效對照都命中）；1：有 FAIL；2：環境問題（取不出 guard、編不起來）
"""
import argparse, json, math, os, re, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RECHECK = ROOT / 'Sources/Shiyin/Transcribe/SpeakerRecheck.swift'
FLOOR = ROOT / 'Sources/Shiyin/Fork/Transcribe/ForkRecheckFloor.swift'
LOCKED = ROOT / 'Sources/Shiyin/Fork/DF5/LockedValue.swift'
HOOK = 'score - own >= margin, ForkRecheckFloor.allows(score) else { continue }   // MA-FORK(F23)'
# 上游 5.5.0 的原文（git 拿不到 main 的版本時用）
UPSTREAM_SECOND = '                  score - own >= margin else { continue }'

# (名稱, own, score, 應該改嗎)
CASES = [
    ('夠像（0.49 比 0.32）照改', 0.32, 0.49, True),
    ('不夠像（會議 44 的 36:28 跟說話者 1 只有 0.226；差距 0.166 夠）不改', 0.06, 0.226, False),
    ('差距不足（0.50 比 0.40）不改', 0.40, 0.50, False),
    ('剛好在下限（0.30 比 0.10）照改', 0.10, 0.30, True),
]
LOW = 1   # 失效對照要看的那一案（不夠像）

results = []
def check(ok, name, detail=''):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'} {name}{'：' + detail if detail else ''}", flush=True)
    return bool(ok)


def extract_guard(text):
    """回傳 (第一行, 第二行)；取不出來回 None"""
    lines = text.split('\n')
    for i, line in enumerate(lines):
        if 'guard let (best, score) = centroids' in line and i + 1 < len(lines) and 'else { continue }' in lines[i + 1]:
            return line, lines[i + 1]
    return None


def vectors(own, score):
    """目前的說話者 1、另一位 2（最像）、3（不像），一句的向量 v：dot(v, c1) = own、dot(v, c2) = score、dot(v, c3) = 0"""
    c1, c2, c3 = [1.0, 0, 0, 0], [0, 1.0, 0, 0], [0, 0, 1.0, 0]
    rest = 1 - own * own - score * score
    assert rest >= 0
    v = [own, score, 0, math.sqrt(rest)]
    return v, {1: c1, 2: c2, 3: c3}


def harness(first, second):
    """decide()：變數名稱跟 refine 一樣，continue 換成 return nil"""
    body = first + '\n' + second.replace('else { continue }', 'else { return nil }')
    cases = []
    for _, own, score, _ in CASES:
        v, cents = vectors(own, score)
        cs = ', '.join(f'{k}: {json.dumps(c)}' for k, c in cents.items())
        cases.append(f'    print(decide(current: 1, vector: {json.dumps(v)}, centroids: [{cs}]).map(String.init) ?? "nil")')
    return f'''import Foundation
let margin = 0.15
func dot(_ a: [Float], _ b: [Float]) -> Double {{ zip(a, b).reduce(0) {{ $0 + Double($1.0) * Double($1.1) }} }}
func decide(current: Int, vector: [Float], centroids: [Int: [Float]]) -> Int? {{
    guard let mine = centroids[current] else {{ return nil }}
    let own = dot(vector, mine)
{body}
    return best
}}
func runAll() {{
{chr(10).join(cases)}
}}
if CommandLine.arguments.contains("disabled") {{ ForkRecheckFloor.disabled.value = true }}
runAll()
'''


def build(src, out, tmp, name):
    d = tmp / name   # 多個檔一起編時，最上層的程式只能放在 main.swift
    d.mkdir(exist_ok=True)
    main = d / 'main.swift'
    main.write_text(src)
    exe = d / 'run'
    p = subprocess.run(['xcrun', 'swiftc', '-D', 'DEBUG', '-module-cache-path', str(tmp / 'mc'), '-o', str(exe),
                        str(main), str(FLOOR), str(LOCKED)], capture_output=True, text=True)
    (out / f'{name}-build.log').write_text(p.stdout + p.stderr)
    return exe if p.returncode == 0 else None


def run(exe, *args):
    p = subprocess.run([str(exe), *args], capture_output=True, text=True, timeout=60)
    return [l.strip() for l in p.stdout.strip().split('\n')] if p.returncode == 0 else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=None)
    ap.add_argument('--control', action='store_true')
    a = ap.parse_args()
    out = Path(a.out or tempfile.mkdtemp(prefix='f23-'))
    out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix='f23-build-'))

    text = RECHECK.read_text()
    g = extract_guard(text)
    if not g:
        print('FAIL 前置：SpeakerRecheck.swift 裡找不到上游的 guard（guard let (best, score) … else { continue }）')
        return 2
    first, second = g
    if not check(HOOK in second, '前置：guard 的第二行是 F23 的接點', second.strip()):
        return 1
    floor = re.search(r'static let floor = ([\d.]+)', FLOOR.read_text())
    check(floor and float(floor.group(1)) == 0.3, '前置：ForkRecheckFloor.floor 是 0.3', floor.group(1) if floor else '找不到')

    exe = build(harness(first, second), out, tmp, 'fork')
    if not exe:
        print('FAIL 前置：小程式編不起來（見 fork-build.log）')
        return 2
    got = run(exe)
    if not check(got is not None and len(got) == len(CASES), '前置：小程式跑完', str(got)):
        return 1
    for (name, own, score, change), r in zip(CASES, got):
        check((r == '2') == change, name, f'own {own}、score {score} → {"改成 2" if r == "2" else "不改"}')

    if a.control:
        hits = []
        # 1. disabled：同一個小程式，ForkRecheckFloor.disabled = true（上游的行為）
        g1 = run(exe, 'disabled')
        hits.append(('ForkRecheckFloor.disabled', g1 is not None and g1[LOW] == '2'))
        # 2. 上游原本的那一行（main 的 SpeakerRecheck.swift；拿不到用寫在腳本裡的原文）
        up = subprocess.run(['git', '-C', str(ROOT), 'show', 'main:Sources/Shiyin/Transcribe/SpeakerRecheck.swift'],
                            capture_output=True, text=True)
        ug = extract_guard(up.stdout) if up.returncode == 0 else None
        usecond = ug[1] if ug and 'MA-FORK(F23)' not in ug[1] else UPSTREAM_SECOND
        uexe = build(harness(first, usecond), out, tmp, 'upstream')
        g2 = run(uexe) if uexe else None
        hits.append(('上游原本的 guard', g2 is not None and g2[LOW] == '2'))
        for name, hit in hits:
            print(f"  對照 {name}：「不夠像」那句{'被改了（拿掉下限就會改錯，命中）' if hit else '沒被改（沒命中）'}")
        check(all(h for _, h in hits), f'失效對照：拿掉下限時「不夠像」那句會被改（{sum(h for _, h in hits)}/{len(hits)} 命中）')

    n, ok = len(results), sum(results)
    print(f'結果：{ok}/{n} PASS')
    (out / 'f23-result.json').write_text(json.dumps({'pass': ok, 'total': n}, ensure_ascii=False))
    return 0 if ok == n else 1


if __name__ == '__main__':
    sys.exit(main())
