#!/bin/sh
# 屏幕比 Pi 晚上电时，HDMI 的 EDID/ELD 可能读成空 → 强制定期重读，再重启 wireplumber
for i in 1 2 3 4 5 6; do
  for c in /sys/class/drm/card*-HDMI-A-*/status; do
    [ -e "$c" ] || continue
    [ "$(cat "$c")" = "connected" ] || continue
    echo detect > "$c" 2>/dev/null
  done
  sleep 1
  if grep -qs "sad_count.*[1-9]" /proc/asound/card*/eld#*; then
    break
  fi
  sleep 2
done
su - sleeper -c "XDG_RUNTIME_DIR=/run/user/1000 systemctl --user restart wireplumber" >/dev/null 2>&1
