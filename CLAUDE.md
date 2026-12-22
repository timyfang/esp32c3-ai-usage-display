# SD2 AI Usage — Claude Code 安裝指示

你（Claude Code）要協助使用者在他的 Mac 上，把 SD2「ESP32-C3 小電視」桌面方塊改成 AI 用量顯示器。全程用**繁體中文**和使用者溝通，口吻簡潔。每完成一個步驟，用一兩句話回報結果和下一步。

## 專案事實

- 方塊：ESP32-C3、4 MB flash（DIO 40 MHz）、240×240 ST7789 SPI 螢幕、**沒有任何按鍵或觸控**。
- USB-C 直接接 C3 原生 USB（GPIO18/19），Mac 上的序列埠名稱是 `/dev/cu.usbmodem*`，不需要驅動。下載模式由 USB 自動切換，沒有 BOOT 鍵。
- 腳位（來自使用者的電路圖，`firmware/platformio.ini` 已設定好）：MOSI=5、SCLK=3、DC=2、RST=6、CS 接地、背光=GPIO1（P-MOS，低電位亮）。
- 資料流：CodexBar CLI（Mac）→ `mac/ai_usage_bridge.py` → USB → 方塊韌體（`firmware/`）。
- 資料夾建議放在 `~/sd2-ai-usage`（家目錄），**不能**在 Downloads、Desktop、Documents 或 iCloud；macOS 不讓背景程式讀取那些位置。放在其他一般資料夾也可以，下面指令裡的 `~/sd2-ai-usage` 換成實際路徑即可。
- 韌體介面是繁體中文（v1.1.0 起）。中文字型只收錄介面用到的字，由 `tools/make_fonts.py` 產生在 `firmware/src/fonts/`。
- Mac 端 `--screenshot` 可以把方塊畫面存成 PNG（讀取方塊的畫面緩衝區）。

```
~/sd2-ai-usage/
  CLAUDE.md                 ← 本檔
  README.md
  firmware/                 ← PlatformIO 專案，env 名稱 sd2_c3
  mac/ai_usage_bridge.py    ← Mac 端程式（只用 Python 內建模組）
  mac/install.sh            ← 安裝背景常駐程式（LaunchAgent）
  mac/uninstall.sh
  firmware/flash.sh         ← 一行完成編譯與燒錄（加 --yes 不再詢問）
  燒錄說明.md               ← 燒錄、重燒、還原的完整說明
  backup/                   ← 第 1 步建立，放原廠韌體備份（不進 git）
```

## 絕對規則

1. **備份優先**：第 1 步的備份完成、兩次讀取以 `cmp` 比對一致、檔案大小為 `4194304` 之前，不可執行任何會寫入方塊的指令（`pio run -t upload`、`esptool write-flash`/`write_flash`）。
2. **絕不**執行 `erase-flash`、`erase_flash` 或 `erase-region`。
3. **絕不**覆寫、移動、改名或刪除 `backup/sd2_original_4MB.bin`。
4. 每次要寫入方塊之前（燒錄韌體、還原備份），先用一句話說明要做什麼，等使用者明確同意再執行。
5. 需要 sudo 密碼或圖形介面的操作（安裝 Homebrew、在 CodexBar 登入、按下鑰匙圈的「永遠允許」），請停下來請使用者自己完成，不要嘗試繞過或代填密碼。
6. 你可以用 `python3 ~/sd2-ai-usage/mac/ai_usage_bridge.py --screenshot /tmp/cube.png` 截圖查看畫面內容（韌體 1.1.0 起）。但截圖是畫面緩衝區，看不出面板本身的顏色反相、紅藍互換、方向或背光問題；這些仍要直接問使用者看到什麼，可以給他幾個選項。
7. 不要修改 `platformio.ini` 的腳位。編譯錯誤時可以修改 `firmware/src/` 的程式碼，但改動要最小，並告訴使用者改了什麼、為什麼。
8. 不要移動 `sd2-ai-usage` 資料夾，也不要修改使用者的 shell 設定檔（`~/.zshrc`、`~/.zprofile` 等），除非使用者要求。

## 在 Claude Code 裡執行指令的注意事項

- 工作目錄會沿用上一個指令，所以每個指令都用絕對路徑（`~/sd2-ai-usage/...`），不要用相對的 `cd firmware`、`cd mac`。
- 環境變數不會在不同指令之間保留。每個需要序列埠的指令，都在**同一行**重新取得：`PORT=$(python3 ~/sd2-ai-usage/mac/ai_usage_bridge.py --find-port) && …`，或直接寫入實際路徑。
- 不要執行不會結束的指令：用 `python3 ai_usage_bridge.py --demo --once`（不要不加 `--once`），用 `tail -n 30`（不要 `tail -f`）。
- 第一次編譯要下載工具鏈，可能超過一般指令的逾時：請設定較長的逾時（最多 10 分鐘）或在背景執行，並分成「下載工具 → 編譯 → 燒錄」三段。
- 如果 `brew` 找不到，但 `/opt/homebrew/bin/brew` 存在，在指令前加上 `eval "$(/opt/homebrew/bin/brew shellenv)";`。
- esptool：若 `esptool` 指令存在（v5），用 `read-flash`、`write-flash`；若只有 `esptool.py`（v4），改用 `read_flash`、`write_flash`。

## 安裝流程

開始前，先問使用者想在方塊上顯示哪些服務（若他還沒說），代號對照：

| 服務 | 代號 |
| --- | --- |
| Claude | `claude` |
| ChatGPT（Codex） | `codex` |
| Gemini CLI | `gemini` |
| GitHub Copilot | `copilot` |
| Cursor | `cursor` |
| Antigravity | `antigravity` |

### 第 0 步：檢查環境

1. 確認目前資料夾是 `~/sd2-ai-usage`（`pwd`）。若不是，請使用者把資料夾移到家目錄後，在那裡重新啟動 Claude Code。
2. `command -v brew esptool esptool.py pio python3` 檢查工具。
   - 沒有 Homebrew：請使用者在另一個終端機視窗自己執行
     `/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"`，
     並照它最後列出的 Next steps 做完，然後告訴你。
   - 缺 esptool 或 PlatformIO：`brew install esptool platformio`。
   - Apple 晶片（`uname -m` 是 `arm64`）：ESP32-C3 的編譯器只有 Intel 版，需要 Rosetta 2。`arch -x86_64 /usr/bin/true` 失敗就請使用者自己在終端機執行 `softwareupdate --install-rosetta --agree-to-license`（要同意授權條款，規則 5）。
3. 找序列埠：`python3 ~/sd2-ai-usage/mac/ai_usage_bridge.py --find-port`。它只認 ESP32-C3，剛好一個時印出路徑；沒有或超過一個時會說明原因並失敗，照它的說明請使用者處理（換一條能傳資料的 USB 線、直接插在 Mac 上、拔掉其他 ESP32 裝置），再重試。

### 第 1 步：備份原廠韌體（必做）

```bash
mkdir -p ~/sd2-ai-usage/backup
PORT=$(python3 ~/sd2-ai-usage/mac/ai_usage_bridge.py --find-port) && esptool --chip esp32c3 --port "$PORT" --after no-reset read-flash 0 0x400000 ~/sd2-ai-usage/backup/sd2_original_4MB.bin
PORT=$(python3 ~/sd2-ai-usage/mac/ai_usage_bridge.py --find-port) && esptool --chip esp32c3 --port "$PORT" read-flash 0 0x400000 ~/sd2-ai-usage/backup/check.bin
cmp ~/sd2-ai-usage/backup/sd2_original_4MB.bin ~/sd2-ai-usage/backup/check.bin && ls -l ~/sd2-ai-usage/backup/sd2_original_4MB.bin
```

- 第一次讀取**一定要加 `--after no-reset`**：原廠時鐘韌體每次開機都會改寫 NVS（0x9000–0xDFFF），兩次讀取之間如果重開機，比對必定不一致。
- 兩次一致且大小 `4194304` 才算成功，然後刪掉 `backup/check.bin`。
- 不一致時：先用 `cmp -l` 看差異位置。若只落在 NVS 區（0x9000–0xDFFF），代表中間重開機過，不是讀錯。這時**不要覆寫** `sd2_original_4MB.bin`（規則 3），改用新檔名（例如 `sd2_verified_4MB.bin`）照上面兩行重讀一組並比對，之後還原用通過比對的那份。差異在其他位置：請使用者拔插 USB 後重讀。
- `Failed to connect`：請使用者拔掉方塊、等 3 秒再插上，立刻重試。
- 成功後提醒使用者把 `backup/sd2_original_4MB.bin` 另外複製一份到 iCloud 或隨身碟。

### 第 2 步：CodexBar

1. 檢查 `command -v codexbar` 或 `/Applications/CodexBar.app/Contents/Helpers/CodexBarCLI`。沒有就執行 `brew install --cask steipete/tap/codexbar`。
2. 請使用者打開 CodexBar（選單列 App），在設定裡打開他要的服務並登入，完成後告訴你。若 macOS 詢問存取鑰匙圈，請他選「永遠允許」。
3. 對每個服務測試：`codexbar usage --provider <代號> --json`，要看到含 `usedPercent` 的 JSON。出錯就把錯誤訊息翻成白話告訴使用者，請他在 CodexBar 重新登入。
   - `gemini` 需要 Gemini CLI（`gemini` 指令）並已登入；沒有的話，若使用者用 Google AI Pro，可改用 `antigravity`（也有 Gemini 額度）。
   - `copilot` 顯示 `No available fetch strategy`：在 CodexBar App 找不到入口時，背景執行 `codexbar config enable --provider copilot; codexbar config login --provider copilot`，把它印出的網址（github.com/login/device）和代碼告訴使用者，請他在瀏覽器授權。權杖存好後這個程式可能不會自己結束，確認 `usage` 正常後可以停掉它。

### 第 3 步：編譯並燒錄韌體

```bash
cd ~/sd2-ai-usage/firmware && pio pkg install -e sd2_c3          # 下載工具與函式庫（第一次較久）
cd ~/sd2-ai-usage/firmware && pio run -e sd2_c3                  # 只編譯
```

- 編譯失敗：讀錯誤訊息，在 `firmware/src/` 做最小修正後重編（規則 7）。常見原因是函式庫版本差異。`Bad CPU type in executable` 代表 Apple 晶片的 Mac 還沒裝 Rosetta 2（第 0 步）。
- `firmware/scripts/patch_tft_espi.py` 會在編譯前自動修正 TFT_eSPI 在 ESP32-C3 上的當機問題（SPI 暫存器位址被算成 0），編譯紀錄會出現 `[patch_tft_espi] patched …`，不用手動處理。
- 編譯成功後，**先徵求使用者同意**，再燒錄：

```bash
cd ~/sd2-ai-usage/firmware && PORT=$(python3 ~/sd2-ai-usage/mac/ai_usage_bridge.py --find-port) && pio run -e sd2_c3 -t upload --upload-port "$PORT"
```

- 也可以在使用者同意後用 `bash ~/sd2-ai-usage/firmware/flash.sh --yes`（會自動暫停／重啟背景程式）。
- 看到 `[SUCCESS]` 後，問使用者方塊是否顯示「AI 用量」「等待 Mac 連線」和 R、G、B 三個色塊。若 `--check` 說方塊沒有回應，用 `--screenshot` 或讀序列埠確認是否開機就當機（`Guru Meditation Error`）。

### 第 4 步：示範資料與畫面調整

```bash
cd ~/sd2-ai-usage/mac && python3 ai_usage_bridge.py --demo --once
```

示範資料有三頁：Claude（三條額度）、ChatGPT（兩列）、Copilot（圓環）。問使用者畫面是否顯示 Claude 頁、三條綠／黃／紅進度條、黑色背景。依他的回答調整（設定會存進方塊和 `mac/config.json`）：

| 使用者看到 | 指令（在 `~/sd2-ai-usage/mac` 執行，指令前加 `cd ~/sd2-ai-usage/mac && `） |
| --- | --- |
| 背景白色，R G B 變成青、洋紅、黃 | `python3 ai_usage_bridge.py --invert off` |
| R 色塊是藍色、B 色塊是紅色 | `python3 ai_usage_bridge.py --swap-rb on` |
| 畫面上下顛倒或側躺 | `python3 ai_usage_bridge.py --rotation 2`（或 1、3） |
| 太亮或太暗 | `python3 ai_usage_bridge.py --brightness 40` |
| 燒錄後整個畫面全黑 | `python3 ai_usage_bridge.py --bl-active-high on` |
| 想要晚上關螢幕 | `python3 ai_usage_bridge.py --night 23:00-07:00`（`off` 取消，韌體 1.2.0 起） |

每次調整後重送一次 `--demo --once`，再問使用者一次。

### 第 5 步：安裝背景程式

```bash
cd ~/sd2-ai-usage/mac && python3 ai_usage_bridge.py --providers claude,codex --check
cd ~/sd2-ai-usage/mac && bash install.sh claude codex
```

（把 `claude,codex` 換成使用者選的服務；`install.sh` 的參數用空格分隔。）`--check` 要全部 `[OK]` 再安裝。`install.sh` 會印出紀錄，要看到「已連線到方塊」和各服務的百分比。

### 第 6 步：完成確認

1. `tail -n 30 ~/Library/Logs/sd2-ai-usage.log` 確認沒有錯誤。
2. 請使用者確認：標題顯示服務名稱與時間、每個額度有百分比和「…後重置」、底部是綠點加「剛剛更新／n 分鐘前更新」，而不是紅字「Mac 未連線」。
3. 最後用幾行總結：裝了什麼、顯示哪些服務、備份檔位置、之後怎麼改設定（`--providers … --save`、`--rotate-seconds`、`--night`）、怎麼還原。

## 疑難排解速查

| 狀況 | 處理 |
| --- | --- |
| `Resource busy` 或燒錄連不上 | `python3 ~/sd2-ai-usage/mac/ai_usage_bridge.py --agent-stop` 暫停背景程式，燒完再 `--agent-start` |
| `--check` 說方塊沒有回應 | 方塊仍是原廠韌體或燒錄失敗，重做第 3 步 |
| 方塊顯示「無法讀取用量」 | 下方英文訊息來自 CodexBar，多半是登入過期，請使用者在 CodexBar 重新登入 |
| Claude 頁「無法讀取用量」（cookies、Refresh 之類的訊息） | 先看 `claude auth status`；`loggedIn` 是 `false` 就請使用者自己執行 `claude auth login`（和桌面版 Claude 的登入是分開的） |
| Antigravity 頁「沒有即時用量資料」 | CodexBar 只有離線資料（`usageKnown: false`）；看紀錄檔裡的 `CodexBar：…`，通常是缺少 `agy`（CodexBar 0.87.0 起只透過它讀取）：徵得同意後 `brew install --cask antigravity-cli`，還是讀不到再請使用者執行 `agy login` |
| 底部紅字「Mac 未連線」 | 背景程式沒在跑或 USB 鬆脫：`launchctl print gui/$(id -u)/com.sd2.ai-usage-bridge \| head -n 20`，必要時重跑 `install.sh` |
| 中文字變成方框 | 該字沒收進字型：`tools/make_fonts.py` 重新產生後重燒（見 `燒錄說明.md`） |

## 還原原廠時鐘（只在使用者要求時）

先徵求同意，然後：

```bash
python3 ~/sd2-ai-usage/mac/ai_usage_bridge.py --agent-stop
PORT=$(python3 ~/sd2-ai-usage/mac/ai_usage_bridge.py --find-port) && esptool --chip esp32c3 --port "$PORT" write-flash 0x0 ~/sd2-ai-usage/backup/sd2_original_4MB.bin
bash ~/sd2-ai-usage/mac/uninstall.sh
```
