# SD2 AI Usage v2.0 規格與驗收清單（已確認定案）

本文件整理 v2.0 的功能規格、新介面設計、技術風險與可驗證的驗收標準。
**所有項目在未實測通過前維持未勾選。**

---

## 範圍總覽

本次納入推薦組合（`A1`、`A2`、`A3`、`B1`、`C1`、`E1`、`C3`），順手加入同段邏輯的 `E4`，以及全新可切換的 **v2 多介面呈現模式**（涵蓋總覽 `B2`、補齊 4 條額度 `B3`、遠距大字 `D4`、桌面時鐘 `D5` 的介面布局，均透過 `--style` 切換、不需重燒）。

| 編號 | 對應構想 | 變更端 | 摘要 |
| --- | --- | --- | --- |
| `SPEC-1` | A1 | 兩邊 | Mac 重開機後自動恢復 USB 連線（免手動拔插） |
| `SPEC-2` | A2 + E4 + A5 | 兩邊 | 偶發讀取失敗保留舊資料並變暗；數值未變改輕量心跳且不重畫螢幕；紀錄檔自動輪替 |
| `SPEC-3` | A3 | 兩邊 | 錯誤訊息繁體中文化並附具體修復指令 |
| `SPEC-4` | B1 | 兩邊 | 用完預估（Pace / ETA，如「約 4 天 15 時用完」或「餘裕 18%」） |
| `SPEC-5` | C1 | 兩邊 | 高用量視覺警示（≥80% 橘框脈動、≥90% 紅框閃爍＋背光呼吸＋自動跳頁） |
| `SPEC-6` | E1 | 兩邊 | Mac 鎖定或睡眠時自動關螢幕，回來即亮（不寫入 NVS） |
| `SPEC-7` | C3 | 兩邊 | Claude Code 許可／提問／長任務完成即時彈窗提醒 |
| `SPEC-8` | v2 UI | 兩邊 | 可切換的多種 240×240 呈現介面（`classic` / `dashboard` / `dials` / `big` / `clock`） |
| `SPEC-9` | 2.2.0 | 兩邊 | 快重置的額度降一級警示；用過 80% 以上的額度重置時彈窗通知 |

---

## 實作前已驗證的事實與技術風險

1. **韌體容量充裕**：實測 `pio run -e sd2_c3` 結果為 Flash `495,032 / 1,310,720 bytes`（37.8%，尚餘 ~815 KB）；靜態 RAM `21,640 / 327,680 bytes`（6.6%），加上 240×240×16-bit Sprite（115.2 KB）仍餘 ~170 KB heap；分區表為預設 `default.csv`（雙 1.25 MB OTA + 1.375 MB SPIFFS）。
2. **CodexBar 0.87.0 實測資料**：
   - `claude`、`codex`、`copilot` 皆直接回傳 `pace`（含 `deltaPercent`、`etaSeconds`、`willLastToReset`、`stage`）。
   - `antigravity` **不回傳 `pace`**，且 `extraRateWindows` 實際有 **4 條**（目前被 `rows[:3]` 與 `MAX_ROWS=3` 截掉第 4 條 `Claude/GPT weekly`）。
3. **A1 根因分析（來自實機紀錄與 `HWCDC.cpp`）**：
   - `sd2-ai-usage.log` 在 Mac 重開機後出現「找到序列埠但方塊沒有回應」直到手動拔插（方塊接在 Hub `/dev/cu.usbmodem112401`，重開機期間不斷電）。
   - Arduino-ESP32 `HWCDC.cpp` 在 USB bus reset 後將 `connected` 設為 `false`，且預設 TX ring buffer 僅 256 bytes（`replyHello()` 約 237 bytes），加上 `setTxTimeoutMs(0)` 易卡住回覆；另 `HWCDC::deinit()` 會改寫 GPIO18/19 模式，直接 `Serial.end(); Serial.begin()` 不可行。
   - **重要副作用防護**：夜間關螢幕期間 Mac 睡眠不會送資料，A1 不可盲目 `ESP.restart()` 洗掉時間同步導致半夜亮屏，必須避開夜間模式並以 RTC 保留時間或僅在 USB 恢復供電/Bus Reset 後無回應時觸發。
4. **E1 macOS 偵測實測（Apple Silicon / macOS 27.3）**：
   - `ioreg -n Root -d1 -a` 的 `IOConsoleLocked` 可直接偵測鎖定（零外部套件）。
   - `pmset -g powerstate IODisplayWrangler` 在 Apple Silicon **不支援（報錯）**，改用 `pmset -g powerstate IOMobileFramebufferShim`（`1` 亮 / `0` 暗）有效。
5. **中文字型重新產生依賴**：
   - 新增中文介面字元必須跑 `tools/make_fonts.py` 重新產生 `firmware/src/fonts/*.h`。
   - 本機目前尚未安裝 `pillow` 且無 `NotoSansTC-Bold.otf`；因 Homebrew Python 3.15 受 PEP 688 限制，建議在 `tools/.venv` 建立隔離環境安裝 `pillow`（僅編譯期使用，Mac 常駐程式仍維持零第三方套件）。

---

## 詳細規格與驗收清單

### SPEC-1（A1）：Mac 重開機後自動恢復連線

**設計**：採「韌體＋Mac 雙層保護」，且先做最小實測驗證後定案。
- **韌體層**：
  - `Serial.setTxBufferSize(1024)` 加大 TX 緩衝，並監聽 `ARDUINO_HW_CDC_BUS_RESET_EVENT` 清除殘留 TX 狀態。
  - 若偵測到 USB Bus Reset 或 USB 重新連線（SOF 恢復），且在 `60s` 內未收到合法封包（且非夜間關螢幕狀態）：透過暫存器拉低 D+ pullup 250ms 模擬拔插後重啟（`RTC_NOINIT_ATTR` 保留 `syncEpoch`/`tzOffsetMin` 避免重啟丟失時鐘與夜間狀態），設 3 分鐘冷卻時間避免重啟迴圈。
- **Mac 層**：
  - `connect()` 連續 2 輪（約 10s）看到序列埠但 `no-reply` 時，先以 `ioreg` 確認該埠為 Espressif `0x303A:0x1001`，再透過 `termios`/`fcntl` 發送正常硬體重置脈衝（`DTR=0, RTS=1` 100ms → `DTR=0, RTS=0`，絕不進入下載模式），每次重置至少間隔 60s。

**驗收標準**：
- [x] `SPEC-1.1` 正常運作時不誤觸發重啟或斷線（連續運作 30 分鐘無多餘重連紀錄）。
- [ ] `SPEC-1.2` 夜間關螢幕時段即使 Mac 睡眠不送資料，方塊不會重啟亮屏。
- [ ] `SPEC-1.3` 模擬或實測 Mac 重開機後（不手動拔插 USB），方塊在 2 分鐘內自動恢復連線並更新畫面。

---

### SPEC-2（A2 + E4）：讀取失敗降級保留舊資料 ＋ 差異傳送與省電重畫

**設計**：
- **A2 降級策略**：
  - Mac 端為每個服務保存最近一次成功的 `last_good` 與連續失敗次數 `fail_count`。
  - 連續失敗 `< 3` 次（約 9 分鐘，可於 `config.json` 以 `stale_grace_polls` 調整）且有 `last_good`：續傳舊 `rows` 並加 `"stale":true`，韌體將該頁數字與進度條降亮約 45%，底部顯示橘點＋「暫離·n 分鐘前」。
  - 連續失敗 `≥ 3` 次或啟動後從未成功：改傳正式 `"error"` 與 `"hint"` 進入錯誤頁。
- **E4 差異傳送與按需重畫**：
  - Mac 端比對服務資料內容（排除 `now`）；未變更時 30 秒保活改送輕量 `{"type":"ping","now":...,"tz":...}`（約 40 bytes），僅於資料變更、剛連線、設定變更或每 10 分鐘強制同步時送完整 `usage`。
  - 韌體收到 `ping` 更新時間與 `lastFrameMillis`，回傳 `{"type":"pong"}`，不標記整頁 `dirty`。
  - 韌體 `loop()` 僅在畫面內容簽章改變（換頁、時鐘分鐘變化、連線狀態變化、動畫幀）時才 `render()` 推 SPI，穩態下由每秒 1 次降為每分鐘 1–6 次。

- **A5 紀錄檔自動輪替**：
  - Mac 端紀錄輸出於啟動時與每次寫入前檢查大小（預設上限 `512 KB`），超過即輪替為 `.1` / `.2`（最多保留 2 份舊檔），避免 `~/Library/Logs/sd2-ai-usage.log` 無限膨脹。

**驗收標準**：
- [x] `SPEC-2.1` 單次 CodexBar 失敗（如模擬逾時）時，方塊保留上次數字並明顯變暗、底部顯示暫離狀態，不跳紅驚嘆號頁。
- [x] `SPEC-2.2` 連續 3 次失敗後切換至錯誤頁；下次成功後立刻恢復正常亮度與最新數字。
- [x] `SPEC-2.3` 資料未變動時，Mac 30s 保活改送 `ping` 且方塊正常維持連線（不出現「Mac 未連線」），`--screenshot` 截圖時間與倒數仍正確隨分鐘更新。
- [x] `SPEC-2.4` 紀錄檔超過 512 KB 時自動輪替且僅保留最多 2 份歷史檔。

---

### SPEC-3（A3）：錯誤訊息繁體中文化與修復指令

**設計**：
- Mac 端將常見 CodexBar 英文錯誤映射為繁體中文 `error`（原因）＋ `hint`（具體解法），例如：
  - Claude cookie/OAuth/401/expired → 「Claude 登入已過期」／「請執行 claude auth login」
  - Antigravity 沒有即時資料 / agy 缺失 → 「Antigravity 無法讀取」／「請安裝 agy 或執行 agy login」
  - Copilot 未授權 / No available fetch strategy → 「Copilot 尚未授權」／「請執行 codexbar config login --provider copilot」
  - Network error / timed out → 「網路連線逾時」／「請檢查網路，將自動重試」
  - Codex 登入過期 → 「ChatGPT 登入已過期」／「請在 CodexBar 重新登入」
  - 找不到 CodexBar → 「找不到 CodexBar」／「請安裝 CodexBar CLI」
- 韌體 `ProviderView` 新增 `hint[96]`，錯誤頁下方顯示該服務專屬修復指令（無 `hint` 時退回預設提示）。

**驗收標準**：
- [x] `SPEC-3.1` 透過單元測試驗證 6 類錯誤字串皆轉為正確繁中原因與指令。
- [x] `SPEC-3.2` 以 `--demo` 或測試封包送出錯誤頁並 `--screenshot` 檢視，所有中文字元正確渲染、無方框（`□`）且無文字裁切重疊。

---

### SPEC-4（B1）：用完預估（Pace / ETA）

**設計**：
- 協定在每個 `UsageRow` 新增選用欄位：`pace_delta`（int，負數=餘裕%、正數=超前%）、`pace_eta`（uint32，距離用完秒數，`0` 表示不會提前用完或未知）、`pace_runout`（bool）。
- Mac 端優先讀取 CodexBar 回傳的 `pace.primary` / `pace.secondary` / `pace.tertiary`。
- （待確認決策 D1）對於不回傳 `pace` 的 `antigravity`，建議在 Mac 端依 `(usedPercent, resetsAt, windowMinutes)` 以線性速率補算（需已過週期 ≥5% 且 `usedPercent > 0`），讓四家服務顯示一致。
- 畫面呈現：
  - 會提前用完（`pace_runout == true`）：橘/紅字顯示「約 X 天 Y 時用完」或「約 X 時 Y 分用完」。
  - 正常/有餘裕：灰/綠字顯示「餘裕 N%」或「進度正常」。

**驗收標準**：
- [x] `SPEC-4.1` 單元測試驗證 CodexBar 實測 JSON（Claude / Codex / Copilot / Antigravity）能正確解析出 `pace_delta`、`pace_eta`、`pace_runout`。
- [x] `SPEC-4.2` 實機 `--screenshot` 驗證有餘裕與提前用完兩種情況在 1/2/3 列版面皆清晰可讀、不與重置時間撞字。

---

### SPEC-5（C1）：高用量視覺警示（邊框閃爍、背光呼吸、自動跳頁）

**設計**：
- 門檻設定於 `config.json`（預設 `warn_pct: 80`、`crit_pct: 90`），同步至韌體 `DisplayConfig`（存 NVS），可透過 `--warn-pct` / `--crit-pct` 調整（順便涵蓋 C2 基礎）。
- **警示表現**：
  - 單一服務最高用量 `80%–89%`：該頁外框 3px 橘色平滑脈動。
  - `≥ 90%`：該頁外框 4px 紅色閃爍 ＋ 背光在目前設定亮度的 `45%–125%`（夾限 `10–100%`）之間做約 2 秒週期呼吸。
- **自動跳頁**：當某服務從低於門檻**新跨過** `warn_pct` 或 `crit_pct` 時，立即切換 `st.active` 至該頁並延長停留（`max(rotateSec * 2, 20s)`），之後恢復正常輪播（避免鎖死看不到其他服務）。
- **夜間／鎖定尊重**：處於夜間關螢幕或 Mac 鎖定關屏狀態時，**絕對不點亮背光**。

**驗收標準**：
- [ ] `SPEC-5.1` 示範資料含 91% 項目時，實機可見紅框閃爍與背光呼吸，且 `--screenshot` 可見警示邊框。
- [x] `SPEC-5.2` 模擬用量從 75% → 85% 時，方塊自動跳到該服務頁；停留結束後恢復輪播。
- [ ] `SPEC-5.3` 夜間或 Mac 鎖定期間即使送出 95% 用量，背光維持 0（不亮屏）。

---

### SPEC-6（E1）：Mac 鎖定或睡眠時方塊自動關螢幕，回來就亮

**設計**：
- 協定新增純記憶體控制封包（**不寫入 NVS**，保護 flash 壽命）：`{"type":"screen","off":true|false}`。
- 韌體實際關屏條件：`effectiveOff = nightOff || hostScreenOff || idleOff`。
- Mac 端每 2 秒檢查 `ioreg -n Root -d1 -a`（`IOConsoleLocked`）與 `pmset -g powerstate IOMobileFramebufferShim`（螢幕關閉狀態）；狀態切換時立即送出 `{"type":"screen","off":...}`。
- （待確認決策 D2）Mac 進入系統深睡（闔蓋）時行程會被凍結，建議韌體端加上可開關的 `idle_off_sec`（預設 300 秒）：Mac 斷訊 2 分鐘先顯示紅字「Mac 未連線」，滿 5 分鐘無任何封包則自動關背光，Mac 醒來送出第一個封包即刻亮屏。

**驗收標準**：
- [ ] `SPEC-6.1` 按下 Mac 鎖定螢幕（`Ctrl+Cmd+Q`）後 3 秒內方塊背光關閉；解鎖後 3 秒內亮起並顯示最新畫面。
- [ ] `SPEC-6.2` 鎖定／解鎖不觸發 NVS 寫入（驗證 `config` 訊息未變且無 NVS 寫入紀錄）。
- [ ] `SPEC-6.3` 夜間時段內解鎖 Mac，仍尊重夜間規則保持關螢幕（除非手動關閉 `--night`）。

---

### SPEC-7（C3）：Claude Code 事件提醒（需要許可／提問／長任務完成）

**設計**：
- **本地 IPC**：`ai_usage_bridge.py` 監聽 Unix domain socket `~/Library/Caches/sd2-ai-usage/bridge.sock`（權限 `0600`），主迴圈以 `select.select` 等待，收到事件後 `<100ms` 推送至方塊。
- **Hook 腳本**（`mac/claude_hook.py`，僅用標準函式庫）：
  - 讀入 Claude Code hook stdin JSON，送給 socket（逾時 0.3s、任何錯誤靜默吞掉、永遠回傳 exit code 0，**絕不卡住 Claude Code**）。
  - 事件對應：
    - `PermissionRequest` → `kind="perm"`、「Claude 需要許可」＋工具名/專案資料夾名（不傳送敏感對話內容），TTL 60s。
    - `Notification`（`elicitation_dialog` / `idle_prompt`）→ `kind="ask"`、「Claude 等你回覆」＋專案名，TTL 60s。
    - `Stop` → 僅在任務執行超過門檻（預設 30 秒，透過 `UserPromptSubmit` 記錄時間）時送 `kind="done"`、「Claude 任務完成」＋專案名，TTL 15s。
    - `UserPromptSubmit` / `PostToolUse` → 送 `{"type":"alert","clear":true}` 立刻清除彈窗。
- **安裝方式（動設定前必先確認）**：
  - 提供 `--install-claude-hooks` / `--uninstall-claude-hooks`，執行前自動備份 `~/.claude/settings.json`，僅合併 `hooks` 區塊。
- **韌體彈窗**：全螢幕高對比提示卡（橘/青/綠閃爍框＋標題＋專案/工具名＋剩餘秒數），同樣尊重夜間與 E1 鎖屏不亮背光。

**驗收標準**：
- [x] `SPEC-7.1` 透過測試指令推送 `perm` / `ask` / `done` / `clear` 到 socket，方塊 <200ms 切出彈窗並可被 `clear` 或 TTL 關閉，`--screenshot` 確認無亂碼方框。
- [x] `SPEC-7.2` 停止背景程式時執行 `claude_hook.py`，在 <0.5s 內以 exit code 0 結束（不阻塞 Claude Code）。
- [ ] `SPEC-7.3` 經使用者同意安裝 hooks 後，實際在 Claude Code 觸發需要許可時，方塊即時顯示提醒，核准後自動消失。

---

### SPEC-8（v2 UI）：可切換的多種呈現介面（`--style`）

**設計**：
透過 `python3 mac/ai_usage_bridge.py --style <模式>`（存進 `config.json` 與方塊 NVS `cfg.style`）隨時切換呈現方式，免重燒。同時將 `MAX_ROWS` 由 `3` 擴增為 `4`（補齊 Antigravity 第 4 條額度）。

提供 5 種風格（請看互動預覽挑選要實作的子集或全收）：

1. **`classic`（標準詳細 — v1 強化版）**：單一服務頁輪播，依條數自動切圓環（1）／寬列（2）／緊湊列（3–4），整合 B1 用完預估。
2. **`dashboard`（四格總覽 — 2×2 四宮格）**：**同一畫面一次看四家服務**（Claude / GPT / AGY / Copilot），每格顯示代表色、主百分比與雙迷你進度條（5h＋每週），超過 80%/90% 該格邊框變色強調。
3. **`dials`（雙圓錶儀表 — 手錶／座艙風）**：以左右雙圓弧儀表（2 條）或 2×2 小圓環（3–4 條）取代橫條，圓環上帶白色時間刻度點，下方顯示倒數與用完預估。
4. **`big`（遠距大字 — 極簡焦點風）**：聚焦目前最吃緊的一個百分比（超大 56–64px 著色數字）＋一條粗進度條＋一行預估/倒數，1 公尺外一眼看懂。
5. **`clock`（大時鐘＋用量膠囊）**：回歸桌面時鐘本質，上半部超大時間與日期星期，下半部並列四家服務精簡用量條，有高用量時變色提醒。

（可選擴充：`--style mix` 讓總覽頁 `dashboard` 與各服務詳細頁一起輪播。）

**驗收標準**：
- [ ] `SPEC-8.1` `python3 mac/ai_usage_bridge.py --style <mode>` 可即時切換介面並寫入 NVS，方塊重開機後維持該模式。
- [x] `SPEC-8.2` 所有啟用的風格皆以 `--screenshot` 擷取實機畫面確認：文字無方框、無重疊裁切、Antigravity 4 條額度完整顯示。
- [x] `SPEC-8.4`（2.1.0）`--page-style antigravity=dials` 只把 Antigravity 頁改成圓錶，其他服務維持 `--style` 的畫面。設定存在 Mac 的 `config.json`，隨用量封包送出，不寫入方塊 NVS。四圓錶的每個額度顯示縮寫名稱、百分比、時間刻度和重置倒數，最長的文字不重疊、不裁切。
- [x] `SPEC-8.3` C1 高用量警示邊框、A2 暫離變暗與 C3 彈窗在每一種風格下都能正常疊加運作。

---

### SPEC-9（2.2.0，已燒錄）：降級警示與重置提醒

**已確認的選擇（2026-12-21）**：降一級、離重置 15 分鐘內開始降、重置前 ≥ 80% 才通知、用全螢幕彈窗 15 秒。

**A. 降級警示（韌體）**
- 每個額度先依用量算出原本的等級：`≥ crit_pct`（預設 90）是紅框閃爍加背光呼吸，`≥ warn_pct`（預設 80）是橘框。
- 如果該額度的重置時間已知，而且「離重置 ≤ 15 分鐘」或「重置時間已過、還沒收到新資料」，就降一級：紅框閃爍加呼吸 → 穩定橘框；橘框 → 沒有外框。
- 一個服務的等級取它各額度降級後的最高值。例如 Claude 5 小時 95% 剩 10 分鐘、每週 85%，結果是橘框（兩者都是 1 級）。
- 這個等級同時用在：單頁外框、總覽與時鐘畫面的外框、背光呼吸。韌體用自己的時鐘計算，到了 15 分鐘那一刻會自己停止閃爍，不必等 Mac 送新資料。
- 自動跳頁：在 15 分鐘內才跨過門檻的額度不觸發跳頁。
- 重置時間未知（例如 Antigravity 的 Claude/GPT 5 小時有時沒有重置時間）的額度不降級，維持原本的警示。
- 不另外加標示，頁面上原本的「…後重置」倒數就說明了為什麼沒有閃。
- 新設定 `--alert-grace 分鐘數|off`（1–120，預設 15，`off` = 不降級），和警示門檻一樣存進方塊 NVS 與 `config.json`，`--check` 會顯示。

**B. 重置提醒（Mac 端偵測，韌體顯示）**
- Mac 端記住每個服務上一次成功讀到的各額度。下一次成功讀取時，同名額度符合下列條件就算「已重置」：
  - 上一次用量 ≥ `warn_pct`（預設 80；警告門檻關閉時用 80）。
  - 重置時間兩次都已知：新的重置時間比舊的晚至少 30 分鐘，而且用量下降。
  - 重置時間有一次未知：用量下降至少 50 個百分點。
- 符合時送出彈窗 `{"type":"alert","kind":"reset","title":"Claude 已重置","detail":"5 小時額度 · 重置前 92%","ttl":15}`，並寫進紀錄檔。
- 同一次讀取有多個額度重置時，合併成一個彈窗，副標依序列出，放不下就截斷。
- 不通知的情況：背景程式剛啟動的第一次讀取（沒有比較基準）、暫離（`stale`）或讀取錯誤的資料、方塊韌體低於 2.2.0（舊韌體會把不認得的種類當成橘色「需要許可」）。
- Mac 睡眠期間發生的重置，會在醒來後第一次讀取時通知。
- 偵測時間取決於讀取間隔，最多比實際重置晚約 3 分鐘（`poll_seconds` 預設 180）。
- 韌體新增彈窗種類 `reset`：綠框、標題、副標、「自動返回 · 15s」，15 秒後回到輪播。正在顯示 Claude「需要許可」或「等你回覆」彈窗時，不會被重置彈窗蓋掉。夜間或 Mac 鎖定關屏時不點亮螢幕；彈窗在關屏期間到期就不再補顯示。
- 新設定 `--reset-alert on|off`（預設 on，只存在 Mac 的 `config.json`）。`--send-alert reset` 可以測試彈窗。
- 文字只用字型已有的字；如果需要新字，用 `tools/.venv`（已有 Pillow 13.0.0）重新產生字型。

**驗收標準**：
- [x] `SPEC-9.1` 原生測試：95% 剩 20 分鐘 → 紅（2）；95% 剩 15 分鐘 → 橘（1）；85% 剩 10 分鐘 → 無（0）；95% 重置時間已過 → 橘；重置時間未知 → 不降級；`alert_grace` 為 0 → 不降級；兩個額度取降級後的最高值。
- [x] `SPEC-9.2` 原生測試：總覽、時鐘、`mix` 總覽頁的外框和背光呼吸用同一個降級後等級；15 分鐘內才跨過 90% 的額度不跳頁，超過 15 分鐘的照常跳頁。
- [x] `SPEC-9.3` 實機：送出 Claude 95% 剩 10 分鐘的資料，截圖是橘框而不是紅框；請使用者確認背光沒有呼吸（截圖看不出背光）。改成剩 3 小時後恢復紅框。
- [x] `SPEC-9.4` `--alert-grace 30`、`--alert-grace off` 存進 `config.json` 和方塊，`--check` 顯示正確，方塊重開機後保留。
- [x] `SPEC-9.5` Mac 單元測試：92% → 3% 且重置時間晚 5 小時 → 一個彈窗；70% → 0% → 不通知；92% → 90% 且重置時間不變 → 不通知；重置時間未知 92% → 10% → 通知；暫離、錯誤、第一次讀取 → 不通知；同次兩個額度重置 → 合併成一個；`--reset-alert off` → 不通知；韌體 2.1.0 → 不送。
- [x] `SPEC-9.6` 實機：`--send-alert reset` 顯示綠色「已重置」彈窗，截圖沒有方框亂碼，15 秒後自動回到輪播；先送 `perm` 再送 `reset`，畫面維持「需要許可」。
- [x] `SPEC-9.7` 用暫存的兩次讀取資料（模擬重置前後）跑完整的 Mac 端流程，方塊顯示重置彈窗。
- [ ] `SPEC-9.8` 真實額度重置時出現彈窗。無法在交付前安排，交付時標為未驗證，等下一次有額度用到 80% 以上再重置時觀察。

---

## 不做的事（Out of Scope）

以下項目明確排除在 v2.0 之外（留待後續版本視需求規劃）：
- Wi-Fi / 藍牙無線連線與 OTA 無線更新（`F1–F4`, `G4`）— 維持「方塊無金鑰、純 USB 資料流」的安全架構。
- 7 天歷史折線圖與 API 費用換算（`B5`, `B6`, `B10`）— 涉及本地持久化資料庫。
- Mac 選單列 GUI App / 全域快捷鍵（`C5`, `C6`）— 維持純 Python 零依賴常駐腳本。
- 像素吉祥物動畫與換頁滑動動畫（`D1`, `D2`）。
- 網頁一鍵燒錄與英文語系（`G1–G8`）。
- 專案外環境與原始備份檔：`backup/sd2_original_4MB.bin`、`backup/sd2_verified_4MB.bin` 絕不更動；`firmware/platformio.ini` 腳位絕不更動。

---

## 已確認的決策（2026-12-19 定案）

1. **範圍**：全數納入 `SPEC-1`～`SPEC-8`（含 `A5` 紀錄檔輪替與 `B3` 補齊 Antigravity 第 4 條額度）。
2. **v2 介面風格**：全部 5 種（`classic` / `dashboard` / `dials` / `big` / `clock`）加上 `mix`（四格總覽＋單頁輪播），透過 `--style` 切換並存進 NVS。
3. **Antigravity 用完預估（D1）**：由 Mac 端用線性速率補算（已過週期 ≥5% 且 `usedPercent > 0`），讓四家一致。
4. **Mac 深睡自動關屏（D2）**：鎖定／螢幕關閉 3 秒內關背光；Mac 深睡斷訊時 2 分鐘顯示「Mac 未連線」、5 分鐘自動關背光、醒來即亮（可設 `idle_off_sec`）。
5. **編譯期字型工具**：建立隔離 `tools/.venv` 安裝 `pillow`，並下載 `NotoSansTC-Bold.otf` 至 `tools/fonts-src/`（已 `.gitignore`）。
6. **燒錄與 `~/.claude/settings.json`**：編譯與本地測試完成後，動手燒錄方塊與寫入 `~/.claude/settings.json` 前會先停下來提供摘要／diff 徵求最後確認。
