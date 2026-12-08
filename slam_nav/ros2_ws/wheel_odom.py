# -*- coding: utf-8 -*-
"""轮速计 -> /odom（为 cartographer 提供里程计，治漂移）

数据来源：树莓派上的 sensor_reader.py 已经把 STM32 的编码器计数解析进 HTTP 状态，
这里 20 Hz 轮询 http://127.0.0.1:8002/data（容器是 --network host，localhost 可直连）。

  VL / VR  = 最近 10 ms 的计数差（counts / 10 ms），固件 10 Hz 才发一帧
  counts/s = VL * 100
  轮速 m/s = counts/s / COUNTS_PER_M

★ 必须按 ts 去重（2026-11-28 修）：
  遥测 10 Hz，本节点 20 Hz，同一个 vl/vr 会被两次循环读到。
  旧代码每个 50 ms 都积分一次，等于把同一帧积了两遍 —— 里程约 2 倍虚高。
  现在只在 /data 的 ts 变化时积分，dt 用两帧 ts 之差。

标定（P0，见《里程计标定操作卡.md》）：
  python3 ~/nav/calib.py push --m 5.0 --trials 3     # counts/米
  python3 ~/nav/calib.py write --cpm <值> --track <轮距>   # 写 ~/nav/config.json
  COUNTS_PER_M=<值> WHEEL_BASE=<轮距> python3 wheel_odom.py

用法：
  python3 wheel_odom.py                 # 只发 /odom + 打印标定信息，不碰 TF（安全默认）
  ODOM_TF=1 python3 wheel_odom.py       # 同时发 TF odom->base_link（改用里程计时才开）
参数走环境变量：COUNTS_PER_M(默认 5000) WHEEL_BASE(默认 0.16) SIGN_L(1) SIGN_R(1)
"""
import json
import math
import os
import threading
import time
import urllib.request

import rclpy
from rclpy.node import Node
from nav_msgs.msg import Odometry
from geometry_msgs.msg import TransformStamped
from tf2_ros import TransformBroadcaster

SRC = os.environ.get("SENSOR_URL", "http://127.0.0.1:8002/data")
CPM = float(os.environ.get("COUNTS_PER_M", "5000"))       # 每米计数
WBASE = float(os.environ.get("WHEEL_BASE", "0.16"))       # 轮距（米）
SIGN_L = float(os.environ.get("SIGN_L", "1"))
SIGN_R = float(os.environ.get("SIGN_R", "1"))
USE_TF = os.environ.get("ODOM_TF", "0") == "1"
RATE = 20.0
MAX_DT = 0.30          # 单次积分上限（丢帧时别一次跳很远）
STALE_S = 0.50         # 超过这么久没有新帧：twist 归零


class WheelOdom(Node):
    def __init__(self):
        super().__init__("wheel_odom")
        self.pub = self.create_publisher(Odometry, "/odom", 20)
        self.tfb = TransformBroadcaster(self)
        self.x = 0.0
        self.y = 0.0
        self.th = 0.0
        self.dist = 0.0        # 走过的总路程（m），打印标定用
        self.v = 0.0           # 最近一帧算出的线速度 m/s
        self.w = 0.0
        self.vl = 0
        self.vr = 0
        self.cnt_l = 0.0
        self.cnt_r = 0.0
        self.ts = 0.0          # /data 里最新一帧的时间戳
        self.ts_done = 0.0     # 已经积分到的帧时间戳
        self.frames = 0
        self.t_print = 0.0
        self.lock = threading.Lock()
        threading.Thread(target=self.poll, daemon=True).start()

    def poll(self):
        while True:
            try:
                with urllib.request.urlopen(SRC, timeout=0.25) as fh:
                    d = json.loads(fh.read().decode("utf-8", "replace"))
                ts = d.get("ts")
                vl = d.get("vl")
                vr = d.get("vr")
                if ts is not None and vl is not None and vr is not None:
                    with self.lock:
                        if float(ts) > self.ts:
                            self.ts = float(ts)
                            self.vl = int(vl)
                            self.vr = int(vr)
                            self.frames += 1
            except Exception:
                pass
            time.sleep(0.05)

    def step(self):
        now = time.time()
        with self.lock:
            vl, vr, ts = self.vl, self.vr, self.ts
        # 只有出现新帧才积分：10 Hz 遥测 / 20 Hz 循环，不去重就积两遍
        # vl/vr 单位 = counts/秒（固件 VL = 10ms 计数差 × 100），所以是 vl*dts，不能再 ×100
        if ts > self.ts_done:
            dts = ts - self.ts_done if self.ts_done > 0 else 0.1
            self.ts_done = ts
            if dts > MAX_DT:
                dts = MAX_DT
            dl = (vl * dts * SIGN_L) / CPM      # 左轮位移 m
            dr = (vr * dts * SIGN_R) / CPM      # 右轮位移 m
            self.cnt_l += vl * dts * SIGN_L
            self.cnt_r += vr * dts * SIGN_R
            ds = 0.5 * (dl + dr)
            dth = (dr - dl) / WBASE if WBASE > 0 else 0.0
            self.th += dth
            self.x += ds * math.cos(self.th - 0.5 * dth)
            self.y += ds * math.sin(self.th - 0.5 * dth)
            self.dist += abs(ds)
            if dts > 1e-6:
                self.v = ds / dts
                self.w = dth / dts
        if now - self.ts_done > STALE_S:
            self.v = 0.0
            self.w = 0.0

        msg = Odometry()
        msg.header.stamp = self.get_clock().now().to_msg()
        msg.header.frame_id = "odom"
        msg.child_frame_id = "base_link"
        msg.pose.pose.position.x = self.x
        msg.pose.pose.position.y = self.y
        msg.pose.pose.orientation.z = math.sin(self.th / 2.0)
        msg.pose.pose.orientation.w = math.cos(self.th / 2.0)
        msg.twist.twist.linear.x = self.v
        msg.twist.twist.angular.z = self.w
        msg.pose.covariance[0] = 0.02
        msg.pose.covariance[7] = 0.02
        msg.pose.covariance[35] = 0.05
        self.pub.publish(msg)

        if USE_TF:
            t = TransformStamped()
            t.header.stamp = msg.header.stamp
            t.header.frame_id = "odom"
            t.child_frame_id = "base_link"
            t.transform.translation.x = self.x
            t.transform.translation.y = self.y
            t.transform.rotation.z = msg.pose.pose.orientation.z
            t.transform.rotation.w = msg.pose.pose.orientation.w
            self.tfb.sendTransform(t)

        if now - self.t_print > 2.0:
            self.t_print = now
            print("odom: x=%.3f y=%.3f th=%.1f°  Lcnt=%.0f Rcnt=%.0f  "
                  "路程=%.2fm  cnt/m=%.0f  frames=%d"
                  % (self.x, self.y, math.degrees(self.th), self.cnt_l, self.cnt_r,
                     self.dist,
                     (self.cnt_l / self.dist) if self.dist > 0.05 else 0.0,
                     self.frames), flush=True)


def main():
    rclpy.init()
    n = WheelOdom()
    dt = 1.0 / RATE
    try:
        while rclpy.ok():
            t0 = time.time()
            n.step()
            rclpy.spin_once(n, timeout_sec=0.0)
            rest = dt - (time.time() - t0)
            if rest > 0:
                time.sleep(rest)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            n.destroy_node()
        except Exception:
            pass
        try:
            rclpy.shutdown()
        except Exception:
            pass        # timeout/SIGTERM 时 context 已被关掉，别再抛


if __name__ == "__main__":
    main()
