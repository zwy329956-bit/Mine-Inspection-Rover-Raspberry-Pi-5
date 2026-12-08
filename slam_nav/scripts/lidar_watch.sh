#!/usr/bin/env bash
# 雷达看门狗：解决"USB 重新枚举后容器还绑在死节点上"导致断流、cartographer 位姿乱飞的问题
#   1) /dev/ldlidar 指向的设备号和容器里 /dev/ttyUSB0 不一致 → 重启雷达栈
#   2) 雷达日志里 "time out" 快速增长（断流） → 重启雷达栈
#   3) cartographer 大量丢帧（开机 NTP 把时钟回拨，帧时间倒退） → 重启雷达栈
set -u
SVC=lidar-stack
CT=lidar_carto
log() { echo "[$(date '+%H:%M:%S')] $*"; }

docker_ok() { docker ps --format '{{.Names}}' | grep -qx "$CT"; }
cnt() { docker exec "$CT" grep -c "$1" "$2" 2>/dev/null || echo 0; }

while true; do
  sleep 10

  # 0) 服务本身没在跑（开机失败、容器名冲突之类）→ 拉起来
  if [ "$(systemctl is-active "$SVC")" != "active" ]; then
    log "服务非 active，尝试启动 $SVC"
    systemctl start "$SVC"
    sleep 30
    continue
  fi

  # 1) 设备号一致性
  host=$(stat -Lc '%t:%T' /dev/ldlidar 2>/dev/null || true)
  if [ -z "$host" ]; then
    log "/dev/ldlidar 不存在（雷达拔了？）"
    systemctl restart "$SVC"
    sleep 30
    continue
  fi
  if docker_ok; then
    inner=$(docker exec "$CT" stat -Lc '%t:%T' /dev/ttyUSB0 2>/dev/null || true)
    if [ -n "$inner" ] && [ "$host" != "$inner" ]; then
      log "设备已换：主机 $host ≠ 容器 $inner → 重启雷达栈"
      systemctl restart "$SVC"
      sleep 30
      continue
    fi
  fi

  # 2) 断流检测（10 秒内 time out 增长超过 3 条）
  a=$(cnt "time out" /tmp/li.log)
  sleep 10
  b=$(cnt "time out" /tmp/li.log)
  if [ "${b:-0}" -gt "$(( ${a:-0} + 3 ))" ]; then
    log "雷达断流：time out $a → $b → 重启雷达栈"
    systemctl restart "$SVC"
    sleep 30
    continue
  fi

  # 3) 时间倒退导致的整段丢帧
  #    开机后 systemd-timesyncd 可能把时钟往回拨几百毫秒，cartographer 会把
  #    之后所有帧都当成"比上一帧更早"而丢弃（日志刷 Ignored subdivision，
  #    现象是地图冻住、位姿不再更新）。重启一次让状态清零即可恢复。
  ign=$(cnt "Ignored subdivision" /tmp/carto.log)
  if [ "${ign:-0}" -gt 30 ]; then
    log "cartographer 丢帧 ${ign} 条（时钟回拨所致）→ 重启雷达栈"
    systemctl restart "$SVC"
    sleep 30
  fi
done
