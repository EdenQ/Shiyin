# 會議助手（fork）：任務

> 只放 fork 還沒完成的任務；做完就刪掉（紀錄在 git 歷史）。上游的任務在 `docs/tasks.md`，照上游原樣、fork 不改；
> 上游任務在 fork 這邊的實測狀態寫在這裡。需求在 `docs/fork/requirements.md`，設計在 `docs/fork/design.md`。
> 規則同 CLAUDE.md：每項都有驗證方式；`[~]` 是程式完成、還差要使用者的驗證。要使用者在電腦前測的，照場次排在 `docs/fork/acceptance-mac.md`。「design §F#」指 fork design，「design §數字」「D#」「R#」指上游文件。

## 聲紋學習照使用者的選擇（F16，design §F16、DF20；2026-12-01 使用者決定，REV-F16spec～REV6-F16spec 修訂）

只做 Mac。

- 在新的分支實作（從 main），先跑 design §F16.9 的案例重現錯誤，再改程式。
- 測試用另外的 `SHIYIN_HOME`、測試 bundle id 的 DEBUG 版、合成聲紋；正式資料庫和正式網域的設定不動。
- 新接點標 `MA-FORK(F16)`，manifest 登記 F16（接點、表、測試、依賴的上游符號），F12 的 highRisk 和交互引用一起更新，`isolation-check.py --write`。

- [ ] **VP2-0 標準答案的基線**（design §F16.7）：
  - 先寫 `scripts/fork/golden-compare.py`（根目錄的 `result.json` 另驗 `ok == true`，只從檔案清單扣掉它；`server/result.json` 照比）、`scripts/fork/golden-fork-schema.sql`；
  - 在隔離環境用 main 的 DEBUG 版量一次：fork 物件以外有差異就記下、停下來報告，不在 F16 一起改。
- [ ] **VP2a 原因與交易內判斷**（F16.1、F16.2、F16.9、F16.10）：
  - 範圍：
    - `Fork/Voiceprints/LearnGate.swift`：`learn`、`open`／`rename`（UI 提交帶這一次的資料）、`asReviewAnswer`；
    - 接點 1、2、3、10、12、16～21（design §F16.8）；
    - 防呆 item 記原因（`keepShown` 與沒有勾選框的 `keepCurrent` 分開；宣告不學的建議遇到「仍要存」照樣不學）；
    - `forkStoreVoiceprint` 用 `sqlite_sequence` 取實際 id（第一份、沒插入、回查不符），只在 id 存在時記來源，寫來源失敗整筆回滾；
    - 防呆放行、待確認改成同步呼叫的上下文（`defer` 清）；
    - 拿掉 5.5.1 的 TEMP 觸發器，F12.15 改用 `retranscribeRetry`（說話者不存在也是 Stale）；
    - 清舊 pending；
    - 靜態檢查（design §F16.7 的表：跨行、方法引用、大小寫、引號、`main.voiceprints`；例外只限特定宣告），附正、反例測試。
  - 驗證：§F16.9 案例 1、6、9、12；靜態檢查的正、反例；5.5.1 的 check.sh 第 16 項全過。
- [ ] **VP2b 重建交易**（F16.5）：
  - 範圍：
    - migration `ma_voice_learn_v1`；
    - 接點 4～8、11；繼承舊編號：`JobRunner.swift:568` 開作用域（接點 5），既有接點 584（`noteInherit`）、631（`inheritCandidates`）改內容，585、646 不改；
    - `ForkRetranscribe.named` 記舊說話者的選擇；
    - 標記套名搬進重建交易（`applyTagsInRebuild`，正式和 DEBUG `applytags` 共用）；重新轉錄在同一筆交易清掉重用編號上不對應的舊樣本；
    - `afterTranscription` 改成交易後學標記（拿交棒的 UUID，每筆寫入核對同代和候選，同代消耗）；
    - `ForkStartup` 的 `resumeRebuilds`；
    - `ma_retranscribe_pending.op_id`：正常完成把交棒的 UUID 傳進 `after`，不符就結束；只有 `retryAll` 認領目前的（NULL 的補 UUID）；重新辨識刪掉舊的重新轉錄 pending；每筆重學確認這一項還在本代 payload；還原編輯時換新的；交棒用 `afterNextTransaction` 提交後才設、鍵含資料庫；
    - 建議的 `declined` 經過分割、快照、還原。
  - 驗證：§F16.9 案例 4、5、11，含程序在重建提交後真的結束、自然重開，兩代重建（同一秒、同一個分群），F12.15 啟動重試另外驗；DEBUG 的重新辨識用接點 6 的 async helper 注入合成分群，走真的 `JobRunner.rediarize` 下游（測試會議放一個無聲的 WAV，讓上游讀檔照常）。
- [ ] **VP2c 合併、復原、改名、刪單份、人物頁**（F16.3、F16.4、F16.6～F16.8）：
  - 範圍：
    - 接點 9（`setMeetingVoice` 舊內容刪掉）、13～15；`copyForMerge` 多傳 `speakerMap`（既有接點）；
    - `ForkSpeakerUndo`（外鍵掛 `speaker_undo`，在 GRDB 連線上驗外鍵開啟、`INSERT OR REPLACE` 會刪附表）；
    - `noteRejection`；
    - 還原編輯前、合併兩場用既有接點；
    - migration 替舊的 `speaker_undo` 補附表、替舊的 `meeting_edits` 補拒絕紀錄（統一的「同一位」判斷；對到好幾位而旗標不一致取 0）；
    - 還原編輯前：套完拒絕後，清這場所有放回後是 0 的編號的樣本和來源（同一筆交易）；
    - 人物頁「刪除這份，這場也不再學」（新字串跑 `l10n.py check`、`apply`）。
  - 驗證：§F16.9 案例 2、3、6、7、8、10、12，含舊資料庫升級 → 還原編輯前 → 下一次自動學。
- [ ] **VP2d 整體驗證**：
  - check.sh 完整模式（含新的第 17 項）；
  - `golden-compare.py` 跑兩次（不得為了測試略過接點）；
  - `isolation-check`（接點 ≤ 100，預估 99；超過照 design §F16.8 整併）、`check-fork-migrations`（含有 `speaker_undo`、`meeting_edits`、`ma_retranscribe_pending` 的舊資料庫升級）、品牌、翻譯表；
  - 真人錄音（AMI ES2004a/b，`~/Library/Caches/ShiyinSpike/eval32/ami-vp/`）用獨立的測試版跑一次真的重新辨識、重新轉錄：沿用的名字、標記重新對上、不學的說話者沒有新聲紋；
  - commit 訊息寫跑了什麼、結果；
  - 交 Codex 審查，驗收條件照 REV-voiceprint、REV-F16spec：真的 Swift 寫入、第三位不變、各門檻、中途結束與重開、兩代、兩個 pool、MCP 唯讀。
- [ ] **VP2 實作階段的驗收清單**（REV4-F16spec 列為實作時驗；每一項都要在真的 Swift、GRDB 上驗，不能用模型結果代替）：
  - **繼承舊編號**：
    - tuple 唯一時推回的就是上游選中的舊編號；兩位 `(name, source, personId)` 完全相同但旗標相反 → 0（保守少學，不宣稱知道是哪一個舊分群）；
    - 手動句子另立編號（584 有明確的 `o`）優先用 `o`；
    - 兩個 pool 有相同場號、資料也完全相同時不混；上一次失敗後獨立跑 GoldenDump 不留、不吃作用域；
    - 631 的 `inheritCandidates` 只寫進本次呼叫（568 `openInherit`）提供的作用域，不掃全域表碰巧找到相同指紋；
    - 如果實作決定嚴格沿用上游的 `top.key` 而改 646，連同其他接點重算（上限 100）。
  - **改名視窗**：勾選框的可見狀態照 `learnable` 且 `LearnVoiceToggle.shows(for:)`；驗開窗後改名（藏起、再出現）、資料庫改旗標、取消、換場；沿用 0 不記成新的拒絕、沿用 1 不清別人的拒絕。
  - **防呆的先後順序**：整併時不採用「把 `holds` 搬到 1882」；任何整併都在第一次寫入前決定攔不攔，驗取消時名字、undo、樣本、來源都不變。
  - **回執**：`jobs` 表在工作執行中是 `running`、只有一筆；兩種完成流程（511、595）帶 `job.id`；DEBUG token；design §F16.9 案例 5 的四個回執反例。
  - **GRDB**：提交、回滾（列只在提交後存在）；`speaker_undo`、`meeting_edits` 的外鍵連帶刪除（含 `INSERT OR REPLACE`）；`sqlite_sequence` 取 id（第一份、沒插入、回查不符）。
  - **F12.15**：NULL `op_id` 在復原入口的交易裡原子認領；同代裡一位被 `supersede`、其他位照學；還原編輯後的新代號；還原後樣本、來源的連帶清理。
  - **建議**：撤下只清自己那一筆（後來的建議保留）、按下時失效 → `suggestionStale`、分割轉移和撤下（design §F16.9 案例 5）。
  - **重用編號**：三個條件逐份驗（同一個編號下混兩人的樣本、換編號、旗標 0、人物 NULL、新列不存在）。
  - **Golden、SQL**：先量基線（VP2-0）；`forkSchemaObjects` 精確名單；SQL 正規式含 schema、table 各自加引號的正反例。
  - **建議經過防呆**（REV5-F16spec）：design §F16.9 案例 5「建議經過防呆」的五種情況 × 三個入口；比對旗標、新 id、來源。
  - **回執的邊界**（REV5-F16spec）：
    - 重建交易只配對**這場**、`status = 'running'`、種類是 transcribe／rediarize 的工作；零筆或好幾筆就不配（`job_id` NULL），NULL 不和「沒有回執」配對；
    - 驗首次轉錄、重新轉錄、重新辨識、同一場另有排隊中的工作、工作出錯或取消。
  - **DEBUG 回執**：scope 綁資料庫、會議、這次呼叫，用互斥隔離、結束時清；同場正有真的 running 工作時，不把 DEBUG 的重建綁到那個 job（拒絕重疊或優先用本次的 DEBUG token）；反例「同場真的工作停在 await，DEBUG 同時進入」；DEBUG `retranscribe-retry` 走同一套復原規則。
  - **重啟順序**：`ForkStartup.install` 裡的 `resumeRebuilds` 同步做完，轉錄 lane 才可能跑到重建（`runner.start()` 只建立 MainActor task，跟 install 在同一個同步 init 裡）；驗同一個 job id 重跑、不同 UUID、清舊列失敗、重跑交易回滾、上游第二次當掉就標失敗；F12.15 pending 只有明確的復原入口能認領。
  - **撤下、分割的 writer 內再比對**：
    - 撤下時在 writer 裡核對附表仍是原列（`sid`），再查名字、原因和 F12.15 建議的空時間條件，不用先前讀到的資料刪掉後來換上的列；
    - 畫面移除用同樣的身分條件，保留同編號、甚至同名的新 AI／聲紋建議；
    - 分割先確認來源建議仍有效，再換新場指紋，不讓已失效的建議靠新指紋復活；
    - 驗仍有效與早已失效的 NULL-hash 列、同名的新 AI 建議、改了會議語言、分割後立刻套用、舊場指紋沒變時保留有效建議。
  - **F12.15 建議的核對票**（REV6-F16spec）：
    - 正對照走真的改名路徑（上游 `db.renameSpeaker` 會寫 `manual`）：`default`、`voiceprint` 兩種說話者 × 未攔下、「仍要存」，照門檻新增樣本並記來源；
    - 畫面上的建議身分（`sid`）要跟 `holds()` 讀到的列配對，涵蓋點擊前同場同編號同名已換列；
    - 一般的 AI／聲紋建議維持原路徑（不發票）；F12.15 舊列沒有 `sid` → 保守（stale）；
    - `sid` 的規則：migration 補值；寫新建議、分割複製、編輯還原給新的 UUID；`present()` 刷新顯示不換同一筆的 UUID。
  - **待確認接點的整併**（只在要用備案時）：驗完整的來源分類和兩條待確認路徑，含套用端現有的 `source: "suggestion", learnVoice: true`。
  - **接點**：合併前用真的上游 diff 和 `isolation-check` 確認 ≤ 100。
- [ ] **VP2 使用者實測**：`docs/fork/acceptance-mac.md` 場次 9（F16 的版本裝好後）。

## 合併上游 5.5.0（F15，design §F15、DF18、DF19；2026-12-01 使用者決定）

- [~] **UP55 真的畫面**（F15.1～F15.8）：程式完成，DEBUG 版驗過暫停麥克風（快捷鍵、錄音檔、`mic_pauses`、即時逐字稿）、截圖、字幕的快捷鍵、封包帶標記、改名防呆和「用這段聲音認得他」、設定搬移、舊資料庫升級（見合併分支的 commit）。還差（要使用者在電腦前）：
  - 錄音中在 Teams 裡按 ⌃⌥⌘M（聽得到聲音、選單列圖示變成斜線的麥克風），錄音畫面、選單列、錄音島（展開時）的暫停麥克風，錄完逐字稿那段有「麥克風暫停中」那一列；
  - 以前在設定關掉「⌃⌥⌘M 靜音」的話，更新後上游的開關也是關的；
  - 即時翻譯（逐字稿上方的「翻譯」選單、⌃⌥⌘T 字幕視窗）、紀錄的條列頁（F4 排版、點時間點播放時那一條的淡底）、詞彙表在側欄；
  - 設定的「帳號」、更新後第一次打開不跳帳號彈窗、看不到雲端；
  - 改名視窗的「用這段聲音認得他」不勾 + 防呆視窗；
  - 用 email 寄出 `.shiyin` 的內文沒有官網網址、結尾沒有多的空行（會開郵件 app）；
  - 英文介面看一次。

## 合併上游 5.1.1（F14，design §F14、DF17；2026-11-25 使用者決定）

- [~] **UP51 真的畫面**（F14.1～F14.4）：程式完成，DEBUG 版驗過快捷鍵、錄音中截圖＋定時停止＋靜音＋標記一起用（見合併的 commit）。還差（要使用者在電腦前）：錄音島加了截圖鈕後的樣子（中英文、靜音中）、第一次截圖時系統問「錄製螢幕」權限、匯出的紀錄和逐字稿帶畫面、Teams 裡按 ⌃⌥⌘M 和 ⌃⌥⌘S。

## 說話者聲紋：分數顯示、改名防呆、人物頁管理單份聲紋（F12，design §F12、DF12～DF14；2026-11-24 使用者決定範圍）

在電腦前怎麼測：`docs/fork/acceptance-mac.md` 場次 8。

只做 Mac。測試用另外的 `SHIYIN_HOME`、測試 bundle id 的 DEBUG 版複本、合成的聲紋向量，正式資料庫、正式網域的設定不動。

- [~] **VP1 真的畫面**（F12.1～F12.14）：程式完成，DEBUG 版用合成聲紋和 `scripts/fork/f12-voiceprint-check.py`（check.sh #16）驗過分數文字、防呆三個選項、全部套用、來源紀錄、人物頁、刪單份、§F-DB（見 F12 的程式 commit）。還差（要使用者在電腦前）：
  - 真的會議上看「猜到 N 位說話者的名字」、待確認、「自動」選單的依據；
  - 改名防呆的視窗（一位、全部套用好幾位），三個按鈕；
  - 人物頁的「聲音特徵」（可疑的那一列、刪一份）；
  - 英文介面看一次。

後續（這一版不做，requirements F12「不做」）：對調兩位說話者的名字、「聽這句」、比對時降低可疑樣本的權重、改句子的說話者後重算聲紋、`notes_versions` 寫「A → B」。

## 錄音島放在哪個螢幕（F11，design §F11、DF11；2026-11-23 使用者確認）

在電腦前怎麼測：`docs/fork/acceptance-mac.md` 場次 7。

只做 Mac。測試用另外的 `SHIYIN_HOME`、測試 bundle id 的 DEBUG 版複本，正式網域的設定不動。

- [~] **IS1 真的多螢幕**（F11.1～F11.5）：程式完成，DEBUG 版用 `maisland` 的模擬和 `scripts/fork/f11-island-check.py`（check.sh #15）驗過三種選項、沒有內建螢幕、主視窗在第 N 個螢幕、主視窗關著的退路（自動驗證見 F11 的程式 commit）。還差（要使用者在電腦前）：真的在幾個螢幕之間切換操作時島不跟著跑、闔上筆電、全螢幕的會議 app 上看得到島、設定的選項（中英文）

## 定期備份資料庫（F10，design §F10、DF9；2026-11-20 使用者確認）

在電腦前怎麼測：`docs/fork/acceptance-mac.md` 場次 6。還原的步驟也寫在場次 6（給使用者看）。

只做 Mac。測試用另外的 `SHIYIN_HOME`、測試 bundle id 的 DEBUG 版複本，正式網域的設定不動。

- [ ] **BK2 後續硬化（不急）**（design §F10.1a 安全前提）：評估是否需要防同權限程式在 open／核對／rename 之間主動換掉資料夾內容（例如全程用 `dirfd` 的相對路徑開 SQLite，或把暫存檔放進每次新建、權限 0700 的子資料夾）。驗證：`f10-backup-check.py` 照樣全過。（rename 後寫進磁碟已在 BK2a 做完，§F10.1a 第 8a 步）
- [~] **BK1 真的畫面上按**（F10.7）：程式完成，DEBUG 版用 `mabackup menu`、`preview settings general` 看過中英文（自動驗證見 F10 的程式 commit）。還差：「MA」選單的兩項、設定「一般」頁的「資料庫備份」、錄音中「立即備份」是灰的、英文介面

## 5.0.1（合併上游 5.0.0）待使用者實測

在電腦前怎麼測：`docs/fork/acceptance-mac.md` 場次 1（更新）、場次 2（M6、M7 的紀錄分頁）、場次 3（M5、M7 的標記名字）。

合併、M2～M7 的程式和自動驗證做完了（分支 feature/f9-merge-upstream-5.0）。這台電腦沒有給 Claude 輔助使用、螢幕錄製的權限，下面要使用者在電腦前：

- [~] **M6 提醒事項的列表**（F7.5）：DEBUG 版用的是假的提醒事項（`FakeReminders`），接點用 `brand-hooks-test` 驗過。還差（要同意提醒事項權限）：正式建置按「加到提醒事項」：沒有列表時建立「會議助手」；先手動建一個叫「拾音」的列表時沿用它、不再建新的。測完刪掉測試建立的列表和待辦
- [~] **M7 F2、F4 在 5.0 的新畫面上按**：`windowshot` 看過紀錄分頁（條數、色條、「加到提醒事項」、負責人頭像）。還差：紀錄分頁點兩下條目就地編輯、右鍵、⋯ 之後 F4 的樣式還在；會議頁上方「標記」的名字點了出現「是別人／不是他」；說話者名字彈窗的「不是他」
- [ ] **4.7.6 → 新版的 app 內更新**（5.0.1 起；現在會直接更新到 5.0.5）：裝 4.7.6 的使用者更新後，打開舊會議看標記、靜音、條列頁；資料夾、編輯會議等 5.0 的功能可以用

## 上游 R74 在 fork 的實測（design §50、D159、D160；fork 4.7.6 帶入，F6）

在電腦前怎麼測：`docs/fork/acceptance-mac.md` 場次 3（RC1）、場次 5（RC3）。

- [~] **RC1 Mac**（§50.1～§50.3）：程式完成；fork 4.7.6 用 DEBUG 版 `record-sim`＋`recordflap 6 3` 驗過（2026-11-16，見版本 commit）：麥克風重新連接 7 次、間隔 3.9、3.8、5.6、7.6、11.6、19.5 秒，第 3 次起提示「麥克風一直在重新連接」、60 秒後收起，`maxMainGapMs` 104 ms；還差（要使用者在電腦前：DEBUG 版用真的麥克風可能跳出權限確認）：內建麥克風錄音、錄音中從麥克風名稱換到別的麥克風再換回來，錄音照常、log 沒有 `microphone engine exception`
- [ ] **RC3 真的 AirPods**：回報的人（GitHub #8）提供當機報告、更新後再試；或使用者用 AirPods 錄一段

## 上游 R57 在 fork 的實測（design §45、D151；fork 4.7.6 帶入，F6）

在電腦前怎麼測：`docs/fork/acceptance-mac.md` 場次 3（vpio-hold）、場次 4（Safari 的 Google Meet）。

- [~] **R57 Mac 實作**（R57.1～R57.5，design §45）：程式完成，用 `record-sim` 驗過（2026-11-12，見 commit 訊息）。還差（要使用者在電腦前，會用到麥克風）：
  - 真的語音處理：DEBUG 版用內建麥克風錄音時跑 `scripts/dev/vpio-hold.swift`，10 秒內出現提示；關掉後提示收起
  - 用 Safari 開 Google Meet 時提示寫的是 Safari（Safari 的網頁由 `com.apple.WebKit.GPU` 收音是照 GitHub #4 的 log 寫的，還沒在這台電腦看過 Core Audio 回報的 bundle ID；不是的話「偵測到線上會議」對 Safari 也不會提醒，要一起改 `MeetingDetector.known`）

## 系統預設麥克風的名稱、藍牙提醒（上游 54bc6f5，design §38.1；fork 4.7.6 帶入）

在電腦前怎麼測：`docs/fork/acceptance-mac.md` 場次 3（裝置名稱）、場次 5（AirPods 的提醒）。

- [~] **DM1 真的麥克風**：程式完成、能編譯；模擬錄音不走這條路，沒有驗證。還差（要使用者在電腦前，會用到麥克風）：麥克風選「系統預設」錄幾秒，錄音畫面的麥克風名稱是真的裝置名稱（不是 `CADefaultDeviceAggregate-…`）、錄音中的麥克風清單沒有多一項；AirPods 當系統預設時，錄現場會議出現藍牙耳機的提醒（R58.3）

## App 圖示換成使用者的貓（F1.6，design §F1；2026-11-12 使用者從草稿選定）

在電腦前怎麼測：`docs/fork/acceptance-mac.md` 場次 1。

只做 Mac；`windows/` 不動。

- [~] **IC1 看實際效果**（F1.6）：`Resources/AppIcon-1024.png` → `make-icon-from-png.sh` 產生 `AppIcon.icns`，`iconutil -c iconset` 反解 10 張尺寸正確；`docs/images/icon.png`、favicon、apple-touch-icon 已換。還差：
  - 建置後使用者在 Finder、Dock、「關於 MA」、DMG 看 16～1024 各尺寸（macOS 的圖示快取可能要重新登入或 `killall Dock` 才換）

## 紀錄條列頁的閱讀與複製（F4，design §F4、DF4；2026-11-10 使用者看過預覽後確認）

在電腦前怎麼測：`docs/fork/acceptance-mac.md` 場次 2。

只做 Mac；`windows/`、`shared/golden/`、`MindMap.topicRanges` 不動。測試用另外的 `SHIYIN_HOME` 和另外的建置資料夾（使用者用 build cache 的 app 錄音）。

- [~] **NL 真的畫面上操作**（F4.1～F4.11）：程式完成；`f4-check.py`（議題切段的所有案例、中英日分段複製）和畫面的 `windowshot` 已驗過（見各 commit 訊息）。這台電腦沒有給 Claude 輔助使用和螢幕錄製的權限
  - 待使用者：滑過條目時時間點變綠、滑過段落標題出現複製按鈕；按「複製這一段」「複製這個議題」後貼到別的 app；點議題帶的色塊（在紀錄分頁會捲動、在逐字稿分頁只播放）；點膠囊、議題列（箭頭、標題）、全部展開／收合，點議題列裡的時間、「？」、複製按鈕時不會收合；播放中目前議題換了時標示跟著換；英文介面看一次

## 錄音中標記說話者（F2，fork design §F2；2026-10-22 使用者已確認做法）

在電腦前怎麼測：`docs/fork/acceptance-mac.md` 場次 3（S2、S3）、場次 4（S4）。

錄音中不辨識說話者（DF1）。測試一律用另外的 `SHIYIN_HOME`；使用者的拾音可能正在錄音，不要跑會結束它的 `build-app.sh`。資料表、比對規則、錄完套用、重新轉錄、錄音畫面、錄完的提示、英文介面都已經驗證（見 commit）。

- [~] **S2、S3 在真的畫面上按**（§F2.2、§F2.4，F2.1、F2.2、F2.5）：這台電腦沒有給 Claude 輔助使用和螢幕錄製的權限，用 `windowshot` 看過畫面、用 `tagui`＋`typefield`／`submitfield` 走過彈出視窗的送出
  - 待使用者：錄音中按「正在說話」的名字、＋ 的「加入」「取消」，一行的選單（名單、認識的人、其他名字…的「標記」、清除標記、右鍵的「拷貝」）；錄完按提示列的「查看」、逐字稿的「套用到…」「刪除標記」；標記帶入的名字（F2.9）：會議頁名字的選單（是別人、不是 X）、逐字稿改名視窗的「不是他」
- [~] **S4 多人真人錄音的端到端**（§F2.6）：模擬錄音只有一個人的聲音（FluidAudio 附的 3 段測試音檔是同一個人），驗證了時間對得上、矛盾時不套用、只標一個名字時套用
  - 待使用者：實際開會時標記幾個人，錄完看名字有沒有套到對的說話者；或同意下載 AMI 會議語料來測
