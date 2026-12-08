#!/usr/bin/env bash
# 一键启动：雷达 + cartographer + 栅格图 + rosbridge(9090) + 网页(8000)
#   Pi 上跑这个，然后：
#     PC  浏览器打开  http://<pi-ip>:8000
#     Pi  跑 ./ui_map.sh 全屏打开同一个界面
set -eu
DEV=${1:-/dev/ldlidar}
[ -e "$DEV" ] || { echo "找不到 $DEV，检查雷达 USB 转接板"; exit 1; }
mkdir -p /home/sleeper/maps

TTY_OPT=""
[ -t 0 ] && TTY_OPT="-it"

IP=$(hostname -I | awk '{print $1}')
echo "雷达: $DEV   网页: http://$IP:8000   rosbridge: ws://$IP:9090"

exec sudo docker run --rm $TTY_OPT --name lidar_carto \
  --network host \
  --device="$DEV:/dev/ttyUSB0" \
  -v /home/sleeper/ros2_ws:/ws \
  -v /home/sleeper/carto:/carto \
  -v /home/sleeper/maps:/maps \
  -v /home/sleeper/www:/www:ro \
  -v /home/sleeper/stack_inner.sh:/stack.sh:ro \
  lidar:2d bash /stack.sh
