#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""裂缝缺陷服务（树莓派，端口 8003）

职责：
  /capture        调 8001 拍全分辨率照片 → 裂缝分割 → 画框 → 存库 → 返回 JSON
  /api/alert      仪表板轮询：有未确认的新缺陷就返回它（用于 HDMI 弹大图）
  /api/ack?id=    仪表板显示过之后确认，避免重复弹
  /api/list       缺陷列表
  /api/delete     删除（连同图片文件）
  /gallery        图墙页面（可删除）
  /shots/<name>   图片静态服务

依赖：只用标准库 + 已有的 cv2 / numpy / crack_detect.py
"""
import json
import os
import sqlite3
import subprocess
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import cv2
import numpy as np

import crack_detect
try:
    import report_page            # 报告页模块（T10，另一个会话在写；没部署时先降级）
except ImportError:
    report_page = None

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = 8003
CAM = "http://127.0.0.1:8001"      # cam_stream
SENSOR = "http://127.0.0.1:8002"   # sensor_reader
DB = os.path.expanduser("~/defects.db")
SHOT_DIR = os.path.expanduser("~/defects")
COUNTS_PER_M = float(os.environ.get("COUNTS_PER_M", "8860"))   # 与 odom_env.sh 实测标定一致（2.03m 复核误差 0.8%）
IMG_W, IMG_H = 320, 240            # 检测分辨率
USB_DEV = "/dev/video0"             # 车头左侧 45° 的 USB 相机（拍侧壁）
SIDE_DIST_MM = 300                 # 侧壁到相机的大致距离，用来估宽度
USB_STREAM_URL = os.environ.get("USB_STREAM_URL", "http://127.0.0.1:8007/stream")  # 另一个会话的 crack_service 独占 /dev/video0，这里从它的 MJPEG 流取帧

# ---------------- 语音播报（T7） ----------------
VOICE_DIR = os.path.expanduser("~/voice")
AUDIO_DEV = os.environ.get("AUDIO_DEV", "plughw:0,0")
SPEAK_ON_DETECT = os.environ.get("SPEAK_ON_DETECT", "1") == "1"
VOICES = {
    "start": "开始巡检，请稍候",
    "enter": "进入巷道，注意安全",
    "crack": "检测到裂缝，已记录",
    "turn": "到达巷道尽头，准备返回",
    "done": "巡检结束，请查看报告",
    "stop": "已停车",
}
_speak_lock = threading.Lock()
_speak_state = {"playing": None, "n": 0}


def _has_sink():
    """PipeWire 里有没有可用输出（xrandr 重配后 sink 会消失）"""
    try:
        r = subprocess.run(["wpctl", "inspect", "@DEFAULT_AUDIO_SINK@"],
                           env=_audio_env(), timeout=6,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return r.returncode == 0
    except Exception:
        return False


def _ensure_sink():
    """没 sink 就执行 hdmi-audio-fix.sh（另一会话写的自愈脚本，需要 sudo -n）"""
    if _has_sink():
        return True
    try:
        subprocess.run(["sudo", "-n", "/usr/local/bin/hdmi-audio-fix.sh"],
                       env=_audio_env(), timeout=40,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass
    return _has_sink()


def _ensure_volume(level="1.5"):
    try:
        subprocess.run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", level],
                       env=_audio_env(), timeout=6,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def _audio_env():
    """systemd 服务里没有 XDG_RUNTIME_DIR，PipeWire 需要它"""
    env = dict(os.environ)
    if "XDG_RUNTIME_DIR" not in env:
        env["XDG_RUNTIME_DIR"] = "/run/user/%d" % os.getuid()
    return env


def speak(key):
    """阻塞播放，调用方放在线程里"""
    path = os.path.join(VOICE_DIR, key + ".wav")
    if not os.path.exists(path):
        return False
    with _speak_lock:
        _speak_state["playing"] = key
        ok = False
        try:
            _ensure_sink()          # 没输出设备先自愈（屏幕音量 20% 时也要能听见，故设 150%）
            _ensure_volume("1.5")
            # 优先 PipeWire：另一会话验证过 ALSA hw 只认 IEC958 子帧，pw-play 才稳
            for cmd in (["pw-play", path], ["aplay", "-q", "-D", AUDIO_DEV, path]):
                try:
                    r = subprocess.run(cmd, timeout=25, check=False, env=_audio_env(),
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    if r.returncode == 0:
                        ok = True
                        break
                except Exception:
                    continue
        finally:
            _speak_state["playing"] = None
            _speak_state["n"] += 1
    return ok


def speak_async(key):
    threading.Thread(target=speak, args=(key,), daemon=True).start()

HFOV_DEG = 62.2                    # IMX219 默认镜头水平视场

os.makedirs(SHOT_DIR, exist_ok=True)
_lock = threading.Lock()
_mileage = {"m": 0.0, "t": time.time()}
_last_dist = {"mm": 0}


# ---------------- 数据库 ----------------
def db():
    c = sqlite3.connect(DB, timeout=5)
    c.row_factory = sqlite3.Row
    return c


def init_db():
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS defects(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts REAL NOT NULL,
            mileage_m REAL,
            width_mm REAL,
            conf REAL,
            pixels INTEGER,
            dist_mm INTEGER,
            raw TEXT,
            annot TEXT,
            note TEXT,
            acked INTEGER DEFAULT 0)""")
        c.execute("CREATE INDEX IF NOT EXISTS i_ts ON defects(ts)")


# ---------------- 里程积分 ----------------
def mileage_loop():
    last = time.time()
    while True:
        time.sleep(0.5)
        now = time.time()
        dt = now - last
        last = now
        try:
            with urllib.request.urlopen(SENSOR + "/data", timeout=1.0) as r:
                d = json.loads(r.read().decode())
            vl = float(d.get("vl") or 0)
            vr = float(d.get("vr") or 0)
            if d.get("dist_mm"):
                _last_dist["mm"] = int(d["dist_mm"])
            _mileage["m"] += ((vl + vr) / 2.0) * dt / COUNTS_PER_M
            _mileage["t"] = now
        except Exception:
            pass


# ---------------- 拍照 + 检测 ----------------
def cam_snap(w=3280, h=2464):
    with urllib.request.urlopen("%s/snap_full?w=%d&h=%d" % (CAM, w, h), timeout=25) as r:
        j = json.loads(r.read().decode())
    if not j.get("ok"):
        raise RuntimeError("cam snap failed: %s" % j)
    with urllib.request.urlopen("%s/snaps/%s" % (CAM, j["name"]), timeout=20) as r:
        data = r.read()
    arr = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    return j["name"], arr


def _jpeg_from_stream(url=USB_STREAM_URL, timeout=8):
    """从 MJPEG 流里切出第一张完整 JPEG（不落盘）"""
    req = urllib.request.Request(url, headers={"User-Agent": "defect-service"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        buf = b""
        while len(buf) < 6 * 1024 * 1024:
            chunk = resp.read(16384)
            if not chunk:
                break
            buf += chunk
            a = buf.find(b"\xff\xd8")
            if a >= 0:
                b = buf.find(b"\xff\xd9", a + 2)
                if b > 0:
                    return buf[a:b + 2]
    raise RuntimeError("no jpeg frame in stream")


def usb_snap():
    """抓一帧 USB 相机：优先直连，设备被占就从 crack_service 的 MJPEG 流里取"""
    tmp = os.path.join(SHOT_DIR, "usb_%d.jpg" % int(time.time() * 1000))
    try:
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error",
                        "-f", "v4l2", "-i", USB_DEV, "-frames:v", "1", "-y", tmp],
                       timeout=10, check=True)
    except Exception:
        with open(tmp, "wb") as fh:
            fh.write(_jpeg_from_stream())
    arr = cv2.imdecode(np.fromfile(tmp, dtype=np.uint8), cv2.IMREAD_COLOR)
    if arr is None:
        raise RuntimeError("usb decode failed")
    return tmp, arr


def dist_mm():
    return _last_dist["mm"] if _last_dist["mm"] > 0 else 500


def mm_per_px_full(full_w, d_mm):
    """整幅宽度对应的实际毫米数 / 像素数"""
    cover = 2.0 * d_mm * np.tan(np.deg2rad(HFOV_DEG / 2.0))
    return cover / float(full_w)


def annotate(full_bgr, blobs, scale, mm_px_full):
    out = full_bgr.copy()
    for b in blobs:
        x, y, w, h = [int(round(v * scale)) for v in b["bbox"]]
        cv2.rectangle(out, (x, y), (x + w, y + h), (0, 0, 255), 4)
        txt = "W %.1fmm  C %.2f" % (b.get("width_mm", 0) or 0, b.get("conf", 0))
        cv2.rectangle(out, (x, max(0, y - 34)), (x + 300, y), (0, 0, 255), -1)
        cv2.putText(out, txt, (x + 6, max(24, y - 8)), cv2.FONT_HERSHEY_SIMPLEX,
                    0.85, (255, 255, 255), 2, cv2.LINE_AA)
    # 顶部摘要条
    bar = "DEFECT %d  scale %.2f mm/px" % (len(blobs), mm_px_full)
    cv2.rectangle(out, (0, 0), (min(out.shape[1], 900), 46), (20, 20, 28), -1)
    cv2.putText(out, bar, (12, 32), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (90, 220, 255), 2, cv2.LINE_AA)
    return out


def capture(note="", d_override=None, cam="top", quiet=False):
    t0 = time.time()
    if cam == "side":
        usb_path, full = usb_snap()
        name = os.path.basename(usb_path)
        d = SIDE_DIST_MM
    else:
        name, full = cam_snap()
        d = int(d_override) if d_override else dist_mm()
    if full is None:
        raise RuntimeError("decode full image failed")
    gray = cv2.cvtColor(full, cv2.COLOR_BGR2GRAY)
    small = cv2.resize(gray, (IMG_W, IMG_H), interpolation=cv2.INTER_AREA)
    try:
        import crack_lite
        res = crack_lite.detect_image(full, d, HFOV_DEG)
    except Exception as _e:
        prob = crack_detect.infer(small)
        cover_mm = 2.0 * d * np.tan(np.deg2rad(HFOV_DEG / 2.0))
        mm_small = cover_mm / IMG_W
        res = crack_detect.analyse(prob, mm_small)

    ts = time.time()
    stem = time.strftime("%Y%m%d_%H%M%S") + "_%03d" % (int((ts % 1) * 1000))
    raw_p = os.path.join(SHOT_DIR, stem + "_raw.jpg")
    ann_p = os.path.join(SHOT_DIR, stem + "_annot.jpg")
    cv2.imwrite(raw_p, full, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
    scale = 1.0 if res.get("coord") == "full" else full.shape[1] / float(IMG_W)
    wide = max([b.get("width_mm", 0) or 0 for b in res["blobs"]] or [0])
    if res["blobs"]:
        cv2.imwrite(ann_p, annotate(full, res["blobs"], scale, mm_per_px_full(full.shape[1], d)),
                    [int(cv2.IMWRITE_JPEG_QUALITY), 88])
    else:
        cv2.imwrite(ann_p, full, [int(cv2.IMWRITE_JPEG_QUALITY), 85])

    with _lock, db() as c:
        cur = c.execute("""INSERT INTO defects(ts, mileage_m, width_mm, conf, pixels, dist_mm,
                           raw, annot, note, acked) VALUES(?,?,?,?,?,?,?,?,?,0)""",
                        (ts, round(_mileage["m"], 2), round(wide, 2),
                         round(max([b["conf"] for b in res["blobs"]] or [0]), 3),
                         res["pixels"], d, os.path.basename(raw_p), os.path.basename(ann_p), (cam + " " + note).strip()))
        rid = cur.lastrowid
    if res["found"] and SPEAK_ON_DETECT and not quiet:
        speak_async("crack")

    return {
        "id": rid, "ok": True, "found": res["found"], "blobs": len(res["blobs"]),
        "width_mm": round(wide, 2), "dist_mm": d, "pixels": res["pixels"],
        "ratio": res["ratio"], "ms": int((time.time() - t0) * 1000),
        "mileage_m": round(_mileage["m"], 2),
        "url_annot": "/shots/" + os.path.basename(ann_p),
        "url_raw": "/shots/" + os.path.basename(raw_p),
        "cam_name": name,
    }


# ---------------- 页面 ----------------
GALLERY = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>缺陷图墙</title><style>
:root{--bg:#070a12;--card:#101726;--line:#1e2a42;--fg:#dbe6f5;--dim:#8ea3bf;--red:#ef4444;--cyan:#22d3ee}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(circle at 50% 0%,#0d1728,#070a12 60%);color:var(--fg);
font:14px/1.5 "Noto Sans CJK SC",system-ui;padding:18px 22px}
h1{font-size:20px;margin:0 0 4px;letter-spacing:.5px} .sub{color:var(--dim);font-size:13px;margin-bottom:16px}
.bar{display:flex;gap:10px;align-items:center;margin-bottom:14px}
button{background:#16233a;color:var(--fg);border:1px solid var(--line);border-radius:9px;padding:7px 14px;cursor:pointer}
button:hover{border-color:var(--cyan)} button.del{border-color:#503;color:#ffb4b4}
button.del:hover{background:#3a1620;border-color:var(--red)}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:14px}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;overflow:hidden}
.card .im{width:100%;aspect-ratio:4/3;object-fit:cover;display:block;background:#04060b;cursor:zoom-in}
.card .meta{padding:10px 12px;font-size:12.5px;color:var(--dim);display:flex;justify-content:space-between;gap:8px}
.card .meta b{color:var(--fg);font-weight:600}
.badge{background:#2a1219;color:#ff8f8f;border:1px solid #5a2230;border-radius:8px;padding:1px 8px}
#view{position:fixed;inset:0;background:#000d;display:none;align-items:center;justify-content:center;z-index:9}
#view img{max-width:96vw;max-height:92vh;box-shadow:0 10px 40px #000}
</style><link rel="stylesheet" href="http://127.0.0.1:8015/guizang-midnight.css?v=14"><script src="http://127.0.0.1:8015/lunqu-claude-plugin.js?v=14"></script><style id="hc-gallery">body{padding:10px 14px!important;}h1{font-size:16px!important;margin:0 0 2px!important;color:var(--ink)!important;}.sub,.sub-note{color:var(--muted)!important;font-weight:700!important;font-size:12.5px!important;margin-bottom:8px!important;}.bar{margin-bottom:10px!important;flex-wrap:wrap;}.bar button{padding:5px 12px!important;font-size:12.5px!important;}.grid{grid-template-columns:repeat(auto-fill,minmax(250px,1fr))!important;gap:10px!important;}.card .meta{color:var(--muted)!important;font-weight:700!important;font-size:12.5px!important;background:var(--surface)!important;border-top:2px solid var(--line)!important;}.card .meta b{color:var(--ink)!important;font-size:14px!important;font-weight:800!important;}.cam-tag{color:var(--accent)!important;font-weight:800!important;}button.del{background:var(--bad-bg)!important;color:var(--bad-fg)!important;border:2px solid var(--bad-fg)!important;font-weight:800!important;}</style></head><body>
<h1>缺陷图墙</h1>
<div class="sub" id="sum">加载中…</div>
<div class="bar">
  <button onclick="load()">刷新</button>
  <button onclick="location.href='/report'">巡检报告</button>
  <button onclick="location.href='http://localhost:8002/'">← 仪表板</button>
  <span class="sub-note">点图片看大图 · 每张可单独删除</span>
</div>
<div class="grid" id="g"></div>
<div id="view" onclick="this.style.display='none'"><img id="vi" src=""></div>
<script>
function esc(s){return (s||'').replace(/[<>&]/g,c=>({'<':'&lt;','>':'&gt;','&':'&amp;'}[c]))}
async function load(){
  const r = await (await fetch('/api/list?limit=200')).json();
  document.getElementById('sum').textContent = '共 ' + r.total + ' 条 · 显示最近 ' + r.rows.length + ' 条';
  const g = document.getElementById('g');
  g.innerHTML = r.rows.map(d=>`
    <div class="card" data-id="${d.id}">
      <img class="im" src="/shots/${d.annot}" loading="lazy" onclick="zoom('/shots/${d.annot}')">
      <div class="meta">
        <div><b>${d.width_mm} mm</b> · 置信 ${d.conf} · 里程 ${d.mileage_m} m<br><span class="cam-tag">${(d.note||'').split(' ')[0]==='side'?'侧壁':'顶板'}</span> · 
        <span>${new Date(d.ts*1000).toLocaleString('zh-CN',{hour12:false})}</span></div>
        <button class="del" onclick="del(${d.id})">删除</button>
      </div>
    </div>`).join('') || '<div class="sub-note">还没有缺陷记录</div>';
}
function zoom(u){document.getElementById('vi').src=u;document.getElementById('view').style.display='flex'}
async function del(id){
  if(!confirm('删除这条记录和图片？')) return;
  await fetch('/api/delete?id='+id, {method:'POST'});
  load();
}
load(); setInterval(load, 10000);
</script></body></html>"""


# ---------------- 报告页（T10） ----------------
REPORT_HELP = "GET /report?batch=0|all=1|since=<epoch>&until=<epoch>；/report.pdf 同参数导出 A4 PDF"


def report_args(q):
    """/report 与 /report.pdf 共用同一套查询参数"""
    def num(name):
        try:
            return float(q.get(name, [""])[0])
        except (TypeError, ValueError):
            return None
    return {
        "batch": int(num("batch") or 0),
        "all_": (q.get("all", ["0"])[0] or "").lower() in ("1", "true", "yes"),
        "since": num("since"),
        "until": num("until"),
    }


def report_pdf(rep):
    """用 chromium 无头打印把报告页转成 A4 PDF（同机 8003 取图）"""
    import shutil
    import tempfile
    chrome = shutil.which("chromium") or shutil.which("chromium-browser") or "/usr/bin/chromium"
    htm = report_page.render(rep, base="http://127.0.0.1:%d/" % PORT)
    d = tempfile.mkdtemp(prefix="report_")
    try:
        hp = os.path.join(d, "report.html")
        pdf = os.path.join(d, "report.pdf")
        with open(hp, "w", encoding="utf-8") as fh:
            fh.write(htm)
        cmd = [chrome, "--headless=new", "--disable-gpu", "--no-first-run",
               "--no-default-browser-check", "--user-data-dir=" + os.path.join(d, "profile"),
               "--virtual-time-budget=15000", "--no-pdf-header-footer",
               "--print-to-pdf=" + pdf, "file://" + hp]
        r = subprocess.run(cmd, timeout=90, capture_output=True)
        if not os.path.exists(pdf) or os.path.getsize(pdf) < 1000:
            raise RuntimeError("chromium 没生成 PDF：%s" % (r.stderr[-300:].decode("utf-8", "replace")))
        with open(pdf, "rb") as fh:
            return fh.read()
    finally:
        shutil.rmtree(d, ignore_errors=True)


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "defect/1.0"

    def log_message(self, fmt, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def do_POST(self):
        self.do_GET()

    def do_GET(self):
        u = urlparse(self.path)
        path = u.path
        q = parse_qs(u.query)
        try:
            if path == "/speak":
                key = q.get("key", [""])[0]
                if key not in VOICES:
                    return self._json({"ok": False, "error": "unknown key", "allow": list(VOICES)})
                speak_async(key)
                return self._json({"ok": True, "key": key})
            if path == "/health":
                self._json({"ok": True, "mileage_m": round(_mileage["m"], 2),
                            "counts_per_m": COUNTS_PER_M})
            elif path == "/capture":
                note = q.get("note", [""])[0]
                d = q.get("dist", [None])[0]
                cam = q.get("cam", ["top"])[0]
                quiet = (q.get("quiet", ["0"])[0] or "").lower() in ("1", "true", "yes")
                self._json(capture(note, d, cam, quiet))
            elif path == "/api/alert":
                with db() as c:
                    row = c.execute("SELECT * FROM defects WHERE acked=0 ORDER BY id DESC LIMIT 1").fetchone()
                if not row:
                    self._json({"alert": None})
                else:
                    self._json({"alert": {
                        "id": row["id"], "ts": row["ts"], "width_mm": row["width_mm"],
                        "conf": row["conf"], "mileage_m": row["mileage_m"], "dist_mm": row["dist_mm"],
                        "url_annot": shot_url(row["annot"]), "url_raw": shot_url(row["raw"]),
                    }})
            elif path == "/api/ack":
                rid = int(q.get("id", ["0"])[0])
                with db() as c:
                    c.execute("UPDATE defects SET acked=1 WHERE id=?", (rid,))
                self._json({"ok": True, "id": rid})
            elif path == "/api/list":
                limit = max(1, min(500, int(q.get("limit", ["50"])[0])))
                with db() as c:
                    total = c.execute("SELECT COUNT(*) c FROM defects").fetchone()["c"]
                    rows = [dict(r) for r in c.execute(
                        "SELECT * FROM defects ORDER BY id DESC LIMIT ?", (limit,)).fetchall()]
                self._json({"ok": True, "total": total, "rows": rows})
            elif path == "/api/delete":
                rid = int(q.get("id", ["0"])[0])
                with db() as c:
                    row = c.execute("SELECT raw, annot FROM defects WHERE id=?", (rid,)).fetchone()
                    c.execute("DELETE FROM defects WHERE id=?", (rid,))
                for f in (row["raw"], row["annot"]) if row else ():
                    try:
                        os.remove(os.path.join(SHOT_DIR, f))
                    except OSError:
                        pass
                self._json({"ok": True, "id": rid})
            elif path in ("/report", "/api/report", "/report.pdf"):
                if report_page is None:
                    self._json({"ok": False, "error": "report_page 模块未部署"}, 503)
                else:
                    rep = report_page.collect(DB, **report_args(q))
                    if path == "/api/report":
                        self._json({"ok": True, **rep})
                    elif path == "/report.pdf":
                        data = report_pdf(rep)
                        fname = "inspection_%s.pdf" % time.strftime("%Y%m%d_%H%M%S")
                        self._send(200, data, "application/pdf",
                                   {"Content-Disposition":
                                    'attachment; filename="%s"' % fname})
                    else:
                        self._send(200, report_page.render(rep),
                                   "text/html; charset=utf-8")
            elif path == "/gallery":
                self._send(200, GALLERY, "text/html; charset=utf-8")
            elif path.startswith("/shots/"):
                nm = os.path.basename(path[len("/shots/"):])
                fp = os.path.join(SHOT_DIR, nm)
                if not nm or not os.path.exists(fp):
                    self.send_error(404, "no such shot")
                    return
                data = open(fp, "rb").read()
                self._send(200, data, "image/jpeg")
            elif path in ("/", "/index.html"):
                self._send(200, GALLERY, "text/html; charset=utf-8")
            elif path == "/usb":
                self._json({"usage": "GET /capture?note=&dist= ; see README"})
            else:
                self.send_error(404, "not found")
        except Exception as exc:
            import traceback
            traceback.print_exc()
            self._json({"ok": False, "error": str(exc)}, 500)


def main():
    init_db()
    threading.Thread(target=mileage_loop, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), H)
    srv.daemon_threads = True
    print("defect service on :%d  db=%s  shots=%s" % (PORT, DB, SHOT_DIR), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
