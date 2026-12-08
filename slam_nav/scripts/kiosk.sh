#!/bin/bash
# 轮曲巡检屏 kiosk（7寸 HDMI 1024x600，开机自启全屏）
# 自动识别当前实际连接的 HDMI 口（HDMI-1 或 HDMI-2），不再误关物理屏
export DISPLAY="${DISPLAY:-:0}"
export XAUTHORITY="${XAUTHORITY:-/home/sleeper/.Xauthority}"
URL="${KIOSK_URL:-http://127.0.0.1:8011/host}"
sleep "${KIOSK_SLEEP:-4}"

ACTIVE_OUT=""
if grep -qs '^connected$' /sys/class/drm/card*-HDMI-A-1/status 2>/dev/null; then
  ACTIVE_OUT="HDMI-1"
elif grep -qs '^connected$' /sys/class/drm/card*-HDMI-A-2/status 2>/dev/null; then
  ACTIVE_OUT="HDMI-2"
fi

if [ -n "$ACTIVE_OUT" ]; then
  for i in 1 2 3 4 5; do
    xrandr --output "$ACTIVE_OUT" --mode 1024x600 --rotate normal --primary >/dev/null 2>&1 && break
    sleep 1
  done
  for o in HDMI-1 HDMI-2; do
    [ "$o" != "$ACTIVE_OUT" ] && xrandr --output "$o" --off >/dev/null 2>&1
  done
fi

xset s off; xset -dpms; xset s noblank
command -v unclutter >/dev/null && unclutter -idle 0.5 -root &
exec /usr/bin/chromium --kiosk --noerrdialogs --disable-infobars \
  --disable-session-crashed-bubble --no-first-run --no-default-browser-check \
  --password-store=basic --disable-features=TranslateUI,Translate \
  --check-for-update-interval=31536000 --user-data-dir=/home/sleeper/.config/chromium-kiosk \
  "$URL"
