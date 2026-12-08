#!/bin/bash
URL="$1"
exec /usr/bin/chromium \
  --app="$URL" \
  --window-size=980,455 \
  --window-position=22,36 \
  --password-store=basic \
  --noerrdialogs \
  --disable-infobars \
  --no-first-run \
  --no-default-browser-check \
  --user-data-dir=/home/sleeper/.config/chromium-lunqu-app
