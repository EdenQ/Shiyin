#!/bin/bash
# DF5 的 TSan 檢查（fork design check 表 #11）：python 從 Fork/DF5/LockedValue.swift 取出 LockedValue，編成 -sanitize=thread 的小程式。
# 三種各跑 3 次：
#   locked：照 AudioSources 用 @ForkLocked（裡面是 LockedValue），每一次都要 0 個資料競態（exit 0）；
#   plain（對照組）：普通屬性，每一次都要報告 data race；
#   nolock（對照組）：同一份 LockedValue 把 lock.withLock 拿掉，每一次都要報告 data race（證明測得到 LockedValue 裡的讀寫）。
# 判準不放寬：locked 任何一次有報告就 FAIL；對照組任何一次沒報告也 FAIL（測試沒有效）。
# DF5FLAKY（2026-12-10）：
#   - CI 上 plain 偶爾沒被報告（fork-check #23：2/3）。本機在機器忙時重現（舊版 145/200）：一個執行緒自己跑很久時，
#     TSan 回收了較早的存取紀錄。main.swift 改成 15 段 × 2,000 輪（總輪數不變），每段新的物件、起跑屏障；
#     另外 history_size=7（最大）。
#   - 原本用 -Onone 編：泛型沒特化，LockedValue 裡的讀寫走 Swift runtime 的 value witness，TSan 看不到，
#     拿掉鎖也不會報告（舊版、新版都 0/10）。改用 -O -wmo（泛型特化成直接讀寫，也跟正式版的最佳化一樣），加 nolock 對照。
set -u
ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/locked" "$WORK/nolock"
python3 - "$ROOT/Sources/Shiyin/Fork/DF5/LockedValue.swift" "$WORK/locked/LockedValue.swift" "$WORK/nolock/LockedValue.swift" <<'PY'
import re,sys
s=open(sys.argv[1]).read()
m=re.search(r'^final class LockedValue<Value>.*?^}\n', s, re.S|re.M)
if not m: sys.exit('LockedValue not found')
cls=m.group(0)
# @ForkLocked（AudioSources 用的屬性包裝，第七次整併）照樣取出；locked、nolock 兩份都帶（nolock 拿掉的是 LockedValue 裡的鎖）
w=re.search(r'^@propertyWrapper\nstruct ForkLocked<Value>.*?^}\n', s, re.S|re.M)
if not w: sys.exit('ForkLocked not found')
wrapper=w.group(0)
open(sys.argv[2],'w').write('import Foundation\n'+cls+wrapper)
# nolock：每個 lock.withLock { … } 換成直接執行；一個都沒有就沒辦法做對照
n=cls.count('lock.withLock')
if n == 0:
    print('LockedValue 裡找不到 lock.withLock，做不了 nolock 對照'); sys.exit(3)
open(sys.argv[3],'w').write('import Foundation\n@inline(__always) func df5NoLock<T>(_ body: () throws -> T) rethrows -> T { try body() }\n'
                            + cls.replace('lock.withLock', 'df5NoLock') + wrapper)
print(f'nolock 對照：拿掉 {n} 個 lock.withLock')
PY
py=$?; nolock_ok=1
[ $py = 3 ] && nolock_ok=0
[ $py = 0 ] || [ $py = 3 ] || exit 2
for v in locked nolock; do
  [ $v = nolock ] && [ $nolock_ok = 0 ] && continue
  xcrun swiftc -swift-version 5 -sanitize=thread -O -wmo -module-cache-path "$WORK/mc" -o "$WORK/tsan-$v" \
    "$ROOT/scripts/fork/tsan-lockedvalue/main.swift" "$WORK/$v/LockedValue.swift" || exit 2
done
fail=0
[ $nolock_ok = 0 ] && { echo "nolock：沒辦法做對照（見上）"; fail=1; }
for mode in locked plain nolock; do
  [ $mode = nolock ] && [ $nolock_ok = 0 ] && continue
  bin="$WORK/tsan-locked"; arg=$mode
  [ $mode = nolock ] && { bin="$WORK/tsan-nolock"; arg=locked; }
  for n in 1 2 3; do
    TSAN_OPTIONS="halt_on_error=1 history_size=7" "$bin" $arg > "$WORK/out" 2>&1; code=$?
    races=$(grep -c 'WARNING: ThreadSanitizer: data race' "$WORK/out")
    echo "$mode #$n: exit $code, data race reports $races"
    if [ $mode = locked ] && { [ $code -ne 0 ] || [ $races -ne 0 ]; }; then fail=1; fi
    if [ $mode != locked ] && [ $races -eq 0 ]; then echo "  對照組（$mode）沒有報告競態：測試沒有效"; fail=1; fi
  done
done
[ $fail = 0 ] && echo "PASS：LockedValue 沒有資料競態；對照組（普通屬性、拿掉鎖的 LockedValue）都有" || echo FAIL
exit $fail
