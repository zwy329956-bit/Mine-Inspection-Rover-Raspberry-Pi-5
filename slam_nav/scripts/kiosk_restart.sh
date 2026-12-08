#!/usr/bin/env bash
# 重新起 kiosk 守护（本脚本名不含 kiosk.sh 结尾面，避免 pkill -f 打到自己）
URL="${1:-http://localhost:8002/}"
printf '%s\n' "$URL" > "$HOME/.kiosk_url"
pkill -f '^bash /home/sleeper/kiosk\.sh$' 2>/dev/null
sleep 1
pkill -x chromium 2>/dev/null
pkill -x surf 2>/dev/null
sleep 2
setsid nohup bash /home/sleeper/kiosk.sh >>/tmp/kiosk.out 2>&1 </dev/null &
sleep 1
echo "kiosk restarted -> $URL"
