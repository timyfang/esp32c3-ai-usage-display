# ESP32-C3 AI 用量顯示器（SD2 AI Usage）

把桌上的 SD2「ESP32-C3 小電視」方塊，改造成 AI 方案用量顯示器。Claude、ChatGPT（Codex）、Gemini、GitHub Copilot、Cursor、Antigravity 的 5 小時額度、每週額度和重置倒數，全部以繁體中文顯示，每 10 秒自動換頁。

## 第一代畫面（v1.3.0）

| 開機 | Claude | ChatGPT | Antigravity | Copilot |
| :---: | :---: | :---: | :---: | :---: |
| ![第一代開機畫面](docs/images/v1/boot.png) | ![第一代 Claude 頁，兩條額度](docs/images/v1/claude.png) | ![第一代 ChatGPT 頁，兩條額度](docs/images/v1/chatgpt.png) | ![第一代 Antigravity 頁，三條額度](docs/images/v1/antigravity.png) | ![第一代 Copilot 頁，一條額度](docs/images/v1/copilot.png) |
| 等待連線、檢查顏色 | 兩條 | 兩條 | 三條 | 一條 |

<sub>都是 2026-12-10 用 `--screenshot` 從方塊直接抓下來的實機畫面。Claude 和 Antigravity 是真實用量，ChatGPT 和 Copilot 是示範資料。</sub>

## 特色

- **繁體中文介面**：Noto Sans TC 反鋸齒粗體字，純黑背景配高亮度文字，小螢幕上也看得清楚。
- **版面自動切換**：依額度數量自動選版面，3 條用緊湊列表、2 條用寬鬆的兩列、1 條用圓環儀表。
- **一眼看懂進度**：
  - 進度條依用量變色（綠 → 黃 → 橘 → 紅）。
  - 白色刻度代表這個週期的時間已經過了多少，彩色條超過白線，就是用得比時間走得快。
  - 重置時間用倒數和當地時間兩種方式顯示，例如「2 小時 13 分後重置」「今天 11:51」「週四 18:00」。
- **安全**：方塊不連 Wi-Fi，也不存任何帳號或金鑰。登入資料都留在你的 Mac 上，經過 USB 只傳百分比和時間。
- **不用碰方塊**：方塊沒有按鍵，換頁、亮度、顏色、方向都從 Mac 設定。
- **可以截圖**：`--screenshot` 把方塊畫面存成 PNG，方便除錯或分享。
- **夜間關螢幕**：`--night 23:00-07:00` 設定每天關螢幕的時段。方塊自己計時，Mac 睡著了也會照時間關、照時間開。

## 運作方式

```
AI 服務 ──► CodexBar（Mac 選單列 App，負責登入與讀取用量）
              │  codexbar usage --json
              ▼
         mac/ai_usage_bridge.py（背景程式，每 3 分鐘讀一次，每 30 秒重送）
              │  USB（JSON，一行一則）
              ▼
         SD2 方塊（firmware/，ESP32-C3 + 240×240 ST7789）
```

## 需要準備

| 項目 | 說明 |
| --- | --- |
| SD2 ESP32-C3 方塊 | ESP32-C3、4 MB flash、240×240 ST7789、無按鍵 |
| USB-C 資料線 | 要能傳資料，只能充電的線不行 |
| Mac | macOS 14 以上（CodexBar 的要求）；Apple 晶片要另外裝 Rosetta 2 |
| AI 服務帳號 | 至少一個：Claude、ChatGPT、Gemini CLI、GitHub Copilot、Cursor、Antigravity |

整個流程大約 30 到 60 分鐘，其中第一次編譯下載工具最久。

## 安裝

### 用 Claude Code 自動安裝（推薦）

專案裡的 [`CLAUDE.md`](CLAUDE.md) 是給 [Claude Code](https://code.claude.com/docs/en/overview) 的安裝指示。它會先備份，要寫入方塊前也一定會先問你。在專案資料夾啟動 `claude`，然後貼上：

```text
請照 CLAUDE.md 幫我安裝 SD2 AI Usage。我要顯示的服務是 Claude 和 ChatGPT。每一步做完先告訴我結果，要寫入方塊之前先問我。
```

有三件事它沒辦法代勞，要你自己做：輸入 Mac 密碼、在 CodexBar 登入、看方塊畫面回答它的問題。

### 手動安裝

以下指令都在「終端機」執行。專案建議放在 `~/sd2-ai-usage`。

> 不能放在「下載項目」「桌面」「文件」或 iCloud 裡：macOS 不讓背景程式讀取那些位置。

```bash
git clone https://github.com/timyfang/esp32c3-ai-usage-display.git ~/sd2-ai-usage
cd ~/sd2-ai-usage
```

#### 第 0 步：工具

```bash
# 還沒有 Homebrew 的話，先照 https://brew.sh 安裝（要輸入 Mac 密碼），並執行它最後列出的 Next steps
brew install esptool platformio
softwareupdate --install-rosetta --agree-to-license   # 只有 Apple 晶片的 Mac 需要
```

方塊用 USB 接上 Mac，確認找得到序列埠：

```bash
ls /dev/cu.usbmodem*
```

應該印出類似 `/dev/cu.usbmodem1101` 的名稱。找不到的話，換一條資料線，直接插在 Mac 上，不要經過 Hub。

#### 第 1 步：備份原廠韌體（必做）

把整片 4 MB flash 讀兩次並比對。有這份備份，之後隨時能還原成原本的時鐘，連 Wi-Fi 設定都會回來。

```bash
mkdir -p ~/sd2-ai-usage/backup
PORT=$(ls /dev/cu.usbmodem* | head -n 1)
esptool --chip esp32c3 --port "$PORT" --after no-reset read-flash 0 0x400000 ~/sd2-ai-usage/backup/sd2_original_4MB.bin
esptool --chip esp32c3 --port "$PORT" read-flash 0 0x400000 ~/sd2-ai-usage/backup/check.bin
cmp ~/sd2-ai-usage/backup/sd2_original_4MB.bin ~/sd2-ai-usage/backup/check.bin && echo 備份正確
ls -l ~/sd2-ai-usage/backup/sd2_original_4MB.bin    # 大小要是 4194304
rm ~/sd2-ai-usage/backup/check.bin
```

- **為什麼第一次要加 `--after no-reset`**：讀完不重新開機。原廠時鐘韌體每次開機都會改寫 NVS 設定區，如果兩次讀取之間方塊重開機過，比對一定會不一致。
- **出現 `Failed to connect`**：拔掉方塊等 3 秒再插上，立刻重試。這台方塊沒有 BOOT 鍵，下載模式由 USB 自動切換。
- **另外保存一份**：把 `backup/` 複製到 iCloud 或隨身碟。這個資料夾已經列在 `.gitignore`，不會被上傳。

#### 第 2 步：CodexBar（讀取用量）

```bash
brew install --cask steipete/tap/codexbar
open -a CodexBar
```

在選單列的 CodexBar → 設定裡，打開要用的服務並登入。macOS 如果問要不要讓它存取鑰匙圈，選「永遠允許」，否則背景程式讀不到資料。然後逐一測試：

```bash
codexbar usage --provider claude --json     # 要看到含 usedPercent 的 JSON
```

| 服務 | 代號 | 備註 |
| --- | --- | --- |
| Claude | `claude` | |
| ChatGPT（Codex） | `codex` | |
| Gemini CLI | `gemini` | 要先裝 Gemini CLI，並在終端機執行 `gemini` 登入 |
| GitHub Copilot | `copilot` | 在 App 裡找不到登入入口時，用 `codexbar config login --provider copilot`，到 github.com/login/device 輸入代碼 |
| Cursor | `cursor` | |
| Antigravity | `antigravity` | 用 Google AI Pro 的話，這裡也看得到 Gemini 額度 |

#### 第 3 步：燒錄韌體

```bash
bash firmware/flash.sh
```

一行完成下載工具、編譯、燒錄，寫入前會先問你。第一次要下載約 1 GB 的工具，網路慢的話要十幾分鐘。細節、手動步驟和還原方法見 [燒錄說明.md](燒錄說明.md)。

燒完後方塊會顯示「AI 用量」「等待 Mac 連線」和 R、G、B 三個色塊。

#### 第 4 步：示範資料與畫面調整

```bash
python3 mac/ai_usage_bridge.py --demo --once
```

方塊會輪流顯示三頁示範資料：Claude（三條）、ChatGPT（兩列）、Copilot（圓環）。Claude 的第三條只是用來檢查顏色，實際用量是 CodexBar 回報幾條就顯示幾條。畫面不對的話，照下表調整。設定會同時存進方塊和 `mac/config.json`，重新開機也會保留：

| 你看到的 | 指令 |
| --- | --- |
| 背景白色，R G B 變成青、洋紅、黃 | `python3 mac/ai_usage_bridge.py --invert off` |
| R 色塊是藍色、B 色塊是紅色 | `python3 mac/ai_usage_bridge.py --swap-rb on` |
| 畫面上下顛倒或側躺 | `python3 mac/ai_usage_bridge.py --rotation 2`（或 1、3） |
| 太亮或太暗 | `python3 mac/ai_usage_bridge.py --brightness 40`（0–100） |
| 燒錄後整個畫面全黑 | `python3 mac/ai_usage_bridge.py --bl-active-high on` |

#### 第 5 步：安裝背景程式

```bash
python3 mac/ai_usage_bridge.py --providers claude,codex --check   # 每一項都要是 [OK]
bash mac/install.sh claude codex                                  # 服務代號用空格分開
```

背景程式會在你登入 Mac 時自動啟動。看到「已連線到方塊」和各服務的百分比就裝好了。

#### 第 6 步：完成確認

- [ ] 標題列有服務名稱（例如 Claude）和現在時間
- [ ] 每個額度都有百分比、進度條和「…後重置」
- [ ] 底部是綠點加「剛剛更新」或「n 分鐘前更新」，不是紅字「Mac 未連線」
- [ ] Mac 重新開機後，什麼都不用做，約 1 分鐘內方塊恢復更新

## 畫面說明

| 位置 | 意思 |
| --- | --- |
| 標題左邊的色條 | 服務的代表色（Claude 橘、ChatGPT 綠、Copilot 紫……） |
| 大數字 | 這個額度已經用掉的百分比 |
| 進度條／圓環顏色 | 綠 < 50%、黃 50–75%、橘 75–90%、紅 ≥ 90% |
| 白色刻度（圓環上是白點） | 這個額度週期已經過了多少時間；彩色超過白色，代表用得比時間快 |
| 「2 小時 13 分後重置」 | 離重置還有多久 |
| 「今天 11:51」「週四 18:00」 | 重置的當地時間 |
| 底部圓點與文字 | 綠：資料新鮮；橘：超過 15 分鐘沒更新；紅「Mac 未連線」：超過 2 分鐘沒收到 Mac 的資料 |
| 右下角 | 頁面指示，目前這一頁是該服務顏色的長條 |
| 「無法讀取用量」 | 訊息來自 CodexBar，多半是登入過期，請在 CodexBar 重新登入 |

## 常用指令

都在專案資料夾執行。背景程式在跑的時候，改設定不用重裝，它幾秒內就會套用。

```bash
python3 mac/ai_usage_bridge.py --check                              # 檢查 CodexBar 與方塊
python3 mac/ai_usage_bridge.py --providers claude,codex,copilot --save   # 改顯示的服務
python3 mac/ai_usage_bridge.py --rotate-seconds 15 --save           # 每頁停留秒數（0 = 不換頁）
python3 mac/ai_usage_bridge.py --poll-seconds 300 --save            # 多久讀一次用量（最少 60 秒）
python3 mac/ai_usage_bridge.py --night 23:00-07:00                  # 每天 23:00 關螢幕、07:00 開啟
python3 mac/ai_usage_bridge.py --night off                          # 取消夜間關螢幕
python3 mac/ai_usage_bridge.py --screenshot ~/Desktop/cube.png      # 把方塊畫面存成 PNG
python3 mac/ai_usage_bridge.py --screenshot shot.png --all-pages    # 每個服務各存一張
python3 mac/ai_usage_bridge.py --agent-stop                         # 暫停背景程式
python3 mac/ai_usage_bridge.py --agent-start                        # 重新啟動背景程式
tail -n 30 ~/Library/Logs/sd2-ai-usage.log                          # 看背景程式紀錄
```

### 夜間關螢幕

`--night 關閉時間-開啟時間` 設定每天關螢幕的時段，用 Mac 的當地時間，可以跨過午夜（例如 `23:00-07:00`），也可以是白天的時段（例如 `13:00-14:00`）。設定會存進方塊和 `mac/config.json`，`--check` 會顯示目前的時段。

- 時段內只關背光，不會關機：資料照常接收，時間一到就亮起來並顯示最新的畫面。
- 方塊用 Mac 上次送來的時間自己計時，所以 Mac 睡著或關機時也會照時間關、照時間開。
- 方塊剛通電、還沒收到 Mac 的時間之前，不知道現在幾點，會先保持亮著，連上 Mac 後才開始照時段開關。
- 需要韌體 1.2.0 以上。

## 疑難排解

先跑一次 `python3 mac/ai_usage_bridge.py --check`，它會指出問題卡在 CodexBar 還是方塊。

| 狀況 | 處理方式 |
| --- | --- |
| `ls /dev/cu.usbmodem*` 沒有東西 | 換一條能傳資料的線；直接插 Mac；拔掉再插上 |
| `Resource busy`、`Failed to connect` | `--agent-stop` 暫停背景程式；拔掉方塊等 3 秒再插上，立刻重試 |
| 編譯出現 `Bad CPU type in executable` | Apple 晶片的 Mac 要裝 Rosetta 2：`softwareupdate --install-rosetta --agree-to-license` |
| `--check` 說「找到 USB 序列埠，但方塊沒有回應」 | 方塊還是原廠韌體，或韌體開機就當機；重做第 3 步（見 [燒錄說明.md](燒錄說明.md#疑難排解)） |
| `--check` 的某個服務是 `[X]` | 到 CodexBar 確認那個服務已登入；用 `codexbar usage --provider <代號> --json` 直接測試 |
| 方塊顯示「無法讀取用量」 | 照下方的訊息處理，多半是 CodexBar 登入過期 |
| Claude 頁顯示「無法讀取用量」 | 先執行 `claude auth status`；`loggedIn` 是 `false` 就執行 `claude auth login` 重新登入。終端機版和桌面版 Claude 的登入是分開的 |
| Antigravity 頁顯示「沒有即時用量資料」 | CodexBar 只讀得到離線資料，沒有真正的用量；原因寫在紀錄檔裡，通常是缺少 `agy` 指令（CodexBar 0.87.0 起只透過它讀取）：`brew install --cask antigravity-cli`，還是讀不到再執行 `agy login` |
| 底部紅字「Mac 未連線」 | Mac 睡眠中、USB 鬆脫，或背景程式停了：`--agent-start`，或看紀錄檔 |
| 中文字變成方框 | 那個字沒收進字型，見 [燒錄說明.md](燒錄說明.md#改了文字之後) |

紀錄檔在 `~/Library/Logs/sd2-ai-usage.log`，設定檔在 `mac/config.json`。

## 還原原廠時鐘

```bash
python3 mac/ai_usage_bridge.py --agent-stop
PORT=$(ls /dev/cu.usbmodem* | head -n 1); esptool --chip esp32c3 --port "$PORT" write-flash 0x0 backup/sd2_original_4MB.bin
bash mac/uninstall.sh
```

詳見 [燒錄說明.md](燒錄說明.md#還原原廠時鐘)。

## 專案結構

| 路徑 | 用途 |
| --- | --- |
| `firmware/` | 方塊韌體（PlatformIO，環境 `sd2_c3`） |
| `firmware/src/ui.cpp` | 畫面（所有方塊上的文字都在這裡） |
| `firmware/src/fonts/` | 產生好的中文字型（Noto Sans TC 子集，OFL 授權） |
| `firmware/scripts/patch_tft_espi.py` | 編譯前自動修正 TFT_eSPI 在 ESP32-C3 上的當機問題 |
| `firmware/flash.sh` | 一行完成編譯與燒錄 |
| `mac/ai_usage_bridge.py` | Mac 端程式：讀 CodexBar、透過 USB 傳給方塊、截圖（只用 Python 內建模組） |
| `mac/install.sh`、`mac/uninstall.sh` | 安裝／移除背景程式（LaunchAgent） |
| `tools/make_fonts.py` | 從 Noto Sans TC 產生韌體字型 |
| `燒錄說明.md` | 燒錄、重燒、還原的完整說明 |
| `CLAUDE.md` | 給 Claude Code 的安裝指示 |

### 通訊協定

Mac 和方塊之間每行傳一個 JSON 物件，115200 baud，走 USB CDC：

```json
{"type":"usage","now":1765180000,"tz":480,"rotate":10,
 "providers":[{"name":"Claude","updated":1765179900,"error":"",
   "rows":[{"label":"5 小時額度","pct":37.5,"reset":1765190000,"win":300}]}]}
```

另外還有 `hello`（握手）、`config`（顯示設定）、`snap`（截圖）三種訊息，詳見 `firmware/src/protocol.h`。

### 腳位（取自 C3 電路圖）

| 訊號 | GPIO |
| --- | --- |
| LCD SDA（MOSI） | 5 |
| LCD SCL（SCLK） | 3 |
| LCD DC | 2 |
| LCD RESET | 6 |
| LCD CS | 板上接地 |
| 背光（AO3401 P-MOS，低電位亮） | 1 |
| USB D− / D+ | 18 / 19（C3 原生 USB） |

## 授權與致謝

- 程式碼：[MIT](LICENSE)
- 中文字型：由 [Noto Sans TC](https://github.com/notofonts/noto-cjk) 產生的子集，[SIL Open Font License 1.1](firmware/src/fonts/OFL.txt)
- 用量資料來自 [CodexBar](https://github.com/steipete/CodexBar)
- 「Mac 讀用量、USB 傳給 ESP32」的架構參考 [esp32-ai-monitor](https://github.com/tobymarks/esp32-ai-monitor)（MIT）
- 顯示驅動：[TFT_eSPI](https://github.com/Bodmer/TFT_eSPI)，JSON：[ArduinoJson](https://arduinojson.org)
