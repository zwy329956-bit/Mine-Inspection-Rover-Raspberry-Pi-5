#!/usr/bin/env python3
"""建图监视器：每 5 s 打印一行地图/位姿/里程，写到 /tmp/mapwatch.log。

容器内跑（后台）：
    nohup python3 /ws/mapwatch.py > /tmp/mapwatch.out 2>&1 &

看：
    tail -5 /tmp/mapwatch.log 容器名/进容器
"""
import math
import time

import rclpy
from nav_msgs.msg import OccupancyGrid, Odometry
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy
from geometry_msgs.msg import PoseStamped

LATCHED = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                     durability=DurabilityPolicy.TRANSIENT_LOCAL,
                     history=HistoryPolicy.KEEP_LAST)
LOG = "/tmp/mapwatch.log"


class Watch(Node):
    def __init__(self):
        super().__init__("mapwatch")
        self.map = None
        self.odom = None
        self.pose = None
        self.create_subscription(OccupancyGrid, "/map", self.cb_map, LATCHED)
        self.create_subscription(Odometry, "/odom", self.cb_odom, 10)
        for t in ("/tracked_pose", "/cartographer/tracked_pose"):
            self.create_subscription(PoseStamped, t, self.cb_pose, 10)

    def cb_map(self, m):
        self.map = m

    def cb_odom(self, o):
        self.odom = o

    def cb_pose(self, p):
        self.pose = p


def yaw(q):
    return math.degrees(math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z)))


def main():
    rclpy.init()
    n = Watch()
    f = open(LOG, "a", buffering=1)
    t0 = time.time()
    while rclpy.ok():
        rclpy.spin_once(n, timeout_sec=1.0)
        if time.time() - t0 < 5:
            continue
        t0 = time.time()
        parts = [time.strftime("%H:%M:%S")]
        if n.map is not None:
            i = n.map.info
            free = sum(1 for v in n.map.data if v == 0)
            occ = sum(1 for v in n.map.data if v > 50)
            parts.append("map %dx%d %.1fx%.1fm origin(%.2f,%.2f) free=%d occ=%d"
                         % (i.width, i.height, i.width * i.resolution, i.height * i.resolution,
                            i.origin.position.x, i.origin.position.y, free, occ))
        else:
            parts.append("map none")
        if n.odom is not None:
            p = n.odom.pose.pose
            parts.append("odom(%.2f,%.2f,%.0f°)" % (p.position.x, p.position.y, yaw(p.orientation)))
        if n.pose is not None:
            p = n.pose.pose
            parts.append("tracked(%.2f,%.2f,%.0f°)" % (p.position.x, p.position.y, yaw(p.orientation)))
        line = " | ".join(parts)
        print(line)
        f.write(line + "\n")


if __name__ == "__main__":
    main()
