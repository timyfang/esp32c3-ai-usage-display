# SD2 AI Usage v2.0 開發進度紀錄

本文件記錄開發思路、驗證證據與待解項目。

---

## 階段摘要

- **2026-12-20（v2.0.0 實機升級與圓錶複驗）**
  - `de83ba2` 已從 v1.3.0 升級至 v2.0.0。讀回核對通過，原顯示設定保留，背景服務可取得四家用量。未安裝 Claude Hooks。
  - 實機截圖發現四圓錶的標籤碰到圓弧。已另作完整備份，將 `109f0fe` 的排版修正版燒錄至同一台 SD2，版本號維持 v2.0.0。燒錄後核對映像和實機畫面，恢復原設定。
- **2026-12-19（v2.0.0 燒錄前複驗，版本 `4924cd4`）**
  - 結論為**暫緩燒錄**。編譯及現有測試通過，但額外模擬重現 USB、輪詢、倒數與顯示錯誤。未改動方塊、背景服務、使用者設定或備份。既有驗收清單維持原狀。
  - **已確認的修正計畫**（保留現有依賴、接腳及個人設定，獲准在暫存區使用 ty）
    1. `SPEC-1/2/6/7` 將 CodexBar 查詢移到背景，維持 30 秒心跳、3 秒內鎖屏與即時提醒。限制 USB 重置目標，僅在有重連跡象且逾時時恢復，測試無封包滿 300 秒關屏、重連後補送畫面及狀態。
    2. `SPEC-2/4/5` 拒絕不合格式或來源不符的用量，沿用失敗降級策略。分開校時與預估計時，測試 600 秒預估過 120 秒應餘 480 秒。保留上次有效門檻，測試暫離恢復不重複跳頁、長時間輪播持續。
    3. `SPEC-4/7/8` 調整文字寬度和排版，檢查六種風格。以暫存測試資料驗證 Hook 合併和移除只影響本專案的命令，不安裝 Hook。
    4. 各項補回歸測試並重建，依 `CLAUDE.md` 規則 1、4 核對備份、確認目標及取得寫入同意。燒錄後讀回版本、測試服務與截圖，未實測項目保留未驗證。
- **2026-12-19（v2.0.0 全數功能程式碼實作與本地編譯／單元測試完成）**
  - 完成 `SPEC-1`～`SPEC-8` 全部韌體（`v2.0.0`）與 Mac 端（`v2.0.0`）實作、重新產生 136 個繁中字元＋7 套字型（含 `FONT_TINY_13` 與 `FONT_NUM_60`）。
  - PlatformIO 編譯全數通過：Flash `607,350 / 1,310,720 bytes`（46.3%）、RAM `22,936 / 327,680 bytes`（7.0%）。
  - Mac 端 18 項單元測試（`mac/test_bridge.py`）全數通過。
  - **待使用者同意**：燒錄韌體至 `/dev/cu.usbmodem112401`（`CLAUDE.md` 絕對規則 4）與寫入 `~/.claude/settings.json` hooks；同意後執行實機截圖與逐項驗收。
- **2026-12-18（Step 1 & 2：需求核實、風險排查與 v2 介面規劃）**
  - 完成現有程式碼（韌體 v1.3.0 / Mac bridge v1.2.1）、PlatformIO 編譯容量、CodexBar 0.87.0 實機輸出、`HWCDC.cpp` 驅動源碼、`sd2-ai-usage.log` 歷史斷線紀錄與 Apple Silicon macOS 電源／鎖定偵測驗證。
  - 撰寫 [docs/SPEC.md](SPEC.md) 與互動式 240×240 v2 介面預覽，等待使用者確認範圍、介面風格與依賴授權後開始實作。

---

## 已驗證

- [x] **SPEC-8 第二次燒錄**。兩次讀取裝置，存入 `backup/pre-dials-20261220-181705-wmh1yI/`。每份 4,194,304 bytes，`cmp` 及 SHA-256 相符，應用區也與首次燒錄的 `de83ba2` 一致。修正版在 0x10000 由 esptool 獨立核對 634,880 bytes 通過，映像 SHA-256 為 `2f3087d4aea17cb24d09a0ca0df00ad3485b562d91b5168cd9ef769b652807fd`。開機回報 v2.0.0，顯示設定與燒錄前一致，四家服務 `--check` 全數正常。
- [x] **SPEC-4.2、8.2、8.3 實機畫面**。以 bridge 的 `grab_screen` 從 SD2 擷取 240×240 畫面。單列、雙列、三列的餘裕與提前用完均可讀，四列和四圓錶完整顯示 Antigravity，單圓與四圓錶的 100% 及長標籤未碰到弧線。逐一檢視 classic、dashboard、dials、big、clock、mix，六種風格各測試 91% 紅框、暫離變暗、提問彈窗和清除。
- [x] **SPEC-1.1 連線紀錄**。第一版修正韌體 `de83ba2` 於 15:00–18:00 進行 60 輪查詢，最長間隔 181 秒，無中斷或額外重連。另一時段 13:24:01 系統回報裝置無法使用（Errno 6），13:24:08 自動重新連線。原因未確認，未將此當作 Mac 重開機測試。後續 `109f0fe` 僅改畫面，未重跑 3 小時測試。
- [x] **SPEC-2.3 心跳**。以實際 Mac bridge 和 Claude 用量送出一個完整封包，之後在 30.89 與 61.44 秒收到兩個 pong，無重複用量封包。截圖時鐘從 11:11 更新為 11:12，重置倒數從 3 小時 38 分減至 3 小時 37 分，無離線提示。
- [x] **SPEC-7.1 本機事件通道**。以真實 Mac bridge 和 SD2，從 Unix socket 依序送出三種測試事件，每次各送一次 clear。從連線前至裝置完成繪圖、傳回截圖標頭，許可為 43.9 ms、提問 54.3 ms、完成 106.7 ms，三次清除為 67.8、151.3、128.2 ms。六張實機截圖均符合預期，提示無缺字且清除後回到用量頁。量測時省略截圖工具預設的 300 ms 等待，不含實體面板反應時間。未安裝 Claude Hooks。
- [x] **SPEC-2.1、2.2 失敗與恢復**。用 Mac 端 `ProviderCache` 依序傳送成功、三次模擬逾時、再次成功的結果。實機前兩次保留 12% 和 48% 且變暗，出現橘字「暫離」，第三次顯示網路逾時與解法。成功後首列立即變為 16% 並恢復顯示亮度。
- [x] **SPEC-5.2 門檻與 SPEC-8 混合輪播**。以 ChatGPT 為首頁，將第二頁 Copilot 從 75% 提至 85%，輪播間隔 3 秒。畫面立即跳至 Copilot 並出現橘框，第 18.5 秒仍停留，第 20.5 秒回到 ChatGPT。接著以低用量重測 mix，實機截圖依序為總覽、ChatGPT 詳情、Antigravity 四列，排除先前警示停留造成的誤判。
- [x] **暫存工具已清除**。ty 1.5.0 只裝在本次暫存目錄，檢查後已移除並確認路徑不存在。同步清理了隔離工具鏈及重建副本，未變更系統 Python 或專案依賴。

- [x] **SPEC-8 圓錶間距**。將 TFT_eSPI 的圓弧及圓頭納入字型像素碰撞檢查。原本只量文字時漏掉的重疊，在 684 組測例中重現 94 組。將長標籤移至圓弧下方，單圓錶加大內徑，100% 時縮小百分號。用 Clang ASan / UBSan 重跑 684 組皆通過。原生測試保留四圓錶、99.6% 與 100% 案例。
- [x] **建置與靜態檢查**。工作目錄和隔離重建各通過 Python 3.9.6 與 3.15.2 各 27 項、原生韌體 7 個情境及 14 個畫面、Shell 語法、Ruff、ty 及 PlatformIO。從本機快取解出工具鏈及函式庫，沿用原有 esptool 的 Python 配套檔，清除隔離目錄的編譯輸出後重建。排版修正後 Flash 607,578 bytes，隔離建置 607,706 bytes，兩者靜態 RAM 22,936 bytes。工作目錄映像為 ESP32-C3、DIO 40 MHz、4 MB，esptool 校驗通過。
- [x] **實機升級與備份**。在 `backup/pre-v2-20261220-110249-GuAw7S/` 保存 v1.3.0 的兩次完整讀取，每份 4,194,304 bytes，`cmp` 與 SHA-256 一致。兩份歷史原廠備份未動。燒錄 `de83ba2` 後以 esptool 在 0x10000 獨立比對 634,848 bytes 成功，開機回報 v2.0.0、Sprite 正常，`--check` 四家服務全數正常。已復原 classic、亮度 30%、夜間 00:00–09:00 和 LaunchAgent。
- [x] **SPEC-3.2 錯誤提示**。使用測試封包與 `--screenshot` 同一讀圖流程取得六個 240×240 實機畫面。Claude、ChatGPT、Copilot、Antigravity、網路逾時及找不到 CodexBar 均能完整顯示原因與修復指令，無缺字或裁切。

- [x] **SPEC-7 Hook 合併**。限定 Python 命令與本專案完整路徑，保留同組其他命令，支援含空格的路徑。暫存設定檔中來回安裝／移除後原設定相同，兩次操作即使在同一秒也各有備份。錯誤結構拒絕寫入。未操作真實 Claude 設定。Python 各 27 項、韌體 7 項、13 組畫面、Ruff、ty、建置通過。

- [x] **SPEC-4/8 預估時間及文字**。用每個服務的採樣時間計算倒數，讓 ping 只校正現在時間。10 分鐘預估在 4 次心跳後為 8 分，未滿 100% 的 99.6% 顯示 99% 與剩餘時間。調整總覽標籤與長時間文字，雙列、三列均保留重置和預估。舊版 11 組有 6 組失敗，新版 13 組原生畫面測試全通過。以已提交字型模擬 684 組不同服務、版式、列數與用量，未偵測到文字像素交疊、缺字或超出面板。其餘 7 個韌體情境、兩版 Python 各 25 項、Ruff、ty 與建置通過。此階段為文字模擬，非實機。

- [x] **SPEC-5 跳頁與輪播**。僅對相同服務的有效數值比較門檻，89.6% 不提前觸發 90% 警示。改以無號經過時間判斷停留。舊版在暫離恢復與第 25 天兩個案例失敗，修改後驗證 75% → 85% 跳頁、20 秒後輪播、91% 暫離後恢復不重跳及第 25 天繼續輪播，韌體 7 項與兩版 Python 各 25 項、Ruff、ty、建置通過。四家實查為 2、2、4、1 列，本次封包 1,249 bytes。

- [x] **SPEC-2 異常用量**。拒收非數字、空值、非有限值、負數、代號不一致以及無效 usage 物件。Antigravity 全部離線時不回退到無效的 0%，保留真實的 0%。重現用例及快取降級測試通過，Python 兩版各 25 項、5 個韌體情境、Ruff、ty、建置通過。

- [x] **SPEC-1/2/6/7 Mac 輪詢與重連**。單一背景執行緒查詢用量，主迴圈維持心跳、鎖屏與事件。四家各逾時 60 秒的模擬中，每 30 秒持續送 ping，第 181 秒事件當秒推送，鎖屏第 182 秒送出，第 424 秒解鎖補送用量。收到裝置 hello 補送設定與狀態。兩個相同 VID/PID 目標不自動重置。CLI 不再輪替其他行程的紀錄檔。兩版 Python 各 23 項、韌體 5 項、Ruff、ty、建置通過，真實闔蓋未驗證。

- [x] **SPEC-1/2/7/8 靜態檢查及工具**。修正序列埠已關閉時傳遞空值、Pace 欄位不確定型別、字型邊界型別及原有 Python lint。保留測試斷言並加強 USB 緩衝型別驗證。Ruff 與 ty（Python 3.9 目標）通過，Python 3.9.6、3.15.2 各 19 項通過，5 個韌體模擬及 PlatformIO 通過。重產字型 8 個標頭逐位元組相同。

- [x] **SPEC-1/6 斷訊恢復與關屏邏輯**。先用 `sh firmware/tests/native/run.sh` 重現舊版在普通斷訊 180 秒及 USB Reset 45 秒時重啟。移除無條件逾時重啟，改為 USB 重連或 Reset 後 60 秒無有效封包才復原，並清除殘留收發狀態。5 項主機模擬通過，含 300 秒關屏、心跳喚醒、30 分鐘模擬運轉、鎖屏與夜間 95% 用量保持熄燈、NVS 寫入為零。Clang C++17 型別及警告檢查、PlatformIO 建置、兩版 Python 的 18 項既有測試通過。實際 USB 與背光仍待實機驗證。
- [x] **資料和字型**。這輪 CodexBar 實查 Claude、ChatGPT、Antigravity、Copilot 分別傳回 2、2、4、1 列，約 18.8 秒，完整封包 1,300 bytes。用現有字型與 Pillow 重新產生的七套字型檔均與版本庫相同。

- [x] **原始碼與映像複驗**。從 `git archive 4924cd4` 解出乾淨原始碼，使用已安裝的 PlatformIO 6.2.0、TFT_eSPI 2.5.43（已套用 SPI 修補）及 ArduinoJson 7.4.3 重建。Flash 607,350 bytes、靜態 RAM 22,936 bytes。esptool 驗證 ESP32-C3、DIO 40 MHz、4 MB 與映像校驗值。僅見 TFT_eSPI 的 DMA 與觸控未支援警告。Python 語法檢查、18 項單元測試、Shell 語法檢查、`git diff --check origin/main..HEAD` 均通過。
- [x] **燒錄前環境**。IOKit 辨識一個 Espressif USB 序列埠 `/dev/cu.usbmodem112401`，背景服務使用中。兩份歷史原廠備份各 4,194,304 bytes，交叉比對有 4,782 bytes 差異，皆位於 NVS（0xb000–0xdfff）。依燒錄說明，verified 為另一次備份，目前未取得當時的 cmp 紀錄，未更動任一備份。
- [x] **Flash / RAM / 分區容量**（`pio run -e sd2_c3` 實測）：
  - Flash：`495,032 / 1,310,720 bytes`（37.8%，尚餘 ~815 KB）。
  - 靜態 RAM：`21,640 / 327,680 bytes`（6.6%），加上 240×240 16-bit Sprite 115.2 KB 後仍餘 ~170 KB heap。
  - 分區表：`default.csv`（雙 1.25 MB OTA + 1.375 MB SPIFFS），原廠備份 `backup/sd2_original_4MB.bin` 與 `backup/sd2_verified_4MB.bin` 均存在且大小皆為 `4,194,304 bytes`。
- [x] **CodexBar 0.87.0 實機 JSON 結構**（四家服務實測）：
  - `claude`：提供 `pace.primary` / `pace.secondary`（`deltaPercent`、`etaSeconds`、`willLastToReset`、`stage`）及 `loginMethod: "Pro"`。
  - `codex`：提供 `pace.primary` / `pace.secondary`、`credits`、`loginMethod: "plus"`。
  - `copilot`：提供 `pace.secondary`、`usage.details`（Credits used）、`loginMethod: "Individual"`。
  - `antigravity`：**無 `pace` 欄位**；`extraRateWindows` 實際含 4 條額度（第 4 條 `Claude/GPT weekly` 目前被 `rows[:3]` 截斷）。
- [x] **A1 斷線現象與驅動根因**（`~/Library/Logs/sd2-ai-usage.log` 與 `HWCDC.cpp`）：
  - 紀錄檔（目前 1.0 MB）在 `2026-12-10 22:58/23:04` 與 `2026-12-18 18:42` 重現：重開機後序列埠 `/dev/cu.usbmodem112401` 存在但 `找到序列埠但方塊沒有回應`，手動拔插後立即恢復。
  - `HWCDC.cpp` 顯示：預設 TX ring buffer 僅 256 bytes（與 ~237 bytes 的 `replyHello()` 過近）、Bus Reset 後 `connected=false`、`HWCDC::deinit()` 會改寫 GPIO18/19 為輸出導致無法直接 `Serial.end(); Serial.begin()`。
  - `ioreg -p IOUSB` 確認方塊 USB 裝置為 Espressif `USB JTAG/serial debug unit`（`idProduct=4097` / `0x1001`）。
- [x] **E1 macOS 鎖定與螢幕狀態偵測**（macOS 27.3 / `arm64` 實測）：
  - `ioreg -n Root -d1 -a` 可直接取得 `IOConsoleLocked`（布林值，不需外部套件）。
  - `pmset -g powerstate IODisplayWrangler` 在 Apple Silicon 會失敗；改用 `pmset -g powerstate IOMobileFramebufferShim` 可正常回傳狀態（`1 USEABLE`）。
- [x] **C3 Claude Code 環境檢查**：
  - 本機已安裝 Claude Code `2.1.333`，`~/.claude/settings.json` 目前無 `hooks` 設定。
- [x] **字型編譯工具檢查**：
  - 本機 `/opt/homebrew/bin/python3` 與 `/usr/bin/python3` 皆尚未安裝 `PIL`（Pillow），且家目錄尚未下載 `NotoSansTC-Bold.otf`。

---

## 未驗證

- [ ] **實體面板**。方向、顏色、夜間熄屏及背光呼吸未驗證。USB 截圖僅反映畫面緩衝區。全新機器線上安裝工具鏈未驗證。
- [ ] **A1 雙層自動恢復**。實際 Mac 重開機、自動硬體重置、RTC 時間保留及深睡期間的面板狀態未驗證。
- [ ] **E1 鎖定螢幕及闔蓋**。背景紀錄有實際熄屏及喚醒指令，未獨立量測鎖屏至背光變化是否在 3 秒內、NVS 寫入及夜間解鎖狀態。
- [ ] **C3 Claude Code Hook 實戰觸發測試**（`PermissionRequest` / `Notification` / `Stop` / `PostToolUse` 實際 stdin payload 欄位驗證）。
- [ ] **SPEC-8.1**。測試封包可即時切換六種風格，未用 CLI 修改個人設定後再重開機驗證自選風格是否保留。

---

## 已知問題

- 首輪實機從總覽切換至圓錶時發生一次確認回覆逾時，連續 8 次重測成功。排版修正後，密集切頁截圖時又出現 3 次逾時，重送均成功。另以真實用量做 20 次四家服務、10 次單家及 4 次截圖後傳送，分別有 1、1、0 次逾時，兩次均只需補送 ping 即收到原始 ack 與 pong，無須重送資料。USB 自動恢復次數為 0。

以下為原始版本 `4924cd4` 的重現紀錄，後續修正與複測結果見上方「已驗證」。

- **USB／閒置關屏**（`SPEC-1/6`）。在主機以 C++ 模擬硬體，直接執行 `main.cpp`、`protocol.cpp`、`ui.cpp`。USB 維持連線且沒有 Bus Reset，最後一個封包後 179 秒無動作，180 秒時卻呼叫 `ESP.restart()`，早於預設 300 秒關屏。Mac 端以兩個模擬 Espressif 埠測試自動復原，兩個皆被要求重置。
- **Mac 輪詢阻塞**（`SPEC-2/6/7`）。以虛擬時鐘及四家各逾時 60 秒測試 `cmd_run`。第 150 秒最後一次心跳，第 180 秒開始輪詢，第 420 秒才送下一個完整封包。第 181 秒的鎖屏與提醒都到第 421 秒才送出。
- **倒數及自動換頁**（`SPEC-4/5`）。600 秒預估搭配每 30 秒 ping，120 秒後仍繪製「約 10 分用完」。91% → 暫離 → 91% 會再次跳頁。99.6% 尚有 1,214 秒卻顯示「額度已用盡」。裝置運行至第 25 天時，即使沒有警示停留也未按期輪播。
- **文字佈局**（`SPEC-4/8`）。用韌體字型量測 dashboard 的 Copilot「進階請求」與 88% 數字，橫向範圍重疊 11 像素。classic 雙列遇到較長的重置時間與預估文字時會直接省略預估。
- **異常資料與 Hook 合併**（`SPEC-2/7`）。隔離模擬確認 null 或非數字用量被視為 0%，服務代號不符仍採用，非空陣列型 usage 觸發 AttributeError。移除 Hook 時會連同名稱相同的其他腳本及同組命令一起移除。未讀寫實際 Claude 設定。
- 舊版紀錄檔曾累積至 1.0 MB。v2 已加入 512 KB 輪替並通過 `SPEC-2.4` 測試。
- `firmware/scripts/patch_tft_espi.py` 會在編譯時自動修補 TFT_eSPI 在 ESP32-C3 上的 SPI 暫存器位址，後續不可移除。
