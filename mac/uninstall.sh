#!/bin/bash
# SD2 AI Usage — remove the Mac background service.
# Leaves this folder, your config.json and the cube's firmware untouched.
set -uo pipefail

LABEL="com.sd2.ai-usage-bridge"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
rm -f "$PLIST"
rm -f "$HOME/Library/Logs/sd2-ai-usage.log"
echo "背景程式已移除。"
