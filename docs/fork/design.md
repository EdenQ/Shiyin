# 會議助手（fork）：設計

> 上游的設計在 `docs/design.md`（§數字、D#），**照上游原樣、fork 不改**。這份寫 fork 自己的設計（§F#、DF#）、fork 對上游設計的補充（§F-UP，引用上游的節號）、資料庫規則（§F-DB）。
> 需求在 `docs/fork/requirements.md`（F#.#），任務在 `docs/fork/tasks.md`，同步上游的做法在 `docs/fork/upstream-sync.md`，給機器讀的清單在 `docs/fork/manifest.json`。
> 本文件裡的「§F#」「§F-DB」「§F-UP」「DF#」指這份；「§數字」「D#」「R#」指上游文件。

## F0. 開發規則（PLAN-fork-5.0 §3.3）

### F0.1 以後新增功能的規則

1. 新功能先寫進 `docs/fork/requirements.md`（新功能從 F10 編號），再寫這份的 §F#（重要的取捨寫成 DF#），再加 `docs/fork/tasks.md` 的任務，最後寫程式。
2. 程式放 `Sources/Shiyin/Fork/<功能>/`：邏輯、畫面、DEBUG 指令都放這裡。上游的檔只加「接點」，每個接點行尾標 `// MA-FORK(F#)`（shell 腳本用 `# MA-FORK(F#)`），規則見 §F0.3，並登記在 `docs/fork/manifest.json`（`python3 scripts/fork/isolation-check.py --write` 照程式產生）。
3. 能用 extension 就用 extension（`extension AppModel`、`extension AppDatabase`、`extension Recorder`…寫在 Fork/ 的檔）。extension 看不到上游的 `private` 成員：真的要用時把那個成員改成 internal（參數用到 private 型別、不能改 internal 時，在同一個檔加 1 行 internal 的 `fork…` 轉呼叫），**這一行也算接點**、要標記，並列進 manifest 的 `highRisk`。
4. 不改上游函式的簽章（不加參數、不改型別）。需要不同的行為時，fork 另寫一個函式呼叫上游的，或重用上游的 helper 自己組（例如 `reassignSegments(…naming:…)` 用上游的 `saveSpeakerUndo`、`addSpeaker`、`removeEmptySpeakers` 在同一筆交易裡做完，DF8），或在上游函式裡放 1 行接點問 fork（例如 `ForkSpeakerTags.remembersVoice`）。原本在同一筆資料庫交易裡的步驟，拆到 fork 後也要在同一筆交易裡（不能先呼叫上游的寫入、再另開一筆寫 fork 的），失敗時才會整筆回復。真的要改簽章時寫成 DF 決策，列進 manifest 的 `highRisk`。
5. `@Observable` 的類別、struct 不能在 extension 加存起來的屬性：fork 的狀態放 fork 自己的物件，上游的型別只多一個屬性（`AppModel.fork`〔`ForkAppState`〕、`MeetingDetail.forkTags`、`Recorder.mute`〔`ForkMute.State`〕），fork 的 extension 用原本的名字讀寫（`model.currentTopicBranch`、`recorder.micMuted`），畫面照樣會跟著更新。
6. 資料照 §F-DB：migration、新表 `ma_` 開頭，只新增、不改、不刪，`ForkMigrations.register` 在上游全部的 migration 之後。設定鍵（UserDefaults）一律 `ma` 開頭（例如 `maMuteHotKey`）；已經發布的 `muteHotKey` 不改名（使用者的設定會不見）。DEBUG 指令一律 `ma` 開頭（例如 `matagspeaker`），4.x 就有的（`tagspeaker`、`micmute`、`windowshot`…，manifest 的 `rules.legacyNames`）保留原名。fork 的 DEBUG 指令寫在 `ForkDebug`（`Fork/Debug/ForkDebug.swift` 加各功能的 `extension ForkDebug`），`state` 的欄位在 `ForkDebug.augmentState` 補上。
7. 介面文字照樣寫中文、照上游寫「拾音」，鍵不要含「會議助手」，建置時由 `brand.py` 換（§F7）；不經過翻譯表的寫法（`ui(zh:`、`verbatim:`）不能有品牌字，`brand.py check-sources` 會擋。
8. 只做 Mac：`windows/`、`docs/design-windows.md`、Windows 的翻譯表不動；上游文件裡 Windows 的段落照留，fork 不適用。

### F0.2 Fork/ 的配置（5.0.1 之後，PLAN-fork-5.0 階段 2）

| 功能 | `Sources/Shiyin/Fork/` | 上游檔的接點（manifest 的 `markers`） |
|---|---|---|
| F0 共用 | `ForkState.swift`（`ForkAppState`：F2、F4 的畫面狀態）、`Debug/ForkDebug.swift`（DEBUG 指令入口 `intercept`、`commands`、`augmentState`、`ForkDebugPrompts`）、`ForkStartup.swift`（`ForkStartup.install`：啟動時各功能的安裝；`ForkAppMenuCommands`：「MA」選單，§F10.6；`ForkRecordingSettingsRows`：設定「提醒與快捷鍵」的 fork 列），共用入口的清單見 §F0.7 | AppModel 的 `let fork`、`ForkStartup.install(self)`、ShiyinApp 的 `ForkAppMenuCommands(model: model)`、SettingsView 的 `ForkRecordingSettingsRows()`、DebugControl switch 前的 `ForkDebug.intercept`、`state` 的 `return out` 前、Notifier 的 `-debugQuietPrompts` |
| F2 說話者標記 | `SpeakerTags/`：`SpeakerTagging`（規則）、`SpeakerTag`（資料表 `speaker_tags`）、`SpeakerTagStore`（`extension AppDatabase`）、`AppModel+SpeakerTags`（`MeetingDetail`、`AppModel` 的 extension）、`SpeakerTagViews`（錄音畫面、會議頁、逐字稿的畫面）、`SpeakerTagsDebug`、`ForkSpeakerTags`（跟著上游的編輯、分割、合併、封包）；`Store/ForkMigrations` | RecordingView、MeetingDetailView、TranscriptTab、JobRunner、AppModel、AppDatabase、MeetingEdits、Package、Exporters、Voiceprints、SpeakerEdits（`forkSaveSpeakerUndo`、`forkAddSpeaker`：轉呼叫 private 的 `saveSpeakerUndo`、`addSpeaker`） |
| F3 靜音 | `Mute/`：`MicMute`（`ForkMute`、`extension Recorder/GlobalHotKey/AppSettings/AppModel`）、`MuteViews`、`MuteDebug`、`ForkMuteSettingsRow`、`ForkIslandMute` | Recorder、RecordingWriter（`muted`、`setMuted`、混音，跟寫檔的鎖綁在一起，留在原檔）、GlobalHotKey、AppModel、RecordingView、MenuBar、ShiyinApp、IslandView、RecordingIsland（設定列、`hotkey mute`、停止時關 ⌃⌥⌘M 改走 F0 的共用入口，§F0.7） |
| F4 條列頁 | `Notes/`：`NotesListViews`（`ForkNotesList` 整個條列模式、`ForkNotesSection`、`NoteRow`、`TopicBlock`、`TopicChips`、`ForkActionItemsTable`、`FlowLayout`）、`NotesModel`（`NotesSectionScope`、`plainSection`、`topicSegments`、顏色、`AppModel` 的議題狀態、播放條的 `forkTrackTopic`）、`NotesDebug` | NotesTabs（條列模式換成 `ForkNotesList`；`ItemList` 的符號、`NoteRow`）、PlayerBar、AppModel、MindMap（`clean`、`shownTopics` 改 internal） |
| F7 品牌 | `Brand.swift`（「關於 MA」的 `BrandAboutCommand` 由 F0 的 `ForkAppMenuCommands` 放進選單） | ReleaseNotes、Reminders、IslandView、`build-app.sh`、`make-dmg.sh`、`make-update-fixtures.sh` |
| F11 錄音島的螢幕 | `Island/`：`ForkIsland`（選螢幕、記下主視窗的螢幕、設定鍵）、`IslandScreenViews`（設定的「錄音島放在」）、`IslandDebug`（`maisland`） | RecordingIsland 的 `place`：`ForkIsland.screen() ?? NSScreen.main ?? NSScreen.screens.first`（§F11.1）；設定列走 F0 的 `ForkRecordingSettingsRows` |
| DF5 | `DF5/LockedValue.swift` | AudioSources 的 `MicrophoneSource`、`FileSource`（`deviceUID`、`current` 用 `@ForkLocked`（`LockedValue` 的屬性包裝）存，4 行；第七次整併前是 7 行） |

- 跟上游元件長得一樣的 fork 複本（上游改了原本的，複本不會跟著變；manifest 的 `highRisk` 有列，監看要比對）：`ForkTaggedSpeakerName`（上游 `AutoSpeakerName`，多了「標記」）、`ForkSubduedTimeButton`（`TimeButton`，平常淡色）、`ForkNotesSection`（`NotesSection`，條數、色條、複製鈕）、`ForkActionItemsTable`（`ActionItemsTable`，fork 的欄位順序）。上游的原元件不動，人物頁照用上游的 `NotesSection`。

### F0.3 接點的規則與檢查（`scripts/fork/isolation-check.py`）

- **接點的範圍就是那一行**：上游檔加的每一行，同一行要有 `MA-FORK(F#)`（`F#` 是 manifest 的功能：F0、F1、F2、F3、F4、F7、DF5）。一個接點要多行時寫成多個標了記號的行，或把內容搬進 Fork/ 只留一行呼叫。
- 改掉、拿掉上游的行：同一處（同一個 diff hunk）一定要有加上的接點行，等於「這幾行換成接點」；只刪不加的不行。例如 NotesPage 的條列模式整段換成 1 行 `ForkNotesList(…)`、RecordingView 即時逐字稿的一行換成 `LiveLineRow(…)`。
- 上游的檔被搬走、改名、換類型（例如換成連結）都算拿掉上游的檔：比對時不偵測改名（`git diff --no-renames`，改名會變成刪掉舊的、加新的），舊路徑一定會被檢查到。
- 檢查的範圍：上游 tag（manifest 的 `upstream.base.tag`，現在是 v5.0.0）裡就有的 `Sources/**/*.swift`、`Package.swift`（程式）和 `scripts/` 底下的 `.sh`、`.swift`（腳本）。程式加的行數合計不超過 `rules.upstreamLineBudget`（100）；腳本另外算。不檢查：文件、README、CLAUDE.md、翻譯表、Info.plist、圖示、`.github`（品牌由 `brand.py` 管，§F7.4；版本號照 DF6）。
- manifest 要對得上：每個功能的 `forkFiles`、`upstreamFiles` 存在；`symbols` 找得到宣告；`markers`（`file`、`line`、`hook`＝那一行去掉接點註解）跟程式裡實際的接點一致，多的、少的都算錯，只有行號不同時提示用 `--write` 更新。
- 跑法：`python3 scripts/fork/isolation-check.py`（exit 1 表示有問題，列出每一處）；新增、搬動接點後 `--write` 重寫 manifest 的 `markers`、`upstreamFiles`，再跑一次不加參數的。目前的檔數、行數看檢查的輸出（「上游程式 N 個檔、M 行」），這裡不寫固定的數字（會過期）。`python3 scripts/fork/isolation-check-test.py` 是檢查本身的回歸測試（未標記的修改、已 stage 和已 commit 的改名、刪檔、換類型、DEBUG 指令撞名（§F0.7）都要失敗）。兩支都串在 `scripts/fork/check.sh`（§F0.4）。

### F0.4 回歸檢查（`scripts/fork/check.sh`，PLAN-fork-5.0 §8.1、階段 3a）

合併上游、改 fork 功能之後，一個指令跑完 PLAN §8.1 的回歸清單裡能自動化的項目（1～12），輸出 markdown 摘要。

**用法**

```bash
scripts/fork/check.sh                 # 完整：建置、DEBUG 版實際操作（約 15～25 分鐘，第一次要建基準版更久）
scripts/fork/check.sh --quick         # 只跑靜態的（不建 app、不開 DEBUG 版，約 1～2 分鐘）
scripts/fork/check.sh --base-app <舊版.app>   # 品牌逐鍵比對的基準（預設：HEAD 之前最近的 fork tag 的 release 建置，見下）
scripts/fork/check.sh --base-ref v5.0.1        # 基準改用這個 tag 建
scripts/fork/check.sh --only 3,5,7    # 只跑這幾項（1～16、I1、I2、L、T、W、S；要用到的建置、DEBUG 版自己會建、會開）
scripts/fork/check.sh --out <資料夾>  # 摘要、log、截圖放這裡（預設 $TMPDIR/shiyin-check-<時間>）
scripts/fork/check.sh --keep          # 留下這次的 app、暫存 SHIYIN_HOME（除錯用）
scripts/fork/check.sh --clean-cache   # 結束時連建置快取、基準版也刪掉
```

exit 0：沒有 FAIL（SKIP、需人工不算失敗）；1：有 FAIL；2：沒開始（使用者正在錄音、有別的 DEBUG 版在跑、拿不到開始時的設定快照、參數錯，含 `--only` 有不認得的項目或一項都沒選到）。

`--only` 只收 `1`～`27`、`I1`、`I2`、`L`、`T`、`W`、`S`（逗號分隔），有一個不認得就 exit 2。跟 `--quick` 合用時：`--only` 決定跑哪幾項，`--quick` 只讓 3、4 停在靜態的部分（不建 app）；`--only` 選到的非 Q 項目（1、2、5～10、14～16、S）照常建置、開 DEBUG 版，所以 `--quick --only 5` 還是會建 app。摘要是輸出資料夾的 `summary.md`，最後也印在終端機。每一項一列：狀態（PASS／FAIL／SKIP／需人工）、耗時、證據路徑（log、JSON、截圖），細項寫在下面。

**項目**（編號照 PLAN §8.1；`--quick` 只跑標 Q 的）

| # | 項目 | 做法 |
|---|---|---|
| 1 | 編譯 | `swift build -c debug`；release、DEBUG 版用 `build-app.sh` 的複本建到這次的暫存資料夾（只換 `SCRATCH`、`APP` 兩行，其他照 repo 的腳本） |
| 2 | migration | `scripts/dev/check-fork-migrations.py --scratch-path <check 的建置快取>` |
| 3 | 品牌 | Q：`brand.py check-sources`、`brand-test.py`；完整：`brand.py check` release 和 DEBUG 版、`brand.py compare <基準> <release>`（有差異是「需人工」，差異清單在證據；新版本本來就可能多字串） |
| 4 | F1 | Q：repo 的 `Resources/AppIcon.icns` sha256 等於 manifest `F1.iconSha256`、`Info.plist` 的 `ShiyinIssuesURL` 等於 manifest、ShiyinApp 的 `ForkAppMenuCommands(model: model)   // MA-FORK(F0)`、`ForkStartup.swift` 裡的 `BrandAboutCommand()` 和 ReleaseNotes 的 F7 接點在、`brand-hooks-test`（更新說明選段落）；完整：建好的 app 的 icns、`ShiyinIssuesURL` 也一樣；更新網址（CI 的 `vars.SHIYIN_UPDATE_URL`）用 `gh variable get` 讀得到時要指到 fork（`EdenQ/Shiyin`），讀不到是 SKIP：這是唯一定義成可選的子項，摘要另外列一行 `4u`、狀態 SKIP |
| 5 | F2 標記 | `record-sim` 中 `tagspeaker now 甲`、停止：`speaker_tags` 有這一筆、時間在送出指令時的 elapsed 附近；`f2-atomic-check.py`（套用：說話者 1 變「甲」、說話者 2 有乙又有丙不套用；「只改這句」的交易、復原） |
| 6 | F2 加上 5.0 | 兩場示範會議加標記：`editmeeting` 裁頭尾、刪中間、分割、合併，標記跟著平移、分到新會議、合併後加上偏移；每次 `restoreedit` 都回到原本；`.shiyin` 封包帶標記、匯入回來一樣，舊封包沒有標記也能匯入 |
| 7 | F3 靜音 | `f3-mute-check.py`（狀態、⌃⌥⌘M、錄音檔兩聲道、靜音那段麥克風是 0、電腦聲音照常） |
| 8 | F3 加上 5.0 | `check-debug.py f3-hint`：靜音中 `levelCheck` 沒有收音提示；選單列圖示是 `mic.slash.circle.fill`；`hotkey.muteRegistered` 錄音中是 true、停止後 false；靜音中 `recordstall 32 1`（電腦聲音停下）：20 秒左右 `muteHint` 出現、`micmute dismiss` 收掉；提示列的 windowshot 放進截圖 |
| 9 | F4 | `scripts/dev/f4-check.py`（議題切段、中英日的分段複製） |
| 10 | F4 加上 5.0 | **只自動驗證刪除**：`noteitem delete actionItems 0` 之後 `copysection` 的待辦少一條、其他條和別的段落照舊（示範會議的決議只有 1 條，刪了整段變空）；刪除後的 windowshot 放進截圖。`noteitem edit` 之後的樣式、「人物」頁不套 F4 樣式沒有自動驗證，摘要的說明欄寫明，留給 S 和使用者 |
| 14 | F10 備份 | `scripts/fork/f10-backup-check.py`（§F10.8 的自動化：清理只動自己的一般檔、舊暫存檔在成功時清掉、排程和立即備份重疊時第二個回 `running`、錄完後到期的檢查會做） |
| 15 | F11 錄音島的螢幕 | `scripts/fork/f11-island-check.py`（§F11.6 的自動化）。這一項要錄音島開著、放在桌面層：先結束這次的 DEBUG 版，用同一個測試複本、新的暫存 `SHIYIN_HOME` 加 `-recordingIsland YES -debugIslandBehind YES` 重開（其他參數照舊，`-debugQuietPrompts YES`），跑完結束；排在 S 後面 |
| 16 | F12 聲紋 | `scripts/fork/f12-voiceprint-check.py`（§F12.8 的自動化：分數的文字、防呆和三個選項、全部套用、來源紀錄、人物頁的資料和刪單份、§F-DB；`windowshot` 拍會議頁、防呆視窗、人物頁）。會刪會議、刪人，所以另外開一次 DEBUG 版（同一個測試複本、新的暫存 `SHIYIN_HOME`、`-recordingIsland NO`），自己 `seedfixtures`；跑完再真的結束、重開同一個 `SHIYIN_HOME` 兩次，測 F12.15 的建議不因重啟遺失或復活（`--phase restart-*`，`start_debug` 加 `KEEP_HOME=1`）；排在 S 之後、#15 之前 |
| 19 | F17 匯入的防護 | `scripts/fork/f17-import-guard-check.py --control`（§F17.4）：在暫存資料庫加觸發器讓封包匯入失敗、匯入怪時間的 srt 和封包、匯出 srt，最後用 `maimport guard off` 做失效對照（6 條一定 FAIL）。對照會刪掉暫存 home 的 `audio/`，所以另外開一次 DEBUG 版（新的暫存 `SHIYIN_HOME`），排在最後 |
| 20 | F18 多聲道麥克風 | `scripts/fork/f18-mic-downmix-check.py`（§F18.3）：離線用真的 `StreamConverter` 原始碼和 fork 的降聲道編成小程式，1、2、3、4、6 聲道（有／沒有 layout、interleaved／non-interleaved、Float32／Int16）的輸出振幅，1、2 聲道跟修改前逐位元組相同；app 內用 DEBUG `maaudio downmix` 把多聲道音檔餵進真的 `StreamConverter`；失效對照（`maaudio downmix off`）3 聲道回到全 0。不開麥克風，在第一次開的 DEBUG 版裡跑 |
| 21 | F19 外部程式不再等背景程序 | `scripts/fork/f19-subprocess-check.py --control`（§F19.3）：離線用真的 `Subprocess.swift` 和 fork 的實作編成小程式，馬上失敗卻有背景程序佔著管線、大量輸出、取消、逾時，失效對照（上游的寫法）；app 內另外開一次 DEBUG 版（`-debugToolDirectory` 指到假的 claude），示範會議重新整理：失敗、成功、取消，`masubprocess off` 做失效對照 |
| 22 | F20 錄音中不出聲 | `scripts/fork/f20-quiet-recording-check.py --control`（§F20.3）：另外開一次 DEBUG 版（`-maDebugDrySounds YES` 從啟動就不真的出聲、`-debugQuietPrompts YES`），`record-sim` 錄音中按 ⌃⌥⌘B、⌃⌥⌘M、截圖的音效、通知（含真的別場轉錄完成）都沒有聲音，不在錄音時照舊有聲音；假通知中心卡住查權限、授權詢問時切換錄音，交出時照當下狀態；切回真實時進行中的工作不會碰真的系統；`maquiet off`、`maquiet early on`、`maquiet guard off` 做失效對照 |
| 23 | F21 待確認連續回答 | `scripts/fork/f21-review-queue-check.py --control`（§F21.3）：另外開一次 DEBUG 版，假整理工具加延遲，修正中連續回答、確認，依序排、不遺失、不重複、確認的題目不回來；意外結束達上限（`kill -9` 後重開）確認的題目也不回來、重開不重做；`mareviewqueue off`、`reapply off`、`-maReviewQueueStartupOff YES` 做失效對照 |
| 24 | F22 電腦沒在播聲音時不誤報 | `scripts/fork/f22-tap-idle-check.py --control`（§F22.3）：另外開一次 DEBUG 版，`record-sim` 雙聲道：`matapidle silent` 讓 fork 看到的電腦聲音從這次連接起都沒有資料（擷取還沒開始送）→ 20 秒沒有中斷、重新連接、提示；`recordstall` 讓送過資料的電腦聲音停 → 照上游提示、重新連接，接上後還沒資料就不再算中斷；`matapidle playing on`（假裝別的程式在播放）→ 10 秒後當成中斷、重新連接（保底）；`matapidle off`（上游的行為）時從沒送資料也一直重新連接、提示，測試要判成不符 |
| 25 | F17 後續 IG2、第八次整併 | `scripts/fork/f17-ig2-check.py --control`（§F17.5）：另外開一次 DEBUG 版。一般錄音匯入撞名（來源可讀、讀不到、消失）、排轉錄工作失敗、安裝後換檔、成功後放掉證明；壓縮的同名輸出；解開的資料夾刪不掉（`keepdir`、`keepall`）；1e300 的重點 seek；議題帶的 `onSeek`（第八次整併）。`guard off`、`release legacy`、上游的閉包做失效對照。再重開兩次測「復原當掉的錄音」撞名（app 關著時放檔），第二次用 `-maImportGuardOff YES` 啟動當失效對照 |
| 26 | F23 短句再確認的最低相似度 | `scripts/fork/f23-recheck-floor-check.py --control`（§F23.4）：不開 app。從 `SpeakerRecheck.swift` 取出上游決定要不要改的那個 `guard`（含 fork 的接點），跟 `ForkRecheckFloor.swift` 一起用 swiftc 編成小程式，用固定的聲紋算：最像的人夠像（0.49 比 0.32）照改、最像的人不夠像（會議 44 的 0.226，差距夠）不改、差距不足不改、剛好在下限上照改；`ForkRecheckFloor.disabled`、上游原本的 `guard`（main 的那一行）做失效對照：低相似度那一句會被改，測試要判成不符 |
| 27 | F24 只有輸出變了時麥克風的重開 | `scripts/fork/f24-output-restart-check.py --control`（§F24.4）：先離線用 swiftc 把 `ForkOutputRestartPolicy.swift` 跟模擬時間的小程式編在一起（一個、偶爾、一陣、一直變、停 60 秒後、等的時候來了算次數的；`disabled` 做失效對照）；再另外開一次 DEBUG 版，`record-sim` 只錄麥克風，`maoutput fire` 在背景執行緒模擬「只有輸出變了」：1 個照舊馬上重開、每 0.5 秒 30 個時重開 ≤ 10 次、錄音不停、資料回來、沒有提示；`maoutput off`（上游的行為）重開 ≥ 25 次，判成不符。不開麥克風；另外從上游原始碼核對 §F24.3 依賴的先後（讀 UID → 註冊通知、先設 `onInterruption` 再 `start()`），改錯順序的副本要判成不符；等待中停止錄音之後不交給上游（離線用真的 `ForkOutputRestart.swift`、app 內 `record stop`），`stopguard off` 做失效對照 |
| 28 | F25 開始錄音時先暫停麥克風 | `scripts/fork/f25-start-mic-paused-check.py --control`（§F25.5）：離線用真的 `ForkStartMicPaused.swift` 編成小程式（條件成立時擋成 0、放開後原樣、條件不成立不擋、`debugEarlySamples` 擋成 0；`holdDisabled` 做失效對照）；從上游原始碼核對 `Recorder.begin` 的先後（改錯順序的副本判成不符）；另外開一次 DEBUG 版，`mastartmic setting on|off` 在記憶體蓋過設定、`mastartmic early on` 在 `onStarted` 之前固定先送 0.1 秒，`record-sim` 雙聲道開著：擋住攔到那段（`zeroed` ≥ 1600）、麥克風聲道從 0 秒到 `mic_pauses` 結束前 0.1 秒是 0（判斷本身另用合成 PCM 做對照）、`mic_pauses` 從 0 開始、繼續後有聲音；關著、只錄麥克風照舊；`mastartmic hold off`（開頭漏出、仍從 0 秒暫停）、`mastartmic off` 兩個失效對照 |
| S | 截圖 | 繁中、英文各開一次 DEBUG 版：示範會議的紀錄、逐字稿分頁（`windowshot`）、設定「錄音」頁（`preview settings recording` 加 `mawindowshot`），加上 #8、#10 的圖，放在輸出資料夾的 `shots/`；狀態一律「需人工」（看條數、色條、「加到提醒事項」、靜音開關、提示列；還沒有基準圖，不做像素比對） |
| 11 | DF5 | Q：`scripts/fork/tsan-lockedvalue/run.sh`：取出 `Fork/DF5/LockedValue.swift`，用 `-sanitize=thread -O -wmo` 編成小程式（泛型要特化，TSan 才看得到 `LockedValue` 裡的讀寫），15 段 × 2,000 輪、每段有起跑屏障、`TSAN_OPTIONS=history_size=7`。三種各跑 3 次：`locked`（照 AudioSources 用 `@ForkLocked`，裡面是 `LockedValue`）任何一次有競態報告就 FAIL；`plain`（普通屬性）和 `nolock`（同一份 `LockedValue` 把 `lock.withLock` 拿掉）任何一次沒報告就 FAIL（對照無效）（DF5FLAKY，2026-12-10） |
| 12 | 設定殘留 | Q：開始、結束各 `defaults export com.weiwei.shiyin`（正式 app 的網域），要逐位元組相同；不同時列出哪幾個鍵、FAIL，**保留現值、不改寫也不刪**（分不出是檢查還是使用者同時改的，例如使用者自己移動了主視窗）。DEBUG 版用測試專用的 bundle id（見安全規則），本來就不寫正式網域，所以這一項不靠任何還原。有選 DEBUG 版的項目（5～10、S）時另外核對 `shiyin://` 和 `.shiyin`（`com.weiwei.shiyin.meeting`）的預設處理程式在檢查前後相同：這時處理程式的快照是**必要的**，開始時沒拿到、結束時讀不到都算 FAIL，不會因為缺檔就跳過 |
| 13 | 實機更新 | 不自動：列為「需人工」（4.7.6 → 新版的 app 內更新，開舊會議看標記、靜音、條列頁） |
| C | 收尾 | 每次都跑（不能用 `--only` 選）：結束自己的 DEBUG 版、確認沒有留下測試版的程序、清掉測試網域（後置條件見下）、刪掉這次的暫存資料夾（`--keep` 時留著）。任何一步失敗就 FAIL，整體 exit 1 |

另外五項也標 Q：`upstream-watch-test.py`（W，上游監看的測試，§F0.5）、`check-test.py`（T，check.sh 自己的負對照，見下）、`isolation-check.py`（I1）、`isolation-check-test.py`（I2，§F0.3）、`l10n.py check`（L；跑之前存一份翻譯表，跑完翻譯表有變就算 FAIL 並放回原本的內容：檢查不該改到 repo）。摘要列在 #3 之後。#4 的子項（例如 CI 的更新網址）讀不到時整項照樣 PASS，說明欄寫哪一個子項 SKIP。

**安全規則**（CLAUDE.md「驗證時要注意」）

- 開始前看 `~/Library/Application Support/Shiyin/audio/recording/`：有檔案就停（exit 2）。有別的 DEBUG 版在跑也停（`shiyinctl` 是廣播）；檢查中同時只開自己的一個 DEBUG 版。
- 建置：`build-app.sh` 的複本，`APP` 在這次的暫存資料夾（`~/Library/Caches/ShiyinBuild/check/run-<時間>/`），`SCRATCH` 是 check 自己的建置快取 `~/Library/Caches/ShiyinBuild/check/scratch`；不碰 `~/Library/Caches/ShiyinBuild/app`（使用者可能拿它錄音）、不跑 `--install`。`shiyinctl` 也編到暫存資料夾。
- DEBUG 版用**測試專用的 bundle id**（`com.weiwei.shiyin.macheck`）：建好的 DEBUG 版（#3、#4 檢查的那一份不動）複製一份到 `run-<時間>/debug-test/`，Info.plist 的 `CFBundleIdentifier` 換成測試 id、拿掉 `CFBundleURLTypes`（`shiyin://`）、`CFBundleDocumentTypes`、`UTExportedTypeDeclarations`（`.shiyin`、`meeting-ids`），再 ad-hoc 重簽。AppKit 存的視窗位置、`preview settings` 記住的頁面、其他 `UserDefaults.standard` 都寫進測試網域，不碰正式 app 的設定；系統的 `shiyin://`、`.shiyin` 處理程式也不會被測試版搶走（開 DEBUG 版後核對候選的 app 裡沒有測試版，結束後預設處理程式跟開始前相同）。換 id 不影響檢查要用的東西：控制通道是固定名稱的 distributed notification（`com.weiwei.shiyin.debug`，`shiyinctl` 照用）、`SHIYIN_HOME` 是環境變數、啟動參數是這次執行的 argument domain；寫死 `com.weiwei.shiyin` 的其他地方是 log subsystem、DispatchQueue 名稱、鑰匙圈 service（DEBUG 預設不讀）、UTType 名稱、`Notification.Name`，都跟偏好設定網域無關。結束時（含失敗、Ctrl-C）先 `lsregister -u` 取消登記測試版，再刪測試網域（`defaults delete com.weiwei.shiyin.macheck`、`~/Library/Preferences`、`HTTPStorages`、`Caches`、`Saved Application State`、`WebKit` 底下那個 id 的檔）；刪之前核對 id 不是正式的。
- DEBUG 版：暫存 `SHIYIN_HOME`，`open -g -n --env SHIYIN_HOME=…`，參數 `-ApplePersistenceIgnoreState YES -llmProvider none -autoSummarize NO -correctTranscript NO -debugQuietPrompts YES -recordingIsland NO -mcpEnabled NO -autoCheckUpdates NO -muteHotKey YES`（設定只在這次執行有效）；啟動後用 `lsof` 確認開的是暫存的資料庫，開到正式資料庫就結束 app、FAIL。錄音島關掉：上游 5.0 的 DEBUG `state` 在島出現時寫不出 JSON。結束用 `kill`（TERM，10 秒後 KILL），不用 `quit`：正常結束會把視窗位置寫進共用設定。
- 不送按鍵、不用 System Events、不用 AX：畫面一律 `windowshot`、`mawindowshot`（app 自己畫）。
- 結束（含失敗、Ctrl-C）時結束自己的 DEBUG 版、刪掉這次的暫存資料夾（app、home、`shiyinctl`）；輸出資料夾留著（摘要和證據）。建置快取和基準版留著給下次用（`--clean-cache` 才刪）。

**失敗一律不放行**（check.sh 是安全防線：判斷不了的情況算失敗，不算通過）

- 設定快照：`defaults export` 成功、而且 `plutil -lint` 認得是 plist 才算快照。網域確實不存在（`defaults read <網域>` exit 非 0、stdout 是空的、stderr 去掉結尾換行後**只有一行而且完全等於** `Error: Domain '<網域>' not found.`（macOS 27.2.1 實測）或舊的 `Domain <網域> does not exist`；前後多一個字、多一行、別的網域都不算，例如 `cfprefsd: Domain '<網域>' not found in cache; …`；`defaults export` 這時寫出空的 plist）是另一種明確狀態，快照檔寫成 `MA-CHECK: domain absent`；其他失敗（權限、服務、I/O、輸出不是 plist）：開始時 exit 2（不跑），結束時 #12 FAIL。不會用空檔代替。
- 資料庫：DEBUG 版啟動後用 `lsof -p <pid> -Fn`（每個路徑一行、保留空白）列出開著的檔，`lsof` 失敗或沒有輸出就算失敗；所有 `shiyin.sqlite`、`-wal`、`-shm` 都要在這次的暫存 home 底下，而且一定要看得到暫存 home 的 `shiyin.sqlite`；開了任何正式資料夾（`~/Library/Application Support/Shiyin/`）底下的檔也算失敗。失敗時結束那個 DEBUG 版，DEBUG 版的項目全部 FAIL。
- 品牌比對：`brand.py compare` 的 exit code 分三種：0 相同、1 比完有差異（需人工）、2 工具或輸入錯誤（基準或新版不是有效的 app：沒有 `Contents/Info.plist`、讀不了、沒有任何 `.lproj` 的 `Localizable.strings`；或比對中丟例外）。check.sh 只把 1 當「需人工」，其他非 0 一律 FAIL；呼叫前也先確認基準 bundle 有這些檔。
- 結束 DEBUG 版：送訊號前核對那個 pid 的執行檔還是這次暫存資料夾裡的 app（`ps -o comm=`），不是就不送（pid 可能被別的程序重用）。
- `--only`：照上面的白名單驗證；`--only`、`--base-app`、`--base-ref`、`--out` 後面少了值也是 exit 2（不是 shell 的錯誤）。單選 DEBUG 版的項目（`--only 5`、`--only 5,12`、`--quick --only 5`）要能正常跑：每一項的說明、證據欄在用到前就有初始值。
- DEBUG 版的**必要條件**（依序；任一步失敗，5～10、14、S 全部 FAIL，說明欄寫哪一步，不會「沒核對就照跑」）：
  1. 清掉上次中斷留下的測試網域（後置條件要成立）；
  2. 建置（#1）；
  3. 編譯 `check-handlers.swift`；
  4. 拿到開始時的處理程式快照，而且內容有效（有 `scheme-default`、`type-default` 兩行）；
  5. 做出測試 id 的複本（`isolate_debug_app`）；
  6. 啟動、`lsof` 核對資料庫；
  7. 測試版開著時再讀一次處理程式（要讀得到、候選裡沒有測試版）。
- 測試網域的清理（`cleanup_test_domain`）：`lsregister -u`、`defaults delete`、刪檔每一步的失敗都算；做完核對後置條件：`defaults read <測試 id>` 要明確說網域不存在（同上面設定快照的嚴格比對；其他錯誤、近似的訊息都不算「已確認不存在」），Preferences、HTTPStorages、Caches、Saved Application State、WebKit 底下那個 id 的檔都不在。不成立就 return 1：開 DEBUG 版前的清理失敗 → DEBUG 項目 FAIL；結束時的清理失敗 → C FAIL。對正式 id 照樣拒絕、什麼都不做。
- 結束 DEBUG 版：TERM 10 秒、再 KILL，之後那個 pid 還是這次的 app 就算失敗（C FAIL）；收尾時再用 `debug_apps` 確認沒有留下這次測試版的程序。
- 開始前：`audio/recording/` 存在卻列不出來（權限）、`ps` 列不出程序，都 exit 2（判斷不了使用者是不是在錄音、有沒有別的 DEBUG 版）。
- 其他前置步驟：`git archive <基準 tag> | tar` 任何一邊失敗都算基準建不出來（#3 FAIL；pipeline 結束後立刻把 `PIPESTATUS` 整個存下來再判斷，`extract_tag`）；`l10n.py check` 前備份翻譯表、讀 `git status` 失敗就 L FAIL；`seedfixtures` 失敗就那一項 FAIL；`check-debug.py` 的 `restoreedit` 後編輯紀錄沒清掉也算不符。
- 每個外部指令、helper、前置步驟失敗會走到哪裡，列在 IMPL／FIX 的報告（FIX-3a3 的自查表）；新增步驟時照同樣原則：必要的失敗 → 依賴的項目 FAIL；只有明確定義成可選、摘要標 SKIP 的才可以跳過（目前只有 `4u`）。

**check.sh 自己的測試**（`python3 scripts/fork/check-test.py`，也是 quick 的 T）：check.sh 的判斷寫在 `scripts/fork/check-lib.sh`（`check.sh` source 它），測試在暫存資料夾放假的 `defaults`、`lsof`、`ps`、`plutil` 指令（PATH 最前面），只呼叫 lib 的函式，不讀寫真的設定、不碰任何資料庫。負對照都要失敗或 exit 2：

| 函式 | 情境 | 要的結果 |
|---|---|---|
| `defaults_snapshot` | export 失敗（非網域不存在）、export 成功但不是 plist、網域不存在 | 前兩個 return 1；不存在寫 `MA-CHECK: domain absent`、return 0 |
| `verify_db_files` | 只有暫存、只有正式、兩者都有、路徑有空白（暫存 home 有空白；正式的 `Application Support`）、只有 `-wal` 在正式、lsof 失敗、lsof 沒輸出 | 只有「只有暫存」（含有空白的暫存 home）通過 |
| `compare_status` | brand.py compare 回 0、1、2、其他 | PASS、需人工、FAIL、FAIL |
| `validate_only` | `999`、空字串、`3,999`、`3,I1,S` | 前三個 return 2，最後一個通過 |
| `owned_pid` | pid 的執行檔是這次的 app、是別的程式、pid 不在 | 只有第一個通過 |
| `isolate_debug_app` | 複製出來的 DEBUG 版 | `CFBundleIdentifier` 是測試 id、沒有 URL scheme、文件類型、匯出的 UTType；簽章驗得過；id 給成正式的就拒絕 |
| `cleanup_test_domain` | 測試網域、它的 Preferences／HTTPStorages／Caches 檔 | 只刪測試 id 的；給正式 id 就拒絕、什麼都不刪 |
| `snapshot_diff` 和結束流程 | 檢查中使用者把正式網域的既有值改了（移動主視窗）、建立了原本沒有的鍵（`settingsPage`） | #12 FAIL、列出那些鍵；正式網域一次 `write`、`delete` 都沒有，使用者的值原樣留著 |
| `cleanup_test_domain`（失敗） | `lsregister -u` 失敗、`defaults delete` 失敗而網域還在、刪檔失敗而檔還在、`defaults read` 回的不是「不存在」 | 都 return 1、印出哪一步 |
| `prepare_handlers` | `check-handlers.swift` 編譯失敗、helper 執行失敗、輸出缺 `scheme-default` 或 `type-default` | 都 return 1（DEBUG 項目不開始） |
| `check.sh`（CLI，假的 `swift`、`defaults`、HOME 在暫存資料夾） | `--only 5`、`--only 5,12`、`--quick --only 5`，建置失敗 | 不會因為 `NOTE` 沒有值而中止；5 FAIL（說明是建置失敗）、12 FAIL（缺處理程式快照）、exit 1 |
| `check.sh`（CLI） | `--only`、`--out` 後面沒有值 | exit 2 |

另外 `brand-test.py` 加 `brand.py compare` 的測試：相同 0、有差異 1、基準缺 `Info.plist` 或沒有翻譯 2。

**快取位置**：預設 `~/Library/Caches/ShiyinBuild/check`（建置快取 `scratch/`、基準版 `base/<tag>/`、這次的 `run-<時間>/`）；環境變數 `MA_CHECK_CACHE` 可以換到別的資料夾，用來在不刪現有快取的情況下測「沒有基準快取」的路徑。快取會被建立、`--clean-cache` 會刪裡面的東西，所以在任何建立、建置、清理之前先核對（`resolve_cache`，REVIEW-3a5 P2-9），不通過就 exit 2、什麼都不建也不刪：

- 先解析成真實的絕對路徑（符號連結解開；不存在的部分照字面接上）。`MA_CHECK_CACHE` 本身、或預設路徑被換成符號連結，都看解開後指到哪裡。
- 受保護的位置（也先解析）：`~/Library/Caches/ShiyinBuild/app`（使用者可能拿來錄音的 app）、`~/Library/Application Support/Shiyin`（正式資料）、有設的話 `SHIYIN_HOME`、這個 repo。快取等於它們、在它們底下、或是它們的上層，都拒絕。另外快取不能是 `$HOME` 或 `/`，也不能是 `$HOME` 的上層。
- 自訂值（有設 `MA_CHECK_CACHE`）只接受三種：還不存在（check.sh 會建立）、空資料夾、已經有 check.sh 放的所有權標記 `.ma-check-cache`。其他既有的資料夾、不是資料夾的檔都拒絕。通過後建立資料夾並寫入標記。
- 預設值不用標記（照舊可用），但同樣要通過受保護位置的核對。
- `--clean-cache` 只刪快取底下 check.sh 自己的三個子資料夾（`scratch`、`scratch-base`、`base`），而且只在快取是預設位置、或有 `.ma-check-cache` 標記時才刪。

**品牌比對的基準**：`--base-app` 沒給時，用 `git describe --tags --abbrev=0 --match 'v[0-9]*' HEAD^` 找到的 fork tag（現在是 v5.0.1），`git archive` 那個 tag 到暫存資料夾、用它自己的 `build-app.sh`（同樣的複本規則）建 release，放在 `~/Library/Caches/ShiyinBuild/check/base/<tag>/`，之後直接用。用同一台電腦、同一版 Xcode 建，`xcstringstool` 的版本差異不會變成假的差異（F7.5 跟 GitHub 上的 4.7.6 比時就多了 3 條）。

**怎麼確定檢查會抓到問題**（PLAN 階段 3a 的驗收）：在暫存 worktree 故意弄壞、不 commit，跑對應的項目要 FAIL、整體 exit 1，例如拿掉一個 `MA-FORK` 接點（I1）、原始碼加一句不查表的品牌字（#3）、讓「只改這句」不在同一筆交易或標記不套用（#5）。結果寫在 commit 訊息。

### F0.5 上游監看（`scripts/fork/upstream-watch.py`、`.github/workflows/upstream-watch.yml`，PLAN-fork-5.0 §8.2、階段 3b）

每天機械式比對上游有沒有新東西、會不會跟 fork 衝突或撞名、有沒有做了跟 fork 相似的功能。只篩選、不判斷：有 🔴 或新 tag 時由統一入口派 Claude 讀報告做語意判斷（upstream-sync §5）。

**報告只放 GitHub Actions 的 artifact**（使用者決定，DECISIONS-fork-5.0 第 6 項）：不建立 Issue、不留言、不推送；job summary 只寫一行；報告內容只有兩個公開 repo 的程式碼和文件，不放使用者的路徑、帳號。workflow 的權限只有 `contents: read`，不用任何 secret。

**範圍**：比對的三個點是
- `fork`：fork 的 main（Actions 上是 checkout 的 commit；本機預設 `main`）；
- `head`：上游要看的那一點（預設 `upstream/main`）；
- `base`：上次看過的上游（狀態檔裡的 `upstreamMain`）；沒有狀態檔時用 `git merge-base fork head`（fork 已經合進來的上游）。`--base`、`--head`、`--fork`、`--merge-base` 可以指定，用來重播一段歷史（例如 `--fork v4.7.6 --merge-base 78ceab8 --base 78ceab8 --head refs/upstream-tags/v5.0.0`：當時上游重寫過歷史，merge-base 要自己給）。

**比對方法**（只用 Python 標準函式庫和 git）：
1. **新東西**：`refs/upstream-tags/*`（不看 `win-v*`，fork 只做 Mac）和 `head` 跟狀態檔比。列新 tag（附 tag 的說明文字）、`base..head` 的 commit 標題。上次看過的 `upstreamMain` 不再是 `head` 的祖先 → 🔴「上游改寫了歷史」；已經看過的 tag 指到別的 commit → 🔴。
2. **試合併**：`git merge-tree --write-tree --name-only [--merge-base=…] fork head`。列衝突檔、每個檔的衝突處數（合併結果裡 `<<<<<<<` 的數量）；每一處看前後 20 行的 `MA-FORK(F#)` 標記歸到功能；附近沒有標記時，歸到 manifest 把這個檔列為接點或 `upstreamFiles` 的功能（標「依檔」）；都沒有才歸「品牌／其他」。
3. **改到 fork 接點但沒衝突**：fork 的接點在上游檔裡是加上的行，所以先用 `git diff -U0 <merge-base> fork -- <檔>` 找出含 `MA-FORK` 的 hunk 在合併基準版上的位置（錨點），再看上游 `git diff -U0 <merge-base> head` 的 hunk 有沒有落在錨點前後 3 行內；有衝突的檔不重複列。檔案清單來自 manifest 的 `markers`。
4. **名稱碰撞**（上游新增的行；名稱層級的保守篩選，列出來給人判斷）：UserDefaults 鍵（`forKey: "…"`、`…Key = "…"`、`@AppStorage("…")`）、DebugControl 的 `case "…"`、`registerMigration("…")`、`CREATE TABLE …`、Info.plist 的新鍵：精確比對 manifest 各功能的 `settingsKeys`、`debugCommands`（多字的如 `hotkey mute` 是上游指令的子指令，不算）、`migrations`、`tables`、`infoPlistKeys` 和 `rules.legacyNames`，另外 `ma[A-Z]` 開頭的設定鍵、`ma_` 開頭的 migration 和表、`MA` 開頭的 Info.plist 鍵也算。翻譯表的鍵：上游新增的鍵 ∩ fork 自己加的鍵（fork 的翻譯表減掉合併基準的）。改到 `Sources/Shiyin/Fork/` 底下的檔。型別／函式：不直接用 manifest 的 `symbols`（裡面混了上游的型別，例如 `MicrophoneSource`），而是解析 fork 在 `Sources/Shiyin/Fork/` 的 Swift 檔：宣告的型別（`class|struct|enum|actor|protocol|typealias`），以及加進上游型別的 `extension` 第一層的成員（`func`、`var`、`let`；只看大括號深度，不是完整的 Swift 解析）；上游新增行上宣告的型別和 `func` 名稱撞到這些就列出來，但合併基準的 `Sources` 裡已經有的名字不算（上游只是改到既有那一行）。只比名稱，不看宣告在哪個型別、哪個作用域：上游在別的型別加了同名方法也會列出來，由人判斷。
5. **搬動會議資料的 SQL**：上游新增的行符合 `UPDATE (segments|bookmarks|speakers|meetings) SET … (start|end|time|meeting_id)`、`INSERT INTO … SELECT`，或新增名稱含 snapshot／restore 的函式 → 🟡，列成「fork 的表要不要跟著處理」（§F-DB）。
6. **相似功能**：manifest 每個功能有 `watchKeywords`（`zh`、`en`），掃上游新增的行（程式、翻譯表、docs），每個功能列命中的關鍵字和幾行例子；上游 `docs/requirements.md` 新的章節（`## `、`### ` 開頭、標題在 base 沒有的）跟 `docs/fork/requirements.md` 每個 F 段落算相似度：中文用 CJK 字的雙字組、英文用小寫單字（3 個字母以上），兩組合起來算 Jaccard。分數 ≥ 門檻、或那一節命中同一個功能的關鍵字 ≥ 2 個 → 列為「可能相似」，附兩邊的標題、摘要、分數、命中的關鍵字。門檻 PLAN 先定 0.2，用 78ceab8..v5.0.0 校正成 **0.08**：上游 57 個新章節對 fork F 段落最高的五對（R81 錄音島／F3、R75 錄不到電腦聲音／F3、R92、R101／F4、R74／F3）都是 5.0 合併時真的要處理的，第六名起開始混進不相干的，0.2 一對都抓不到（理由寫在 `SIMILARITY_THRESHOLD` 旁）。關鍵字要具體：太常見的字（「標記」會撞到「標記重點」、「拾音」「名稱」「圖示」到處都是）不放進 `watchKeywords`，品牌由第 7 點管。
7. **品牌**：上游新增或改過的 Swift 檔，用 `brand.py` 同一個掃描器切出字串常值；字串常值的**整個來源範圍**（從開頭的引號到結尾，三引號的多行字串也算整段）只要有一行是上游新增的，就檢查它含不含「拾音」「Shiyin」（只改多行字串內文、開頭那行沒變也抓得到）。不經過翻譯表又不在白名單的（建置時換不到）→ ⚪ 列出來（報告的格式表把品牌放在 ⚪，但這一類在摘要裡標 🔴 計數）；經過翻譯表的只計數。

**報告**（markdown 一份，標題「上游監看 YYYY-MM-DD：上游 x.y.z（N 個新 commit）」，x.y.z 是 head 能走到的最新 `v*` tag）：
1. 摘要：新 tag 和說明、改寫歷史；建議（直接跟／先看／先等／不用動）：有改寫歷史、衝突、名稱碰撞、換不到的品牌字 → 先看；新 tag 是大版本（x.0.0）→ 先等它的第一個修正版（upstream-sync §2.2）；只有 patch 而且沒有 🔴 → 直接跟；沒有新東西 → 不用動。
2. 🔴 衝突表：檔、處數、歸屬功能。
3. 🔴 名稱碰撞。
4. 🟡 改到 fork 接點但沒衝突。
5. 🟡 搬動會議資料的新 SQL。
6. 🟡 可能相似的功能。
7. ⚪ 品牌：建置時換不到的新字串（另外計數經過翻譯表的）。
8. ⚪ 新的 migration、設定鍵、DEBUG 指令、`scripts/dev` 工具（給 CLAUDE.md 補注意事項用）。

另外輸出同樣內容的 JSON（`--out-json`）給機器讀。

**exit code**：0 沒有新東西（沒有新 commit、新 tag、改寫）；1 有新東西；2 工具錯誤（git 失敗、manifest 讀不到、merge-tree 不是 0／1 等）。失敗一律 2，不能被當成「沒有變化」。

**狀態檔**（`--state`，JSON：`upstreamMain`、`tags`〔名稱 → commit〕、`checkedAt`）：有 `--update-state` 才寫，寫到 `--state-out`（沒給時就是 `--state`）；本機預設不寫。**狀態只能在報告交付之後前移**（REVIEW-3b P2-2：報告只放 artifact，先存狀態再上傳時，上傳失敗或取消，這批警告就永久看不到了）：workflow 的順序是 Compare（新狀態寫到另一個檔 `.upstream-watch-next/state.json`）→ Upload report（`if-no-files-found: error`）→ Promote state（把新狀態搬到 cache 的路徑）→ Save state；Promote、Save 的條件都是 Compare 的 exit 是 0 或 1、而且 Upload 的 outcome 是 success。Compare 是 0／1 卻沒有 md、json 報告檔也算錯誤。上傳失敗、被取消時 cache 留著舊狀態，下一輪照樣報出同樣的警告。Actions 用 `actions/cache` 存（每次用新的 key `upstream-watch-state-<run_id>`、`restore-keys` 取最近一份）：比從前一次的 artifact 取簡單，不用第三方 action、不用 `actions: read` 權限；cache 7 天沒用會被清掉，清掉時退回「跟 merge-base 比」，只是多報一次、不會漏。

**測試**：`python3 scripts/fork/upstream-watch-test.py` 在暫存 git repo 造上游、fork 的合成情境，測每一節（新 tag、改寫歷史、衝突歸屬、改到接點、各種名稱碰撞、搬資料的 SQL、相似功能、品牌）和 exit code（沒有變化 0、有新東西 1、工具錯誤 2）。列進 check.sh 的 quick（W，§F0.4）。

### F0.6 推送時自動檢查（`.github/workflows/fork-check.yml`）

每次推送到 main、每個 pull request 都在 GitHub 的 Mac runner 上跑 `scripts/fork/check.sh --quick`（§F0.4）。這樣靜態的回歸檢查不必等人在本機跑，push 之後就知道有沒有壞。完整模式（建置、DEBUG 版）照舊在本機跑，CI 不跑：要開 GUI app、等太久，runner 也沒有螢幕可以 `windowshot`。

**觸發、環境**

- 觸發：`push`（只有 `main`）、`pull_request`、`workflow_dispatch`。
- 同一個分支或 PR 有新的推送時，取消還在跑的舊 run：`concurrency` 用 `github.ref`，`cancel-in-progress: true`。
- `runs-on: macos-26`，跟 `release.yml` 一樣。Xcode 也一樣用 runner 預設的那一版，只在「環境」步驟印出 `xcodebuild -version`、`swift --version`、`sw_vers`。
- `--quick` 不建 app、不開 DEBUG 版，但**會編譯**：
  - L（`l10n.py check`）用 `swift build --target Shiyin`（`-emit-localized-strings`）抽介面字串，建置快取在 `~/Library/Caches/ShiyinBuild-l10n`。runner 是全新的，所以每次都是冷編譯，會下載 GRDB、FluidAudio 等依賴和 whisper、llama 的 binary target。
  - 另外用 `xcrun swiftc` 編兩個小檔：`brand-hooks-test`、TSan 的 `LockedValue`。
- 時間：
  - 隔離的冷跑實測（全新 HOME、SwiftPM 的快取也是空的；REVIEW-CA）：L 約 3 分鐘，整個 quick 約 4.5 分鐘。
  - 本機有快取時約 2 分鐘。
- 目前**不快取 SPM**。
- `timeout-minutes: 30`：照上面的實測應該夠，但 runner 的下載速度、編譯速度沒看過。第一次 CI 看實際耗時，太接近 30 分鐘或太慢時，再考慮放大 timeout，或用 `actions/cache` 快取 `ShiyinBuild-l10n` 的依賴（同樣鎖 SHA）。

**安全**

- 權限只有 `contents: read`，工作層級不另外加權限。
- 不用任何 secret、不用 `GITHUB_TOKEN`。
- `actions/checkout` 用 `persist-credentials: false`。
- 第三方 action 鎖在 commit SHA，沿用 §F0.5 查證過的 checkout、upload-artifact。
- 不推送、不建 Issue、不留言。

**要準備的東西**

- I1 要上游的基準 tag（`refs/upstream-tags/<manifest upstream.base.tag>`）。checkout 之後，只把那一個 tag 從上游抓進 `refs/upstream-tags/`，不碰 `refs/tags`。tag 名稱從 manifest 讀，不寫死。
- checkout 用 `fetch-depth: 0`。

**在 runner 上每一項應該是什麼結果**

不改 check.sh 的失敗語意。runner 跟使用者的 Mac 只有下面這些差別，每一項都照原本的規則判斷：

| 項目 | runner 上 | 預期 |
|---|---|---|
| 開始前 | 沒有 `~/Library/Application Support/Shiyin`、沒有 DEBUG 版 | 照常開始（沒有錄音資料夾就不算在錄音） |
| 12、開始時的快照 | 沒有 `com.weiwei.shiyin` 網域 | macOS 27.2.1 上 `defaults export` 不存在的網域會寫出空的 plist、exit 0，快照就是空的 plist；前後相同 → PASS。export 失敗時才看「網域不存在」的訊息（§F0.4 的嚴格比對） |
| 4、4u | 有 `gh`，但沒有給 token | `gh variable get` 失敗 → 4u SKIP，4 照樣 PASS（4u 是唯一可選的子項） |
| 3、T、W、I1、I2、11 | 只用 python3、git、`xcrun swiftc`、`codesign` | PASS |
| L | `swift build --target Shiyin` 冷編譯，要下載依賴（要網路） | PASS（約 3 分鐘） |
| C | 沒有開 DEBUG 版 | PASS |

**macOS 26 上還沒看過**：runner 是 macOS 26，下面兩件事還沒看過：

- `defaults export` 不存在的網域會不會像 27.2.1 一樣寫出空的 plist；
- export 失敗時的訊息是什麼。§F0.4 只認兩種完全相同的訊息：27.2.1 實測的 `Error: Domain '<網域>' not found.`，和舊的 `Domain <網域> does not exist`。

如果 export 失敗、訊息又是別的寫法，開始時就判斷不了設定快照，check.sh 會 exit 2，CI 變紅。

- 這是預期中的失敗方式，不是假通過。
- 處理方式：「環境」步驟會把 `defaults read com.weiwei.shiyin` 的 exit code 和 stderr 印在 log，check.sh 的輸出會寫 export 為什麼失敗。看過那一行後，把那個寫法加進 `domain_absent_message`（一樣要整行完全相同），不放寬比對。

**輸出**

- artifact：check.sh 輸出資料夾裡的 `summary.md`、`logs/`、`defaults-*.plist`，名稱 `fork-check-<run_id>`，保留 14 天；`if: always()`，失敗時也上傳。
- job summary：只放 `summary.md` 裡的表格行（`|` 開頭的行）。
  - 內容是項目、狀態、耗時、證據檔名、說明，沒有使用者資料。
  - runner 上的路徑是 runner 自己的（`/Users/runner/…`）。
- check.sh 的 exit code 就是這一步的結果：1（有 FAIL）、2（沒開始）都讓 job 失敗。不加 `continue-on-error`、`|| true`。

**失敗時的編譯診斷**

- L（`l10n.py check`）的 `swift build` 輸出被上游的 `l10n.py` 丟掉（stdout 是 DEVNULL），編譯失敗時 log 只看得到 `CalledProcessError`。`l10n.py` 是上游的檔，不改。
- 所以 workflow 在 `check.sh --quick` 後面加「編譯診斷（失敗時）」：`if: failure()`，只在 job 已經失敗、而且摘要裡 L 是 FAIL（或沒有摘要）時，用跟 `l10n.py` 完全一樣的指令（同樣的 scratch path、`--target Shiyin`、`-emit-localized-strings`）再編一次，輸出存成 `$RUNNER_TEMP/swift-build.log`，在 log 印出含 `error:` 的行（最多 200 行）和最後 300 行。這一步不會讓失敗的 job 變綠（job 早就失敗了），也不寫進 job summary；log 檔一起放進 artifact。
- 本機和 runner 的 Swift 版本可能不同（2026-11-23 第一次推送：runner 是 Xcode 26.6／Swift 6.3.3／macOS 26.7.2，本機是 Xcode 27.2／Swift 6.4.2），本機編得過不代表 runner 編得過；有 FAIL 時先看這一步的錯誤。

**測試**：`check-test.py` 的 `ForkCheckWorkflow` 做靜態檢查。

- 觸發條件、`contents: read`、工作層級沒有權限。
- action 都鎖 SHA，沒有 secret、`GITHUB_TOKEN`、寫入、`gh issue`、`git push`。
- `persist-credentials: false`；`concurrency` 會取消舊的 run。
- 跑的是 `check.sh --quick`，而且沒有吞掉失敗。
- 上游 tag 放 `refs/upstream-tags/`。
- tag 步驟實際跑一次：從 workflow 抽出那一步的 shell，換上假的 `git`（記下有沒有被呼叫），用惡意或型別不對的 manifest 跑。跨 ref、`../`、換行、分號、命令替換、null、數字、空字串都要被拒絕（exit 非 0）而且 `git` 沒被呼叫；正常的 `v5.0.0` 要呼叫 `git fetch`，refspec 是 `+refs/tags/v5.0.0:refs/upstream-tags/v5.0.0`。拿掉格式檢查那一行時，這個測試要失敗。
- artifact 保留 14 天、`if: always()`；job summary 只取表格行。
- 編譯診斷只在 `if: failure()` 跑、在 `check.sh --quick` 之後和上傳之前，指令跟 `l10n.py` 一樣（`--target Shiyin`、`-emit-localized-strings`、同一個 scratch path），只印 log、不寫 job summary，`swift-build.log` 放進 artifact。

**推送後第一次要確認**

- run 是綠的。
- 摘要表格裡：
  - 3、T、W、I1、I2、L、4、11、12、C 都是 PASS，4u 是 SKIP；
  - 12 的說明是「前後逐位元組相同」。
- 「環境」那一步印出的 `defaults read` 訊息記下來，是不是支援的兩種之一。現在用不到，export 失敗時才用得到。
- artifact 有 `summary.md`、`logs/`。
- 沒有建 Issue。
- 再推一次（或對同一個 PR 連推兩次）時，舊的 run 被取消。

### F0.7 共用入口與接點合併（DF10）

上限 100 行不提高（2026-11-23 使用者決定）。新功能要碰上游時，先看能不能走既有的共用入口；行數快滿時，把既有的接點收進共用入口騰出空間。合併只換「fork 從哪裡被呼叫」，行為不變。

**共用入口**（上游檔各 1 行，以後的 fork 功能加在 Fork/ 裡）：

| 入口 | 上游的那一行 | 現在放了什麼 |
|---|---|---|
| `ForkStartup.install(model)` | AppModel：`ForkStartup.install(self)   // MA-FORK(F0)` | F3 `ForkMute.install`（⌃⌥⌘M、靜音提醒、錄音開始／結束時開關 ⌃⌥⌘M）、F10 `ForkBackup.install` |
| `ForkAppMenuCommands(model:)` | ShiyinApp：`ForkAppMenuCommands(model: model)   // MA-FORK(F0)` | F7 關於 MA、F10 立即備份 |
| `ForkDebug.intercept(args, model:)` | DebugControl `handle` 的 switch 之前：`if ForkDebug.intercept(args, model: model) { return }   // MA-FORK(F0)` | fork 全部的 DEBUG 指令、蓋過上游的 `windowshot`、上游 `hotkey` 的子指令 `hotkey mute` |
| `ForkDebug.augmentState` | DebugControl `state` 的 `return out` 前 | 各功能 `state` 的欄位 |
| `ForkRecordingSettingsRows()` | SettingsView「錄音與轉錄 → 提醒與快捷鍵」最後：`ForkRecordingSettingsRows()   // MA-FORK(F0)` | F11 的「錄音島放在」、F3 的 ⌃⌥⌘M 開關 |
| `ForkIsland.screen()` | RecordingIsland `place` 選螢幕的那一行：`ForkIsland.screen() ?? NSScreen.main ?? NSScreen.screens.first`（`// MA-FORK(F11)`） | F11 錄音島放在哪個螢幕；以後錄音島位置相關的 fork 功能也走這裡 |
| `ForkBackupSettingsSection()` | SettingsView 一般頁 | F10（一般頁的 fork 設定以後也可以改成共用列） |
| `ForkDetailBanners(detail:active:)` | MeetingDetailView 會議頁上方的提示列（原本是 F2 的 `UnappliedTagsBanner` 那一行，F12 改寫，行數不變） | F2 沒套用的標記、F12 改名防呆的提示列和視窗 |
| `ForkSpeakerChip(idx:name:detail:)` | MeetingDetailView `speakerChip` 選名字畫法的那一行（原本是 F2 的 `if …"tag"`，F12 改寫） | F2 標記帶入的名字、F12 自動帶入的名字加依據；回 nil 照上游 |

**這次合併的 3 行**（99 → 96；HK-consolidate）：

1. DebugControl `default:` 的 `if !ForkDebug.handle(…)`（F0）→ 還原成上游原樣的 `default: log.error("unknown debug command \(name)")`。fork 的指令改由 switch 前的 `ForkDebug.intercept` 處理（原本的 `ForkDebug.shadows` 那一行改名、擴大）。
   - 行為不變的前提：fork 的頂層指令名稱跟上游 `DebugControl` 的 `case` 不重疊（`windowshot` 除外，本來就是 fork 蓋過上游）。這樣「先問 fork」跟「上游不認得才問 fork」結果相同。
   - `intercept` 只認 `ForkDebug.commands`（明列的頂層名稱）。不認得的照樣交給上游，最後由上游記「unknown」。
   - 防止以後撞名：`isolation-check.py` 比對三件事，有一件不符就失敗：
     - `ForkDebug.commands` 等於 manifest 各功能 `debugCommands` 的單字名稱；
     - 也等於 fork 各 `*Debug.swift` 比對的指令名稱（多字的 `debugCommands` 例如 `hotkey mute`，第一個字是上游的指令，不算 fork 的頂層指令，但上游一定要還有）；
     - 跟上游 `DebugControl` 的指令名稱的交集只有 `ForkDebug.shadowed`。
   - 指令名稱怎麼收集（上游、fork 同一套規則，`command_names`；HK-fix，REV-HK P2-1）：
     - 用 Swift 的詞彙切分，不是逐行比對：跳過 `//`、`/* */`（可巢狀）註解；字串整個當一個 token，有插值或跳脫字元的不算單純的字面值。
     - 主旨是 `name`、`args[0]`、`args.first` 的 `switch`，大括號第一層的每個 `case` 從 `case` 收到同一層的冒號：逗號分隔，有沒有空白、跨不跨行、中間有沒有註解都一樣。小括號、中括號、大括號（`where` 裡的閉包）裡的冒號、逗號不算。帶 `where` 的照樣算那個字面值（寧可多算）。
     - 不完整解析 Swift，改成保守（HK-fix2，REV-HK-2 P2-2）：`where` 條件裡有 `{`、`}` 或 `?`（閉包、三元運算、optional chaining）時，冒號可能屬於條件本身，一律報錯、要人工核對，不繼續猜。條件裡只有比較、`&&`、呼叫、下標、字典字面值的照常收；`case` 本體裡的閉包、三元運算不受影響（本體的大括號照常算深度）。
     - 掃描提早結束的保險：switch 結尾的 `}` 要自己在一行的開頭、縮排跟 `switch` 那一行一樣；不是的話（裡面的結構讓深度提早歸零，或一行寫完的 switch），報錯、要人工核對。case 找不到結尾的冒號、switch 找不到結尾的大括號也一樣。
     - 同一個主旨跟字串比對（`name == "x"`、`"x" == args[0]`），檔裡任何地方都算。
     - 最外層的 pattern 不是字串字面值（`let x where …`、運算式、有插值的字串），或上游找不到這樣的 `switch`：報錯、要人工核對，不默默少算。現在的上游、fork 程式都沒有這種寫法，不需要白名單。
     - 回歸測試在 `isolation-check-test.py` 的 `DEBUG_CASES`：上游寫成有空白、沒空白、跨行、中間有註解、帶 `where`、`if name ==` 的撞名，fork 端沒空白、跨行的未列名稱，兩邊看不懂的 pattern 都要失敗；`where` 裡的閉包加三元運算（REV-HK-2 的兩個反例）、巢狀閉包、字串插值、沒有括號的三元運算、optional chaining，case 本體裡的閉包之後的撞名，switch 結尾不在行首，也都要失敗；只出現在註解裡、本體裡的三元運算和閉包、`where` 裡的字典字面值、正常的要通過。
   - 上游新增同名指令時，`upstream-watch` 本來就會列出名稱碰撞（§F0.5）。
2. DebugControl `case "hotkey":` 那一行（F3 加了 `mute` 的分支）→ 還原成上游原樣。`hotkey mute` 改在 `intercept` 裡先接（`args[0] == "hotkey" && args[1] == "mute"` 才接，其他的 `hotkey`、`hotkey bookmark` 照樣交給上游）。
3. AppModel `recordingFinished` 裡的 `GlobalHotKey.shared.setMuteEnabled(false)   // MA-FORK(F3)` → 拿掉。改由 `ForkMute.install` 包住 `recorder.onFinished`（跟既有包 `onStarted` 的做法相同）：先 `setMuteEnabled(false)`，再呼叫上游原本的回呼。
   - 上游只有 `AppModel` 的一處（`recorder.onFinished = { … recordingFinished … }`）設這個回呼，在 `ForkStartup.install` 之前；`recordingFinished` 也只從這裡被呼叫。
   - 原本 `setMuteEnabled(false)` 在 `recordingFinished` 的第 3 行，前兩行（關掉「要停止錄音嗎？」、取消 ⌃⌥⌘B）跟它互不相關。改成在整個 `recordingFinished` 之前做，時間點一樣是「錄音結束、處理結果之前」。

**一併改名（行數不變）**：SettingsView 的 `ForkMuteSettingsRow()   // MA-FORK(F3)` 換成共用列 `ForkRecordingSettingsRows()   // MA-FORK(F0)`，裡面照樣只有 F3 的開關（同一個 `ForkMuteSettingsRow` 畫面）。這是 F11 要放設定的地方，先改成共用入口。

**沒有合併的候選**：見 DF10 的「沒選的做法」。

**第二次整併：5 行**（99 → 94；A12，2026-12-08 使用者決定「先整併再修 A1、A2」，DF23）。每一項都只換 fork 被呼叫的位置，結果不變：

1. **MindMap `clean`、`shownTopics` 的 private → internal（F4，2 行）→ 還原成上游原樣（private）。**
   - F4 的議題切段（`Fork/Notes/NotesModel.swift`）改用 fork 自己的 `MindMap.forkShownTopics`、`forkIsShown`、`forkClean`。
   - `forkShownTopics` 一趟篩完：條件 `forkIsShown`（有標題或有重點）照 5.5.0（MIT）的寫法，跟既有的 `topicBranches` 共用同一個條件。
   - 第一版改成逐一問上游公開的 `shownTopic(_:branch:)`：結果相同，但每問一次上游都重篩整份，篩選從線性變成平方時間（REV-A12 P2-3：600 個議題約 0.4 秒）。改回一趟。
   - 跟上游的等價改由測試守住：check.sh #19 的 `maimport topics 100/300/600` 合成議題（空標題、只有空白的重點、只有換行的標題、正常的），逐一比對上游公開的 `shownTopic`，`topicBranches` 也要對得上，時間要是線性的。上游改了判斷時這個比對會 FAIL。
   - `forkClean` 是三行的字串整理（換行換空白、去頭尾空白），照 5.5.0（MIT）的寫法放在 fork 檔。
2. **AppModel `exportBundle(meetingId:)` 的 `ForkSpeakerTags.attach(ExportBundle(…), db:, meetingId:)`（F2，跨 2 行）→ 只留結尾那一行。**
   - 開頭的 `return ExportBundle(meeting: …` 回到上游原樣。
   - 結尾的 `folderName(meeting.folderId))` 後面接 `.forkWithSpeakerTags(db: db, meetingId: meetingId)`，裡面照舊呼叫 `attach`。呼叫的是同一個函式、同樣的參數。
3. **AppModel `reloadDetail` 的 `[.segments, .corrections, .speakerTags]`（F2，1 行）→ 還原成上游的 `[.segments, .corrections]`。**
   - 只換標記（`.speakerTags`）時要重算的只有標記對上的說話者（`forkTags.rebuild`），上游的其他索引不看標記。
   - 改成 fork 的 `MeetingDetail.speakerTags` 的 setter 在設定時就用當下的段落重算。`reloadDetail` 讀標記在讀段落之後，所以同時重讀段落時用的是新的段落；之後上游的 `buildIndexes` 照樣會再算一次。
   - 完整載入（`loaded.speakerTags = …`）時多算一次，之後 `buildIndexes` 照樣重算，結果一樣。
4. **RecordingWriter 的 `let micPaused = lock.withLock { micMuted }` 和 `} else if micPaused {`（F15，2 行）→ 併成 1 行 `} else if lock.withLock({ micMuted }) {`。**
   - 這個值只在雙聲道時用到。原本在判斷聲道數之前讀，現在在 `else if` 裡讀，都在同一次寫入裡、同一把鎖，結果一樣。
   - 這不是把兩行擠成一行：上游沒有的那一行（變數）拿掉，剩下的仍是 fork 加的一個分支。

- 整併之後再加 F17 的 5 行（§F17.3），變成 **99**（第 100 個沒有用）。
- **驗證整併沒有改變行為：** check.sh #5、#6（標記、封包帶標記、編輯和重讀）、#7（暫停麥克風的錄音檔、即時逐字稿的混音）、#9、#10（議題切段、分段複製）、#18（標準答案）、#19 的 `maimport topics`（F4 篩選跟上游等價、線性）、I1、I2（接點）。

**第三次整併：1 行**（REV2-A12，2026-12-08；給 F17 的「安裝錄音」接點騰位子，DF23）：

- **AppModel `reloadDetail` 的 `if parts.contains(.speakerTags) { updated.speakerTags = … }`（F2）→ 還原成上游原樣（拿掉這一行）。**
  - fork 用 `.speakerTags` 局部重讀的只有 F2 自己的 4 個地方加 1 個 DEBUG：錄音中標記、標記一行、清掉一行的標記、刪標記，加上 DEBUG 的 `tagspeaker add`。都是 `perform(.detail([.speakerTags])) { … }`。
  - 改成 fork 的 `AppModel.forkPerformTags { … }`：
    1. `perform` 之前先看 `reloadDetail` 會走哪一條：選取的會議就是 detail 那一場時走局部重讀，否則整份重讀（`reloadDetail` 開頭的同一個條件）；
    2. 照舊 `perform(.detail([.speakerTags]))`（`reloadDetail` 對 `.speakerTags` 已經不做事，只有 `detail = updated`、`syncReviewDraft`）；
    3. 走局部重讀時才 `forkReloadTags()`：設 `detail.speakerTags`，setter 用當下的段落重算對應（第二次整併的第 3 項）。
  - `perform` 是同步的，`work` 只寫資料庫、不換選取。整份重讀時標記已經在完整載入時讀過（`AppModel` 的 `loaded.speakerTags`），不再讀第二次（REV3-A12 P3-3），結果跟原本一樣。
  - 跟原本的差別只有：detail 多換一次（先換、再換標記），最後的狀態相同。`syncReviewDraft` 不看標記。
  - **回歸：** #19 在錄完的會議上 `tagspeaker add` 再 `tagspeaker delete`，每次讀 `state` 的 `speakerTags`（fork 的 DEBUG 欄位，畫面上 detail 的標記名字）和 `detailMeetingId`，要跟資料庫一致；#5、#6 照跑。

**第四次整併：1 行**（B1，2026-12-09；給 F18 的 `StreamConverter` 接點騰位子，DF25）：

- **SpeakerEdits 的 `static func forkAddSpeaker(…) { try addSpeaker(…) }`（F2，包上游 private 的 `addSpeaker`）→ 拿掉。**
  - fork 只有 F2「只改這句」（`SpeakerTagStore.reassignSegments(…, naming:)`）用它新增一位說話者。
  - 改成 fork 自己的 `ForkSpeakerTags.addSpeaker(db, meetingId:)`：照 5.5.0（MIT）`addSpeaker` 的寫法（下一個編號、會議語言的預設名稱、沿用這場第一位的 `audio_source`、插入），8 行。
  - fork 只合到上游 5.5.0，5.5.1 以後是 AGPL、不跟，所以這份複本不會跟上游走岔；upstream-watch 照舊會列出上游 `SpeakerEdits.swift` 的變動。
  - **回歸：** check.sh #5（`f2-atomic-check.py`：「只改這句」新增說話者、命名、整筆回復）、#6。

**這次也沒選的候選：**
- ReleaseNotes 的兩行（F7）：改成一行要讓 fork 的挑選先試、上游的三元運算接在 `??` 後面，要加括號，就得改上游那兩行。
- SpeakerEdits、Voiceprints 包上游 private 函式的 `fork…` 包裝：同 DF10，擠成一行不算真的減少。

**第五次整併：1 行**（UF3，2026-12-09；給 F19 的 `Subprocess.run` 接點騰位子，DF27）：

- **ReleaseNotes `brief` 的 `let picked = english ? … : …`（F7，`?`、`:` 兩行接點）→ 整句換成 1 行 `let picked = Brand.releaseParagraph(paragraphs, english: english)`。**
  - `Brand.releaseParagraph` 的內容就是原本那兩行的運算式，一字不改搬進 fork 的 `Brand.swift`：英文取第一段開頭是 `Brand.names("Shiyin")` 任一個（不分大小寫）的，沒有就取最後一段；中文取開頭是 `Brand.names("拾音")` 任一個的，沒有就取第一段。
  - 第四次整併沒選它，是因為當時想保留上游的三元運算、只在前面插 fork 的挑選，要加括號、改到上游那兩行。這次不保留上游的三元運算，整句（上游的 3 行）換成 1 行 fork 的呼叫；fork 只合到上游 5.5.0（MIT），5.5.1 以後是 AGPL、不跟，這一句不會再有上游的改動要合（upstream-watch 照舊會列出 `ReleaseNotes.swift` 的變動）。
  - **回歸：** `brand-hooks-test` 把上游 5.5.0 的原始運算式（換成 `Brand.names` 之前和之後的兩版）跟 `Brand.releaseParagraph` 逐一比對：有／沒有 `MABrand`，fork 的說明、上游的說明、中英段落順序顛倒、只有一段、標題大小寫不同、都不符合時的退路；`check-f1.py` 改成檢查這一行接點；check.sh #4（Q）、#3。

**第六次整併：2 行**（UF4，2026-12-10；給 F21 的兩行接點騰位子，DF29）：

- **AppModel `mergeSpeaker` 的「用合併後的聲紋重新學」（F2 改條件、F16 換呼叫，兩行接點）→ 整句（上游的 3 行：`if`、`learnVoiceprint`、`}`）換成 1 行 `try ForkVoiceLearn.learnAfterMerge(db, id, into: into, name: intoName, source: source)`。**
  - 條件（全域聲紋開著、名字來源是 manual、suggestion 或 tag）和呼叫（`ForkVoiceLearn.learn(… reason: .merge)`）一字不改搬進 fork 的函式。
  - **回歸：** check.sh #17（F16：合併後重新學、不學的旗標）、#5（F2：標記帶入的名字合併後也重新學）。
- **JobRunner `rediarize` 寫回說話者之後的兩行（F2 的 `ForkSpeakerTags.afterTranscription`、F16 的 `ForkVoiceRebuild.relearnInherited`，中間只有上游的註解）→ 1 行 `try ForkVoiceRebuild.afterRediarize(db, job.meetingId, job: job, inherited: inherited)`。**
  - fork 的函式照原本的順序呼叫那兩個函式（先照新的說話者重新對標記，再照繼承的名字重新學），參數不變。
  - 上游原本在這個位置的迴圈（`learnVoiceprint`）在 F16 時已經換成 fork 的呼叫，這次只是把前一行的 F2 呼叫一起收進去。
  - **回歸：** check.sh #17（重新辨識說話者後的繼承與重新學）、#5（重新辨識後標記照新的說話者重新對，F2.10）。
- 兩處都是「上游的幾行換成 fork 的一個呼叫」，跟上游衝突的範圍變小，不是把兩行 fork 程式擠成一行（DF10）。fork 只合到上游 5.5.0，5.5.1 以後是 AGPL、不跟；upstream-watch 照舊會列出這兩個檔的變動。

**第七次整併：3 行**（F22SYS，2026-12-10；給 F22 的看門狗接點騰位子，DF30）：

- **AudioSources 的 DF5（`MicrophoneSource` 4 行、`FileSource` 3 行，共 7 行）→ 4 行。** 上游原本是普通屬性（`var deviceUID: String`、`private(set) var current: AudioDevices.Device?`，`init` 裡 `self.deviceUID = deviceUID`；`FileSource` 是 `var deviceUID = ""`）。DF5 為了加鎖，多了一行 `LockedValue` 的儲存、兩個屬性改成計算屬性、`init` 改成建 `LockedValue`。
  - 改成 fork 的屬性包裝 `@ForkLocked`（`Fork/DF5/LockedValue.swift`）：`wrappedValue` 的讀寫就是 `LockedValue.value`（同一把 `NSLock`、每次讀寫只短暫拿鎖），上游的屬性宣告只在前面加 `@ForkLocked`（`current` 加 `= nil`，包裝的屬性要有初值），儲存那一行拿掉，`init` 回到上游原樣（指定值給包裝的屬性就是用 `init(wrappedValue:)` 建 `LockedValue`）。
  - 行為：每次讀寫照樣經過 `LockedValue` 的鎖，跟改之前一樣；包裝本身是 struct，裡面的 `LockedValue` 參照只在建構時設定，之後不再改（`nonmutating set`），不是新的共享可變狀態。
  - 為什麼 DF10 當時沒選：那時評估的是「把上游的寫法改成別的」；這次上游的宣告原樣保留，只加一個標註，跟上游衝突的範圍比原本的計算屬性小。
  - **回歸：** check.sh #11 的 TSan 小程式改成照 AudioSources 現在的寫法用 `@ForkLocked`（locked 沒有報告；plain、nolock 照樣有報告，nolock 拿掉的是同一份 `LockedValue` 的鎖）；#5、#7（`record-sim` 用 `FileSource`，換麥克風、暫停麥克風）；swift build。

**第八次整併：2 行**（IG2，2026-12-14；給 §F17.5 的三行接點騰位子，97 − 2 + 3 = 98，DF31）：

- **PlayerBar 議題帶的 F4.10（點了哪一支）：`TopicBand` 的 `var onTopic` 宣告、按鈕裡的 `onTopic?(range.branch)` 兩行 → 還原成上游原樣；改由已經是接點的那一行（PlayerBar 建 `TopicBand` 的地方）傳 fork 的 `onSeek`。**
  - 原本：PlayerBar 傳上游的 `onSeek: { seconds in player.seek(to: seconds, play: true) }`，另外加 `onTopic: { ForkTopics.tapped(model, branch: $0) }`；`TopicBand` 多一個 `onTopic` 屬性，按鈕裡 `onSeek(range.start); onTopic?(range.branch)`。
  - 改成：`onSeek: ForkTopics.seeker(model, player: player, topics: topics)`。這個閉包先做上游原本的事（`player.seek(to: 秒數, play: true)`），再用開始時間找是哪一段、照 `ForkTopics.tapped` 處理（紀錄分頁、條列模式才捲）。
  - 行為不變的前提：上游 `TopicBand` 只在點一段時呼叫 `onSeek(range.start)`；議題帶的每一段開始時間都不同（`topicSegments` 拿掉了零長度的段，合併後的段首尾相接、依時間排），而且 `TopicBand` 拿到的 `ranges` 就是同一個 `topics` 陣列，用同一個 `Double` 比對一定找得到那一段。順序跟原本一樣（先 seek，再處理點了哪一支）。
  - **回歸：** check.sh #25 的 `maimport topicband`：照 PlayerBar 的算法算議題帶，用同一個 `ForkTopics.seeker` 點一段：紀錄分頁時從那段開始播放、紀錄頁收到捲到那個議題的請求；逐字稿分頁只播放。失效對照：換成上游原本的閉包（只播放），紀錄頁收不到請求，一定 FAIL。

## F1. 名稱（F1）

- `CFBundleName`（含繁中在地化）設為 `MA`，提供應用程式選單的短名稱；`CFBundleDisplayName` 英文為 `Meeting Assistant`，繁中為「會議助手」。
- App 檔名使用 `Meeting Assistant.app`，對應未在地化的 `CFBundleDisplayName`，讓 Finder 能套用繁中顯示名稱；建置、安裝、DMG 和 CI 同步調整並引用含空白的路徑。
- SwiftUI 取代 `.appInfo` 群組的預設按鈕，呼叫 `orderFrontStandardAboutPanel(options:)`，只指定 `.applicationName` 為 `MA — Meeting Assistant`，版本、圖示和 `Credits.html` 沿用系統行為。
- App 圖示（F1.6）：原始檔是 `Resources/AppIcon-1024.png`（1024×1024、sRGB、外框透明；Apple 圖示範本：圓角方塊 824×824、圓角 185 置中，奶茶色 #F4EADB→#E3CFB4→#D6BC97 漸層加極淡內緣暗角，貓的照片用 Vision 去背後放在框內）。`scripts/make-icon-from-png.sh` 用 `sips` 從原始檔直接縮出 16、32、128、256、512 的 @1x／@2x 共 10 張（512@2x 就是原圖），`iconutil -c icns` 產生 `Resources/AppIcon.icns`，重跑結果相同；`build-app.sh`、`make-dmg.sh`、CI 照舊複製 `AppIcon.icns`（Info.plist `CFBundleIconFile` = AppIcon），Finder、Dock、「關於 MA」都用它。官網與 README 的 `docs/images/icon.png` 是原始檔縮成 256，`site/public/favicon.png`（64）、`apple-touch-icon.png`（180）照 `site/make-images.sh` 的 `sips -z` 從 icon.png 縮。上游的 `scripts/make-icon.swift` 畫舊的波形圖示：fork 保留檔案以減少合併衝突，但不再使用（檔頭註明），跑了會蓋掉 fork 的圖示；合併上游時 `AppIcon.icns`、`docs/images/icon.png` 的圖示衝突一律保留 fork 的版本，再跑 `make-icon-from-png.sh` 確認。`site/` 從 5.0.1 起照上游原樣（fork 沒部署官網，F7.6），裡面的 favicon、apple-touch-icon 也是上游的。
- 介面文字使用「會議助手」／`Meeting Assistant`，提到左上角的應用程式選單時使用 `MA`。內部 Swift target、執行檔、Bundle Identifier、資料和設定位置維持原值（F1.4）。4.7.6 以後名稱都在建置時換（§F7）：原始碼、翻譯表、Info.plist 照上游寫，上面這些值由 `scripts/fork/brand.py` 寫進建好的 app。
- 驗證：Swift 建置、字串抽取與中英翻譯檢查、plist 檢查、打包腳本語法檢查；檢查中英文 bundle 讀取的短名稱和顯示名稱。

- 本地 MCP（4.7）：保留伺服器／CLI 設定鍵 `shiyin`、`bin/shiyin-mcp`、執行檔 `Shiyin` 與 `shiyin://` scheme。設定頁、錯誤訊息這些查翻譯表的文字在建置時換成會議助手；給 AI 工具的英文訊息、`serverInfo` 照上游寫 Shiyin（F7.3）。啟動檔使用 `Bundle.main.executableURL`，能指到含空白的 `Meeting Assistant.app`，不寫死上游 app 名稱。
- Claude Desktop 設定格式錯誤的訊息照上游查翻譯表，建置時跟其他訊息一起換（4.7.6 以前在執行時只換前綴，§F7 之後拿掉）。MCP 的共同標準答案保持上游內容。

## F2. 錄音中標記說話者（F2，DF1）

錄音中不辨識說話者，只記下使用者的標記（時間範圍、名字）；正式轉錄分出說話者後，依時間把名字套到說話者。

### F2.1 資料模型（migration `ma_speaker_tags_v1`）

- 合併 4.0.0：上游的 `v8`／`v9` 保留原樣。Fork 舊版也叫 `v8`，但建立的是 `speaker_tags`；在 `v9` 後以獨立的 `ma_speaker_tags_v1` 補上缺少的 `min_speakers`，並以 `IF NOT EXISTS` 建立標記表及索引。全新、上游 v8/v9、Fork v8 資料庫都走同一流程，既有標記不刪除。
- 合併 4.5.0：保留 `ma_speaker_tags_v1`，接著執行上游參考文件的 `v10`；已經有上游 v10 的資料庫只補 fork 標記表，不重建文件表。
- 回歸檢查：DEBUG 建置後執行 `python3 scripts/dev/check-fork-migrations.py`。使用實際 migrator 與隔離的暫存資料庫，驗證全新、v7、Fork v8、上游 v8/v9/v10 的升級、重新開啟與既有會議／錄音連結／逐字稿／說話者標記／參考文件保留；同時測試標記比對規則，不開啟使用者的資料庫。

```sql
CREATE TABLE speaker_tags (id INTEGER PRIMARY KEY AUTOINCREMENT,
                           meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
                           start REAL NOT NULL, end REAL NOT NULL,   -- 錄音檔的時間（秒），跟逐字稿同一個時間軸
                           name TEXT NOT NULL,
                           kind TEXT NOT NULL,                      -- line：即時逐字稿的一行；now：「正在說話」按鈕
                           created_at TEXT NOT NULL);
CREATE INDEX speaker_tags_meeting ON speaker_tags(meeting_id);
```

- `speakers.name_source` 多一種 `tag`：用標記帶入的名字。
- 封包（`MeetingJSON`）：4.7.6 以前不帶標記；合併 5.0 時改成帶（F2.8，§F-DB.3）。

### F2.2 錄音中標記（F2.1～F2.3）

- 時間：`Recorder.elapsed`（寫進檔案的秒數，暫停的部分不算）。即時逐字稿的時間、正式逐字稿的時間都是這個時間軸（§5.2、§5.3），所以不用換算。
- 一行：標記的範圍就是那一行的開始到結束。這一行「有」的標記 = 中間點落在這一行裡的標記（line、now 都算）。標記一行時先刪掉這一行有的標記，再新增，所以改名字不會留下兩個不同的名字；「清除標記」刪掉這一行有的標記。
- 正在說話：範圍是 `[現在 − 3 秒, 現在 + 1 秒]`（開始不小於 0）。通常是聽了一兩秒、認出是誰才按，前幾秒是他在講，後面 1 秒他通常還沒講完。中間點跟前一個 now 標記差不到 2 秒時取代它（按錯馬上改按另一個人）。暫停時不能按。
- 名單：這場會議的與會者（`participantList`，原本的順序），接著是這場標過、不在與會者裡的名字（依第一次標的時間），不分大小寫去掉重複。認識的人（`people`）放在一行的選單的子選單。
- 新增名字：＋ 加入的名字加進與會者，接在 `participants` 後面（原本用「、」或「，」分隔就用同樣的，不然用「, 」），已經有（不分大小寫）就不加。標記時用的新名字（其他名字…、認識的人）不加進與會者：名單本來就包含標過的名字，清除標記後名字就從名單消失，打錯的名字不會留在會議紀錄的與會者裡（驗證時發現）。
- 說話者辨識關掉時（`AppSettings.diarize`）不顯示標記的介面：沒有說話者可以套用。
- 畫面（§5.4 的左欄，即時逐字稿上方多一排）：

```
┌ 錄音中 ● 12:34   麥克風 ▮▮▮▮▯▯   系統聲音 ▮▮▯▯▯▯          [暫停] [重點] [停止並轉錄] ┐
├───────────────────────────────────────────────────┬──────────────────────────────┤
│ 正在說話  (藍心) (阿華) (Kevin)  [＋]               │ 我的筆記                      │
├───────────────────────────────────────────────────┤                              │
│ [12:01] 藍心  第二，上線日期改到下個月…             │                              │
│ [12:20] 👤    這個改動阿華這週五前上線…             │                              │
│ …       暫定：第三，Lumio 的定價方案…（灰色）       │                              │
└───────────────────────────────────────────────────┴──────────────────────────────┘
```

  - 「正在說話」的名字按下去提示「已標記 12:34 是藍心在說話」。還沒有名字時顯示說明「按 ＋ 加入與會者的名字，誰在說話就按他的名字」。
  - ＋：彈出視窗，輸入框（Enter 就加入）、下面列出還不在名單裡的認識的人（點了就加入），按「加入」。
  - 每一行時間後面是這一行的名字（說話者的顏色，依名單的順序），沒有標記時是淡淡的 👤（滑過時變清楚）。兩者都是選單：名單裡的名字（目前的打勾）、認識的人 ▸、其他名字…、清除標記（有標記才有）。整行按右鍵是同樣的選單，加上「拷貝」（右鍵選單會取代文字原本的選單）。「其他名字…」打開跟 ＋ 一樣的彈出視窗，按鈕是「標記」：標記這一行。
  - SwiftUI 的 `Menu` 在畫面上只畫標題的文字（CLAUDE.md），所以名字用純文字加顏色，不用膠囊背景。

### F2.3 錄完套用（F2.4～F2.7）

`JobRunner.transcribe`：`saveTranscript` 之後、聲紋比對之前呼叫 `AppDatabase.applySpeakerTags`，比對規則在 `SpeakerTagging`（不依賴資料庫，可以單獨測）：

1. 每個標記，算它的範圍跟每位說話者的正式逐字稿段落（`speaker` 有值）重疊幾秒。合計不到 0.5 秒（那段沒人說話）就略過；重疊最多的說話者佔 70% 以上才算「對上」他，不然這個標記不明確。
2. 每位說話者：名字還是預設的（`name_source = 'default'`），而且對上他的標記都是同一個名字（不分大小寫）→ 改成這個名字，`name_source = 'tag'`；聲紋功能打開時跟手動改名一樣 `learnVoiceprint(source: "tag")`（連到認識的人、存聲紋）。對上的標記有兩個以上的名字 → 不套用。
   - 這場會議 `mayHaveMergedSpeakers`（碰撞率 ≥ `Diarizer.Quality.hintThreshold`，§24.5）時只連到認識的人、不存聲紋（`learnVoiceprint(…, remember: false)`，F2.9、DF2）：只標了被併在一起的其中一人時，70% 的門檻擋不下來，存下去的是兩個人混在一起的聲音。所以 `setSpeakerCheck` 要在套用標記之前寫。使用者之後自己改名，或在改名視窗按「儲存」同一個名字（`name_source` 變成 `manual`），就照手動改名存聲紋。
3. 同一個名字可以套到兩位說話者（說話者辨識把同一個人分成兩位時）。
4. 套用後照舊：聲紋比對只比還是預設名稱的說話者，已經連到某人的不會再帶給別人；排整理（會議紀錄就會用名字）；還有預設名稱的才猜說話者。
5. 重新轉錄：`saveTranscript` 保留改過的名字時，`name_source = 'tag'` 的不保留（回到預設名稱），存完再照上面重新對一次，說話者編號變了也會套到對的人。
6. 重新辨識說話者（§23.3，F2.10）：`inheritNames` 和使用者改過句子的說話者都不沿用 `tag` 的名字；`reassignSpeakers`、`setSpeakerCheck` 之後先套用標記（同上，含第 2 點的條件），再重新學沿用的名字的聲紋、聲紋比對。說話者被拆開時，標記對得上的那一位也會拿到名字；對不上了就變成「沒套用的標記」（§F2.4）。
7. 合併說話者（§24.2，F2.11）：合併到 `tag` 的說話者，跟 `manual`、`suggestion` 一樣用合併後的聲紋重新學（`source: "tag"`，第 2 點的條件一樣）。

### F2.4 沒套用的標記（F2.5）

- 每個標記在逐字稿上的位置：跟範圍重疊最多的那一段，沒有重疊就用時間最近的一段。那一段的說話者現在的名字跟標記的名字不同（不分大小寫），就是「沒套用」。依目前的名字判斷，所以使用者自己改名之後就不算了。`MeetingDetail.buildIndexes` 算好每個標記的位置。
- 只在轉錄完、有說話者、不在錄音中時顯示：
  - 會議頁上方（跟猜說話者的提示同一區）：「錄音時標記的名字有 2 個沒有自動套用：Kevin、阿華」「查看」→ 切到逐字稿、捲到第一個並加底色。
  - 逐字稿那一段的文字下面（跟校正建議同一個位置）：「錄音時標記為 Kevin」「刪除標記」「只改這句」「套用到說話者 3」。套用 = 幫那一段的說話者改名（跟手動改名相同，會記住聲紋、會議紀錄裡的名字一起換）。
  - 只改這句（F2.12）：標記蓋到的句子 = 那一段的說話者（`segmentSpeaker`）的段落裡，跟標記範圍重疊至少佔這一句一半長度的，加上那一段本身（`SpeakerTagging.covered`）；不只一句時按鈕是「只改這 N 句」。改給誰：這場有名字相同（`sameName`）的別位說話者就改給他，沒有就新增一位，名字是標記的名字、`name_source = 'manual'`（使用者按了才改，跟改名一樣算自己確認的）。走 `reassignSegments`（§24.3，`speaker_manual`、復原、沒有段落的說話者拿掉都一樣）；新的說話者沒有聲紋，不連到認識的人、不改會議紀錄（同 R23 不做的「改過句子後重新算聲紋」）。
- 套用了的名字（`name_source = 'tag'`，F2.9）：會議頁的說話者列跟聲紋自動帶入的名字用同一個元件（`AutoSpeakerName`），後面的小標記是「標記」（不是「自動」），選單一樣是「是別人：」、「其他人…」、「不是 X（不知道是誰）」；說明是「錄音時標記的名字。不對的話點名字」。逐字稿的改名視窗也有「不是他」，說明是「這個名字是從錄音時的標記帶入的。不對的話直接改名，或按「不是他」。」。「不是他」跟聲紋的一樣（`rejectVoiceprintMatch`）：回到預設名稱、`name_source = 'manual'`、刪掉這場這位說話者的聲紋；標記還在，所以會出現在沒套用的提示，可以刪掉。

### F2.5 DEBUG

- `tagspeaker now <名字>`：錄音中等於按「正在說話」的名字。
- `tagspeaker line <第幾行> <名字|->`：錄音中標記即時逐字稿的第 N 行（從 0 開始），`-` 是清除標記。
- `tagspeaker add <會議 id> <開始> <結束> <名字>`：直接加一個 line 標記，測套用規則用；`tagspeaker delete <標記 id>`。
- `tagspeaker only <會議 id> <標記 id> [<錯誤輸出.json>]`：等於按沒套用的標記的「只改這句」（F2.12）。加了第 3 個參數、而且是 `-debugQuietPrompts YES` 時：先記下呼叫前的 `model.errorMessage`，照常同步呼叫真正的 `reassignTaggedSegments`（同一筆交易、同樣的 `perform`），返回後立刻把這次新出現的錯誤寫進輸出檔，再把 `errorMessage` 還原成呼叫前的值，主視窗的「出了一點問題」對話框（綁在上游 `MainWindow` 的 `errorMessage`）就不會跳出來。只有這一條指令、只有給了輸出檔的那一次這樣做，不清別的錯誤；正式版沒有這條路。約 1 秒後在同一個檔補上 `errorMessageAfter`（那時的 `errorMessage`）、`sheetVisible`（有沒有視窗掛著 sheet 或對話框）、`mainWindowVisible`，給 `f2-atomic-check.py` 確認畫面上沒有對話框。
- `addparticipant <會議 id> <名字>`：等於在 ＋ 按「加入」。
- `tagui add`、`tagui name <第幾行>`：等於按 ＋、一行選單裡的「其他名字…」，打開輸入名字的彈出視窗；接著用 `typefield 名字 <名字>`、`submitfield 名字` 送出（走表單的送出路徑）。這台電腦沒有輔助使用權限時用這個代替 AX。
- `applytags <會議 id>`：等於重新轉錄存檔後那幾步（`tag` 的名字先回到預設，再套用標記、學聲紋，然後聲紋比對）。
- `speakertags <會議 id> <輸出.json>`：每個標記和它對上的說話者、重疊比例、逐字稿上的位置、是不是沒套用；說話者的名字、來源、連到的人。
- `state` 的 `recorder.liveTags`：即時逐字稿每一行的名字（沒有是空字串）。
- `windowshot <輸出.png> [main|popover]`：app 自己把主視窗（或彈出視窗）畫成圖片（`cacheDisplay`），不需要螢幕錄製權限；畫的是視窗裡真正的元件，選單也是畫面上的樣子（`snapshot` 畫不出 ScrollView 和選單）。
- `-debugQuietPrompts YES` 也不發通知：測試版跟使用者的拾音是同一個 bundle ID，通知權限還沒決定時轉錄完會跳出系統的詢問。

### F2.6 驗證

- 比對規則：`SpeakerTagging` 用小程式單獨測（同名、不同名、不明確、沒人說話、同名兩位）。資料庫：測試用的 `SHIYIN_HOME` 建一場有說話者的會議（直接寫段落），`tagspeaker add`＋`applytags` 跑一遍，加上手動改過名字的說話者不覆蓋、聲紋有存、`tag` 的名字在重新套用時會重算。
- 「只改這句」的交易（DF8）：`python3 scripts/fork/f2-atomic-check.py <SHIYIN_HOME> <shiyinctl> --out <資料夾>`（DEBUG 版先用那個 home 開著）：SQLite trigger 只擋「改名成丙」，按「只改這句」後說話者、句子、復原快照要跟按之前完全相同，而且錯誤要是預期的 SQLite 19（`tagspeaker only` 的錯誤輸出檔），`state` 的 `errorMessage` 是空的、沒有視窗掛著對話框（不在使用者畫面上跳出「出了一點問題」）；拿掉 trigger 再按一次、再復原，輸出可以跟別的版本逐位元組比。
- 端到端：多人真人錄音用模擬錄音（`record-sim`），在某人單獨講話時用 `tagspeaker now`、`tagspeaker line` 標記 → 停止 → 轉錄完那些說話者改成標的名字；重新轉錄後名字還在。
- 畫面：在真的畫面上用 AX 按過「正在說話」的名字、＋ 的輸入框和「加入」、一行的選單（名單、其他名字…的「標記」、清除標記）、錄完的提示「查看」、逐字稿的「套用到…」「刪除標記」。英文介面看過。

## F3. 錄音中靜音麥克風（F3，DF3；5.5.1 退場，DF18）

- 4.7.x～5.1.2 的做法（`Fork/Mute/`、`RecordingWriter.setMuted`、`ForkMute.hotKeyID`、`muteHotKey`、DEBUG `micmute`、`f3-mute-check.py`）在 5.5.1 整個拿掉，改用上游的暫停麥克風（上游 design §90、R116）；舊的設計見 git 歷史（`5271543`）。
- 留下來的 fork 行為只有 §F15.2（暫停時即時轉錄的混音只用電腦聲音）和 §F15.1 的設定搬移。

## F4. 紀錄條列頁的閱讀與複製（F4，DF4）

只改紀錄分頁的條列模式（`NotesPage` 的 `ReadingColumn` 那一支）和播放條的議題帶；心智圖模式、編輯器（`NotesEditor`）、匯出、資料、提示詞、標準答案都不變。只做 Mac，`windows/` 不動。

### F4.1 分段複製（F4.1）

- `NotesSectionScope`：`summary`、`decisions`、`actionItems`、`openQuestions`、`custom(Int)`、`topic(Int)`（`notes.topics` 的位置）。
- `NotesExporter.plainSection(_ scope:, notes:, language:) -> String`：跟 `plain` 同一套固定文字（`ExportText`，會議語言）。
  - 一般段落：第一行段落名稱（`x.section(id)`，自訂段落用它的 title），之後每條 `- 內容（時間）`（`x.paren`）。
  - 待辦：第一行「待辦」，每條 `- 負責人：事項（期限 2026-11-11）（59:37）`；沒有負責人寫 `x.unassigned`，沒有期限就省略期限那段。英文是 `- Owner: task (Due 2026-11-11) (59:37)`。
  - 議題：第一行 `[開始] 標題`（同 Markdown 匯出的 `### [start] title`），之後每條重點。
  - 段落是空的時候回傳空字串（畫面上空段落本來就不顯示）。
- `AppModel.copyNotesSection(_ scope:)`：從 `exportBundle()` 的 notes 和會議語言產生，放進剪貼簿（純文字），提示「已複製「段落名稱」」。不經過畫面的文字。
- 按鈕：段落標題列右邊的 `doc.on.doc` 圖示按鈕（`.borderless`，滑鼠提示「複製這一段（純文字）」／「複製這個議題（純文字）」），滑鼠移到段落上才顯示（`.opacity`，不改排版；鍵盤、輔助使用照樣找得到）。按鈕不跟著文字大小（R59.2）。
- 跟 D132 不衝突：右上角是整份複製（同一件事一個入口），這裡是「只複製這一段」，是不同的動作。

### F4.2 議題帶依重點時間切段（F4.11）

- 新函式 `MindMap.topicSegments(notes:duration:untitled:minSeconds: = 60) -> [TopicRange]`，`topicRanges` 和它的標準答案（`util/topic-ranges.json`）不動：Windows 也比這份標準答案，fork 只改 Mac。`TopicRange.branch` 同心智圖（`shownTopics` 的第幾個），顏色一樣。
- 規則：
  1. 每個議題的時間點：`start` 加上每條重點的 `time`（`TimeFormat.seconds`）；讀不到的、≥ 會議長度的丟掉。一個時間點都沒有的議題不畫。
  2. 全部時間點依時間排序（同一秒照 branch），每個時間點開始一段、屬於它的議題；同一個議題相鄰的合成一段。
  3. 每段到下一段的開始，最後一段到會議長度。
  4. 拿掉長度 ≤ 0 的段（同一秒有好幾個議題時，前面的議題只會切出零長度的段），再合併因此相鄰的同議題段。零長度段不算「另一段」，也不受保護。
     **開始段**：這時候（區間確定、零長度段拿掉之後）實際包含那個議題自己 `start` 的段，用半開區間判斷（`段的開始 ≤ start < 段的結束`，同播放條判斷目前議題）。只看區間，不看「收過 start 這個時間點」：`start` 跟後面的議題同一秒時，那一秒歸後面的議題，前面那段（例如提早的重點切出的段）並不包含 `start`，不是開始段。每次合併後重新判斷。
  5. 短於 `minSeconds`、不是開始段、而且那個議題還有別的段：併進前一段（是第一段就併進後一段，開始時間取它的），再合併相鄰同議題的段，重複到沒有為止。開始段再短也保留（議題列的開始時間在議題帶上一定找得到，預覽 report-v2 的承諾）；議題的唯一一段也不會被併掉。早於 `start` 的重點切出的段不是開始段，照 60 秒的規則處理。
- 從重點的時間點開始算，不往前多算；早於議題 `start` 的重點照算（會在前面多一段）；議題內重點的順序不影響（全部重新排序）。
- 重點時間都在自己議題的區間內（`start` 到下一個議題的 `start`）時，結果跟 `topicRanges` 一樣。
- `MindMap.topicBranches(_ notes:) -> [Int: Int]`：`notes.topics` 的位置 → branch（沒畫出來的議題沒有）。條列頁的議題色條、膠囊、目前議題都用它對到同一支。

### F4.3 播放條、目前議題（F4.9、F4.10）

- `PlayerBar` 的議題帶改用 `topicSegments`。`TopicBand` 照上游原樣（一段一個按鈕，點了 `onSeek(start)`）；PlayerBar 傳的 `onSeek` 是 fork 的 `ForkTopics.seeker`：先播放，再用開始時間找是哪一支、照下面「點議題帶」處理（§F0.7 第八次整併；之前是 `TopicBand` 多一個 `onTopic(branch)`）。
- 切段的結果快取在 `AppModel.topicSegments(notes:duration:)`（`@ObservationIgnored`，會議紀錄或長度變了才重算；比對用 `==`，同一份紀錄是同一塊記憶體，比對很快）。`PlayerBar`、紀錄頁都用它，`PlayerBar` 每 0.1 秒重畫時只查目前的 branch，不重新切段。
- 目前議題：`PlayerBar` 本來就每 0.1 秒隨播放時間重畫；在這裡查目前的 branch，`.onChange` 到 `model.currentTopicBranch`（`@Observable` 的 `Int?`，值變了才設）。紀錄頁只讀 `currentTopicBranch`，播放中不會每個 tick 重算整頁（§3.5.1 的效能原則）。暫停時也標出（標示寫「目前播放位置」）。換會議時設回 nil。
- 點議題帶：`model.tab == .summary` 而且是條列模式（`notesView` 是 `list`）時才發送`model.topicScrollRequest = TopicScrollRequest(branch:, id: UUID())`（每次點都不同，同一段連點也會捲）；`NotesPage` 用 `ScrollViewReader` 在 `onChange` 時展開那個議題、`scrollTo("topic-<位置>", anchor: .top)`。其他分頁照舊只播放。

### F4.4 條列頁（F4.2～F4.8）

- 順序：摘要 → 決議 → 待辦 → 未決問題 → 自訂段落 → 議題 → 「由 X 整理．範本」。
- `ForkNotesSection(title:count:accent:copy:)`（上游 `NotesSection` 的 fork 版，§F0.2）：標題（18 pt）、條數（`.secondary`，callout）、複製按鈕；`accent` 不是 nil 時左邊一條 3 pt 的色條（`Rectangle` 在 `overlay(alignment: .leading)`，內容往右縮 14 pt）。
  - 顏色（`Color` 的動態色，§9）：摘要 `slate` 淺 `#6B7A8F`／深 `#8E9CB0`（低飽和，跟待辦的藍、心智圖的 6 色分得開，對比 4.37:1／5.81:1）；決議 `celadon`；待辦 `MindMap.palette[1]`（藍 `#3E6FA8`／`#6E9BD6`）；未決問題 `signal`。議題段落本身不加段落級色條（每個議題已經有自己的色條，再加會變成兩條並排）。
- `ItemList` 加 `symbol`（`•`、決議 `✓`、未決問題 `?`）、`symbolColor`。每一條是 `NoteRow`：`HStack(alignment: .firstTextBaseline)`：符號、文字（`.textSelection(.enabled)`、`maxWidth: .infinity, alignment: .leading`）、`ReviewMarker`、`TimeButton(style: .subdued)`。`NoteRow` 用 `.onHover` 記自己是不是被指著，傳給 `TimeButton`：平常 `.tertiary`、指著時 `celadon`。文字填滿中間，時間點就在行尾對齊成一欄。不加 `fixedSize`（CLAUDE.md），文字在 ScrollView 裡照舊換行。
- `TimeButton` 加 `subdued: Bool`、`highlighted: Bool`（預設 false、行為不變，逐字稿、心智圖、提問不受影響）。
- 待辦表 `ActionItemsTable`：`Grid` 四欄：負責人、期限、事項、時間點（含「？」）；三個文字欄都 `.textSelection(.enabled)`；負責人粗體，沒有時琥珀色「未指定」；期限等寬數字、沒有時「—」；就地回答的卡片照舊在那一列下面跨四欄。
- 議題（`TopicBlock`）：左邊 3 pt 色條（`MindMap.color(branch, dark:)`）。
  - 第一行：展開箭頭、開始時間（`TimeButton`）、標題（16 pt，太長時換行，不截斷）、「N 條」、「？N」（這個議題各重點的待確認加總，`ReviewMarker` 同樣式，點了展開那一條的題目）、複製按鈕。
  - 有好幾段或是目前議題時多一行（縮排對齊標題）：「N 段：」和每段的開始時間（`TimeButton`），用會自動換行的 `ForkFlowLayout`（上游 5.5 也有 `FlowLayout`，fork 的改名）排，段很多、字很大、視窗很窄時往下換行，不擠壓也不超出；目前議題時接著寫「目前播放位置」。
  - 展開／收合只由兩個按鈕觸發：展開箭頭、標題加條數（`.plain` 的 `Button`）。時間、「？」、複製按鈕是旁邊獨立的按鈕，父層沒有點擊手勢，點它們不會收合。
  - 展開時下面是重點的 `ItemList`（就地回答照舊）。目前議題的底色是那一支顏色的 8%。
- 收合狀態：`AppModel.notesCollapsedTopics: Set<Int>?`（nil＝用預設：議題 > 5 個全部收合，否則全部展開）。換會議（`selection` 的 `didSet`）設回 nil；切到逐字稿、提問分頁再回來不會丟。段落標題列右邊「全部展開」「全部收合」。有就地回答展開在某個議題的重點下時，那個議題強制展開（不然卡片被藏起來）。
- 議題膠囊（議題 > 5 個）：編輯列下面一列 `ScrollView(.horizontal)`，每個議題一個膠囊（色點、標題、有好幾段時「×N」），目前議題外框青瓷綠；點了展開並捲到那個議題。
- 文字大小（R59）：條目、時間點、議題標題跟著放大；複製按鈕、膠囊、「全部展開」不跟著（同編輯列）。
- 5.5.1（F15.7）：上游 R127 把條列改成卡片、時間點靠右的灰色欄（`TimeColumn`）、正在播放的那一條有淡底（`PlayingRowBackground`）；fork 保留 F4 的排版，只帶入：
  - `NoteRow` 照上游 R127.3：點這條的時間點播放時（`model.player.anchor == ref.anchor`）整列淡底、時間點變強調色，直到點了別的時間點、在播放條上換位置或換會議；時間點的播放用上游帶 `anchor` 的版本。
  - R127.4、R128.6「青瓷綠只給狀態」：時間點平常 `.tertiary`、滑過 `.secondary`（原本滑過是青瓷綠，F4.2 改寫），正在播放的才是青瓷綠；決議的色條、✓ 照舊（是段落的識別色，不是按鈕）；「加到提醒事項」照上游改灰色。
  - 上游元件改了的地方（`TimeButton`、`NotesSection`、`ActionItemsTable`、`TopicBand`、`AutoSpeakerName`）逐一比對 fork 的複本，功能性的改動（新參數、選單改成自己畫的、就地編輯）帶進複本，樣式依上面的取捨。

### F4.5 DEBUG

- `topicsegments <輸入.json> <輸出.json>`：輸入 `{"duration": 秒數, "cases": [{"name", "notes": MeetingNotes 的 JSON}]}`，每個 case 輸出 `segments`（branch、start、end）和 `ranges`（現在的 `topicRanges`），給驗證腳本比對。
- `copysection <會議 id> <scope> <輸出.txt>`：`plainSection` 的結果寫到檔案（不碰剪貼簿）。scope：`summary`、`decisions`、`actionItems`、`openQuestions`、`custom:N`、`topic:N`。
- `state` 加 `currentTopicBranch`、`notesTopicsCollapsed`（目前收合的議題位置）。
- `topicscroll <branch>`：等於在紀錄分頁點議題帶的那一支。

### F4.6 驗證

- `scripts/dev/f4-check.py`：產生 `topicsegments` 的輸入（無重回的會議＝舊規則、模擬重回、短於 60 秒的片段、議題內時間亂序、讀不到的時間、早於議題開始的重點、空議題），跑 DEBUG 的 `topicsegments`，比對預期；再對示範會議（中、英、日）跑 `copysection` 比對預期文字。
- 畫面：`windowshot` 看議題 ≤ 5 個（展開）、> 5 個（收合、膠囊）、深色、文字大小 150%、播放中目前議題、`topicscroll` 後捲到的位置。真的畫面上的滑過變色、點按、複製後貼上待使用者。

## F7. 品牌集中在建置時替換（F7，DF7）

原始碼照上游寫「拾音」「Shiyin」，建置時把建好的 app 換成 fork 的名稱。合併上游時品牌不再造成衝突（PLAN-fork-5.0 §4；4.7.6 以前約 20 處衝突來自品牌）。

### F7.1 設定（`fork/brand.json`）

- `names`：每個介面語言的名稱對照。zh-Hant「拾音→會議助手」、zh-Hans「拾音→会议助手」、en「Shiyin→Meeting Assistant」（en 的值偶爾夾中文，也換「拾音」）。之後才有的語言（日、韓介面）用 en 那一份。
- `bundleName` = MA、`displayName`（各語言）、`aboutName` = MA — Meeting Assistant、`shortName` = MA（錄音島上用的簡稱，F7.7）。
- `phrases`：整句的特例（`from`、`to`、`required`），先換、不再被名稱對照影響：「「拾音」選單」→「「MA」選單」（應用程式選單叫 MA，F1.1）、`/Applications/Shiyin.app` → 加引號的 `Meeting Assistant.app`、第三方授權的開場白；Credits 的贊助說明（上游的「覺得拾音好用的話，可以請我喝杯咖啡」）換成空字串、整段拿掉（F13.1，§F13.1）。`required` 依資源指定哪些整句一定要命中（相對 `Contents/Resources` 的檔案，`guide:` 開頭是安裝說明）：換完的資源裡看不到 `to` 就失敗。上游改了句子（連一個標點）時，整句對不到，一般的名稱替換會把句子換成「Enjoying Meeting Assistant?」、署名消失，殘留檢查看不出來，所以要靠 `required`（2026-11-18 審查 P2-2）。檢查的是輸出有沒有 `to`，對換過的產物重跑結果不變。
- `keep`：不換的片段（正規表示式，F7.2）。`Shiyin(?=[A-Z])` 是 `ShiyinIssuesURL` 這類鍵名、識別；`拾音 Shiyin(?= \(MIT\)|: LICENSE)` 是上游 MIT 聲明的那一項和標題（F13.2）。
- `upstreamLicense`、`creditsForbidden`、`licenseIntro`、`licenseList`、`releaseNotes`：F13 用的設定（§F13）。

### F7.2 建置時替換（`scripts/fork/brand.py apply <app>`）

`build-app.sh` 在組好 app、簽章之前呼叫（`--debug` 同一條路），只改 `$APP` 裡的檔案，repo 不變：

- 各 `.lproj` 的 `Localizable.strings`、`.stringsdict`（xcstringstool 編出來的 XML plist）：只換值、鍵不動。繁中是翻譯表的來源語言，編出來的繁中檔也有全部的鍵（值等於鍵），所以換值就夠，不用另外寫明確的繁中值。
- `InfoPlist.strings`：鍵也換（鍵是 Info.plist 的英文值，例如 `Shiyin Meeting`）；`CFBundleName`、`CFBundleDisplayName` 直接設成 `brand.json` 的值。
- `Info.plist`：`CFBundleName` = MA、`CFBundleDisplayName` = Meeting Assistant；`infoPlistBrandKeys`（檔案類型名稱、權限說明）換名稱；識別（執行檔、bundle id、URL scheme、UTType）不動。另外寫入 `MABrand`（名稱對照、`aboutName`），給 §F7.3 的接點讀。
- `Credits.html`、`ThirdPartyLicenses.txt`：用 `phrases` 換開場白、拿掉贊助說明（拿掉後留下的空 `<p>` 一起刪），再插入上游的 MIT 聲明（§F13.2）。`build-app.sh` 產生 Credits 的程式照上游原樣。
- 每一條換過的字串比對格式碼（`%@`、`%lld`、`%1$@`…）的種類和數量，不同就失敗（名稱裡不會有格式碼，這是防 `brand.json` 寫錯）。
- `make-dmg.sh`：`brand.py guides` 把兩份安裝說明換好放到暫存資料夾再轉 PDF；DMG 裡的第三方授權改拿 app 裡換過的那份。
- 驗證基準：`brand.py compare <上一版.app> <新.app>` 逐鍵比對各 `.lproj`、Info.plist（版本號除外）、Credits、第三方授權；舊版的鍵是 fork 寫死的「會議助手」時，先還原成上游的鍵再找。

### F7.3 不經過翻譯表的接點（`Sources/Shiyin/Fork/Brand.swift`）

`Brand` 讀 Info.plist 的 `MABrand`；沒有（`swift build` 直接跑、上游原樣）時回傳上游名稱。上游檔裡的接點各 1 行，標 `// MA-FORK(F7)`：

- 「關於 MA」：`BrandAboutCommand` 取代系統的 `.appInfo`；5.0.1 時 `AppCommands` 直接放 `BrandAboutCommand()   // MA-FORK(F7)`，F10 起改由 F0 的共用入口 `ForkAppMenuCommands(model: model)   // MA-FORK(F0)` 放（§F10.6，同一行換掉、不多一行），`orderFrontStandardAboutPanel(options: [.applicationName: Brand.aboutName])`（F1.3）。
- 更新說明選段落（`ReleaseNotes.items`）：`Brand.names("拾音")`、`Brand.names("Shiyin")` 認得 fork（會議助手、Meeting Assistant）和上游開頭的段落。
- 上游 5.0 的提醒事項（5.0.1 接上，F7.5）：`Reminders.listTitle` 包成 `Brand.name(MeetingLanguage.ui(zh: "拾音", en: "Shiyin"))`；`EventKitReminders.list()` 找已存在的列表時把 `["拾音", "Shiyin"].contains($0.title)` 換成 `Brand.isListTitle($0.title)`（會議助手、Meeting Assistant、拾音、Shiyin 都認得，舊列表沿用）。
- MCP 給 AI 工具的英文訊息、`serverInfo`：不換（F7.3），列白名單。
- 錄音島的「打開拾音」按鈕（F7.7，5.0.1）：`IslandView` 的按鈕標題包成 `Brand.short(String(localized: "打開拾音"))`。同一個鍵「打開拾音」選單列也在用（要照舊寫「打開會議助手」），翻譯表的整句特例（`phrases`）是以資源為單位、分不出是哪個畫面在用，所以不用 `phrases`，改在執行時換：`Brand.short` 把查表後的字串裡的完整品牌名（`names` 的值：會議助手、会议助手、Meeting Assistant）換成 `MABrand.shortName`（brand.json 的 `shortName`，`brand.py apply` 寫進 Info.plist），跟中文相鄰時前後補一個空白（「打開 MA」「打开 MA」，英文「Open MA」）。沒有 `MABrand`（上游原樣）時原樣回傳。上游檔只多 1 行接點。

### F7.4 檢查（`brand.py check <app>`、`check-sources`）

- 建好的 app：各 `.lproj` 的值、`InfoPlist.strings` 的值、Credits、第三方授權的開頭、Info.plist（識別除外）扣掉 `keep` 後還有「拾音」「Shiyin」（簡體也是這兩個字）就 exit 1。`Info.plist` 沒有 `MABrand` 也算失敗。`apply` 最後一定跑一次，所以建置會失敗。
- 原始碼（`Sources/**/*.swift`）：`brand.py` 把 Swift 切成字串常值（認得 `//`、`/* */` 註解，一般、多行 `"""`、raw `#"…"#` 字串，字串插值裡的程式另外算），每個字串找**包住它的最內層呼叫**（`(` 前面的名稱；`[ ]`、`{ }` 也算一層）和它在第幾個參數。品牌字只在下面能證明會查表的寫法放過，其他一律算違規（附近有別的 `Text(` 不算數，審查 P2-1；呼叫名稱對、參數卻是 String 運算式也不算數，複審 P2-3）：
  - 支援（放過）：`Text`、`Button`、`Toggle`、`Label`、`Section`、`Window`、`Menu`、`Link`、`LabeledContent`、`Picker`、`TextField`、`GroupBox`、`LocalizedStringKey`、`LocalizedStringResource`、`.help`、`.alert`、`.navigationTitle`、`.confirmationDialog`、`.accessibilityLabel` 的**第一個、沒有標籤**的參數，或 `String(localized:` 的參數；而且整個參數（註解當成空白）只能是「一個字串常值」或「條件 ? 常值 : 常值」（條件裡沒有字串、沒有 `?`）。字串可以有插值（插值裡的字串另外判斷）；參數後面接修飾元（`Text("…").font(…)`）、後面還有別的參數（`Button("…", role:)`）都可以。
  - 報錯，因為不會查表：三元運算一邊是變數、`"…".uppercased()` 這類字串方法、`as String`、`+` 串接（中間夾註解也一樣）、`??`、`verbatim:`、`String(format:`、`ui(zh:`／`text(zh:`、陣列字典裡的字串、`// l10n-skip` 的行、不在任何呼叫裡的字串。
  - 報錯，但其實會查表（保守，用白名單或改寫）：參數型別是 `LocalizedStringKey` 的自訂 View（例如 `CustomLookup("…")`；確認參數型別後可以把名稱加進 `LOOKUP_CALLS`，不要只看名字像就加）、多一層括號 `Text(("…"))`、`LocalizedStringKey(stringLiteral:)`、`String(localized: "鍵", defaultValue: "…")` 的 `defaultValue`（編譯器抽的是鍵的位置）、條件裡有 `?`（`x?.y ? "a" : "b"`）。
  - 白名單 `fork/brand-allow.txt`：`<路徑> | <字串常值的全文>`，太長時寫開頭加「…」；比對的是那一個字串，不是整行。用不到的條目也報錯，原始碼改了要一起刪。
- 怎麼確定掃描器沒有放過不查表的字串：Swift 編譯器的 `-emit-localized-strings` 會寫出每個檔真正進翻譯表的字串和**位置**（行、欄，欄是 UTF-8 位元組）。`brand.py crosscheck <stringsdata 資料夾>` 逐個核對：掃描器放行的品牌字串，編譯器在同一個位置一定要抽得到，否則失敗；例外只有屬性包裝的初值（`@State private var x = "…"`）：Swift 6.4（本機 6.4.2）把它記在屬性包裝 `@` 的那一欄，Swift 6.3（CI 的 6.3.3）記在字串那一欄（照一般的精確比對就對得上）；記在 `@` 那一欄時，同一行、那一欄正好是這一行的 `@`、而且 `@` 和字串之間是同一個宣告（`var … =`）時才算抽到，不放寬成整檔有同一個鍵就算（REV-UP55 P3-1）；編譯器抽到、掃描器報錯的列成「保守」。產生 stringsdata：`swift build -c debug --arch arm64 --disable-keychain --scratch-path <別的資料夾> --target Shiyin -Xswiftc -emit-localized-strings -Xswiftc -emit-localized-strings-path -Xswiftc <資料夾>`（2026-11-18 對整個 repo：品牌字串 105 個、放行 83 個，不一致 0、保守 0）。`brand-test.py` 也對一個小的 probe 檔跑同樣的核對。
- 為什麼建置時用掃描器、不直接用編譯器的 stringsdata（DF7）：stringsdata 要在編譯時加旗標，等於改上游 `build-app.sh` 的 `swift build` 那一行（加旗標也會讓整個模組重編），或每次建置另外多編一次整個 Shiyin 模組（約 50 秒）；`check-sources` 也就不能在沒有編譯的情況下快速跑。掃描器只放行兩種能證明的寫法，其他保守報錯，誤報可以用白名單處理，不會默默漏掉；它的正確性改由 `crosscheck`（合併上游後、改掃描器時）和測試裡的編譯器核對來保證。
- 上游新增不查表的品牌字時，建置失敗，看那一處是要加接點、還是列白名單。

### F7.5 驗證

- `brand.py compare` 4.7.6 正式版（GitHub Release 的 DMG）和新建置：2562 條相同；差異 4 條（Claude Desktop 設定檔格式錯誤的繁中訊息，4.7.6 在執行時才換前綴、顯示一樣；本機 Xcode 27.2 的 xcstringstool 多編出 3 條值等於鍵的英文條目，跟品牌無關）。
- 安裝說明換完跟 4.7.6 的兩份 HTML 逐字相同。
- `scripts/fork/brand-test.py`（`python3 scripts/fork/brand-test.py -v`，暫存資料夾、不碰 repo 和使用者的 app）：審查的 ReviewBrandProbe（前一行有 `Text(`、下一行不查表）要報；真正跨行的查表（三元運算分兩行、`.help`、插值、`String(` 換行才寫 `localized:`）要放過；`+` 串接、`verbatim:`、`??`、陣列、`ui(zh:`、`String(format:`、插值裡的 `ui`、raw、多行、`l10n-skip` 要報；複審的四種 String 運算式（三元一邊是變數、`.uppercased()`、註解隔開的 `+`、`as String`）要報；§F7.4 的支援寫法要放過、保守報錯的寫法要報；小 probe 檔用編譯器核對（掃描器放行的都要在編譯器的位置裡）；白名單只放過那一個字串、用不到的條目要報；Credits 中英贊助句、授權開場白、安裝說明的選單名和 `xattr` 指令漂移都要失敗；正常的 apply、guides 重跑結果不變；漏換、格式碼不同、必要的檔案不見要失敗。
- `scripts/fork/brand-hooks-test/main.swift`：`swiftc -swift-version 5 -o <輸出> scripts/fork/brand-hooks-test/main.swift Sources/Shiyin/Fork/Brand.swift` 跑過接點（沒有 MABrand 時不變、舊名列表沿用、都沒有時新建「會議助手」、更新說明選段落）。
- DEBUG 版 `shiyinctl windowshot` 拍繁中、英文、簡體（4.7.6 沒有簡體翻譯，系統退回英文，跟 4.7.6 一樣）的主畫面、錄音畫面，`snapshot … guide` 拍使用說明；`state` 的主視窗標題是「會議助手」／Meeting Assistant。

## F10. 定期備份資料庫（F10，DF9）

需求在 requirements F10。程式在 `Sources/Shiyin/Fork/Backup/`：`DatabaseBackup.swift`（`ForkBackup`：排程、備份、清理、狀態）、`BackupViews.swift`（「MA」選單的兩項、設定的一段）、`BackupDebug.swift`（`mabackup`）。

### F10.1 備份方式：sqlite3_backup（來源用 GRDB 的讀取交易）

- `ForkBackup.write`（背景）：來源照 GRDB 7 `DatabaseReader.backup` 的做法，在 `pool.read { db in … }` 的讀取交易裡，用 `db.sqliteConnection` 跑 `sqlite3_backup_init／step(-1)／finish`，一次複製全部頁面，拿到的是開始那一刻的快照；WAL 模式下讀不擋寫，錄音、轉錄照常寫入。**目的地不交給 GRDB 用路徑開**（GRDB 沒有 `SQLITE_OPEN_NOFOLLOW`，SQLite 會跟著符號連結把連結指到的檔覆寫掉，REVIEW-F10b P2-3），改用下面 §F10.1a 的步驟自己開。
- 不採用 `VACUUM INTO`：它不能在交易裡跑，GRDB 的 `read` 一律包交易，要另外開一條不經 GRDB 交易的連線才行；它會重排整個檔案（多花 CPU、暫存空間），一致性的保證跟 backup 一樣，沒有多的好處。
- 不採用直接複製檔案（上游 N3 的做法）：N3 先 `checkpoint(.truncate)` 再複製，那時 app 還沒開始用資料庫；開著時複製可能拿到寫到一半的 WAL。
- 寫完的備份是不帶 `-wal`、`-shm` 的單一檔（rollback 模式），驗證 `integrity_check` 剛好是 `ok` 才改成正式檔名；還原時直接複製一個檔就好。步驟見 §F10.1a。
- 正式檔名已經有任何東西（同一秒內做了兩次、或使用者放的連結）時算失敗，不覆蓋。

### F10.1a 寫入目的地的安全規則（REVIEW-F10b P2-3）

清理的保護（§F10.3：不刪連結、資料夾）跟寫入目的地的保護分開：不刪的東西也一定不能寫進去。依序：

1. `backups/daily` 用 `lstat` 確認是真的資料夾（不是連結），再 `open(O_DIRECTORY | O_NOFOLLOW)` 拿到資料夾的 fd，之後的建立、刪除、改名都用這個 fd 的 `openat`／`unlinkat`／`renameatx_np`。
2. 先刪掉這次檔名（`ma-daily-<時間>.partial` 和 `-wal`、`-shm`、`-journal`）上以前留下的一般檔（§F10.3 的殘檔規則）；刪完四個名字只要還有任何東西（連結、斷掉的連結、資料夾、其他類型）就**失敗**：原物件不刪、不寫，log 和 `maBackupLastError` 記「暫存檔的位置已經有別的東西」。
3. `openat(dirfd, <partial>, O_RDWR | O_CREAT | O_EXCL | O_NOFOLLOW, 0600)` 新建這次的暫存檔：名字已經有東西（含連結）就失敗，不會跟著連結；`fstat` 記下 dev／inode，這個 fd 開到最後。
4. SQLite 用 `sqlite3_open_v2(<partial>, SQLITE_OPEN_READWRITE | SQLITE_OPEN_NOFOLLOW)` 開（沒有 `CREATE`：檔一定要是剛剛建的那個），開完 `lstat` 這個路徑，要是一般檔而且 dev／inode 跟第 3 步相同，不然失敗（處理「建好到開啟之間被換掉」）。
5. 目的地連線先 `PRAGMA journal_mode=OFF`：寫入時不建 `-journal`；備份頁面直接寫進檔案，不會建 `-wal`、`-shm`。複製完馬上關掉連線（不再下任何指令：檔頭這時是來源的 WAL 標記，再用會讓 SQLite 開 WAL 旁檔）。
6. 用第 3 步的 fd 把檔頭第 18、19 位元組（file format write／read version）從 2（WAL）改成 1（rollback journal），`fsync`：效果跟 `journal_mode=DELETE` 一樣，但不用經過 SQLite 開 WAL。
7. 驗證：確認三個旁檔的名字都沒有東西後，`sqlite3_open_v2(<partial>, SQLITE_OPEN_READONLY | SQLITE_OPEN_NOFOLLOW)`，`PRAGMA integrity_check` 要剛好是 `ok`、`PRAGMA journal_mode` 要是 `delete`；關掉後再核對一次 inode。唯讀、rollback 模式不會建旁檔。
8. 改名：`renameatx_np(dirfd, <partial>, dirfd, <正式檔名>, RENAME_EXCL)`：正式檔名有任何東西（含斷掉的連結）就失敗，不覆蓋；改名前核對 `<partial>` 還是同一個一般檔。
8a. 改名成功後把 `daily` 寫進磁碟（BK2a）：對第 1 步的 `dirfd` 先做 `fcntl(F_FULLFSYNC)`；這個檔案系統不支援（回錯誤）時退回 `fsync(dirfd)`。
   - 為什麼用 `F_FULLFSYNC`：macOS 的 `fsync` 只把資料交給硬碟，不要求硬碟清掉自己的寫入快取，硬碟快取裡的東西斷電時還是會掉；`F_FULLFSYNC` 會要求硬碟清快取。APFS 上對資料夾的 fd 可以用（本機量約 5～10 ms，每天一次）。儲存裝置照實清掉快取時，第 6 步已經 `fsync` 交給硬碟的檔案內容也一起寫進去。
   - 退回 `fsync` 是為了不支援 `F_FULLFSYNC` 的檔案系統（例如部分網路磁碟、外接的非 APFS 格式）：照樣把改名交給硬碟，只是不保證硬碟快取。log 記一行 notice。照樣算成功，**仍照 7 份的規則清理**（見下面清理那一點）。
   - 兩個都失敗：**不算備份失敗**。備份檔已經用正式檔名完整存在（內容驗證過、改名成功），之後讀得到、還原得了；這時回報失敗會讓設定記下錯誤、開始算 7 天，但資料夾裡明明有這份備份，下一次檢查也會因為它是最新的而不重做，錯誤說明就跟事實不符。所以只在 log 記一行 warning（`backup dir sync failed: …`），照樣當成功，**仍照 7 份的規則清理**。
   - 清理（§F10.3）在這一步之後才刪舊備份。**只有 `F_FULLFSYNC` 成功、而且儲存裝置照實執行同步時**，這個順序才在清理之前建立了新備份的持久化屏障，斷電後不會出現「舊的刪了、新的還沒寫進去」。退回 `fsync` 或兩個都失敗時沒有這個屏障：斷電時儲存裝置可能已經寫進了清理的刪除、卻還沒寫進新備份的改名。
9. 失敗時只刪「還是同一個 inode 的一般檔」的暫存檔；旁檔照 §F10.3 只刪一般檔。成功、失敗都關掉 fd。

**安全前提（能防什麼、不保證什麼）**：
- 能防：開始備份前就已經在 `backups/daily` 裡的東西——這次檔名上的符號連結（含斷掉的）、資料夾、`-wal`／`-shm`／`-journal` 的連結、正式檔名上的連結，以及 `daily` 本身是連結。遇到這些一律不寫、不刪、回報失敗。
- 不保證：跟會議助手同一個使用者權限、正在主動搶時間的程式，在 open、核對、rename 之間的極短空檔改掉資料夾的內容（例如把 `daily` 或暫存檔換掉）。inode 核對、`O_NOFOLLOW`、`RENAME_EXCL` 縮小了這個空檔，但沒有把它變成零；同權限的程式本來就能直接改使用者的資料，這不在這個功能的防護範圍內。
- inode 核對的意義：這次建的暫存檔的 fd 一直開著，同一個檔案系統上 dev＋inode 相同就是同一個檔（開著的檔的 inode 不會被別的檔重用），所以「剛好撞到另一個同 inode 的檔」不是一般會發生的風險；核對真正防的是路徑被換成別的檔或連結。剩下的風險是上一點的主動競態，不是 inode 碰撞。
- 斷電時保證到哪裡：
  - 第 8a 步的 `F_FULLFSYNC` 成功、而且硬碟照實執行清快取時，備份完成（log 記 `backup done`）後斷電，這份備份會用正式檔名、完整的內容留下來。
  - 第 8a 步之前（複製、驗證、改名途中）斷電：剛做的這份可能不見，或還是暫存檔名（下一次成功時當殘檔清掉）；這次還沒清理，不會因為這次少掉舊的備份。
  - 退回 `fsync` 或兩個都失敗時，只保證到改名交給了作業系統（或硬碟）。這時照樣算成功、仍照 7 份的規則清理：斷電後**不保證新備份一定還在，也不保證因為保留規則刪掉的最舊一份還在**（最壞是新的和被刪的都沒有；保留規則沒刪的舊備份不受這次影響）。
  - 不宣稱能防硬碟或檔案系統本身不照規矩清快取。
- 整個過程在背景執行（`Task.detached`），主執行緒只更新狀態。同一時間只有一個備份（`running`）。

### F10.2 排程（`ForkBackup.install`，由 `ForkStartup.install` 呼叫）

- 啟動後 120 秒第一次檢查，之後每 3600 秒（`Timer`，`.common` mode）。`Shiyin --mcp` 在 `main.swift` 就分流、不建 `AppModel`，不會走到這裡；`shiyinctl` 是另一支程式。
- 每次檢查（`check(reason:)`）依序判斷，第一個不符合的就記成這次的結果（`lastCheck`，DEBUG 的 `state` 看得到），不往下做：
  1. 設定 `maBackupEnabled` 關掉 → `disabled`；
  2. 正在備份 → `running`；
  3. 錄音中（`model.recorder.isRecording`，暫停也算）→ `deferredRecording`；下一次檢查（最多 1 小時後）再判斷；
  4. 最新一份的時間（§F10.3）距離現在不到 24 小時 → `notDue`；
  5. 可用空間不夠（§F10.4）→ `lowDisk`；
  6. 開始備份。
- 「立即備份」、`mabackup now` 跳過第 1、4 項（照樣看 2、3、5）。

### F10.3 檔名、上一次成功、清理

- 資料夾 `Paths.backupsDir/daily`（`SHIYIN_HOME/backups/daily/`），第一次備份時建立。檔名用本地時間 `yyyyMMdd-HHmmss`（`en_US_POSIX`、公曆）。
- **上一次成功的時間看資料夾裡最新的那份**（檔名的時間，照名稱排序），不存在設定裡（DF9）。
- **哪些算備份**（`ForkBackup.backups()`，份數、上一次成功、清理、`age` 共用）：`backups/daily/` 這一層（不遞迴）裡同時符合：
  1. `lstat` 的類型是一般檔案（`FileManager.attributesOfItem` 的 `.type == .typeRegular`，不跟著連結走）：資料夾、符號連結、其他類型一律排除；
  2. 檔名完全是 `ma-daily-` + 15 個字（8 位數字、`-`、6 位數字）+ `.sqlite`；
  3. 時間合法：用同一個格式（`en_US_POSIX`、公曆、目前時區）解析得到日期，而且再格式化回去跟原字串相同（擋掉 `20261399-000000` 這種會被寬鬆解析的值）。
- **哪些算暫存殘檔**（`stalePartials()`）：同樣只看一般檔案，檔名完全是 `ma-daily-<合法時間>.partial`，或再加上 `-wal`、`-shm`、`-journal` 之一（SQLite 在暫存檔旁開的檔）。`ma-daily-my.partial-notes.txt`、名稱符合的資料夾都不算。
- 清理分兩步，都只刪上面兩種：
  - `pruneBackups()`：照名稱排序留最新 7 份，其餘的在刪之前再 `lstat` 一次，確定還是一般檔案才 `removeItem`。
  - `removeStalePartials()`：刪暫存殘檔，同樣刪之前再確認類型。
- 什麼時候清：成功路徑在 `running` 還是 true 時（暫存檔已改名、兩個連線都已關掉）依序呼叫 `pruneBackups()`、`removeStalePartials()`：同一個 app 裡不會有別的備份正在寫暫存檔，不用為了清理先放開互斥。app 在背景備份途中結束時留下的暫存檔，下一次成功備份就會清掉。前提跟上游一樣：同一個 `SHIYIN_HOME` 同時只有一個 app 在用。`mabackup prune` 只在沒在備份時才清暫存檔。
- 這次的暫存檔：失敗時只刪 inode 跟這次建的相同的一般檔（§F10.1a 第 9 步）；這次檔名上的連結、資料夾不刪、不寫（第 2 步）。
- `backups/` 本身（migration 前的 `shiyin-*-before-*.sqlite`）、其他名字的檔、子資料夾和裡面的東西、符號連結和它指到的檔都不碰。

### F10.4 磁碟空間

- 資料庫大小 = `shiyin.sqlite` + `shiyin.sqlite-wal` 的大小。可用空間用 `SHIYIN_HOME` 的 `volumeAvailableCapacityForImportantUsageKey`（讀不到時用 `volumeAvailableCapacityKey`）。少於「大小 × 2 + 1 GB」就跳過，log 寫大小和可用空間。
- DEBUG：`mabackup simulate lowdisk` 讓這一項一律判斷成不夠。

### F10.5 失敗、狀態、設定鍵

- 失敗時：`maBackupLastError` 寫原因（錯誤的種類、SQLite 的錯誤碼或 `integrity_check` 的第一行，不含會議內容），`maBackupFailingSince` 沒有值時寫現在的時間；log（`com.weiwei.shiyin`、category `backup`）寫原因、大小。成功時兩個鍵都刪掉。空間不夠也算失敗（原因寫空間）；錄音中延後、還沒到 24 小時、關掉不算。
- 設定顯示的提示：有 `maBackupLastError`，而且（最新一份的時間，沒有時用 `maBackupFailingSince`）距離現在超過 7 天，顯示「上次成功備份是 N 天前：<原因>」（沒成功過時「還沒有成功備份過：<原因>」）。不送通知。
- 設定鍵：`maBackupEnabled`（`bool`，沒有值時當成 true）、`maBackupLastError`（字串）、`maBackupFailingSince`（日期）。都跟著 bundle id 的設定網域；測試版用測試 bundle id，正式網域不動。
- DEBUG：`mabackup simulate fail` 讓下一次備份在寫完暫存檔之後失敗（看得到 `.partial` 被清掉、原因寫進 log 和設定）；`mabackup age <天數>` 把資料夾裡每份備份的檔名時間往前移（只在 DEBUG，改檔名、不改內容），`maBackupFailingSince` 也往前移，用來看 24 小時的判斷和 7 天的提示。

### F10.6 介面與共用入口

- `ForkStartup.install(model)`（`Fork/ForkStartup.swift`，F0）：依序呼叫 `ForkMute.install(model)`、`ForkBackup.install(model)`。AppModel 原本的 `ForkMute.install(self)   // MA-FORK(F3)` 換成 `ForkStartup.install(self)   // MA-FORK(F0)`，位置不變（F3 的安裝照舊在同一個時間點）。以後的 fork 功能要在啟動時安裝，加在這裡、不再加接點。
- `ForkAppMenuCommands(model:)`（同一個檔，F0）：`BrandAboutCommand()`（F7，取代 `.appInfo`）＋ `ForkBackupMenuCommands(model:)`（`CommandGroup(before: .systemServices)`：「立即備份資料庫」、「打開備份資料夾」、分隔線；不用 `before: .appSettings`：上游用 `replacing: .appSettings` 換掉設定那一組，放在它前面的項目實測不會出現）。ShiyinApp 的 `BrandAboutCommand()   // MA-FORK(F7)` 換成 `ForkAppMenuCommands(model: model)   // MA-FORK(F0)`。「MA」選單的順序：關於 MA、檢查更新…、設定⋯、立即備份資料庫、打開備份資料夾、服務…。
- 「立即備份資料庫」：錄音中、正在備份時 `.disabled`。做完設 `model.noticeMessage`（主視窗下方的短暫提示，3 秒）：「資料庫已備份」或「備份失敗：<原因>」。主視窗沒開時看不到這一句，結果在設定的「資料庫備份」也看得到。
- 「打開備份資料夾」：資料夾不存在時先建立，`NSWorkspace.shared.open`。
- 設定「一般」頁（`AdvancedSettings(part: .general)`，在「重新顯示首次使用引導、重建搜尋索引」那段後面）加一行 `ForkBackupSettingsSection()   // MA-FORK(F10)`：`Section("資料庫備份")`：開關「每天自動備份資料庫」（`@AppStorage("maBackupEnabled")`，預設 true）、「上次備份」（時間，或「還沒有備份」）、說明「保留最近 7 份，放在資料夾的 backups/daily。錄音中不備份。」和「打開備份資料夾」按鈕；§F10.5 的提示用紅字。
- 介面文字照 §F0.1 第 7 點：寫中文、照上游寫「拾音」，`l10n.py check` 後用 `apply` 寫英文。

### F10.7 DEBUG（`mabackup`，`BackupDebug.swift`）

- `mabackup now [<輸出.json>]`：等於「立即備份」，等做完；輸出 `ok`、`file`、`reason`（`deferredRecording`、`lowDisk`、`failed`…）。
- `mabackup check [<輸出.json>]`：馬上做一次排程的檢查（不用等 1 小時），等做完，輸出這次的結果。
- `mabackup status <輸出.json>`：`enabled`、`running`、`lastCheck`、`backups`（檔名）、`lastSuccess`、`lastError`、`failingSince`、`warning`（設定會顯示的那一行）、`menuEnabled`（「立即備份」能不能按）、`dirSync`（這個 app 上一次成功備份第 8a 步的結果：`full`、`fsync`、`failed`；還沒備份過是 null）。
- `mabackup prune`：只做清理。
- `mabackup simulate lowdisk|fail|off`、`mabackup age <天數>`：見 §F10.4、§F10.5。
- `mabackup simulate dirsync nofull|fail`：下一次備份的第 8a 步，`nofull` 當成 `F_FULLFSYNC` 不支援（ENOTSUP）、真的做 `fsync`；`fail` 兩個都當成失敗（EIO）、不呼叫。用來看退回和失敗的路徑：備份照樣 `done`、log 有 notice／warning、`status` 的 `dirSync` 是 `fsync`／`failed`。`simulate off` 也清掉這一項。
- `mabackup simulate slow <秒數>`：下一次備份在複製完、驗證前多等這麼久（背景執行緒），用來讓排程的檢查和「立即備份」真的重疊。
- `mabackup schedule off|on`：停掉、重新開始排程的 Timer（自動化測試時，避免啟動後 2 分鐘的那次檢查插進來；`on` 從現在起算 2 分鐘）。
- `mabackup menu <輸出.json>`：倒出「MA」選單每一項的標題、能不能按（沒有輔助使用權限也看得到選單）。
- `state` 的 `backup`：同 `status` 的主要欄位。

### F10.8 驗證

- 用測試 bundle id 的 DEBUG 版複本（`check-lib.sh` 的 `isolate_debug_app`）和暫存的 `SHIYIN_HOME`，`seedfixtures` 放示範會議：`mabackup now` → `sqlite3` 看 `integrity_check`、`meetings`、`segments` 的筆數跟原本相同；錄音中不備份，所以「寫入中」用別的程式對測試資料庫連續寫入（每筆交易成對寫兩列）時同時 `mabackup now`，每份 `integrity_check` ok、成對的列數是偶數（一致的快照）。
- 錄音中 `mabackup now`／`check` 回報 `deferredRecording`、`menu` 的「立即備份資料庫」不能按；停止後 `check` 做了備份。
- 放一個 `backups/shiyin-…-before-….sqlite`，做 8 份（每份之間 `age` 往前移），最舊的被刪、migration 前的還在。
- `simulate lowdisk`、`simulate fail`、`age 8` 看 `status`、log、設定的提示（`preview settings general`、`windowshot`）。
- 還原：照 requirements F10.8 的步驟（測試的 `SHIYIN_HOME`），重開後會議都在。
- 測完 `defaults read` 正式網域前後比對：完全相同。
- 自動化：`scripts/fork/f10-backup-check.py <SHIYIN_HOME> <shiyinctl> --out <資料夾>`（`check.sh` 的 #14）對開著的 DEBUG 版跑，先 `schedule off`，最後 `schedule on`：
  - 清理的反例（REVIEW-F10 P2-1、P2-2、P3-1）：放 7 份舊的一般檔備份，另外放名稱符合的資料夾（裡面有檔）、名稱符合但時間在 2099 年的符號連結和它指到的檔、時間不合法的檔、`ma-daily-notes.txt`、`ma-daily-my.partial-notes.txt`、名稱符合的 `.partial` 資料夾、migration 前的備份，和合法的舊暫存檔（`.partial` 加三個旁檔）。`mabackup now` 一次：一般檔的備份剩 7 份、最舊的被刪，舊暫存檔四個都清掉，其他全部原樣（資料夾裡的檔內容不變、連結還在、指到的檔還在），`lastSuccess` 是剛做的那份（不是 2099 年的連結），新的備份 `integrity_check` ok、會議數相同。
  - 重疊：`simulate slow 6` 後 `now`，第一份還在寫時送 `check`（已 `age` 成到期）和 `now`，兩個都回 `running`；第一份 `done`，資料夾只多一份、沒有殘檔。
  - 錄完後到期的檢查：`age` 成到期、`record-sim` 中 `check` 回 `deferredRecording`，`record stop` 後 `check` 回 `done`、多一份。
  - 寫入目的地（REVIEW-F10b P2-3）：在接下來幾秒會用到的每個時間名稱上放同一種東西，每種各跑一次 `mabackup now`：`.partial` 連結到測試資料夾裡含 sentinel 的 SQLite、斷掉的 `.partial` 連結、`.partial` 資料夾、`-wal`／`-shm`／`-journal` 連結到測試資料夾裡的 sentinel 檔、正式檔名是連結。每次都要回 `failed`（不是 `done`）、連結本身和目標的內容（sha256、sentinel 表）不變、資料夾和裡面的檔還在、正常備份照留。
  - 改名後寫進磁碟（BK2a，§F10.1a 第 8a 步）：一般的 `now` 之後 `status` 的 `dirSync` 是 `full`（APFS）；`simulate dirsync nofull` 後 `now` 回 `done`、`dirSync` 是 `fsync`；`simulate dirsync fail` 後 `now` 照樣回 `done`、`dirSync` 是 `failed`、`lastError` 是空的、多一份 `integrity_check` ok 的備份、沒有殘檔。真的斷電、硬碟快取有沒有清，自動化測不到，只能照 §F10.1a 的說明。
  - 最後份數還是 7，反例的東西都還在。

## F11. 錄音島放在哪個螢幕（F11，DF11）

需求在 requirements F11。程式在 `Sources/Shiyin/Fork/Island/`：`ForkIsland.swift`（選螢幕、記下主視窗的螢幕、設定鍵、DEBUG 的模擬）、`IslandScreenViews.swift`（設定的「錄音島放在」）、`IslandDebug.swift`（`maisland`）。

### F11.1 接點：`ForkIsland.screen()`

- 上游 `RecordingIsland.place(animated:)` 的 `guard let panel, let screen = NSScreen.main ?? NSScreen.screens.first else { return }` 改成 `… let screen = ForkIsland.screen() ?? NSScreen.main ?? NSScreen.screens.first …   // MA-FORK(F11)`。改既有的一行，算 1 行接點（96 → 97）。
- `ForkIsland.screen()` 回傳 nil 時就是上游原樣。`place` 後面的算法（`IslandNotch(screen:)` 的瀏海、位置、要不要 `setFrame`、動畫）不變，用的是選到的螢幕，所以瀏海的樣子自動跟著選到的螢幕。
- 上游呼叫 `place` 的時機都不變：每 0.5 秒（要顯示時）、換 app、換桌面、螢幕設定變了、內容大小變了。選螢幕只看 `NSScreen.screens`（2～3 個）、`CGDisplayIsBuiltin`、主視窗，很便宜。
- 偵測會議的提醒（R81.3）也是島顯示的，走同一個 `place`，所以一起固定（F11.5）。島關掉時才出現的 `MeetingDetector` 浮動視窗不經過這裡，照上游。

### F11.2 選螢幕（`ForkIsland.pick()`）

- 設定 `maIslandScreen`（`UserDefaults.standard` 的字串）：`follow`、`builtin`、`mainWindow`；沒有值、不認得時是 `builtin`（預設）。
- `follow`：回傳 nil（上游）。
- `builtin`：`NSScreen.screens` 裡第一個 `CGDisplayIsBuiltin(<NSScreenNumber>) != 0` 的螢幕；沒有時改用 `mainWindow` 的結果；再沒有回傳 nil。
- `mainWindow`：
  1. 主視窗（`identifier == "main"`）看得到、沒有縮到 Dock 時，它的 `window.screen`（視窗跟哪個螢幕重疊最多）；同時記下這個螢幕的 display ID。
  2. 否則用最後一次記下的 display ID，在現在的 `NSScreen.screens` 裡找；找不到（拔掉了）就算沒有。
  3. 都沒有：回傳 nil（上游）。
- 記下主視窗的螢幕：`ForkIsland.install`（由 `ForkStartup.install` 呼叫）監聽 `NSWindow` 的 `didMove`、`didChangeScreen`、`didBecomeKey`、`willClose`、`willMiniaturize`，視窗是主視窗時記下它的螢幕；`pick()` 看到主視窗時也記。只記在記憶體（重開 app 後主視窗一開就會再記）。
- 結果帶理由（DEBUG 用）：`follow`、`builtin`、`mainWindow`、`mainWindowRemembered`、`upstream`（退到上游）。

### F11.3 設定列（`ForkIslandScreenRow`）

- 放進 F0 的共用列 `ForkRecordingSettingsRows`（§F0.7），在 F3 的 ⌃⌥⌘M 開關前面，不加接點。
- `Picker("錄音島放在", selection:)`，`@AppStorage("maIslandScreen")`（預設 `builtin`）：「跟著目前在用的螢幕」（`follow`）、「內建螢幕」（`builtin`）、「主視窗所在的螢幕」（`mainWindow`）。下面一行說明：「選內建螢幕時，筆電闔上或沒有內建螢幕就放在主視窗所在的螢幕。偵測到線上會議的提醒也在同一個螢幕。」
- 錄音島關掉時（`@AppStorage(AppSettings.recordingIslandKey)` 是 false）`.disabled`。改了之後呼叫 `RecordingIsland.shared.place(animated: true)`，不用等下一個 0.5 秒。
- 介面文字照 §F0.1 第 7 點：寫中文，`l10n.py check` 後用 `apply` 寫英文，簡中照 `zh-Hans-overrides`。

### F11.4 DEBUG 的模擬（只在 DEBUG 版）

- 啟動參數：`-maIslandNoBuiltin YES`（當成沒有內建螢幕）、`-maIslandMainScreen <N>`（當成主視窗在 `NSScreen.screens[N]`；`-1` 當成主視窗關著）。啟動時讀一次，`maisland simulate` 可以再改。
- 模擬的主視窗也會記下螢幕，跟真的一樣；`maisland simulate remembered <N|none>` 直接設記下的螢幕。
- 不真的移動視窗、不闔上筆電：真的移動主視窗會出現在使用者的畫面上。

### F11.5 DEBUG 指令（`maisland`，`IslandDebug.swift`）

- `maisland screens <輸出.json>`：每個螢幕的 `index`、`displayID`、`frame`、`builtin`（真的）、`notch`（`IslandNotch(screen:).hasNotch`）；`main`（`NSScreen.main` 的 index）、`placement`（設定值）、`pick`（`ForkIsland.screen()` 的 index，nil 是 null）、`reason`、`expected`（`place` 最後用的螢幕：`pick ?? main ?? 0`）、`upstream`（上游會用的：`main ?? 0`）、`mainWindow`（主視窗現在所在的螢幕 index）、`remembered`、`simulate`（模擬的值）、`island`（同 `state` 的 `island`）。
- `maisland mode follow|builtin|mainWindow`：寫 `maIslandScreen`（測試版的設定網域），馬上 `place`。
- `maisland simulate nobuiltin on|off`、`maisland simulate mainscreen <N|closed|off>`、`maisland simulate remembered <N|none>`：改模擬，馬上 `place`。

### F11.6 驗證

- 用測試 bundle id 的 DEBUG 版複本和暫存的 `SHIYIN_HOME`，錄音島開著、放在桌面層（`-recordingIsland YES -debugIslandBehind YES`，不出現在使用者的畫面上），`-debugQuietPrompts YES`。
- 自動化：`scripts/fork/f11-island-check.py <SHIYIN_HOME> <shiyinctl> --out <資料夾>`（`check.sh` 的 #15）：
  - `record-sim` 開始錄音，等 `maisland screens` 輸出的 `island.visible`。
  - 每種情況 `maisland mode`／`simulate` 之後等 1 秒（大於 0.5 秒的 Timer），用 `maisland screens` 輸出的 `island` 核對：島的 `frame` 整個在 `expected` 螢幕的 `frame` 裡（水平置中在那個螢幕或瀏海的中間）；`notch` 等於那個螢幕的 `notch`。
  - 情況：`builtin`（有內建螢幕時在內建螢幕）、`follow`（`pick` 是 null、在 `upstream` 螢幕，跟上游算的一樣）、`mainWindow` 模擬主視窗在每一個螢幕、模擬主視窗關著（用記下的）、記下的清掉（退到上游）、`builtin` 加模擬沒有內建螢幕（退到主視窗的螢幕；主視窗關著又沒記下時退到上游）。
  - 只接一個螢幕的電腦：「每一個螢幕」只有一個，照樣核對退路；這台的螢幕數寫進證據。
  - 最後 `maisland simulate off`；不停止錄音（停止後的轉錄會在暫存的 `SHIYIN_HOME` 下載、編譯說話者辨識的模型，跟 F11 無關，2026-11-23 在 CoreML 編譯時當掉過一次），錄音中的 DEBUG 版由 check.sh 結束。
  - 一律用 `maisland screens` 核對島的位置（5.1.2 起帶入上游 4c3a8d3，錄音島開著時 `state` 不會再讓 DEBUG 版當掉，但 `state` 沒有螢幕的資料）。
- 截圖：`mawindowshot <輸出> island` 拍內建螢幕（瀏海）、外接螢幕（膠囊）的樣子各一張，放進證據（需要時看）。
- 使用者在電腦前（acceptance-mac 場次 7）：真的切換操作螢幕、闔上筆電、全螢幕的會議 app。
- 測完 `defaults read` 正式網域前後比對：完全相同（check.sh #12）。

## F12. 說話者聲紋：分數顯示、改名防呆、人物頁管理單份聲紋（F12，DF12、DF13、DF14）

需求在 requirements F12。程式在 `Sources/Shiyin/Fork/Voiceprints/`：
- `VoiceScores.swift`：等級、排名、依據的文字、聲紋庫的快取。
- `VoiceGuard.swift`：防呆的判斷、待回答的佇列、三個選項。
- `VoiceSources.swift`：來源紀錄、人物頁的資料、刪單份聲紋。
- `VoiceViews.swift`：自動帶入的名字選單、防呆的提示列和視窗、人物頁的「聲音特徵」。
- `VoiceDebug.swift`：`mavoice`。

### F12.1 接點（97 → 100，另外改寫 3 行既有的）

| 上游的那一行 | 做什麼 |
|---|---|
| 新：`AppModel.renameSpeaker` 的 `guard let id = selection` 之後：`if ForkVoiceGuard.holds(self, meetingId: id, idx: idx, name: name, source: source) { return }   // MA-FORK(F12)` | 防呆（§F12.3）；不擋時記下這次取名的來源（§F12.4） |
| 新：`MeetingDetail.loadSpeakers` 最後：`ForkVoiceScores.annotate(&self, rows)   // MA-FORK(F12)` | 建議的原因改寫成依據、算自動帶入的分數（§F12.2）。`loadSpeakers` 是整場讀取和只重讀說話者共用的，一行就涵蓋 |
| 新：`PersonPage` 的「會議」那一段之後：`ForkPersonVoiceprints(personId: person.id)   // MA-FORK(F12)` | 人物頁的「聲音特徵」（§F12.5） |
| 改寫：`learnVoiceprint` 的 `ForkSpeakerTags.remembersVoice(db, meetingId:, source:)` 多傳 `idx:`（`// MA-FORK(F2)`） | 照舊判斷 F2.9；另外交給 `ForkVoiceSources.willStore`：「只改名」時回 false（不存），要存時記下來源（§F12.4） |
| 改寫：會議頁上方 `speakerChip` 的 `if detail.speakerSources[idx] == "tag" { ForkTaggedSpeakerName(…) } else if …voiceprint {` 改成 `if let chip = ForkSpeakerChip(idx:name:detail:) { chip } else if …voiceprint {`（`// MA-FORK(F2)`） | 標記帶入的照舊用 `ForkTaggedSpeakerName`；自動帶入、而且算得出依據時用 fork 的 `ForkAutoSpeakerName`（上游 `AutoSpeakerName` 的複本，選單最上面多一行依據，同 DF8 的做法）；算不出依據時回 nil，照上游 |
| 改寫：會議頁上方提示列 `if !detail.unappliedTags.isEmpty … { UnappliedTagsBanner(detail:) }` 改成 `ForkDetailBanners(detail: detail, active: !isRecording && !trashed)`（`// MA-FORK(F0)`） | fork 的共用提示列（§F0.7）：F2 沒套用的標記（條件照舊）、F12 防呆的提示列和視窗 |

- 換會議時清掉還沒回答的防呆：放進既有的 `ForkAppState.selectionChanged()`（上游那一行不變）。
- 資料庫只用 fork 自己的表（§F12.4），不改上游的表、不改上游函式的簽章。

- 5.5.1（F15.8）：上游 `AppModel.renameSpeaker(_:to:source:learnVoice:)` 多了「用這段聲音認得他」（R130）。開頭的防呆接點把 `learnVoice` 一起傳給 `ForkVoiceGuard.holds`，擋下的項目記住它；使用者回答後照原本的選擇再呼叫（「只改名」一律 `learnVoice: false`，對上游就是 R130.2 的不學）。改寫既有的 1 行接點，行數不變。

### F12.2 分數（`ForkVoiceScores`，DF12）

- 顯示時重算，不存分數：每位說話者的 `speakers.embedding`（說話 ≥ 8 秒）跟聲紋庫裡每個人的每一份比 cosine，每人取最高（同上游 `matchVoiceprints`）。
  - 不算這位說話者自己存進去的那一份（同一個 `meeting_id`、`speaker_idx`）：手動取名的說話者跟自己的聲紋一定是 1.0，沒有意義。
- 聲紋庫：每次都重讀每一份的中繼資料（`id`、`person_id`、`meeting_id`、`speaker_idx`、`audio_source`、`created_at`），名字也每次重讀（`people` 很小）；只快取向量，以 `id` 為鍵。
  - 向量可以快取：上游只會新增、刪除聲紋，改的只有 `person_id`（合併人）、`meeting_id`（分成兩場），`embedding` 從不更新；`AUTOINCREMENT` 的 id 不會重用。
  - 中繼資料不能快取（REV-F12 P2-1）：分成兩場只改 `meeting_id`，用 count／max(id)／total(person_id) 當快取的鍵時三個值都不變，排除自己的那一份會用到舊的會議，自己跟自己算出 100%。
  - 每次讀到的 id 裡沒有快取的才讀 `embedding`；不在了的從快取拿掉。
  - 成本：中繼資料一次查詢；比對 256 維、20 位說話者，300／3000／10000 份約 1.4／14.5／48 ms（REV-F12 的量測，-O）。聲紋庫一般是幾十到幾百份；很大時會佔主執行緒，屬於已知的取捨。
- 等級（`Level`）：`≥ 0.88` 很像、`≥ 0.65` 有點像、其他不像（同上游的 `voiceprintAutoThreshold`、`voiceprintThreshold`，直接讀上游常數）；百分比是 `max(0, round(score × 100))`。
- 兩人很像：`top − second < voiceprintAutoMargin`（0.15）。

**建議的原因**（`annotate` 改 `speakerSuggestions` 的 `reason`，只改顯示，資料庫裡的不動）：
- 怎麼分聲紋的建議和 AI 猜的：`suggestion_time` 是空的、而且原因等於上游 `matchVoiceprints` 的「聲音跟之前的%@很像」**在任何一種會議語言**（`MeetingLanguage.allCases`：languages.json 的精調和一般語言，一般語言查它的 `strings`）用建議的名字寫出來的那一句，就是聲紋的；其他都算 AI 依內容猜的（時間空的 AI 建議也一樣，只要原因不是那一句）。
  - 要看所有語言（REV-F12 P2-2）：上游存的原因是當時的會議語言，使用者之後改會議語言時上游只改 `meetings.language`、不重寫原因。只比對目前的語言，聲紋建議會被誤標成「依內容猜」、分數不見。
  - 顯示一律用**目前**的會議語言重新產生（聲紋的依據），AI 猜的原因照存的原文。
- 聲紋的（會議語言，`language.format(zh:en:ja:)`）：
  - zh：`聲紋比對：Ben 80%（有點像）・第二像 Amy 70%・兩人很像，請確認・現在最像的是 Amy 96%`
  - en：`Voice match: Ben 80% (possible) · next Amy 70% · the two sound alike, please check · closest now: Amy 96%`
  - ja：`声の照合：Ben 80%（似ている）・次点 Amy 70%・二人の声が近いので確認してください・今いちばん近いのは Amy 96%`
  - 等級的字：很像／有點像／不像，`very close`／`possible`／`unlikely`，`よく似ている`／`似ている`／`似ていない`。
  - 「現在最像的是」：現在最高分的人不是建議的名字時才加。
  - 建議的名字已經不在聲紋庫（人被刪了）：只寫第一像、第二像，不寫建議名字的分數。
  - 這位說話者算不出分數（沒有向量、聲紋庫空了）：原因照上游。
- AI 猜的：前面加 `依內容猜：`（en `Guessed from what was said: `、ja `内容から推測：`），時間點照上游的 `TimeButton`。
- 「猜到 N 位說話者的名字」清單、待確認的說話者題目都讀 `speakerSuggestions`，不用改畫面。

**自動帶入的依據**（`annotate` 存進 `forkTags.voice`，`[idx: Basis]`；`MeetingDetail` 不能另外加存起來的屬性，放進既有的 fork 狀態）：
- `name_source == "voiceprint"` 的說話者：第一像、第二像（名字、分數）。
- `ForkAutoSpeakerName` 的選單最上面一行（介面語言，`String(localized:)`）：`聲紋比對：Ben 97%（很像）・第二像 Amy 61%`；兩人很像時加 `・兩人很像，請確認`；第一像不是現在的名字時加 `・現在最像的是 Amy 96%`。

### F12.3 改名防呆（`ForkVoiceGuard`，DF13）

`holds(model, meetingId:, idx:, name:, source:)` 在上游 `renameSpeaker` 一開始被呼叫，回 true 就是先擋下、等使用者回答：

1. 這位說話者有「已經回答過、要照做」的放行（§F12.3 的選項）：拿掉放行、記下來源（含「提醒過」、「不存」），回 false。
2. 記下這次取名的來源（`manual` 或 `suggestion`，§F12.4），以下任一條成立就回 false（照上游）：
   - 設定沒開「記住說話者的聲音」（`AppSettings.voiceprints`）；
   - 名字清空或是預設名稱；
   - 說話者沒有向量或說話不到 8 秒。
3. 算：
   - 取的名字的人（`people.name` 不分大小寫）既有的聲紋裡最高的分數 `target`（沒有聲紋或沒有這個人是 nil）；
   - 別人（不是取的名字的人）裡最高的 `other`。
   - 兩邊都不算這位說話者自己的那一份（上游 `learnVoiceprint` 會先刪掉它）。
4. `other ≥ 0.88` 而且（`target` 是 nil 或 `< 0.50`）：放進 `model.fork.voiceGuard` 的佇列（會議、說話者、現在的名字、取的名字、來源、別人的名字和分數、`target`），回 true。
5. 其他回 false。

- 門檻：0.88 是上游自動帶入的門檻（拾音「很有把握」的程度）；0.50 在上游 AMI 評估裡同一個人最低 0.81、不同的人最高 0.42 之間，低於它幾乎可以確定不是同一個人（design §21.4.1）。
- requirements F12 的例子（0.950／0.261）會提醒。

**一次取好幾位**：
- 上游的「全部套用」、待確認送出都是在主執行緒的迴圈裡逐位呼叫 `renameSpeaker`；擋下的進同一個佇列，沒擋的照常改。
- 迴圈結束後畫面才更新，所以使用者看到的是同一個視窗裡的全部。

**畫面**（`ForkDetailBanners` 裡的 `ForkVoiceGuardBanner`，佇列裡有這場會議的項目才出現）：
- 提示列：「有 N 位說話者的名字還沒改：聲音跟名字對不上」＋「查看」。
- 視窗（`.sheet`）在佇列從空變成有東西時自動打開。標題：一位時「確定是 Ben 嗎？」，好幾位時「這 N 位說話者的聲音跟名字對不上」。
- 每位一列：「『說話者 6』→ Ben：聲音很像 Amy（95%），跟 Ben 之前的聲音只有 26%。」；還沒有樣本時寫「Ben 還沒有聲音樣本」。
- 下面一行說明兩個存法的差別。按鈕：「取消」（Esc）、「只改名，不記住聲音」（預設）、「仍要存」。

**三個選項**（套用到佇列裡這場會議的全部）：
- 仍要存：每位設放行（`warned`），再呼叫 `model.renameSpeaker(idx, to: name, source: source)`，走上游原本的流程（改名、記聲紋、清建議、換會議紀錄）。
- 只改名：放行加「不存」，一樣呼叫 `renameSpeaker`。上游 `learnVoiceprint` 照常刪掉這位舊的那份、連到這個人；到 `remembersVoice` 時回 false，不存新的。
- 取消：清掉佇列，不呼叫任何東西：名字、建議、會議紀錄都沒動，待確認的題目還在。
- 回答時目前的會議已經不是那一場：不做（換會議時本來就清掉佇列）。
- 放行只認同一場會議、同一位說話者、同一個名字，60 秒內有效，用一次就拿掉。

### F12.4 來源紀錄（`ForkVoiceSources`，DF14）

> F16 起：生產的路徑在存聲紋的同一筆交易、用實際插入的 id 直接記來源，不再用 pending、意圖字典（§F16.5）；下面的 pending 機制只留給上游舊路徑（GoldenDump）。

**migration `ma_voiceprint_source_v1`**：

```sql
CREATE TABLE ma_voiceprint_source (
  voiceprint_id INTEGER PRIMARY KEY REFERENCES voiceprints(id) ON DELETE CASCADE,
  source        TEXT NOT NULL,             -- manual / suggestion / tag / merge / rediarize
  warned        INTEGER NOT NULL DEFAULT 0, -- 存的時候提醒過（仍要存）
  recorded_at   TEXT NOT NULL
);
CREATE TABLE ma_voiceprint_pending (
  meeting_id  INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
  speaker_idx INTEGER NOT NULL,
  source      TEXT NOT NULL,
  warned      INTEGER NOT NULL DEFAULT 0,
  recorded_at TEXT NOT NULL,
  PRIMARY KEY (meeting_id, speaker_idx)
);
```

**為什麼要兩張表**：
- 唯一的接點 `remembersVoice` 在上游 `INSERT INTO voiceprints` 之前，拿不到新聲紋的 id。
- 所以在那裡寫 `ma_voiceprint_pending`（這場、這位說話者、來源），之後再對到聲紋的 id（`resolve`）。
- 對的規則：同一場、同一位說話者、`created_at >= recorded_at`、還沒有來源紀錄的非 `enroll` 聲紋。對到的寫進 `ma_voiceprint_source`，刪掉那筆 pending。

**什麼時候對**：
- 每次 `willStore` 開始時（對前一次的）；
- `annotate` 時（改名、合併後重讀說話者，馬上就對到）；
- 人物頁讀資料前；
- app 啟動時（`ForkStartup.install`）。

**對得上的理由**：
- 上游 `learnVoiceprint` 一開始就刪掉這位說話者的舊聲紋，存新的一定經過 `remembersVoice`，而 `remembersVoice` 每次都覆寫這位的 pending。
- 所以某位說話者的聲紋如果存在，就是最近一次經過 `remembersVoice` 存的。
- 存的條件沒過（太短、跟既有的 > 0.95）時，pending 留著，沒有聲紋可對，也不會對錯：下次存一定先覆寫它。

**來源怎麼判斷**（`willStore(db, meetingId:, idx:, source:)`，依序）：
1. `holds` 記下的取名（這場、這位、60 秒內）：它的 `manual`／`suggestion`、`warned`；有「不存」就回 false（不寫 pending）。
2. F2 套用標記（`ForkSpeakerTags.applyTags` 在呼叫 `learnVoiceprint` 前記下）：`tag`。
3. 這場有正在跑的重新辨識說話者（`jobs` 的 `kind = 'rediarize' AND status = 'running'`）：`rediarize`。
4. 其他（上游 `mergeSpeaker` 合併後重新學）：`merge`。
- `enroll`（錄的「我的聲音」）不寫紀錄，看 `voiceprints.audio_source = 'enroll'`。
- 沒有紀錄的舊聲紋顯示「不明」。

**記取名的地方**：
- 記憶體裡，`LockedValue`（`holds` 在主執行緒寫，`remembersVoice` 在資料庫的寫入佇列讀）。
- 鍵是會議、說話者，60 秒內有效，用一次就拿掉。

### F12.5 人物頁的「聲音特徵」（`ForkPersonVoiceprints`）

- 放在人物頁「會議」那一段之後，同上游的 `NotesSection`。標題「聲音特徵」，後面寫幾份。
- 每份一列：
  - 日期（`created_at` 的本地日期）；
  - 來源會議的標題（按了 `model.openFromPersonPage(meetingId)`）；`meeting_id` 是 NULL 時寫「會議已刪除」，`enroll` 寫「我的聲音」；
  - 怎麼來的、「存的時候提醒過」；
  - 跟這個人其他樣本最像的百分比，或「只有這一份」。
- 可疑（§F12.3 同一組門檻：自己其他樣本最高 < 0.50 或只有這一份，而且別人 ≥ 0.88）：整列用警告色，加一行「跟這個人其他樣本不像，跟 Amy 很像（95%）」。
- 其他要確認的（F12.11a，`ForkVoiceSources.PrintRow.flags`，人物頁讀資料時算，不存）：門檻是 fork 的常數 `ForkVoiceSources.unlikeThreshold = 0.50`、`agreeThreshold = 0.65`。
  - A `unlikeOthers`：`ownBest < 0.50`，而且這個人**其他**樣本裡至少 2 份各自跟另一份其他樣本 ≥ 0.65（「互相一致」）。
  - B `pairUnlike`：這個人剛好 2 份、互相 < 0.50，兩份都標。
  - C `staleSpeaker`：`meeting_id` 不是 NULL、`speaker_idx` 不是 NULL，那一場那位說話者還在而且有 `embedding`，跟它的相似度 < 0.50。上游重新轉錄會重新分群、編號，但不刪這場舊的聲紋（AN-vpclean 從資料推得，另案），所以舊聲紋可能跟現在同編號的說話者對不上。
  - 錄的「我的聲音」（`enroll`）不比 A、B 以外的；C 不比（沒有來源說話者）。
  - 只比有效的向量（REV-F12b P3-1）：非空、維度相同、數值有限、長度不是 0。無效的比較直接略過，不當成「不像」（例如 `speakers.embedding` 是空的 BLOB、維度不符、全是 0）；A 的一致群、B 的「只有 2 份」只算跟這份「可以比」的聲紋（有效而且同維度，REV-F12c P3-1）。不另外顯示「無法比對」。
  - 畫面：每條一行橘色的說明（同 F12.11 的樣式），任何一條成立整列用警告色。
- 刪除：「刪除這份…」→ 確認（「刪除這份聲音特徵？」「會議裡的名字不會變；之後的會議不再用這份比對。」）→ `DELETE FROM voiceprints WHERE id = ?`。
  - 來源紀錄由外鍵一起刪。不呼叫 `deleteOrphanPeople`：這個人留在人物頁（還連著會議裡的說話者）。
  - 刪完 `model.reloadPeopleOverview()`、重讀目前會議的說話者。
  - `enroll` 那一列不給刪，寫「在設定的『我的聲音』管理」。

### F12.6 §F-DB

| 上游 | 對 fork 表的影響 |
|---|---|
| 刪聲紋（取名前、不是他、合併說話者、重新辨識、刪人、刪我的聲音、超過 30 份） | `ma_voiceprint_source` 的外鍵 `ON DELETE CASCADE` 一起刪 |
| 合併人（`renamePerson` 改 `person_id`）、分成兩場（`splitMeeting` 改 `meeting_id`） | 聲紋的 id 不變，來源跟著 |
| 移到垃圾桶、永久刪除會議 | 上游把 `voiceprints.meeting_id` 設成 NULL、聲紋留著，來源也留著（人物頁寫「會議已刪除」）；`ma_voiceprint_pending` 跟著會議刪（CASCADE） |
| 編輯會議（R107）、合併兩場 | 上游不動 `voiceprints`（2026-11-24 grep 確認）；pending 留在原本那場，下次存聲紋時覆寫 |
| `.shiyin` 封包 | 上游不帶聲紋，fork 也不帶來源 |

### F12.7 DEBUG（`mavoice`，`VoiceDebug.swift`）

- `mavoice setvoice <會議> <說話者> <秒數> <向量.json>`：
  - 設這位說話者的 `embedding`、`speech_seconds`；
  - 名字回預設、`name_source = default`、`person_id = NULL`、清建議；
  - 刪這位說話者的聲紋。
  - 只有測試用：合成的向量讓相似度可以算準。
- 觸發上游的流程：
  - `mavoice match <會議>`：上游 `matchVoiceprints`。
  - `mavoice suggest <會議> <說話者> <名字> <時間> <原因>`：上游 `saveSpeakerSuggestions`（AI 猜的建議）。
  - `mavoice rename <會議> <說話者> <名字>`：選這場、上游 `model.renameSpeaker`（經過防呆）。
  - `mavoice apply <會議> <說話者>`、`mavoice applyall <會議>`：套用建議、全部套用。
- 防呆：
  - `mavoice choose keep|nameonly|cancel`：等於按防呆視窗的按鈕。
  - `mavoice check <會議> <說話者> <名字> <輸出.json>`：只算防呆，不改任何東西。
- 輸出：
  - `mavoice state <輸出.json>`：目前會議每位說話者的名字、來源、`person_id`、顯示的建議（名字、原因、時間）、自動帶入的依據，和防呆的佇列、視窗開著沒有。
  - `mavoice prints <person id> <輸出.json>`：人物頁的資料。
- 人物頁：
  - `mavoice delete <聲紋 id>`：同人物頁的刪除（不經過確認）。
  - `mavoice person <person id>`：切到人物頁、選這個人（截圖用）。

### F12.8 驗證

- 用測試 bundle id 的 DEBUG 版複本和暫存的 `SHIYIN_HOME`，`seedfixtures` 的示範會議，合成的 256 維向量（正交的基底，相似度照設計好的值）。不用使用者的真實資料。
- 自動化：`scripts/fork/f12-voiceprint-check.py <SHIYIN_HOME> <shiyinctl> --out <資料夾>`（`check.sh` 的 #16）。
  - 分數：建議、自動帶入、AI 猜的顯示文字和數字跟 Python 算的一樣；「兩人很像」「現在最像的是」會出現。
  - 防呆：
    - 0.95／0.26 會擋、`check` 的數字對；
    - 取消後名字、建議、聲紋都沒變；
    - 只改名：名字改了、連到人、沒有這位的聲紋；
    - 仍要存：有聲紋、來源 `manual`、`warned = 1`；
    - 沒有樣本的新名字會擋；不需要提醒的不擋；
    - 全部套用時只有該擋的進佇列（一個視窗），選一次全部套用。
  - 來源：`manual`、`suggestion`、`merge`；沒有紀錄的顯示「不明」。
  - 人物頁的資料：可疑標記、相似度；刪一份後名字、其他聲紋不變，來源紀錄沒了。
  - §F-DB：分成兩場、合併人、刪會議、刪人之後，沒有指不到聲紋的來源紀錄；`foreign_key_check` 沒有東西。
  - 截圖：`windowshot` 拍會議頁、防呆的視窗、人物頁，放進證據（看一眼）。
- 使用者在電腦前（acceptance-mac 場次 8）：真的會議上的分數、防呆的視窗、人物頁，中英文。
- 測完 `defaults read` 正式網域前後比對：完全相同（check.sh #12）。

### F12.9 重新轉錄後名字跟著聲音（F12.15，DF15）

> F16 起：重學的核對改在 `ForkVoiceLearn.learn` 交易最前面（`retranscribeRetry`），取代 5.5.1 的 TEMP 觸發器（`installLearnGuard`、`learnedBefore`）；pending 多 `op_id`，`after` 每一步用它核對同一代；沒對上的名字建議多記 `declined`（§F16.3）。

程式在 `Fork/Voiceprints/Retranscribe.swift`（`ForkRetranscribe`）。

**接點（不新增，維持 100/100）**：
- 上游 `AppDatabase.saveTranscript` 的 `let named = Dictionary(… existing.filter { !isDefault && nameSource != "tag" } …)` 那一行（原本就是 F2 的接點，`AppDatabase.swift:695`）換成 `let named = try ForkRetranscribe.named(db, existing, voices: voices, count: speakerCount)   // MA-FORK(F12)`。
  - 回傳一樣的 `[新編號: 舊說話者]`，上游後面 `if let old = named[idx]` 照常沿用名字、`name_source`、`person_id`。
  - `db` 是 `saveTranscript` 自己那一筆寫入交易：fork 的待處理紀錄跟著這筆交易一起提交或回滾。
- 存檔後的處理放進既有的 fork 鉤子 `ForkSpeakerTags.afterTranscription`（JobRunner 轉錄存檔後、`matchVoiceprints` 之前，F2 套用標記之後）。
- 建議的顯示和清理放在既有的 `ForkVoiceScores.annotate`（`loadSpeakers` 的接點）。
- 失敗後的重試放在 `ForkStartup.install`。
- 資料表用 fork 的 migration（`ForkMigrations.register`，既有接點）。

**資料表（migration `ma_retranscribe_v1`，只新增；REV-F12c P2-1、P2-2）**：

```sql
CREATE TABLE ma_retranscribe_pending (      -- 這場重新轉錄存檔後還沒處理完的（每場最多一筆，再轉錄一次就換掉）
  meeting_id  INTEGER PRIMARY KEY REFERENCES meetings(id) ON DELETE CASCADE,
  fingerprint TEXT NOT NULL,                -- 存檔後的說話者指紋（各編號＋聲紋的 SHA-256）
  payload     TEXT NOT NULL,                -- 跟著聲音沿用的編號、對不上的舊名字（JSON）
  created_at  TEXT NOT NULL
);
CREATE TABLE ma_retranscribe_suggestion (   -- 對不上的舊名字建議，等使用者套用或略過
  meeting_id  INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
  speaker_idx INTEGER NOT NULL,
  name        TEXT NOT NULL,
  fingerprint TEXT NOT NULL,                -- 建立時的說話者指紋
  created_at  TEXT NOT NULL,
  PRIMARY KEY (meeting_id, speaker_idx)
);
```

**說話者指紋與聲音雜湊**：
- 整場指紋：這場所有說話者照編號排，「編號:聲紋的 base64（沒有就 -）」接起來的 SHA-256。
- 聲音雜湊：一位說話者的聲紋的 SHA-256（`voiceHash`）。
- 改名、套用建議都不會變；重新轉錄、重新辨識說話者、合併說話者會變。
- **編輯會議不一定會變**（REV2-F12c P2-2，修正前一版的錯誤前提）：
  - 裁切只更新留下的說話者的秒數；
  - 分割照原樣複製說話者；
  - 兩邊說話者相同時，整場指紋完全一樣。
  - 所以兩張表在編輯會議時另外處理（見「編輯會議」），不靠指紋會變。
- pending 用整場指紋確認「存檔後還沒有別的流程換過說話者」，每一項另外核對（見 `after`）。
- 建議用那位說話者自己的聲音雜湊確認「還是同一個人」。

**對應（`named`）**：
1. 要沿用的舊說話者：名字不是預設名稱、不是 F2 的標記（同原本那一行的條件）。
2. 可以比的：舊說話者有有效的聲紋、說話 ≥ 8 秒；新說話者 `voices` 裡有效、≥ 8 秒（有效同 §F12.5：非空、維度相同、有限、不是 0）。
3. 有聲紋的舊說話者：
   - 找最像的新說話者 n；
   - 再看 n 最像的舊說話者（所有有聲紋的舊說話者，包括預設名稱的）是不是它；
   - 雙向最像而且 ≥ `voiceThreshold`（0.80）→ 名字跟到 n；
   - 否則算「對不上」。
4. 沒有聲紋可比的舊說話者（舊的或新的沒有有效聲紋，例如說話 < 8 秒、匯入的逐字稿、`voices` 是空的）：照編號沿用（上游）。那個編號已經被聲音對應用掉時不沿用。
5. 有舊說話者（重新轉錄）時，在同一筆交易：
   - 寫 `ma_retranscribe_pending`：照 `voices`、`count` 算出存檔後的指紋，加上這次的結果。每個沿用項目記下存檔後預期的名字、來源、`person_id`、聲音雜湊（REV2-F12c P2-1）。
   - 刪掉這場舊的 `ma_retranscribe_suggestion`（舊編號已經不算數）。
   - `saveTranscript` 後面任何一步失敗回滾，這些也一起回滾（不會留下記憶體裡的結果）。
   - 沒有舊說話者時（匯入封包、匯入逐字稿、GoldenDump、第一次轉錄）不寫，行為跟上游一樣。

**存檔後（`after`）**：
- 讀這場的 `ma_retranscribe_pending`；沒有，或指紋跟現在的說話者不合，就刪掉紀錄、不做任何事。
  - 重新辨識說話者也會呼叫 `afterTranscription`：它不寫 pending，而且會改掉說話者的聲紋，所以就算之前留下沒處理完的紀錄，指紋也不合。
- 步驟（各自一筆交易，不巢狀包在另一個 `pool.write` 裡；pending 到最後才消耗）：
  1. 刪舊聲紋：這場每份 `voiceprints` 跟同編號的新說話者比，有效而且 < 0.50 就刪（來源紀錄由外鍵一起刪）。
     - 要先刪：上游 `learnVoiceprint` 跟同一人既有的某份 > 0.95 就不存，舊編號那份還在時，會擋掉同一個聲音在新編號的學習。
  2. 重新學：跟著聲音沿用的、來源是 `manual` 或 `suggestion` 的，用新聲音 `learnVoiceprint`（同 rediarize 的 `JobRunner.swift:542`；設定關掉記住聲音時不學）。
     - 學之前記下來源 `retranscribe`（`ForkVoiceSources.noteNaming`），連同預期的名字、聲音雜湊。
     - 每一筆都可以重做：上游先刪這場這位說話者的聲紋再存。
     - **尊重使用者後來的決定**（REV2-F12c P2-1）：存檔後到重試之間，使用者可能已經改名、說「不是他」或「只改名」。
       - 學之前先比：現在的名字、來源、`person_id`、聲音雜湊跟預期不同，就跳過這一項。
       - 上游 `learnVoiceprint` 在自己的交易裡，連人之後、存聲紋之前會呼叫 `remembersVoice`（fork 的接點）。`ForkVoiceSources.willStore` 在這裡再比一次名字和聲音雜湊，不合就丟錯，讓這筆學習整個回滾（連人也不留）。`after` 接到這個錯誤就跳過這一項，其他錯誤照樣往上丟。
       - **使用者在 pending 期間自己取名，就讓 pending 裡這位的項目失效**（REV3-F12c P2-1）。四個欄位相同不代表使用者沒有新的決定，例如同一個名字再存一次、但選「只改名，不記住聲音」。
         - 任何不是重新轉錄自己的重新學、經過 `remembersVoice` 的取名都算：改名小視窗、套用建議、仍要存、只改名、F2 標記、合併說話者後的重新學。
         - `willStore` 在同一筆學習交易裡，先把 `ma_retranscribe_pending` 的 `payload` 裡這個編號的沿用項目拿掉（`ForkRetranscribe.supersede`），再判斷要不要存聲紋（「只改名」照樣回 false 不存）。F2 標記說話者可能併在一起而不存的路徑，也一樣先拿掉。
         - 交易回滾的話，失效也一起回滾。同批其他沒被使用者動過的項目照常重試；之後 `after`、啟動時 `retryAll` 都不會再學這一位。
     - **保留 R130.2 的「不學」**（5.5.1，REV-UP55 P2-1）：上游 `saveTranscript` 把舊說話者的 `learn_voice` 跟著名字帶過去，但 `learnVoiceprint` 的 `learn` 預設 true，UPDATE 會把 0 寫回 1 再存聲紋。所以自動重學：
       - 學之前比的欄位多一個 `learnVoice`：是 false（改名時沒勾「用這段聲音認得他」、人物頁按了「不要用這場的聲音認他」）就跳過，不學、不改旗標；`after` 的 log 另外記 `opted out` 幾位。是 true 才呼叫，`learn: true` 明寫。
       - 比過之後、學的交易之前，使用者可能剛好關掉。學的交易裡 UPDATE 已經先把旗標寫成 1，事後讀不到原本的值，所以寫入連線上放一個暫存觸發器（`CREATE TEMP TRIGGER … BEFORE UPDATE OF learn_voice ON speakers`），把被覆寫前的 `learn_voice` 記進暫存表 `temp.ma_learn_before`（每位一列，每次 UPDATE 換掉）。`willStore` 在重學（有預期名字）時讀這一列：不是 1（或讀不到）就丟 `Stale`，整筆學習回滾，旗標維持 0、不存聲紋。
       - 暫存表、觸發器只在寫入連線、不寫進資料庫檔（不是 migration，不影響降版），`after` 每次開頭 `IF NOT EXISTS` 建；其他取名的路徑也會觸發記錄，但只有重學會讀。
       - 使用者之後重新勾選（`learn_voice` 回 1）再重新轉錄，照常學。啟動時重試舊的 pending 也走同一個 `after`，一樣跳過。
  3. 一筆交易：存對不上的舊名字建議（見下），刪掉 `ma_retranscribe_pending`。
- 任何一步失敗，pending 還在，下次整個重做：
  - 第 1 步已經刪掉的是對不上的舊聲紋，本來就要刪；
  - 第 2 步重學會把沿用的名字學回來（REV-F12c P2-3：不會「刪了、學失敗、又不能重試」）。
- 失敗時往上丟。`afterTranscription` 記 log，pending 留著；下次同一場的 `after`、或下次 app 啟動再做。成功後才消耗。
  - 啟動時（`ForkStartup.install`）從最舊的開始，一次最多重試 20 場，其他的下次啟動再做，避免拖慢啟動。

**對不上的舊名字建議**：
- 給哪一位說話者：
  - 舊聲音最像的新說話者（≥ 0.65）；
  - 否則同一個編號的說話者。
  - 都要求還沒被使用者取名（`name_source` 是 `default` 或 `voiceprint`），而且不是這次已經給過的；都不行就不存。
- 存法：
  - 寫進上游的 `suggested_name`、`suggestion_reason`（會議語言的「重新轉錄前的名字：%@（聲音對不上，請確認）」）、`suggestion_time = NULL`；
  - 另外寫一筆 `ma_retranscribe_suggestion`，含那位說話者的聲音雜湊（`speaker_hash`，migration `ma_retranscribe_v2`）。
- 顯示和保護（`annotate`，每次讀說話者都檢查這場的紀錄）：
  - 那個編號的說話者不在，或聲音雜湊不同（換人了：重新轉錄、重新辨識、合併說話者）：刪紀錄。
    - 編輯會議之後要回復，靠編輯的快照（見下），不靠這裡留著。
  - 使用者處理過：
    - 套用或自己改名：`name_source` 變成 `manual`、`suggestion` 或 `tag`；
    - 略過：上游 `clearSpeakerSuggestion` 把 `suggested_name` 清成 NULL。
    - 這兩種都刪紀錄，不再出現（重開、重啟都一樣）。
  - 上游 `matchVoiceprints` 低信心時把建議換成別人（`suggested_name` 不是這個名字）：寫回資料庫。
    - 紀錄在資料庫，app 在打開這場之前重啟也照樣補回。
  - **高信心自動帶名**（≥ 0.88 而且領先 0.15，上游把這位說話者改成別人、`name_source = voiceprint`）：
    - **保留上游的自動帶名**，舊名字的建議照樣顯示在待確認、「猜到 N 位說話者的名字」裡，問「『Other』是 Old 嗎？」，可以一鍵套用（**使用者 2026-11-24 決定**，DF15）。
    - 上游 `loadSpeakers` 只把預設名稱的建議放進清單，`annotate` 把這種也放進 `speakerSuggestions`。
    - 上游 `matchVoiceprints` 自動帶名不清 `suggested_name`，略過時 `clearSpeakerSuggestion` 照常清掉。
  - AI 猜名字只寫在沒有建議的說話者，不會蓋掉。

**編輯會議（REV2-F12c P2-2，走既有的 F2 編輯入口，不加接點）**：
- 上游 `MeetingEdits` 第一次編輯時呼叫 `ForkSpeakerTags.snapshot`（既有接點）。這時另外呼叫 `ForkRetranscribe.snapshot`，把這場的 `ma_retranscribe_suggestion`、`ma_retranscribe_pending` 存進 `ma_meeting_edit_retranscribe`（migration `ma_retranscribe_v2`）。
  - 外鍵指到上游的 `meeting_edits`，`ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED`，同 F2 的 `ma_meeting_edit_tags`。
- 裁切、刪中間一段（`ForkSpeakerTags.remap`）：
  - pending 失效（刪掉）：說話者可能被移除、存檔後的狀態已經不成立；
  - 建議照留，由 `present` 用聲音雜湊判斷，說話者被移除的那筆就刪掉。
- 合併兩場（`ForkSpeakerTags.copyForMerge`）：
  - 這場的 pending 失效；這場原有說話者的建議照留（說話者沒變）。
  - 另一場的建議不帶過來（明確失效）：上游合併說話者時重新編號，fork 的入口拿不到對照。
  - 另一場移到垃圾桶，它自己的紀錄留著，還原時用得到。
- 分割（`ForkSpeakerTags.split`，上游已經把說話者照原編號複製到新的那場）：
  - 建議照編號複製到新的那場，只複製新的那場有這位說話者、而且聲音雜湊相同的；
  - 兩場的 pending 都失效。
- 還原（`ForkSpeakerTags.restore`）：從 `ma_meeting_edit_retranscribe` 放回這場的建議和 pending，換掉編輯後的。
  - 上游的快照會放回說話者（含 `suggested_name`），所以自動帶名下的舊名字建議會一起回來。
  - 編輯期間使用者略過或套用的，也回到編輯前的樣子，同上游還原的語意。

**顯示**：`annotate` 認得這種原因（任何會議語言），用目前的會議語言重新產生，不加「依內容猜」、不換成聲紋分數。

**來源的文字**：人物頁「聲音特徵」的來源多一種「重新轉錄後重新學」。

**DEBUG**：
- `mavoice retranscribe <會議> <設定.json>` 模擬重新轉錄：
  - 用目前的段落，照 `{"map": {"舊編號": 新編號}, "vectors": {"新編號": [向量]}, "seconds": {"新編號": 秒數}}` 換說話者編號和聲紋；
  - 沒給向量的新編號，用對應的舊說話者的聲紋；
  - 呼叫上游 `saveTranscript`，再呼叫 `ForkSpeakerTags.afterTranscription`、`matchVoiceprints`（同 JobRunner 的順序）。
  - 加 `"noselect": true` 時不重讀畫面（模擬轉錄完、還沒打開這場）。
  - 加 `"failSave": true` 時在 `named` 寫完 pending 後丟錯（模擬存檔回滾）。
  - 加 `"failLearn": true` 時在 `after` 學完第一位後丟錯（模擬學到一半失敗）。
- `mavoice retranscribe-retry <會議>`：再呼叫一次 `after`（同啟動時的重試）。
- `mavoice dismiss <會議> <說話者>`：等於按建議的「忽略」。

**驗證**：`f12-voiceprint-check.py` 第 9 段（check.sh #16）：
- 名字跟著聲音換編號；沒聲紋的照編號；F2 標記的名字不沿用；
- 對不上的變預設名稱加建議：
  - 低信心被聲紋比對蓋掉後補回；
  - 高信心自動帶名時，名字是自動的、建議照樣在；
  - 一鍵套用、略過後重開不再出現；
- 舊聲紋刪了、沿用的使用者取名用新聲音學（來源 `retranscribe`）；
- 存檔回滾後 `after` 不做事；學到一半失敗後重試會做完；來源表沒有孤兒。
- check.sh #16 另外結束、重開同一個暫存 SHIYIN_HOME 的 DEBUG 版：
  - 轉錄完、沒打開這場就重啟，打開後建議是舊名字；
  - 略過之後再重啟，不復活。
- 匯入封包不變靠 #6（F2 加上 5.0 的封包）。

## F13. 拿掉原作者相關資訊（F13，DF16）

不加 Swift 接點（100/100 不變）。設定都在 `fork/brand.json`，`brand.py` 在建置時處理建好的 app。

### F13.1 Credits 的贊助說明（`phrases`）

- 上游 `build-app.sh` 產生三份 `Credits.html`（繁中、簡中、英文），最上面一段 `<p>` 是贊助句（R13.3），下面 `<pre>` 是第三方授權。
- `brand.json` 的三條 `phrases` 把上游的贊助句（整句）換成空字串；`brand.py apply` 換完後把變成空的 `<p …></p>` 刪掉。
- 結構檢查（REV-F13 P2-1、REV2-F13 P2-5，fail-closed）：`brand.py` 認得的 Credits 只有上游 `build-app.sh` 的骨架 `<!doctype html><html lang="…"><meta charset="utf-8"><pre …>…</pre>`，骨架和 `<pre>` 之間不能有任何東西（贊助句換成空字串、空 `<p>` 刪掉後就是這樣）。`<pre>` 裡（`ThirdPartyLicenses.txt` 同一套）分三區檢查：
  - **開場白**（第一個「- 」之前）：非空行只能是 `brand.json` 的 `licenseIntro.lines`（人工核對過的上游完整句子，現在是中英兩句）換過品牌後的樣子。白名單是寫死在設定裡的完整句子，**不從待檢查的授權檔推導**：上游在開場白同一行接上作者或贊助、改了開場白的任何一個字，都會失敗，錯誤訊息指到 `fork/brand.json` 的 `licenseIntro.lines`（人工看過、確定沒有贊助後才更新）。
  - **套件清單**（第一個「- 」到第一條 `====` 分隔線之間）：非空行要嘛是套件項目 `- <名稱> (<授權>) <網址>`（授權是 SPDX 式的代號，網址是 http(s)、不是 `licenseList.forbiddenUrls` 裡的贊助網站），要嘛是 `licenseList.continuations` 列的接續行（現在只有 FluidAudio 的「and the third-party components it includes…」）。不符合（例如「- Support development at …」、不認得的接續行）就失敗，錯誤訊息指到 `licenseList`。合法新增的套件項目照常通過，不用把套件名稱寫死。
  - **授權條款**（第一條分隔線之後）：不解析，只檢查上游 MIT 那一節（§F13.2）。
  - 上游加了贊助平台（例如 GitHub Sponsors 的 `<p>`）、加了「Created by …」、改了骨架都會失敗，要人工看過再改 `brand.json` 或 `brand.py`。不用關鍵字黑名單判斷（換一個寫法就漏），也不全域禁止 `juinwei7`（`LICENSE` 裡的著作權人要保留）。處理過的產物重跑一樣通過（冪等）。
- 另外保留關鍵字檢查（`check_app`）：每份 Credits 不能有 `creditsForbidden` 的任何一個（`ko-fi.com`、`weiwei_chang`、「喝杯咖啡」、`coffee`、「改自」、`based on Shiyin`）。上游改了贊助句（連一個標點），整句對不到時名稱替換會留下「覺得會議助手好用的話…Ko-fi」，這個檢查讓建置失敗，不會默默留下。

### F13.2 上游的 MIT 聲明（`upstreamLicense`）

- 設定：`{"file": "LICENSE", "name": "拾音 Shiyin", "license": "MIT", "url": "https://github.com/juinwei7/Shiyin"}`。`file` 是 repo 裡照上游原樣的 `LICENSE`（合併上游時跟著上游）。
- `brand.py apply` 在品牌替換**之後**插入，所以裡面的專案名稱和著作權人不會被換掉：
  - `ThirdPartyLicenses.txt`：清單（第一個 `- ` 開頭的行）前面加一項 `- 拾音 Shiyin (MIT) https://github.com/juinwei7/Shiyin`；第一個 `====` 分隔區塊前面加一節，標題 `拾音 Shiyin: LICENSE`（跟其他套件的寫法一樣），內容是 `LICENSE` 原文。
  - 三份 `Credits.html`：`<pre>` 裡同樣的位置插入同樣的內容（HTML 跳脫，跟上游產生 Credits 的寫法一樣用 `html.escape`）。
  - 已經有 `拾音 Shiyin: LICENSE` 的檔不再插入（重跑結果不變）。找不到清單或分隔區塊（上游改了格式）就失敗。
- 讀入 `LICENSE` 時檢查（REV-F13 P2-2）：去掉空白後不能是空的，而且要有 MIT 的三段——著作權行（`Copyright (c) …`）、許可段（`Permission is hereby granted, free of charge` 到 `copies or substantial portions of the Software.`）、免責段（`THE SOFTWARE IS PROVIDED "AS IS"` 到 `OTHER DEALINGS IN THE SOFTWARE.`）；比對時把連續空白視為一個空白。不符合就 `apply` 失敗、`check` 報錯，要人工核對（上游換授權或檔案壞了）。插入的仍是原文，不改寫。
- `keep` 加 `拾音 Shiyin(?= \(MIT\)|: LICENSE)`，殘留檢查不把這兩處當成漏換。
- 檢查（`check_app`）：`ThirdPartyLicenses.txt` 和每份 Credits（去掉 HTML 跳脫後）都要有那一項、標題和 `LICENSE` 全文，少了就失敗。
- DMG：`make-dmg.sh` 已經拿 app 裡換過的 `ThirdPartyLicenses.txt` 放進 DMG（§F7.2），不用另外改。

### F13.3 app 內更新說明不寫「基於上游」（`releaseNotes`）

- 來源：`release.yml` 的「更新內容」步驟把 tag 說明放進 `SHIYIN_RELEASE_NOTES`；同一個變數給 `make-dmg.sh` 寫進 `shiyin-update.json` 的 `notes`（app 內更新視窗讀這個，`ReleaseNotes.brief` 取中文或英文段落的「- 」條目），也給 `gh release create --notes`（GitHub Release）。
- `make-dmg.sh` 產生 `shiyin-update.json` 之前加 1 行腳本接點：`SHIYIN_RELEASE_NOTES` 先經過 `scripts/fork/release-notes.py app`，拿掉符合 `brand.json` `releaseNotes.appDrop` 的行（`^- 基於上游 `、`^- Based on upstream `），其他行原樣（含空行、段落）。這個變數在 `make-dmg.sh` 的子程序裡，不影響 `release.yml` 後面的 `gh release create`，GitHub Release 保留這行。
- 不在 app 裡過濾：要加 Swift 接點（`ReleaseNotes`），而且已經裝好的舊版也會讀新版的 `shiyin-update.json`；在產生的時候拿掉，舊版看到的也沒有這行。

### F13.4 停用官網的 workflow

- `site.yml` 的 job `deploy` 的 `if` 前面加 `github.repository == 'juinwei7/Shiyin' &&`（行尾 `# MA-FORK(F13)`）：在 fork 每次觸發（推 main、打包完成、每天的排程、手動）都是「略過」，不建置也不部署。
- `.github` 不在接點檢查的範圍、不算行數（§F0.3）；合併上游時這一行如果上游也改了，保留 fork 的條件。
- 不採用：在 GitHub 的 Actions 設定停用 workflow（不用改檔，但要使用者用網頁或 `gh` 操作，repo 裡看不出來；使用者想連「略過」紀錄都不要時可以另外做）；刪掉 `site.yml`（合併上游時每次衝突）。

### F13.5 README

- `README.md`、`.github/README.md` 改寫成會議助手的：簡介（MIT 授權的拾音 fork）、fork 加的功能、怎麼用、系統需求、安裝（EdenQ/Shiyin 的 Releases、自簽、仍要打開）、從原始碼建置（clone EdenQ/Shiyin）、資料與隱私（沒有匿名使用統計）、開發（docs/fork）、使用的開源專案、授權（MIT，附上游 repo 連結）。
- 兩份是上游的檔（不在接點檢查範圍）；合併上游時一律取 fork 的版本，上游 README 新增的功能說明要不要寫進來另外判斷（`docs/fork/upstream-sync.md`）。

### F13.5a `brand.py compare` 與拿掉型的 phrase（REV-F13 P2-3）

- `compare` 找舊版的鍵時用 `unbrand_key` 把 fork 的寫法還原成上游的寫法（`to` → `from`）。`to` 是空字串的 phrase（Credits 的贊助）不能反向還原：空字串會在每個字元之間插入整句。`unbrand_key` 跳過 `to` 是空的 phrase；`compare` 先找完全相同的鍵，找不到才算還原的候選。

### F13.6 更新視窗的「完整說明在官網」

- 上游 `ReleaseNotes.text` 沒列完時加一行「……還有 N 項，完整說明在官網。」（查翻譯表）。fork 沒有官網，`brand.json` 的 `phrases` 換成「完整說明在 GitHub 的 Releases 頁面。」（簡中、英文各一條，`required` 指到各自的 `Localizable.strings`）。
- 這句沒有品牌字：`brand()` 原本只處理有「拾音」「Shiyin」的字串，改成有任何一條 `phrases` 的 `from` 也處理。不加 Swift 接點。

### F13.7 驗證

- `brand-test.py`：REV2-F13 P2-5 的反例（開場白同一行接作者、接贊助、兩者都接，假的清單項目要失敗；新增一個合法套件項目要通過、重跑不變）；REV-F13 的反例（Credits 換成 GitHub Sponsors、作者介紹要失敗；`LICENSE` 空檔、純空白、截斷要失敗；舊品牌鍵 `compare` 要對得上、`unbrand_key` 不膨脹）；apply 後三份 Credits 沒有贊助、有 MIT 聲明；`ThirdPartyLicenses.txt` 有那一項和全文；重跑不變；上游贊助句改了標點要失敗；把 MIT 那一節刪掉後 `check` 要失敗；`release-notes.py app` 只拿掉兩行。
- `check.sh --only 3`（品牌：release、DEBUG 建置結果）；`isolation-check`（make-dmg.sh 的新接點登記在 manifest）。
- 用建好的 release 版的 `ThirdPartyLicenses.txt` 照 `make-dmg.sh` 的方式放進暫存的 DMG，掛載後確認內容。
- 用 v5.0.3、v5.0.4 的 tag 說明跑 `release-notes.py app`，結果用上游的 `ReleaseNotes.brief` 列出的第一項是這版的改變；建好的 app 的三份 `Localizable.strings` 是 GitHub Releases 的那一句。

## F14. 合併上游 5.1.1（F14，DF17）

照 `docs/fork/upstream-sync.md` §2.2：一般 merge `refs/upstream-tags/v5.1.1`（merge-base `7e5b274`＝v5.0.0），不 cherry-pick。上游三份 docs、`website.md`、`site/`、Windows、`shared/golden` 照上游。衝突 14 個檔，都是 fork 的接點行跟上游在同一處新加的行相鄰，接點數不變（100/100）。

### F14.1 快捷鍵 ID（DF17）

- 上游 `GlobalHotKey` 用 `EventHotKeyID(signature: 'SHYI', id:)`，ID 1 錄音、2 標記重點、5.1 起 3 截圖；`register` 看到 `hotKeys[id]` 已有就直接回 `noErr`。fork 的 ⌃⌥⌘M 原本用 3：跟截圖同時開著時後註冊的那組靜靜失敗，handler 也會先被 fork 那行攔下。
- `ForkMute.hotKeyID` 改成 `0x4D41_0001`（「MA」＋序號）。fork 之後新的快捷鍵都用 `0x4D41_xxxx`，上游照它自己的小數字往上加，不會撞。
- 靜態檢查 `scripts/fork/hotkey-id-check.py`：讀上游 `GlobalHotKey.swift` 的 `static let …ID: UInt32 = N` 和 `Sources/Shiyin/Fork/**` 的 `hotKeyID: UInt32 = N`，fork 的 ID 不能跟上游的重複、也不能在 `0x4D41_0000` 區段外；有問題 exit 1。check.sh 的 I1（接點隔離）一起跑。
- 驗證：DEBUG 版錄音中（`both`）`shiyinctl hotkey` 分別模擬 ⌃⌥⌘M、⌃⌥⌘S，靜音切換、畫面多一張，互不影響。
- 5.5.1（F15.3）：同一組按鍵註冊兩次時（不同 ID），`RegisterEventHotKey` 對後一組回錯誤，那組沒有作用。上游 5.5 的 ⌃⌥⌘M（暫停麥克風）跟 F3 的就是這樣。檢查多比按鍵組合：上游的 `register(Self.xxxID, key: kVK_ANSI_X)` 跟 fork 檔裡 `register(…, key: kVK_ANSI_X)`（修飾鍵都是 ⌃⌥⌘）不能重複。F3 退場後 fork 沒有自己的快捷鍵，檢查照跑（沒有 fork 的不算錯）。

### F14.2 錄音畫面、錄音島

- 即時逐字稿：上游的 `ForEach(Array(recorder.liveLines.enumerated()), id: \.element.id)` 先放 `placement.before[index]` 的畫面，再放 fork 的 `LiveLineRow(…).id(line.id)`（取代上游的 HStack，1 行接點）；`placement.trailing` 的畫面在最後一句後面。捲到最新用的 `bottom`、`volatile` 不變。
- 錄音島：取上游的 `ViewThatFits`＋`controlButtons(iconOnly:)`，F7.7 的 `Brand.short(...)` 接點在 `controlButtons` 裡「打開拾音」那行（只留圖示時沒有字，不影響）。提示的順序：fork 的靜音提示（`ForkIslandMute.hintKey`／`hint`）在上游截圖問題前。

### F14.3 驗證

- `check.sh` 完整模式（含 #1 建置、#2 migration、#3 品牌逐鍵比對 5.0.5、#5～#10、#14～#16、#11、#12）；`brand.py crosscheck`；`git diff refs/upstream-tags/v5.1.1 -- docs/requirements.md docs/design.md docs/tasks.md` 沒有差異。
- DEBUG 版錄音中一起用：截圖（`screenshot` 類的 DEBUG 指令或 `hotkey`）、定時停止、靜音、標記說話者；`state` 在錄音島開著時可以用。
- 使用者在電腦前：錄音島變擠後的樣子、截圖權限的系統詢問、匯出帶畫面（tasks UP51）。

## F15. 合併上游 5.5.0（F15，DF18、DF19）

照 `docs/fork/upstream-sync.md` §2.3：上游 2026-11-15 起又重寫了一次歷史（內容只差文件 4 行），用舊的 `edbd063`（重寫前的 v5.1.1，fork 已經合過）當 `--merge-base` 做 `merge-tree`，`commit-tree -p <fork> -p c7b8874d` 接回新的歷史。只合到 `v5.5.0`（MIT 的最後一版）；`8a677542`（改成 AGPL）以後的都不帶。

順序：文件 → F3 退場（在 5.1.2 的程式上先拿掉，可以單獨編譯，合併的衝突少 10 塊）→ 合併 → 修正 → 版本。

### F15.1 F3 退場（DF18）

- 刪 `Sources/Shiyin/Fork/Mute/`、`scripts/fork/f3-mute-check.py`；上游檔裡 F3 的接點全部拿掉（RecordingIsland、ShiyinApp、Recorder、RecordingWriter、GlobalHotKey（`register`／`unregister` 改回 private、handler 那行）、AppModel（選單列圖示、`mainWindowInFront` 改回 private）、IslandView、MenuBar、RecordingView），共 29 行。`ForkStartup`、`ForkDebug`（`hotkey mute`）、check.sh（F3 那項）跟著改。
- 設定搬移（`ForkStartup.install` → `ForkUpstream55.install`，`Fork/Upstream55/`，不加接點）：`muteHotKey` 是 false、而且還沒搬過（fork 自己的鍵 `maMuteHotKeyMigrated`）時，把上游的 `micHotKey` 設成 false；搬完記下，之後使用者在上游的設定打開就照上游。`muteHotKey` 本身留著不刪（降回 5.1.2 時照舊）。

### F15.2 暫停時即時轉錄的混音（DF18）

- 上游 §90：暫停時麥克風那一聲道寫 0，即時轉錄的混音照舊兩聲道平均，電腦聲音只剩一半大。
- `RecordingWriter` 寫檔後混音前 2 行接點：讀上游的 `micMuted`（同一把鎖），暫停中、兩聲道時 `onMix?(frames[1])`。檔案、正式轉錄不變。
- 驗證：雙聲道 `record-sim`，暫停中即時逐字稿照樣有字。

### F15.3 快捷鍵按鍵組合檢查

- 見 §F14.1 的 5.5.1 段。check.sh #7 改成上游暫停麥克風的 DEBUG 檢查（`scripts/fork/f15-micpause-check.py`：`micpause`、`hotkey mic` 切換，錄音檔那段左聲道是 0、電腦聲音照常、`mic_pauses` 兩筆、⌃⌥⌘M 只在錄音中註冊）；#8（F3 的提醒）拿掉。

### F15.4 藏起雲端（DF19）

- `AccountChooser.visibleRows`（引導、設定的帳號頁、舊用戶的彈窗共用）：上游那行後面 1 行接點把 `.cloud` 拿掉（`ForkCloud.hidden`，固定 true）。
- 帳號彈窗（R136.4）：`AppModel.promptAccountIfNeeded` 開頭 1 行接點，`ForkCloud.hidden` 時直接回去，不跳也不寫設定。原本打算在 `ForkStartup` 把 `accountPromptShown`、`accountPromptCloud` 設成 true（不用接點），DEBUG 實測主視窗的 `onAppear` 比 `AppModel.start()` 早判斷，彈窗照樣跳出來，改成接點（實作時發現）。DEBUG 的 `accountprompt`（直接打開彈窗）不受影響。
- 字串：引導、彈窗裡「拾音雲端即將推出」的說法用 `brand.json` 的 `phrases` 拿掉（中、簡、英）。其他「拾音雲端」的字串只在登入雲端後出現（藏起來之後到不了），`keep` 保留上游的名稱「拾音雲端」「Shiyin Cloud」，不換成「會議助手雲端」（會議助手沒有雲端，不能寫成自己的服務）。`AccountViews` 那句沒查翻譯表的 accessibilityHint 在藏起來的那一格裡，列進 `brand-allow.txt`。

### F15.5 分享、郵件文字裡的官網

- `brand.json` 的 `phrases`：「還沒有拾音：%@」（繁中、簡中）、「Don't have Shiyin yet? %@」「 Don't have Shiyin? %@」（英文）換成空字串。
- 格式碼檢查（§F7.2 `checked`）原本要求換前換後的格式碼一樣；拿掉型的 phrase 標 `"dropsFormat": true` 時，換後可以少掉那幾個格式碼（多的引數 `String(format:)` 不用）。沒標的照舊嚴格。
  - 少掉的只能是**實際命中的那幾個 phrase** 自己拿掉的格式碼：每個命中的 phrase 算 `from` 減 `to` 的格式碼差額（Counter），乘上命中次數加總，換後少掉的每一種都不能超過這個額度；句子裡其他的插值（例如「寄給 %@。還沒有拾音：%@」的收件人）少了就失敗（REV-UP55 P3-2）。
- `EmailDraft.body` 那句是長句的後半，拿掉後句尾是「。」／「.」。`ShareMailText.body` 那句是單獨一段，上游在前面接 `"\n\n"`：改寫那 1 行為 `Brand.paragraph(String(localized: …))`（`Fork/Upstream55/ForkUpstream55.swift` 的 extension；空字串時連空行都不加），內文最後不會多出空行（1 行接點）。
- `required` 檢查原本看「換完有沒有 `to`」，拿掉型的 phrase 看不出來：這幾條另外列 `absent`（換完不能再出現的字，例如「還沒有會議助手」「雲端即將推出」），上游改了句子、對不到就建置失敗（`brand-test.py` 有改壞句子的案例）。

### F15.6 分享的封包帶標記

- 見 §F-DB.3（`exportBundle(meetingId:)` 2 行，`export` 那 1 行拿掉）。

### F15.7 紀錄條列頁、元件複本

- 見 §F4.4 的 5.5.1 段。`ForkSubduedTimeButton` 多 `anchor`（上游 `TimeButton` 同樣加了）；上游 `PlayingRowBackground` 是 private，fork 照抄成 `ForkPlayingRowBackground`，條目（`NoteRow`）和待辦的事項欄都套上。
- 上游 `AutoSpeakerName` 改成自己畫的選單（`FloatingMenuDropdown`，R105.5）、名字灰字（R128.3）：fork 的兩個複本 `ForkTaggedSpeakerName`（F2）、`ForkAutoSpeakerName`（F12，選單最上面的依據改成 `.header`）照著改。
- 上游 `NotesSection` 加了卡片（`NotesCard`）、標題小一號，`ActionItemsTable` 的時間點改成靠右的一欄：F4 的 `ForkNotesSection`、`ForkActionItemsTable` 保留 F4 的排版（色條、條數、欄位順序），不帶卡片（使用者決定 F4 保留排版）。
- fork 的 `FlowLayout`（議題的「N 段」）跟上游 5.5 新加的同名，改名 `ForkFlowLayout`。

### F15.8 改名防呆和「用這段聲音認得他」

- 見 §F12 的 5.5.1 段。
- 重新轉錄後的自動重學保留 R130.2 的不學選擇：`learn_voice` 是 0 的不學、不改回 1（§F12.9 第 2 步，REV-UP55 P2-1）。

### F15.9 版本、說明

- Info.plist 5.5.1／37。Release 說明的「- 基於上游 拾音 5.5.0」後面再一行「- 基於上游 5.5.0（MIT 授權），不含上游 5.5.1 之後的改動」（英文「- Based on upstream 5.5.0 (MIT); upstream changes from 5.5.1 on are not included」）：開頭符合 `releaseNotes.appDrop`，`release-notes.py app` 一起拿掉，不用改程式。
- README 中英補 5.2～5.5 的功能（F13.5 的限制：不寫官網、雲端、Ko-fi、Windows）。

### F15.10 驗證

- 授權：`git merge-base HEAD refs/upstream-tags/v5.5.0` 是 `c7b8874d`、`git merge-base --is-ancestor 8a677542 HEAD` 失敗、`LICENSE` 是 MIT。
- `check.sh` 完整模式、`isolation-check`、`hotkey-id-check`、`check-fork-migrations`、`brand.py check-sources`／`crosscheck`、`brand-test.py`、`l10n.py check`；上游三份 docs 跟 `v5.5.0` 沒有差異。
- DEBUG 版（測試 bundle id、暫存 `SHIYIN_HOME`）：雙聲道 `record-sim` 中 `hotkey mic` 兩次（WAV 那段左聲道 0、`mic_pauses` 一筆、即時逐字稿照樣有字）、`hotkey screenshot`、`hotkey subtitle`；F2 匯出、匯入封包的標記；F12 擋下後 `learnVoice: false`；重新轉錄後自動重學保留 `learn_voice=0`（#16：manual／suggestion 不學、學之前剛好關掉、舊 pending 重試、重新勾選後照常學）；用 `muteHotKey=false` 的暫存設定網域啟動看 `micHotKey`；舊資料庫複本升級（v17～v24 後 fork 的表照舊）；`defaults read` 前後比對。

## F16. 聲紋學習照使用者的選擇（F16，DF20）

需求 F16.1～F16.11。只做 Mac。

依據：
- AN-voiceprint（盤點、probe）；
- REV-voiceprint（Codex 複審：方案 A 不可行）；
- REV-F16spec～REV4-F16spec（Codex 規格審查四輪）；
- 2026-12-01、2026-12-02 使用者決定。2026-12-02：保留改名視窗的保護；接點上限維持 100，超過要先整併既有接點，不提高上限。

**做法**：
- **原因前置**：每一次會寫聲紋的操作帶一個**有型別的原因**，在那筆寫入交易的**最前面**（還沒刪樣本、沒連人、沒寫旗標之前）用資料庫當下的值決定四件事。
- **重建一次做完**：重新轉錄、重新辨識在**同一筆重建交易**裡做完：新的說話者、沿用的名字、**標記套名**、每位的學／不學、**重用編號上不對應的舊樣本清掉**。
  - 只有「用標記的聲音學」這一步在交易之後（要等上游寫好說話者辨識的品質）。
  - 這一步拿著**這次重建的代號（UUID）**，每筆寫入前都核對，不是同一代就不動。
- **復原用附表**：復原、還原編輯前用 fork 的附表。附表的外鍵掛在上游的 `speaker_undo`／`meeting_edits` 父列；明確的拒絕在**發生時**就記到附表；升級時替既有的快照補上當時的拒絕。
- **上下文只活一次**：UI 的提交、防呆、待確認、重建交給後續步驟的資料，都是**這一次呼叫明確帶著**的值；全域表只當同步呼叫的作用域，用 `defer` 清，不當授權依據。
- 不用 TEMP 觸發器。

### F16.1 原因（`ForkVoiceLearn.Reason`，`Fork/Voiceprints/LearnGate.swift`）

| 原因 | 誰傳 | 意思 |
|---|---|---|
| `explicitOn` | 改名視窗：送出的勾選跟這次打開時顯示的不同，而且是勾上 | 使用者明確要學 |
| `explicitOff` | 改名視窗：使用者取消勾選；防呆「只改名」 | 使用者明確不學 |
| `suggestion` | 套用建議、全部套用（`source == "suggestion"`） | 照目前的旗標：1 照 R130.3 學；0 只改名、維持 0、不新增（DF22） |
| `suggestionStale` | 套用畫面上的「重新轉錄前的名字」建議，但它已經沒有有效的附表列（按下前剛失效） | 只接受名字，不學、旗標不變（§F16.3） |
| `suggestionDeclined` | 套用 F12.15「重新轉錄前的名字」建議，而那筆建議 `declined = 1`（不看 `speaker_hash`：缺 hash 不能當成同一人，也不能用來消除拒絕；REV3-F16spec 必改 4） | 只接受名字，不學（F16.5） |
| `reviewAnswer` | 待確認回答「不是，是某某」（`AppModel.swift:1933` 用 `ForkVoiceLearn.asReviewAnswer { … }` 包住這次改名） | 照目前的旗標：1 照 R130.3 學；0 只改名、維持 0（DF22） |
| `guardKeep(Reason)` | 防呆「仍要存」放行後的那次改名：用**擋下時記在 item 裡的原本原因**（下表的優先順序） | 依下表：可能是學、不學或沿用 |
| `keepShown` | 改名視窗**有顯示勾選而且沒動過** | 沿用資料庫當下的 `learn_voice`（視窗打開後資料庫改成 0，照 0） |
| `keepCurrent` | 沒有勾選框的入口：名字選單、「是別人」、「套用到」標記、改名視窗不顯示勾選（說話太短、沒有聲音特徵） | 沿用資料庫當下的 `learn_voice` |
| `tag(op:)` | 重建交易之後學標記的聲音，帶這次重建的 UUID（§F16.3） | 沿用；寫入前核對同一代 |
| `merge` | 合併說話者後的重學 | 沿用（旗標已在合併交易裡決定，§F16.4） |
| `rebuildInherit` | 重新辨識沿用名字的重學 | 沿用（旗標已在重建交易裡寫好；沒有第二次同名裁決） |
| `retranscribeRetry(expect)` | F12.15 存檔後的重學、啟動時重試；`expect` 含 pending 的 `op_id` | 第一步核對 pending 的 `op_id`、名字、來源、人物、聲音雜湊、`learn_voice == 1`、說話者存在；任何一項不合丟 `ForkRetranscribe.Stale`（整筆回滾，什麼都沒改） |

**UI 的提交帶著這一次的資料**（REV2-F16spec 必改 4）：
- 兩個改名視窗（`MeetingDetailView`、`TranscriptTab`）各加一個 `@State private var forkOpened: ForkVoiceLearn.Opened?`。
- 預填勾選的那一行改成 `ForkVoiceLearn.open(&forkOpened, detail, idx)`：
  - 回傳原本的預填值；
  - 把「會議 id、編號、顯示的值、新的開啟序號」寫進這個 view 自己的 `forkOpened`。
- 送出那一行（`MeetingDetailView.swift:235`、`TranscriptTab.swift:573`）改成 `ForkVoiceLearn.rename(model, idx, to:, learnVoice:, opened: forkOpened)`：
  - 「有顯示勾選」照畫面真正的條件：`learnable` **而且** `LearnVoiceToggle.shows(for: 送出時的名字)`（清空名字、預設名稱時勾選框會藏起來）。共用 helper 用這個條件分類，不只看 `learnable`。
  - 視窗有顯示勾選、會議和編號對得上 `forkOpened` → 送出的值跟顯示的相同是 `keepShown`，不同是 `explicitOn`／`explicitOff`；
  - 視窗沒顯示勾選（送出 nil）、或對不上 → `keepCurrent`。
- 決定好的原因在 `model.renameSpeaker` 這次呼叫期間放在同步上下文（綁會議、編號，`defer` 清）；`AppModel.swift:1882` 讀它。沒有就用 `keepCurrent`，例如選單、其他入口。
- 取消、關掉 popover 不送出，`forkOpened` 下次打開時換掉；不同的 view 各有自己的 `forkOpened`，不會互相讀到。

**防呆擋下時把原因放進 item**：
- `ForkVoiceGuard.Item` 多 `reason: Reason`，`holds()` 擋下時記下這次的原因。
- 放行時 `guardKeep(item.reason)`：

| item 記的原因 | 「仍要存」 | 「只改名」 |
|---|---|---|
| `explicitOn` | 學（改名視窗明確勾上） | `explicitOff` |
| `suggestion`、`reviewAnswer` | 照原因：目前 1 學（F15.8）、目前 0 只改名、維持 0（DF22） | `explicitOff` |
| `explicitOff` | 不學（照使用者在改名視窗的選擇） | `explicitOff` |
| `suggestionDeclined` | **不學**：來源是使用者以前拒絕過的說話者，「仍要存」只表示接受這個名字，不推翻那次拒絕。放行後重新核對時，就算那一筆換成可學的新列也不學（不因重新解析變可學） | `explicitOff` |
| `suggestionStale` | **維持 `suggestionStale`**：只處理名字，不改旗標、不新增樣本 | `explicitOff`（明確撤回） |
| `keepShown` | **`keepShown`**：改名視窗有顯示勾選、使用者沒動，「仍要存」只確認名字，寫入時沿用資料庫當下的旗標（0 照 0，不會變成學）（REV3-F16spec 必改 1） | `explicitOff` |
| `keepCurrent`（沒有勾選框） | **`keepCurrent`**：目前 1 → 存（F15.8，記「提醒過」）；目前 0 → 只改名、維持 0（DF22，2026-12-04 使用者決定；之前是 `explicitOn`，會把名字選單的「仍要存」當成打開） | `explicitOff` |

- **F12.15 建議經過防呆時帶著建議的身分**（REV5-F16spec、REV6-F16spec）：
  - 套用建議的三個入口（單筆、全部套用、待確認回答「是」）都經過上游 `renameSpeaker(source: "suggestion", learnVoice: true)`，開頭的既有接點是 `holds()`。
  - **有效性在改名寫入之前驗**：上游 `renameSpeaker` 先在 `AppModel.swift:1879` 提交 `db.renameSpeaker`，把一般名字的 `name_source` 寫成 `manual`（`AppDatabase.swift:1074–1077`），1882 才進學習。`present()` 只接受 `default`／`voiceprint`，所以不能在學習 writer 裡照 `present()` 判斷，否則本次改名自己就讓建議「失效」（REV6-F16spec）。
  - `holds()` 進來時（還沒有任何改名寫入），若畫面上這一項是「重新轉錄前的名字」：
    1. 讀 `ma_retranscribe_suggestion` 這場這位的列，跟**畫面上那一項**配對：名字、原因相同，而且列的 `sid` 等於畫面載入時記下的 `sid`（`present()` 放進畫面項時一起帶 `sid`）。點擊前已換列（同場同編號同名但 `sid` 不同）→ 不配對，當成失效。
    2. 照 `present()` 的規則驗**顯示資格**：說話者是 `default`／`voiceprint`、說話者的建議欄仍是這一筆、聲音雜湊相同（沒有 hash 時比整場指紋）。
    3. 發一張**核對票**：`sid`、原因（`suggestion`／`suggestionDeclined`）、說話者的聲音雜湊（沒有 hash 時是整場指紋）、本次改名之後**預期的列狀態**：名字是這個建議名、`name_source = 'manual'`（上游 `db.renameSpeaker` 對一般名字寫的值）。
    4. 驗不過、或舊列沒有 `sid`（升級前的舊列，migration 沒補到時）→ 票上的原因是 `suggestionStale`（保守）。
  - 沒被擋下：票放進這次呼叫的上下文，`AppModel.swift:1882` 的 `currentReason` 讀它。
  - 被擋下：票存進 `ForkVoiceGuard.Item`。放行時，`renameSpeaker` 再次進入 `holds()`（放行分支，改名寫入之前），**用 item 的 `sid` 重新驗一次顯示資格、換一張新票**：驗不過就變成 `suggestionStale`；原本是 `suggestionDeclined` 的，新票也一律是 `suggestionDeclined`。
  - **學習 writer 比票**（`ForkVoiceLearn.learn` 第 2 步，寫旗標或樣本之前），原因是 `suggestion` 時：
    - 同一個 `sid` 的列還在；
    - 說話者的聲音雜湊（或整場指紋）等於票上的；
    - 說話者的名字、`name_source` 等於票上「本次改名預期的列狀態」。這一條把本次改名造成的 `manual` 跟外部撤換分開。
    - 說話者的建議欄仍是本次綁定的那一筆：建議名相同、時間空、原因等於發票時的「重新轉錄前的名字」（上游在學習之後才清建議欄；REV-F16impl P2-4）。
    - 發票時也比畫面上那一項的身分（sid）和資料庫現行建議的原因、時間；同名但已換成 AI／聲紋建議、或畫面上沒有 sid 的「重新轉錄前的名字」（升級前的舊列）都是 `suggestionStale`。
    - 都符合 → 照 `suggestion` 學（依門檻新增樣本、記來源）；
    - 任何一項不符（失效、同名換列、外部重建換了聲音、別人又改了名字）→ `suggestionStale`：只處理名字，不改旗標、不新增樣本；
    - 原本就是 `suggestionDeclined` → 一律不學。
  - 一般的 AI 建議、聲紋建議（不是「重新轉錄前的名字」）照原本的 `suggestion` 路徑，不發票。
  - 不加接點：`holds()`、`currentReason`（1882）、`learn` 都是既有或已列的接點。
- 放行的上下文和 `asReviewAnswer` 都是同步呼叫的作用域：綁會議、編號，進入時設定，`defer` 清；`holds()` 進來先清掉上一個。`perform` 是同步的（`AppModel.swift:2536`）。
- `ForkVoiceSources.intents`（`noteNaming`／`noteTagging`／`takeIntent`）只留給上游舊路徑（§F16.7）。

### F16.2 決策：交易最前面決定四件事

`ForkVoiceLearn.learn(_ app:, meetingId:, idx:, name:, source:, reason:)` 一筆 `pool.write`，順序：

1. 讀這位說話者。`retranscribeRetry`、`tag(op:)` 讀不到就分別丟 `Stale`、略過；其他原因讀不到就結束、不改任何東西，回傳 `.noSpeaker`（呼叫的人照實處理，不當成功）。
2. 帶代號的原因先核對：
   - `retranscribeRetry`：核對 expect，不合丟 `Stale`。
   - `tag(op:)`：`ma_voice_rebuild` 這場那列的 `op_id` 等於 op、說話者指紋等於紀錄、這位的名字、`name_source = 'tag'`、`learn_voice = 1`、人物都等於重建時記在 `tag_learn_json` 的。不合就略過，什麼都不改。
3. 用「全域開關、這列的 `learn_voice`、原因、名字是否預設」決定：**人物連結**（重新連／保留／清掉）、**刪舊樣本**（這場這位）、**旗標**（0／1／不變）、**可不可以新增樣本**。
4. 照決定：刪樣本 → 連人（預設名稱：清 `person_id`、`deleteOrphanPeople`）→ `UPDATE speakers SET person_id, name_source, learn_voice`。
5. 不是 `retranscribeRetry` 時：`ForkRetranscribe.supersede`，F12.15 pending 裡這位的項目失效（同 5.5.1）。
6. 明確的拒絕（`explicitOff`、`guardKeep` 結果是不學、`suggestionDeclined`）：呼叫 `ForkVoiceLearn.noteRejection`（§F16.4）。明確打開（`explicitOn`；`suggestion`、`reviewAnswer` 只在寫入後的旗標是 1 時）拿掉同一位的紀錄。沿用（`keepShown`、`keepCurrent`、`suggestionStale`）不記成新的拒絕，沿用 1 也不清任何拒絕紀錄。
7. 可以新增時，先看品質：
   - **F2.9 合併風險**：這列的 `name_source` 是 `tag`（不只看原因；涵蓋 `source == tag` 的合併重學），而且這場 `mayHaveMergedSpeakers` → 不存。
   - 其他（8 秒、有聲紋、> 0.95 重複、每人 30 份淘汰）由上游共用的 `storeVoiceprint` 做，不複製。
   - 透過接點 `AppDatabase.forkStoreVoiceprint(db, …) -> Int64?` 呼叫它，回傳**實際插入的 id**：
     - 呼叫前、後讀 `sqlite_sequence` 裡 `voiceprints` 的 `seq`。`voiceprints.id` 是 AUTOINCREMENT，每次 INSERT 一定把 seq 推到新的 id；整個資料庫還沒有過聲紋時沒有這一列，當成 0。
     - 有增加：新的 seq 就是插入的 id，並**回查**那一列的場、編號、人物相符，不符就丟錯回滾。
     - 沒增加：就是沒存（太短、重複、沒有聲紋）。
   - 有 id 才在同一筆交易寫 `ma_voiceprint_source`（F16.10）。寫來源失敗就丟錯，整筆回滾（連樣本一起，不留沒有來源的新樣本）。`merge` 時另外把 id 記進復原附表（§F16.4）。

決策表（「目前」＝第 1 步讀到的 `learn_voice`）：

| 原因 | 全域開：連結／刪舊／旗標／新增 | 全域關：連結／刪舊／旗標／新增 | 全域關時實際會走到嗎 |
|---|---|---|---|
| `explicitOn`、`guardKeep`（結果是 `explicitOn`） | 重新連／刪／1／可以 | 保留／不刪／1／不行 | 不會：上游改名在全域關時不呼叫學習（`AppModel.swift:1881`）；這一欄是整體的保證 |
| `suggestion`、`reviewAnswer`（DF22） | 重新連／刪／不變／目前是 1 才可以 | 保留／不刪／不變／不行 | 同上 |
| `explicitOff`、`guardKeep`（結果是不學）、`suggestionDeclined` | 重新連／刪／0／不行 | 保留／不刪／0／不行 | 同上 |
| `keepShown`、`keepCurrent` | 重新連／刪／不變／目前是 1 才可以 | 保留／不刪／不變／不行 | 同上 |
| `suggestionStale` | 重新連／刪／不變／不行 | 保留／不刪／不變／不行 | 同上 |
| `tag(op:)` | 核對同代 → 重新連／刪／不變／是 1 而且通過 F2.9 才可以 | — | 不會：交易後的學習先看開關（§F16.3） |
| `merge` | 重新連／刪／不變／是 1 而且通過 F2.9 才可以 | — | 不會：上游合併重學有 `if AppSettings.voiceprints`（`AppModel.swift:1515`）；旗標在合併交易裡照樣決定 |
| `rebuildInherit` | 重新連／刪／不變／是 1 才可以 | 保留／不刪／不變／不行 | **會**：重新辨識的沿用迴圈沒看開關（上游 `JobRunner.swift:598–602`） |
| `retranscribeRetry` | 核對 → 重新連／刪／不變／可以 | — | 不會：`ForkRetranscribe.after` 先看開關 |
| 名字是預設（任何原因） | 清連結／刪／不變／不行 | 清連結／刪／不變／不行 | 不會（同第一列） |

**不變量**：
- `learn_voice = 0` 的說話者，那場那位沒有聲紋（合併、復原、重建、刪除並不再學都照這條刪）。
- 全域關閉的任何操作，**不產生新的聲紋 id**（驗收查新增的 id，不只看總數）。

### F16.3 重建：同一筆交易做完名字、旗標、標記、舊樣本

**為什麼可以在同一筆交易**：
- 上游重建說話者的交易已經有段落（重新轉錄：新段落；重新辨識：同一筆交易先更新段落的說話者）、標記表、新說話者。
- 套標記要的 `SpeakerTagging.names(for:in:candidates:)` 只看段落、標記和還是預設名稱的說話者，不需要說話者辨識的品質。
- 品質（`speaker_check`）由上游在交易**之後**寫（`setSpeakerCheck`），只影響「存不存」（F2.9）。

**重新轉錄**（上游 `saveTranscript`）：
- 既有接點 `ForkRetranscribe.named` 讀舊說話者、算舊新對應（F12.15 的聲音對應、照編號退路），另外記下每位舊說話者的學／不學、名字、人物、聲音雜湊。
- 新的接點放在插入新說話者的迴圈之後：`try ForkVoiceLearn.rebuilt(db, meetingId, kind: .retranscribe)`。在同一筆交易裡：
  1. **沿用的名字**：上游已照 `named` 帶 `learnVoice`，不重算。
  2. **套標記**：還是預設名稱的新說話者照標記改名（`name_source = 'tag'`）。原本的 `applySpeakerTags` 搬進 `ForkVoiceLearn.applyTagsInRebuild`，這裡、重新辨識、DEBUG 共用。旗標規則：
     - 舊說話者裡**同一個標記名字**（不分大小寫，Swift `lowercased()`）任何一位是 0 → 0；否則 1。
     - 標記的名字就是那個人的身分。同名多位、有一位不學 → 不學（Q7 保守）。
  3. **清掉重用編號上的舊樣本**（REV2-F16spec 必改 1）：上游 `saveTranscript` 不刪這場的聲紋。所以對每個新編號 `idx`，這場 `speaker_idx = idx` 的聲紋只有在下面都成立時才保留，否則刪除（來源紀錄由外鍵一起刪）：
     - 新說話者是從**同一個舊編號 `idx`** 沿用的（`named` 的結果裡，新 `idx` 對到的舊說話者 `idx` 相同）；
     - 新的 `learn_voice = 1`；
     - 樣本的 `person_id` 等於新說話者的 `person_id`（不是 NULL）。
     - 任何新的 0 都不得留下同場同編號的舊樣本（不變量）。
     - 舊編號沒有被重用（新的人數變少）的樣本照上游留著（同 F12.15 的現況）。
     - 對到其他編號的沿用，由 F12.15 的 `after` 用新聲音重學。
  4. **沒對上的舊名字**（F12.15 的 unmatched）：不學的，`Payload.Unmatched.declined = true`；`after` 第 3 步寫建議時寫進 `ma_retranscribe_suggestion.declined`，並記建議的名字、`speaker_hash`（這位說話者現在的聲音雜湊）。
  5. **操作紀錄**：寫 `ma_voice_rebuild`（一場一列，取代上一列）：
     - `op_id`：新的 UUID；
     - `kind`；
     - `fingerprint`：重建後的說話者指紋，同 F12.15；
     - `tag_learn_json`：這次套上標記、而且旗標是 1 的 `[{idx, name, personId}]`。
     - `ma_retranscribe_pending.op_id` 也寫同一個 UUID（`named` 在同一筆交易寫 pending）。
     - 取代上一列等於讓上一代失效：上一代還沒學的標記不再學（只會少學）。
  6. **回執：這次操作的 `job_id`＋工作的 `started_at`**（REV4-F16spec 必改 1；REV-F16impl P2-2 加開始時間：同一個 job id 重啟重跑、舊列沒清掉時也認不到）。不用「目前那一格」的交棒（同一個 pool、同一場的兩次操作分不出來）。
     - 寫 `ma_voice_rebuild` 時同時寫 `job_id`：同一筆交易裡讀 `jobs` 表裡這場**正在執行**（`status = 'running'`）、種類是 transcribe／rediarize 的那一筆的 id。剛好一筆才寫；0 筆（封包、逐字稿匯入）或好幾筆就寫 NULL。
     - DEBUG 的模擬入口（`mavoice retranscribe`、`applytags`）沒有工作列：用 `ForkVoiceRebuild.withDebugReceipt(app, meetingId) { receipt in … }` 包住，**每次呼叫給一個新的負數 token**（存檔失敗時完成流程也只帶自己的 token，認不到前一次的列；REV-F16impl P2-2）。鍵是那個資料庫的寫入連線＋場，作用域內有效，`defer` 清。
     - 交易提交才有這一列，所以「提交後才成功」由資料庫保證；回滾就沒有這一代的列。
     - 完成流程的兩個既有接點（`JobRunner.swift:511`、`595`，`ForkSpeakerTags.afterTranscription`）改成**顯式帶回自己的回執** `afterTranscription(db, job.meetingId, job: job.id)`。改既有的接點行，不增行。
     - 用回執取代上一版的交棒：
       - A 存檔成功、`setSpeakerCheck` 丟錯、A 沒有完成；B 存檔回滾，DEBUG 的 catch 仍呼叫完成 → B 帶的是 B 的回執，資料庫的列是 A 的 → 不做事，A 的列、pending、樣本、來源都不動。
       - A、B 都提交後才送 A 的回呼 → 資料庫的列已經是 B 的，A 帶 A 的回執對不上 → 不做事；B 自己的回呼照常。
       - 未配對的匯入（`job_id` NULL）：沒有任何完成流程的回執等於 NULL，不會被認領；下一次重建取代它，或啟動時 `resumeRebuilds` 清掉。
     - 工作當掉後重開：上游把 running 改回 queued 再跑同一個 job id；`resumeRebuilds` 先清掉舊列，重跑時寫新的 UUID 和同一個 job id，完成流程對得上新的那一代。
     - 清舊列失敗（DEBUG 啟動參數 `-maDebugFailResume YES` 注入）：列留著，但重開後的程序沒有那一代的嘗試代號，任何回呼（含舊工作的回執）都認不到，標記不學；F12.15 照樣由 `retryAll` 處理；下一次啟動再清。上游第二次當掉把工作標成失敗、不再重排（D26），同樣不學。

**暫存的分域**（REV-F16impl P2-1、REV2-F16impl P2-1）：
- `named` 交給 `rebuilt` 的舊說話者用「寫入連線＋場」當鍵，交易提交或回滾時一定清掉。
- 繼承作用域用「AppDatabase＋場」當鍵，帶世代（UUID）和開啟時這次工作的回執。`openInherit` 把「鍵＋世代」放在**呼叫它的執行緒**上；`inheritCandidates`、`noteInherit` 只寫進這個執行緒持有、世代相同的那一個，不看任何全域的「目前作用域」。上游從 568 到 584、631 是同一段同步程式（中間沒有 await），一定在同一個執行緒；別的執行緒（另一個 pool 的工作、GoldenDump 直接呼叫 `inheritNames`）拿不到。
- 中途出錯沒走到 `before`：同一個執行緒下一次 `openInherit` 先清掉前一個；`before` 也要求作用域的回執等於 writer 當下的回執，工作失敗留下的作用域認不到。
- DEBUG 回執用「寫入連線＋場」。兩個 pool 的同一個 meeting id 不會互相讀到。繼承候選的旗標一律用 writer 裡當下的列。
- 驗證：`scripts/fork/f16-scope-check.py`（不開 app，`VoiceScopeCheck.swift` 跟替身一起編；`--rev` 換修正前的 VoiceRebuild.swift 會失敗），app 裡同一份檢查在 `malearn pools`。

**嘗試代號**（REV2-F16impl 建議項、REV3-F16impl P2、REV4-F16impl P2-1／P2-2）：`started_at` 只到秒，同一個 job id 同一秒重跑時回執相同，光比回執和資料庫的列分不出是哪一次。所以每一次重建**一開始**配發一個程序內唯一的 UUID：
- 配發的位置：writer 交易最前面的 `capture`（重新轉錄）、`before`（重新辨識）。沒有舊說話者的首次轉錄、匯入不會經過 `capture`，改在 `rebuilt` 一開始配發（REV4-F16impl P2-2）。
- writer 那一份：寫 `ma_voice_rebuild` 時綁上，提交後登記「(op_id, 嘗試代號)」（寫入連線＋場）；下一次重建開始就清掉。交易回滾時（含還沒走到寫操作紀錄）writer 這一份和呼叫端那一份都拿掉。
- 呼叫端那一份：放進執行這次重建的執行緒上的**排隊**（不是單一格），帶著開始時讀到的回執。GRDB 的同步 `write` 在呼叫端的執行緒上跑區塊（`dispatch_sync` 的行為），上游從存檔到回呼（`afterTranscription`）是同一段同步程式、沒有 await。
- 回呼照自己的回執，從排隊取**同一個鍵、同一個回執裡最早**的那一個（同一個鍵排在它前面、沒有回呼的別次一起丟掉）。同一個執行緒、同一個 job id、同一秒的兩次，照開始的先後各拿各的：先送 A 的回呼拿到 A 的代號，跟提交的 B 對不上，不動 B 的列、pending、樣本、來源；B 自己的回呼才認領（REV4-F16impl P2-1）。
- 認領：回執相符，而且登記的 op_id 是資料庫這一列的、嘗試代號等於回呼拿到的那一個，才認領並消耗。
- 拿不到代號（區塊不在呼叫端的執行緒上跑、或之前沒有開始過）一律不認領：標記不學，F12.15 交給啟動時的復原入口，不會學錯。
- 限制：靠「回呼的順序跟開始的順序相同」分辨同一個回執的兩次。上游存檔和回呼之間沒有 await，所以同一個執行緒上不會反過來；回滾的那一次（上游丟錯）不送回呼。
- 重開 app 就沒有（佇列由啟動時的 `resume` 清）。DEBUG 的 `mavoice complete <會議> <回執> [嘗試代號]` 可以明確帶某一次的代號。

**重新辨識**（上游 `reassignSpeakers`，本來就先刪整場的聲紋）：
- 刪舊說話者**之前**：`let forkRebuild = try ForkVoiceLearn.beforeRebuild(db, meetingId, inherited: inherited)`，讀舊說話者的學／不學。
- 插完新說話者**之後**：`try ForkVoiceLearn.afterRebuild(db, meetingId, forkRebuild)`，在同一筆交易裡：
  1. **沿用的名字**：照**上游實際算出的繼承舊編號**寫旗標。舊編號的傳遞方式（REV2-F16spec 必改 4）：
     - **開啟作用域**：`JobRunner.swift:568` 的 `let old = try db.speakers(job.meetingId)` 改成 `let old = try ForkVoiceLearn.openInherit(db, job.meetingId)`（回傳同樣的說話者）。它記下「這個資料庫、這場、完整舊說話者的指紋」，並清掉這場之前的作用域（重開、上次失敗留下的）。
     - **記錄**：
       - 既有接點 `JobRunner.swift:631`（`let named = …   // MA-FORK(F2)`）改成經過 `ForkVoiceLearn.inheritCandidates(old)`：回傳原本的字典；只有這場有開啟的作用域、而且傳進來的完整 `old` 指紋等於作用域記的指紋時，才把具名舊說話者記進作用域。
       - 手動句子另立編號的 `o`：併進既有接點 `JobRunner.swift:584` 的 `if` 條件（多一個回傳 true 的 `ForkVoiceLearn.noteInherit(speaker, new: next)`），585 的上游指派不動。
     - **`top.key`（646）不改**：`beforeRebuild` 用作用域裡的具名舊說話者，找「`(name, source, personId)` 跟 `inherited[new]` 完全相同」的那一位。上游 646 就是從那一位複製這三欄，所以唯一相符時就是實際的舊編號。有好幾位完全相同（同名、同來源、同人物，等於同一個人）時，任一位是 0 就 0。
     - **讀取**：`beforeRebuild` 只認同一個資料庫、同一場、指紋等於這一刻資料庫裡舊說話者的作用域，只取這次 `inherited` 的鍵，讀完關掉作用域。
     - **隔離**：GoldenDump 直接呼叫 `inheritNames`，但沒有 `openInherit`，什麼都不記；另一個 pool 的同一個 meeting id 因為資料庫識別、指紋不同，也不會混到。
     - **失敗、重開**：作用域在下一次 `openInherit` 時清掉；app 重開後沒有作用域（只在記憶體），`beforeRebuild` 照退路處理。
     - 有舊編號 → 用那一位的旗標。
     - 沒有（例如 DEBUG 直接呼叫）→ 退回同名＋同人物（人物可能是 NULL，不能單獨當身分），再退回同場同名任何一位是 0 就 0。
     - 自動帶入（`voiceprint`）的沿用也照這條（N3）。
  2. **套標記**：`applyTagsInRebuild`，同重新轉錄的第 2 步。
  3. 舊樣本：上游已刪整場的，不用再清。
  4. **操作紀錄、回執**：同重新轉錄的第 5、6 步（`kind = rediarize`）。
- 之後上游的重學迴圈（`JobRunner.swift:598–602`，5 行）換成一行 `try ForkVoiceLearn.relearnInherited(db, job.meetingId, inherited: inherited)`：
  - 每位用 `.rebuildInherit`，旗標以重建交易寫好的為唯一依據；
  - 拿掉上游 `declined` 的第二次同名裁決。

**交易之後學標記的聲音**（`JobRunner.swift:511`、`595` 的既有接點 `ForkSpeakerTags.afterTranscription`，內容改寫，不加行）：
1. 讀這場的 `ma_voice_rebuild`：`job_id` 要等於呼叫者帶回的回執（`job.id`，或 DEBUG 的 token），拿它的 `op_id` 當這次的代號。對不上或沒有列 → 這次什麼都不學、F12.15 也不做（交給啟動時的復原入口），結束；**不認領、不刪別次的列**。
2. 全域關閉 → 不學，跳到第 4 步。
3. 對 `tag_learn_json` 的每一位，呼叫 `learn(… reason: .tag(op:))`。每一筆寫入都照 §F16.2 第 2 步核對同代和候選：
   - 同代：`op_id`、指紋；
   - 候選：名字、來源、旗標、人物。
   - F2.9 用上游剛寫的 `speaker_check`。
4. `DELETE FROM ma_voice_rebuild WHERE meeting_id = ? AND op_id = ?`：**同代才消耗**，舊代不會動到新代的紀錄、樣本或來源。
5. 接著做 F12.15 的 `after(app, meetingId, op:)`，**傳入第 1 步用回執取得的 UUID**（下面）。

**跨重啟**：
- 名字、旗標、套標、舊樣本清理都已經跟重建一起提交，**不學的選擇不會因為結束而遺失**。
- `ForkStartup.install` 呼叫 `ForkVoiceLearn.resumeRebuilds`：
  - **只處理標記的學習佇列**：留下來的 `ma_voice_rebuild` 一律不學（交易之後的品質是否已寫入無法確認），用 `op_id` 條件刪掉，記 log；
  - 結果最多是少學一次標記的聲音。
- 重新轉錄留下的 F12.15 pending 是**另一條學習路徑**，照舊由 `ForkRetranscribe.retryAll` 接回，用下面的同代規則，並另外驗證（§F16.9 案例 5）。

**F12.15 的同代核對**（REV2-F16spec 必改 2、REV3-F16spec 必改 3）：
- **正常完成和復原分開**：
  - 正常完成（`afterTranscription`）呼叫 `after(app, meetingId, op: 回執對到的 UUID)`。pending 的 `op_id` 不等於它、或沒有 pending → 直接結束，不認領別代。UUID 條件的寫入、刪除照舊保留。
  - 只有**復原入口**（啟動時的 `retryAll`）可以認領「目前」的 pending：讀它的 `op_id` 當這次的代號。`op_id` 是 NULL（降版後舊程式寫的）時，在認領的交易裡先補新的 UUID 再做。
  - DEBUG `mavoice retranscribe` 存檔失敗時沒有這一代的列，之後的完成流程帶自己的 token 對不上，不做事。
- **重新辨識讓舊的重新轉錄 pending 失效**：`afterRebuild`（重新辨識的重建交易）刪掉這場的 `ma_retranscribe_pending`，即使分群指紋相同。
- **每筆重學確認這一項仍在本代**：`retranscribeRetry` 的核對多一條「pending 的 `op_id` 等於 expect 的，而且這位的項目還在 payload 的 `mapped` 裡」。`supersede` 只拿掉一位、保留 UUID，被拿掉的那位不能再學。
- `ma_retranscribe_pending` 加 `op_id`（`named` 寫入時用這次重建的 UUID）。
- 不再用 `(fingerprint, created_at)` 當代號：指紋只有編號和向量，時間只到秒。
- 每一步核對 `op_id`：
  - `after` 一開始讀 pending 的 `op_id`；
  - 第 1 步（刪對不上的舊樣本）、第 2 步（重學，`retranscribeRetry` 的 expect 帶 `op_id`）、第 3 步（存建議、消耗）的每一筆交易，開頭都核對 pending 仍是這個 `op_id`，不是就停；
  - 第 3 步改成 `DELETE … WHERE meeting_id = ? AND op_id = ?`。
- 會改 pending 的地方：
  - `supersede` 改 payload，`op_id` 不變；
  - 編輯會議的快照存 `op_id`；**還原時給新的 `op_id`**（還原算新的一代，還原前開始的 `after` 不能消耗它）；
  - 分割、裁切、合併照舊讓 pending 失效。
- 升級時，既有 pending 補隨機 UUID。

**建議的 `declined` 一路傳遞**：
- `ForkRetranscribe.EditSnapshot.Suggestion` 多 `declined: Bool?`（舊快照 nil＝false）；
- 編輯會議的快照、還原（`restore` 的 INSERT）都帶這一欄。
- 套用時：建議列的 `declined = 1` 就一律 `suggestionDeclined`（不看 hash）。寫建議時目標沒有有效聲音的，`declined` 照樣寫；不因為缺 hash 退成一般建議。

**建議撤下時，畫面、說話者列、附表一起處理**（REV4-F16spec 必改 2；都在既有的 fork 路徑，不加接點）：
- `present()`（既有接點 `ForkVoiceScores.annotate`，在 `loadSpeakers` 之後）判斷某筆 F12.15 建議失效（有 hash 時雜湊不合；沒有 hash 時整場指紋不合；說話者已改名）時，在同一筆寫入裡：
  1. 刪附表那一列；
  2. 清這位說話者的 `suggested_name`、`suggestion_reason`、`suggestion_time`，**只有在**它們仍是這一筆建議（名字相同、原因是 `isRetranscribeSuggestion` 認得的「重新轉錄前的名字」）時才清；後來的聲紋建議、AI 建議不動；
  3. 從這次載入的 `detail.speakerSuggestions` 拿掉這一項（`present` 拿到的是 `inout detail`），畫面上不再出現可以按的舊項。
- **已顯示的舊項在按下時才失效**（例如畫面還沒重新載入）：
  - 套用建議走改名，原因在 `currentReason` 決定（§F16.1）。`source == "suggestion"`、畫面上的原因是「重新轉錄前的名字」，但找不到有效的附表列 → 原因是 `suggestionStale`：只接受名字，不新增樣本、旗標不變。
  - 不會退成一般 `suggestion`（那會寫 1 並學）。
  - `suggestionStale` 跟 `keepCurrent` 一樣走決策表的「不變」那一列，但**新增一律不行**。

**分割時轉移建議與拒絕**（既有接點 `ForkSpeakerTags.split` → `ForkRetranscribe.split`，在上游複製說話者之後）：
- 上游把整筆說話者（含建議欄）複製到新的那場，再清掉兩邊沒有句子的說話者（全部句子都移到新場時，原場那一列已經被刪）。fork 對新場每一位帶著「重新轉錄前的名字」建議的說話者，用**分割前的來源**（兩場的聯集；只在新場的就是那一筆複本）核對（REV-F16impl P2-3）：
  - 舊場同編號有附表列、名字相同、而且這位是同一位（舊場、新場的列是上游剛複製的同一筆：編號、名字、聲音雜湊都相同，雜湊可以都是 NULL，因為是同一筆資料的複本）→ 把附表列複製到新場（含 `declined`），`fingerprint` 換成**新場**的說話者指紋，`speaker_hash` 照舊。
  - 證實不了（舊場沒有附表列、名字不同、新場那位不是複本）→ 清掉新場這位的建議欄（同上：只清仍是這一筆的），不留可套用的名字。
- 舊場照 `present()` 的規則（舊場的指紋也因為分割變了 → 沒有 hash 的那些失效、撤下；這是既有行為，只是現在連畫面和說話者列一起清）。

**名字沒沿用時保守保留「不學」**（KEEP0，2026-12-04 使用者決定，DF21；AMI-VP2 觀察 1）：
- 問題：重新辨識讓分群改變（拆成兩群、兩群合成一群）時，上游 §23.3 的名字沿用（≥ 60%、而且是那位舊說話者最大的去向）不成立的新說話者拿預設名、旗標 1；之後改回原名又沒取消勾選，就會學到曾拒絕的聲音。
- 範圍：只看重建後**還是預設名稱**、這次沒有沿用名字的新說話者。名字沿用的（含手動句子另立而且沿用了名字的那群：它在 `inherited`，`before.flags` 有它）、標記套上的照原本的規則，不受這條影響。**手動句子另立、沒有沿用名字的預設名群也是候選**（2026-12-04 使用者決定，REV-KEEP0 P2-2）：上游 `JobRunner.swift:575–590` 對沒有對應的舊說話者另立 `extra[o]`，名字來源是 `default`／`tag` 時不進 `inherited`，那群的句子全部來自舊說話者 o，o 是 0 時照下面的時間規則記成 0。只會把 1 改成 0，不會把 0 改成 1。全域開關不影響（旗標是使用者的選擇，全域關也照寫）。
- **重新辨識**（`before` 在上游更新段落之前讀舊的句子→說話者；`after` 在套完標記之後）：
  - 比較基準：同一批 `final` 句子（同一個 id），每句的時間（end − start）從舊說話者算到新說話者；沒有舊說話者的句子算進新說話者的總時間、不算「不學」。
  - 新說話者 n 的「不學時間」＝ 來自**旗標 0 的舊說話者**的時間加總（好幾位 0 的合計）；`不學時間 / n 的總時間 > 0.5`（嚴格過半），而且 `不學時間 ≥ 8 秒` → n 記成 0。
  - 8 秒＝上游存聲紋的最短說話時間（`voiceprintMinimumSeconds`）：不到 8 秒的那一點點不足以代表那個人的聲音，也擋掉短句雜訊、手動另立的一兩句；過半是使用者決定的起點（不到一半就是別人佔多數，記 0 反而擋掉別人）。
- **重新轉錄**：上游的 `saveTranscript` 在 fork 的第一個接點（`named`）之前就刪掉舊句子，交易裡讀不到舊的句子→說話者，用時間比對要多一行上游接點（會到 100）。所以改用聲音（同 F12.15 的對應方式）：
  - 新說話者 n 沒有被聲音對應到（`mapping` 沒有它）、還是預設名稱、說話至少 8 秒、向量有效；
  - n 的聲音跟所有有效的舊說話者比，最像的那一位旗標是 0，而且相似度 ≥ 0.80（F12.15 的「同一個聲音」門檻 `voiceThreshold`）→ n 記成 0。
  - 最高分有好幾位同分時，只要同分裡有旗標 0 的就算最像的是 0（保守，跟舊說話者的讀取順序無關；REV-KEEP0 P3-1）。
  - 2026-12-07 使用者確認：重新轉錄用聲音（不用時間比對），門檻照上面（重新辨識：時間嚴格 > 0.5 而且不學時間 ≥ 8 秒；重新轉錄：相似度 ≥ 0.80），不為了時間比對增加第 100 個上游接點（DF21）。
- 先後：名字沿用的旗標（`before.flags`）→ 標記套名（`applyTagsInRebuild`）→ KEEP0（只看還是預設名稱的）→ 操作紀錄。KEEP0 記 0 的那位：這場的聲紋樣本一起刪（不變量），不進標記學習的候選。
- 不影響：說話者復原（上游重建時本來就清 `speaker_undo`）、F12.15 pending（mapped 只有沿用名字的，KEEP0 不碰；對不上的名字建議套用時照建議的規則；KEEP0 記 0 的那位套用任何建議、回答待確認都只改名、維持 0，DF22）、別場會議。
- 之後改名：旗標 0 的那位，名字選單、改名視窗沒動勾選（`keepCurrent`、`keepShown`）、套用建議、待確認回答、防呆「仍要存」（不是改名視窗明確勾上時）都照 0 不學；改名視窗明確勾上（`explicitOn`）才學（DF22）。人物頁「用這場的聲音認他」照 F16.1 的例外，仍能打開（2026-12-07 使用者確認）。
- 純函式 `ForkVoiceRebuild.keepDeclinedByTime`、`keepDeclinedByVoice` 由 `f16-scope-check.py` 直接驗（含失效對照），app 裡由 #17 的合成分群驗。

**DEBUG `applytags`**（`AppModel+SpeakerTags.swift:142–147`）：
- 改成呼叫 `ForkVoiceLearn.debugReapplyTags(db, meetingId)`。
- 一筆交易：先讀標記帶入的說話者（含旗標），再把名字回到預設，再用 `applyTagsInRebuild` 套名、寫旗標、寫 `ma_voice_rebuild`（DEBUG token 當回執）；之後帶同一個 token 照「交易之後學標記的聲音」那一套學。
- 跟正式路徑共用同一個 helper，不保留直接呼叫上游學習的繞路。

### F16.4 合併、復原、改名、刪單份、人物頁的交易順序

**「同一位」的判斷**（REV2-F16spec 必改 3；REV3-F16spec：全 F16 只用這一條，requirements F16.4、F16.8 與這裡一致）：
- 聲音雜湊相同**而且不是空的**（`voiceHash(nil)` 是 nil，不算身分）；或
- 同編號、同名、`person_id` 相同而且不是 NULL。
- 兩個都沒有時不算同一位。
- 一位要比對的人同時對到好幾位候選、而且候選的旗標不一致 → 判成無法確定，取 0（不任取一位的 1）。

**合併說話者**（上游 `mergeSpeakers` 的 writer，已取得 `a`（目標）、`b`（來源））：
- 寫完合併的聲紋那一行後加接點 `try ForkVoiceLearn.merged(db, meetingId, into: a, from: b)`：
  - 目標旗標 = `a.learnVoice && b.learnVoice`；結果是 0 就刪目標這場的聲紋；
  - 在**這次合併的復原附表**（剛在同一筆交易寫的）記 `merge_from`、`merge_into`、合併後的聲音雜湊（兩邊都沒有聲紋時是 NULL）。
- 之後 `AppModel.swift:1517` 的重學改呼叫 `learn(… reason: .merge)`。旗標是 1 才存；`name_source` 是 `tag` 時照 F2.9。
- 目標的名字來源是 `default`（預設名）或 `voiceprint`（聲紋自動帶入）時，沿用上游既有的「自動帶入的名字不學」（design §21.4）：不呼叫 `learn`、沒有新樣本；**旗標照樣算 AND**，結果是 0 一樣刪目標這場的聲紋。全域關閉時任何來源都不新增（`learn` 的 `mayInsert`），旗標照算。
- 存進去的 id 記進附表的 `merge_samples_json`，條件是附表的 `snapshot_sha` 等於現在 `speaker_undo.snapshot` 的 SHA，而且 `merge_into` 是這位。

**明確拒絕的紀錄**（`ForkVoiceLearn.noteRejection`）：
- 會改成不學的明確動作在**同一筆交易**裡呼叫它：
  - 改名視窗取消勾選、防呆只改名、套用宣告不學的建議；
  - 人物頁「不要用這場」；
  - 刪除並不再學。
- 它記下「這場、編號、名字、人物、聲音雜湊、時間」：
  - 這場有 `speaker_undo` → 寫進復原附表的 `rejects_json`。改名類的動作上游會刪 `speaker_undo`，附表跟著消失，不影響。
  - 這場有 `meeting_edits` → 寫進 `ma_meeting_edit_rejects`。
- 明確打開同一位時，從兩處拿掉。

**說話者復原**（附表 `ma_speaker_undo_extra`）：
- `saveSpeakerUndo` 寫完 `speaker_undo` 後，同一筆交易：`try ForkSpeakerUndo.saved(db, meetingId: meetingId, snapshot: json)`。
  - 寫附表：外鍵 `meeting_id REFERENCES speaker_undo(meeting_id) ON DELETE CASCADE`；
  - 內容：`snapshot_sha`、每位的旗標、建議三欄、聲音雜湊；`merge_*`、`rejects_json` 空。
  - 上游 `INSERT OR REPLACE INTO speaker_undo` 換掉父列時，舊附表由外鍵刪掉（sqlite3 已驗；app 連線 `foreignKeysEnabled = true`，`AppDatabase.swift:36`；實作時在 GRDB 連線再驗）。
- `undoSpeakerEdit` 放回所有說話者之後、刪 `speaker_undo` 之前：`try ForkSpeakerUndo.finish(db, meetingId: meetingId, snapshot: json)`。
  - 附表存在、而且 `snapshot_sha` 等於這份快照 → 套用：
    1. 刪掉 `merge_samples_json` 裡還在的聲紋（只限這場、非 enroll）。
    2. 每位放回的說話者：旗標、建議三欄 = 附表記的值。
    3. **合併後的拒絕**：`rejects_json` 有 `merge_into` 這一位，而且（聲音雜湊等於非空的 `merge_hash`，或 `merge_hash` 是 NULL 時同編號）→ 放回的 `merge_from`、`merge_into` 兩位都記成不學。這兩位就是「可確定來自那個混合聲音」的還原片段。
    4. 合併交易本身造成的 AND = 0 不會變成復原後的新選擇：第 2 步用的是快照前的值。
    5. **其他拒絕**：`rejects_json` 裡其他人，放回的說話者跟他是「同一位」（上面的判斷）→ 不學。
  - 附表不存在或 SHA 不合 → 放回的每位都記成不學、建議留空（Q2 的保守值，這時讀不到復原前的說話者），log 記錄。升級前就存在的復原已由 migration 補附表（§F16.6），實際上只剩異常情況。
  - 刪 `speaker_undo` 時附表由外鍵刪掉。
  - 不還原合併時被刪的舊聲紋（F16.4）。30 份淘汰、孤兒人物不處理。
  - **復原的提示**（requirements F16.4，S9FIX 2026-12-07；場次 9 第 2 步發現漏做）：
    - 復原的是**合併說話者**時，上游的提示「已復原：<說明>」換成「已復原：<說明>。這場合併時刪掉的聲音樣本不會回來。」。復原「這句是誰說的」「拆成兩句」這類改句子的調整時照上游，不加這句（那些不刪聲紋）。
    - 怎麼知道是合併：附表有 `merge_from`（F16 之後的合併）；或**升級前的合併**（FIX-S9，REV-S9FIX P2-1）：附表是 migration 補的（§F16.6），`merge_from` 一定是 NULL，這時改看 `speaker_undo.label` 是不是上游合併的說明，而且說明裡的兩個名字是快照裡兩位不同編號的說話者（「把「X」合併到「Y」」、英文「Merge “X” into “Y”」、簡中「把“X”合并到“Y”」，上游這三種寫法從有這個鍵起沒變過；另外比對目前介面語言的翻譯）。只用在決定提示：不補寫 `merge_from`、`merge_into`，不影響旗標、拒絕、刪聲紋（第 3 步的混合聲音判斷仍只看附表）。
      - 為什麼用說明比對、不在 migration 判斷合併的形狀：升級時要能確認「快照裡有一位、現在沒有，他的句子都變成另一位的」得在補值時多存一個欄位或一張表（新的 migration），而使用者的資料庫多半已經跑過補值；說明是上游合併時寫進去的、跟著同一筆 `speaker_undo`，再加上快照名字的條件，誤判只會發生在改句子的說明剛好長得像合併、又剛好用了兩位說話者的名字，上游沒有這種說明。
    - 不看合併時實際有沒有刪到樣本、全域開關：需求把這句綁在「合併的復原」上；上游合併一定刪來源說話者在這場的聲紋，目標的舊樣本也可能在重學或 AND = 0 時換掉。要精確知道「有沒有刪到」得在合併交易多記一筆，對一句提示來說不值得，而且一律提醒不會誤導（最多是沒有東西不會回來）。
    - 附表不存在或 SHA 不合（異常，見上面）時不知道是不是合併，照上游不加。
    - 做法（不加接點，仍 99/100）：既有接點 `ForkSpeakerUndo.finish` 確定是合併時，用 `afterNextTransaction` 在**這筆交易提交之後**才把（會議、`speaker_undo.label`）記成待換的提示；回滾時清掉，不留待換（REV-S9FIX P3-1）。`ForkStartup.install` 用 Observation 看 `AppModel.noticeMessage` 和 `selection`（回呼弱引用 model），任何一個變了就在鎖內**取出並清掉**待換（一次復原只用一次）：提示是 nil、切到別場、跟上游那句「已復原：<說明>」（同一個翻譯鍵、同一個說明）對不上，都只清不換；對得上才換成加長版。換了之後提示照上游重新顯示 3 秒。
- 結果是 0 的說話者，刪他在這場的聲紋（不變量）。

**還原編輯前**（R81.3）：
- 用既有接點 `ForkSpeakerTags.restore`（`restoreEdit` 最後、同一筆交易）。
- 讀 `ma_meeting_edit_rejects`，放回的說話者跟某筆拒絕是「同一位」→ 不學、刪這場的聲紋。
- 對不到同一位的拒絕，再看放回的說話者裡有沒有**同名**的（Swift `lowercased()`）→ 不學。保守的退路只限這一場、只限有拒絕紀錄的名字；只會把學改成不學。
- **升級前就存在的 `meeting_edits`**（REV2-F16spec 必改 3）：
  - migration 把每一場有 `meeting_edits` 的會議，現在所有 `learn_voice = 0` 的說話者，都寫成這場的拒絕紀錄（編號、名字、人物、非空的聲音雜湊）；
  - 分不出拒絕是在編輯前還是編輯後，一律記；編輯前的本來就在快照裡是 0，多記不改變結果。
  - 所以「舊版編輯 → 明確拒絕 → 升級 → 還原編輯前」不會改回學。
- **套完拒絕之後，同一筆交易**：這場所有放回後 `learn_voice = 0` 的編號，刪掉這場這個編號的聲紋（來源跟外鍵刪），再由上游刪父快照（REV3-F16spec 必改 2）。涵蓋「原本 0 → 編輯 → 人物頁打開並存一份 → 還原編輯前」：快照的 0 放回來，編輯期間存的那份一起刪。只動這一場。
- 附表外鍵掛 `meeting_edits(meeting_id) ON DELETE CASCADE`。

**合併兩場會議**（R81、Q6）：
- 既有接點 `ForkSpeakerTags.copyForMerge` 那一行改成多傳 `speakers: speakerMap`（改既有的一行，不加行；REV2-F16spec 六點）。
- fork 用**上游原本的對應**（另一場的編號 → 這場的編號），加上 `plan.mapSentence` 找出另一場**實際移進來**的段落。不靠重疊時間猜對應。
- 有移進來的段落時：目標旗標 = 目標 AND 另一場那位；結果 0 就刪目標這場的聲紋。
  - 「原有列」是這場本來就有的說話者；「新複製列」是 `mergeSpeakers` 為對不上的人新增的，旗標本來就是另一場那位的，AND 自己不變。
  - 完全被裁掉的不算。有段落但沒有可用樣本照樣 AND（旗標是允許，不是樣本）。
- 編輯後、還原前才拒絕的，照上面「還原編輯前」。

**全域關閉時改名**（Q3，上游 `db.renameSpeaker` 的交易）：
- 在 INSERT…ON CONFLICT 之前加接點 `try ForkVoiceLearn.renaming(db, meetingId, idx: idx, to: name)`。只在全域關閉時做，條件是這位現在有人物連結或這場有他的聲紋，而且：
  - 新名字是預設，或 `lowercased()` 跟現在的名字不同；或
  - 現在的名字已經是預設、卻還連著人（舊版留下的「預設名＋錯連結」）。
- 做的事：刪這場這位的聲紋；`person_id = NULL`；`deleteOrphanPeople`；`ForkRetranscribe.supersede`。
- 不建人、不學；其他場不動。同一筆交易，改名失敗一起回滾。

**刪除這份，這場也不再學**（Q5，fork 的人物頁、`ForkVoiceSources.deleteAndStop`）：一筆交易。
1. 讀這份（人、場、編號、向量）；enroll 不行。
2. 刪這份。
3. 那場那位說話者還在、`person_id` 相同，而且兩個向量都有效、維度相同、相似度 ≥ 0.50（`unlikeThreshold`）→ `learn_voice = 0`、刪那場那位其他的聲紋、`noteRejection`。
   - 0.50 是「不像」的門檻，不能單獨證明是同一個分群。同一人、已經重新分群但聲音仍 ≥ 0.50 時也會記成不學（保守，只會少學），驗收照這個預期測。
4. 否則只刪這份：無效向量、維度不同、會議已刪（`meeting_id` NULL）、說話者已分割、編號被別人用了。
- 回傳有沒有改成不學，提示照實說。
- 原本的「刪除這份…」照 F12.12。

**人物頁「用這場／不要用這場」**（上游 `setMeetingVoice`）：
- writer 閉包的內容整個換成一行 `if try ForkVoiceLearn.meetingVoice(db, personId:, meetingId:, on:) { return }`。
- 上游原本的內容（含對 `storeVoiceprint` 的呼叫）**刪掉**，不留 fallback（REV2-F16spec 必改 5）；fork 永遠處理並回傳 true。
- 三種情況：
  - **全域關閉的 on**：在任何刪、寫之前丟 `ForkVoiceLearn.Disabled`（說明「記住說話者的聲音已關閉」）。上游 `AppModel.setMeetingVoice` 的 `catch` 只顯示錯誤，不顯示「之後會用…」，旗標、樣本都不動。UI 照上游在全域關閉時不顯示這兩項，所以只有 DEBUG 會走到。
  - **off**（不分全域）：明確撤回。對這場連到這個人的每位說話者：刪這場這位的聲紋 → `learn_voice = 0` → `noteRejection` → `ForkRetranscribe.supersede`。
  - **全域開啟的 on**：對每位，**保留上游的順序**：刪這場這位的舊聲紋 → `learn_voice = 1` → 拿掉拒絕紀錄 → `supersede` → 存（§F16.2 第 7 步；明確打開不受 F2.9 限制，同現行 F12 規格） → 有 id 就記來源 `people`。

### F16.5 來源紀錄

- 生產的路徑都在 `ForkVoiceLearn` 裡，用 §F16.2 第 7 步拿到的實際 id，同一筆交易寫 `ma_voiceprint_source`，不經過 `ma_voiceprint_pending`。
- 新的來源值：`people`（「人物頁打開」）。`rediarize`、`merge`、`tag`、`retranscribe`、`manual`、`suggestion` 照原因給，不再查 `jobs` 表推測。
- 上游舊路徑（§F16.7）照舊用 pending。舊 pending 不會配到新樣本：
  - `resolve` 本來只配沒有來源紀錄的樣本，生產的新樣本一定先有紀錄；
  - 啟動時 `resolveIfNeeded` 之後，刪掉配不到樣本、超過 60 秒的 pending。

### F16.6 §F-DB（migration `ma_voice_learn_v1`，只新增 fork 的表和欄位，上游的表不改）

```sql
CREATE TABLE ma_voice_rebuild (
  meeting_id     INTEGER PRIMARY KEY REFERENCES meetings(id) ON DELETE CASCADE,
  op_id          TEXT NOT NULL,          -- 這次重建（UUID）；同代才寫、才消耗
  kind           TEXT NOT NULL,          -- retranscribe / rediarize / debug
  fingerprint    TEXT NOT NULL,          -- 重建後的說話者指紋（同 F12.15）
  tag_learn_json TEXT NOT NULL,          -- [{"idx","name","personId"}]：交易後要學標記聲音的候選
  job_id         INTEGER,                -- 回執：寫這一代的工作（jobs.id）；匯入是 NULL；DEBUG 用每次唯一的負數 token
  job_started    TEXT,                   -- 回執的另一半：那個工作的 started_at（同一個 job id 重跑時不同，舊列認不到；REV-F16impl P2-2）
  created_at     TEXT NOT NULL
);
CREATE TABLE ma_speaker_undo_extra (
  meeting_id         INTEGER PRIMARY KEY REFERENCES speaker_undo(meeting_id) ON DELETE CASCADE,
  snapshot_sha       TEXT NOT NULL,       -- SHA-256(speaker_undo.snapshot)：額外的內容核對
  speakers_json      TEXT NOT NULL,       -- [{"idx","learn","suggestedName","suggestionReason","suggestionTime","voiceHash"}]
  merge_from         INTEGER,
  merge_into         INTEGER,
  merge_hash         TEXT,                -- 合併後的聲音雜湊；兩邊都沒有聲紋時 NULL
  merge_samples_json TEXT NOT NULL DEFAULT '[]',
  rejects_json       TEXT NOT NULL DEFAULT '[]',
  created_at         TEXT NOT NULL
);
CREATE TABLE ma_meeting_edit_rejects (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  meeting_id  INTEGER NOT NULL REFERENCES meeting_edits(meeting_id) ON DELETE CASCADE,
  idx         INTEGER NOT NULL,
  name        TEXT NOT NULL,
  person_id   INTEGER,
  voice_hash  TEXT,                       -- 空的不當身分
  recorded_at TEXT NOT NULL
);
CREATE INDEX ma_meeting_edit_rejects_meeting ON ma_meeting_edit_rejects(meeting_id);
ALTER TABLE ma_retranscribe_suggestion ADD COLUMN declined INTEGER NOT NULL DEFAULT 0;
ALTER TABLE ma_retranscribe_pending ADD COLUMN op_id TEXT;
ALTER TABLE ma_retranscribe_suggestion ADD COLUMN sid TEXT;   -- 這一筆建議的身分（UUID）：寫新建議、分割複製、編輯還原都給新的；`present()` 刷新顯示、restore 回寫同一筆的建議欄時不換；升級時補
```

**升級時**（同一個 migration 的 Swift 部分，REV2-F16spec 必改 3）：
1. **`speaker_undo` 補附表**：值取當時的說話者。快照裡的每位，跟當時的說話者是「同一位」（§F16.4 的判斷）→ 用他現在的旗標和建議；對不上的、或對到好幾位而旗標不一致的 → 旗標 0、建議空（Q2）。
2. **`meeting_edits` 補拒絕**：這場現在所有 `learn_voice = 0` 的說話者寫進 `ma_meeting_edit_rejects`（§F16.4「還原編輯前」）。
3. **`ma_retranscribe_pending`**：`op_id` 補隨機 UUID。

**舊資料的解碼**（不假定 migration 會再跑）：
- 舊 pending 的 payload：`Unmatched.declined` 缺 → false；`op_id` 是 NULL（降版後舊程式寫的）→ 只有復原入口會認領，認領時補新的 UUID（§F16.3）。
- 舊編輯快照（`ForkRetranscribe.EditSnapshot`）：`Suggestion.declined`、`Pending.opId` 缺 → false／還原時給新的 UUID。
- 舊附表、舊拒絕紀錄缺的欄位一律照保守值（不學）。

**其他**：
- 不再建立 5.5.1 的 TEMP 表、觸發器（只存在當次執行，不在檔案裡，不用清）。
- `ma_voiceprint_pending` 照留（上游舊路徑用）。

### F16.7 相容性與標準答案

**GoldenDump**（`Debug/GoldenDump.swift:1220`，獨立的 pool，正式的 migrator）：
- 照舊呼叫上游的 `learnVoiceprint(learn:)`、`setMeetingVoice`、`mergeSpeakers`、`undoSpeakerEdit`、`renameSpeaker`、`saveTranscript`、`applyEdit`、`restoreEdit`。
- 上游 `learnVoiceprint` **不改**（上游語意），只剩 GoldenDump、DEBUG 用。
- 新的接點在 GoldenDump 的 pool 照樣執行，不依賴 TEMP、不依賴 `ForkStartup`。`setMeetingVoice` 經過 fork 的 `meetingVoice`，在預設的全域開啟下，順序、結果都跟上游相同。

**標準答案的比對合約**：
- **現況**：fork 的 `dumpSchema` 本來就會輸出 fork 的物件，`shared/golden/expected/db/schema.sql` 沒有；check.sh 也沒有比對標準答案。
- **`scripts/fork/golden-compare.py`**：
  1. DEBUG 版在暫存 `SHIYIN_HOME`、測試 bundle id 下跑 `dump-golden` 到暫存資料夾，跑兩次，兩次逐檔相同。
  2. **根目錄的回執**：每次輸出根目錄的 `result.json`（GoldenDump 自己的執行結果）另外驗：存在、可以解析、`ok == true`。它不在 expected 裡，比對檔案清單時扣掉這一個根回執；`server/result.json` 是 fixture，照常比。
  3. **檔案清單**：扣掉根回執和 `llm/mac-requests.jsonl` 後，兩邊（輸出、`shared/golden/expected/`）的檔案清單要完全相同，多或少都算失敗。`llm/mac-requests.jsonl` 不是 dump-golden 產生的，是 Mac DEBUG 版接假伺服器 `scripts/dev/fake-llm-server.py` 另外錄的四種 API 請求（`docs/design-windows.md:129`、`docs/design.md:4056`），dump-golden 從來不寫它（VP2-0 基線第一次實跑時發現，2026-12-02 決定）。
  4. `db/schema.sql` 以外的每個檔（含 `server/result.json`），逐位元組相同（讀原始位元組、嚴格 UTF-8 解碼，不做換行正規化；CRLF 也算差異，REV2-F16impl P2-2）；不同時只允許**品牌替換**這一種差異（方案 A，2026-12-02 決定）：
     - 原因：建好的 app 會照 F7 把翻譯表裡的「拾音」換成「會議助手」（`brand.py apply`），標準答案裡經過 `String(localized:)` 的文字（例如 `db/31-jobs.json` 的工作錯誤訊息）因此不同。
     - 做法：兩邊都是 JSON 時逐值對照。輸出的字串跟 expected 不同，只有在下面兩條都成立時才算相符：
       - expected 的那個字串符合 app 翻譯表（`Resources/Localizable.xcstrings`）裡某個含「拾音」或「Shiyin」的鍵（格式碼當萬用字元），也就是 app 真的會替換的字串；
       - 輸出等於 `brand.py` 的 `brand(expected, "zh-Hant")`（直接呼叫 brand.py 的函式，不另寫規則；DEBUG 版用 zh-Hant 啟動）。
       - 而且至少真的換了一個字串，並且「在 expected 的原文上只把那幾個字串字面值換成品牌版本（保留原本的跳脫寫法）」之後要跟輸出逐位元組相同；重複的 JSON key、只有格式不同、品牌替換加上其他差異都算不同（REV-F16impl P2-5）。
     - 其他結構、數字、不符合翻譯表的字串（例如 fixture 內容、提示詞裡的「拾音」）一律要逐字相同。
     - **負對照**（`scripts/fork/golden-compare-test.py`）：翻譯表的字串換過 → 相符；不是翻譯表的字串換過 → 不相符；翻譯表的字串換成別的 → 不相符；結構不同 → 不相符。
  5. `db/schema.sql` **按物件比**：
     - 把每一句 `CREATE …` 拆成物件，記下類型、名稱、所屬的表。
     - 排除的 fork 物件用**精確的名稱清單**：manifest 每個功能登記的表、`legacyNames.tables`、各表的索引和觸發器名稱（manifest 加 `forkSchemaObjects`，實作時從 `ForkMigrations` 產生、由 `isolation-check` 核對）。不用前綴猜。
     - 排除後兩邊的物件集合、每一句的文字要完全相同；輸出裡有不在清單、也不在 expected 的物件就算失敗。
  6. **完整的 fork schema** 另外跟 `scripts/fork/golden-fork-schema.sql` 比；fork 的 migration 改了才更新這個檔，`check-fork-migrations` 也會驗。
- **fork schema 的基準**：`scripts/fork/golden-fork-schema.sql` 用 `golden-compare.py --write-fork-schema` 產生並提交；F16 新增的 `ma_` 物件要更新這個基準（同時登記 manifest 的 `forkSchemaObjects`），commit 訊息註明。
- **基線閘門（VP2-0）**：實作 F16 前，先在隔離環境用 main（`c6776680`）的 DEBUG 版跑一次合約。除了 fork 物件之外有任何差異，就記下來、停下來報告，不在 F16 一起改。
- 上游的 `GoldenDump.swift` 不改；Windows 不動；`shared/golden/expected/` 不改；所有行為 fixture 照樣走正常的接點。

**靜態檢查**（加進 `isolation-check.py`）：
- 去掉註解後把整個檔當一串掃（跨行也算），找下面三類。學習入口、存樣本原語的掃描**略過字串常值**（`"learnVoiceprint"` 不算）；SQL 的掃描**只看字串常值**（含多行字串）。

| 掃的東西 | 規則 | 必須抓到 | 不可誤判 |
|---|---|---|---|
| 學習入口 | `\blearnVoiceprint\b`（含呼叫、方法引用 `.learnVoiceprint` 不接括號、`AppDatabase.learnVoiceprint`） | `db.learnVoiceprint(`、`db\n  .learnVoiceprint(`、`let f = db.learnVoiceprint`、`learnVoiceprint(m, …)` | 註解、`ForkVoiceLearn.learn(`、`"learnVoiceprint"` 字串（GoldenDump 的 case 名稱） |
| 存樣本原語 | `\b(storeVoiceprint\|forkStoreVoiceprint)\b` | 呼叫、方法引用 | 註解 |
| SQL | 字串裡 `(?i)\b(INSERT\|REPLACE)\s+(OR\s+\w+\s+)?INTO\s+(?:["`\[]?main["`\]]?\s*\.\s*)?["`\[]?voiceprints["`\]]?(?![\w])`（schema、table 各自可以加引號） | `insert into voiceprints`、`INSERT OR REPLACE INTO "voiceprints"`、`REPLACE INTO main.voiceprints`、`INSERT INTO [voiceprints]`、`INSERT INTO "main"."voiceprints"`、`INSERT INTO main."voiceprints"` | `INSERT INTO voiceprints_backup`、`INSERT INTO ma_voiceprint_source`、`INSERT INTO "main"."voiceprints_old"` |

- 例外**只限下面這些宣告或呼叫位置**（檔案＋所在的函式），不豁免整個檔：
  - `Store/Voiceprints.swift`：`func learnVoiceprint` 宣告、裡面對 `storeVoiceprint` 的呼叫、`func storeVoiceprint` 宣告和它自己的 INSERT、`forkStoreVoiceprint` 宣告和它對 `storeVoiceprint` 的呼叫、`enrollVoiceprint` 的 INSERT；
  - `Debug/GoldenDump.swift`：`case "learnVoiceprint"` 那一個呼叫；
  - `Fork/Voiceprints/LearnGate.swift`：對 `forkStoreVoiceprint` 的呼叫。
- `setMeetingVoice` 的舊內容已刪，不在例外裡。
- 正、反例寫成檢查自己的測試（同 `brand-test.py` 的做法）。

**其他**：
- **MCP**（唯讀的 pool）：不寫入，不需要初始化。
- **F10 備份、VACUUM、重開**：所有狀態都在 main schema 的表裡；同步上下文只活在同一個同步區段，重開後沒有也不影響正確性（§F16.3 跨重啟）。
- **舊資料**：
  - `speaker_undo`、`meeting_edits`、`ma_retranscribe_pending` 由 migration 補；
  - 編輯快照的建議沒有 `declined` → false；
  - 舊 pending 照 §F16.5 清。

### F16.8 接點（目前 78/100）

每行行尾標 `// MA-FORK(F16)`。實作時在 `docs/fork/manifest.json` 登記 F16 功能（接點、表、`forkSchemaObjects`、測試、依賴的上游符號），F12 的舊接點照標 F12，更新 F12 的 highRisk 和兩者的交互引用。「改」是把上游既有的一行換掉，也算一行。

| # | 檔:位置 | 內容 | 行數 |
|---|---|---|---|
| 1 | `Store/AppModel.swift:1882` | 改名的學習 → `ForkVoiceLearn.learn(… reason: currentReason(…))` | 1（改） |
| 2 | `Store/AppModel.swift:1517` | 合併後重學 → `reason: .merge` | 1（改） |
| 3 | `Store/AppModel.swift:1933` | 待確認回答包 `asReviewAnswer { … }` | 1（改） |
| 4 | `Services/JobRunner.swift:598–602` | 沿用重學 → `relearnInherited`（5 行換 1 行） | 1 |
| 5 | `Services/JobRunner.swift:568` | `let old = try ForkVoiceLearn.openInherit(db, job.meetingId)` | 1（改） |
| 6 | `Services/JobRunner.swift` `rediarize` 建立 Diarizer Task 那一行 | `Task { try await ForkVoiceDebug.diarize(meetingId: job.meetingId, samples:, minSpeakers:, onProgress:) }`：fork 的 async helper，DEBUG 有注入就回傳合成結果，否則 `await Diarizer.diarize(…)`；release 版直接呼叫。下游照正式路徑 | 1（改） |
| 7 | `Store/Voiceprints.swift` `reassignSpeakers` 刪說話者前 | `beforeRebuild` | 1 |
| 8 | 同上，插完新說話者後 | `afterRebuild` | 1 |
| 9 | `Store/Voiceprints.swift` `setMeetingVoice` | writer 內容換成 `meetingVoice`（舊內容刪掉，不算增行） | 1 |
| 10 | `Store/Voiceprints.swift` | `forkStoreVoiceprint` 存取（同 `forkSaveSpeakerUndo` 的做法） | 1 |
| 11 | `Store/AppDatabase.swift` `saveTranscript` 插完新說話者後 | `rebuilt` | 1 |
| 12 | `Store/AppDatabase.swift:1072` `renameSpeaker` | `renaming` | 1 |
| 13 | `Store/SpeakerEdits.swift` `mergeSpeakers` | `merged` | 1 |
| 14 | `Store/SpeakerEdits.swift` `saveSpeakerUndo` | `ForkSpeakerUndo.saved` | 1 |
| 15 | `Store/SpeakerEdits.swift` `undoSpeakerEdit` | `ForkSpeakerUndo.finish` | 1 |
| 16 | `Views/MeetingDetailView.swift` | `@State private var forkOpened` | 1 |
| 17 | `Views/MeetingDetailView.swift:224` | 預填 → `ForkVoiceLearn.open(&forkOpened, detail, idx)` | 1（改） |
| 18 | `Views/MeetingDetailView.swift:235` | 送出 → `ForkVoiceLearn.rename(model, …, opened: forkOpened)` | 1（改） |
| 19 | `Views/TranscriptTab.swift` | `@State private var forkOpened` | 1 |
| 20 | `Views/TranscriptTab.swift:544` | 預填 → `open` | 1（改） |
| 21 | `Views/TranscriptTab.swift:573` | 送出 → `rename` | 1（改） |

- 合計 **+21 → 99/100**（依實際上游 diff 規則：上游檔裡帶 MA-FORK 標記的新增或改寫的行各算一行；既有 F2 標記行 584、631 改內容不增行；646、585 不改），實作後以 `isolation-check.py` 的實際增行為準。
- 用既有接點、不加行的：
  - `JobRunner.swift:584`（`if` 條件多 `noteInherit`）、`631`（`inheritCandidates`）；
  - `afterTranscription`（交易後學標記；`JobRunner.swift:511`、`595` 兩行改成帶 `job: job.id` 回執，改既有的 F2 標記行）；
  - `ForkRetranscribe.named`；
  - `copyForMerge`（多傳 `speakerMap`，改既有一行）；
  - `ForkSpeakerTags.restore`（還原編輯前）；
  - `learnVoiceprint` 裡的 `remembersVoice`（舊路徑）；
  - `renameSpeaker` 開頭的 `holds`。
- 復原的附表清除靠外鍵。
- 跟上一版比：上一版把手動句子寫成 585（上游原樣的行），照字面要多 1 行、會到 100（REV3-F16spec）。這一版改用既有的 584、631，646 也不改，換成 568 一行開啟作用域，維持 99。回執用 `jobs.id`、寫在 fork 的表，完成流程改既有的 511、595；F12.15 的 `op_id`、建議撤下、分割轉移都在既有的 fork 路徑，不加行（REV4-F16spec 兩項必改都不增行）。
- 如果實作時 646 必須改（例如上游的 tuple 比對不足以唯一辨識），會到 **100**（仍在上限內，2026-12-02 使用者同意可用到 100）。
- **超過 100 時的整併**（不提高上限；依序，每一項都不改變行為）：
  1. 10 改成把上游 `private static func storeVoiceprint` 的宣告那一行改成 module 可見、帶 MA-FORK 標記，fork 直接呼叫（共用原算法），由靜態檢查限制呼叫位置：增行不變，但可以拿掉 `forkStoreVoiceprint` 的包裝；只有在包裝另外佔行時才省。
  2. 7、8 不能合併（會把旗標移出重建交易）。
  3. **拿掉接點 3（待確認回答的 `asReviewAnswer`）**：所有改名視窗都經過 F16 的 `rename`（帶上下文），防呆放行也帶上下文；剩下「`learnVoice == true`、沒有任何上下文、`source == "manual"`」的呼叫只有待確認回答「不是，是某某」（`AppModel.swift:1933`）和 DEBUG `speaker … learn=1`。`currentReason` 把這種呼叫判成 `reviewAnswer`。靜態檢查鎖住「傳字面 `learnVoice: true` 的呼叫只能在這兩處」。省 1 行。
  4. 照 §F0.7 收掉既有 fork 功能的接點。**不採用**「把防呆 `holds` 搬到 1882 的 `currentReason`」：1879 已經改名、刪掉 undo，在 1882 才問防呆，取消就太晚（REV4-F16spec）。任何整併都要在第一次寫入資料庫之前決定要不要攔下，並驗取消時名字、undo、樣本、來源都不變。
  - 照 2026-12-02 使用者決定，超過 100 時先依序做 3、4，不提高上限。
- 99 已經沒有餘裕。之後的 fork 功能一律先照 §F0.7 收接點。

### F16.9 驗證（check.sh 新增第 17 項 `voice-learn`，`scripts/fork/f16-voice-learn-check.py`）

DEBUG 版、暫存 `SHIYIN_HOME`、測試 bundle id、合成聲紋，跑**真的 Swift 流程**（shiyinctl、`mavoice`）。全域開關用啟動參數 `-voiceprints NO` 重開。每一步之後倒出：
- `speakers`（旗標、人物、建議三欄）；
- `voiceprints`（id、人、場、編號、向量雜湊）；
- `ma_voiceprint_source`、`ma_voiceprint_pending`、`ma_voice_rebuild`、`ma_retranscribe_pending`（含 `op_id`）、`ma_speaker_undo_extra`、`ma_meeting_edit_rejects`、`ma_retranscribe_suggestion`。

逐筆比預期，包括沒參與的第三位。

1. **改名**：
   - 視窗勾選打開、取消、沒動過（開啟後用 DEBUG 把資料庫改成 0 → 送出沒動過的 1 → 不學）；
   - 兩個視窗同場同編號先後打開、只送出其中一個（另一個的 token 不被用到）；取消後換場再打開；
   - 名字選單、套用建議、待確認「是」和「不是，是某某」（`reviewAnswer`，0 也會打開）；
   - 防呆：item 記的原因 × 三個選項，比對旗標和實際新增的 id：
     - 視窗原本沒勾、只改名、被擋下按「仍要存」→ 沿用 0、沒有新 id；
     - 視窗打開時是 1、期間資料庫改成 0、勾選沒動、按「仍要存」→ 0、沒有新 id；
     - 名字選單（沒有勾選框）按「仍要存」→ 原本 1 學、原本 0 只改名、維持 0（DF22）；
     - 視窗明確勾上按「仍要存」→ 學；
     - 宣告不學的建議遇到「仍要存」→ 不學；
   - 取消、全域關、改回預設之後，下一筆合併的來源是 `merge`。
2. **合併說話者**：目標 × 來源的旗標四種組合 × 名字來源（manual、suggestion、tag 含 F2 合併風險、voiceprint、default）× 全域開、關。
3. **復原**：
   - 混合樣本被拿掉；
   - 合併後人物頁停用混合聲音 → 復原 → 兩位都不學；兩邊都沒有聲紋（`merge_hash` NULL）時也一樣；
   - 來源不學造成的 AND=0 → 復原 → 目標回到 1；
   - 快照後第三位人物頁關掉 → 復原後仍不學；**兩位都沒有聲紋**時，不因為雜湊都是空的被當成同一位；
   - 舊格式的 `speaker_undo` 經 migration 補附表（可確認的保留現值、確認不了的 0；同一個聲音對到兩位而旗標不一致 → 0）；
   - 同位元組的快照：舊版刪掉 undo 再寫一份相同內容 → 舊附表已被外鍵刪；
   - 同一秒連續兩次調整再復原；F2「只改這句」再復原；附表 SHA 對不上。
4. **重新辨識**（接點 6，check.sh 第 17 項）：
   - 沿用（照繼承的舊編號，含手動句子另立的編號）、自動帶入（N3）；
   - 標記重新對到不同編號、同名不同人、同名兩位一位不學；
   - 繼承上下文：上一次在 `reassignSpeakers` 之前失敗，下一次不會用到殘留；GoldenDump 跑 `inheritNames` 不留作用域；兩個 pool 同一個 meeting id 不混；
   - 全域關閉：名字沿用，**沒有新的聲紋 id**；
   - **重建提交後程序真的結束**（DEBUG 在 `afterRebuild` 之後 `exit`），自然重開：旗標、名字都在，標記不學，`ma_voice_rebuild` 被同代刪掉；
   - **兩代**：第一代還沒學就再重建一次，第一代遲到的學習不能動第二代的紀錄、樣本、來源。
5. **重新轉錄**（`mavoice retranscribe`）：
   - 沿用、標記、沒對上的建議（`declined`）、套用那個建議不學；建議經過分割、編輯快照、還原後仍帶 `declined`；
   - **重用編號的舊樣本**：A 曾拒絕、重建後標記對到原本 B 的編號 → 那個編號旗標 0、B 的舊樣本和來源都被刪；全域關也一樣；提交後程序結束再重開也一樣；
   - **F12.15 兩代**：同一秒、同一個分群連做兩次重新轉錄（指紋、秒數都相同），舊代的 `after` 不刪新代 pending、不動新代的樣本和來源；
   - 編輯快照還原後給新的 `op_id`，還原前開始的 `after` 不消耗它；
   - **F12.15 啟動重試**：重新轉錄存檔後結束 → 重開 → `retryAll` 照同代規則學（獨立於標記佇列）；`op_id` 是 NULL 的舊 pending 由復原入口認領；
   - **入場前已換代**：A 的完成流程遲到、入場時已經是 B 的 pending → 不認領、不刪 B；
   - **同代項目已撤回**：pending 期間使用者改了其中一位（`supersede`）→ 那一位不重學、其他照學；
   - **回滾後執行回呼**（經過真正的回執流程）：先讓 A 存檔成功、留下沒完成的列；再讓 B 存檔回滾，照樣呼叫 B 的完成流程 → 不做事，pending、樣本、來源逐筆不變；
   - **A 成功後 `setSpeakerCheck` 丟錯，B 回滾後 DEBUG 的 catch 仍呼叫完成** → B 對不上 A 的列，不認領；
   - **A、B 都提交後才送 A 的回呼** → A 不做事；B 自己的回呼照常；
   - **未配對的匯入**（`job_id` NULL）不被任何完成流程認領；
   - 重新轉錄之後接著重新辨識（指紋相同）→ 舊的重新轉錄 pending 被刪；
   - **沒有聲音的建議**：建議的目標沒有聲音特徵（`speaker_hash` NULL、`declined = 1`）→ 套用只接受名字、不學；之後目標經過合併有了聲音 → 建議被撤下或仍是不學，不會自動學；
   - **缺 hash＋分割**：新場那位是複本 → 建議和 `declined` 一起轉過去、指紋是新場的，套用不學；證實不了 → 新場的建議欄清掉；
   - **整場指紋變更＋重新載入＋嘗試套用**：撤下時清附表、說話者列的建議欄、畫面項；畫面還沒重新載入就按套用 → `suggestionStale`，不學、旗標不變；
   - **保留對照**：撤下之後同一位又有一筆新的 AI 建議或聲紋建議 → 不被清掉；
   - **建議經過防呆**（REV5-F16spec）：
     - **正對照走真的改名路徑**：A 始終有效，原本是 `default` 和 `voiceprint` 的說話者各一次，未攔下和「仍要存」各一次 → 照門檻新增樣本、來源是 `suggestion`；
     - 等待期間外部重建換了聲音 → 不學；
     - A 在等待防呆期間被撤下 → 「仍要存」是 `suggestionStale`，旗標不變、沒有新 id；
     - 等待期間重新轉錄，同編號同名、`declined` 的 B 取代 A → 不學、不接到 B；
     - 原本是 `suggestionDeclined`，之後換成可學的列 → 仍不學；
     - 「只改名」→ 明確撤回；
     - 三個入口（單筆、全部套用、待確認「是」）各驗一次；
   - 5.5.1 的 `learn_optout` 四項照舊。
   - 每個反例先確認關鍵動作真的發生（REV2-F16impl P2-3）：DEBUG 的 `report` 寫出這一次的回執、有沒有提交、有沒有走完成流程；A 的操作紀錄有標記候選；B 的回執不同、確實回滾、完成流程有跑；兩次都提交後才用 `mavoice complete` 送第一次的回呼；同一個回執（`fixedReceipt`）的下一次嘗試在寫操作紀錄前失敗，也認不到；同一個回執的兩次都提交、先送較舊的（帶自己的嘗試代號）→ 較新的列、pending、樣本、來源都不動，最後由較新的自己認領（REV3-F16impl P2）；
   - 核對票：建議、sid、畫面上那一項的身分、改資料庫的那一列都要確實成立，**等改名和學習都做完**（建議欄清掉）才比旗標、樣本、來源；
   - 分割：原場沒有那一位、新 sid 非空而且不同；hash 是 NULL 而分割前指紋有效的照樣轉；已失效的不轉、新場建議欄清掉；
   - 重啟：同代佇列有品質足夠的標記候選（Tia），重開後名字、旗標照舊、沒有來源 tag 的新樣本，Amy 照樣重學；
6. **全域關閉改名**：改成別人、改回預設、只差大小寫、同名、舊版留下的「預設名＋錯連結」；注入中途錯誤時名字、連結、聲紋一起回滾。
7. **刪除並不再學**：
   - 同一位；相似度 0.49 和 0.50 的邊界；
   - **同一個 person_id、不同分群但相似度 ≥ 0.50**（記成不學，照 §F16.4 的保守預期）；
   - 無效向量、維度不同、重新轉錄後編號被別人用了、會議已刪。
8. **人物頁**：
   - 全域開 on：舊樣本 id 被刪、新 id 和來源 `people` 存在（不會因 > 0.95 去重而留下舊的那份）；全域開 off；
   - 全域關 on → 丟 `Disabled`，旗標和原本的樣本 id 都不變、沒有「之後會用」的提示；全域關 off 照撤回。
9. **品質與 id**：
   - 7 秒、> 0.95 重複、第 31 份（新 id 和來源存在、最舊的那份被淘汰）、F2 合併風險 0.4（`Diarizer.swift:40`）；
   - 整個資料庫第一份聲紋（`sqlite_sequence` 沒有這一列）；
   - 來源寫入失敗（DEBUG 注入）→ 整筆回滾、沒有新樣本；
   - 合法的第一次學習當正對照。
10. **合併兩場會議、還原編輯前**：
    - 全部裁掉、留下有段落但沒有可用樣本、對到既有目標、新複製的說話者；
    - 編輯後、還原前才拒絕（同聲音、同名同人；人物是 NULL 而且沒有聲音時走同名退路）；
    - **舊版編輯 → 明確拒絕 → 升級（真的跑 migration）→ 還原編輯前 → 下一次自動學（重新辨識）**：仍不學、沒有新聲紋；
    - **原本 0 → 編輯 → 人物頁打開並存一份 → 還原編輯前**：旗標回到 0，編輯期間存的那份和來源都被刪；同名退路的情況也清；別的會議的樣本不變。
11. **DEBUG `applytags`**：走共用的 `applyTagsInRebuild`，旗標規則、交棒、同代學習跟正式路徑相同。
12. **不變量**：每一步之後檢查「0 的說話者那場沒有聲紋」。
13. **舊資料＋R81**（REV2-F16impl）：新的暫存 SHIYIN_HOME 放兩位都學的說話者、存編輯快照，再把 Amy 改成 0；結束 app，把資料庫退回 F16 之前（結構要跟 migrator 跑到 `ma_retranscribe_v2` 的相同）；同一個 home 重開（升級補值寫拒絕）；`restoreedit` 走正常入口 → Amy 仍 0、沒有樣本、父列和附表刪掉、Bob 不受影響；再用合成分群重新辨識 → Amy 沒有新 id、Bob 有重學。
14. **合併前必補**（REV4-F16impl 表的左欄，#17 實跑；每一項另外跑一次「關鍵動作沒作用」的對照，那一次一定要 FAIL）：
   - 合併說話者：全域關、兩人都允許 → 沒有新 id；來源不學、目標原本有樣本 → 目標 0、樣本清掉（全域開、關）；
   - 品質與 id：來源紀錄寫入失敗（DEBUG `malearn failsource`）→ 這次學習整筆回滾（沒有新 id、`sqlite_sequence` 不變、沒有來源），不注入時照常學；
   - 首次轉錄（REV4-F16impl P2-2）：有標記、可學 → 學到新 id、來源 tag、操作紀錄被認領；全域關、合併風險（`speaker_check` 高）、沒有配對的匯入（DEBUG `noReceipt`）→ 名字照套、不學；
   - 沒有聲音的建議：declined、`speaker_hash` NULL 的建議套用 → 旗標 0、沒有新 id；目標之後有了聲音，比對、重試都不打開學習；
   - 整場指紋改變：重讀時清掉附表、建議欄、畫面那一項，再按舊項沒有新 id；同一組資料換成後來同名的 AI 建議 → 重讀時保留；
   - 防呆與入口：「全部套用」同一批兩筆有效都學；待確認「是」（DEBUG `malearn reviewyes`）同一批 declined 的不學、可學的照學；換代（同名、可學、新 sid，畫面還是舊 sid）不學；
   - 合併兩場會議：另一場不學的那位句子留下、對到目標的同一位 → 目標 0、樣本刪；句子全部裁掉 → 目標不動；目標的第三人、來源場都不變；
   - 回執的邊界（`f16-scope-check.py`）：同一個執行緒的同秒兩代、在寫操作紀錄前回滾、排隊中的工作不算回執、沒有開始過的回呼、首次轉錄的認領。

15. **合併後補**（REV4-F16impl 表的右欄；每一項另外有「關鍵動作沒作用」的對照，**指定的斷言**至少一條要 FAIL，案例丟例外算環境錯誤、不算對照成功，REV5-F16impl P3）：
   - 合併說話者：名字來源（manual、AI 建議、tag、tag 加 F2 合併風險、voiceprint、default）× 全域開、關 × 來源旗標 1、0 的矩陣（#17）；
   - 品質與 id：整個資料庫第一份（`sqlite_sequence` 沒有列）、7.9／8 秒、0.97／0.93 去重、第 31 份淘汰最舊的（#17）；
   - 合併兩場會議：沒有聲音（沒有堪用的樣本）的那位照樣決定 AND；新複製的說話者用新編號、旗標跟著那一位、不學（#17）；
   - 還原編輯前：還原前開始的 A 的回呼只認領自己的標記佇列，還原後的 pending（新 `op_id`）逐字不變，之後由復原入口認領（#17）；
   - `supersede`：前置要有非空的「對不上的名字」（unmatched）；pending 的 payload 只拿掉那一位的沿用項目，其他沿用、unmatched 整項、`op_id`、指紋逐字不變（#16）；
   - 沒有聲音的建議：四個條件——沒有聲音的原因（沒有聲紋、太短、無效向量）、入口（單筆、全部套用、待確認「是」）、會議語言（中、英、日）、原本的名字來源（manual、套用的 AI 建議、voiceprint 自動帶入）——用 L9 直交表跑 9 組，**任兩個條件的每一種組合都至少出現一次**（兩兩交互；三個以上條件同時的交互不在範圍）；每個入口各自一組失效對照（只跑那個入口的 3 組、讓那個入口沒作用）（#17）；
   - 整場指紋：那一位的雜湊相同時保留；合併說話者改變指紋；別的會議語言寫的原因照樣清；同名的聲紋建議（原因不同）保留；還沒打開這場就換了指紋（#17）；
   - 防呆：有效、等待期間撤下、等待期間換了聲音、換成 declined 的 B、原本 declined 之後換成可學 × 三個入口，加原本是 voiceprint 的正對照；「擋下」是前置斷言，失效對照只認「仍要存」之後的結果斷言（#17）；
   - 排隊：別種工作、兩筆 running、已取消、已失敗不算回執；提交後被取消的 A 遲到的回呼不動 B；寫操作紀錄之後回滾的那一次讓之前提交的作廢（`f16-scope-check.py`；失效對照是把 `receipt()`、`complete` 的條件拿掉重編）；
   - 啟動：清舊列失敗（`-maDebugFailResume YES`）＋上游第二次當掉（crashes 1 的 running 工作）→ 工作標失敗、列留著、舊回執不認領、F12.15 照常；第三次不注入重開，同一組斷言「列還在」一定 FAIL（check.sh 的 restart2）；
   - 改名視窗（DEBUG `malearn cancel`、`malearn submitas`、`malearn opened`）：取消後這次打開的紀錄確實清掉，再開記新的顯示值；換場、換人之後的舊視窗不當成明確的選擇；**看得到的勾選狀態**留給場次 9（acceptance-mac 場次 9 第 7 步）；
   - 防呆取消：名字選單、改名視窗兩個入口；前置確認標記佇列（有候選）、復原附表、這場的來源紀錄都有資料；取消後這些表**全部欄位**（含 `voiceprints.embedding`、`ma_voiceprint_source` 的每一欄）排序後逐列不變：說話者、聲紋、來源、pending、標記佇列、復原與附表、人物、建議、編輯拒絕、標記（#17）；
   - MCP 唯讀：子程序要正常結束；F16 之前的舊庫（含資料）三個工具都回「需要升級」、不跑 migration；已升級庫用合成庫已知的會議 id、逐字稿的一句、可搜尋的詞，三個回覆各自含對應的資料；兩個庫讀完前後 `sqlite_master`（表、索引、觸發器的定義）和每張表逐列相同（#17 的 mcp，用測試 bundle id 的 `Shiyin --mcp`）。

16. **KEEP0**（§F16.3「名字沒沿用時保守保留不學」，2026-12-04；每一項都有失效對照）：
   - `f16-scope-check.py`：時間版的拆成兩群、合成一群、短句（< 8 秒）不觸發、剛好一半不觸發、好幾位 0 合計、名字沿用的不動；聲音版的同一個聲音觸發、不像（< 0.80）不觸發、最像的是 1 不觸發、太短不觸發；mutation 把 `> 0.5`、8 秒、跳過沿用拿掉時指定的項目 FAIL；
   - #17（合成分群，真的重新辨識工作）：拆成兩群、兩群合成一群、短句雜訊、一半、名字沿用的不動、標記套上的不受影響、別場不變、全域關也照寫 0；之後名字選單改回原名、改名視窗沒動勾選都不學，明確勾上才學；重新轉錄（模擬存檔、真的 `saveTranscript`）：拆出的同一個聲音記 0、不像的不動，F12.15 照常；
   - AMI ES2004a 真人錄音：取名（Dan 不學）→ 重新辨識 5 人 → 自動，報告新說話者是否保留 0 與實際比例。
   - 手動句子另立（FIX-KEEP0，REV-KEEP0 P2-2）：舊的預設名、0 的說話者句子全部手動指派 → 另立的預設名群記 0、沒有樣本；手動另立而且沿用名字的照沿用；
   - 聲音同分（REV-KEEP0 P3-1）：`f16-scope-check` 兩種輸入順序（0 在前、1 在前）都記 0；mutation 改回 `max(by:)` 時指定的項目 FAIL；
   - 重新轉錄後 Amy 重學的斷言核對新樣本的人物是 Amy、場次和編號是這一位，並核對這次工作的完成回執（REV-KEEP0 P3-2）。
17. **0 只有改名視窗明確勾上才打開**（人物頁「用這場的聲音認他」是 F16.1 的例外、照舊能打開；DF22，FIX-KEEP0；每一項都有失效對照，逐條列出具名的結果斷言、每一條都要 FAIL，P3-KEEP0）：#17 在旗標 0 的說話者上，套用 AI 建議（單筆、全部套用）、套用 F12.15 可學的「重新轉錄前的名字」、待確認回答「是」、「不是，是某某」、名字選單被防呆擋下按「仍要存」→ 名字照套、旗標 0、沒有新 id、來源不變；改名視窗明確勾上（含被擋下按「仍要存」）→ 1、學到新 id。旗標 1 的正對照照舊（F12.15 可學的建議照學、防呆矩陣）。失效對照：入口的指令沒作用時指定的結果斷言 FAIL；DEBUG `malearn legacyreopen on`（回到之前「建議、待確認、名字選單的仍要存會打開」的規則）時指定的結果斷言 FAIL。

18. **復原的提示**（§F16.4「復原的提示」，S9FIX）：#17 合併 → 復原：提示是「已復原：把「Bob」合併到「Amy」。這場合併時刪掉的聲音樣本不會回來。」；「這句是誰說的」→ 復原：提示是本次的短句「已復原：把一句改成「新的說話者」說的」、沒有這句。斷言提示前先確認資料庫的合併（來源說話者不見、附表有 `merge_from`）、復原（來源回來、`speaker_undo` 刪掉）真的發生，等不到就直接 FAIL。失效對照：DEBUG `malearn undonotice off`（不換提示）時合併復原的提示斷言 FAIL。升級前的復原（FIX-S9）：R81 階段在升級前另外兩場各留一筆合併、一筆「這句是誰說的」的 `speaker_undo`，升級補值後復原：合併的有這句、非合併的照上游短句；失效對照用暫時拿掉說明比對的建置，合併那條要 FAIL。待換提示的回滾、提示連續變成 nil、切換會議、弱引用：`scripts/fork/f16-undo-notice-probe.py` 用真的 `UndoNotice.swift`、`SpeakerUndo.swift` 和 GRDB 離線編譯驗證（不開 app）。看得到的英文提示留給場次 9 第 6 步。

**另外**：
- `golden-compare.py`（§F16.7 合約，含根回執另驗；VP2-0 先量基線）。
- 靜態檢查的正、反例（§F16.7 的表）。
- `isolation-check`、`check-fork-migrations`（含有 `speaker_undo`、`meeting_edits`、`ma_retranscribe_pending` 的舊資料庫升級）。
- 5.5.1 的 check.sh 第 16 項全過。
- 真人錄音：AMI ES2004a/b 用獨立的測試版跑一次真的重新辨識和重新轉錄。
- 使用者實測：`docs/fork/acceptance-mac.md` 場次 9。

## F17. 匯入的防護（F17，DF24）

requirements F17。上游在 5.5.1 之後（AGPL）修了同樣的兩個問題；fork 依 UPFIX 的問題描述自己寫，不看、不抄上游 5.5.1 以後的程式碼。程式在 `Fork/ImportGuard/ForkImportGuard.swift`。

### F17.1 封包匯入失敗的清理（A1）

- **原因：** `MeetingPackage.importPackage` 建好會議後才複製錄音、寫逐字稿、標記、紀錄、文件。中間任一步失敗，`catch` 刪會議、`removeItem(at: meeting.audioURL)`。封包沒帶錄音時 `audioFile` 是空字串，`Paths.audioDir.appendingPathComponent("")` 就是 `audio/` 本身，整個資料夾被刪（連 `audio/recording/`）。
- **還有一種情況會刪到別人的檔（REV-A12 P2-1）：** 目的檔本來就在。例如還原舊的資料庫後，下一個會議 id 撞到備份之後才錄、留在 `audio/` 的錄音（acceptance-mac 的還原說明）。`copyItem` 因為目的檔已存在而失敗、沒有寫它，清理卻照樣刪掉那個檔。
- **用錯誤碼推斷不夠（REV2-A12 P2-1）：** 上一版只在 516（目的檔已存在）時不刪、其他錯誤就刪。但來源檔不可讀（513）、來源在驗證後消失（260）時，`copyItem` 先因為來源失敗，目的檔就算本來就在也不是 516，照樣被刪。錯誤碼、檔名、檔案類型都證明不了「這個檔是這次建立的」。
- **做法：用「這次成功安裝」的證明決定能不能刪**（兩個接點）：
  1. **複製錄音那一行**換成 `ForkImportGuard.installAudio(from:to:)`：
     - 先複製到 `audio/` 裡這次匯入獨占的暫存檔（`.ma-import-tmp-<UUID>.<副檔名>`，同一個磁碟區）；
     - **改名之前**用 `open(O_RDONLY | O_NOFOLLOW)` 開這個暫存檔，`fstat` 確認是一般檔，記下 `st_dev`、`st_ino`：證明來自「我們自己建立、還開著的檔」，不是改名之後再從目的路徑讀（REV3-A12 P2-1：改名成功到讀身分之間，目的路徑若被換檔，證明會記到替代檔）；
     - 再用 `renamex_np(…, RENAME_EXCL)` 原子地裝到目的檔：目的檔已存在就失敗（`EEXIST` → `fileWriteFileExists`），不動原檔；改名不換 inode，裝上的就是開著的那一個；
     - 描述子一直開著到這次匯入結束：檔案還有人開著，inode 不會被回收、重用，比對不會撞到「剛好拿到同一個 inode 的別的檔」；
     - 複製、開檔或安裝失敗時關掉描述子、刪掉自己的暫存檔再丟出錯誤，目的檔一律沒被碰過。
  2. **`catch` 的清理**換成 `ForkImportGuard.removeImportedAudio(meeting)`：
     - 沒有這場會議的安裝證明（沒帶錄音、複製失敗、安裝失敗）就什麼都不刪；
     - 有證明時，先用 `renamex_np(RENAME_EXCL)` 把目的檔原子地移到一個獨占的名字（`.ma-import-hold-<UUID>`）；
     - 在那個名字上 `lstat` 比對 `st_dev`、`st_ino` 是不是證明裡的那一個、而且是一般檔；
     - 對得上才 `unlink`（不遞迴、不跟著符號連結），檢查結果，失敗寫 log（路徑、errno）；對不上就移回原名；
     - 移不回去（原名又被占用）時不刪：留在 `.ma-import-hold-<UUID>`，log 寫原本的名字、留下的名字和原因，可以找回來；
     - 先移走再比對，所以比對和刪除之間同名路徑被換掉，也刪不到別的檔；
     - 不管結果都關掉描述子、放掉證明。
  3. **證明綁定這次匯入**（REV3-A12 P3-1）：成功的路徑沒有 fork 的接點，用上游 `importPackage` 自己的 `defer`（函式結束時刪掉解開封包的暫存資料夾）當作「這次匯入結束」：
     - 對那個資料夾掛一個 `DispatchSource`（vnode delete、rename），資料夾被刪就放掉證明、關掉描述子；
     - **可能失敗的監看準備在 `RENAME_EXCL` 安裝之前做完**（REV5-A12 P2）：先用 `O_EVTONLY` 開資料夾、建好還沒啟動的 `DispatchSource`。開不了（例如描述子用完，`EMFILE`）就走安裝失敗的路徑：關掉暫存檔的描述子、刪暫存檔、丟出錯誤，目的檔沒被碰過，上游的 `catch` 刪掉會議。
     - 安裝成功之後只做不會失敗的事：建證明、放進紀錄、啟動監看。上一版在安裝之後才開資料夾，開不了就當作「匯入結束」丟掉證明；之後寫資料庫失敗時，清理沒有證明、不刪，留下沒有會議的錄音。
     - 失敗的路徑在清理時就放掉了，之後資料夾被刪只是收起監看；
     - 資料夾沒刪成（上游的 `try?`）時，下一次安裝先把「解開的資料夾已經不在」的舊證明放掉。不另外加接點。
- **兩種暫存名字分開：**
  - `.ma-import-tmp-`：這次複製中的暫存檔，失敗就刪；
  - `.ma-import-hold-`：清理時移開、比對中的檔。只在移不回去時留下，可能是別人的錄音，log 寫明位置。
  - 都不做自動清掃（REV3-A12 P3-2）。暫存檔刪不掉時，log 寫檔名和 errno（REV5-A12 P3）。程式在複製或安裝當中被結束時留下的 `tmp`，同樣不自動清，留給以後有需要再處理。
- 結果：
  - 目的檔已存在：匯入失敗，原檔內容不變，沒有半場會議，沒有暫存檔。不管來源是可讀、不可讀還是消失。
  - 複製到一半失敗：只清自己的暫存檔。
  - 安裝之後才失敗（寫資料庫等）：只刪安裝的那一個檔。
  - 安裝之後、清理之前目的路徑被換成別的檔：比對不上，移回原名，不刪替代檔。
  - 成功、失敗之後都沒有留下證明和描述子。
- **沒選的做法：**
  - 用錯誤碼推斷（上一版）：見上。
  - `insertMeeting` 避開已存在的檔名：改了檔名規則，還是證明不了安裝之後那個檔沒被換掉。
- **接點：** 多改「複製錄音」那一行（+1），同時照 §F0.7 第三次整併收 1 行（`reloadDetail` 的 `.speakerTags`），總數維持 99。
- **一般錄音匯入（`Importer.importFile`）有同樣的同名碰撞：** 複製或搬移因為目的檔已存在而失敗時，清理一樣刪掉目的檔。IG2 照同一套所有權規則修好，見 §F17.5。
- fork 其他刪錄音的地方都已經擋住空的 `audioFile`：
  - 錄音匯入（`Importer`）一定有副檔名；
  - 編輯會議、壓縮、永久刪除先看 `hasAudio`。

### F17.2 外面來的時間（A2）

- **原因：** 字幕的時間碼用 `Double(...)` 解析，`"inf"`、`"nan"` 也解得出來。`AppModel.importTranscript` 的 `Int(最後一句的 end)` 遇到 inf 就當掉。封包的 JSON 可以寫 1e300，存進去後 `TimeFormat.subtitle` 的 `Int(seconds * 1000)` 會當掉。上游 5.5.0 的 `TimeFormat.stamp` 已經夾住，`subtitle` 沒有。
- **還有會議紀錄的文字時間（REV-A12 P2-2）：** 上游 `TimeFormat.seconds` 把「時:分:秒」各段轉成 `Int` 再乘 60 加起來，每段都轉得成 `Int`、乘起來溢位時 app 當掉。封包的 `info.notes`（摘要、決議、待辦、議題、待確認的時間）原樣存進去，載入會議時 `linkReviewItems` 就會掃到；整理工具、舊資料的紀錄也走這裡。
- **做法：** 規則同 `TimeFormat.stamp`：
  - 不是有限的數字當 0、負的當 0；
  - 上限 `1e9` 秒（`ForkImportGuard.clamp`）。
- **飽和：** 各段都有限、合起來溢位（字幕的 `Double` 變成無限、文字時間的 `Int` 溢位）或超過上限的，一律是上限 1e9，不是 0。
- **四個入口：**

| 入口 | 上游的位置 | 怎麼處理 |
|---|---|---|
| 字幕時間碼 | `TranscriptImporter.seconds`（`IO/Package.swift`） | `ForkImportGuard.seconds(parts)`：任一段是 inf、NaN 或負的，這個時間碼不收（那一句略過，跟格式不對的時間碼一樣）；加起來太大的夾到上限 |
| 封包的逐字稿 | `MeetingPackage.importPackage` 建 `Segment` 的那一行 | `start`、`end` 經過 `clamp` |
| 匯出字幕 | `TimeFormat.subtitle`（`Model/MeetingNotes.swift`） | `ForkImportGuard.subtitle`：資料庫裡已經有的怪時間也不讓 `Int()` 當掉 |
| 會議紀錄的文字時間 | `TimeFormat.seconds`（`Model/MeetingNotes.swift`） | `ForkImportGuard.textSeconds`：飽和累加。一般的值、格式（全形冒號、括號、「03:15–05:20」取開頭）結果不變；不是時間的照舊回 nil |

**倒退、零長度的 cue：**
- **匯入：** 照收不調整，跟上游一樣。字幕檔本來就可能有這種 cue；兩端都超過上限時會變成零長度（1e9 → 1e9），也照收。
- **匯出：** 照上游 `Exporters`（srt、vtt）既有的做法，結束時間先取 `max(end, start + 0.5)` 補足最短 0.5 秒，再交給 `TimeFormat.subtitle` 夾到上限後格式化。所以倒退、零長度的 cue 匯出時會有 0.5 秒；開始時間在上限附近時，補足後又被夾回上限，仍可能是零長度（例如 1e9 → 1e9）。

**顯示安全與入庫正規化的分別（REV-A12 P3-2）：**

| 資料 | 入庫 | 顯示、匯出 |
|---|---|---|
| 逐字稿時間（字幕、封包） | 正規化（上面兩個入口） | 安全 |
| 會議紀錄的文字時間 | 原樣存字串 | 解析時飽和（入口 4），安全 |
| 封包的重點標記 | 原值（例如 1e300） | `TimeFormat.stamp` 已經夾住，安全 |
| 封包的畫面時間 | 原值，資料庫取非負（上游） | `TimeFormat.stamp` 已經夾住，安全 |
| F2 說話者標記 | 要求有限、非負、區間正序（F2 既有） | 安全 |
| 會議長度 | 解碼時就是整數（超出範圍解不出來、整個封包報錯） | 安全 |

- 重點標記用原值 seek（`Player.seek`）：IG2 驗過不當掉、播放位置在 0～會議長度，見 §F17.5。

### F17.3 接點

| # | 上游檔 | 那一行 | 功能 |
|---|---|---|---|
| 1 | `IO/Package.swift` | `catch` 裡 `ForkImportGuard.removeImportedAudio(meeting)`（換掉 `removeItem(at: meeting.audioURL)`） | F17.1 |
| 6 | `IO/Package.swift` | 複製錄音那一行 `try ForkImportGuard.installAudio(from: dir.appendingPathComponent(audioName), to: meeting)`（換掉 `copyItem(at:to: meeting.audioURL)`） | F17.1 |
| 2 | `IO/Package.swift` | `Segment(… start: ForkImportGuard.clamp(s.start), end: ForkImportGuard.clamp(s.end) …` | F17.2 |
| 3 | `IO/Package.swift` | `TranscriptImporter.seconds` 的 `return ForkImportGuard.seconds(…)` | F17.2 |
| 4 | `Model/MeetingNotes.swift` | `TimeFormat.subtitle` 的 `Int((ForkImportGuard.subtitle(seconds) * 1000).rounded())` | F17.2 |
| 5 | `Model/MeetingNotes.swift` | `TimeFormat.seconds` 的 `return ForkImportGuard.textSeconds(…)` | F17.2 |
| 7 | `Services/Importer.swift` | 複製錄音那一行 `try ForkImportGuard.installFile(from: url, to: meeting, db: db)`（換掉 `copyItem(at: url, to: meeting.audioURL)`） | §F17.5（IG2） |
| 8 | `Services/Importer.swift` | `catch` 裡 `ForkImportGuard.removeImportedAudio(meeting)`（換掉 `try? removeItem(at: meeting.audioURL)`） | §F17.5（IG2） |
| 9 | `Services/JobRunner.swift` | `compress` 的 `let output = ForkImportGuard.compressOutput(job.meetingId)`（換掉 `audioDir` 加 `"<id>.m4a"`） | §F17.5（IG2） |

- 先照 §F0.7 第二次整併收 5 行（99 → 94），加上 1～5 號是 99。
- 6 號（REV2-A12）再照 §F0.7 第三次整併收 1 行，維持 **99**。
- 7～9 號（IG2，2026-12-14）：那時是 97，先照 §F0.7 第八次整併收 2 行，97 − 2 + 3 = **98**。

### F17.4 驗證（check.sh 第 19 項，`scripts/fork/f17-import-guard-check.py`）

DEBUG 版、暫存 `SHIYIN_HOME`、測試 bundle id，跑真的匯入、匯出（`import`、`export package`、`exporttranscript`）。
- 每個斷言前先核對前置（REV-A12 P3-3）：匯入真的失敗（錯誤訊息變成新的一句）、真的有新會議、匯出的回執是 `ok`。
- 前置的名稱用「前置／」開頭。

**A1：**
- 在 `audio/` 放兩個假的別場錄音和 `recording/`，在暫存資料庫加觸發器（`package` 來源的會議寫逐字稿時 `RAISE(ABORT)`）。
- 沒帶錄音的封包：失敗後 `audio/`、`recording/`、兩個檔都在（內容逐位元組相同），沒有多出會議。
- 帶錄音的封包：只刪這次複製進來的檔。
- **目的檔已存在**（先在 `audio/` 放「下一個會議 id.wav」）：
  - 來源可讀；
  - 來源讀不到：DEBUG 的 `maimport fault unreadable` 在複製前把來源改成 000，`copyItem` 回 513（封包裡記的 000 權限解開後不會照用，試過不能拿來重現）；
  - 來源消失：DEBUG 的 `maimport fault vanish` 在複製前刪掉來源，回 260。
  - 三種都要：匯入失敗、錯誤訊息正是那個來源狀態的那一種（已存在／沒有權限／沒有此檔案）、原檔逐位元組不變、沒有多出會議、`audio/` 沒有 `.ma-import-*` 暫存檔。
- `unreadable`、`vanish` 在失效對照（guard off）時也照做，才能重現修正前「來源失敗、目的檔本來就在」的情況。
- **複製到一半失敗**（`maimport fault partial`：暫存檔寫好後、安裝前丟出錯誤）：暫存檔清掉、目的檔沒有出現、沒有多出會議。
- **安裝之後才失敗**（觸發器在寫逐字稿時失敗）：這次裝上的錄音被刪、別場的檔在、沒有暫存檔。
- **安裝之後目的路徑被換檔**（`maimport fault swap`：改名成功之後的第一步，在建證明之前，把裝上的檔移到別處、在目的路徑放一個替代檔；再用觸發器讓匯入失敗）：清理比對不上、移回原名，替代檔逐位元組還在。注入點在建證明之前，以後若改回「安裝後從目的路徑取身分」，這個案例一定 FAIL（REV5-A12 P3）。
- **監看準備失敗**（`maimport fault watchfail`：開解開封包的資料夾時當作失敗）：匯入失敗，目的檔沒有出現，沒有 tmp、沒有半場會議，證明和描述子都是 0。
- **證明會放掉**：成功的匯入、失敗的匯入之後，`maimport proofs` 回報的證明數和開著的描述子都是 0。
- 拿掉觸發器、沒有撞名時，同一個封包照常匯入，錄音內容對。

**A2：**
- srt、vtt 有 inf、nan、負數、太大、溢位（`1e308:1e308:00`）、倒退、零長度的 cue：
  - app 還在；
  - 收下的正好是：正常、太大（1e9）、溢位（1e9）、倒退（照原樣）、零長度（照原樣）；
  - 其他略過。
- 封包的逐字稿 1e300、-5 變成 1e9、0；重點標記 1e300 照存、選這場不當掉。
- 封包的紀錄時間（摘要、議題、重點、待確認）是 `9223372036854775807:00`：
  - 確認真的存進去；
  - 匯入、選別場、選回這場都不當掉；
  - `maimport seconds` 核對上游 `TimeFormat.seconds`：`01:02:03` 是 3723、`03:15–05:20` 是 195、`[12：34]` 是 754、溢位和 `99999999:00:00` 是 1e9、`abc` 是 nil。
- 舊資料：直接在暫存資料庫把一場的紀錄改成溢位的時間、一句改成 1e300：
  - 選這場不當掉；
  - 匯出 srt 的回執是 `ok`，第一句照原樣，1e300 那句是 `277777:46:40,000`。
- 「選這場不當掉」都要讀回 `state` 的 `selection` 和 fork 的 `detailMeetingId`，等於那一場才算（REV2-A12 P3-2）。

**DF23 第三次整併（F2 標記）：** 在錄完的會議上 `tagspeaker add`、`tagspeaker delete`，每次讀回 `state` 的 `speakerTags`，要跟資料庫的標記一致。

**DF23（F4）：** `maimport topics 100/300/600`：
- 等價：跟上游 `shownTopic` 逐一相同，`topicBranches` 對得上，顯示一半；
- 線性：600 個的時間不超過 100 個的 12 倍、不超過 50 ms。

**失效對照**（`maimport guard off`，DEBUG 才有：`ForkImportGuard` 回到修正前的寫法），六條都要 FAIL，各自的前置要成立才算命中（6/6）：
- A1 沒帶錄音 → `audio/` 被刪；
- A1 目的檔已存在、來源讀不到（513）→ 原檔被刪（上一版的錯誤碼推斷也會這樣；guard off 回到最早的寫法）；
- A1 安裝後目的路徑被換檔 → 替代檔被刪；
- A2 封包時間沒夾；
- A2 srt 負數、太大沒擋沒夾；
- A2 文字時間不飽和：`99999999:00:00` 回 3.6e11。對照的回執要有 `seconds` 欄位、而且正好等於舊的值才算命中（REV2-A12 P3-2）。

對照前先清掉主案例留下的溢位紀錄時間：guard off 時重讀到它們就是修正前的當掉，由主案例守住，不是這裡的對照。

會讓 app 當掉的情況（inf 的字幕、溢位的文字時間、匯出 1e300）不拿來當對照，當掉會在使用者畫面上跳出系統的「意外結束」視窗。

### F17.5 後續：一般錄音匯入、壓縮、暫存資料夾、極大的重點時間（IG2，DF31）

requirements F17.4。REV-A12 P2-1、P3-2、REV5-A12 P3 留下的四項，2026-12-14 使用者要求開始做。

**1. 一般錄音匯入（`Importer.importFile`）**
- **原因：** `insertMeeting` 之後 `copyItem`（或復原當掉的錄音時 `moveItem`）到 `meeting.audioURL`，`catch` 一律 `removeItem(at: meeting.audioURL)`。目的檔本來就在時（還原舊資料庫後下一個會議 id 撞到留下的錄音），`copyItem`、`moveItem` 不覆寫、失敗，清理卻把那個檔刪掉。來源讀不到、中途消失時，失敗的是來源，結果一樣。
- **做法：照 §F17.1 的所有權規則，兩個接點：**
  1. **複製那一行**換成 `ForkImportGuard.installFile(from: url, to: meeting, db: db)`：獨占的暫存檔（`.ma-import-tmp-`）、改名之前從開著的描述子 `fstat` 取身分、`renamex_np(RENAME_EXCL)` 不覆寫地裝上、描述子開著到這次匯入結束，跟封包共用同一段程式（`install`）。
  2. **`catch` 的刪除**換成 `ForkImportGuard.removeImportedAudio(meeting)`（跟封包同一個函式）：沒有這次安裝的證明就不刪；有證明時移到 `hold` 名字比對身分，對得上才刪。
- **「這次匯入結束」（放掉證明）：** 安裝之後只剩 `db.enqueue`（排轉錄工作）會失敗。每 0.25 秒查一次這場有沒有工作（`jobs`，查詢在 `ForkImportGuardJobs.swift`；`ForkImportGuard.swift` 不碰 `AppDatabase`，資料庫升級檢查會編它），看到就是成功結束；最多 1 分鐘。之後才失敗的話（實際上不會），清理沒有證明、不刪，留下的錄音不是別人的。
- **搬移（`move: true`，復原當掉的錄音）不加接點：** `moveItem` 不覆寫，目的檔本來就在時失敗、沒有證明，清理什麼都不刪；錄音檔留在 `recording/`，下次開啟再試（上游 design §20.6）。搬移成功之後才失敗時，上游把它搬回原處，不刪。
- 沒選：用錯誤碼推斷（REV2-A12）；在 `insertMeeting` 避開已存在的檔名（改了檔名規則，§F17.1）。

**2. 壓縮（`JobRunner.compress`）**
- **原因：** 輸出前先 `try? removeItem(at: audio/<id>.m4a)`（`AVAssetExportSession` 不覆寫），名字被別的檔占用時刪到它。
- **做法（避開，一個接點）：** `let output = …` 那一行換成 `ForkImportGuard.compressOutput(job.meetingId)`：依序對 `<id>.m4a`、`<id>-1.m4a`、`<id>-2.m4a`…用 `open(O_CREAT | O_EXCL | O_NOFOLLOW)` **原子地佔下**第一個沒人用的名字（建一個空的佔位檔），已經有檔（含符號連結、壞掉的連結）就換下一個；換過名字時 log 寫原本的名字和改用的名字。
  - 上游接著 `removeItem` 刪的就是這個自己建的空佔位檔。檢查和佔下是同一個系統呼叫，中間沒有空檔（REV-IG2 P2：上一版用 `lstat` 找空的名字再回傳，`lstat` 之後、刪除之前別人建了同名檔就會被刪）。
  - 佔下之後別人用不覆寫的方式（`O_EXCL`、`copyItem`、`moveItem`、F17 的 `RENAME_EXCL`）建同名檔都會失敗，檔留在他們自己那邊。上游刪掉佔位檔之後、輸出開始之前（同一個工作裡緊接著的兩行）如果有人建了同名檔：`AVAssetExportSession` 不覆寫（實測回「Cannot Save」、原檔內容不變），壓縮工作失敗、wav 留著，那個檔也不被刪。
  - 唯一擋不住的是有人用「改名蓋過去」的方式換掉佔位檔（`rename` 不帶 `RENAME_EXCL`，例如 `Data.write(.atomic)`），fork 和上游寫 `audio/` 的地方都沒有這樣寫 `<id>.m4a` 的。
  - 佔不下（不是「已經有檔」的錯誤，例如 `audio/` 不能寫）時回傳 `<id>-<UUID>.m4a`（猜不到的名字，沒佔），上游的刪除刪不到別人的檔，輸出照樣會失敗、工作報錯。
  - 會議的錄音檔名寫在資料庫（`setAudioFile`），播放、匯出、編輯、刪除都照資料庫的檔名，不看 `<id>` 的規則。
  - 沒選「先輸出到獨占的暫存檔、完成後 `RENAME_EXCL` 裝到空的名字」：上游輸出之後直接 `setAudioFile(output.lastPathComponent)`、刪 wav，中間沒有 fork 能接手改名的地方，要多加接點；佔位檔在同一個接點裡就做到同樣的所有權保護。
- 沒選：失敗（壓縮工作報錯、留著 wav）：使用者看不懂為什麼一直壓縮不了，還要自己去找那個檔；自己上一次壓縮失敗留下的半個檔也會擋住之後的每一次。避開的代價：上一次壓縮失敗留下的 `<id>.m4a` 不會被刪（沒有證明是自己的），留在 `audio/`。

**3. 解開封包的暫存資料夾刪不掉**
- **原因：** 封包的證明靠「解開的資料夾被刪、改名」放掉（§F17.1 第 3 點），上游刪資料夾用 `try?`，刪不掉時證明和描述子一直留著；下一次安裝的修剪也只清「資料夾已經不在」的。
- **做法（不加接點）：** 「這次匯入結束」多兩個訊號，都在安裝之前準備好（可能失敗的開檔在 `RENAME_EXCL` 之前，同 REV5-A12 P2）：
  - **資料夾裡的來源錄音被刪、改名：** 上游 defer 的 `removeItem` 先刪資料夾裡的檔、最後才刪資料夾，資料夾本身刪不掉時（例如 `tmp/` 不可寫）來源錄音照樣先被刪，收得到；
  - **時間到：** 10 分鐘（裡面的檔也刪不掉時的保底；封包匯入在安裝之後還要寫逐字稿、複製文件，給得寬一點）。
  - 不是因為資料夾被刪而放掉的，2 秒後資料夾還在就寫 log：`import: temp folder was not removed: <路徑>`（等一下再看，是因為來源錄音先被刪、資料夾接著才刪）。下次啟動上游的 `cleanUpPreviousRun` 會清 `tmp/`。
- 放掉之後匯入如果才失敗（實際上 defer 是匯入的最後一步），清理沒有證明、不刪，留下的錄音不是別人的。

**4. 極大的重點時間**
- 驗證結果，不改程式：`Player.seek` 是 `max(0, duration > 0 ? min(秒數, duration) : 秒數)`。載入後夾到會議長度；載入前（`duration` 還是 0）`CMTime(seconds: 1e300, preferredTimescale: 600)` 是正無限（不是數字），AVPlayer 不理這次 seek、照樣從原本的位置播（單獨的 AVPlayer 小程式驗過，見 check 表 #25）。畫面上的時間經過 `TimeFormat.stamp` 夾住（§F17.2）。

**DEBUG**（`maimport`，§F17.4 的指令之外）：
- `fault keepdir`：封包安裝成功後把 `tmp/` 改成 555（資料夾裡的檔刪得掉、資料夾刪不掉）；`fault keepall`：資料夾也改成 555（只剩時間到）。權限由測試改回來。
- `deadline <秒>`：證明最多留多久（0 是正式的 10 分鐘、1 分鐘）。
- `release legacy|on`：legacy 是失效對照，封包的證明只在資料夾被刪、改名時放掉（IG2 之前）。
- `proofs` 多回報 `leftDirs`（放掉證明時還在的資料夾）。
- `compress <會議 id>`：排一個壓縮工作（上游轉錄完、設定開著才排）。
- `fault compressrace`：壓縮決定輸出名字之後，模擬別人用 `RENAME_EXCL` 把一個檔（內容固定）裝到同一個名字；`compressclaim off|on`：off 是失效對照，回到上一版的 `lstat` 找名字、不佔。
- `topicband <第幾段> <輸出> [upstream]`：§F0.7 第八次整併的回歸。
- 啟動參數 `-maImportGuardOff YES`（只有 DEBUG 讀）：啟動時就是 `guard off`，給「復原當掉的錄音」的失效對照用（復原在控制通道開之前）。

**驗證（check.sh 第 25 項，`scripts/fork/f17-ig2-check.py --control`）：** 另外開一次 DEBUG 版。
- 1：先放「下一個會議 id.wav」再 `import` 錄音（來源可讀、`fault unreadable`、`fault vanish`）→ 匯入失敗（錯誤訊息有這個檔名）、原檔逐位元組不變、沒有半場會議、沒有 `.ma-import-*`；觸發器讓排轉錄工作失敗 → 只刪這次裝上的檔、別的檔在；`fault swap` → 替代檔還在；成功（觸發器把排好的工作改成 cancelled，不真的轉錄）→ 錄音內容對、證明放掉。
- 復原撞名：app 關著時放 `recording/<沒有這場會議的 id>-x.wav` 和下一個會議 id 的錄音，重開後 log 有復原失敗、原檔不變、錄音檔留在 `recording/`、沒有新會議。
- 2：帶 wav 的封包匯入後放同名的 `<id>.m4a`，`maimport compress` → 原檔逐位元組不變、會議的錄音是 `<id>-1.m4a`、wav 刪掉。
- 2 的競態（REV-IG2 P2）：`maimport fault compressrace`：`compressOutput` 決定名字之後、上游刪除之前，模擬別人用不覆寫的方式（`RENAME_EXCL`）把一個檔裝到同一個名字 → 那個檔不被刪（裝不上、留在原處），壓縮照常裝到佔下的名字、會議的錄音指向它、wav 刪掉。
- 3：`keepdir`、`keepall`＋`deadline 3` → 證明、描述子在幾秒內是 0，`leftDirs` 和 log 都有那個資料夾。
- 4：選帶 1e300 重點的那場，馬上 `seek 1e300 play`（可能還沒載入）、載入後 `seek 1e300` → app 還在，位置是 0～會議長度（載入後正好是會議長度）。
- 5（第八次整併）：`maimport topicband` 在紀錄分頁點第二段 → 從那段開始播放、紀錄頁收到捲到那個議題的請求；在逐字稿分頁只播放。
- **失效對照**（前置要成立才算命中）：`guard off` 時 1 的可讀、讀不到兩條和 2、2 的競態一定 FAIL；`maimport compressclaim off`（上一版：`lstat` 找空的名字、不佔）時 2 的競態一定 FAIL；`release legacy` 時 3 一定 FAIL；`topicband … upstream`（上游原本的閉包）時 5 一定 FAIL；`-maImportGuardOff YES` 啟動時復原撞名一定刪掉原檔。4 沒有改程式，沒有對照。

## F18. 多聲道麥克風正確降成單聲道（F18，DF25）

requirements F18。上游 5.5.2（AGPL）把收音改寫成 Core Audio IO proc 解決同樣的問題；fork 不看、不抄，依 UPFIX 的問題描述在轉換前自己降聲道。程式在 `Fork/Capture/ForkMicDownmix.swift`。

### F18.1 原因

`StreamConverter.convert` 用 `AVAudioConverter(from: buffer 的格式, to: 16 kHz 單聲道)`、`downmix = true`。輸入超過 2 聲道（會議軟體開語音處理時內建麥克風變 3 聲道）時，AVAudioConverter 的 downmix 輸出全是 0（UPFIX 用同樣的設定離線證實：1、2 聲道振幅 0.5，3 聲道有 layout 的兩種都是 0）。

### F18.2 做法

- `StreamConverter.convert` 開頭加一行接點：`let buffer = ForkMicDownmix.monoIfNeeded(buffer, for: self)`（`// MA-FORK(F18)`）。`for: self` 讓每個 `StreamConverter`（麥克風、電腦聲音各一個）有自己的狀態。狀態用 Objective-C 的 associated object 掛在那個 `StreamConverter` 上（retain），`StreamConverter` 釋放時狀態跟著釋放（REV2-B1 P3：上一版的 `NSMapTable` weak key，key 清空後 value 可能留到表重新調整大小）。不另外加接點。
- `monoIfNeeded`：
  - 聲道數 ≤ 2：回傳原本的 buffer（同一個物件），後面照舊，結果逐位元組相同。
  - 聲道數 > 2：先算每個聲道的平均能量；能量大於門檻（1e-10，約 -100 dB）的聲道算有聲音。沒有一個聲道有聲音就是全 0（本來就是靜音）。有聲音的聲道照下面的規則變成同取樣率的 Float32 單聲道 non-interleaved buffer，再交給後面的轉換。
  - **平均或單一聲道**（REV-B1 P2：有聲音的聲道反相時平均會抵消）：
    - 先算有聲音的聲道逐樣本平均（mix），跟「這些聲道互不相關時 mix 該有的能量」比：q = mix 的平均能量 ÷（有聲聲道的平均能量 ÷ 有聲聲道數 N）（REV2-B1 P2-1：上一版沒有乘 N，N 條互不相關時比值是 1/N，6 條不同的聲音 0.167 被當成抵消）。
    - q 只看聲道之間的相關：互不相關約 1（不管 N 是多少），完全同相是 N，有負相關（反相）才會小於 1。
    - q 小於 0.4：改用單一聲道。q 大於 0.6：回到平均。0.4～0.6 之間照上一個 buffer 的模式（滯後）。
    - 例：同相 q = N；兩個或六個不同的聲音約 1，照樣平均；等幅反相 `[x, -x]` 是 0、`[x, -0.9x]` 約 0.006、`[x, -x, y]` 約 0.33（平均後只剩 1/3 的音量），都改用單一聲道；`[x, -x, y, z]` 是 0.5，在滯後區間。
    - 單一聲道選哪條：上一個 buffer 用的聲道如果還有聲音、能量至少是最大聲那條的 1/4，就繼續用（穩定）；否則換成最大聲的那條（同樣大聲時取編號小的）。
    - 模式或聲道換了時，這個 buffer 的前 256 個樣本從「上一個模式算出的值」線性淡入到「新模式的值」，不會有爆音。
    - **格式改變時重新開始**（REV2-B1 P2-2）：每個 buffer 比對格式（聲道數、取樣率、樣本格式、interleaved、layout），跟上一個 buffer 不同就把模式重設成平均、不淡入（舊格式的值不能拿來淡入）、重記格式的 log。收到 1、2 聲道（不走降聲道）時也清掉這個 converter 的格式紀錄（只查、不建立狀態），之後回到多聲道一律重新判斷，不沿用之前選的聲道編號。
  - 只平均有聲音的聲道：語音處理的多出來的聲道可能是空的，全部平均會讓音量掉成 1/N。
  - 支援 Float32、Int16、Int32 的 interleaved 和 non-interleaved（整數換算成 -1～1）；其他格式（例如 Float64）照原樣交給後面（不比修改前差）。
  - 每個 buffer 照它自己的格式處理；聲道數中途改變時，後面的 `StreamConverter` 照舊看到格式不同就重建。
  - **效能**（REV-B1 P3）：單聲道的 `AVAudioFormat`、輸出 buffer 依取樣率在狀態裡重用，不在每個 buffer 配置（輸出 buffer 在 `convert` 裡同步用完，下一個 buffer 才會覆寫）。離線量 3、6 聲道每個 4096 樣本的 buffer 處理時間。
  - **log**（F18.6）：每個 `StreamConverter` 第一次收到 3 聲道以上、或格式改變（含從 1、2 聲道回到多聲道）時，`log.info` 記「downmix N channels at R Hz」（只有數字，沒有音訊內容）；切換成單一聲道時記一行，同一個 converter 5 秒內最多一行（REV2-B1 P3：模式在門檻附近反覆時不洗 log）。正式版也看得到（`log stream --predicate 'subsystem == "com.weiwei.shiyin"'`）。
- 電腦聲音（process tap）也經過同一個 `StreamConverter`：3 聲道以上同樣受惠，1、2 聲道不變（現在的 tap 是雙聲道）。
- DEBUG：
  - `maaudio downmix off|on`：off 時 `monoIfNeeded` 原樣回傳（失效對照，回到修正前）；
  - `maaudio downmix nocancel|cancel`：nocancel 時一律平均、不檢查抵消（抵消保護的失效對照）；
  - 離線測試另有拿掉 N 校正、拿掉格式重設的失效對照開關（只在 DEBUG）。

### F18.3 驗證（check.sh 第 20 項，`scripts/fork/f18-mic-downmix-check.py`）

- **離線：** 從 repo 抽出真的 `CaptureFormat`、`StreamConverter`（`AudioSources.swift`）和 `ForkMicDownmix.swift`，跟修改前（`2c60fe6b`）的 `StreamConverter` 一起編成小程式，餵 440 Hz、振幅 0.5 的正弦波：
  - 1、2、3、4、6 聲道；有 layout（`DiscreteInOrder`、`Unknown`）／沒有 layout（只有 1、2 聲道建得出來）；interleaved／non-interleaved；Float32／Int16；
  - 3 聲道以上：輸出峰值在 0.45～0.55；其中一個聲道是空的時也一樣（只平均有聲音的）；全部空的是 0；
  - 1、2 聲道：輸出跟修改前的 `StreamConverter` 逐位元組相同；
  - 失效對照：拿掉降聲道（off）時 3 聲道以上的峰值是 0。
  - 抵消（REV-B1）：等幅反相 `[x, -x, 0]`、接近反相 `[x, -0.9x, 0]` 的峰值在 0.45～0.55；失效對照（nocancel）時等幅反相是 0；
  - 多條不相關（REV2-B1）：6 條 220～770 Hz、4 條不同頻率（各自在 buffer 裡整數週期）照樣平均，輸出等於「預期的平均先做成單聲道交給修改前的 `StreamConverter`」；失效對照（拿掉 N 校正）時 6 條的案例 FAIL；
  - 格式轉移（REV2-B1）：同一個 converter 先 `[x, -x, 0]` 進入單一聲道，再 2 聲道、再 4 聲道 `[x, -x, y, z]`（q = 0.5，在滯後區間）並換取樣率；或直接 3 → 4 聲道：4 聲道那一段的模式是平均、輸出跟全新 converter 逐位元組相同；失效對照（拿掉格式重設）時沿用第 0 聲道、FAIL；
  - 第 0 聲道是空的 `[0, x, x]`；兩個不同的聲音 `[440 Hz, 660 Hz, 0]`：輸出跟「把預期的平均先做成單聲道再交給修改前的 `StreamConverter`」相同（加權的預期）；
  - Int32 的 interleaved／non-interleaved；
  - 同一個 converter 依序收 2 → 3 → 2 聲道、48 kHz → 44.1 kHz：每段都有聲音，2 聲道那兩段跟修改前逐位元組相同；
  - 連續 buffer：反相一直持續時只換一次模式；從「單一聲道」換到另一條反相聲道時，輸出相鄰樣本的跳動不超過正常波形的斜率上限（沒有爆音），失效對照（不淡入）時會超過；
  - 每個 buffer（4096 樣本、48 kHz）3、6 聲道的處理時間（報告數字）。
- **app 內：** DEBUG 版 `maaudio downmix <音檔> <輸出.json>`：用 AVAudioFile 讀多聲道 WAV（3、4、6 聲道），每 4096 個樣本一個 buffer 交給真的 `StreamConverter`，回報輸出的樣本數和峰值；on 時峰值在範圍內、off 時是 0。不開麥克風。
- 整併（§F0.7 第四次）的回歸：#5、#6。
- 錄音相關的回歸：#7（暫停麥克風的錄音檔、即時逐字稿的混音）、#12。

## F19. 外部程式結束後不再等背景程序（F19，DF27）

requirements F19。上游 5.5.3（AGPL）也修了這個問題；fork 不看、不抄，依 UPFIX 的問題描述自己寫。程式在 `Fork/Services/ForkSubprocess.swift`。

### F19.1 原因

上游的 `Subprocess.run` 用兩個執行緒對 stdout、stderr 做阻塞讀取（`availableData`、`readDataToEndOfFile`），`terminationHandler` 再用 `DispatchGroup.notify` 等兩個都讀到結尾（EOF）才回報。EOF 要等**所有**持有管線寫入端的程序都關掉：CLI 開的背景程序（`sleep 40 &`、MCP 伺服器、hook）繼承了 stdout、stderr，CLI 結束了它們還開著，`run` 就一直等。取消時 JobRunner、提問呼叫 `Subprocess.terminate()`：CLI 還在跑時，Foundation 的 `Process.terminate()` 會把 SIGTERM 送到它的整個程序群組（實測：`sh -c 'sleep 20 & …; sleep 30'` terminate 後背景的 sleep 也結束），這種情形上游已經停得下來；但 CLI 已經結束時 `terminate()` 什麼都不做（`isRunning` 是 false），背景程序照樣佔著管線，3 秒後的 SIGKILL 也只看 CLI 本身；`task.cancel()` 不會讓 `withCheckedThrowingContinuation` 提早返回。所以失敗時要等背景程序，CLI 結束後再按取消也停不了（UPFIX 的取消測試在 3 秒時按，看不出背後的等待）。

### F19.2 做法

- `Subprocess.run` 開頭加一行接點：`if ForkSubprocess.enabled { return try await ForkSubprocess.run(self, input: input, timeout: timeout, onLine: onLine) }`（`// MA-FORK(F19)`）。上游的本體留著，DEBUG 的失效對照（`masubprocess off`）時照舊走上游的寫法。fork 的實作從 `Subprocess` 的 `process`（internal）讀出呼叫端設定的執行檔、參數、環境變數、工作目錄，自己用 `posix_spawn` 啟動（見下面「程序群組」）、建管線、讀、收結果，回傳同樣的 `SubprocessResult`、逾時丟同樣的 `SubprocessError.timeout`；`Process` 物件本身不啟動。
- **讀管線不阻塞**：stdout、stderr 的讀取端設 `O_NONBLOCK`，各用一個 `DispatchSourceRead`，全部狀態（兩條的資料、行緩衝、是否結束）只在同一個序列 queue 上改，沒有共用的可變狀態、不用鎖。可讀時讀到 `EAGAIN` 為止（每次事件最多 16 次 64 KB，太多就等下一次事件，讓同一個 queue 上的其他事件有機會跑），讀到 0 就是 EOF。stdout 照舊逐行回呼 `onLine`（在這個 queue 上依序呼叫）。
- **CLI 結束後**（`terminationHandler` 轉到同一個 queue）：
  - 兩條都已經 EOF：馬上回報（沒有背景程序時跟上游一樣快）。
  - 還有沒 EOF 的：最多再等 **2 秒**（`drainGrace`）。時間到時做**有上限的最後排空**（REV-UF3 P2-1）：每條管線用 `ioctl(FIONREAD)` 取那一刻積著的位元組數，只讀這麼多（最多再讀到 EOF 為止），就取消 `DispatchSource`、在它的 cancel handler 裡關掉讀取端（`FileHandle.close()`，不會跟別的執行緒同時讀同一個描述子），然後回報。不讀到 `EAGAIN`：背景程序一直在寫時可能永遠讀不到 `EAGAIN`，會把同一個 queue（另一條管線、SIGKILL、回報）一起拖住。`FIONREAD` 失敗時當成 0（不再讀）。log 記一行「subprocess exited, pipes still held; stopped waiting after 2 s」（只有秒數）。
  - **為什麼 2 秒、而且不會截掉輸出：** 管線的寫入是同步寫進核心的緩衝區，緩衝區滿了寫的人會被擋住，所以 CLI 能結束，就表示它寫的東西都已經在緩衝區裡（或已經被讀走）；管線是先進先出，CLI 寫的資料排在背景程序之後才寫的資料前面，所以截止時把當下積著的位元組讀完，就讀完了 CLI 寫的全部。2 秒只是給「外層啟動器先結束、真正的程式稍後才寫完」這類情形一點餘裕，又讓失敗最多多等 2 秒（原本 40 秒、甚至不會結束）。正常情形 EOF 跟 CLI 結束幾乎同時，不會等。
- **取消**：`ForkSubprocess.run` 包在 `withTaskCancellationHandler` 裡；JobRunner、提問的取消本來就會 `task.cancel()`。取消時：
  - CLI 還在跑：送 SIGTERM 給 CLI 的程序群組（`killpg`），3 秒後再送一次 SIGKILL（`killGrace`，跟上游的 `terminate()` 同樣的 3 秒）。CLI 結束後不等 2 秒，讀完管線裡剩下的就回報。
  - CLI 已經結束、只剩背景程序佔著管線：同樣送給程序群組，並且馬上做有上限的最後排空、回報。
  - 還沒啟動就取消：`posix_spawn` 一回來、記下 pid 之後，在開始監看程序結束（第一次查結束狀態、可能馬上回收）**之前**就送（REV2-UF3 P2：上一版在監看之後才送，CLI 馬上結束時可能先被回收，之後的群組訊號被「已回收」擋掉，背景程序活下來）。另外回報前再檢查一次：有取消、逾時卻還沒送過訊號的，先送再決定回收時間。訊號只送一輪（SIGTERM、3 秒後 SIGKILL）。
  - 回報的結果跟上游取消時一樣（CLI 被訊號結束的 `SubprocessResult`），後面照舊：工作已經是「已取消」，JobRunner 不顯示失敗。
- **逾時**：跟上游一樣到時間 CLI 還在跑才算逾時，改成送給整個程序群組（SIGTERM、3 秒後 SIGKILL），丟 `SubprocessError.timeout`。
- **程序群組**（REV-UF3 P2-2）：上一版用 `Process` 啟動、`run()` 之後才 `getpgid(pid) == pid` 確認群組；CLI 啟動後馬上結束時，查詢時它已經是殭屍或被 Foundation 回收，`getpgid` 回 `ESRCH`（實測：子程序結束、還沒回收時 `getpgid` 就是 `ESRCH`），群組裡的背景程序就送不到。改成：
  - 用 `posix_spawn` 加 `POSIX_SPAWN_SETPGROUP`（pgroup 0）啟動：子程序一開始就是新群組的組長，群組編號就是 `posix_spawn` 回傳的 pid，不用事後查。送訊號前再確認這個編號大於 1、不等於 app 自己的 `getpgrp()`，絕不會送到 app 自己的群組。
  - **延後回收**：CLI 結束時用 `waitid(…, WEXITED | WNOWAIT)` 取結束狀態、不回收；等這次 `run` 不會再送訊號了（回報時沒有取消、逾時；或取消、逾時後 3 秒的 SIGKILL 送完）才 `waitpid` 回收。殭屍還在，它的 pid（也就是群組編號）就不會被別的程序拿去用，所以 `killpg` 不可能打到不相干的群組。實測組長是殭屍時 `killpg` 照樣送到群組裡的背景程序。
  - 結束偵測：`DispatchSource.makeProcessSource(.exit)`，啟動後再用 `WNOHANG` 查一次（已經結束的也接得到，實測殭屍也會觸發）；註冊完成時（registration handler）再查一次，CLI 結束前另外每 0.5 秒查一次當保險：CLI 正在結束（剛收到 SIGTERM）時 kqueue 的註冊可能不成功、事件不會來（FIX2-UF3 實測：啟動前取消、一啟動就送 SIGTERM 時偶爾卡住）。結束狀態照 `Process` 的意思換算：正常結束是 `.exit` 加結束代碼，被訊號結束是 `.uncaughtSignal` 加訊號編號。
  - `posix_spawn` 的設定：參數陣列（`argv[0]` 是執行檔路徑，同 `Process`）、環境變數照 `process.environment`（呼叫端給的；沒有時用 app 的）、工作目錄照 `process.currentDirectoryURL`（`posix_spawn_file_actions_addchdir_np`）；stdin（沒有輸入時是 `/dev/null`）、stdout、stderr 用 `dup2` 接上；`POSIX_SPAWN_CLOEXEC_DEFAULT` 讓子程序只拿到這三個描述子（同時跑的其他子程序的管線不會漏進來，否則別的 CLI 會佔著這次的管線）；`POSIX_SPAWN_SETSIGDEF`（所有訊號回到預設）、`POSIX_SPAWN_SETSIGMASK`（不擋任何訊號），app 忽略的 SIGPIPE 不會傳給 CLI。
  - 啟動失敗（找不到執行檔、沒有權限）丟 `NSPOSIXErrorDomain` 的錯誤（上游是 `Process.run()` 的錯誤），呼叫端照舊當成失敗；claude、codex 在呼叫前就檢查過裝了沒有。
  - CLI 的一般背景程序（shell 的 `&`、Node 的 `spawn` 沒有 `detached`）留在這個群組裡，會一起結束；自己 `setsid`／`setpgid` 出去的不在裡面（requirements F19.3 的限制）。
- **stdin**：照上游，在另一個執行緒寫完就關，寫入端設 `F_SETNOSIGPIPE`。背景程序拿著 stdin 卻不讀、輸入又超過管線緩衝時，那個寫入的執行緒會卡著（上游也一樣），但不會擋住回報；取消時群組被結束後就會返回。
- **`Subprocess.terminate()`**（上游）：fork 的實作不啟動 `Process`，`terminate()` 看 `isRunning` 是 false、不做事；JobRunner、提問的取消都是 `terminate()` 加 `task.cancel()`，由 fork 的取消處理（`withTaskCancellationHandler`）送給整個群組。`Subprocess` 只在這兩處被取消，沒有只呼叫 `terminate()` 的地方。
- **啟動設定的錯誤**（REV2-UF3 P3）：`posix_spawn_file_actions_*`、`posix_spawnattr_*` 的回傳碼、`strdup` 失敗都檢查，失敗時關掉已開的描述子、丟 POSIX 錯誤，不啟動；`FIONREAD` 遇到 `EINTR` 重試，其他錯誤記 log、當成 0。
- **完成時釋放**（REV-UF3 P3）：回報時取消逾時的計時（`DispatchWorkItem`）、程序結束的 `DispatchSource`；不再有 `terminationHandler` 的強參照鏈。啟動失敗時三條管線的兩端（含 stdin）都關掉。讀取端設 `O_NONBLOCK`、`FD_CLOEXEC` 失敗時不啟動，丟錯誤（不會降成阻塞讀取）。
- DEBUG：`masubprocess off|on`：off 時 `ForkSubprocess.enabled` 是 false，`run` 走上游原本的寫法（失效對照，回到修正前）。離線測試另有兩個失效對照開關：`unboundedDrain`（最後排空讀到 `EAGAIN`，上一版的寫法）、`lateGroupLookup`（結束時馬上回收、送訊號時才用 `getpgid` 查群組，上一版的時序）、`lateCancelOnLaunch`（啟動前的取消排在監看之後處理，FIX-UF3 的順序）；壓力開關 `exitBeforeWatch`（啟動後先等 CLI 結束才開始監看，讓「CLI 比監看早結束」的時序每次都發生）。

### F19.3 驗證（check.sh 第 21 項，`scripts/fork/f19-subprocess-check.py`）

- **離線：** 從 repo 抽出真的 `Subprocess.swift`（含接點那一行）和 `ForkSubprocess.swift`，加上最小的 `Paths.subprocessEnvironment`，編成小程式，用 `/bin/sh` 腳本當子程序：
  - (a) 馬上以 exit 1 結束、`sleep 40 &` 佔著管線：2 秒左右（上限 4 秒）回報 exit 1、stderr 完整；
  - (b) 成功、stdout 4 MB、stderr 1 MB（逐行，含最後一行沒有換行）：輸出逐位元組完整、`onLine` 的行數和內容對得上；同樣的大量輸出加上佔著管線的背景程序：照樣完整、2 秒左右回報；
  - (c) 取消：CLI 在跑（`sleep 30`，加一個背景 `sleep 40`）時取消，3 秒內回報、CLI 和背景程序都不在了（`kill -0`）；CLI 已經結束、背景程序佔著管線時取消，馬上回報、背景程序被結束；還沒啟動就取消；
  - 逾時：`timeout` 很短時丟 `SubprocessError.timeout`，背景程序也被結束；
  - 不會截掉：CLI 寫完 1 MB 立刻結束、背景程序繼續佔著管線，1 MB 都讀到；
  - 正常、沒有背景程序時回報的時間跟上游差不多（不多等 2 秒）；
  - 失效對照：`enabled = false`（上游的寫法）時 (a) 等到背景程序結束（測試用 `sleep 8`，至少 7 秒）；CLI 結束後才取消時也等到背景程序結束（至少 6 秒）。
  - TSan：同一個小程序用 `-sanitize=thread` 再編一次，跑 (a)、(b)、(c)，不能有 data race 的報告。
  - 持續寫入（REV-UF3 P2-1）：背景程序每 10 ms 在 stdout、stderr 各寫一行，CLI 寫完尾端後 exit 1：2 秒＋誤差內回報，CLI 的 stdout 尾行、stderr 尾端都在；背景程序用最快速度寫（`yes` 的 1 KB 行），`onLine` 每行花一點時間讓讀的一方追不上（管線一直有資料、讀不到 `EAGAIN`）：照樣 2 秒＋誤差內回報；失效對照 `unboundedDrain` 時這個案例超過期限（測試在 6 秒時結束寫的程序，才讓上一版的寫法停下來）。
  - 快速退出後取消（REV-UF3 P2-2）：CLI 開背景程序後馬上結束，在 2 秒等待裡取消，背景程序要結束，重複 20 次；失效對照 `lateGroupLookup` 時背景程序還活著（上一版是 `run()` 之後才查，CLI 結束得比查詢早時才出錯，時序不穩；開關把查詢固定排在回收之後，`getpgid` 一定是 `ESRCH`，讓這個時序每次都重現）。
  - 啟動前取消＋CLI 馬上結束（REV2-UF3 P2）：Task 先取消再 `run`，CLI 開背景程序後馬上 exit，重複 20 次，一般時序和 `exitBeforeWatch` 各一輪：背景程序每次都結束、回報是取消前的結束狀態；失效對照 `lateCancelOnLaunch`＋`exitBeforeWatch` 時背景程序活下來。
  - 延後回收：CLI 在跑時取消、不理 SIGTERM 時取消，送完 SIGKILL 後（4 秒）CLI 的殭屍已經回收（判斷 CLI 還在不在時，殭屍不算在跑）。
  - UTF-8：stdout、stderr 都是很長的中文行（一行幾十 KB，讀取段落一定會切在字中間），`onLine` 的每一行、stderr 都跟原文一樣。
- **app 內：** DEBUG 版用 `-debugToolDirectory` 指到假的 claude，`llmprovider claude`，示範會議 `resummarize`：
  - (a) 假的 claude 馬上失敗、`sleep 40 &` 佔著管線：工作在 6 秒內變成 failed、錯誤是假 claude 的 stderr；
  - (b) 假的 claude 照 `--json-schema` 產生最小的合法 JSON，前面加幾 MB 的輸出、stderr 也寫一 MB，再留一個佔著管線的背景程序：工作 done；
  - (c) 假的 claude 一直跑（`sleep 60`，加背景程序）：取消後工作是 cancelled，假 claude 和背景程序都在 5 秒內結束，執行位置空出來（下一個整理工作可以開始）；
  - 失效對照：`masubprocess off` 時 (a) 等到背景程序結束（測試用 `sleep 15`，至少 12 秒才 failed）。
- **整併（§F0.7 第五次）的回歸：** #4（Q）的 `brand-hooks-test`、`check-f1.py`；#3。
- 其他：#12（defaults 前後相同）。

## F20. 錄音中 app 不出聲（F20，DF28）

requirements F20。上游 5.7.0、5.7.1（AGPL）也修了這個問題；fork 不看、不抄，依 UPFIX 的問題描述自己寫。程式在 `Fork/Quiet/`。

### F20.1 出聲的地方（5.5.0 的程式）

| 聲音 | 上游的位置 | 什麼時候 |
|---|---|---|
| Tink | `AppModel.bookmarkFromHotKey`（⌃⌥⌘B） | 只在錄音中（`guard recorder.isRecording`） |
| Pop | `AppModel.micFromHotKey`（⌃⌥⌘M 暫停／繼續麥克風） | 只在錄音中 |
| 錯誤提示音（`NSSound.beep()`，就是 `NSBeep`） | `AppModel.micFromHotKey`，只有一個音源時 | 只在錄音中 |
| Pop | `AppModel.screenCaptured`（`Store/Screens.swift`，截圖） | 錄音中截圖 |
| 通知的預設聲音 | `Notifier` 的 10 種通知，都經過 `private func post(_:)` | 任何時候 |

### F20.2 做法（不新增接點）

- **通知：** `Notifier.post` 開頭既有的一行接點（`if ForkDebugPrompts.quiet { return }   // MA-FORK(F0)`）改成 `guard let content = ForkQuietRecording.notification(content) else { return }   // MA-FORK(F20)`，行數不變。
  - **判斷時間是交給系統的那一刻（requirements F20.2，FIX-UF5）。** `post` 先在 `Task` 裡等 `notificationSettings()`，權限還沒決定時再等 `requestAuthorization`（等使用者回答）、重讀一次設定，最後才 `center.add`。等的時間可能跨過錄音的開始或停止，所以不在 `post` 開頭判斷。
  - **怎麼在交出時判斷、又不加接點：** `ForkQuietRecording.install` 把 `UNUserNotificationCenter` 的 `addNotificationRequest:withCompletionHandler:`（Swift 的 `add(_:)`，async 版本也是同一個 Objective-C 方法）換成 fork 的版本（method swizzling，只換一次）。fork 的版本在主執行緒上讀當下的錄音狀態（不在主執行緒時先切到主執行緒再判斷、再交出）：錄音中、內容有聲音時，用 `mutableCopy()` 只設 `sound = nil`，以同一個 identifier、trigger 建新的 request 交給原本的 `add`；其他情形原樣交出。標題、內文、類別（按鈕）、userInfo 都隨複本保留。
  - 作用範圍：本程序所有經過 `add` 的通知。app 裡呼叫 `add` 的只有 `Notifier.post`（10 種通知都經過它），引導頁只查權限、不發通知。
  - `notification(_:)`（接點）：只處理 DEBUG 的 `-debugQuietPrompts`：開著時記下「如果現在交出」的判斷（DEBUG 紀錄）後回 nil，**在查權限、發送之前就攔下**，行為跟原本一樣；正式版原樣回傳。
- **錄音狀態從哪裡讀：** `ForkQuietRecording.install(model)` 記下的 model（弱參照）的 `recorder.isRecording`（含暫停麥克風）；不讀 `AppModel.shared`（`AppModel` 初始化中讀它會卡住）。model 不在了就當作不在錄音。
- **提示音（Tink、Pop）：** 上游的三個呼叫點都是 `NSSound(named:)?.play()`。fork 在啟動工作（`ForkStartup.install` 裡的 `ForkQuietRecording.install`）把 `NSSound` 的 `play` 換成 fork 的版本（Objective-C method swizzling，只換一次）：
  - 主執行緒上、錄音中：不播，回傳 false（跟播放失敗一樣，三個呼叫點都不看回傳值）。
  - 其他情形：呼叫原本的 `play`。不在主執行緒上的呼叫（app 裡沒有）照原樣播，不跨執行緒讀錄音狀態。
  - 作用範圍：換的是本程序 `NSSound` 的 instance selector，所以**本程序裡所有經過 `NSSound.play` 的聲音**（包括 AppKit、SwiftUI 內部若用 `NSSound` 播的）在主執行緒上、錄音中都不播；別的程序的聲音不受影響。只在主執行緒上判斷。產品程式碼裡呼叫 `play` 的只有上表的三處（`bookmarkFromHotKey` 的 Tink、`micFromHotKey` 的 Pop、`screenCaptured` 的 Pop）；之後有新的提示音也會自動在錄音中靜音。
- **錯誤提示音（`NSBeep`）：** C 函式，換不掉。它只出現在 ⌃⌥⌘M 的處理裡，所以 `ForkQuietRecording.install` 在上游設好 `GlobalHotKey.shared.onMic` 之後（`ForkStartup.install` 排在它後面）包一層：錄音中、只有一個音源（`!recorder.canPauseMic`，上游會 `NSSound.beep()` 然後不做事）時直接不做事；其他情形呼叫上游的 `micFromHotKey()`（裡面的 Pop 由上面的 `play` 處理）。
- **為什麼不改呼叫點：** 4 個呼叫點散在 `AppModel`、`Screens` 兩個上游檔，逐一改要 4 個接點，現在 99/100。用 `Notifier.post` 既有的接點加上啟動工作，就不用新增接點；上游 5.5.1 以後是 AGPL、fork 不跟，這幾個呼叫點不會再變。
- **系統設定：** 使用者在系統設定把通知的聲音關掉時照系統；fork 只在錄音中拿掉聲音，不會讓本來沒聲音的通知出聲。
- **DEBUG（驗證用，`Fork/Quiet/QuietDebug.swift`，指令 `maquiet`）：**
  - 試跑模式（啟動參數 `-maDebugDrySounds YES`，或 `maquiet dry on`）：`play` 和錯誤提示音都只記下「要播」，**不真的出聲**；
  - 紀錄：每次提示音、錯誤提示音、通知都記一筆（種類、名稱或標題、是否在錄音、有沒有聲音），`maquiet events <輸出.json>` 寫出、`maquiet clear` 清掉；
  - `maquiet sound <名稱>`：從主執行緒呼叫 `NSSound(named:)?.play()`（截圖的 Pop 走同一個 `play`，截圖本身要螢幕錄製權限、這台電腦的測試環境沒有）；
  - `maquiet notify <會議 id>`：呼叫真的 `Notifier.jobFinished`（轉錄完成），走 `post`；
  - `maquiet off|on`：off 是失效對照，錄音中照舊出聲（試跑模式下只記下、不真的出聲）。
  - **假通知中心**（`maquiet center fake <authorized|notDetermined>`、`maquiet center real`）：通知走完 `post` 的整條路（查權限、第一次授權、`add`），但都不碰系統：查權限照樣呼叫系統（不會跳出畫面）、權限狀態換成假的；`requestAuthorization` 不呼叫系統（不跳詢問），回答「允許」並把假的狀態改成 authorized；`add` 記下交出時的內容（有沒有聲音、當下是否在錄音）後直接回報成功，不交給系統。開著時 `-debugQuietPrompts` 不在接點攔下（反正不會發到畫面）。
  - **卡住等待**（`maquiet center hold on|off`、`maquiet center release`）：假通知中心開著時，查權限、授權詢問的回覆先卡住，`release` 才放行（hold 還開著時下一段等待會再卡住），用來在等待中切換錄音狀態；`maquiet events` 的 `pending` 是卡住幾個。
  - **切回真實（`maquiet center real`）不丟掉卡住的回呼（FIX2-UF5）：** 先清掉假狀態，再把卡住的回呼一律以「取消」完成：查權限的回呼交回系統查到的真實設定、授權詢問回答「不允許」，記成 `cancelled:<哪一段>`；async 的呼叫都會收尾，不會一直等。
  - **`-debugQuietPrompts` 的出口防護（FIX2-UF5）：** 只要 `-debugQuietPrompts` 是 YES，DEBUG 版的兩個真實出口一律不碰系統：
    - 授權詢問（交換過的 `requestAuthorization`）：假通知中心沒開時不呼叫系統，回答「不允許」，記成 `blocked:request`；
    - 送出（`ma_quietAdd` 轉交原本的 `add` 之前）：假通知中心沒開時不交給系統，以錯誤完成 completion（`Notifier.post` 記一筆 notification failed），記成 `blocked:add`。
    - 所以假通知中心關掉時還在等的工作（切回真實前已經開始的、剛被放行的、切回時以取消完成的）走到出口也會被攔下，不會在使用者畫面上跳出通知或授權詢問。接點的攔截（查權限前）照舊。
  - **失效對照 `maquiet guard off|on`：** 拿掉上面的出口防護；為了安全，這時走到出口也**不真的呼叫系統**，只記成 `real:request`、`real:add`（表示「沒有防護時這裡會交給系統」）再以同樣方式完成。
  - **失效對照 `maquiet early on|off`**：改回修正前的判斷時間（在 `post` 開頭判斷、交出時不再判斷）。

### F20.3 驗證（check.sh 第 22 項，`scripts/fork/f20-quiet-recording-check.py`）

另外開一次 DEBUG 版，加 `-maDebugDrySounds YES`（從啟動就不出聲）、`-debugQuietPrompts YES`（通知不發到畫面）：

- 不在錄音時：`maquiet sound Tink`、`maquiet notify` → 都「有聲音」（照舊）。
- 錄音中（`record-sim` 雙聲道）：`hotkey bookmark`（Tink）、`hotkey mic`（Pop，暫停）、暫停中的 `maquiet notify`、`maquiet sound Pop`（截圖的音效）、`hotkey mic`（Pop，繼續）、`maquiet notify` → 都「沒有聲音」，通知照樣有標題；選單列的星號、暫停狀態照舊（畫面回饋保留）。
- 錄音中只有一個音源（`record-sim` 單聲道）：`hotkey mic` → 錯誤提示音「沒有聲音」、沒有暫停。
- 真的別場轉錄完成：第一段錄音停止後馬上開始第二段，第一段的轉錄在第二段錄音中完成時，那則「轉錄完成」通知沒有聲音（轉錄太慢、沒在錄音中完成時記成略過，不算失敗）。
- 停止錄音後：`maquiet sound Tink`、`maquiet notify` → 又「有聲音」。
- 失效對照：`maquiet off` 時，錄音中的 Tink、Pop、通知、錯誤提示音都「有聲音」（試跑模式下只記下）。
- **跨錄音邊界（FIX-UF5，假通知中心＋卡住等待）：**
  - 不在錄音時 `maquiet notify`，卡在查權限時開始錄音，放行 → 交出時**沒有聲音**；
  - 錄音中 `maquiet notify`，卡在查權限時停止錄音，放行 → 交出時**有聲音**；
  - 第一次授權（`notDetermined`）：不在錄音時 `notify`，卡在查權限、開始錄音、再卡在授權詢問，放行 → 交出時沒有聲音，而且經過了授權詢問；
  - 失效對照：`maquiet early on` 時前兩項反過來（有聲音、沒有聲音），測試要判成不符。
  - 每一項結束、切回 `center real` 之前，等卡住的回呼清空（`pending` 為 0）。
- **切回真實時的進行中工作（FIX2-UF5）：** 假通知中心開著、卡在查權限時直接 `maquiet center real`（模擬審查指出的時序：切回時還有工作在等）：
  - 卡住的回呼以取消完成（有 `cancelled:settings`）；工作收尾時走到授權詢問或送出，被出口防護攔下（有 `blocked:request` 或 `blocked:add`），**沒有任何 `real:*`**（沒有一筆會交給真的系統）；
  - 失效對照：`maquiet guard off` 時同樣的時序出現 `real:request` 或 `real:add`，測試要判成不符。
- 整個過程不真的出聲：試跑模式的紀錄每一筆都是「沒有真的播」。
- 其他：#7（暫停麥克風；⌃⌥⌘M 經過 fork 的包裝）、#12。

## F21. 待確認可以連續回答（F21，DF29）

requirements F21。上游 5.7.0（AGPL）也修了這個問題；fork 不看、不抄，依 UPFIX 的問題描述自己寫。程式在 `Fork/Review/`。

### F21.1 上游的行為（5.5.0）

- `AppModel.submitReview`（待確認分頁的「送出」、卡片的就地回答都經過 `submitReviewDraft` 呼叫它）開頭 `readyForAction`：這場會議有排隊中或執行中的工作（`detailStatus.isActive`）就提示「還在處理中」、回 false。
- 沒被擋時：確認、略過（`db.resolveReviewItems`）直接改紀錄；要改內容的回答排一個 `revise` 工作（payload 是 `RevisePayload(answers:)`，用題目文字、時間、回答）。
- `revise` 開始時讀當下的紀錄，連同回答送整理工具，整份存回（`saveNotes`）。整理工具的工作一條線、一次一個，照 priority、id 的順序拿。
- 修正中的題目：`MeetingDetail.linkReviewItems` 看 `latestJob`（這場最新的工作）是排隊中或執行中的 `revise` 時，把它 payload 裡的題目算成「修正中」，待確認條、卡片不列、不算題數（R41.3）；工作失敗或取消就再出現。

### F21.2 做法

- **送出（接點 1）：** `submitReview` 開頭加一行 `if let queued = ForkReviewQueue.submit(self, answers: answers, dismissed: dismissed) { return queued }`。
  - `submit` 只在「可以排」時接手，其他情形回 nil、照上游（包括被 `readyForAction` 擋下）。可以排的條件：
    - 選到的會議有紀錄、不在垃圾桶、不是正在錄的那場；
    - 這場有排隊中或執行中的 `revise`，而且排隊中、執行中的非輔助工作全都是 `revise`（有別的處理照上游擋）。
  - 分類跟上游一樣（`YesNoAnswer`）：確認、「不是」沒填答案（等於略過）、略過、要改內容。要改內容的回答有、但整理工具沒設定或有問題時，照上游的訊息擋下（回 false，回答留著）。
  - **不重複：** 題目已經在排隊中或執行中的 `revise` 裡（同一題文字）就不再排。
  - **確認、略過：** 照上游馬上 `resolveReviewItems`；另外把它們的題目文字記進**執行中那個 `revise`** 的 payload（`RevisePayload` 以外的欄位 `maConfirmed`、`maDismissed`，上游解碼時忽略）。那個工作做完時（見下面），fork 依題目文字再從紀錄拿掉一次：整理工具用的是開始時的紀錄，存回時這些題目會跑回來。
  - **要改內容的回答：** 排一個新的 `revise`（`db.enqueue`，跟上游同一個方法），照 id 排在前一個後面；整理工具一次一個，所以前一個做完才開始、讀的是前一個存回的紀錄。
  - 提示「已排在目前的修正之後，完成後接著處理」（新字串，l10n）；其餘跟上游一樣（`reviewFinished`、匿名統計），回 true（畫面清掉這幾題的回答）。
- **修正中的題目（接點 2）：** `linkReviewItems` 裡 `let asked = Set(payload.answers.map(\.question))` 改成 `let asked = ForkReviewQueue.asked(meeting.id, payload)`：最新那個 `revise` 的題目，加上這場其他排隊中、執行中的 `revise` 的題目和 `maConfirmed`、`maDismissed`。上游只看最新一個，排了兩個時前一個的題目會又出現（可以再答一次）。
- **做完時再拿掉確認、略過：** `ForkReviewQueue.install`（`ForkStartup`）包住 `runner.onFinished`（跟 F20 包 `GlobalHotKey.onMic` 一樣）：`revise` 做完或失敗時，payload 有 `maConfirmed`、`maDismissed` 就依題目文字（`MeetingNotes.questionKey`）從現在的紀錄拿掉，再呼叫上游原本的 `onFinished`。`onFinished` 在 `JobRunner.execute` 裡、下一個工作開始之前同步呼叫，所以下一個 `revise` 讀到的紀錄已經拿掉了。被取消的工作不會呼叫 `onFinished`：題目回到待確認（跟上游取消時一樣）。
- **model、資料庫從哪裡讀：** `install` 記下的 model（弱參照）和它的 `db`；`asked` 在 `MeetingDetail` 裡呼叫，用 `LockedValue` 存的資料庫參照，不跨執行緒碰 model。
- **邊界（requirements F21.3）：** 都交給上游處理排隊工作的方式，fork 不另外存東西。
  - 移到垃圾桶、永久刪除、「取消」：上游 `runner.cancel(meetingId:)` 取消這場所有排隊中、執行中的工作，排著的 `revise` 一起取消；永久刪除時工作跟著會議刪掉。
  - 結束 app：排著的 `revise` 在資料庫裡，下次開啟照 priority、id 接著做；執行中的改回排隊、從頭重做，`maConfirmed`、`maDismissed` 在 payload 裡，做完照樣再拿掉。
  - **意外結束達上限（FIX-UF4，REV-UF4 P2）：** 上游 `JobRunner.start` 先 `requeueRunning()`：執行中的工作 `crashes + 1`，達 2 次直接改成 failed，**不經過 `onFinished`**。如果 `revise` 已經存回紀錄（`saveNotes`）、還沒到 `onFinished` 就意外結束（連續兩次），確認、略過的題目會留在存回的紀錄裡、永久回來。做法：`ForkReviewQueue.install`（`ForkStartup`，在 `runner.start()` 之後；兩個都在主執行緒同步跑完，工作迴圈的 `Task` 要等它們跑完才開始取工作）掃這種工作再拿掉一次：
    - 對象：`kind = revise`、`status = failed`、payload 有 `maConfirmed` 或 `maDismissed`、還沒處理過的。不看 `crashes` 的門檻（上游改門檻也不受影響），一般失敗的在 `onFinished` 已經處理、有記號，不會再做。
    - 冪等：拿掉之後（不論有沒有找到題目）在 payload 記 `maReapplied = <這個工作的 id>`；`onFinished` 的路徑也記。以後再開 app 不再做，所以之後的修正又問了同一題文字時不會被舊工作拿掉。「重試」會複製 payload 成新的工作，記號的 id 不同，新工作照樣處理。
    - 拿掉的做法跟 `onFinished` 同一段（依題目文字、`resolveReviewItems`）。不新增上游接點。
  - 前一個失敗：下一個照樣開始；失敗那一批的題目不再算修正中，回到待確認。
  - 回答的題目在前一個修正後不見了或改了字：照樣送整理工具（回答本身還是對的），確認、略過找不到就不做事。
- **DEBUG（`Fork/Review/ReviewQueueDebug.swift`，指令 `mareviewqueue`）：**
  - `mareviewqueue state <會議 id> <輸出.json>`：這場的 `revise` 工作（狀態、錯誤、題目、`maConfirmed`、`maDismissed`、`maReapplied`）、修正中的題號、最近的提示；
  - `mareviewqueue off|on`：off 是失效對照，`submit` 一律回 nil（回到上游：處理中就擋）；
  - `mareviewqueue reapply off|on`：off 是失效對照，修正做完時不再拿掉期間確認、略過的題目。
  - 啟動參數 `-maReviewQueueStartupOff YES`（只有 DEBUG 讀，只在這次執行有效、不寫設定）：失效對照，啟動時不掃意外結束達上限的 `revise`（掃描在 `install` 裡、控制通道還沒開，所以用啟動參數）。

### F21.3 驗證（check.sh 第 23 項，`scripts/fork/f21-review-queue-check.py`）

另外開一次 DEBUG 版，用假整理工具（`scripts/dev/fake-llm-server.py`，`llmprovider`、`llmurl` 指過去，`delay` 讓每次修正等幾秒），示範會議放 4 題待確認：

- 回答第 1 題（要改內容）→ 第 1 個 `revise` 開始；在它做完之前回答第 2 題、確認第 3 題、再回答第 4 題：
  - 都沒有「還在處理中」；有「已排在…」的提示；
  - 排了第 2、3 個 `revise`（第 2、4 題各一個），照順序；第 1～4 題都算修正中（不出現在待確認）；第 3 題馬上從紀錄拿掉，第 1 個做完存回後也不會再出現；
  - 假伺服器依序收到 3 個修正請求，回答分別是第 1、2、4 題的，沒有重複、沒有少；全部做完、沒有失敗。
- 同一題再送一次（排隊中）：不會多排一個。
- 取消：修正中、排隊中按「取消」（`cancel`），兩個都取消、題目回到待確認、排著的不再送整理工具。
- 失效對照：`mareviewqueue off` 時同樣的流程，第 2 題被「還在處理中」擋下、只有 1 個 `revise`，測試要判成不符；`mareviewqueue reapply off` 時，修正中確認的第 3 題被第 1 個修正存回的舊紀錄蓋回來。
- 假整理工具：`notes_sequence` 依序回幾份會議紀錄（第 1 個故意回還有第 3 題的舊紀錄）；測試腳本可能在連不到 127.0.0.1 的沙箱裡跑，改行為用 `--mode-file`（假伺服器每個請求前看這個檔），不用 `POST /__mode`。
- 意外結束達上限（FIX-UF4）：回答第 1 題、修正中確認第 3 題（記進 payload）後 `kill -9`；app 關著時把紀錄改回還有第 3 題的舊紀錄（等於已經存回）、`crashes` 設 1（等於前一次意外結束），重開：
  - 失效對照：帶 `-maReviewQueueStartupOff YES` 開，工作被上游標成 failed（「意外結束了 2 次」），第 3 題還在（復活）；
  - 不帶參數再開：第 3 題拿掉、payload 有 `maReapplied`；把第 3 題再放回紀錄（等於之後的修正又問了同一題）後重開：第 3 題留著（冪等，不重做）。
- 其他：#12、#5、#17（第六次整併）。

## F22. 電腦沒在播聲音時不誤報重新連接（F22，DF30）

requirements F22。上游 3.0 起的行為，fork 自己修；上游 5.5.1 以後（AGPL）有沒有修不看。程式在 `Fork/Capture/ForkTapIdle.swift`。

### F22.1 上游的行為（5.5.0）

- 電腦聲音（`SystemAudioSource.start()`）：全域立體聲的 process tap（排除自己），放進私有的聚合裝置（主裝置是預設輸出，`kAudioAggregateDeviceTapAutoStartKey: true`），`AudioDeviceStart` 後由 IOProc 送資料。
- **實測（SYSRESTART、F22SYS，macOS 27.2.1）：** 沒有程式在播放聲音時，coreaudiod 只把 tap 登記成 autostart context，IO 沒有開始，IOProc 一次都沒被呼叫；`afplay` 開始播放約 0.2 秒內開始送資料，播完之後照樣一直送（靜音的資料），25 秒內沒有再中斷。
- 看門狗（`Recorder.watchdog`，§20.2、R74.1）：每 0.05 秒一次，`writer.secondsSinceSamples(channel) > 3` 就記「stalled」、顯示提示、`restartSource`；重開完 5 秒內不再重開，之後間隔 `max(5, restartDelay(n))`（R74.2：2、4、8、16，最多 30 秒）；60 秒內 3 次以上顯示「一直在重新連接」。收到資料才「recovered」、提示消失。
- 所以沒播放時：開始錄音 3 秒就 stalled，之後每 5～16 秒重開一次，一直到有程式播放。只錄電腦聲音時，沒有資料的時間不會寫進檔案（只有雙聲道會補靜音），這是上游的行為，F22 不改。

### F22.2 做法

- **接點（1 行）：** `Recorder.watchdog` 裡 `if writer.secondsSinceSamples(channel) > 3 {` 換成
  `if ForkTapIdle.stalled(writer, channel, system: source == "both" ? channel == 1 : source == "system", since: restartedAt[channel]) {   // MA-FORK(F22)`。
  - `system`：這個聲道是不是電腦聲音（「麥克風＋電腦聲音」的第 1 聲道、「只錄電腦聲音」的第 0 聲道）。不是電腦聲音時一律回 `secondsSinceSamples > 3`（上游原樣）。
  - `since`：上游記的這個聲道最近一次重新連接完的時間（`restartedAt`，成功、失敗都記）；`nil` 表示還是開始錄音時那一次連接。
- **這次連接收過資料沒有：** 連接開始的時間＝`since`（換成 `systemUptime`），沒有 `since` 時是 fork 第一次看到這個 writer 的時間（開始錄音後的第一個 tick；writer 開始時把每個聲道的「最後收到」設成開始的時間）。最後收到資料的時間＝現在 − `secondsSinceSamples`。最後收到的時間晚於連接開始，就是這次連接收過。
- **判斷：**
  1. 不是電腦聲音、或 F22 關著（DEBUG 失效對照）：`secondsSinceSamples > 3`（上游）。
  2. 這次連接收過資料：`secondsSinceSamples > 3`（照上游，F22.2 的需求）。
  3. 這次連接還沒收過資料：**不算中斷**，除非保底成立（下面）。看門狗走 `else` 那一邊：之前記了 stalled 的（例如收過資料後中斷、重開後的新連接還在等播放）上游會記「recovered」、收起提示；fork 先記一行 `F22: system audio waiting for playback`（每次連接只記一次）說明原因。
- **保底（F22.3）：** 還沒收過資料、`secondsSinceSamples > 3`，而且「別的程式在播放聲音」連續 10 秒以上（從連接開始和開始播放兩者較晚的時間算），回 true，照上游的節奏重開。
  - 「別的程式在播放」：列 HAL 的 process 物件（`kAudioHardwarePropertyProcessObjectList`），PID 不是自己、`kAudioProcessPropertyIsRunningOutput` 不是 0 的有一個就算。會議助手自己的麥克風 engine 會讓自己的程序在跑輸出（揚聲器在預設的聚合裝置裡），所以一定要排除自己。
  - 讀 HAL 可能卡住（§50.2）：不在主執行緒讀。只在需要時（電腦聲音、還沒收過資料、超過 3 秒）在背景佇列查，最多每 2 秒一次，主執行緒用上一次的結果；查不到（錯誤）算「不知道」，不觸發保底（不誤報優先）。
- **狀態：** 跟著 writer（每次錄音一個）；換了 writer 就重設。只在主執行緒（看門狗）讀寫，背景查詢的結果用 `LockedValue` 交回。
- **DEBUG（`Fork/Capture/TapIdleDebug.swift`，指令 `matapidle`）：**
  - `matapidle off|on`：off 是失效對照，回到上游（`secondsSinceSamples > 3`）；
  - `matapidle silent on|off`：fork 判斷時把電腦聲音當成「從這次連接開始都沒收到資料」（模擬擷取還沒開始送；寫檔照樣）；
  - `matapidle playing on|off|auto`：保底用的「別的程式在播放」固定成有、沒有，或照真的查；
  - `matapidle state <輸出.json>`：這次錄音 fork 的狀態（連接開始、收過沒有、等播放、保底、最近的判斷）、`deviceWarning`、上游的 `restartInfo`。
- **不加的：** 不改上游的重開節奏、提示文字、`restartSource`；不關 `TapAutoStart`（DF30）。

### F22.3 驗證（check.sh 第 24 項，`scripts/fork/f22-tap-idle-check.py`）

另外開一次 DEBUG 版，`record-sim` 雙聲道（電腦聲音那一聲道是 `MirroredSource`，`system` 照 `source == "both"` 判斷）：

- 從沒送資料：`matapidle silent on` 後開始模擬錄音 20 秒：上游的 `restartInfo` 沒有第 1 聲道的重新連接、`deviceWarning` 一直是空的、fork 的狀態是「等播放」。
- 送過後中斷：正常錄 5 秒（收過資料）後 `recordstall 30 1`：3 秒多出現「電腦聲音的擷取中斷了，正在重新連接…」、重新連接；重開後新的連接還沒資料，就不再算中斷（提示收起、fork 記等播放）；停止模擬中斷後資料回來。
- 保底：`matapidle silent on`、`matapidle playing on`：10 秒多之後當成中斷、重新連接、出現提示。
- 失效對照：`matapidle off` 加 `silent on`：20 秒內有 2 次以上重新連接、出現提示，新測試會判成不符。
- 實機（不在 check.sh，要真的 tap；會出聲）：隔離 DEBUG 版（另外的資料夾、暫存 SHIYIN_HOME、`-debugQuietPrompts YES`、`-llmProvider none`、`-recordSource system`），`shiyinctl record start`：沒有任何播放 60 秒，log 沒有 stalled、restarted；`afplay -v 0.1` 播一段短音檔，電腦聲音那一軌從播放開始就有聲音（檔案開頭的能量）。
- 其他：#11、#5、#7、#12（第七次整併）。

## F23. 短句再確認的最低相似度（F23，DF32）

requirements F23。上游 R34、design §6.3.2、D92 的短句再確認，fork 加一個條件；上游 5.5.1 以後（AGPL）有沒有改不看。程式在 `Fork/Transcribe/ForkRecheckFloor.swift`。

### F23.1 上游的規則（5.5.0，`Transcribe/SpeakerRecheck.swift`）

- 說話者辨識之後，0.5～4 秒、使用者沒改過的句子各算一次 wespeaker 聲紋（10 秒窗、遮罩只標這一句），跟每位說話者的平均聲音（他 3 秒以上、最長的 20 句）比。
- `own` 是跟目前那位的相似度，`score` 是跟另一位最像的；`score - own >= 0.15` 就改成那一位。**不看 `score` 本身**：會議 44 的 36:28（seq 446）`own` 0.076、`score` 0.226，差距剛好過 0.15 就被改了（SPK44）。
- 轉錄（`TranscriptionPipeline.assignSpeakers`）、重新辨識說話者（`JobRunner.rediarize`，使用者改過的句子 `locked`）都呼叫同一個 `refine`。上游當初用 AMI 9 場、AISHELL-4 定 0.15（design §6.3.2：0.1 改錯變多，0.2～0.3 改對少一些），沒有試過最低相似度。

### F23.2 評估（2026-12-15，R34FLOOR）

方法照 design §6.3.2：隔離的 DEBUG 版（測試 bundle id、暫存 SHIYIN_HOME、資料庫和錄音的複本），`voiceprint-eval` 跑說話者辨識，`segment-embed <錄音> <時段> <輸出> 1`（跟 app 的 R34 同樣一次算一句）算每句的聲紋，離線照 `assignNumbering`、`refine` 的規則模擬，只換最低相似度。AMI 用標準答案的每一句當句子，說話者群對到標準答案的人（重疊時間最多的）；「沒重疊」是前後 0.2 秒內沒有別人在說話。這台電腦只有 AMI ES2004a、ES2004b 兩場（約 17、39 分鐘），沒有 AISHELL-4。

AMI 兩場合計，R34 檢查的句子（0.5～4 秒，516 句；R34 前 121 句對）：

| 最低相似度 | R34 改了 | 改對 | 改錯 | 錯改成別的錯 | R34 後正確 |
|---|---|---|---|---|---|
| 0（上游） | 77 | 42 | 9 | 26 | 154（29.8%） |
| 0.2 | 66 | 39 | 7 | 20 | 153（29.7%） |
| 0.25 | 62 | 38 | 5 | 19 | 154（29.8%） |
| **0.3** | 56 | 37 | **3** | 16 | **155（30.0%）** |
| 0.35 | 51 | 32 | 3 | 16 | 150（29.1%） |
| 0.4 | 43 | 29 | 1 | 13 | 149（28.9%） |

- 全部句子（770 句）：0 是 349（45.3%）、0.3 是 350（45.5%），0.35、0.4 降到 345、344。
- 沒重疊、2 秒內（41 句，R34 前 25 句對）：0 是改 9 句（改對 3、改錯 2、錯改錯 4），26 句對；0.2～0.4 都只改 2 句、都改對，27 句對。
- 使用者的會議（複本；只有手動改過說話者的短句有參考答案，4 場共 7 句）：
  - 會議 44：36:28 跟說話者 1 只有 0.226，下限 ≥ 0.25 就不會被改（這次用壓縮後的 m4a 重跑，差距 0.1498，剛好沒過 0.15；原本的 wav 有過，資料庫顯示當時被改了）。
  - 會議 24：兩句手動改回的短句，R34 都改錯（最像的 0.491、0.385）；0.3 擋不住，0.4 擋住其中一句。
  - 會議 35、21：手動改過的句子 R34 沒有動。
  - 全場 R34 改動數（沒有參考答案，看下限擋掉多少）：會議 44 8 → 4、會議 35 1 → 0、會議 24 24 → 22、會議 21 7 → 6（0 → 0.3）。
- 選 0.3：改錯 9 → 3（少三分之二），改對 42 → 37（少 12%），正確率是六個值裡最高；0.35 以上改對掉得比改錯多。限制：AMI 只有 2 場、使用者的參考答案只有 7 句，數字小；會議 24 那種「最像的有 0.4～0.5 但還是錯」的不在這次範圍（要更高的下限，改對會少很多）。

### F23.3 做法（1 行接點）

- `SpeakerRecheck.refine` 的 `guard` 第二行 `score - own >= margin else { continue }` 改成
  `score - own >= margin, ForkRecheckFloor.allows(score) else { continue }   // MA-FORK(F23)`。上游的函式簽章、其他行不變。
- `ForkRecheckFloor`（`Fork/Transcribe/ForkRecheckFloor.swift`）：`static let floor = 0.3`；`allows(score)` 回 `score >= floor`。DEBUG 有 `disabled`（`LockedValue`，失效對照用，回 true＝上游），正式版沒有這個開關。不加設定鍵。
- 轉錄、重新辨識說話者都經過 `refine`，一起生效；已經轉錄好的會議不重算。

### F23.4 驗證（check.sh 第 26 項，`scripts/fork/f23-recheck-floor-check.py`）

- 不開 app、不用模型：從 `SpeakerRecheck.swift` 取出 `guard let (best, score) = …` 到 `else { continue }` 這兩行（核對第二行就是 F23 的接點），包進小程式的 `decide(current:vector:centroids:)`（變數名稱跟 `refine` 一樣，`continue` 換成 `return nil`），跟 `ForkRecheckFloor.swift`（DEBUG）、`LockedValue.swift` 一起用 swiftc 編。
- 固定的聲紋（3 位說話者的單位向量、一句的向量，算出指定的相似度）：
  - 夠像：`own` 0.32、`score` 0.49 → 改。
  - 不夠像（會議 44 的 0.226）：`own` 0.06、`score` 0.226（差距 0.166，夠；Float 算 0.226 − 0.076 會略小於 0.15，差距那一關就先擋了，測不到下限）→ 不改。
  - 差距不足：`own` 0.40、`score` 0.50 → 不改。
  - 剛好在下限：`own` 0.10、`score` 0.30 → 改。
- 失效對照：`disabled = true`、或換成上游原本的那一行（`git show main:Sources/Shiyin/Transcribe/SpeakerRecheck.swift`，沒有時用寫在腳本裡的上游原文），「不夠像」那一句會被改，測試判成不符。
- 其他：I1（接點 99）、#2、#1（編譯）。

## F24. 只有輸出變了時麥克風的重開加退避（F24，DF33）

requirements F24（UPFIX B2，上游 GitHub #37、#34）。上游 5.5.2 以後的修法（AGPL）不看，依問題描述自己寫。程式在 `Fork/Capture/ForkOutputRestartPolicy.swift`（規則，只用 Foundation）、`Fork/Capture/ForkOutputRestart.swift`（屬性包裝 `@ForkMicUID`、接到上游的閘門）、`Fork/Capture/OutputRestartDebug.swift`（DEBUG 指令 `maoutput`）。

### F24.1 上游的行為（5.5.0，design §50.5）

- `MicrophoneSource` 收到 `AVAudioEngineConfigurationChange` 時，麥克風還是同一支、取樣率沒變（`onlyOutputChanged()`），就送 `onInterruption(false)`；其他送 `true`。通知在 AVAudioEngine 自己的執行緒送出，上游的閉包用 `Task { @MainActor }` 轉到主執行緒呼叫 `Recorder.scheduleRestart(channel, counted:)`。
- `scheduleRestart`：取消還沒做的那一次、重新排一次。`counted` 是 false 時固定等 `restartDelay(0)` = 0.3 秒、不記進 `restarts`；同一陣通知裡有一個 `true` 就算（`pendingCounted`）。每來一個通知就重新排，所以通知間隔一直小於 0.3 秒時重開會被一直往後推；間隔大於 0.3 秒時每個通知各重開一次。
- 結果：輸出一直變時麥克風一直重開（每次 `stop()`、`start()` 新的 AVAudioEngine，選單列的麥克風燈跟著閃），每次中間少錄一段；不算次數，所以沒有「一直在重新連接」的提示，也沒有上限。

### F24.2 規則（`ForkOutputRestartPolicy`，每個麥克風音源一份）

時間用單調時鐘（`ProcessInfo.systemUptime`，秒）。記下這個音源 60 秒內「交給上游的只有輸出變了的重開」的時間（`restarts`）、最後一次交給上游的時間（`lastForward`）、正在等的那一次（`holdUntil`）。

| 收到 | 條件 | 做什麼 |
|---|---|---|
| `counted` 是 true | — | 取消正在等的那一次，馬上照原樣交給上游（上游照自己的節奏、提示）；`lastForward` 記成現在 |
| `counted` 是 false | 正在等（`holdUntil` 有值） | 併進這一次，等待時間不變（**不延後**） |
| | 距離 `lastForward` 不到 0.3 秒 | 不另外交給上游（上游已經排好 0.3 秒後的重開、引擎本來就停著；交給上游只會把重開一直往後推） |
| | 60 秒內交給上游的不到 3 次 | 馬上交給上游（跟現在一樣，0.3 秒後重開），記一次 |
| | 第 4 次 | 等 1 秒再交給上游 |
| | 第 5 次起 | 等 2 秒再交給上游（上限） |

- 時間到了交給上游時記一次（`restarts`、`lastForward`）。60 秒前的紀錄丟掉：60 秒內沒再發生，下一次又是馬上重開。
- **數字的理由：**
  - 前 3 次馬上：跟上游算次數的節奏一樣（`restartDelay` 前兩次 0.3 秒、第 3 次起才拉長；這裡多給一次，因為只是輸出變了）。換一次輸出裝置、藍牙換協定常常是一陣 1～2 個通知，不受影響。
  - 上限 2 秒：等的時候麥克風本來就停著，等越久少錄越多；上游看門狗 3 秒沒資料就提示「麥克風中斷」並當成斷線重開（算次數）。2 秒加上上游的 0.3 秒、內建麥克風開始收音約 0.1～0.3 秒，在 3 秒之內，不會多出提示、也不會被看門狗搶先重開。
  - 合併不延後：通知一直來時，等待從這一陣的第一個通知算，最多 2 秒一定接回（上游的「每來一個就重排」在間隔 < 0.3 秒時會一直接不回來，fork 的 0.3 秒內不另外交給上游順便避開）。
- **效果（§F24.4 的模擬）：** 每 0.5 秒變一次、持續 30 秒：上游重開 60 次，fork 3 + 每 2 秒多 1 次 ≈ 16 次以內；麥克風每次停下到接回不超過 2.3 秒。偶爾一次（間隔 ≥ 20 秒）、一次 1～3 個通知的一陣：跟上游完全一樣。
- **取捨（寫給使用者看的）：** 一直變的時候，重開的次數少了，但在等的那 1～2 秒麥克風沒錄；輸出一直變的那段時間，上游每次接回後也很快又被停掉（下一個通知），錄到的本來就是零碎的。等待上限 2 秒、一定接回，錄音不停。

### F24.3 接到上游（不加接點，改寫 DF5 的 2 行）

- 上游 `AudioSources` 的 `MicrophoneSource`、`FileSource`（DEBUG 的模擬錄音）的 `@ForkLocked var deviceUID`（DF5，§F0.7 第七次整併）改成 `@ForkMicUID var deviceUID`，標 `MA-FORK(F24)`。行數不變（99）。
- `ForkMicUID`（`Fork/Capture/ForkOutputRestart.swift`）：
  - 裡面就是一個 `ForkLocked<String>`，讀寫照樣經過 `LockedValue` 的鎖（DF5 的同步不變；#11 的 TSan 測的就是 `ForkLocked`）。
  - 用屬性包裝的 `_enclosingInstance` 寫法（`@Published` 同一套）拿到音源本身。**讀**的時候順便 `attachOnce(音源)`：每個音源只接一次（包裝裡的 `Slot`，`NSLock`）；`onInterruption` 還是 nil（試錄聲音的 `VoiceEnrollment` 不設）就不接、之後讀時再看。
  - 接上＝把音源的 `onInterruption` 換成 fork 的閉包：收到時轉到主執行緒（`DispatchQueue.main.async`，上游原本也是轉到主執行緒）照 §F24.2 決定，交給上游時呼叫**原本的**閉包（上游的 `scheduleRestart` 照舊），所以上游的 0.3 秒、`pendingCounted`、`isRecording` 的檢查都照舊。
- **為什麼在讀 UID 時接、不會有資料競態：** 上游 `Recorder.begin` 先設 `onInterruption`、再呼叫 `start()`；`start()` 第一行就是 `let uid = deviceUID`，之後才建 AVAudioEngine、註冊 `AVAudioEngineConfigurationChange` 的通知。所以第一次讀 UID 時這個音源還沒有任何通知會進來，沒有別的執行緒在讀 `onInterruption`，換掉它是安全的。之後的讀（`restart()` 的 `start()`、`onlyOutputChanged` 裡的 `inputDevice()`）只看「接過了」、不再寫。`switchMicrophone`、`startSimulated` 是寫 UID（setter），不會觸發。
- **不用的做法：** 錄音開始後（包 `recorder.onStarted`）用 `Mirror` 讀 `Recorder` 的 private `sources` 再換閉包：那時引擎已經在跑，AVAudioEngine 的執行緒可能同時在讀 `onInterruption`（閉包是兩個字組、帶參考計數，讀寫同時發生可能用到已經釋放的 context），是真的資料競態。
- **停止錄音（REV-UF2 P3）：** `ForkStartup.install` 裡的 `ForkOutputRestart.install(model)` 包住上游 `AppModel` 設好的 `recorder.onFinished`（同 F21 包 `runner.onFinished`）：先 `recordingEnded()`——取消目前閘門正在等的計時器、把閘門標成失效、`current` 清成 nil——再呼叫上游原本的回呼。上游 `stop()` 在主執行緒依序 `cleanup()`（`isRecording` 變 false）、`onFinished`，中間沒有讓出主執行緒，等待中的計時器不會插進來；開始失敗的 `abort` 也走 `onFinished`。失效的閘門之後收到的通知、到點的計時器都不交給上游（記成 `stopped`）。DEBUG 的 `maoutput stopguard off` 拿掉這一步（失效對照）。
- 上一場還在等的那一次（保險）：每個新的錄音建立新的音源、新的閘門；閘門到點時不是最新接上的那一個（`ForkOutputRestart.current`）就不交給上游（`Recorder` 是同一個物件，交出去會重開到新的錄音）。
- 換麥克風（`switchMicrophone`）、權限允許後重接直接呼叫 `restartSource`，不經過 `onInterruption`，不受影響。電腦聲音（`SystemAudioSource`）沒有 `deviceUID`、只送 `true`，不接。
- **風險：** 依賴上游「先設 `onInterruption`、`start()` 一開始讀 UID、之後才註冊通知」的順序；上游改了時編譯不會報錯，只會退回上游的行為（或換閉包的時間不再安全）。寫進 manifest 的 `highRisk`；#27 一開始就從上游原始碼核對這三點的先後（REV-UF2 P2，見 §F24.4），不符就 FAIL，不靠 app 內的 `installed` 才發現。
- DEBUG：`ForkOutputRestartPolicy.disabled`（`LockedValue`）為 true 時每個通知都照原樣交給上游（失效對照）；`maoutput fire` 對最新接上的音源在背景執行緒送 `onInterruption(false)`。

### F24.4 驗證（check.sh 第 27 項，`scripts/fork/f24-output-restart-check.py --control`）

- **上游的先後（不開 app，REV-UF2 P2）：** 從 `Capture/AudioSources.swift`、`Capture/Recorder.swift` 的原始碼（略過註解、字串）核對 §F24.3 依賴的順序，任何一條不符就 FAIL：
  - `MicrophoneSource.start()`：讀 `deviceUID`（`let … = deviceUID`）在 `addObserver`／`AVAudioEngineConfigurationChange` 之前；整個類別只有 `start()` 註冊通知；`stop()` 有 `removeObserver`。
  - `FileSource.start()`：讀 `deviceUID` 在任何 `onInterruption` 之前。
  - `extension AudioSource` 的 `restart()` 是先 `stop()` 再 `start()`。
  - `Recorder.begin`：`audioSource.onInterruption =` 在 `audioSource.start()` 之前；`Recorder` 其他地方不設 `onInterruption`。
  - 失效對照：把上游原始碼改成錯的順序（通知註冊搬到讀 UID 之前、`stop()` 不拿掉通知、`begin` 先 `start()` 再設 `onInterruption`、`FileSource` 先送通知再讀 UID、`restart()` 先 `start()`）的副本，每一份都要判成不符。
- **離線（不開 app）：** `ForkOutputRestartPolicy.swift`、`LockedValue.swift` 用 swiftc（`-D DEBUG`）跟一支模擬時間的小程式編在一起，模擬計時器到點就 `fire`：
  - 只有一個通知：馬上交給上游。
  - 偶爾：0、20、40、100 秒各一個：都馬上。
  - 一陣：0.25 秒內 4 個：只交給上游 1 次。
  - 一直變：每 0.5 秒一個、30 秒（60 個）：交給上游的次數 ≤ 16；每個通知之後 2.0 秒內一定有一次交給上游（或它在上一次交給上游的 0.3 秒內），每次等待 ≤ 2 秒；第 4 次等 1 秒、第 5 次起 2 秒。
  - 停了 60 秒後再來一個：馬上。
  - 等的時候來了 `counted` 是 true 的：取消等待、馬上交給上游。
  - 失效對照：`disabled = true` 時「一陣」「一直變」判成不符。
- **閘門的停止（不開 app，REV-UF2 P3）：** 真的 `ForkOutputRestart.swift`（加上 `AudioSource`、`MicrophoneInput`、`log` 的替身）編成小程式：假的麥克風音源 `@ForkMicUID`、讀 UID 接上閘門，背景執行緒送 4 個通知讓第 4 個在等（1 秒），等待中呼叫 `recordingEnded()`，再跑 2.5 秒主執行緒：交給上游的次數停在 3、之後送的通知也不交；失效對照 `stopGuardDisabled = true` 時等待到點照樣交給上游，判成不符。
- **app 內（隔離的 DEBUG 版）：** `record-sim <音檔> 1 0`（只有麥克風，音源是 `FileSource`），`maoutput fire <次數> <間隔>` 在背景執行緒呼叫被包過的 `onInterruption(false)`（跟 AVAudioEngine 一樣不在主執行緒），從 log 數 `audio source 0 restarted`：
  - `installed` 是 true（開始收音時接上了，log 有 `F24: output restart backoff attached`）。
  - 1 個：1 次重開、在 1 秒內。
  - 每 0.5 秒 1 個、共 30 個（15 秒）：重開 ≤ 10 次，錄音沒停、通知停了之後麥克風的資料回來（`recorder.capture.received` 還在增加），`recorder.restarts` 沒有記錄、沒有「麥克風中斷」提示。
  - 失效對照：`maoutput off` 時同樣 30 個重開 ≥ 25 次，判成不符。
  - 等待中停止錄音（REV-UF2 P3）：送 5 個（間隔 0.4 秒）讓最後一個在等，馬上 `record stop`；3 秒後最後一個閘門沒有在停止後交給上游（`afterStop` 是 0）、log 停止後沒有 `audio source 0 restarted`；`maoutput stopguard off` 的對照 `afterStop` ≥ 1，判成不符。
- 其他：I1（接點維持 99）、#7（暫停麥克風的錄音）、#24（看門狗）、#12。
- 實機（不在 check.sh，要真的麥克風）：使用者照 tasks UF2 的步驟。

## F25. 開始錄音時先暫停麥克風（F25，DF34）

requirements F25（tasks MS1）。上游 v6.0.0 有類似的設定，上游 5.5.1 起是 AGPL，不看上游的程式，依需求自己寫。程式在 `Fork/Capture/ForkStartMicPaused.swift`（每個音源的閘、開始時要不要暫停，只用 Foundation）、`Fork/Capture/ForkStartMicPausedInstall.swift`（接到 `AppModel`、`Recorder`）、`Fork/Capture/StartMicPausedViews.swift`（設定列）、`Fork/Capture/StartMicPausedDebug.swift`（DEBUG 指令 `mastartmic`）。

### F25.1 上游的時間順序（5.5.0，`Recorder.begin`）

1. 建 `RecordingWriter`（還沒開始寫檔）。
2. 每個音源設 `onSamples`（交給 writer 的 `append`）、`onInterruption`，再 `start()`：麥克風（`MicrophoneSource`，DEBUG 是 `FileSource`）先、電腦聲音後。`start()` 在開始收音之前讀 `deviceUID`；AVAudioEngine 開起來後，音訊執行緒就開始呼叫 `onSamples`，writer 收進 `pending`。
3. `writer.start()`（每 0.1 秒寫一次檔、交給 `onMix`）、設好錄音的狀態（`micPaused = false`、`micPauses = []`、`isRecording = true`），開即時逐字稿、語言偵測，最後 `onStarted`（`AppModel` 在這裡註冊 ⌃⌥⌘M 等快捷鍵）。

所以手動暫停（`setMicPaused(true)` → `writer.setMicMuted(true)`）最早也在第 3 步之後，第 2 步到那時候收進來的麥克風聲音已經在 `pending` 裡，照時間寫進檔（`setMicMuted` 不改 `pending`）。

### F25.2 做法：開始收音那一刻先擋住，`onStarted` 時交給上游的暫停

- **擋住（第 2 步）：** 麥克風音源第一次讀 `deviceUID`（上游 `start()` 一開始、`installTap`／`engine.start()` 之前；`MicrophoneSource` 只先建了還沒開的 AVAudioEngine，`FileSource` 第一行就讀，都還沒開始收音）時，fork 決定這場要不要從 0 秒起暫停（§F25.3 的條件）。要的話把這個音源的 `onSamples` 包一層：「擋住」時送給上游的是**同樣長度的 0**（時間照樣往前走，跟電腦聲音對齊），不擋時原樣送。這時還沒有別的執行緒在讀 `onSamples`（同 §F24.3 換 `onInterruption` 的理由：引擎還沒開），換掉是安全的；之後只讀「擋不擋」的旗標（`LockedValue`），閉包本身不再換。
- **交給上游（第 3 步的 `onStarted`）：** `ForkStartup` 包住上游 `AppModel` 設好的 `recorder.onStarted`，先 `recorder.setMicPaused(true)`（上游的暫停：writer 改寫 0、`micPaused = true`、`micPauses` 從 `elapsed` = 0 開始一段），**再**放開擋住，最後呼叫上游原本的 `onStarted`。writer 先改成寫 0 再放開，中間沒有空隙；同在主執行緒、上游的 `tick` 還沒跑過，畫面和提醒第一次看到的就是「已暫停」。
- **之後都是上游的暫停：** 使用者按繼續（按鈕、選單、⇧⌘M、⌃⌥⌘M、錄音島）就是上游的 `setMicPaused(false)`，F25 不再介入；包過的 `onSamples` 一直是「不擋」（重新連接的 `restart()` 用同一個閉包）。
- **擋住的那一小段：** 從麥克風開始收音到 `onStarted`（同一個主執行緒的工作，通常幾毫秒～幾十毫秒）。這段 writer 收到的是 0：`heard`、音量都不算，`silentSeconds` 多算幾毫秒；`onStarted` 改成上游的暫停後，這些都照上游暫停的規則（暫停中不看麥克風的音量、提醒，繼續時重算）。writer 在 `Recorder.begin` 裡就 `start()`（`Recorder.swift` 的 `writer.start()`），計時器從 0.1 秒起每 0.1 秒寫一次檔、交給 `onMix`（`RecordingWriter.start()`），通常第一次寫檔時 `onStarted` 已經跑過。萬一主執行緒在 `writer.start()` 到 `onStarted` 之間停頓超過 0.1 秒，停頓期間每一次寫檔的 `micMuted` 都還是 false，`onMix` 走平均那一條（`RecordingWriter.drain`）：麥克風是擋住的 0，所以混音裡只有電腦的聲音、但音量約只有一半（還不是 F15.2 的「只用電腦聲音」）。收不收得到看接收端當時接上了沒有：
  - 即時逐字稿：`startLive` 裡 `live.start()` 完成後才非同步接上 `tap.setLive`，多半還沒接上；
  - 語言偵測：`startLanguageDetection` 同步接上 `tap.setDetector`，之後主執行緒才停頓的話會收到這幾批；
  - 影響多久看停頓多久，不是固定 0.1 秒；`onStarted` 改成上游的暫停後，下一次寫檔起就是 F15.2 的「只用電腦聲音」。
  - **錄音檔不受影響：** 錄音檔的兩個聲道分開寫（`RecordingWriter.drain` 每個聲道各自複製），麥克風聲道這段寫的是擋住的 0，電腦聲音聲道照原樣；平均只用在交給 `onMix` 的混音。
- **開始失敗：** 沒有 `onStarted`（`abort` 走 `onFinished`），擋住的音源跟著這場錄音丟掉；`ForkStartup` 也包 `recorder.onFinished`，清掉這場的狀態，不會帶到下一場。

### F25.3 什麼時候套用

在麥克風音源第一次讀 `deviceUID` 時判斷，全部成立才擋住：

| 條件 | 為什麼 |
|---|---|
| 設定 `maStartMicPaused` 開著 | F25.1，預設關 |
| 在主執行緒，`recorder.isRecording` 是 false | 一場錄音開始的那一次（`begin` 在主執行緒、`isRecording` 在音源都開了之後才設）；錄音中換麥克風、重新連接（背景佇列、`isRecording` 已經是 true）、新的麥克風音源都不套用 |
| `recorder.source` 是 `"both"` | F25.3：只錄麥克風、只錄電腦聲音不套用（只錄電腦聲音根本沒有麥克風音源） |
| 音源的 `onInterruption` 已經設了 | 錄音的音源（`Recorder.begin` 先設 `onInterruption` 才 `start()`）；試錄聲音（`VoiceEnrollment`）不設，不擋 |

- 每個音源只判斷一次（包裝裡的 `Slot`，同 F24）。`onStarted` 時只處理**這場**開始時擋住的那一個（`armed`）；`onFinished` 清掉。
- **設定列：** 放在既有的 `ForkRecordingSettingsRows()`（設定「錄音與轉錄 → 提醒與快捷鍵」最後的 fork 列，§F0.7），不加接點。理想的位置是「錄音來源」旁邊，但那要多一行接點（已經 99）。開關：「開始錄音時先暫停麥克風」，說明：「只在錄「麥克風＋電腦聲音」時有用：開始錄音時麥克風先暫停、只錄電腦聲音，要說話時按麥克風圖示或 ⇧⌘M 繼續。」

### F25.4 跟既有功能的關係（都是上游暫停麥克風的行為，F25 只是讓它從 0 秒開始）

- R116.3 看麥克風的提醒：`tick` 裡 `guard hasMic, !micPaused`，暫停中不算；繼續時 `setMicPaused(false)` 重算（`resetMicFloor`、`noisySeconds`、`quietSeconds`，writer 清掉麥克風最近的音量）。
- R18.8 麥克風全是 0 時重新連接：條件有 `!micPaused`、`writer.hasHeard(0)`，暫停中不會觸發。
- F15.2 即時逐字稿、語言偵測（§18.8）的混音：`micMuted` 時只用電腦聲音。沒人說話的提醒（§35.1）暫停中只看電腦聲音（`soundsLikeSpeech` 的 `micPaused ? [1]`）。
- F20 錄音中不出聲：`setMicPaused` 本身不播聲音（⌃⌥⌘M 的 Pop 在 `AppModel.micFromHotKey`），F25 不經過它。
- F24 的閘門：同一個 `@ForkMicUID` 讀取時各接各的（F24 換 `onInterruption`、F25 換 `onSamples`），互不影響。
- R116.4 暫停整個錄音再繼續：麥克風維持暫停，照上游。
- 錄音當掉後復原（`recoverRecordings`）：`micPauses` 只在正常結束時存，跟手動暫停一樣（上游的行為）。

### F25.5 驗證（check.sh 第 28 項，`scripts/fork/f25-start-mic-paused-check.py --control`）

- **離線（不開 app）：** 真的 `ForkStartMicPaused.swift`（加上 `AudioSource`、`MicrophoneInput`、`LockedValue`、`log` 的替身）編成小程式：假的麥克風音源，條件成立時讀 UID 後送進去的樣本變成 0、`release` 後原樣送；條件不成立（設定關、不是 both、在錄音中、沒有 `onInterruption`）時從頭就原樣送；同一個音源第二次讀不再判斷；DEBUG 的 `debugEarlySamples`（讀 UID 時立刻送 1600 個非零樣本）也擋成 0。失效對照：`ForkStartMicPaused.holdDisabled = true` 時擋不住，判成不符，`debugEarlySamples` 的樣本原樣送出。另外用合成的 16 kHz 雙聲道 PCM 跑 app 那段真的判斷（`judge_on`）：正常、讀回的 elapsed 晚 0.7～0.8 秒、麥克風晚一個音段才有聲音都要通過；繼續前 0.4～0.5 秒、0.1～0.2 秒、開頭 0.01～0.05 秒有聲音都要判成不符。
- **上游的先後：** 從上游原始碼核對 `Recorder.begin` 裡 `onSamples =` 在 `start()` 之前、`isRecording = true`／`onStarted?()` 在 `start()` 之後，`MicrophoneSource.start()`、`FileSource.start()` 在開始收音（`installTap`、`engine.start()`、送資料的 `Task.detached`）之前讀 `deviceUID`；改錯順序的 5 份副本（`isRecording = true`、`onStarted` 搬到開音源之前、`onSamples` 搬到 `start()` 之後、麥克風先 `installTap`、`FileSource` 先開送資料的工作）都判成不符。
- **app 內（隔離的 DEBUG 版，一次啟動）：** `mastartmic setting on|off` 只在記憶體蓋過設定（不寫 defaults），`record-sim` 40 秒的測試音（兩個聲道都有聲音）。`mastartmic early on`：判斷要擋之後、開始收音之前，`Slot.prepareOnce` 立刻從這個音源送 0.1 秒非零樣本（1 kHz 正弦波），固定在 `onStarted` 之前到 writer，不靠模擬錄音解碼的快慢（只在 DEBUG，Fork 目錄，不加接點）：
  - 開著、雙聲道：擋住真的攔到 `onStarted` 之前的樣本（`mastartmic state` 的 `last.zeroed` ≥ 1600、錄音檔開頭 0.15 秒麥克風是 0）；`state` 一開始 `micPaused` 是 true；約 6 秒時 `micpause off`；停止後讀錄音檔：麥克風聲道 0～繼續前都是 0（峰值 ≤ 4）、之後有聲音。「繼續前」用資料庫 `mic_pauses` 的結束時間定位（`setMicPaused(false)` 時的 `elapsed`＝`writer.recordedSeconds`；`early on` 讓麥克風聲道一直多 1600 個樣本，這個值就是麥克風聲道的位置，解除後下一個音段才有聲音，2026-12-16～17 三場實測錄音檔差 0 個樣本），查到結束前 0.1 秒（一個模擬音段；已經壓成 m4a 時再減一個 AAC 音框 0.07 秒）；`micpause off` 後讀回的 elapsed 只用來另外檢查結束時間在它之前 1.5 秒內（實測晚 0.7～0.8 秒），不拿來定位；電腦聲音一直有；`mic_pauses` 一筆、從 0 秒開始、結束在繼續的時間附近。
  - 關著、雙聲道：開頭兩個聲道都有聲音、沒有 `mic_pauses`（跟現在一樣）。
  - 開著、只錄麥克風（`record-sim … 0`）：開頭有聲音、`micPaused` 是 false、沒有 `mic_pauses`。
  - 失效對照一：`mastartmic hold off`（只關擋住，`onStarted` 的交接照做）＋設定開著、雙聲道：開頭 0.15 秒麥克風漏出那段樣本、`zeroed` 是 0，「開著、雙聲道」的判斷判成不符；但 `micPaused` 一開始是 true、`mic_pauses` 仍從 0 秒開始（證明正例靠的是擋住，不是後面的暫停）。
  - 失效對照二：`mastartmic off`（整個 F25 不做，上游的行為）＋設定開著、雙聲道：開頭麥克風有聲音，判成不符。
- 模擬錄音（`FileSource`）自己送第一段的時間看解碼多快，不一定早於 `onStarted`（2026-12-16 第一次跑：擋成 0 的有 1600 個樣本），所以 app 內用 `mastartmic early on` 固定先送一段；真的麥克風由使用者實測（2026-12-17 通過）。
- 其他：I1（接點維持 99）、#7（暫停麥克風的錄音）、#27（F24 同一個屬性包裝）、#12、L（介面文字）。

## F-DB. 資料庫規則（PLAN-fork-5.0 §6）

### F-DB.1 規則

1. fork 的 migration 名稱用 `ma_` 開頭，**只新增、不改、不刪**；已經發布的 migration 內容永遠不改（`ma_speaker_tags_v1` 也一樣）。
2. 新的資料放 fork 自己的表，用 `meeting_id … REFERENCES meetings(id) ON DELETE CASCADE` 掛在會議上，表名 `ma_` 開頭（已經有的 `speaker_tags` 不改名）。不在上游的表加欄位；真的要加時欄位名 `ma_` 開頭、可以是 NULL，寫成 DF 決策。
3. 註冊順序：上游的 migration 全部註冊完之後才呼叫 `ForkMigrations.register(&migrator)`。GRDB 依名稱判斷跑過沒有，從中間搬到最後對已經升級的資料庫沒有影響；新資料庫在上游最後一個 migration 之後才建 `speaker_tags`，結果一樣。**合併 5.0 時搬**，用 `scripts/dev/check-fork-migrations.py` 驗（全新、v7、Fork v8、上游 v8～v10、fork 4.7.6 的資料庫，以及降回舊版再打開）。
4. 降回舊版要能開：fork 的 migration 不可以讓上游或舊版 fork 的程式出錯（例如加了 NOT NULL 又沒有預設值的欄位）。
5. 上游會搬動、改時間、複製、還原會議資料的功能，fork 的表要跟著處理（F2.13）。清單在 §F-DB.2；上游監看（PLAN §8.2）會自動找新出現的這種 SQL。

- F16 的表（§F16.6）：`ma_voice_rebuild` 跟會議刪；`ma_speaker_undo_extra` 的外鍵掛上游的 `speaker_undo`、`ma_meeting_edit_rejects` 掛 `meeting_edits`，上游換掉或刪掉父列時跟著刪，不另外搬移；會議分割、合併兩場時這三張表不複製（復原、還原編輯前的資料本來就只屬於原本那場），`ma_retranscribe_suggestion.declined` 跟著建議一起複製、快照、還原；`ma_retranscribe_pending.op_id` 跟著 pending 存進編輯快照，還原時換新的（§F16.3）。

### F-DB.2 上游 5.0 要跟著處理標記的地方（5.0.1）

上游 5.0 不認得 `speaker_tags`（已確認上游程式沒處理）。

| 上游功能 | 上游處理的表 | fork 要補的 | 接點 |
|---|---|---|---|
| R107 編輯會議（裁切、刪中間一段） | `MeetingEdits.swift`：segments（start、end 平移）、bookmarks、speakers、documents、notes；改前存快照 | 標記照同一份時間對照平移；被刪掉的範圍裡的標記刪掉；快照也存標記，放 fork 的表 `ma_meeting_edit_tags(meeting_id, tags_json)` | `MeetingEdits` 套用、還原各 1 行：`ForkHooks.meetingTimesRemapped(db, id, map)`、`ForkHooks.meetingEditRestored(db, id)` |
| R90 從某一句分成兩場 | `AppDatabase.splitMeeting`：切點之後的 segments、bookmarks 改到新會議，時間減切點 | `start >= cut` 的標記改到新會議、時間減 `cut`；跨過切點的切成兩段 | `splitMeeting` 尾端 1 行 |
| 合併兩場 | `MeetingEditor.merge`：另一場的資料接在後面（時間加位移） | 另一場的標記改到這場、加同樣的位移 | 1 行 |
| R89 刪一句、R70 拆句 | segments | 不用動（標記是時間範圍；F2.12「只改這句」的比對自然跟著句子變） | 沒有 |
| 垃圾桶、永久刪除 | CASCADE | 沒有 | 沒有 |
| `.shiyin` 封包匯出、匯入 | 上游的表 | 帶標記（F2.8），見 §F-DB.3 | 匯出、匯入各 1 行 |

做法（`Fork/SpeakerTags/ForkSpeakerTags.swift`）：
- 第一次編輯前把這場的標記存進 `ma_meeting_edit_tags`（migration `ma_meeting_edit_tags_v1`；外鍵指到上游的 `meeting_edits`、`ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED`：上游在交易最後才存快照，過期刪快照時 fork 的跟著刪）。
- 這場的標記照 `EditPlan.mapSentence` 搬到新的時間軸（跟句子同一套：中間點在留下的片段裡就留，被剪掉的刪掉）；合併時另一場的標記複製過來（那場移到垃圾桶，它自己的標記留著，還原時用得到）。
- 分成兩場（R90 從某一句分、編輯畫面的 split 都走 `splitMeeting`）：`start >= cut` 的移到新會議、減掉切點；跨過切點的切成兩段。
- 還原：照快照放回這場的標記（合併進來的、搬過的都換回原本的）；分出去的那場移到垃圾桶，它的標記留著。

驗證（5.0.1，DEBUG 版暫存 SHIYIN_HOME，示範會議加 5 個標記：甲 10–20、乙 600–620、戊 1790–1810、丙 2000–2010、丁 3000–3020，`speaker_tags` 直接查）：
- `editmeeting 1 keep=0-500,1000-3912`：乙（中間點在剪掉的地方）刪掉，戊、丙、丁各減 500；快照存了 5 個。`restoreedit 1`：5 個回到原本的時間，快照跟著刪。
- `editmeeting 1 split=1800`：戊切成這場的 1790–1800 和新會議的 0–10；丙、丁移到新會議的 200–210、1200–1220。`restoreedit 1`：這場回到原本的 5 個，新會議移到垃圾桶。
- `editmeeting 2 merge=1:0-100`：會議 1 的甲接在會議 2（125 秒）後面變成 135–145，會議 1 移到垃圾桶、它的標記不變；`restoreedit 2`：會議 2 只剩它自己的標記，會議 1 拿出垃圾桶。

- **上游 5.1 的會議中的畫面**（5.1.2 檢查，§F14）：畫面存在上游的 `documents`（`at` 不是 NULL）。刪會議（CASCADE＋清搜尋索引）、分成兩場（`splitMeeting` 把 `at >= cut` 的搬到新會議、減切點）、編輯會議（`MeetingEdits` 把落在刪掉段的移到切口）、合併、封包都由上游自己處理；fork 的表跟畫面無關，上面這組 fork 入口不用改。
- **F12.15 的 `ma_retranscribe_suggestion`、`ma_retranscribe_pending`**（§F12.9，REV2-F12c P2-2）也走上面同一組 fork 入口：
  - 快照存進 `ma_meeting_edit_retranscribe`、還原時放回；
  - 裁切、合併時 pending 失效；
  - 分割時建議照編號複製到新的那場；
  - 刪會議由外鍵 CASCADE。
  - 前一版以為「編輯會議一定改變說話者的聲紋雜湊」，所以不處理；實際上裁切、分割可能完全不變，已修正。

- **上游 5.2～5.5**（5.5.1 檢查，§F15）：
  - v17（範本記錄）、v19（轉錄排隊順序）、v20（詞彙群組）、v21、v22（分享）、v23（`speakers.learn_voice`）、v24（`mic_pauses`）、v18（資料夾 id）都註冊在 `ForkMigrations.register` 之前（§F-DB.1）。
  - 編輯會議（`MeetingEdits`）、分割會刪掉那場的 `mic_pauses`（上游 §90.2）；fork 的 `speaker_tags`、`ma_meeting_edit_tags` 照上面同一組入口，不受影響。
  - 透過企業伺服器分享（R125，`Shares.sharePackage`）打包時用 `exportBundle(meetingId:)`，從連結匯入（R135）走 `MeetingPackage.importPackage`：標記的匯出改在 `exportBundle(meetingId:)` 帶入（§F-DB.3），匯入原本的接點就有。
  - v18 把資料夾改用 id（會改共用設定裡側欄的資料夾鍵）；fork 沒有記資料夾名稱，不用處理。
  - v23 的 `learn_voice`：重新轉錄、重新辨識時上游照名字沿用「不學」（R130.2），跟 F12.15 的名字跟著聲音在同一段存檔裡；F12.15 先決定名字，上游再照名字決定學不學。

### F-DB.3 封包帶標記（F2.8，2026-11-18 使用者決定）

- 匯出：封包裡多一個 fork 自己的檔 `ma-speaker-tags.json`：`[{start, end, name, kind}]`（時間是錄音檔的秒數，同 `speaker_tags`）；沒有標記時不寫這個檔，封包跟上游的一樣。封包的格式版本（`manifest.json`）、`meeting.json` 都不變：上游的拾音匯入時只讀它認得的檔，會略過這個檔、照常匯入。
  - 原本（0c）寫的是在 `meeting.json` 加 `maSpeakerTags` 鍵；實作改成另外的檔：不用改上游的 `MeetingJSON` 結構，接點少一個，上游以後改 `meeting.json` 也不會跟 fork 衝突。
  - 接點：`ExportBundle` 多一個 `speakerTags`（Exporters 1 行）；`ForkSpeakerTags.attach` 在 `AppModel.exportBundle(meetingId:)` 包住建出來的 `ExportBundle`（5.5.1 起，2 行；原本在 `export` 的 `.package` 前 1 行，上游的分享不經過那裡，F15.6）；`MeetingPackage.export` 壓縮前 `writePackage`、`importPackage` 加完標記重點後 `readPackage`（各 1 行）。
- 匯入：有這個檔就把標記加進新會議（`kind` 只收 `line`、`now`；時間不合理、名字空白的略過，讀不出來整個略過，不讓匯入失敗：封包可能來自別人）。沒有（舊封包、上游拾音匯出的）照常匯入、沒有標記。標記不重新套用到說話者（封包裡的說話者名字已經是套用後的結果）；之後重新轉錄、重新辨識說話者時照 F2.7、F2.10 再對一次。
- 驗證（5.0.1，DEBUG 版暫存 SHIYIN_HOME）：帶 5 個標記的會議 `export package` → `import`，新會議的標記跟原本逐條相同；沒有標記的會議匯出的封包裡沒有 `ma-speaker-tags.json`、匯入成功、0 個標記。上游 5.0 的匯入程式只讀 `manifest.json`、`meeting.json`、`transcript.json`、`documents.json` 和錄音，不會讀到 fork 的檔（看程式碼確認，沒有另外建上游的 app 測）。

## F-UP. fork 對上游設計的補充（引用上游節號）

上游文件不改，fork 的補充都寫在這裡。合併上游時看這張表，確認上游那一節的寫法沒有讓補充失效。

| 上游 | fork 的補充 |
|---|---|
| §3 檔案配置 | `Resources/AppIcon.icns` 由 `Resources/AppIcon-1024.png` 經 `scripts/make-icon-from-png.sh` 產生（§F1）；上游的 `scripts/make-icon.swift` 畫舊圖示，fork 不用。另外有 `fork/`（品牌設定）、`scripts/fork/`（`brand.py` 等）、`Sources/Shiyin/Fork/`、`docs/fork/` |
| §12.1 更新網址 | GitHub 的 repository variable `SHIYIN_UPDATE_URL` 設成 `https://github.com/EdenQ/Shiyin/releases/latest/download/shiyin-update.json`（fork 的更新來源，**不可指回上游**）。Release 的說明文字照 DF6 加「- 基於上游 拾音 X.Y.Z」；這行不進 `shiyin-update.json` 的 `notes`（`make-dmg.sh` 的 1 行接點，§F13.3） |
| §12.1 Credits、R13.3 贊助 | 授權開場白在建置時換成會議助手；贊助說明拿掉；Credits 和第三方授權檔的最前面加上上游拾音的 MIT 聲明（§F7.1、§F13）。`build-app.sh` 產生 Credits 的程式照上游 |
| 官網（`docs/website.md`、`.github/workflows/site.yml`） | fork 不跑官網的 workflow：job 的 `if` 多一個 `github.repository == 'juinwei7/Shiyin'`（§F13.4）。`site/` 的內容照上游 |
| §21.9 回報問題 | Info.plist 的 `ShiyinIssuesURL` 設成 `https://github.com/EdenQ/Shiyin/issues`（F1.5）；程式裡的預設常數保留上游的值，減少合併衝突 |
| §38.5 文字大小 | 錄音中說話者標記（F2）的名字、時間欄位與未定稿文字的空白欄一起依 `textScale` 縮放 |
| §43 議題時間軸、D145 | fork 的議題帶改用 `MindMap.topicSegments`（依每條重點的時間切段，同一個議題可以有好幾段），點了在紀錄分頁也捲到那個議題（§F4.2、§F4.3、DF4）。上游的 `topicRanges` 和它的標準答案不變 |
| §44 本地 MCP | 給 AI 工具的英文訊息、`serverInfo` 照上游寫 Shiyin，不換品牌（F7.3）；設定頁和錯誤訊息這些查翻譯表的文字建置時換成會議助手 |
| §49、§50（R73、R74） | 4.7.6 帶入上游 4.8.1 的寫法（F6）。§49.2、R73.6、R74.6 的 Windows 部分 fork 不做 |
| §50.2 重新連接在背景 | fork 補的同步規則（DF5）：音源上會被兩個執行緒碰到的值都用 `LockedValue`（`NSLock`，每次讀寫只短暫拿鎖）存。`MicrophoneInput.deviceUID`：換麥克風時主執行緒寫、`deviceQueue` 上的 `start()` 讀；`current`（正在收音的裝置）：`start()` 在背景寫、主執行緒更新畫面時讀。`MicrophoneSource`、`FileSource` 一樣。不用 `deviceQueue.sync` 包住換麥克風：那會等整個重新連接做完，畫面又卡住（R74.4）。`start()` 一開始讀一次 UID 當這次的快照，中途換了就由 `restartAgain` 再做一次。`LockedValue` 的類別和屬性包裝 `@ForkLocked` 在 `Fork/DF5/LockedValue.swift`，上游 AudioSources 的屬性宣告前加 `@ForkLocked`、標 `MA-FORK(DF5)`（第七次整併，§F0.7）；兩個 `deviceUID` 在 F24 改成 `@ForkMicUID`（裡面同一個 `ForkLocked`，標 `MA-FORK(F24)`，§F24.3）。驗證：`LockedValue` 原樣放進不碰硬體的 ThreadSanitizer 小程式（`scripts/fork/tsan-lockedvalue/run.sh`），背景一直 `start()`、主執行緒一直換 UID、讀 current，沒有資料競態；改回普通屬性、或把 `LockedValue` 的鎖拿掉時 TSan 都報告競態（check 表 #11；2026-12-10 DF5FLAKY 發現原本用 `-Onone` 編時，泛型沒特化、`LockedValue` 裡的讀寫走 Swift runtime 的 value witness，TSan 看不到，拿掉鎖也不會報告，改用 `-O -wmo` 並加 `nolock` 對照）。上游的同一段沒有加鎖（上游仍有這個競態），上游哪天自己加鎖時刪掉 fork 的 |
| §20.2、R74.1 看門狗 | 電腦聲音的擷取（process tap）在沒有程式播放聲音時不送資料（macOS 的 autostart），上游的看門狗把它當成斷線一直重開、提示（F22）。fork：這次連接還沒收過資料時不算中斷；收過之後中斷照上游；還沒收過但別的程式在播放 10 秒以上才算（保底）。麥克風那一聲道照上游。上游哪天自己修了就刪掉 fork 的（§F22、DF30） |
| §50.5、R74.7 輸出裝置變了 | 上游「只有輸出變了」的麥克風重開不算次數、固定 0.3 秒，輸出一直變時一直重開（GitHub #37、#34）。fork 在這種通知交給上游之前加退避（接在麥克風音源 `deviceUID` 的屬性包裝，§F24.3）：60 秒內前 3 次照舊、之後等 1、2 秒（上限 2 秒）並把這段時間的通知併成一次，重開後 0.3 秒內的重複通知不另外排（F24）。算次數的重新連接、看門狗、換麥克風照上游。上游哪天自己修了就刪掉 fork 的（§F24、DF33） |
| R116、§90 暫停麥克風 | 上游只能在錄音開始後手動暫停，麥克風比錄音畫面、⌃⌥⌘M 更早開始收音，開頭一定錄到一點。fork 加設定「開始錄音時先暫停麥克風」（預設關）：雙音源的錄音開始時，麥克風第一次開始收音前就擋成 0，`onStarted` 時改成上游的暫停（`micPauses` 從 0 秒），之後全照上游（§F25、DF34） |
| §6.3.2、R34、D92 短句再確認 | 上游只看「比目前的人像 0.15 以上」；fork 另外要求最像的那一位相似度 ≥ 0.3 才改（F23）：跟誰都不像的短句不改（使用者的會議 44 把對的說話者改錯）。其他規則、門檻 0.15 不變。上游哪天自己加了類似的條件，重新評估後刪掉 fork 的（§F23、DF32） |
| 上游 5.0 的錄音島放在哪個螢幕（R81.1、§57.1） | 上游用 `NSScreen.main`（目前在用的螢幕）；fork 預設固定在內建螢幕，設定可以改回上游的行為或選主視窗所在的螢幕（F11、§F11、DF11）。上游 `place` 其他的算法（瀏海、位置、動畫）不變，只換「哪個螢幕」 |
| 上游 5.0 的會議頁上方（R84）、彈窗（R106） | `speakerChip` 的來源是 `tag` 時用 fork 的 `ForkTaggedSpeakerName`（上游 `AutoSpeakerName` 的複本，後面標「標記」，§F0.2）；說話者名字彈窗的「從錄音時的標記帶入」說明和「不是他」照舊（F2.9） |
| §21.4 聲紋、§21.5 猜說話者、R33 待確認的說話者題目 | 建議的原因在顯示時改寫成依據（分數、第二像、兩人很像、建議過時），AI 猜的標「依內容猜」；自動帶入的名字用 fork 的 `ForkAutoSpeakerName`（上游 `AutoSpeakerName` 的複本，選單最上面多一行依據）；上游 `renameSpeaker` 取名前先檢查聲音（防呆）；人物頁多「聲音特徵」可以刪單份（F12、§F12、DF12～DF14）。上游存的建議、`matchVoiceprints`、`learnVoiceprint` 的規則不變 |
| 上游 5.0 的就地編輯（R100）、加到提醒事項（R76） | 條列模式整頁是 fork 的 `ForkNotesList`（§F0.2）；段落用 `ForkNotesSection`：fork 的條數、色條、複製鈕加上上游的 `accessory`（「待辦」的「加到提醒事項」放在複製鈕後面）；條目在編輯中用上游的 `NoteItemEditor`，其他時候用 fork 的 `NoteRow`，接上 `noteItemActions`（右鍵、⋯），可以就地編輯的條目不設成可選取；待辦表（`ForkActionItemsTable`）保留 fork 的欄位順序（負責人、期限、事項、時間點），負責人加上游的頭像，事項接上就地編輯和提醒事項的勾。上游的 `NotesSection`、`ActionItemsTable` 不動 |
| 上游 R70 拆句、`addSpeaker()` | F2.12「只改這句」在 fork 的 `AppDatabase.reassignSegments(…naming:…)` 用一筆 `pool.write` 照 5.0.1 的順序做完：上游的 `saveSpeakerUndo`（復原快照）、`addSpeaker()`（新增說話者）、`ForkSpeakerTags.nameNewSpeaker`（標記的名字）、改句子的說話者、上游的 `removeEmptySpeakers`；任何一步失敗整筆回復（DF8）。上游 private 的 `saveSpeakerUndo`、`addSpeaker` 由 SpeakerEdits 裡各 1 行接點 `forkSaveSpeakerUndo`、`forkAddSpeaker` 轉呼叫（`saveSpeakerUndo` 的參數用到 private 的 `SpeakerSnapshot`，不能直接改 internal；只加行、不改上游的行）；上游的函式不改簽章 |
| 上游 `AppDatabase.saveTranscript`（重新轉錄存檔，§5.3、§21.4） | 名字改成照聲音沿用、對不上的存成建議、存檔後刪對不上的舊聲紋並重新學（F12.15、§F12.9、DF15）。上游照編號沿用、不動聲紋；沒有舊說話者時（匯入、第一次轉錄）跟上游一樣 |
| 上游 5.0 的提醒事項（R101） | 列表名稱「會議助手」、舊名「拾音」列表沿用（F7.5、§F7.3 的接點） |
| 上游 5.1 的全域快捷鍵（R109 截圖 ⌃⌥⌘S，`GlobalHotKey.screenshotID = 3`） | fork 的 ⌃⌥⌘M 原本用 ID 3，跟上游撞號；5.1.2 改成 fork 自己的區段（DF17），`scripts/fork/hotkey-id-check.py`（check.sh I1）擋重複。`GlobalHotKey` 的 handler 裡 fork 那 1 行接點留在上游的 switch 前（§F14） |
| 上游 5.1 錄音畫面的即時逐字稿插畫面（R109、design §83.4） | 用上游的 `ForEach(enumerated)`＋`ScreenRow`，每一句的列是 fork 的 `LiveLineRow`（F2.2，含 `.id(line.id)`）；1 行接點不變（§F14） |
| 上游 5.1 的錄音島（截圖鈕、`ViewThatFits`、截圖權限提示） | F7.7 的「打開 MA」接點搬到 `controlButtons` 的「打開拾音」那行（§F14） |
| 上游 5.2.2～5.5 的暫停麥克風（R116、§90、§90.1、§90.2） | 取代 fork 的 F3（DF18）。暫停時即時轉錄的混音只用電腦聲音那一聲道（`RecordingWriter` 2 行接點，§F15.2）；上游是跟 0 平均 |
| 上游 5.5 的即時翻譯（R132、§106）、錄音畫面的暫停時段列 | 即時逐字稿每一句的列是 fork 的 `LiveLineRow`（F2.2）：多收上游的譯文、顯示方式，裡面用上游的 `LiveLineText`；暫停時段的 `MicPauseRow` 在上游的行（`LiveLineRow` 前）；辨識中那一行前面照舊空出名字欄（§F15） |
| 上游 5.5 的帳號（R136、§109） | 雲端那一格不顯示、帳號彈窗不跳（F15.4、DF19）；公司的伺服器照上游 |
| 上游 5.5 的分享、email（R125、R134、§99、§108） | 封包帶標記（§F-DB.3）；「還沒有拾音：<官網>」整句拿掉（§F15.5） |
| 上游 5.5 的紀錄卡片（R127、R128、§101、§102） | 條列頁照 F4，帶入正在播放的底色、時間點的顏色規則（§F4.4 的 5.5.1 段） |
| 上游 5.5 的聲紋可以不學（R130、§104） | 改名防呆照使用者在改名視窗的選擇（§F12 的 5.5.1 段）；人物頁 fork 的「聲音特徵」在上游的會議列表後面，跟上游每場的聲音圖示並存 |
| 上游 5.1 的 migration `v16`（`documents.at`） | 放在 `ForkMigrations.register` 前（§F-DB.1）；已跑過 fork migration 的資料庫之後補跑 `v16`，兩者無關 |

## DF. fork 的決策紀錄

| # | 決策 | 不採用的方案與原因 |
|---|---|---|
| DF1 | 錄音中只記使用者的標記，錄完依時間套到離線辨識分出的說話者；對不上或有矛盾就不套用 | 錄音中即時分辨說話者（FluidAudio 的 Sortformer、LS-EEND）：AMI 上錯誤率 26～34%，錄完的離線辨識是 12%，Sortformer 最多 4 人，錄音中的編號跟錄完的結果還要再對一次，也要多下載模型。標記直接當成一段一段的說話者（不經過說話者辨識）：只有標過的幾段有名字。對不上也取最接近的說話者：標錯或說話者辨識把兩個人併成一位時會套錯名字，還會學到錯的聲紋（D29：寧可少、不能錯）。代價：錄音中只有標過的那幾行看得到名字 |
| DF2 | 標記帶入的名字當成「自動」的名字：畫面上標「標記」、可以說不是他；說話者辨識可能把人併在一起的會議不存聲紋；重新辨識說話者、合併時跟重新轉錄一樣重算（F2.9～F2.11，2026-10-29） | 當成手動改名（2026-10-22 的做法）：按錯人、或說話者辨識把兩個人併成一位而只標了其中一人時，錯的聲紋直接進聲紋庫，之後的會議會以 ≥ 0.88 的相似度自動帶入錯的名字，使用者在畫面上也看不出這個名字不是自己取的。完全不從標記學聲紋：每個人標一次就能讓之後的會議認得，是標記最大的好處。只看每位說話者自己的凝聚度：FluidAudio 只給整場的品質，沒有每位的 |
| DF3 | 錄音中靜音麥克風時，麥克風那一聲道直接寫成 0（F3，2026-11-03） | 照錄、只記下靜音的時間範圍，轉錄和即時逐字稿時才拿掉：選錯了救得回來，但正式轉錄、說話者辨識、壓縮、匯出、封包、重新轉錄都要跟著處理這些範圍，錄音檔裡也還是有會議室的閒聊（使用者要的就是不錄）。跟 Teams 的靜音一樣「靜音就是沒錄」，最好懂；代價是忘了打開的那段救不回來，所以加上忘了打開的提醒（F3.4） |
| DF4 | 紀錄條列頁先做分段複製、時間點降噪、色條、議題收合與目錄，議題帶改用新函式依重點時間切段（F4，2026-11-10 使用者看過預覽後確認） | 整頁換成一份文字（唯讀 NSTextView）讓原頁可以任意拖選：待確認的就地回答要改成彈出視窗、待辦表要重排、焦點與捲動都要重做，先用分段複製滿足「貼到 Slack／郵件」的實際需求。直接改 `topicRanges`：Windows 也比對它的標準答案，fork 只做 Mac，所以另寫 `topicSegments`。修正 D145「回頭講前面的議題算進後面的議題可以接受」：使用者想看出重回；整理工具給的每條重點時間已經夠用，不必請整理工具另給結束時間。最小片段 60 秒：一條時間填錯或順口提一句時，議題帶上會切出點不到的細線、目前議題來回跳；60 秒在一小時的會議約 1.6% 寬，差不多是點得到的寬度。開始段例外保留（2026-11-10 審查後決定）：併掉時議題列寫 00:00、議題帶上卻在一小時後才出現，議題列的開始時間、點開始時間播放、目前議題對不上；代價是議題帶上可能有很細的色塊（不寫字，滑過看名稱）。保護「包含 `start` 的段」而不是「最早的段」：早於 `start` 的重點可能是時間填錯，不該永久保留。零長度段（同一秒好幾個議題）不算一段，不然唯一有效的短段會被當成「還有別段」併掉。重回的段不往前多算：沒有依據，會吃掉前一個議題。議題膠囊目錄不是 D109 拒絕的側邊欄：只在議題 > 5 個時出現、放在紀錄上方一列、只做導覽不放要處理的內容，不佔寬度。重點先行、摘要收合：使用者看過預覽後不要。播放時自動捲動：使用者在讀別段時會被拉走，只標出 |
| DF5 | 麥克風音源的 `deviceUID`、`current` 用短暫拿鎖的 `LockedValue` 存（上游 §50.2 的補充，見 §F-UP；2026-11-16 審查帶入的上游 R74 時發現） | 主執行緒先取 UID 的快照傳進背景：要改上游共用的 `AudioSource.restart()` 介面，`current` 從背景寫回仍然要同步，日後合併上游衝突多。換麥克風用 `deviceQueue.sync`：會等整個重新連接做完（藍牙要好幾秒），抵消 R74.4 的不卡住。改成 actor：`start()` 是同步的 AVAudioEngine 呼叫，要大改。上游 b042c94 原本是普通屬性，TSan 證實換麥克風和重新連接同時發生時有資料競態 |
| DF6 | 版本號規則：build 號從 31 起單調遞增、不跟上游；合併上游 X.Y.Z 的那一版是 X.Y.(Z+1)，比 fork 目前的版本小時取 fork 的 patch + 1；fork 自己的發布只加 patch；說明文字第一行後面加「- 基於上游 拾音 X.Y.Z」（PLAN-fork-5.0 §2.3，2026-11-18 使用者同意；這行只留在 GitHub Release，不進 app 內更新說明，F13.3、DF16） | 照上游的版本號：fork 自己的修正沒有號碼可用，跟上游同號會讓使用者以為是同一版。另外一套版本號（例如 1.0 起）：看不出基於上游哪一版，`Updater.isNewer` 只比數字，從 4.7.6 換到 1.0 使用者就收不到更新。這個規則永遠往上，app 內更新照常 |
| DF7 | 品牌在建置時換建好的 app（`brand.py apply`），原始碼、翻譯表、Info.plist 照上游寫（F7，2026-11-18） | 原始碼直接寫「會議助手」（4.7.6 以前）：每次合併上游，32 個 Swift 檔、翻譯表 89 個鍵、Info.plist、安裝說明都衝突，而且上游新加的字串一定是「拾音」，要人工找。在建置前換一份翻譯表再編（PLAN 的原案）：繁中是來源語言，要另外寫明確的繁中值，還要處理鍵；編出來的繁中 `.strings` 本來就有全部的鍵，直接換值比較簡單，也能一起處理 `.stringsdict`、InfoPlist.strings。Swift 裡用 `Brand.name(...)` 包每一處：還是會衝突。代價：有幾處不經過翻譯表（關於、更新說明、5.0 的提醒事項）要留 1 行接點，原始碼掃描擋住上游新增的。防護要嚴：原始碼掃描只認包住字串的最內層查表呼叫，不看附近幾行；整句特例依資源規定一定要命中，不能只看有沒有殘留的「拾音」（2026-11-18 審查 P2-1、P2-2）。原始碼掃描只放行能證明會查表的參數寫法（單一常值、兩邊都是常值的三元運算），其他保守報錯；正確性用 Swift 編譯器的 `-emit-localized-strings` 依位置核對（`brand.py crosscheck`），不在每次建置都跑編譯器：那要改上游的 `swift build` 那行或多編一次整個模組（複審 P2-3） |
| DF8 | fork 功能隔離到 `Sources/Shiyin/Fork/`，上游檔只留標了 `MA-FORK` 的單行接點（PLAN-fork-5.0 階段 2，2026-11-19）：狀態放 fork 自己的物件（`ForkAppState`、`MeetingDetail.forkTags`、`ForkMute.State`），要用的上游 `private` 成員改 internal 並標成接點，條列模式整頁、`AutoSpeakerName` 這種整塊改過的畫面用 fork 的複本；「只改這句」在 fork 的函式裡用一筆交易重用上游的 `saveSpeakerUndo`、`addSpeaker`、`removeEmptySpeakers`（兩個 private 的由 SpeakerEdits 裡各 1 行轉呼叫的接點 `forkSaveSpeakerUndo`、`forkAddSpeaker` 開出來），改句子說話者的那幾行是 fork 的複本（跟上游 `reassignSegments` 的迴圈相同）；不改成先呼叫上游的 `reassignSegments` 再另開一筆改名：第二筆失敗時第一筆已經存了（多出一位預設名稱的說話者、句子已改、留下復原快照），跟 5.0.1 的整筆回復不同（REVIEW-2 P2-1，`scripts/fork/f2-atomic-check.py` 用 SQLite trigger 讓改名失敗來檢查）；標記的名字存不存聲紋改由 `learnVoiceprint` 裡 1 行接點問 `ForkSpeakerTags.remembersVoice`；`LockedValue` 類別搬到 `Fork/DF5`；用 `isolation-check.py` 檢查（§F0.3） | 照舊在上游的函式加參數（`reassignSegments(name:)`、`learnVoiceprint(remember:)`）：改了上游函式的簽章，上游改同一個函式就衝突（§F0.1 第 4 點）。在上游元件加參數（`NotesSection` 的 count、accent、copy，`TimeButton` 的 subdued）：上游 5.0 就地編輯時已經衝突過一次，複本的代價是上游改原元件時要人工比對（manifest `highRisk`）。把上游的條列模式留著、fork 的另開一頁：同一份內容兩份程式，使用者看到的仍是 fork 的，上游的那份只是佔位。「只改這句」第二筆失敗時再補做復原：補做本身也可能失敗，中間別的寫入看得到改了一半的資料，不是原子性。接點的範圍用「開始、結束」兩個記號包住一段：可以包很長一段，失去「上游檔只留接點」的意思，行數也看不出來 |
| DF9 | 定期備份用 sqlite3_backup（來源是 GRDB 讀取交易裡的快照；目的地自己用 `O_EXCL | O_NOFOLLOW` 建、`SQLITE_OPEN_NOFOLLOW` 開，§F10.1a），寫完跑 `integrity_check` 才改名；上一次成功的時間看 `backups/daily/` 裡最新的檔，不存在設定；設定（一般頁）的一段用 1 行接點（98 → 99），啟動、「MA」選單改走 F0 的共用入口 `ForkStartup`、`ForkAppMenuCommands`，換掉既有的 2 行（F10，2026-11-20 使用者確認） | `VACUUM INTO`：不能在交易裡跑，GRDB 的讀取一律包交易，要另開連線，又會重排整個檔，沒有多的好處。存 `maBackupLastSuccess`（需求草稿的寫法）：設定跟著 bundle id、不跟著 `SHIYIN_HOME`，換了資料夾（測試、示範資料夾）時會拿別的資料夾的時間判斷，所以改成看檔案、另存 `maBackupFailingSince` 算 7 天。各功能各加接點：會用掉剩下的 2 行；提高接點上限：使用者選共用入口 |
| DF10 | 接點上限 100 不提高；行數快滿時把既有接點收進 F0 的共用入口（§F0.7）。這次收掉 3 行（99 → 96）：DebugControl 的 `default:` 和 `hotkey` 那兩行改由 switch 前的 `ForkDebug.intercept` 處理（fork 指令名稱跟上游不重疊，由 isolation-check 守住），AppModel 停止錄音時關 ⌃⌥⌘M 改由 `ForkMute.install` 包住 `recorder.onFinished`；設定的 F3 列改名成共用列 `ForkRecordingSettingsRows`（行數不變，給 F11 用）（HK-consolidate，2026-11-23 使用者決定先合併再做 F11） | 提高上限：使用者不要。把相鄰的兩行 fork 程式擠成一行（SpeakerEdits 的 `forkSaveSpeakerUndo`、`forkAddSpeaker`）：數字變小，但跟上游衝突的面積一樣，不算真的減少。GlobalHotKey 的 3 行（`register`、`unregister` 改 internal、事件處理裡分派 fork 的 id）改成 fork 自己裝 Carbon 的事件處理：按真的快捷鍵的路徑沒辦法自動測（不能送按鍵），處理的順序、吞不吞事件一錯就是兩個快捷鍵都壞。Recorder 的 `resetForStart`、`resetForStop` 改用回呼：`onStarted`、`onFinished` 被呼叫的時間點跟現在的位置（開始流程中、`cleanup` 裡）不同，要另外證明每條開始、停止、失敗的路徑都一樣，風險比省下的一行大。RecordingView、MenuBar 的麥克風音量條兩行（加 fork 的圖示、藏起或淡化上游的那條）：要藏上游的元件只能改它那一行。ReleaseNotes、AudioSources（DF5）、TranscriptTab 等改上游既有行的：一行就是一處邏輯，合併要改上游的寫法，合併上游時更容易衝突 |
| DF11 | 錄音島預設固定在內建螢幕，設定可以選「跟著目前在用的螢幕」（上游 R81.1）、「內建螢幕」、「主視窗所在的螢幕」；沒有內建螢幕時退到主視窗所在的螢幕，再不行照上游；內建螢幕用 `CGDisplayIsBuiltin` 判斷；偵測會議的提醒跟島一起固定（F11，2026-11-23 使用者決定）。偏離上游 R81.1 的理由：上游每 0.5 秒、換 app 時把島搬到 `NSScreen.main`，多螢幕時使用者在哪個螢幕操作島就跟到哪，來回切換時一直跑；固定在一個螢幕位置可以預期，有瀏海的 MacBook 接在瀏海兩側最自然。上游的行為保留成一個選項。接點 1 行（96 → 97），寫成通用入口 `ForkIsland.screen()` | 一律固定在內建螢幕、不做設定：想要上游行為的人只能把島關掉。固定在「開始錄音時主視窗所在的螢幕」：用快捷鍵、會議提醒開始錄音時主視窗常常沒開，規則也難懂（這次在左邊、上次在右邊）。沒有內建螢幕時固定在主要螢幕（有選單列的那個）：使用者要的是主視窗所在的螢幕。用螢幕名稱（`localizedName`）認內建螢幕：名稱跟著系統語言變、可以改名。不加接點、fork 在外面另外搬視窗：上游下一個 0.5 秒又搬回去，島在兩個螢幕之間閃。覆寫 `IslandPanel.setFrame`、在執行期換掉 `NSScreen.main`：要動上游的 `final class` 或用 Objective-C runtime，太脆弱。提醒維持跟著目前在用的螢幕：要多一套判斷，使用者決定一起固定 |
| DF12 | 聲紋的分數在顯示時重算（`MeetingDetail.loadSpeakers` 1 行接點），不存（F12，2026-11-24）。等級照上游的兩個門檻（≥ 0.88 很像、≥ 0.65 有點像），兩人很像用上游的差距 0.15；建議的原因只在顯示時改寫，資料庫裡上游的原因不動；現在最像的人跟存好的建議不同時加註，讓過時的建議看得出來 | 轉錄時把分數存進 fork 的表：要在上游 `matchVoiceprints` 之後多 1 行接點，而且聲紋庫一變（刪錯的聲紋、合併人）分數就過時，正好重演使用者遇到的「存好的建議不會更新」。直接改寫資料庫裡的 `suggestion_reason`：上游的待確認、匯出、MCP 都會讀到 fork 的文字，會議語言換了也不會跟著換。成本：每次重讀聲紋的中繼資料、只快取不會變的向量（以 id 為鍵）；2026-11-24 REV-F12 改掉用 count／max(id)／sum(person_id) 當鍵快取整份聲紋庫：分成兩場只改 meeting_id，三個值都不變。辨識聲紋的建議時比對所有會議語言的上游原因（使用者改會議語言後上游不重寫原因）。人物頁另外標三種要確認的樣本（F12.11a：跟本人其他不像、兩份互相不像、跟來源說話者現在的聲音對不上），門檻 0.50／0.65：使用者的聲紋庫 36 份（2026-11-24 AN-vpclean）正常的跟本人最高最低 0.70、跟來源說話者 0.98～1.00，可疑的 ≤ 0.30，0.50 兩邊都有很大的空間；只標「請確認」不自動刪，因為樣本少（7 人有 2 份以上）。「跟別人比跟本人像就標」不做：會被一份錯的樣本拖累，誤標同一人正常的那份 |
| DF13 | 改名防呆擋在上游 `AppModel.renameSpeaker` 開頭（1 行接點），所有使用者取名的路徑都經過它；別人 ≥ 0.88、取的名字既有的 < 0.50（或沒有樣本）才擋；一次好幾位時擋下的集中在一個視窗、選項套用到全部；「只改名」沿用 F2.9 的「只連到人、不存聲紋」（F12，2026-11-24） | 改完才問（在 `remembersVoice` 先不存聲紋、事後再問要不要存）：取消時要把名字、會議紀錄、建議改回去，會多存一版會議紀錄，也清不回被上游清掉的復原。只看別人很像、不看取的名字：同一個人的聲紋本來就可能跟別人 0.88 以上（使用者的資料裡不同的人有 0.85），會常常誤擋。門檻用 0.65／0.88 的差距：沒有實際資料支撐。一位一個視窗：全部套用 5 位時要按 5 次，而且上游的迴圈是同步的，做不到一個接一個問。也擋合併說話者、重新辨識時的重新學習：那時名字是使用者早就確認過的，不是新的取名 |
| DF14 | 聲紋的來源記在 fork 的表 `ma_voiceprint_source`（外鍵指到上游的 `voiceprints`、`ON DELETE CASCADE`），在既有的 `remembersVoice` 接點寫 pending、事後對到聲紋 id；取名的來源由防呆的接點記在記憶體，標記由 F2 的套用記，重新辨識看 `jobs`，其他算合併；待確認回答併進「套用建議」「手動取名」（F12，2026-11-24） | 在上游 `voiceprints` 加欄位：違反 §F-DB.1 第 2 點，降回舊版時 INSERT 沒填也沒關係，但上游以後的 migration 可能重建這張表。在 `INSERT` 之後多 1 行接點拿 id：接點已經用到 100。用觸發器（trigger）在上游的表上：上游重建表時會不見，也是改上游表的行為。以 `meeting_id`、`speaker_idx` 當鍵、不對到 id：分成兩場會改 `meeting_id`，紀錄會對錯。分出「待確認回答」：上游的待確認送出直接呼叫 `renameSpeaker`，要再 1 行接點才分得出來，對判斷聲紋可不可信沒有幫助 |
| DF15 | 重新轉錄時用聲紋對應舊、新說話者（雙向最像、≥ 0.80）沿用名字，對不上的存成建議；存檔後刪掉跟同編號新說話者對不上（< 0.50）的舊聲紋，沿用的使用者取名用新聲音重新學（F12.15，2026-11-24 使用者決定）。偏離上游 `saveTranscript`「照編號沿用、不動聲紋」：重新分群會照出現順序重新編號，同一個編號可能是別人（使用者的 #11：重新轉錄後 Kiki 的編號變成別人，舊聲紋跟新說話者只像 0.20，名字也掛錯）。0.80 的依據：同一場重新轉錄前後同一個聲音 0.88～0.98（#11），使用者的資料裡不同人最高 0.56～0.60（EV-voiceprint、AN-vpclean）；再加雙向最像，避免兩位聲音接近時對錯。只改既有的接點行，不新增接點。對不上的建議、存檔後待處理的結果存在 fork 的表（`ma_retranscribe_suggestion`、`ma_retranscribe_pending`，跟 `saveTranscript` 同一筆交易寫入），用說話者指紋判斷是不是同一批說話者；刪、學、存建議各自一筆交易，pending 到最後才消耗，失敗留著重試（REV-F12c P2-1～P2-3）。重試前每一項核對存檔後預期的名字、來源、人物、聲音雜湊，使用者改過就跳過；編輯會議時兩張表用快照保存、還原，分割照編號複製建議，不再以「聲紋雜湊一定會變」當前提（REV2-F12c）；使用者在 pending 期間自己取名（包括同名「只改名」）就在那筆學習交易裡讓這位的項目失效，不只比四個欄位（REV3-F12c）。高信心自動帶名時保留上游的自動名字、舊名字照樣當建議問（「『Other』是 Old 嗎？」，2026-11-24 使用者決定）：改成預設名稱要動上游 `matchVoiceprints` 的自動帶名，而且聲紋 ≥ 0.88、領先 0.15 本身就是很強的證據，讓使用者在待確認一鍵選擇即可 | 照時間重疊對應（rediarize 的做法）：`saveTranscript` 先刪舊段落才算名字，要在刪之前留一份得多 1 行接點，而且重新轉錄時段落邊界也會變。只刪舊聲紋、名字照編號：名字掛錯時會把錯的人的新聲音學進去，更糟。對不上的名字直接丟掉：使用者自己取的名字會消失，所以存成建議讓使用者一鍵套回。結果放記憶體（第一版）：存檔回滾後殘留、重啟後遺失、刪了舊聲紋卻學失敗就無法重試（REV-F12c） |
| DF16 | 拿掉 app 裡原作者的署名、贊助，改附上游 `LICENSE` 全文；「基於上游」只留在 GitHub Release；fork 停用官網的 workflow（F13，2026-11-25 使用者決定） | 保留「改自 juinwei7 的開源專案拾音」一句、不附 MIT 全文（現況）：使用者不要 app 裡有原作者的字句，而且 MIT 要求散布時附上著作權與許可聲明，一句話不算。在 app 顯示時過濾「基於上游」：要加 Swift 接點，已經裝好的舊版仍會顯示。連 GitHub Release 也拿掉：看不出基於上游哪一版，合併上游時要靠它對照（DF6）。在 GitHub 網頁停用官網：repo 裡看不出來，要使用者操作。改 bundle id、鑰匙圈、資料夾等識別：現有使用者的設定、API key、權限、更新會斷 |
| DF17 | fork 的全域快捷鍵 ID 用 `0x4D41_xxxx`（「MA」＋序號），上游的 ID 照上游的小數字；靜態檢查擋重複（F14.1，2026-11-25 合併上游 5.1.1 時） | 照上游的規則接在後面（3、4…）：上游下一版再加快捷鍵又會撞，而且撞了不報錯。改上游 `register` 讓它撞號時報錯：要多改上游的行（接點已滿）。不同的 signature：`register` 的 signature 寫死在上游，同樣要改上游 |
| DF18 | fork 的 F3 靜音退場，改用上游 5.2.2～5.5 的暫停麥克風（R116、§90）；只留暫停時即時轉錄的混音用電腦聲音（2 行），F3.4 的提醒不留（F15.1、F15.2，2026-12-01 使用者決定） | 兩個並存：同一組 ⌃⌥⌘M、⇧⌘M 註冊兩次，後一組沒作用；錄音畫面、選單列、錄音島各有兩個麥克風按鈕；要藏起上游的需要的接點遠超過 100。保留 F3、拿掉上游的：上游的逐字稿標示、`mic_pauses`、Windows 對齊都要自己維護，每次合併在同樣的地方衝突。保留 F3.4 的提醒：上游暫停時麥克風的音量記成 0，要多 5～6 行接點拿真的音量，先不做，用過覺得需要再加 |
| DF19 | 上游的「拾音雲端」（R136）在 fork 不顯示：帳號的雲端那一格、舊用戶的帳號彈窗各用 1 行接點拿掉，「即將推出」的字串用 phrases 拿掉，其他雲端字串保留上游的名稱（F15.4，2026-12-01 使用者決定） | 照上游：會議助手的介面寫「會議助手雲端・即將推出」，像是 fork 自己的服務。品牌不換「拾音雲端」、照樣顯示：介面上出現上游的服務和作者的商業方案，跟 F13 不放原作者資訊的方向不合。改上游的 `CloudService.released`：本來就是 false，問題是停用的那一格照樣顯示 |
| DF20 | 聲紋學習改成「每次寫入帶有型別的原因，在寫入交易最前面用資料庫當下的值決定連結、刪舊樣本、旗標、能否新增」；重建說話者時在同一筆重建交易把「不學」寫到新的說話者，暫時對不上的名字存成有範圍、用完即消耗的 pending；標記套名也搬進重建交易，交易後只剩「學標記的聲音」並以 op_id 同代消耗；說話者復原、還原編輯前用 fork 附表，外鍵掛上游的父列、SHA-256 當額外核對，明確拒絕在發生時就記錄；重新轉錄的重建交易同時清掉重用編號上不對應的舊樣本；交易後的學習與 F12.15 都以 UUID 判斷同代；UI 的提交帶這一次開啟的資料（F16，2026-12-01 使用者決定 Q1、Q3、Q5、N2；REV-voiceprint、REV-F16spec～REV6-F16spec） | 在上游 `learnVoiceprint` 既有接點裡事後判斷＋TEMP 觸發器記被覆寫前的值、拒絕名單（AN-voiceprint 方案 A）：判斷時舊樣本已刪、人已連、來源已寫，回 false 也回不到原狀；AFTER UPDATE 會在判斷前就把拒絕名單清掉（REV-voiceprint 已重現）；TEMP 只在同一條寫入連線，GoldenDump 的獨立 pool、重開 app、重建與套名之間結束都會漏。直接改上游 `learnVoiceprint` 的簽章與語意（方案 B 整個搬進上游）：違反 §F0、上游行數多，GoldenDump 的上游語意也跟著變。各入口自己傳 `learn`（方案 D 單獨用）：規則分散，新的路徑容易漏。永久的 `(會議, 名字)` 拒絕表（方案 C）：多一份要跟人物改名、分割合併、復原保持一致的第二份真相。把旗標、建議加進上游 `SpeakerSnapshot`（方案 E）：標準答案會傾印快照 JSON，`shared/golden/expected/` 會變。附表只掛會議、靠 SHA 或時間對應快照：同位元組的快照會誤配，上游在別處刪父列時留下孤兒（REV-F16spec P2-1）。復原時比對「現在的說話者」猜後來的拒絕：合併後聲音雜湊變了，對不到，拒絕會被復原蓋掉（REV-F16spec P1-2）。拒絕名單按會議記、按名字整筆移除：遲到的舊代會消耗新代，明確開啟 A 會清掉同名 B 的拒絕（REV-F16spec P1-1）。以 `(fingerprint, created_at)` 當 F12.15 的代號：同一秒重做同一個分群就同值（REV2-F16spec）。開啟序號放全域表：分不出是哪一次開啟，取消後還讀得到（REV2-F16spec）。空的聲音雜湊當身分：兩位都沒有聲紋時會被當成同一位（REV2-F16spec）。防呆把「視窗有勾選沒動」和「沒有勾選框」一律當成要存：視窗原本沒勾、只改名卻被擋下時，「仍要存」會把不學打開（REV3-F16spec）。F12.15 的完成流程入場才讀目前的代號：遲到的舊代會認領新代（REV3-F16spec）。缺 `speaker_hash` 的宣告不學建議退成一般建議：會消除拒絕（REV3-F16spec）。完成流程取「目前那一格」的交棒：同一個 pool、同一場的兩次操作分不出來，失敗或遲到的回呼會拿到別次的代號（REV4-F16spec）；改成這次工作的 `jobs.id` 當回執。建議失效時只刪附表：畫面和說話者列還留著名字，套用時退成一般建議會學（REV4-F16spec）。防呆 item 只存攔下當時的原因：放行時 F12.15 建議可能已被撤換，舊的授權會去學（REV5-F16spec）；改成存建議的 `sid`，在改名寫入前驗顯示資格、發核對票，學習 writer 比「本次改名預期的列狀態」；在學習 writer 照 `present()` 判斷會把本次改名寫的 `manual` 誤判成失效（REV6-F16spec）。以 Bool 是否 nil 判斷明確：重新辨識、重新轉錄也傳 Bool，改名視窗傳的是預填值 |
| DF21 | 重建後名字沒沿用、也沒有標記套名的新說話者，大部分來自「不學」的舊說話者時保守記成不學（重新辨識：句子時間嚴格過半、至少 8 秒；重新轉錄：聲音 ≥ 0.80 最像的是不學的那一位，同分時有不學的就算不學），只會 1 → 0，改名視窗明確勾選才打開（人物頁「用這場的聲音認他」照 F16.1 的例外仍能打開，DF22）；手動句子另立、沒有沿用名字的預設名群也照這條（只有沿用了名字的才例外）（F16 KEEP0，2026-12-04 使用者決定；重新轉錄用聲音、門檻（時間 > 0.5 且 ≥ 8 秒、聲音 ≥ 0.80）、不增加第 100 個接點 2026-12-07 使用者確認；AMI-VP2 觀察 1、REV-AMI 選項 2、REV-KEEP0 P2-2、P3-1） | 維持現行（名字沒沿用就是預設 1，靠提示）：漏看提示就可能學到拒絕過的聲音。不確定時一律暫不學並跳待確認：多擋學習，要再做提示的生命週期。重新轉錄也用時間比對：舊句子在 fork 的第一個接點之前就被上游刪掉，要第 100 行接點（使用者要求不用 100），所以重新轉錄用聲音（2026-12-07 使用者確認） |
| DF22 | 旗標 0 的說話者只有改名視窗明確勾上（`explicitOn`，含被防呆擋下後按「仍要存」）能打開；套用建議（AI、聲紋、F12.15「重新轉錄前的名字」，單筆或全部套用）、待確認回答（「是」、「不是，是某某」）、沒有勾選框的入口被擋下按「仍要存」都只接受名字、照目前的旗標（0 照 0、不新增樣本；1 照學）。人物頁「用這場的聲音認他」是專門打開聲音的按鈕，照舊能打開（F16 FIX-KEEP0，2026-12-04 使用者決定；REV-KEEP0 P2-1） | 照 R130.3 把套用建議、待確認回答都當成明確同意（之前的做法）：回答的是名字不是聲音，KEEP0 保留的「不學」會在使用者沒注意時被一次套用打開；名字選單的「仍要存」照 F15.8 一律存（之前的做法）：同一個問題，擋下的提示是「聲音像別人」，不是問要不要學 |
| DF23 | 接點的第二次、第三次整併（A12、REV2-A12，2026-12-08 使用者決定「先整併再修 A1、A2」，不用第 100 個）：第三次把 `reloadDetail` 的 `.speakerTags` 那一行還原，F2 的標記改由 `forkPerformTags` 在 `perform` 後自己設 `detail.speakerTags`；第二次：MindMap 的兩個 private → internal 還原，F4 改用自己一趟篩完的 `forkShownTopics`（條件 `forkIsShown` 跟 `topicBranches` 共用，跟上游的等價由 #19 的 `maimport topics` 逐一比對上游 `shownTopic`）和 `forkClean`；`exportBundle` 的 `attach` 只留結尾那一行（`.forkWithSpeakerTags`）；`reloadDetail` 的 `.speakerTags` 還原，改由 fork 的 `speakerTags` setter 重算標記的對應；RecordingWriter 暫停麥克風的兩行併成 `else if` 的一行。99 → 94（§F0.7） | 直接用第 100 個接點修 A1：使用者不要，留給之後必要時。逐一問上游公開的 `shownTopic`（第一版）：每問一次上游都重篩整份，平方時間（REV-A12 P2-3），改成一趟篩完、用測試守住等價。ReleaseNotes 兩行併一行：要改上游的三元運算加括號。`fork…` 包裝擠成一行：同 DF10，不算真的減少 |
| DF24 | 匯入的防護（F17）由 fork 依 UPFIX 的問題描述自己寫：A1 錄音先複製到獨占的暫存檔，改名之前從開著的描述子取 dev／inode 當證明並開著到匯入結束，`renamex_np(RENAME_EXCL)` 不覆寫地裝到目的檔；清理只動有這次安裝證明、身分對得上的檔（先原子地移開再比對，`unlink` 不遞迴，移不回去留在 hold 並寫 log）；證明用上游解開資料夾的刪除當作匯入結束、成功失敗都放掉（REV2-A12、REV3-A12）；A2 外面來的時間用 `TimeFormat.stamp` 同樣的夾法（非有限、負的當 0，上限 1e9，溢位飽和到上限），字幕時間碼 inf／NaN／負的整句略過，封包時間夾住，匯出字幕再夾一次，會議紀錄的文字時間飽和累加；倒退、零長度的 cue 照收（§F17） | 照上游 5.5.1 以後的修法（AGPL）：授權不合，不看也不抄。A1 改 `Meeting.audioURL`（空的 `audioFile` 回不存在的路徑）：一行修掉一整類，但所有用到 `audioURL` 的地方行為都變，風險比 1 行大。A1 用失敗的錯誤碼推斷所有權（516 不刪、其他刪）：來源不可讀（513）、消失（260）時目的檔本來就在也會被刪（REV2-A12）。A1 改名之後再從目的路徑 `lstat` 取身分：改名和讀身分之間目的路徑被換檔，證明會記到替代檔、清理時刪掉它（REV3-A12）。在上游成功的路徑加接點放掉證明：會到 100，改用解開資料夾的刪除。`insertMeeting` 避開已存在的檔名：改檔名規則，也證明不了安裝後沒被換掉。A2 只在匯入時夾、不夾匯出：資料庫裡已經有的怪時間（舊資料、轉錄引擎、伺服器）照樣讓匯出字幕當掉。字幕的 inf 當成 0 收下：那一句的時間是錯的、會排到最前面，不如略過 |
| DF25 | 多聲道麥克風（F18）在 `StreamConverter.convert` 前由 fork 自己降聲道：3 聲道以上把有聲音的聲道平均成單聲道，1、2 聲道原樣（同一個 buffer）；接點從第四次整併騰出（`forkAddSpeaker` 改成 fork 的 5.5.0 複本），維持 99（B1，2026-12-09） | 照上游 5.5.2 改寫成 Core Audio IO proc（AGPL）：授權不合、改動大。用 AVAudioConverter 的 `channelMap` 只取第 0 聲道：語音處理的第 0 聲道不一定有聲音。全部聲道平均：多出來的空聲道讓音量掉成 1/N。只取最大聲的一個：聲道間切換時會跳動。用第 100 個接點：使用者不要 |
| DF26 | F18 的降聲道遇到有聲音的聲道互相抵消時（混音能量 ÷（有聲聲道平均能量 ÷ 有聲聲道數）< 0.4，回到平均要 > 0.6；REV2-B1 改成依聲道數校正，互不相關時約 1），改用一條穩定的有聲聲道（還夠大聲就不換，否則換最大聲的），模式或聲道換了時前 256 個樣本淡入；格式改變或回到 1、2 聲道時重新判斷；狀態用 associated object 掛在 `StreamConverter` 上（REV-B1、REV2-B1，2026-12-09） | 一律取最大聲的一條：兩個人各一個聲道時會丟掉另一個人。依相位翻轉後再平均：要估相位、對語音不穩定。在 `StreamConverter` 加屬性存狀態：多一個接點，會到 100。能量比不乘聲道數：N 條互不相關時是 1/N，多條不同的聲音被當成抵消（REV2-B1）。用 `NSMapTable` weak key 存狀態：key 清空後 value 可能留到表重新調整大小 |
| DF27 | 外部程式（F19）由 fork 自己讀管線：非阻塞的 `DispatchSourceRead`、狀態都在一個序列 queue；CLI 結束後最多再等 2 秒，停之前只讀那一刻管線裡積著的位元組（`FIONREAD`，有上限）；用 `posix_spawn`＋`POSIX_SPAWN_SETPGROUP` 啟動，群組在啟動時確定，送完訊號才回收（REV-UF3）；取消、逾時時對 CLI 的程序群組 SIGTERM、3 秒後 SIGKILL；正常結束時不結束它留下的背景程序；接點從第五次整併騰出（ReleaseNotes 兩行併成 `Brand.releaseParagraph` 一行），維持 99（UF3，2026-12-09） | 照上游 5.5.3 的修法（AGPL）：授權不合。CLI 結束就馬上關掉管線：還在緩衝區裡沒讀的會被截掉。用 `availableData` 的阻塞讀取加逾時：逾時後讀取的執行緒還卡在 `read`，從別的執行緒關描述子會跟它搶、描述子號碼還可能被重用。固定等更久（10 秒）：沒有背景程序時本來就不等，有的時候只是讓失敗更慢。正常結束也結束整個群組：可能誤殺 CLI 刻意留下的程序（那是 CLI 的事）。沿用 `Process`、`run()` 之後才 `getpgid` 確認群組（上一版）：CLI 馬上結束時 `getpgid` 回 `ESRCH`，背景程序送不到（REV-UF3 P2-2）；沿用 `Process` 但直接假設群組編號等於 pid：是猜的，Foundation 沒有保證，而且 Foundation 自己回收後編號可能被重複使用。最後排空讀到 `EAGAIN`（上一版）：背景程序一直寫時停不下來（REV-UF3 P2-1）；截止就直接關、不讀：會截掉 CLI 寫的尾端。代價：啟動要自己處理描述子、訊號、環境變數，啟動失敗的錯誤類型跟上游不同。用第 100 個接點：使用者不要 |
| DF28 | 錄音中 app 不出聲（F20）：通知在交給系統的那一刻（換掉 `UNUserNotificationCenter` 的 `add`）依當下錄音狀態拿掉聲音，`Notifier.post` 既有的接點只留 DEBUG 的攔截（FIX-UF5）；`NSSound` 的 `play` 在 fork 的啟動工作裡換成「錄音中不播」的版本；`NSBeep` 換不掉，改包 `GlobalHotKey` 的 `onMic`；錄音中含暫停麥克風；不新增接點，維持 99（UF5，2026-12-09） | 照上游 5.7.0、5.7.1 的修法（AGPL）：授權不合。逐一改 4 個呼叫點：要 4 個接點（現在 99/100）。在 `post` 開頭判斷（原本的做法）：查權限、第一次授權的等待可能跨過錄音的開始或停止，會用到舊的狀態（REV-UF5）。錄音中連通知也不發：使用者會漏掉轉錄完成、收音提醒這些資訊，問題只在聲音。暫停麥克風時照常出聲：電腦聲音那一軌照樣在錄、通知聲會進來，使用者也可能隨時繼續。換掉 `NSBeep` 的錯誤提示音改成畫面提示：上游本來就沒有畫面回饋，加文字要多翻譯、又只在少見的情形（只有一個音源時按 ⌃⌥⌘M）用到 |
| DF29 | 待確認可以連續回答（F21）：前一批回答還在依回答修正時，後來的回答排成下一個 `revise` 工作（照 id 依序）；確認、略過馬上做，並記在執行中那個工作的 payload，做完時依題目文字再拿掉；修正中的題目算上這場所有排隊中、執行中的 `revise`；接點 2 行，從第六次整併騰出，維持 99（UF4，2026-12-10）；意外結束達上限被上游標 failed、沒經過 `onFinished` 的，啟動時在 `install` 再拿掉一次，用 `maReapplied` 記號保持冪等，不加接點（FIX-UF4） | 照上游 5.7.0 的修法（AGPL）：授權不合。fork 自己存一份排隊（新資料表、做完再排）：要新的 migration、自己處理取消、刪除、結束 app，上游的工作佇列本來就做得到依序和保存。把後來的回答併進執行中的工作：已經送出去的請求改不了。取消執行中的、跟後來的合成一個重做：浪費一次整理，連續回答時一直重來。只排要改內容的、確認和略過照上游馬上做：前一個修正存回時會把它們蓋回來。用第 100 個接點：使用者不要 |
| DF30 | 電腦聲音的擷取還沒收過資料時，看門狗不算中斷（F22，A）；收過之後中斷照上游；保底：還沒收過但別的程式在播放連續 10 秒以上才算中斷。接點 1 行，從第七次整併（DF5 改用 `@ForkLocked` 屬性包裝，7 → 4 行）騰出，總數 97（F22SYS，2026-12-10；使用者實測發現，決定併入 5.5.3） | B：聚合裝置不設 `TapAutoStart`，讓 IO 一直跑、沒聲音時送靜音：上游 3.0 起選了 autostart，原因不明（可能省電、不佔著輸出裝置、藍牙耳機不切到通話模式），改了要實機驗證耗電、藍牙、換輸出裝置，改動面比 A 大，而且一樣要改上游 `SystemAudioSource.start()` 的字典。C：只改提示文字或不顯示：重開照樣每 5～16 秒一次，建、拆 tap 和聚合裝置，播放剛好在重開那一瞬間開始時還可能少錄幾十毫秒，只是看不到。A 不加保底：tap 真的壞了（有程式在播放卻一直沒資料）時永遠不提示。收過之後中斷也不重開：實測播完之後 tap 照樣送資料，收過後中斷表示真的斷了，照上游處理比較安全。用第 100 個接點：使用者不要 |
| DF31 | F17 的後續 IG2（§F17.5）：一般錄音匯入照 F17.1 的所有權規則（獨占暫存檔、不覆寫地裝、只清有證明的），「這次匯入結束」＝看到排好的轉錄工作；壓縮的輸出名字被占用時避開（`<id>-1.m4a`…），用 `O_EXCL` 原子地佔下名字（REV-IG2 P2：不能先檢查再讓上游刪）；封包的證明多兩個結束訊號（資料夾裡的來源錄音被刪、10 分鐘），放掉時資料夾還在就寫 log；1e300 的重點只驗證、不改。接點 +3，先做第八次整併（PlayerBar 議題帶的 F4.10 改由 fork 的 `onSeek` 做，收 2 行），97 → 98（2026-12-14 使用者要求開始做 IG2；最多用到 99） | 壓縮失敗而不避開：一直壓縮不了、使用者要自己找檔，自己上次失敗留下的半個檔也會擋住。用錯誤碼、錯誤類型判斷能不能刪：REV2-A12 已經否決。一般錄音匯入用固定的時間放掉證明：排工作被別的寫入卡住時可能先放掉、之後失敗就留下錄音；看工作有沒有排好比較準，時間只當保底。只靠時間放掉封包的證明：匯入大的封包（文件多）時可能還沒結束就放掉。搬移（復原當掉的錄音）也加接點：`moveItem` 本來就不覆寫，失敗時沒有證明、清理不刪，多一行沒有好處。整併收別的接點（例如 Package.swift 的時間夾法）：要改上游的資料結構或多一層呼叫，PlayerBar 的兩行是 fork 自己加的屬性、上游原樣的按鈕，收回來跟上游的差異最小 |
| DF32 | 短句再確認（上游 R34）加最低相似度 0.3：最像的那一位也要夠像才改（F23）。1 行接點（`SpeakerRecheck.refine` 的 `guard`），98 → 99。0.3 的依據（R34FLOOR 評估，§F23.2）：AMI 兩場 R34 檢查的 516 句，改錯 9 → 3、改對 42 → 37，正確率 29.8% → 30.0%（六個值裡最高）；沒重疊、2 秒內的 41 句改錯 2 → 0；會議 44 的 36:28（0.226）不再被改（2026-12-15 使用者要求） | 0.2：會議 44 擋不住（0.226 > 0.2），改錯只少 2。0.25：擋得住會議 44，但改錯 5、正確率跟上游一樣。0.35、0.4：改錯再少，但改對掉得更多（32、29），正確率比上游低。提高差距（例如 0.2）：上游評估過，改對變少（design §6.3.2），而且擋不住「差距夠、但跟誰都不像」這種。排除離群長句、分群標「不確定」：SPK44 的第 2、3 個建議，使用者這次不做。做成設定：使用者不需要調，多一個設定鍵也要處理共用設定 |
| DF33 | 只有輸出變了的麥克風重開（F24）由 fork 在通知交給上游之前做退避：每個麥克風音源 60 秒內前 3 次馬上、第 4 次等 1 秒、之後 2 秒（上限），等的時候的通知併成一次、不延後；交給上游後 0.3 秒內的重複通知不另外排。不加接點：DF5 的 `@ForkLocked var deviceUID`（2 行）改成 `@ForkMicUID`，鎖照舊，上游 `start()` 一開始讀 UID 時（還沒註冊通知）把 `onInterruption` 換成 fork 的閉包（2026-12-15 UF2）。REV-UF2：#27 從上游原始碼核對這個接法依賴的先後（P2）；停止錄音時包住的 `recorder.onFinished` 讓閘門失效（P3） | 在 `Recorder.scheduleRestart` 改等待時間：最直接，但要 1 行接點，已經 99，要先整併；整併的候選（DF10 列的）都要改上游的寫法或測不到。錄音開始後（包 `recorder.onStarted`）用 `Mirror` 讀 `Recorder` 的 private `sources` 再換 `onInterruption`：引擎已經在跑，跟 AVAudioEngine 執行緒的讀取有資料競態。超過次數就不接回（或照算次數的節奏等 2、4、8…30 秒）：麥克風停太久、會出「一直在重新連接」的提示，違反 F24.4。上限 3 秒以上：看門狗 3 秒沒資料就提示、當成斷線重開（算次數）。把麥克風改成直接開真的輸入裝置（不用預設輸入＋輸出的聚合裝置），輸出變了引擎就不會停：根本解，但改變上游跟著系統預設的行為（換預設麥克風要另外聽），要真的麥克風才測得到，風險大，留給之後 |
| DF34 | 開始錄音時先暫停麥克風（F25）：設定 `maStartMicPaused`（預設關）；只在雙音源、一場錄音開始的那一次。不加接點：在 F24 的 `@ForkMicUID` 第一次讀 UID 時（引擎還沒開）把麥克風音源的 `onSamples` 包一層、先送 0；`ForkStartup` 包 `recorder.onStarted`，先 `setMicPaused(true)` 再放開，之後全是上游的暫停。設定列放在既有的 `ForkRecordingSettingsRows()`（2026-12-16 MS1，使用者選方向 A） | 在 `RecordingWriter` 建立時把 `micMuted` 設成 true（或 `Recorder.begin` 在 `start()` 之前呼叫 `setMicMuted`）：最直接，但要 1 行接點，已經 99，要先整併。只在 `onStarted` 呼叫 `setMicPaused(true)`、不擋：開頭會漏進幾毫秒到零點幾秒（`pending` 裡的麥克風聲音照寫），違反 F25.2。按暫停時把 `pending[0]` 改成 0（MS1 方向 B）：只解決一部分，還會抹掉按下前的聲音，使用者沒選。設定列放在「錄音來源」旁邊：要多一行 SettingsView 的接點 |
