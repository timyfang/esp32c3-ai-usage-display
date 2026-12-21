#!/bin/bash
# SD2 AI Usage — 編譯並燒錄韌體到方塊（一行完成）
#
# 用法：
#   bash firmware/flash.sh                         自動找方塊的序列埠，寫入前會問你
#   bash firmware/flash.sh /dev/cu.usbmodem1101    指定序列埠
#   bash firmware/flash.sh --yes                   不再詢問，直接寫入
#
# 它會依序：檢查工具與原廠備份 → 找 ESP32-C3 序列埠 → 下載工具與函式庫 → 編譯
# → 詢問 → 暫停背景程式 → 燒錄 → 重新啟動背景程式。
# 沒有 backup/ 裡的 4 MB 原廠備份就不會燒錄；備份檔本身不會被動到。
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(dirname "$HERE")"
BRIDGE="$ROOT/mac/ai_usage_bridge.py"
LABEL="com.sd2.ai-usage-bridge"

YES=0
PORT=""
for arg in "$@"; do
  case "$arg" in
    -y|--yes) YES=1 ;;
    -h|--help) sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) PORT="$arg" ;;
  esac
done

# --- 工具檢查 ---------------------------------------------------------------
if ! command -v pio >/dev/null 2>&1; then
  if [ -x /opt/homebrew/bin/pio ]; then
    export PATH="/opt/homebrew/bin:$PATH"
  else
    echo "找不到 PlatformIO，請先安裝：brew install platformio"
    exit 1
  fi
fi

# ESP32-C3 的編譯器（GCC 8.4）只有 Intel 版，Apple 晶片的 Mac 需要 Rosetta 2。
if [ "$(uname -m)" = "arm64" ] && ! arch -x86_64 /usr/bin/true 2>/dev/null; then
  echo "這台 Mac 是 Apple 晶片，編譯器需要 Rosetta 2。請先在終端機執行："
  echo "  softwareupdate --install-rosetta --agree-to-license"
  exit 1
fi

# --- 原廠備份檢查（CLAUDE.md 規則 1：沒有完整備份就不寫入方塊） -----------
BACKUP_OK=""
for f in "$ROOT/backup/sd2_verified_4MB.bin" "$ROOT/backup/sd2_original_4MB.bin"; do
  if [ -f "$f" ] && [ "$(wc -c < "$f" | tr -d ' ')" = "4194304" ]; then
    BACKUP_OK="$f"
    break
  fi
done
if [ -z "$BACKUP_OK" ]; then
  echo "找不到原廠韌體備份（backup/sd2_original_4MB.bin，大小要是 4194304 bytes）。"
  echo "燒錄會覆蓋原廠時鐘韌體，請先照 README 第 1 步備份整片 flash，再重新執行。"
  exit 1
fi

# --- 找方塊的序列埠：只認 Espressif（ESP32-C3 原生 USB）裝置 -------------
# 依 USB 廠商／產品代碼（303A:1001）篩選，不會選到其他 USB 序列裝置。
esp_ports() {
  python3 -I -c 'import sys; sys.path.insert(0, sys.argv[1]); import ai_usage_bridge as b
print("\n".join(sorted(set(b.espressif_usb_ports()))))' "$ROOT/mac" 2>/dev/null || true
}
if [ -z "$PORT" ]; then
  FOUND="$(esp_ports)"
  COUNT="$(printf '%s' "$FOUND" | grep -c . || true)"
  if [ "$COUNT" = 1 ]; then
    PORT="$FOUND"
  elif [ "$COUNT" -gt 1 ]; then
    echo "找到 $COUNT 個 ESP32 裝置，無法判斷哪一個是方塊："
    printf '%s\n' "$FOUND" | sed 's/^/  /'
    echo "請指定序列埠，例如：bash firmware/flash.sh $(printf '%s\n' "$FOUND" | head -n 1)"
    exit 1
  else
    echo "找不到方塊（ESP32-C3）的 USB 序列埠。"
    OTHERS="$(ls /dev/cu.usbmodem* 2>/dev/null || true)"
    if [ -n "$OTHERS" ]; then
      echo "  有其他 USB 序列裝置，但不是 ESP32-C3，所以不會寫入："
      printf '%s\n' "$OTHERS" | sed 's/^/    /'
      echo "  確定是方塊的話，可以直接指定：bash firmware/flash.sh /dev/cu.usbmodemXXXX"
    fi
    echo "  - 確認 USB 線能傳資料（不是只能充電的線）"
    echo "  - 直接插在 Mac 上，不要經過 Hub，拔掉再插上"
    exit 1
  fi
fi
if [ ! -e "$PORT" ]; then
  echo "序列埠 $PORT 不存在。可用：$(ls /dev/cu.usbmodem* 2>/dev/null | tr '\n' ' ')"
  exit 1
fi
echo "▸ 方塊序列埠：$PORT"
echo "▸ 原廠備份：$BACKUP_OK"

# --- 編譯 -------------------------------------------------------------------
echo "▸ 1/4 下載工具與函式庫（第一次要幾分鐘到十幾分鐘）"
pio pkg install -e sd2_c3 -d "$HERE"

echo "▸ 2/4 編譯"
pio run -e sd2_c3 -d "$HERE"

if [ "$YES" != 1 ]; then
  read -r -p "要把韌體寫入 $PORT 嗎？方塊目前的韌體會被覆蓋 [y/N] " ans
  case "$ans" in
    y|Y|yes|YES) ;;
    *) echo "已取消，沒有寫入方塊。"; exit 0 ;;
  esac
fi

# --- 燒錄 -------------------------------------------------------------------
AGENT_WAS_RUNNING=0
if launchctl print "gui/$(id -u)/$LABEL" >/dev/null 2>&1; then
  AGENT_WAS_RUNNING=1
  echo "▸ 3/4 暫停背景程式（釋放序列埠）"
  python3 "$BRIDGE" --agent-stop
else
  echo "▸ 3/4 背景程式沒有在執行，略過"
fi

restart_agent() {
  if [ "$AGENT_WAS_RUNNING" = 1 ]; then
    echo "▸ 重新啟動背景程式"
    python3 "$BRIDGE" --agent-start || true
  fi
}
trap restart_agent EXIT

echo "▸ 4/4 燒錄到 $PORT"
pio run -e sd2_c3 -d "$HERE" -t upload --upload-port "$PORT"

echo ""
echo "完成！方塊會自動重新開機。"
echo "檢查：python3 \"$BRIDGE\" --check"
