#!/bin/bash
export DISPLAY="${DISPLAY:-:0}"
export XAUTHORITY="${XAUTHORITY:-/home/sleeper/.Xauthority}"
sleep 2
ACTIVE_OUT=""
if grep -qs '^connected$' /sys/class/drm/card*-HDMI-A-1/status 2>/dev/null; then
  ACTIVE_OUT="HDMI-1"
elif grep -qs '^connected$' /sys/class/drm/card*-HDMI-A-2/status 2>/dev/null; then
  ACTIVE_OUT="HDMI-2"
fi
if [ -n "$ACTIVE_OUT" ]; then
  xrandr --output "$ACTIVE_OUT" --mode 1024x600 --rotate normal --primary >/dev/null 2>&1 || \
    xrandr --output "$ACTIVE_OUT" --auto --rotate normal --primary >/dev/null 2>&1
  for o in HDMI-1 HDMI-2; do
    [ "$o" != "$ACTIVE_OUT" ] && xrandr --output "$o" --off >/dev/null 2>&1
  done
fi
xset s off; xset -dpms; xset s noblank
