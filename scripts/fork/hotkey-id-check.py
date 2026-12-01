#!/usr/bin/env python3
"""fork 的全域快捷鍵 ID 不能跟上游撞號（fork design §F14.1、DF17）。

上游 GlobalHotKey 用同一個 signature（'SHYI'）註冊每一組快捷鍵，ID 是 `static let …ID: UInt32 = N`；
`register` 看到 ID 已經有了就直接回 noErr，所以撞號時後註冊的那組不會成功、也不報錯（5.1 的截圖 ⌃⌥⌘S 用 3，
fork 的 ⌃⌥⌘M 原本也是 3）。fork 的 ID 一律在 0x4D41_0000～0x4D41_FFFF（「MA」）。

按鍵組合也不能重複（fork design §F14.1 的 5.5.1 段、F15.3）：上游 `register(Self.xxxID, key: kVK_ANSI_X)` 一律是 ⌃⌥⌘，
同一組按鍵用不同 ID 註冊兩次時，`RegisterEventHotKey` 對後一組回錯誤，那組沒有作用（上游 5.5 的 ⌃⌥⌘M 跟 F3 的就是這樣）。
fork 檔裡 `register(…, key: kVK_…)` 的按鍵不能是上游已經用的。fork 沒有自己的快捷鍵時（5.5.1 起 F3 退場）不算錯。

用法：python3 scripts/fork/hotkey-id-check.py [--root <repo>]   有問題 exit 1。check.sh 的 I1 一起跑
"""
import re
import sys
from pathlib import Path

FORK_RANGE = range(0x4D41_0000, 0x4D42_0000)
DECL = re.compile(r"static\s+let\s+(\w*[Ii][Dd])\s*:\s*UInt32\s*=\s*(0x[0-9A-Fa-f_]+|[0-9_]+)")
KEY = re.compile(r"register\(\s*([^,()]+?)\s*,\s*key:\s*(kVK_\w+)\s*\)")


def ids(path):
    return [(name, int(value.replace("_", ""), 0), path) for name, value in DECL.findall(path.read_text(encoding="utf-8"))]


def keys(path):
    return [(who.strip(), key, path) for who, key in KEY.findall(path.read_text(encoding="utf-8"))]


def check(root):
    upstream_file = root / "Sources/Shiyin/Services/GlobalHotKey.swift"
    upstream = ids(upstream_file)
    fork_files = sorted((root / "Sources/Shiyin/Fork").rglob("*.swift"))
    fork = [i for p in fork_files for i in ids(p) if "hotKey" in i[0]]
    problems = []
    if not upstream:
        problems.append("Sources/Shiyin/Services/GlobalHotKey.swift 找不到上游的快捷鍵 ID（上游改了寫法，要更新這支檢查）")
    upstream_keys = keys(upstream_file)
    if not upstream_keys:
        problems.append("Sources/Shiyin/Services/GlobalHotKey.swift 找不到上游 register(…, key: kVK_…) 的按鍵（上游改了寫法，要更新這支檢查）")
    used = {}
    for who, key, _ in upstream_keys:
        if key in used and used[key] != who:
            problems.append(f"上游自己有兩組用 {key}：{used[key]}、{who}")
        used.setdefault(key, who)
    for who, key, path in (k for p in fork_files for k in keys(p)):
        if key in used:
            problems.append(f"{path.relative_to(root)}：{who} 的按鍵 {key} 跟上游的 {used[key]} 重複（同一組 ⌃⌥⌘ 按鍵註冊兩次，後一組沒作用）")
    taken = {value: name for name, value, _ in upstream}
    seen = {}
    for name, value, path in fork:
        rel = path.relative_to(root)
        if value in taken:
            problems.append(f"{rel}：{name} = {value} 跟上游的 {taken[value]} 撞號")
        if value not in FORK_RANGE:
            problems.append(f"{rel}：{name} = {value:#x} 不在 fork 的區段 0x4D41_0000～0x4D41_FFFF（DF17）")
        if value in seen:
            problems.append(f"{rel}：{name} = {value:#x} 跟 fork 的 {seen[value]} 重複")
        seen[value] = name
    return upstream, fork, problems


def main(argv):
    root = Path(argv[argv.index("--root") + 1]) if "--root" in argv else Path(__file__).resolve().parents[2]
    upstream, fork, problems = check(root)
    print("上游的快捷鍵 ID：" + "、".join(f"{n}={v}" for n, v, _ in upstream))
    print("fork 的快捷鍵 ID：" + "、".join(f"{n}={v:#x}" for n, v, _ in fork))
    if problems:
        print(f"hotkey-id-check：有 {len(problems)} 個問題")
        for p in problems:
            print("  - " + p)
        return 1
    print("PASS：fork 的快捷鍵 ID、按鍵組合沒有跟上游重複" + ("（fork 沒有自己的快捷鍵）" if not fork else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
