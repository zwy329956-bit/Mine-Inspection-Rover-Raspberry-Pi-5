#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""里程计标定（P0）：把 STM32 的编码器速率积分成"累计计数"，量出 counts/米 与有效轮距。

在树莓派上跑，不需要 ROS，也不动固件。

为什么要自己积分，不直接看 /odom：
  固件遥测 10 Hz，`VL = Encoder_Left_Speed()*100`，而 `Encoder_Left_Speed()` 是最近
  ENC_PERIOD_MS(10 ms) 的计数差 → **VL/VR 的单位就是 counts/秒**。
  所以本工具按 /data 的 ts 去重后再 `cnt += vl * dts` 积分，得到累计计数。
  （11-28 实测订正：早先按 "10ms 计数差" 理解成 vl*100 积分，结果虚高 100 倍；
   2 s @800 counts/s 实测 dl=152075，正确值应为 ≈1600。）

用法（ssh sleeper@192.168.43.25）：
  python3 ~/nav/calib.py check                  # 看 STM32 有没有在发数据，帧率对不对
  python3 ~/nav/calib.py push --m 5.0           # 手推 5 米直行，打印 counts/米
  python3 ~/nav/calib.py push --m 5.0 --trials 3   # 做三遍（推荐）
  python3 ~/nav/calib.py spin --deg 360         # 原地手转一圈，反推有效轮距
  python3 ~/nav/calib.py write --cpm 5130 --track 0.158   # 写 ~/nav/config.json
  python3 ~/nav/calib.py status                 # 看已记录的结果

注意：
  * 推车时固件不要收到 $C（600 ms 收不到就自动停，轮子自由），否则会顶着你推。
  * 手推要匀速（0.3~0.5 m/s），别猛推、别打滑。
"""
import argparse
import json
import math
import os
import statistics
import sys
import threading
import time
import urllib.request

DATA_URL = os.environ.get("SENSOR_URL", "http://127.0.0.1:8002/data")
# 固件速度上限 4300 counts/s，超过这个数基本就是解析毛刺（上电瞬间见过 -1908）
GLITCH_CPS = 6000.0
NAV_DIR = os.path.expanduser("~/nav")
CONFIG = os.path.join(NAV_DIR, "config.json")
LOG = os.path.join(NAV_DIR, "calib_log.json")
# 容器里 ~/ros2_ws 固定挂成 /ws，stack_inner.sh 会 source 这个文件
ENV_OUT = os.path.expanduser("~/ros2_ws/odom_env.sh")

# config.json 的默认值（标定只覆盖 counts_per_m / wheel_base / sign_*）
DEFAULTS = {
    "counts_per_m": None,
    "wheel_base": None,
    "sign_l": 1,
    "sign_r": 1,
    "v_cruise": 1000,
    "v_turn": 800,
    "v_min": 700,
    "v_max": 4300,
    "lookahead_a": 0.25,
    "lookahead_b": 0.40,
    "goal_xy": 0.12,
    "goal_yaw_deg": 15,
    "inflation_m": 0.18,
    "rad_min": 0.22,
    "rad_slow": 0.35,
    "pose_timeout_s": 0.5,
    "cmd_hz": 7,
    "stuck_s": 10,
    "jump_m": 0.3,
}


def read_data(url, timeout=0.3):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as fh:
            return json.loads(fh.read().decode("utf-8", "replace"))
    except Exception:
        return None


class Sampler(threading.Thread):
    """20 Hz 轮询 /data，按 ts 去重，把 counts/s 积分成累计计数。"""

    def __init__(self, url=DATA_URL):
        super().__init__(daemon=True)
        self.url = url
        self.lock = threading.Lock()
        self.running = True
        self.cnt_l = 0.0
        self.cnt_r = 0.0
        self.frames = 0
        self.bad = 0            # 毛刺帧（|vl| 或 |vr| > GLITCH_CPS），不参与积分
        self.polls = 0
        self.dups = 0
        self.gap_max = 0.0
        self.t_first = None     # 第一个被积分的帧
        self.t_last = None      # 最近一个被积分的帧
        self.ts_last = None
        self.ok = False
        self.age_ms = None
        self.vl = None
        self.vr = None
        self.raw = None

    def run(self):
        while self.running:
            d = read_data(self.url)
            self.polls += 1
            if d:
                self.ok = bool(d.get("ok"))
                self.age_ms = d.get("age_ms")
                self.raw = d.get("raw")
                self.vl = d.get("vl")
                self.vr = d.get("vr")
                ts = d.get("ts")
                if ts is not None and self.vl is not None and self.vr is not None:
                    ts = float(ts)
                    with self.lock:
                        if self.ts_last is None:
                            self.ts_last = ts
                            self.t_first = ts
                        elif ts > self.ts_last:
                            dts = ts - self.ts_last
                            if dts > 0.5:          # 丢帧保护
                                dts = 0.5
                            self.ts_last = ts
                            self.t_last = ts
                            if dts > self.gap_max:
                                self.gap_max = dts
                            if abs(self.vl) > GLITCH_CPS or abs(self.vr) > GLITCH_CPS:
                                # 毛刺帧：不积分（VL/VR 单位就是 counts/s）
                                self.bad += 1
                            else:
                                self.cnt_l += self.vl * dts
                                self.cnt_r += self.vr * dts
                            self.frames += 1
                        else:
                            self.dups += 1
            time.sleep(0.05)

    def snap(self):
        with self.lock:
            span = (self.t_last - self.t_first) if (self.t_first and self.t_last) else 0.0
            return {
                "cnt_l": self.cnt_l,
                "cnt_r": self.cnt_r,
                "t": time.time(),
                "frames": self.frames,
                "span": span,
                "bad": self.bad,
            }


def need_data(s, secs=1.0):
    """等数据；返回是否拿到帧。拿不到就给诊断。"""
    t0 = time.time()
    while time.time() - t0 < secs:
        if s.frames > 0:
            return True
        time.sleep(0.05)
    print("")
    print("⚠ 没收到编码器数据（/data 里 vl/vr 为 null 或 ts 不动）")
    print("   age_ms = %s   ok = %s   raw = %r" % (s.age_ms, s.ok, s.raw))
    print("   逐项查：")
    print("   1) STM32 上电了吗？上电会先跑 1.2 s 前进自检（RD_BOOT_TEST），车前留 30 cm")
    print("   2) 串口线：STM32 USART1 TX -> Pi GPIO15(RX)，共地；/dev/ttyAMA0 存在吗")
    print("   3) sensor_reader 在跑吗： curl -s localhost:8002/data | head -c 200")
    print("   4) 波特率 115200： sudo stty -F /dev/ttyAMA0 115200 raw -echo")
    return False


def cmd_check(args):
    s = Sampler(args.url)
    s.start()
    print("采样 %.1f s（%s）…" % (args.sec, args.url))
    time.sleep(args.sec)
    s.running = False
    time.sleep(0.1)
    fps = s.frames / args.sec
    print("")
    print("轮询 %d 次，有效帧 %d 个（去重后），重复帧 %d" % (s.polls, s.frames, s.dups))
    print("帧率 %.1f Hz（期望 ≈10），最大帧间隔 %.3f s，积分时长 %.2f s / 墙钟 %.1f s"
          % (fps, s.gap_max, (s.t_last - s.t_first) if (s.t_first and s.t_last) else 0.0, args.sec))
    print("ok=%s  age_ms=%s  vl=%s  vr=%s" % (s.ok, s.age_ms, s.vl, s.vr))
    print("raw=%r" % (s.raw,))
    if s.frames < args.sec * 5:
        print("")
        print("⚠ 帧率偏低或不来帧，先解决数据链路再标定")
        return 1
    print("")
    print("✓ 数据链路正常")
    return 0


def _push_once(s, idx, total, dist):
    print("")
    print("[%d/%d] 把车摆到起点：车头/两轮对准卷尺 0 刻度，轮子落地、车摆正" % (idx, total))
    input("      按回车开始记录 …")
    a = s.snap()
    print("      已记录起点，匀速直推到 %.2f m 处停住（0.3~0.5 m/s，别打滑）" % dist)
    input("      推到标记处停稳后按回车 …")
    b = s.snap()
    dl = b["cnt_l"] - a["cnt_l"]
    dr = b["cnt_r"] - a["cnt_r"]
    dur = b["t"] - a["t"]
    frames = b["frames"] - a["frames"]
    span = b["span"] - a["span"]        # 真正被积分的时间（帧到帧）
    mean = 0.5 * (dl + dr)
    if abs(mean) < 200 or frames < 5:
        print("      ✗ 这段几乎没动（ΔL=%.0f ΔR=%.0f，%d 帧），重来" % (dl, dr, frames))
        return None
    cpm = mean / dist
    ratio = (dr / dl) if abs(dl) > 1 else 0.0
    print("      ΔL=%+.0f  ΔR=%+.0f  counts  (记时 %.1f s / 积分 %.1f s, %d 帧, 平均 %.2f m/s)"
          % (dl, dr, dur, span, frames, dist / span if span > 0 else 0))
    print("      counts/米：左 %.0f  右 %.0f  平均 %.0f" % (dl / dist, dr / dist, cpm))
    print("      左右比 %.4f  %s" % (ratio, "" if 0.97 <= ratio <= 1.03 else "⚠ 偏差大：车没摆正/轮子打滑/一侧编码器有问题"))
    return {"dist": dist, "dl": dl, "dr": dr, "cpm": cpm, "ratio": ratio,
            "seconds": dur, "span": span, "frames": frames, "t": time.strftime("%Y-%m-%d %H:%M:%S")}


def cmd_push(args):
    s = Sampler(args.url)
    s.start()
    time.sleep(0.5)
    if not need_data(s):
        return 1
    s.cnt_l = 0.0
    s.cnt_r = 0.0
    trials = []
    for i in range(1, args.trials + 1):
        r = _push_once(s, i, args.trials, args.m)
        if r:
            trials.append(r)
    s.running = False
    if not trials:
        print("")
        print("✗ 没有有效的一次，重来")
        return 1
    cpms = [t["cpm"] for t in trials]
    med = statistics.median(cpms)
    print("")
    print("==== 结果 ====")
    print("counts/米：%s" % ", ".join("%.0f" % c for c in cpms))
    print("中位数   ：%.0f counts/米" % med)
    if len(cpms) > 1:
        spread = (max(cpms) - min(cpms)) / med
        print("极差     ：%.2f%%  %s" % (spread * 100, "✓" if spread < 0.015 else "⚠ 超过 1.5%，多练两遍手推或延长距离"))
    signs = [("L+" if dl > 0 else "L-") + ("R+" if dr > 0 else "R-") for dl, dr in
             [(t["dl"], t["dr"]) for t in trials]]
    print("方向符号 ：%s  %s" % (", ".join(signs),
                              "✓ 前进时两轮计数都为正" if all(x == "L+R+" for x in signs)
                              else "⚠ 前进时出现负计数，写 config 时要把对应 sign 改成 -1"))
    log_append({"kind": "push", "m": args.m, "trials": trials, "median_cpm": med})
    print("")
    print("下一步：量轮距（两轮触地中心距，米），然后")
    print("  python3 ~/nav/calib.py write --cpm %.0f --track <轮距>" % med)
    return 0


def cmd_spin(args):
    cfg = load_config()
    cpm = args.cpm or (cfg.get("counts_per_m") or 0)
    if not cpm:
        print("✗ 还没有 counts_per_m：先做 push，或 --cpm 指定")
        return 1
    s = Sampler(args.url)
    s.start()
    time.sleep(0.5)
    if not need_data(s):
        return 1
    s.cnt_l = s.cnt_r = 0.0
    print("")
    print("原地手转 %.0f°：站车正前方，把车绕两轮中点匀速转（别平移、别打滑）" % args.deg)
    print("地面上用胶带摆好角度标记，转不准没关系，±5° 只影响 ~1.5%%")
    input("      按回车开始 …")
    a = s.snap()
    input("      转到位停稳后按回车 …")
    b = s.snap()
    s.running = False
    dl = (b["cnt_l"] - a["cnt_l"]) / cpm
    dr = (b["cnt_r"] - a["cnt_r"]) / cpm
    theta = math.radians(args.deg)
    b_eff = (dr - dl) / theta
    print("      左轮走 %.3f m，右轮走 %.3f m" % (dl, dr))
    print("      有效轮距 b = (dr - dl) / θ = %.4f m" % b_eff)
    if args.track:
        print("      卷尺量的是 %.4f m，差 %.1f%%（>3%% 说明打滑或转的时候有平移）"
              % (args.track, abs(b_eff - args.track) / args.track * 100))
    log_append({"kind": "spin", "deg": args.deg, "dl_m": dl, "dr_m": dr, "b_eff": b_eff})
    return 0


def load_config(path=None):
    try:
        with open(path or CONFIG, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}


def save_config(cfg, path=None):
    path = path or CONFIG
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def write_env(cfg, path):
    """给容器里的 /ws 生成环境变量文件，stack_inner.sh 会 source 它"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("# 由 calib.py write 生成，别手改\n")
        fh.write("export COUNTS_PER_M=%s\n" % cfg["counts_per_m"])
        fh.write("export WHEEL_BASE=%s\n" % cfg["wheel_base"])
        fh.write("export SIGN_L=%s\n" % cfg.get("sign_l", 1))
        fh.write("export SIGN_R=%s\n" % cfg.get("sign_r", 1))


def cmd_write(args):
    path = args.config or CONFIG
    cfg = dict(DEFAULTS)
    cfg.update(load_config(path))          # 保留已有的其它字段
    if args.cpm:
        cfg["counts_per_m"] = round(args.cpm, 1)
    if args.track:
        cfg["wheel_base"] = round(args.track, 4)
    if args.sign_l is not None:
        cfg["sign_l"] = args.sign_l
    if args.sign_r is not None:
        cfg["sign_r"] = args.sign_r
    if not cfg.get("counts_per_m"):
        print("✗ counts_per_m 还没定：先 push 或用 --cpm 给")
        return 1
    if not cfg.get("wheel_base"):
        print("✗ wheel_base 还没定：用卷尺量两轮中心距，--track 给（米）")
        return 1
    cfg["calibrated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    save_config(cfg, path)
    env_path = args.env_out or ENV_OUT
    write_env(cfg, env_path)
    print("✓ 写入 %s" % path)
    print("✓ 写入 %s（容器里固定挂成 /ws/odom_env.sh）" % env_path)
    print(json.dumps(cfg, ensure_ascii=False, indent=2))
    print("")
    print("先单独验一遍（容器内）：")
    print("  docker run --rm --network host -v ~/ros2_ws:/ws lidar:2d bash -lc \\")
    print("    'source /opt/ros/jazzy/setup.bash; . /ws/odom_env.sh; python3 /ws/wheel_odom.py'")
    print("  手推 5 m，看最后一行 x 是否 ≈5.00（容器外量的距离）")
    return 0


def log_append(rec):
    os.makedirs(NAV_DIR, exist_ok=True)
    try:
        with open(LOG, "r", encoding="utf-8") as fh:
            arr = json.load(fh)
    except Exception:
        arr = []
    arr.append(rec)
    with open(LOG, "w", encoding="utf-8") as fh:
        json.dump(arr, fh, ensure_ascii=False, indent=2)


def cmd_status(args):
    cfg = load_config()
    print("== %s" % CONFIG)
    print(json.dumps(cfg, ensure_ascii=False, indent=2) if cfg else "（还没写）")
    try:
        with open(LOG, "r", encoding="utf-8") as fh:
            arr = json.load(fh)
    except Exception:
        arr = []
    print("")
    print("== 标定记录 %d 条" % len(arr))
    for rec in arr[-6:]:
        if rec.get("kind") == "push":
            print("  %s  推 %.2f m  中位 %.0f counts/米  左右比 %.4f"
                  % (rec["trials"][0].get("t", "?"), rec["m"], rec["median_cpm"],
                     rec["trials"][0].get("ratio", 0)))
        else:
            print("  spin %s° -> b=%.4f m" % (rec.get("deg"), rec.get("b_eff", 0)))
    return 0


def main():
    ap = argparse.ArgumentParser(description="里程计标定（P0）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("check", help="看数据链路")
    c.add_argument("--sec", type=float, default=5.0)
    c.add_argument("--url", default=DATA_URL)
    c.set_defaults(fn=cmd_check)

    c = sub.add_parser("push", help="手推直行标 counts/米")
    c.add_argument("--m", type=float, default=5.0, help="推的距离（米，卷尺量）")
    c.add_argument("--trials", type=int, default=1)
    c.add_argument("--url", default=DATA_URL)
    c.set_defaults(fn=cmd_push)

    c = sub.add_parser("spin", help="原地转一圈反推有效轮距")
    c.add_argument("--deg", type=float, default=360.0)
    c.add_argument("--cpm", type=float)
    c.add_argument("--track", type=float, help="卷尺量的轮距，用于对比")
    c.add_argument("--url", default=DATA_URL)
    c.set_defaults(fn=cmd_spin)

    c = sub.add_parser("write", help="写 ~/nav/config.json")
    c.add_argument("--cpm", type=float)
    c.add_argument("--track", type=float)
    c.add_argument("--sign-l", type=float)
    c.add_argument("--sign-r", type=float)
    c.add_argument("--config", help="写到别的路径（测试用）")
    c.add_argument("--env-out", help="odom_env.sh 写到别的路径（测试用）")
    c.set_defaults(fn=cmd_write)

    c = sub.add_parser("status", help="看已有配置与记录")
    c.set_defaults(fn=cmd_status)

    args = ap.parse_args()
    sys.exit(args.fn(args) or 0)


if __name__ == "__main__":
    main()
