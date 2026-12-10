#!/bin/bash
# SD2 AI Usage — install the Mac background service (LaunchAgent).
# Starts automatically at login and keeps the cube updated.
#
# Usage:  bash install.sh [provider ...]
#   e.g.  bash install.sh claude codex
# Providers: claude codex gemini copilot cursor antigravity
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
SCRIPT="$HERE/ai_usage_bridge.py"
LABEL="com.sd2.ai-usage-bridge"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG="$HOME/Library/Logs/sd2-ai-usage.log"
DOMAIN="gui/$(id -u)"

case "$HERE" in
  "$HOME/Downloads"*|"$HOME/Desktop"*|"$HOME/Documents"*|*"/Library/Mobile Documents"*)
    echo "請先把整個 sd2-ai-usage 資料夾移到家目錄（$HOME/sd2-ai-usage），再執行一次。"
    echo "原因：macOS 不讓背景程式讀取「下載項目／桌面／文件」或 iCloud 裡的檔案。"
    exit 1
    ;;
esac

PY="$(command -v python3 || true)"
if [ -z "$PY" ] || ! "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 7) else 1)' 2>/dev/null; then
  echo "找不到可用的 python3。請先執行：xcode-select --install ，裝好後再執行本程式。"
  exit 1
fi

if [ "$#" -gt 0 ]; then
  PROVIDERS="$(IFS=,; echo "$*")"
  "$PY" "$SCRIPT" --providers "$PROVIDERS" --save
elif [ ! -f "$HERE/config.json" ]; then
  "$PY" "$SCRIPT" --providers claude --save
fi

mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"

cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$PY</string>
    <string>-u</string>
    <string>$SCRIPT</string>
  </array>
  <key>WorkingDirectory</key>
  <string>$HERE</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
    <key>LANG</key>
    <string>en_US.UTF-8</string>
    <key>PYTHONIOENCODING</key>
    <string>utf-8</string>
  </dict>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>ThrottleInterval</key>
  <integer>10</integer>
  <key>StandardOutPath</key>
  <string>$LOG</string>
  <key>StandardErrorPath</key>
  <string>$LOG</string>
</dict>
</plist>
EOF

launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
launchctl bootstrap "$DOMAIN" "$PLIST"

echo ""
echo "已安裝背景程式（登入 Mac 時會自動啟動）。"
echo "  程式：$SCRIPT"
echo "  設定：$HERE/config.json"
echo "  紀錄：$LOG"
echo ""
echo "等待 8 秒看第一次的紀錄…"
sleep 8
tail -n 12 "$LOG" 2>/dev/null || echo "（還沒有紀錄）"
