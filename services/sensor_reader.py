#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
树莓派端：读 STM32 串口数据并对外提供 JSON / 网页

数据来源：STM32 的 USART1（板载 CH340，USB 线插树莓派后是 /dev/ttyUSB0 或 /dev/ttyACM0）
波特率 115200。STM32 每 500ms 发一行：
    #TH=182,LIG=0,MQ2=265,MQR=100,DIST=259,VL=0,VR=0

     TH   = 温度 x10       (182 = 18.2 °C)
     LIG  = 光敏 0~100     (100 = 最亮)
     MQ2  = 烟雾 mV
     MQR  = 相对清洁空气基线的百分比 (100 = 干净)
     DIST = 距离 mm，负数 = 没测到回波
     VL   = 左轮最近 10ms 编码器计数差
     VR   = 右轮最近 10ms 编码器计数差

用法：
    python3 sensor_reader.py                    # 自动找串口，网页在 :8002
    python3 sensor_reader.py -p /dev/ttyUSB0    # 指定串口
    python3 sensor_reader.py --http 8002        # 换 HTTP 端口

只用标准库，不用装 pyserial。
"""

import argparse
import glob
import io
import json
import os
import sys
import termios
import subprocess
import threading
import time
import urllib.parse
import tty
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# ---------------------------------------------------------------- 共享状态
STATE_LOCK = threading.Lock()
SERIAL_FD = None                    # reader_loop 打开后记在这里，/cmd 用来回发指令
SERIAL_LOCK = threading.Lock()



def send_cmd_prog(text):
    """把任意一行（已带 $ 前缀）发给 STM32"""
    fd = SERIAL_FD
    if fd is None:
        return
    with SERIAL_LOCK:
        try:
            os.write(fd, text.encode("ascii", "ignore"))
        except OSError:
            pass


def send_cmd(l, r):
    """给 STM32 发 $C,<vL>,<vR>\n（counts/s，约 -4300..4300）"""
    l = max(-4300, min(4300, int(l)))
    r = max(-4300, min(4300, int(r)))
    line = ("$C,%d,%d\n" % (l, r)).encode("ascii")
    with SERIAL_LOCK:
        if SERIAL_FD is None:
            return False
        try:
            os.write(SERIAL_FD, line)
            try:
                with open("/tmp/dash_js.log", "a", encoding="utf-8") as fh:
                    fh.write("%s TX %r\n" % (time.strftime("%H:%M:%S"), line))
            except OSError:
                pass
            return True
        except Exception:
            return False
STATE = {
    "rd": None,
    "ok": False,
    "th": None, "lig": None, "mq2": None, "mqr": None,
    "dist_mm": None, "vl": None, "vr": None,
    "ts": 0.0,          # 主机时间戳（time.time()）
    "port": None,
    "raw": "",          # 最近一行原始文本，排错用
    "hist_n": 0,        # 历史缓冲里的采样条数
    "frames": 0,        # 累计收到多少帧
    "fps": 0.0,         # 最近 3 秒的帧率
}

_FRAME_TS = deque(maxlen=64)    # 最近若干帧的时间戳（算 fps 用）


# ---------------------------------------------------------------- 历史缓冲
_HERE = os.path.dirname(os.path.abspath(__file__))
KIOSK_URL = os.path.expanduser("~/.kiosk_url")
SHOW_MAP = {
    "dash": "http://localhost:8002/",
    "cam": "http://localhost:8001/",
    "radar": "http://localhost:8002/radar",
}
PROBE_PAGE = """<!doctype html><meta charset=utf-8><title>probe</title>
<body style="background:#0b1220;color:#dbe6f5;font:14px system-ui;padding:20px">
<h3>rosbridge 探针</h3>
<pre id="o">连接中…</pre>
<script>
const o = document.getElementById('o');
let nMap = 0, nPc = 0, t0 = Date.now(), ws;
function show(s){ o.textContent = s; }
ws = new WebSocket('ws://localhost:9090');
ws.onopen = () => {
  ws.send(JSON.stringify({op:'subscribe', id:'1', topic:'/map', type:'nav_msgs/msg/OccupancyGrid'}));
  ws.send(JSON.stringify({op:'subscribe', id:'2', topic:'/scan_matched_points2', type:'sensor_msgs/msg/PointCloud2'}));
  show('已连接，已订阅');
};
ws.onmessage = e => {
  let m; try { m = JSON.parse(e.data); } catch(err) { return; }
  if (m.op !== 'publish') { return; }
  if (m.topic === '/map') nMap++;
  if (m.topic === '/scan_matched_points2') nPc++;
};
ws.onerror = () => show('连接失败');
ws.onclose = () => show('已断开');
setTimeout(() => {
  const txt = 'map=' + nMap + ' pc=' + nPc + ' 用时 ' + ((Date.now()-t0)/1000).toFixed(1) + 's';
  show(txt);
  fetch('/probe?s=' + encodeURIComponent(txt));
}, 7000);
</script></body>
"""
RADAR_PAGE = """<!doctype html><meta charset=utf-8>
<title>激光雷达建图</title>
<style>
html,body{margin:0;height:100%;background:#05070c;overflow:hidden}
iframe{position:fixed;inset:0;width:100%;height:100%;border:0}
#back{position:fixed;left:14px;bottom:14px;z-index:9;height:34px;padding:0 14px;
  display:inline-flex;align-items:center;gap:7px;border-radius:9px;cursor:pointer;
  background:rgba(17,26,44,.92);color:#dbe6f5;border:1px solid #2c3a52;font-size:13px;
  font-family:system-ui,"Noto Sans CJK SC",sans-serif;backdrop-filter:blur(6px)}
#back:hover{background:rgba(34,211,238,.18);border-color:rgba(34,211,238,.5);color:#a5f3fc}
</style>
<iframe src="http://localhost:8000/?t=__T__"></iframe>
<button id="back" onclick="location.href='http://localhost:8002/show?to=dash'">↩ 传感器仪表板</button>
"""
HIST_PATH = os.path.join(_HERE, "sensor_history.jsonl")
HIST_MAX = 4200                     # 30 分钟 @ 2 次/秒（点数太多会让浏览器卡死）
HIST_MAX_SECS = 1800                # 历史窗口：30 分钟
HIST_MIN_DT = 0.5                   # 入历史降频到 2Hz，30 分钟 3600 点
HIST = deque(maxlen=HIST_MAX)
HIST_LOCK = threading.Lock()
_hf = None                          # 追加写的文件句柄（懒打开）
_hist_appends = 0                   # 自上次重写文件以来追加的行数


def hist_load():
    """启动时把上次运行的历史读回来（只留最近 HIST_MAX 行）"""
    try:
        with open(HIST_PATH, "rb") as f:
            lines = f.readlines()[-HIST_MAX:]
    except OSError:
        return
    for ln in lines:
        try:
            r = json.loads(ln.decode("utf-8"))
        except Exception:
            continue
        if isinstance(r, list) and len(r) >= 6:
            HIST.append([float(r[0]), r[1], r[2], r[3], r[4], r[5]])
    print("[hist] 载入 %d 条历史" % len(HIST), flush=True)


def hist_add(th, lig, mq2, mqr, dist_mm, vl=None, vr=None):
    """入历史：按 HIST_MIN_DT 降频；文件每涨满一个窗口就整体重写，避免无限增长。
    行格式 [ts, th, lig, mq2, mqr, dist_mm, vl, vr]（旧的 6 列数据长度更短，页面按 null 处理）"""
    global _hf, _hist_appends
    row = [round(time.time(), 3), th, lig, mq2, mqr, dist_mm, vl, vr]
    with HIST_LOCK:
        if HIST and row[0] - HIST[-1][0] < HIST_MIN_DT:
            return
        HIST.append(row)
        cut = row[0] - HIST_MAX_SECS
        while HIST and HIST[0][0] < cut:
            HIST.popleft()
        STATE["hist_n"] = len(HIST)
        _hist_appends += 1
        rewrite = _hist_appends >= HIST_MAX
        if rewrite:
            _hist_appends = 0
            rows = list(HIST)
    try:
        if rewrite:
            if _hf is not None:
                try:
                    _hf.close()
                except OSError:
                    pass
                _hf = None
            with open(HIST_PATH, "w", encoding="utf-8") as f:
                for r in rows:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
            return
        if _hf is None:
            _hf = open(HIST_PATH, "a", encoding="utf-8")
        _hf.write(json.dumps(row, ensure_ascii=False) + "\n")
        _hf.flush()
    except OSError:
        pass


def hist_slice(secs):
    if secs and secs > HIST_MAX_SECS:
        secs = HIST_MAX_SECS
    with HIST_LOCK:
        rows = list(HIST)
    if secs and secs > 0:
        cut = time.time() - secs
        rows = [r for r in rows if r[0] >= cut]
    # 点多的时候抽稀，最多 1200 点，保证浏览器画得动
    if len(rows) > 1200:
        step = len(rows) // 1200 + 1
        rows = rows[::step]
    return rows


def update(**kw):
    with STATE_LOCK:
        STATE.update(kw)
        STATE["ts"] = time.time()


def snapshot():
    with STATE_LOCK:
        d = dict(STATE)
    age = (time.time() - d["ts"]) if d["ts"] else None
    d["age_ms"] = int(age * 1000) if age is not None else None
    d["ok"] = bool(d["ts"]) and age is not None and age < 3.0
    return d


# ---------------------------------------------------------------- 串口列��
def pick_port(explicit=None):
    if explicit:
        return explicit
    for pat in ("/dev/ttyUSB*", "/dev/ttyACM*"):
        hits = sorted(glob.glob(pat))
        if hits:
            return hits[0]
    return None


def open_serial(path, baud=115200):
    fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    tty.setraw(fd)
    attrs = termios.tcgetattr(fd)
    speed = getattr(termios, "B%d" % baud)
    attrs[4] = speed          # ispeed
    attrs[5] = speed          # ospeed
    attrs[2] &= ~(termios.PARENB | termios.CSTOPB | termios.CSIZE)
    attrs[2] |= termios.CS8 | termios.CLOCAL | termios.CREAD
    attrs[6][termios.VMIN] = 0
    attrs[6][termios.VTIME] = 0
    termios.tcsetattr(fd, termios.TCSANOW, attrs)
    return fd


def parse_line(line):
    """把 #TH=182,LIG=0,... 解析成 dict；不是数据行返回 None"""
    if not line.startswith("#") or "=" not in line:
        return None
    out = {}
    for part in line[1:].split(","):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        try:
            out[k.strip()] = int(v.strip())
        except ValueError:
            out[k.strip()] = v.strip()
    if "TH" not in out:
        return None
    return out


def reader_loop(port, baud):
    buf = b""
    while True:
        try:
            fd = open_serial(port, baud)
            global SERIAL_FD
            SERIAL_FD = fd
            update(port=port)
            print("[serial] 打开 %s @ %d" % (port, baud), flush=True)
            while True:
                try:
                    chunk = os.read(fd, 512)
                except BlockingIOError:
                    chunk = b""
                if not chunk:
                    time.sleep(0.02)
                    continue
                buf += chunk
                while b"\n" in buf:
                    raw, buf = buf.split(b"\n", 1)
                    line = raw.decode("ascii", "replace").strip("\r ")
                    if not line.startswith("#"):
                        continue
                    if line.startswith("#RD="):
                        # 驱动状态：#RD=<收到指令数>,<目标L>,<目标R>,<PWML>,<PWMR>,<距上次指令ms>
                        try:
                            vals = [int(x) for x in line[4:].split(",")[:6]]
                        except ValueError:
                            vals = []
                        if len(vals) == 6:
                            update(rd={"rx": vals[0], "tl": vals[1], "tr": vals[2],
                                       "pl": vals[3], "pr": vals[4], "age": vals[5]})
                        continue
                    pkt = parse_line(line)
                    if not pkt:
                        continue
                    _FRAME_TS.append(time.time())
                    _now = time.time()
                    while _FRAME_TS and _now - _FRAME_TS[0] > 3.0:
                        _FRAME_TS.popleft()
                    _fps = len(_FRAME_TS) / 3.0 if _FRAME_TS else 0.0
                    update(
                        th=(pkt.get("TH", 0) / 10.0),
                        lig=pkt.get("LIG"),
                        mq2=pkt.get("MQ2"),
                        mqr=pkt.get("MQR"),
                        dist_mm=pkt.get("DIST"),
                        vl=pkt.get("VL"),
                        vr=pkt.get("VR"),
                        raw=line,
                        frames=STATE.get("frames", 0) + 1,
                        fps=round(_fps, 1),
                    )
                    hist_add(
                        round(pkt.get("TH", 0) / 10.0, 2),
                        pkt.get("LIG"),
                        pkt.get("MQ2"),
                        pkt.get("MQR"),
                        pkt.get("DIST"),
                        pkt.get("VL"),
                        pkt.get("VR"),
                    )
        except KeyboardInterrupt:
            raise
        except Exception as e:                      # 拔线/未插入
            update(ok=False, raw="serial: %s" % e)
            print("[serial] %s —— 2 秒后重试" % e, flush=True)
            time.sleep(2.0)


# ---------------------------------------------------------------- 网页
PAGE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>小车传感器</title>
<style>
  :root { color-scheme: dark; }
  body { margin:0; background:#0d1117; color:#e6edf3;
         font-family: ui-sans-serif, system-ui, "Noto Sans CJK SC", sans-serif; }
  .wrap { max-width: 900px; margin: 0 auto; padding: 24px 20px; }
  h1 { font-size: 20px; font-weight: 600; margin: 0 0 4px; }
  .sub { font-size: 13px; color:#8b949e; margin-bottom: 20px; }
  .grid { display:grid; grid-template-columns: repeat(auto-fit,minmax(180px,1fr)); gap:14px; }
  .card { background:#161b22; border:1px solid #21262d; border-radius:12px; padding:16px 18px; }
  .k { font-size:13px; color:#8b949e; margin-bottom:8px; letter-spacing:.04em; }
  .v { font-size:34px; font-weight:600; font-variant-numeric: tabular-nums; line-height:1.1; }
  .u { font-size:15px; color:#8b949e; margin-left:4px; font-weight:400; }
  .good { color:#3fb950; } .warn { color:#d29922; } .bad { color:#f85149; }
  .foot { margin-top:18px; font-size:12px; color:#6e7681; }
</style></head>
<body><div class="wrap">
  <h1>传感器实时数据</h1>
  <div class="sub" id="sub">连接中…</div>
  <div class="grid">
    <div class="card"><div class="k">温度</div><div class="v"><span id="th">--</span><span class="u">°C</span></div></div>
    <div class="card"><div class="k">光照</div><div class="v"><span id="lig">--</span><span class="u">%</span></div></div>
    <div class="card"><div class="k">烟雾 MQ2</div><div class="v"><span id="mq2">--</span><span class="u">mV</span></div></div>
    <div class="card"><div class="k">相对基线</div><div class="v"><span id="mqr">--</span><span class="u">%</span></div></div>
    <div class="card"><div class="k">前方距离</div><div class="v"><span id="dist">--</span><span class="u">cm</span></div></div>
    <div class="card"><div class="k">轮速 L / R</div><div class="v"><span id="whl">--</span></div></div>
  </div>
  <div class="foot" id="foot"></div>
</div>
<script>
const $ = id => document.getElementById(id);
async function tick() {
  try {
    const r = await fetch('/data', {cache:'no-store'});
    const d = await r.json();
    $('th').textContent  = d.th === null ? '--' : d.th.toFixed(1);
    $('lig').textContent = d.lig ?? '--';
    $('mq2').textContent = d.mq2 ?? '--';
    const mqr = d.mqr;
    const mqrOk = (mqr !== null && mqr !== undefined && mqr > 0);
    $('mqr').textContent = mqrOk ? mqr : '--';
    $('mqr').className = 'v ' + (!mqrOk ? '' : mqr >= 200 ? 'bad' : mqr >= 130 ? 'warn' : 'good');
    $('dist').textContent = (d.dist_mm === null || d.dist_mm < 0) ? '---' : (d.dist_mm/10).toFixed(1);
    $('whl').textContent = (d.vl ?? '-') + ' / ' + (d.vr ?? '-');
    $('sub').textContent = d.ok ? ('在线 · ' + d.port + ' · ' + d.age_ms + ' ms 前') : '无数据 · ' + (d.raw || '');
    $('sub').className = 'sub ' + (d.ok ? 'good' : 'bad');
  } catch (e) {
    $('sub').textContent = '读取失败：' + e;
    $('sub').className = 'sub bad';
  }
  setTimeout(tick, 300);
}
tick();
</script></body></html>
"""


_HERE = os.path.dirname(os.path.abspath(__file__))
_DASH = os.path.join(_HERE, "dashboard.html")


def render_page():
    """优先用同目录的 dashboard.html（方便改界面，改完刷新即可）"""
    try:
        with io.open(_DASH, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return PAGE


class Handler(BaseHTTPRequestHandler):
    # HTTP/1.1 = 长连接：页面每 200ms 拉一次 /data，用 1.0 的话每次都要新建 TCP，
    # 几十分钟就能把 TIME_WAIT 端口和线程堆满，表现为"跑一阵子就卡死"。
    protocol_version = "HTTP/1.1"
    def _send(self, code, body, ctype):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")   # 雷达页面跨域读 /data
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/data":
            self._send(200, json.dumps(snapshot(), ensure_ascii=False), "application/json; charset=utf-8")
        elif path == "/history":
            qs = urllib.parse.parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
            try:
                secs = int(qs.get("secs", ["300"])[0])
            except ValueError:
                secs = 300
            body = {"rows": hist_slice(secs), "total": len(HIST),
                    "window_secs": HIST_MAX_SECS}
            self._send(200, json.dumps(body, ensure_ascii=False), "application/json; charset=utf-8")
        elif path == "/tune":
            # 在线改速度环参数：/tune?kp=4&ki=300&ff=30&trim=300
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try:
                kp = int(q.get("kp", ["4"])[0])
                ki = int(q.get("ki", ["300"])[0])
                ff = int(q.get("ff", ["30"])[0])
                tr = int(q.get("trim", ["300"])[0])
                send_cmd_prog("$P,%d,%d,%d,%d\n" % (kp, ki, ff, tr))
                self._send(200, json.dumps({"ok": True, "kp": kp, "ki": ki, "ff": ff, "trim": tr}),
                           "application/json; charset=utf-8")
            except Exception as exc:
                self._send(400, json.dumps({"ok": False, "err": str(exc)}), "application/json; charset=utf-8")

        elif path == "/cmd":
            qs = urllib.parse.parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
            try:
                l = int(qs.get("l", ["0"])[0])
                r = int(qs.get("r", ["0"])[0])
                stop = qs.get("stop", ["0"])[0] in ("1", "true")
            except ValueError:
                l = r = 0
                stop = True
            ok = send_cmd(0, 0) if stop else send_cmd(l, r)
            self._send(200, json.dumps({"ok": ok, "l": 0 if stop else l,
                                        "r": 0 if stop else r}),
                       "application/json; charset=utf-8")
        elif path == "/show":
            qs = urllib.parse.parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
            to = qs.get("to", ["dash"])[0]
            url = SHOW_MAP.get(to)
            if not url:
                self._send(400, '{"ok": false}', "application/json; charset=utf-8")
                return

            def _switch(u):
                try:
                    with open(KIOSK_URL, "w", encoding="utf-8") as f:
                        f.write(u + "\n")
                except OSError:
                    pass
                time.sleep(0.5)
                subprocess.run(["pkill", "-x", "chromium"], check=False)
                subprocess.run(["pkill", "-x", "surf"], check=False)
                subprocess.run(["pkill", "-x", "surf"], check=False)

            threading.Thread(target=_switch, args=(url,), daemon=True).start()
            self._send(200, "<meta charset=utf-8><body style='background:#05070c;color:#9fb0cc;"
                            "font:14px system-ui;display:flex;height:100vh;align-items:center;"
                            "justify-content:center'>正在切换…</body>",
                       "text/html; charset=utf-8")
        elif path == "/rebuild":
            def _rb():
                time.sleep(0.2)
                subprocess.run(["sudo", "-n", "systemctl", "restart", "lidar-stack"], check=False)
            threading.Thread(target=_rb, daemon=True).start()
            self._send(200, '{"ok": true, "action": "rebuild"}', "application/json; charset=utf-8")
        elif path == "/probe":
            qs = urllib.parse.parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
            STATE["probe"] = qs.get("s", [""])[0]
            self._send(200, '{"ok": true}', "application/json; charset=utf-8")
        elif path == "/probe_result":
            self._send(200, json.dumps({"probe": STATE.get("probe")}, ensure_ascii=False),
                       "application/json; charset=utf-8")
        elif path == "/probepage":
            self._send(200, PROBE_PAGE, "text/html; charset=utf-8")
        elif path.startswith("/assets/"):
            name = os.path.basename(path)
            ext = os.path.splitext(name)[1].lower()
            ctype = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                     ".webp": "image/webp", ".svg": "image/svg+xml"}.get(ext)
            fp = os.path.join(os.path.expanduser("~/assets"), name)
            if ctype and os.path.isfile(fp):
                with open(fp, "rb") as fh:
                    data = fh.read()
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "max-age=86400")
                self.end_headers()
                self.wfile.write(data)
            else:
                self.send_response(404)
                self.end_headers()
        elif path == "/radar":
            # 优先用同目录的 radar.html（自己写的渲染页），没有才退回内置 iframe 包装
            page = None
            try:
                with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "radar.html"),
                          "r", encoding="utf-8") as fh:
                    page = fh.read()
            except Exception:
                page = None
            if page is None:
                page = RADAR_PAGE.replace("__T__", str(int(time.time())))
            self._send(200, page, "text/html; charset=utf-8")
        elif path == "/log":
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            msg = (qs.get("m") or ["-"])[0][:300]
            try:
                with open("/tmp/dash_js.log", "a", encoding="utf-8") as fh:
                    fh.write("%s %s\n" % (time.strftime("%H:%M:%S"), msg))
            except OSError:
                pass
            self._send(200, "ok", "text/plain")
        elif path == "/quit":
            def _kill():
                time.sleep(0.4)
                subprocess.run(["pkill", "-f", "^bash /home/sleeper/kiosk\\.sh$"], check=False)
                time.sleep(0.3)
                subprocess.run(["pkill", "-x", "chromium"], check=False)
            threading.Thread(target=_kill, daemon=True).start()
            self._send(200, '{"ok": true}', "application/json; charset=utf-8")
        elif path in ("/", "/index.html"):
            self._send(200, render_page(), "text/html; charset=utf-8")
        else:
            self._send(404, "not found", "text/plain; charset=utf-8")

    def log_message(self, fmt, *args):
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-p", "--port", default=None, help="串口设备，默认自动找 /dev/ttyUSB*")
    ap.add_argument("-b", "--baud", type=int, default=115200)
    ap.add_argument("--http", type=int, default=8002, help="网页端口，默认 8002")
    args = ap.parse_args()

    port = pick_port(args.port)
    if not port:
        print("找不到串口设备（/dev/ttyUSB* 或 /dev/ttyACM*）", file=sys.stderr)
        print("检查：USB 线是否插在树莓派上、板子是否上电（有些线只供电不传数据）", file=sys.stderr)
        sys.exit(1)

    hist_load()
    update(port=port)
    threading.Thread(target=reader_loop, args=(port, args.baud), daemon=True).start()

    srv = ThreadingHTTPServer(("0.0.0.0", args.http), Handler)
    srv.daemon_threads = True
    print("[http] http://%s:%d/   JSON: /data" % ("<树莓派IP>", args.http), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n[exit] 收工")


if __name__ == "__main__":
    main()
