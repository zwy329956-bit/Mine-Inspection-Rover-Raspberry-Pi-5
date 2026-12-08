#!/usr/bin/env bash
# 雷达 + slam_toolbox 在线建图 + rosbridge(网页可视化)。
# 用法: ./run_slam.sh [设备]      默认 /dev/ttyACM0
# 停: Ctrl+C 关掉整个容器；地图用 ./save_map.sh 存
set -eu
DEV=${1:-/dev/ttyACM0}
[ -e "$DEV" ] || { echo "找不到 $DEV"; exit 1; }
mkdir -p /home/sleeper/maps

echo "启动: 雷达(/scan) + odom->base_link(静态, 手推建图) + slam_toolbox + rosbridge(ws://<pi>:9090)"
exec sudo docker run --rm -it --name lidar_slam \
  --network host \
  --device="$DEV:/dev/ttyUSB0" \
  -v /home/sleeper/ros2_ws:/ws \
  -v /home/sleeper/maps:/maps \
  lidar:jazzy bash -lc '
    set -m
    source /opt/ros/jazzy/setup.bash
    source /ws/install/setup.bash
    ros2 launch ldlidar ld14p.launch.py &
    ros2 run tf2_ros static_transform_publisher \
      --x 0 --y 0 --z 0 --roll 0 --pitch 0 --yaw 0 \
      --frame-id odom --child-frame-id base_link &
    sleep 3
    ros2 launch slam_toolbox online_async_launch.py use_sim_time:=false &
    sleep 2
    exec ros2 launch rosbridge_server rosbridge_websocket_launch.xml'
