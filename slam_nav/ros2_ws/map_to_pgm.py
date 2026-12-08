#!/usr/bin/env python3
"""把 /map（nav_msgs/OccupancyGrid）存成 map_server 格式的 PGM + JSON。

为什么要自己写：容器镜像 lidar:2d 里没有 nav2_map_server，`ros2 run nav2_map_server map_saver_cli` 用不了。

用法（容器内）：
    python3 /ws/map_to_pgm.py /maps/map_1128          # 产出 map_1128.pgm + map_1128.json
    python3 /ws/map_to_pgm.py /maps/map_1128 20       # 等 /map 的超时秒数（默认 30）

PGM 约定（与 nav2 map_server 一致）：
    0   = 占用（障碍）
    205 = 未知
    254 = 空闲
    行序已翻转：PGM 第 0 行 = 地图最上面（y 最大）；origin 是左下角。
    OccupancyGrid.data 的索引是 row_major、row 0 在 y 最小处，所以写文件时要倒着写。
"""
import json
import math
import sys
import time

import rclpy
from nav_msgs.msg import OccupancyGrid
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy

OUT_BASE = sys.argv[1] if len(sys.argv) > 1 else "/maps/map"
TIMEOUT = float(sys.argv[2]) if len(sys.argv) > 2 else 30.0

LATCHED = QoSProfile(
    depth=1,
    reliability=ReliabilityPolicy.RELIABLE,
    durability=DurabilityPolicy.TRANSIENT_LOCAL,
    history=HistoryPolicy.KEEP_LAST,
)


class Saver(Node):
    def __init__(self):
        super().__init__("map_to_pgm")
        self.msg = None
        # /map 是 latched 发布的，用 TRANSIENT_LOCAL 才收得到最后一份
        self.sub = self.create_subscription(OccupancyGrid, "/map", self.cb, LATCHED)

    def cb(self, m):
        if m.info.width > 0 and m.info.height > 0 and len(m.data) >= m.info.width * m.info.height:
            self.msg = m


def yaw_from_quat(q):
    return math.atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z))


def write_pgm(m, path):
    w, h = m.info.width, m.info.height
    data = m.data
    out = bytearray()
    out += b"P5\n%d %d\n255\n" % (w, h)
    for row in range(h - 1, -1, -1):          # 倒序：PGM 顶上存 y 最大那一行
        base = row * w
        line = bytearray(w)
        for col in range(w):
            v = data[base + col]
            line[col] = 0 if v > 50 else (205 if v < 0 else 254)
        out += line
    with open(path, "wb") as f:
        f.write(out)


def main():
    rclpy.init()
    node = Saver()
    t0 = time.time()
    while rclpy.ok() and node.msg is None and (time.time() - t0) < TIMEOUT:
        rclpy.spin_once(node, timeout_sec=0.2)
    if node.msg is None:
        print("ERROR: %d 秒内没收到 /map（建图节点还活着吗？）" % TIMEOUT, file=sys.stderr)
        return 2

    m = node.msg
    pgm = OUT_BASE + ".pgm"
    js = OUT_BASE + ".json"
    write_pgm(m, pgm)
    meta = {
        "file": pgm.rsplit("/", 1)[-1],
        "resolution": m.info.resolution,
        "width": m.info.width,
        "height": m.info.height,
        "origin": [
            round(m.info.origin.position.x, 6),
            round(m.info.origin.position.y, 6),
            round(yaw_from_quat(m.info.origin.orientation), 6),
        ],
        "negate": 0,
        "occupied_thresh": 0.65,
        "free_thresh": 0.196,
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "frame_id": m.header.frame_id,
    }
    with open(js, "w") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

    free = sum(1 for v in m.data if v == 0)
    occ = sum(1 for v in m.data if v > 50)
    print("OK %s  %dx%d @ %.3f m  free=%d occ=%d  origin=(%.2f,%.2f,%.3f)"
          % (pgm, meta["width"], meta["height"], meta["resolution"], free, occ,
             meta["origin"][0], meta["origin"][1], meta["origin"][2]))
    rclpy.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
