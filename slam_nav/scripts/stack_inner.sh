#!/bin/bash
# 容器内：雷达 + cartographer + 栅格图 + rosbridge + 网页静态服务(8000)
set -m
source /opt/ros/jazzy/setup.bash
source /ws/install/setup.bash

ros2 launch ldlidar ld14p.launch.py > /tmp/li.log 2>&1 &
# 轮速计 -> /odom（默认不发 TF，等 COUNTS_PER_M 标定完再开 ODOM_TF=1）
# 标定结果由 ~/nav/calib.py write 生成到 ~/ros2_ws/odom_env.sh（容器里 = /ws/odom_env.sh）
# 没有就退回 wheel_odom.py 的默认值（COUNTS_PER_M=5000 WHEEL_BASE=0.16）
[ -f /ws/odom_env.sh ] && . /ws/odom_env.sh
ODOM_TF=${ODOM_TF:-1} python3 /ws/wheel_odom.py > /tmp/odom.log 2>&1 &
sleep 3
ros2 run cartographer_ros cartographer_node \
  -configuration_directory /carto \
  -configuration_basename ld14p_2d.lua \
  --ros-args -p publish_tracked_pose:=true > /tmp/carto.log 2>&1 &
sleep 2
# 栅格节点看护：掉了就重启（曾在 12 分钟后静默退出，导致 /map 无新图）
( while true; do
    ros2 run cartographer_ros cartographer_occupancy_grid_node \
      -resolution 0.02 -publish_period_sec 1.0 >> /tmp/grid.log 2>&1
    echo "[grid] exited rc=$? at $(date +%H:%M:%S), restart in 3s" >> /tmp/grid.log
    sleep 3
  done ) &
sleep 1
python3 -m http.server 8000 --bind 0.0.0.0 --directory /www > /tmp/http.log 2>&1 &
sleep 1
exec ros2 launch rosbridge_server rosbridge_websocket_launch.xml
