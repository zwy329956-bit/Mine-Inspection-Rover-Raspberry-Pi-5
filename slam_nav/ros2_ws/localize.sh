#!/bin/bash
# 纯定位（已验证可用版）：加载 pbstream 后续用图中轨迹，不再调 /start_trajectory
#   失败过的做法：-load_frozen_state true + /start_trajectory → 永远报
#   "Topics are already used by another trajectory."（停掉雷达也一样）
# 用法（容器内）：bash /ws/localize.sh [/maps/xxx.pbstream]
set +u
source /opt/ros/jazzy/setup.bash
source /ws/install/setup.bash
MAP=${1:-/maps/demo_map.pbstream}

# 1) 停掉旧 cartographer（用 ps+grep 拼 pid，避免 pkill -f 匹配到自己的命令行）
for p in $(ps -eo pid,args | grep "[c]artographer_node" | awk '{print $1}'); do kill "$p" 2>/dev/null; done
sleep 3

# 2) 加载地图（unfrozen）：轨迹 0 继续存在，车一出现就对着冻结的子图匹配
[ -f /ws/odom_env.sh ] && . /ws/odom_env.sh
nohup ros2 run cartographer_ros cartographer_node \
  -configuration_directory /carto -configuration_basename ld14p_2d.lua \
  -load_state_filename "$MAP" -load_frozen_state false \
  --ros-args -p publish_tracked_pose:=true > /tmp/carto_loc.log 2>&1 &
sleep 10

# 3) 雷达没数据就拉起来
if ! timeout 4 ros2 topic hz /scan 2>&1 | grep -q "average rate"; then
  nohup ros2 launch ldlidar ld14p.launch.py > /tmp/lidar.log 2>&1 &
  sleep 8
fi

# 4) 位姿记录器：2 Hz 写 /tmp/pose.log（x y yaw）
if ! ps -eo args | grep -q "[p]ose_log.py"; then
  nohup python3 /ws/pose_log.py > /tmp/pose_log.out 2>&1 &
fi

sleep 2
echo "[loc] ready, map=$MAP"
echo "[loc] last poses (x y yaw):"
tail -3 /tmp/pose.log
