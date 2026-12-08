#!/usr/bin/env bash
# cartographer 的安全气囊：小内存树莓派上 chromium + 建图同跑时，
# 内核 OOM 会挑大个的 cartographer_node 杀（日志里是 "[ros2run]: Killed"），
# 网页就变成"点云 0 点"。这里定期确认 /scan_matched_points2 还在出数，没出就整栈重启。
LOG=/tmp/carto_watch.log
fail=0
sleep 25
while true; do
  ok=0
  if docker ps --format '{{.Names}}' 2>/dev/null | grep -qx lidar_carto; then
    # 两个都要活着：cartographer_node 出 /scan_matched_points2，occupancy_grid_node 出 /map。
    # 只查前者时，栅格节点单独死掉地图会一直「—」，而点云看着正常，最容易漏。
    # 用 --once 抓一帧即可（ros2 CLI 启动本身很重，hz 要连续跑 8 秒，会把一个核吃满）
    if timeout 16 docker exec lidar_carto bash -lc \
        'source /opt/ros/jazzy/setup.bash >/dev/null 2>&1; source /ws/install/setup.bash >/dev/null 2>&1; timeout 6 ros2 topic echo --once /scan_matched_points2 >/dev/null 2>&1 && timeout 6 ros2 topic echo --once /map >/dev/null 2>&1' \
        >/dev/null 2>&1; then
      ok=1
    fi
  fi
  if [ "$ok" = 1 ]; then
    fail=0
  else
    fail=$((fail + 1))
    echo "$(date '+%F %T') 点云或地图断流（连续 $fail 次）" >>"$LOG"
    if [ "$fail" -ge 2 ]; then
      echo "$(date '+%F %T') 重启 lidar-stack" >>"$LOG"
      /usr/bin/systemctl restart lidar-stack
      fail=0
      sleep 45
    fi
  fi
  sleep 30
done
