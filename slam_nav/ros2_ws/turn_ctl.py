#!/usr/bin/env python3
"""原地转向闭环：连续模式冲刺 + 脉冲收尾。读 /tmp/pose.log（10 Hz）的 yaw。

用法：python3 turn_ctl.py <目标yaw_弧度> [最大速度]
分段：先连续发 ±v 转到距目标 lead 角（按实测转速估刹停距离），停 → 再短脉冲收到 tol 以内。
保护：1 s 内 yaw 没变化 > 0.02 rad 判定"车不动"，立即停车退出。
"""
import math
import sys
import time
import urllib.request

CMD = "http://127.0.0.1:8002/cmd"
LOG = "/tmp/pose.log"
V = 1000


def cmd(l, r):
    try:
        urllib.request.urlopen(f"{CMD}?l={l}&r={r}", timeout=1.0).read()
    except Exception as exc:  # noqa: BLE001
        print("cmd err", exc)


def stop():
    try:
        urllib.request.urlopen(f"{CMD}?stop=1", timeout=1.0).read()
    except Exception:  # noqa: BLE001
        pass


def pose():
    try:
        with open(LOG) as f:
            parts = f.readlines()[-1].split()
        return float(parts[1]), float(parts[2]), float(parts[3])
    except Exception:  # noqa: BLE001
        return None


def yaw():
    p = pose()
    return None if p is None else p[2]


def wrap(a):
    while a > math.pi:
        a -= 2 * math.pi
    while a < -math.pi:
        a += 2 * math.pi
    return a


def main():
    target = float(sys.argv[1])
    tol = math.radians(2.0)
    y0 = yaw()
    if y0 is None:
        print("no pose")
        return 1
    err = wrap(target - y0)
    print(f"from yaw={y0:+.3f} ({math.degrees(y0):+.1f}deg) target={math.degrees(target):+.1f}deg err={math.degrees(err):+.1f}deg")
    if abs(err) < tol:
        print("already there")
        return 0

    # ---- 阶段 1：连续冲，边跑边估转速
    sgn = 1 if err > 0 else -1
    v = V
    ratio_guess = 0.85  # rad/s
    lead_guess = 0.10  # 一开始保守，估出转速后用 rate*0.30
    cmd(-sgn * v, sgn * v)
    last_send = time.time()
    t0 = time.time()
    ya, ta = y0, t0
    rate = ratio_guess
    lead = lead_guess
    while time.time() - t0 < 8.0:
        time.sleep(0.05)
        now = time.time()
        if now - last_send > 0.12:  # 固件 600 ms 收不到 $C 就停车，必须心跳
            cmd(-sgn * v, sgn * v)
            last_send = now
        y = yaw()
        if y is None:
            continue
        err = wrap(target - y)
        if abs(y - ya) > 0.02:
            dt = now - ta
            if dt > 0.3:
                rate = abs(y - ya) / dt
                lead = rate * 0.30
                ya, ta = y, now
        if abs(err) < lead:
            break
        if now - ta > 1.5:
            stop()
            print(f"ABORT 车不动 yaw={y:+.3f}")
            return 2
    stop()
    time.sleep(0.7)
    y = yaw()
    print(f"phase1 done yaw={y:+.3f} ({math.degrees(y):+.1f}deg) rate={rate:.2f}rad/s lead={math.degrees(lead):.1f}deg")

    # ---- 阶段 2：脉冲收尾
    for k in range(5):
        y = yaw()
        err = wrap(target - y)
        print(f"  trim{k}: err={math.degrees(err):+.1f}deg")
        if abs(err) < tol:
            print(f"OK yaw={y:+.3f} ({math.degrees(y):+.1f}deg)")
            return 0
        s = min(max(abs(err) / max(rate, 0.3), 0.10), 0.30)
        s2 = 1 if err > 0 else -1
        t_end = time.time() + s
        while time.time() < t_end:  # 同样要心跳，否则 600 ms 就停
            cmd(-s2 * v, s2 * v)
            time.sleep(0.10)
        stop()
        time.sleep(0.8)
    y = yaw()
    print(f"GIVEUP yaw={y:+.3f} ({math.degrees(y):+.1f}deg)")
    return 1


if __name__ == "__main__":
    sys.exit(main())
