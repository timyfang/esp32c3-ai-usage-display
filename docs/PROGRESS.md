# SD2 AI Usage v2.0 開發進度紀錄

本文件記錄開發思路、驗證證據與待解項目。

---

## 階段摘要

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

- [ ] **A1 雙層自動恢復實機測試**（Mac 端 RTS 硬體重置與韌體 D+ pullup 重枚舉＋RTC 時間保留，須等確認規格後在實機驗證，包含真實 Mac 重開機）。
- [ ] **E1 實際鎖定螢幕／闔蓋睡眠測試**（尚未實測 `IOConsoleLocked` 與 `IOMobileFramebufferShim` 在鎖屏與螢幕關閉瞬間的轉換值）。
- [ ] **C3 Claude Code Hook 實戰觸發測試**（`PermissionRequest` / `Notification` / `Stop` / `PostToolUse` 實際 stdin payload 欄位驗證）。
- [ ] **v2 新字型與 5 種介面實機截圖與肉眼對比確認**。

---

## 已知問題

- `~/Library/Logs/sd2-ai-usage.log` 目前已累積至 1.0 MB 且無輪替機制（對應構想 A5，目前不在本輪推薦清單中；若使用者希望也可順手加入）。
- `firmware/scripts/patch_tft_espi.py` 會在編譯時自動修補 TFT_eSPI 在 ESP32-C3 上的 SPI 暫存器位址，後續不可移除。
