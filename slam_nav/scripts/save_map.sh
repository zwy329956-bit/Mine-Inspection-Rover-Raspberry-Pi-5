#!/usr/bin/env bash
# 保存当前 /map 到 ~/maps/car_map.pgm + car_map.yaml
# 前提: run_slam.sh 正在跑（有 /map 话题）
set -eu
NAME=${1:-car_map}
mkdir -p /home/sleeper/maps
sudo docker run --rm --network host \
  -v /home/sleeper/maps:/maps \
  lidar:jazzy bash -lc "
    source /opt/ros/jazzy/setup.bash
    ros2 run nav2_map_server map_saver_cli -f /maps/$NAME"
echo
echo "已保存: /home/sleeper/maps/$NAME.pgm  /home/sleeper/maps/$NAME.yaml"
ls -l /home/sleeper/maps/ | tail -4
