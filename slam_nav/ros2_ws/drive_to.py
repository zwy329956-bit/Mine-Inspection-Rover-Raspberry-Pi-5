#!/usr/bin/env python3
"""按地图坐标开到目标点：先转向对准，再直线闭环推进（带心跳），最后小脉冲收尾。

用法：python3 drive_to.py <x> <y> [tol_m]
- 位姿读 /tmp/pose.log（10 Hz）
- 固件 600 ms 无 $C 就停车 → 所有驱动阶段 0.12 s 心跳重发
- 航向偏 >120° 时改为倒车过去（近距微调时避免原地掉头）
"""
import math
import subprocess
import sys
import time
import urllib.request

CMD = "http://127.0.0.1:8002/cmd"
LOG = "/tmp/pose.log"
TURN = ["python3", "/ws/turn_ctl.py"]


def cmd(l, r):
    try:
        urllib.request.urlopen(f"{CMD}?l={int(l)}&r={int(r)}", timeout=1.0).read()
    except Exception:  # noqa: BLE001
        pass


def stop():
    try:
        urllib.request.urlopen(f"{CMD}?stop=1", timeout=1.0).read()
    except Exception:  # noqa: BLE001
        pass


def pose():
    try:
        with open(LOG) as f:
            p = f.readlines()[-1].split()
        return float(p[1]), float(p[2]), float(p[3])
    except Exception:  # noqa: BLE001
        return None


def wrap(a):
    while a > math.pi:
        a -= 2 * math.pi
    while a < -math.pi:
        a += 2 * math.pi
    return a


def turn_to(yaw_target):
    subprocess.run(TURN + [f"{yaw_target:.4f}"], timeout=60)
    stop()
    time.sleep(0.3)


def main():
    tx, ty = float(sys.argv[1]), float(sys.argv[2])
    tol = float(sys.argv[3]) if len(sys.argv) > 3 else 0.03
    v = 1000
    for attempt in range(5):
        p = pose()
        if p is None:
            time.sleep(0.3)
            continue
        d = math.hypot(tx - p[0], ty - p[1])
        print(f"[{attempt}] pos=({p[0]:+.3f},{p[1]:+.3f}) yaw={math.degrees(p[2]):+.1f}deg dist={d*100:.1f}cm")
        if d < tol:
            stop()
            print("ARRIVED")
            return 0
        want = math.atan2(ty - p[1], tx - p[0])
        herr = wrap(want - p[2])
        back = abs(herr) > 2.0  # 目标在正后方：倒车更省事
        if abs(herr) > math.radians(8) and not back:
            turn_to(p[2] + herr)
            continue
        sign = -1 if back else 1
        t0 = time.time()
        last = 0.0
        while time.time() - t0 < 15.0:
            now = time.time()
            if now - last > 0.12:
                cmd(sign * v, sign * v)
                last = now
            time.sleep(0.05)
            p = pose()
            if p is None:
                continue
            d = math.hypot(tx - p[0], ty - p[1])
            if d < max(tol * 1.5, 0.04):
                break
        stop()
        time.sleep(0.7)
    p = pose()
    d = math.hypot(tx - p[0], ty - p[1]) if p else 9.9
    print(f"END pos=({p[0]:+.3f},{p[1]:+.3f}) yaw={math.degrees(p[2]):+.1f}deg dist={d*100:.1f}cm")
    return 0 if d < tol * 2 else 1


if __name__ == "__main__":
    sys.exit(main())
