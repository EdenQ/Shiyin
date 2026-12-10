#!/bin/bash
# DF5 的 TSan 檢查：python 從 Fork/DF5/LockedValue.swift 取出 LockedValue，編成 -sanitize=thread，
# locked 跑 3 次要 0 個資料競態（exit 0）；plain（對照組）跑 3 次，每一次都要報告 data race（exit 非 0）。
# DF5FLAKY（2026-12-10）：CI 上 plain 偶爾沒被報告（fork-check #23：2/3）。本機在機器忙時重現（舊版 15/20）：
#   - TSan 回報競態時要還原較早那次存取的呼叫堆疊，預設的歷史紀錄太短、還原不了就不報告 → history_size=7（最大）；
#   - main.swift 改成 15 段 × 2,000 輪（總輪數不變），每段新的物件、起跑屏障，背景和主執行緒在同一段裡一起跑，
#     不會有一邊自己跑很久、較早的存取紀錄被 TSan 回收。
# 判準不放寬：locked 任何一次有報告就 FAIL；plain 任何一次沒報告也 FAIL（對照無效）
set -u
ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
python3 - "$ROOT/Sources/Shiyin/Fork/DF5/LockedValue.swift" "$WORK/LockedValue.swift" <<'PY'
import re,sys
s=open(sys.argv[1]).read()
m=re.search(r'^final class LockedValue<Value>.*?^}\n', s, re.S|re.M)
if not m: sys.exit('LockedValue not found')
open(sys.argv[2],'w').write('import Foundation\n'+m.group(0))
PY
xcrun swiftc -swift-version 5 -sanitize=thread -Onone -module-cache-path "$WORK/mc" -o "$WORK/tsan" "$ROOT/scripts/fork/tsan-lockedvalue/main.swift" "$WORK/LockedValue.swift" || exit 2
fail=0
for mode in locked plain; do
  for n in 1 2 3; do
    TSAN_OPTIONS="halt_on_error=1 history_size=7" "$WORK/tsan" $mode > "$WORK/out" 2>&1; code=$?
    races=$(grep -c 'WARNING: ThreadSanitizer: data race' "$WORK/out")
    echo "$mode #$n: exit $code, data race reports $races"
    if [ $mode = locked ] && { [ $code -ne 0 ] || [ $races -ne 0 ]; }; then fail=1; fi
    if [ $mode = plain ] && [ $races -eq 0 ]; then echo "  對照組沒有報告競態：測試沒有效"; fail=1; fi
  done
done
[ $fail = 0 ] && echo "PASS：LockedValue 沒有資料競態；對照組（普通屬性）有" || echo FAIL
exit $fail
