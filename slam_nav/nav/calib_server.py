#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""里程计标定面板（P0 图形化）：把 calib.py 的步骤做成网页，浏览器点就行。

在树莓派上跑，不需要 ROS、不需要 pip 包（只用标准库）。
    python3 ~/nav/calib_server.py            # 默认 :8005
浏览器打开 http://192.168.43.25:8005

环境变量：
    CALIB_PORT=8005          面板端口
    SENSOR_URL=http://127.0.0.1:8002/data   编码器数据源
    CALIB_CONFIG=/path/config.json          测试用：不写真正的 ~/nav/config.json
    CALIB_ENV=/path/odom_env.sh             测试用：不写 ~/ros2_ws/odom_env.sh
"""
import json
import os
import re
import statistics
import subprocess
import threading
import time
import urllib.request
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import calib as C

PORT = int(os.environ.get("CALIB_PORT", "8005"))
HERE = os.path.dirname(os.path.abspath(__file__))
HTML_PATH = os.path.join(HERE, "web", "calib.html")

CFG_PATH = os.environ.get("CALIB_CONFIG") or C.CONFIG
ENV_PATH = os.environ.get("CALIB_ENV") or C.ENV_OUT
USE_REAL_LOG = os.path.abspath(CFG_PATH) == os.path.abspath(C.CONFIG)

CONTAINER = "odom_verify"
DEFAULT_DIST = 5.0
GUESS_CPM = 5000.0          # 还没标定时的临时估数，只用于"估计走了多少米"显示
CMD_URL = os.environ.get("CMD_URL", "http://127.0.0.1:8002/cmd")   # sensor_reader 的 /cmd?l=&r=

LOCK = threading.RLock()
S = C.Sampler()
S.start()

_STATS_T = deque(maxlen=10)
_STATS_F = deque(maxlen=10)
_LAST_FRAME_AT = [0.0]
TRIAL = {"active": False, "a": None, "dist": DEFAULT_DIST, "t0": 0.0}
TRIALS = []
# 自动直行结束后的待测记录：计数已知，实际距离等用户拿卷尺量
PENDING = {"dl": None, "dr": None, "frames": 0, "span": 0.0, "seconds": 0.0, "t": ""}
DRIVE = {"running": False, "t0": 0.0, "sec": 0.0, "v": 0, "sent": 0, "err": "", "abort": False}
SPIN = {"active": False, "a": None, "deg": 360.0}
ODOM = {"proc": None, "lines": deque(maxlen=300), "started": 0.0, "err": ""}


def _stats_loop():
    """每秒记一次帧数，用来算真实帧率（帧数停住 = 数据断了）"""
    while True:
        f = S.frames
        with LOCK:
            prev = _STATS_F[-1] if _STATS_F else -1
            if f > prev:
                _LAST_FRAME_AT[0] = time.time()
            _STATS_T.append(time.time())
            _STATS_F.append(f)
        time.sleep(1.0)


threading.Thread(target=_stats_loop, daemon=True).start()


def fps():
    with LOCK:
        if len(_STATS_T) < 3:
            return 0.0
        dt = _STATS_T[-1] - _STATS_T[0]
        if dt <= 0:
            return 0.0
        return (_STATS_F[-1] - _STATS_F[0]) / dt


def data_health():
    f = fps()
    with LOCK:
        frames = S.frames
        ok = S.ok
        age_ms = S.age_ms
        raw = S.raw
        polls = S.polls
        dups = S.dups
        gap = S.gap_max
        ts_last = S.ts_last
    # /data 的 ts 是 sensor_reader 收到帧时打的主机时间戳：它不动 = 没有新帧
    age_f = (time.time() - ts_last) if ts_last else None
    if frames == 0 or age_f is None or age_f > 1.2:
        level, text = "bad", "没数据"
    elif age_f > 0.45 or (f and f < 5):
        level, text = "warn", "掉帧"
    elif not ok:
        level, text = "warn", "ok=false"
    else:
        level, text = "good", "正常"
    return {"level": level, "text": text, "fps": round(f, 2), "frames": frames,
            "since_frame_s": round(age_f, 2) if age_f is not None else None,
            "ok": ok, "age_ms": age_ms, "raw": raw, "polls": polls, "dups": dups,
            "gap_max": round(gap, 3)}


def trial_live():
    with LOCK:
        a, active, dist = TRIAL["a"], TRIAL["active"], TRIAL["dist"]
    if not active or a is None:
        return None
    b = S.snap()
    dl = b["cnt_l"] - a["cnt_l"]
    dr = b["cnt_r"] - a["cnt_r"]
    cpm = None
    try:
        cpm = C.load_config(CFG_PATH).get("counts_per_m")
    except Exception:
        cpm = None
    cpm = float(cpm or GUESS_CPM)
    mean = 0.5 * (dl + dr)
    dur = max(b["t"] - a["t"], 1e-6)
    return {"dl": round(dl, 1), "dr": round(dr, 1), "dist_est": round(mean / cpm, 3),
            "speed_est": round(mean / cpm / dur, 3), "seconds": round(dur, 2),
            "frames": b["frames"] - a["frames"], "dist": dist, "cpm_used": cpm}


def _cmd(l, r):
    """给 sensor_reader 发 $C,l,r（counts/s），走 HTTP 不用碰串口"""
    try:
        url = "%s?l=%d&r=%d" % (CMD_URL, int(l), int(r))
        with urllib.request.urlopen(url, timeout=1.0) as fh:
            return json.loads(fh.read().decode("utf-8", "replace"))
    except Exception as exc:
        return {"ok": False, "err": str(exc)}


def _drive_loop(v, sec):
    """自动直行：每 0.2 s 重发一次（固件 600 ms 收不到 $C 就停），到点刹停。
    数据断了立刻停 —— 不然车会盲走。"""
    with LOCK:
        DRIVE.update(running=True, t0=time.time(), sec=float(sec), v=int(v), sent=0, err="", abort=False)
    stop_reason = "到点"
    try:
        while time.time() - DRIVE["t0"] < float(sec):
            with LOCK:
                if DRIVE.get("abort"):
                    stop_reason = "手动停车"
                    break
            if S.ts_last and time.time() - S.ts_last > 0.6:
                stop_reason = "数据断了，急停"
                break
            res = _cmd(v, v)
            if isinstance(res, dict) and res.get("ok") is False and res.get("err"):
                pass
            with LOCK:
                DRIVE["sent"] += 1
            time.sleep(0.2)
    finally:
        _cmd(0, 0)
        time.sleep(0.05)
        _cmd(0, 0)
        with LOCK:
            DRIVE["running"] = False
            DRIVE["err"] = stop_reason
        auto_finish()


def auto_finish():
    """自动直行结束后把这段计数存成待测记录（距离等卷尺）"""
    with LOCK:
        a = TRIAL["a"]
        TRIAL["active"] = False
        TRIAL["a"] = None
    if a is None:
        return
    b = S.snap()
    dl = b["cnt_l"] - a["cnt_l"]
    dr = b["cnt_r"] - a["cnt_r"]
    span = b["span"] - a["span"]
    with LOCK:
        PENDING.update(dl=round(dl, 1), dr=round(dr, 1), frames=b["frames"] - a["frames"],
                       span=round(span, 3), seconds=round(b["t"] - a["t"], 2),
                       t=time.strftime("%H:%M:%S"))


def drive_start(v=1200.0, sec=15.0):
    with LOCK:
        if DRIVE["running"]:
            return {"error": "还在走"}
        if S.frames == 0 or not S.ts_last or time.time() - S.ts_last > 0.6:
            return {"error": "没有编码器数据，先修链路（点了也开不了车）"}
        if TRIAL["active"]:
            return {"error": "正在记录中"}
        TRIAL["dist"] = 0.0
        TRIAL["a"] = S.snap()
        TRIAL["active"] = True
        TRIAL["t0"] = time.time()
        PENDING.update(dl=None, dr=None, frames=0, span=0.0, seconds=0.0, t="")
    threading.Thread(target=_drive_loop, args=(v, sec), daemon=True).start()
    return {"ok": True, "v": v, "sec": sec}


def drive_stop():
    with LOCK:
        DRIVE["abort"] = True
    _cmd(0, 0)
    _cmd(0, 0)
    return {"ok": True}


def measure(meters):
    """自动直行后：用户量出实际走了多少米，这里换算 counts/米"""
    try:
        meters = float(meters)
    except (TypeError, ValueError):
        return {"error": "距离要填数字（米）"}
    if not (0.2 <= meters <= 20):
        return {"error": "距离 %.2f m 不合理（量一次 1~8 米之间）" % meters}
    with LOCK:
        p = dict(PENDING)
    if p.get("dl") is None:
        return {"error": "没有待测的自动直行记录，先让它走一段"}
    dl, dr = p["dl"], p["dr"]
    mean = 0.5 * (dl + dr)
    if abs(mean) < 200 or p["frames"] < 5:
        with LOCK:
            PENDING.update(dl=None)
        return {"error": "这段几乎没动（ΔL=%.0f ΔR=%.0f，%d 帧）" % (dl, dr, p["frames"])}
    rec = {"dist": round(meters, 3), "dl": dl, "dr": dr,
           "cpm": round(mean / meters, 1), "cpm_l": round(dl / meters, 1), "cpm_r": round(dr / meters, 1),
           "ratio": round((dr / dl) if abs(dl) > 1 else 0.0, 4),
           "seconds": p["seconds"], "span": p["span"], "frames": p["frames"],
           "speed": round(meters / p["span"], 3) if p["span"] > 0 else 0.0,
           "t": p["t"], "auto": True}
    rec["ratio_ok"] = 0.97 <= rec["ratio"] <= 1.03
    with LOCK:
        TRIALS.append(rec)
        PENDING.update(dl=None)
    return {"ok": True, "trial": rec, "summary": summary()}


def trial_end():
    with LOCK:
        if not TRIAL["active"] or TRIAL["a"] is None:
            return {"error": "还没开始记录"}
        a = TRIAL["a"]
        TRIAL["active"] = False
        TRIAL["a"] = None
        TRIAL["t0"] = 0.0
        dist = TRIAL["dist"]
    b = S.snap()
    dl = b["cnt_l"] - a["cnt_l"]
    dr = b["cnt_r"] - a["cnt_r"]
    dur = b["t"] - a["t"]
    frames = b["frames"] - a["frames"]
    span = b["span"] - a["span"]
    mean = 0.5 * (dl + dr)
    if abs(mean) < 200 or frames < 5:
        return {"error": "这段几乎没动（ΔL=%.0f ΔR=%.0f，%d 帧）——检查编码器数据，或重推一次" % (dl, dr, frames)}
    rec = {"dist": dist, "dl": round(dl, 1), "dr": round(dr, 1),
           "cpm": round(mean / dist, 1), "cpm_l": round(dl / dist, 1), "cpm_r": round(dr / dist, 1),
           "ratio": round((dr / dl) if abs(dl) > 1 else 0.0, 4),
           "seconds": round(dur, 2), "span": round(span, 3), "frames": frames,
           "speed": round(dist / span, 3) if span > 0 else 0.0,
           "t": time.strftime("%H:%M:%S")}
    rec["ratio_ok"] = 0.97 <= rec["ratio"] <= 1.03
    with LOCK:
        TRIALS.append(rec)
    return {"ok": True, "trial": rec, "summary": summary()}


def summary():
    with LOCK:
        ts = list(TRIALS)
    if not ts:
        return None
    cpms = [t["cpm"] for t in ts]
    med = statistics.median(cpms)
    spread = (max(cpms) - min(cpms)) / med if med else 0.0
    signs = [("L+" if t["dl"] > 0 else "L-") + ("R+" if t["dr"] > 0 else "R-") for t in ts]
    sign = signs[-1]
    sign_ok = all(x == sign for x in signs) and sign in ("L+R+", "L-R-")
    ratio_ok = all(t["ratio_ok"] for t in ts)
    return {"n": len(ts), "cpm": round(med, 1),
            "cpm_l": round(statistics.median([t["cpm_l"] for t in ts]), 1),
            "cpm_r": round(statistics.median([t["cpm_r"] for t in ts]), 1),
            "spread": round(spread * 100, 2), "spread_ok": spread < 0.015,
            "sign": sign, "sign_ok": sign_ok, "ratio_ok": ratio_ok,
            "pass": spread < 0.015 and sign_ok and ratio_ok,
            "sign_l": -1 if sign.startswith("L-") else 1,
            "sign_r": -1 if sign.endswith("R-") else 1}


def state():
    with LOCK:
        trial = dict(TRIAL)
        trial["a"] = None
        spin = dict(SPIN)
        spin["a"] = None
        odom = {"running": ODOM["proc"] is not None and ODOM["proc"].poll() is None,
                "lines": [ln for ln in list(ODOM["lines"])[-40:] if ln],
                "err": ODOM["err"], "started": ODOM["started"]}
        trials = list(TRIALS)
        pending = dict(PENDING)
        drive = dict(DRIVE)
    sn = S.snap()
    return {
        "now": time.strftime("%H:%M:%S"),
        "health": data_health(),
        "live": {"vl": S.vl, "vr": S.vr, "cnt_l": round(sn["cnt_l"], 1), "cnt_r": round(sn["cnt_r"], 1),
                 "cnt_mid": round(0.5 * (sn["cnt_l"] + sn["cnt_r"]), 1),
                 "span": round(sn["span"], 2)},
        "trial": {"active": trial["active"], "dist": trial["dist"], "live": trial_live()},
        "drive": drive,
        "pending": pending,
        "trials": trials,
        "summary": summary(),
        "spin": {"active": spin["active"], "deg": spin["deg"]},
        "cfg": C.load_config(CFG_PATH),
        "odom": odom,
        "paths": {"config": CFG_PATH, "env": ENV_PATH, "log": C.LOG, "html": HTML_PATH},
        "fake_ok": os.path.exists(os.path.expanduser("~/nav/fake_data.py")),
    }


def spin_end():
    with LOCK:
        if not SPIN["active"] or SPIN["a"] is None:
            return {"error": "还没开始"}
        a = SPIN["a"]
        SPIN["active"] = False
        SPIN["a"] = None
        deg = SPIN["deg"]
    b = S.snap()
    cpm = None
    try:
        cpm = float(C.load_config(CFG_PATH).get("counts_per_m") or 0)
    except Exception:
        cpm = 0.0
    if not cpm:
        return {"error": "还没有 counts_per_m，先把推车标定做完"}
    dl = (b["cnt_l"] - a["cnt_l"]) / cpm
    dr = (b["cnt_r"] - a["cnt_r"]) / cpm
    theta = deg * 3.141592653589793 / 180.0
    if abs(dr - dl) < 1e-6 or abs(theta) < 1e-6:
        return {"error": "这段几乎没转（左 %.3f m / 右 %.3f m）" % (dl, dr)}
    b_eff = (dr - dl) / theta
    rec = {"kind": "spin", "deg": deg, "dl_m": round(dl, 4), "dr_m": round(dr, 4),
           "b_eff": round(b_eff, 4), "t": time.strftime("%Y-%m-%d %H:%M:%S")}
    if USE_REAL_LOG:
        C.log_append(rec)
    return {"ok": True, "b_eff": round(b_eff, 4), "dl_m": round(dl, 4), "dr_m": round(dr, 4)}


def do_write(body):
    cpm = body.get("cpm")
    track = body.get("track")
    sign_l = body.get("sign_l")
    sign_r = body.get("sign_r")
    if cpm is None:
        s = summary()
        if s and s.get("pass"):
            cpm = s["cpm"]
            sign_l = sign_l if sign_l is not None else s["sign_l"]
            sign_r = sign_r if sign_r is not None else s["sign_r"]
    if cpm is None:
        return {"error": "还没有 counts/米：先做推车标定"}
    try:
        cpm = float(cpm)
        track = float(track)
    except (TypeError, ValueError):
        return {"error": "counts/米 和 轮距 都要是数字"}
    if not (1000 <= cpm <= 30000):
        return {"error": "counts/米=%.0f 不像正常值（正常 3000~15000）" % cpm}
    if not (0.08 <= track <= 0.40):
        return {"error": "轮距=%.3f m 不像 V25 的值（正常 0.12~0.22）" % track}
    cfg = dict(C.DEFAULTS)
    cfg.update(C.load_config(CFG_PATH))
    cfg["counts_per_m"] = round(cpm, 1)
    cfg["wheel_base"] = round(track, 4)
    if sign_l is not None:
        cfg["sign_l"] = -1 if float(sign_l) < 0 else 1
    if sign_r is not None:
        cfg["sign_r"] = -1 if float(sign_r) < 0 else 1
    cfg["calibrated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    C.save_config(cfg, CFG_PATH)
    C.write_env(cfg, ENV_PATH)
    if USE_REAL_LOG:
        C.log_append({"kind": "write", "cfg": cfg, "t": cfg["calibrated_at"]})
    return {"ok": True, "cfg": cfg, "env": ENV_PATH,
            "text": "已写入 %s\n已写入 %s" % (CFG_PATH, ENV_PATH)}


def check(sec=3.0):
    f0, t0 = S.frames, time.time()
    time.sleep(max(1.0, min(float(sec), 10.0)))
    dt = time.time() - t0
    frames = S.frames - f0
    out = {"frames": frames, "seconds": round(dt, 1), "fps": round(frames / dt, 2),
           "health": data_health(), "pass": frames >= dt * 5}
    if not out["pass"]:
        out["hint"] = [
            "STM32 上电了吗？上电会先跑 1.2 s 前进自检（RD_BOOT_TEST），车前留 30 cm",
            "串口线：STM32 USART1 TX -> Pi GPIO15(RX)，必须共地；/dev/ttyAMA0 存在吗",
            "sensor_reader 在跑吗：curl -s localhost:8002/data",
            "波特率 115200：sudo stty -F /dev/ttyAMA0 115200 raw -echo",
        ]
    return out


def odom_cmd():
    """容器里的 wheel_odom 验证：跟标定面板读同一路数据源（默认 :8002 就不加环境变量）"""
    cmd = ["docker", "run", "--rm", "--name", CONTAINER, "--network", "host"]
    if S.url != C.DATA_URL:
        cmd += ["-e", "SENSOR_URL=" + S.url]
    cmd += ["-v", "/home/sleeper/ros2_ws:/ws", "lidar:2d", "bash", "-lc",
            "source /opt/ros/jazzy/setup.bash && . /ws/odom_env.sh && exec python3 /ws/wheel_odom.py"]
    return cmd


_NUM = re.compile(r"x=(-?[\d.]+)\s+y=(-?[\d.]+)\s+th=(-?[\d.]+)")


def odom_start():
    with LOCK:
        if ODOM["proc"] is not None and ODOM["proc"].poll() is None:
            return {"error": "已经在跑了"}
        ODOM["lines"].clear()
        ODOM["err"] = ""
        ODOM["started"] = time.time()
        try:
            ODOM["proc"] = subprocess.Popen(odom_cmd(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                            bufsize=1, universal_newlines=True, errors="replace")
        except Exception as exc:
            ODOM["err"] = str(exc)
            ODOM["proc"] = None
            return {"error": "启动失败：%s" % exc}

    def pump(proc):
        for line in proc.stdout:
            with LOCK:
                ODOM["lines"].append(line.rstrip())
        proc.wait()
        with LOCK:
            ODOM["lines"].append("[进程退出 %s]" % proc.returncode)

    threading.Thread(target=pump, args=(ODOM["proc"],), daemon=True).start()
    time.sleep(1.5)
    with LOCK:
        return {"ok": True, "lines": list(ODOM["lines"]), "err": ODOM["err"]}


def odom_stop():
    subprocess.run(["docker", "kill", CONTAINER], capture_output=True, timeout=20)
    with LOCK:
        proc = ODOM["proc"]
    if proc is not None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
    with LOCK:
        ODOM["proc"] = None
    return {"ok": True}


def odom_parsed():
    with LOCK:
        lines = [ln for ln in ODOM["lines"] if ln]
    last = None
    for ln in reversed(lines):
        m = _NUM.search(ln)
        if m:
            last = {"x": float(m.group(1)), "y": float(m.group(2)), "th": float(m.group(3))}
            break
    return last


class Handler(BaseHTTPRequestHandler):
    server_version = "calib/1.0"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b""
            return json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            return {}

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/index.html", "/calib.html"):
            try:
                with open(HTML_PATH, "rb") as fh:
                    self._send(200, fh.read(), "text/html; charset=utf-8")
            except Exception as exc:
                self._send(500, "找不到 %s：%s" % (HTML_PATH, exc), "text/plain; charset=utf-8")
            return
        if path == "/api/state":
            payload = state()
            payload["odom"]["parsed"] = odom_parsed()
            self._json(payload)
            return
        if path == "/api/config":
            self._json({"cfg": C.load_config(CFG_PATH), "path": CFG_PATH})
            return
        if path == "/api/odom/log":
            self._json({"lines": state()["odom"]["lines"], "parsed": odom_parsed()})
            return
        self._send(404, "not found", "text/plain; charset=utf-8")

    def do_POST(self):
        path = urlparse(self.path).path
        body = self._body()
        try:
            if path == "/api/check":
                self._json(check(body.get("sec", 3.0)))
                return
            if path == "/api/push/start":
                with LOCK:
                    if S.frames == 0:
                        self._json({"error": "没有编码器数据，先修数据链路（点「链路自检」看诊断）"}, 409)
                        return
                    TRIAL["dist"] = float(body.get("dist") or DEFAULT_DIST)
                    TRIAL["a"] = S.snap()
                    TRIAL["active"] = True
                    TRIAL["t0"] = time.time()
                    PENDING.update(dl=None, dr=None, frames=0, span=0.0, seconds=0.0, t="")
                    dist = TRIAL["dist"]
                self._json({"ok": True, "dist": dist})
                return
            if path == "/api/auto/start":
                self._json(drive_start(body.get("v", 1200), body.get("sec", 15)))
                return
            if path == "/api/auto/stop":
                self._json(drive_stop())
                return
            if path == "/api/push/measure":
                self._json(measure(body.get("meters")))
                return
            if path == "/api/push/end":
                self._json(trial_end())
                return
            if path == "/api/push/reset":
                with LOCK:
                    TRIALS.clear()
                    TRIAL["active"] = False
                    TRIAL["a"] = None
                self._json({"ok": True})
                return
            if path == "/api/spin/start":
                with LOCK:
                    SPIN["deg"] = float(body.get("deg") or 360.0)
                    SPIN["a"] = S.snap()
                    SPIN["active"] = True
                self._json({"ok": True, "deg": SPIN["deg"]})
                return
            if path == "/api/spin/end":
                self._json(spin_end())
                return
            if path == "/api/write":
                self._json(do_write(body))
                return
            if path == "/api/config":
                cur = dict(C.DEFAULTS)
                cur.update(C.load_config(CFG_PATH))
                incoming = body.get("cfg") or {}
                if not isinstance(incoming, dict):
                    self._json({"error": "cfg 要是 JSON 对象"}, 400)
                    return
                cur.update(incoming)
                C.save_config(cur, CFG_PATH)
                self._json({"ok": True, "cfg": cur})
                return
            if path == "/api/odom/start":
                self._json(odom_start())
                return
            if path == "/api/odom/stop":
                self._json(odom_stop())
                return
        except Exception as exc:
            self._json({"error": "%s: %s" % (type(exc).__name__, exc)}, 500)
            return
        self._send(404, "not found", "text/plain; charset=utf-8")


def main():
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print("标定面板：http://0.0.0.0:%d  （数据源 %s）" % (PORT, S.url))
    print("配置文件 %s" % CFG_PATH)
    print("环境文件 %s" % ENV_PATH)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
