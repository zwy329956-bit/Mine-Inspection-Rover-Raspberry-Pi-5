#!/usr/bin/env python3
"""IMX219 摄像头 MJPEG 推流（给 HDMI 界面用，带数字变焦）

    http://<pi>:8001/cam.mjpg     多播 MJPEG 流（<img> 直接能吃）
    http://<pi>:8001/snap.jpg     单帧快照
    http://<pi>:8001/zoom?z=2.5   设置数字变焦倍数（1~8，中心裁切）
    http://<pi>:8001/             自带一个测试页（可点按钮调倍数）

变焦是传感器级裁切（libcamera 的 ScalerCrop），不是把画面放大糊掉：
裁切区仍由 ISP 缩放输出，所以视野收窄、单位像素覆盖的实际面积变小。

依赖：树莓派自带的 picamera2 + libcamera，不需要额外装东西。
"""
import io
import os
import subprocess
import threading
import time
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from picamera2 import Picamera2
from picamera2.encoders import JpegEncoder
from picamera2.outputs import FileOutput

PORT = 8001
SIZE = (1280, 720)     # 16:9，和侧视对齐
FPS = 30
QUALITY = 80
EXPOSURE_EV = 1.5      # 曝光补偿，室内暗的时候往上调（0~4）
SHARPNESS = 2.0        # 裂缝检测要锐一点
ZOOM_DEFAULT = 2.0     # 默认 2 倍（等效收窄视野），可按 1~8 调

BOUNDARY = b"--frame\r\nContent-Type: image/jpeg\r\n"

VIDEO_CFG = None                 # 视频模式配置，拍完静态照要切回来
CAPTURE_LOCK = threading.Lock()  # 拍照期间独占摄像头
SNAP_DIR = os.path.expanduser("~/snaps")   # 全分辨率照片落盘目录

PAGE_HTML = """<!doctype html><meta charset=utf-8>
<title>IMX219 摄像头</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
html,body{margin:0;height:100%;overflow:hidden;
  background:#05070c url("/bg.png") center center / cover no-repeat;
  font-family:system-ui,-apple-system,"Noto Sans SC",sans-serif;color:#e6edf7}
#stage{position:fixed;inset:0;display:flex;align-items:center;justify-content:center;
  background:transparent}
#stage img{width:100%;height:100%;object-fit:contain;display:block}
#stage img.mode-cover{object-fit:cover}
#back{position:fixed;left:14px;bottom:14px;z-index:9;height:34px;padding:0 14px;border-radius:9px;background:rgba(17,26,44,.92);color:#dbe6f5;border:1px solid #2c3a52;font-size:13px;cursor:pointer;backdrop-filter:blur(6px)}
#stage img.mode-fill{object-fit:fill}
#hud{position:fixed;left:0;right:0;top:0;display:flex;align-items:center;gap:10px;
  padding:10px 14px;font-size:14px;transition:opacity .35s;
  background:linear-gradient(180deg,rgba(5,7,12,.88),rgba(5,7,12,0))}
#hud.hide{opacity:0;pointer-events:none}
.tag{font-weight:600;letter-spacing:.3px}
.dim{color:#8b9bb4}
#dot{width:8px;height:8px;border-radius:50%;background:#3ddc97;box-shadow:0 0 8px #3ddc97}
button{background:#1b2434;color:#dbe6f5;border:1px solid #2c3a52;border-radius:8px;
  padding:6px 10px;font-size:13px;cursor:pointer}
button:hover{background:#243147}
button.on{background:#0f7a5a;border-color:#129a72;color:#eafff7}
</style>
<div id="stage"><img id="v" src="/cam.mjpg" alt=""></div>
<button id="back" onclick="location.href='http://localhost:8002/show?to=dash'">↩ 传感器仪表板</button>
<div id="hud">
  <span id="dot"></span><span class="tag">IMX219</span>
  <span class="dim">{{W}}x{{H}} · {{FPS}}fps · <span id="z">{{ZOOM}}</span>×</span>
  <span style="flex:1"></span>
  <span id="zs">{{BTNS}}</span>
  <button id="fitb" onclick="cycleFit()">适应</button>
</div>
<script>
var hud=document.getElementById("hud"),t;
function poke(){hud.classList.remove("hide");clearTimeout(t);
  t=setTimeout(function(){hud.classList.add("hide")},3500)}
addEventListener("mousemove",poke);addEventListener("keydown",poke);poke();
function setZ(z){fetch("/zoom?z="+z).then(function(r){return r.json()}).then(function(j){
  document.getElementById("z").textContent=j.zoom.toFixed(2);
  document.querySelectorAll("#zs button").forEach(function(b){
    b.classList.toggle("on",parseFloat(b.getAttribute("data-z"))===j.zoom)})})}
var MODES=["contain","cover","fill"],MLABEL={contain:"适应",cover:"铺满",fill:"拉伸"};
var mi=parseInt(localStorage.getItem("fitmode")||"0",10);
if(!(mi>=0&&mi<MODES.length))mi=0;
function applyFit(){var im=document.getElementById("v"),b=document.getElementById("fitb");
  im.className="mode-"+MODES[mi];
  if(b)b.textContent=MLABEL[MODES[mi]];
  try{localStorage.setItem("fitmode",mi)}catch(e){}}
function cycleFit(){mi=(mi+1)%MODES.length;applyFit();poke()}
applyFit();
var _v=document.getElementById("v"),_last=-1,_stall=0;
setInterval(function(){
  fetch("/stats.json",{cache:"no-store"}).then(function(r){return r.json()}).then(function(j){
    if(j.frames===_last){_stall++;}else{_stall=0;}
    _last=j.frames;
    if(!j.ok||_stall>=2){_stall=0;_v.src="/cam.mjpg?t="+Date.now();}
  }).catch(function(){_v.src="/cam.mjpg?t="+Date.now();});
},2500);
addEventListener("dblclick",cycleFit);
addEventListener("keydown",function(e){if(e.key==="f"||e.key==="F")cycleFit()});
</script>
"""


zoom_now = ZOOM_DEFAULT
zoom_lock = threading.Lock()
picam_global = None
sensor_rect = (0, 0, 3280, 2464)


LAST_FRAME = [0.0]   # 最后一个 MJPEG 帧的时间戳（看门狗用）


class Broadcaster(io.BufferedIOBase):
    """把编码器吐出来的每一帧 JPEG 广播给所有 HTTP 客户端。"""

    def __init__(self):
        self.frame = None
        self.cond = threading.Condition()
        self.seq = 0

    def write(self, buf):
        with self.cond:
            self.frame = bytes(buf)
            self.seq += 1
            LAST_FRAME[0] = time.time()
            self.cond.notify_all()


out = Broadcaster()


def apply_zoom(z):
    """按倍数在传感器上做中心裁切，返回真正生效的倍数。"""
    global zoom_now
    z = max(1.0, min(8.0, float(z)))
    x, y, w, h = sensor_rect
    cw, ch = max(2, int(w / z)), max(2, int(h / z))
    cx = x + (w - cw) // 2
    cy = y + (h - ch) // 2
    try:
        picam_global.set_controls({"ScalerCrop": (cx, cy, cw, ch)})
    except Exception as e:
        print("set ScalerCrop failed:", e, file=sys.stderr)
        return zoom_now
    with zoom_lock:
        zoom_now = z
    print(f"zoom -> {z:.2f}x  crop {cw}x{ch}+{cx}+{cy}", flush=True)
    return z


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, fmt, *args):
        pass

    def _head(self, code, ctype, extra=None, length=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.send_header("Access-Control-Allow-Origin", "*")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def _json(self, s):
        body = s.encode()
        self._head(200, "application/json", length=len(body))
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        path = u.path
        if path == "/cam.mjpg":
            self._head(200, "multipart/x-mixed-replace; boundary=frame", {"Pragma": "no-cache"})
            last = -1
            try:
                while True:
                    with out.cond:
                        if out.seq == last:
                            out.cond.wait(2.0)
                        frame, last = out.frame, out.seq
                    if not frame:
                        continue
                    self.wfile.write(BOUNDARY)
                    self.wfile.write(b"Content-Length: %d\r\n\r\n" % len(frame))
                    self.wfile.write(frame)
                    self.wfile.write(b"\r\n")
            except (BrokenPipeError, ConnectionResetError):
                return
        elif path == "/bg.png":
            try:
                with open(os.path.expanduser("~/assets/ui_cam_bg_1920x1080.png"), "rb") as fh:
                    data = fh.read()
                self._head(200, "image/png", {"Cache-Control": "max-age=86400"})
                self.wfile.write(data)
            except OSError:
                self.send_response(404)
                self.end_headers()
        elif path.startswith("/snaps/"):
            nm = os.path.basename(path[len("/snaps/"):])
            fp = os.path.join(SNAP_DIR, nm)
            try:
                data = io.open(fp, "rb").read()
                self._head(200, "image/jpeg", length=len(data))
                self.wfile.write(data)
            except OSError:
                self.send_error(404, "no such snap")
        elif path == "/snap.jpg":
            with out.cond:
                frame = out.frame
            if not frame:
                self.send_error(503, "no frame yet")
                return
            self._head(200, "image/jpeg", length=len(frame))
            self.wfile.write(frame)
        elif path == "/snap_full":
            # 全分辨率静态照（默认 3280x2464），给裂缝检测用。
            # 做法：停编码器 → 切到静态模式抓一帧 → 切回视频模式 → 重启编码器，
            # 全程持锁；流会冻结约 1~2 秒（看门狗阈值 6 秒，不会误杀）。
            q = parse_qs(u.query)
            want_w = int(q.get("w", ["3280"])[0])
            want_h = int(q.get("h", ["2464"])[0])
            want_w = max(640, min(3280, want_w))
            want_h = max(480, min(2464, want_h))
            name = "snap_%d.jpg" % int(time.time() * 1000)
            path_out = os.path.join(SNAP_DIR, name)
            got = None
            with CAPTURE_LOCK:
                try:
                    os.makedirs(SNAP_DIR, exist_ok=True)
                    try:
                        picam_global.stop_encoder()
                    except Exception:
                        pass
                    still = picam_global.create_still_configuration(
                        main={"size": (want_w, want_h), "format": "RGB888"})
                    req = picam_global.switch_mode_and_capture_request(still)
                    arr = req.make_array("main")
                    req.release()
                    bgr = arr[:, :, ::-1]
                    try:
                        import cv2 as _cv2
                        _cv2.imwrite(path_out, bgr, [int(_cv2.IMWRITE_JPEG_QUALITY), 92])
                    except Exception:
                        from PIL import Image
                        Image.fromarray(arr).save(path_out, quality=92)
                    got = arr.shape
                finally:
                    # 无论成败都要切回视频模式，否则 MJPEG 流就废了
                    try:
                        if VIDEO_CFG is not None:
                            picam_global.switch_mode(VIDEO_CFG)
                    except Exception as exc:
                        print("restore video mode failed:", exc, file=sys.stderr)
                    try:
                        picam_global.start_encoder(JpegEncoder(q=QUALITY), FileOutput(out))
                    except Exception as exc:
                        print("restart encoder failed:", exc, file=sys.stderr)
                    LAST_FRAME[0] = time.time()
            if got is None:
                self._json('{"ok": false, "error": "capture failed"}')
                return
            n = os.path.getsize(path_out) if os.path.exists(path_out) else 0
            self._json('{"ok": true, "name": "%s", "path": "%s", "w": %d, "h": %d, "bytes": %d}'
                       % (name, path_out, got[1], got[0], n))
        elif path == "/zoom":
            q = parse_qs(u.query)
            if "z" in q:
                got = apply_zoom(q["z"][0])
                self._json('{"zoom": %.2f}' % got)
            else:
                self._json('{"zoom": %.2f}' % zoom_now)
        elif path == "/stats.json":
            age = time.time() - LAST_FRAME[0] if LAST_FRAME[0] else 999.0
            self._json('{"ok": %s, "frames": %d, "age": %.2f, "zoom": %.2f}'
                       % ("true" if age < 5.0 else "false", out.seq, age, zoom_now))
        elif path == "/state.json":
            self._json('{"zoom": %.2f, "size": [%d, %d], "fps": %d}'
                       % (zoom_now, SIZE[0], SIZE[1], FPS))
        elif path == "/exit":
            # 关掉 kiosk（chromium），回到树莓派桌面
            subprocess.Popen(["pkill", "-x", "chromium"])
            self._json('{"ok": true, "action": "exit"}')
        elif path == "/launch":
            # 从桌面一键把雷达界面拉起来（等同执行 ~/ui_map.sh）
            env = dict(os.environ, DISPLAY=os.environ.get("DISPLAY", ":0"))
            subprocess.Popen(["/bin/bash", "/home/sleeper/ui_map.sh"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True, env=env)
            self._json('{"ok": true, "action": "launch"}')
        else:
            btns = "".join(
                '<button data-z="%s" onclick="setZ(%s)">%sx</button>'
                % (z, z, z) for z in (1, 1.5, 2, 3, 4, 6))
            body = (PAGE_HTML
                    .replace("{{W}}", str(SIZE[0]))
                    .replace("{{H}}", str(SIZE[1]))
                    .replace("{{FPS}}", str(FPS))
                    .replace("{{ZOOM}}", "%.2f" % zoom_now)
                    .replace("{{BTNS}}", btns))
            body = body.encode()
            self._head(200, "text/html; charset=utf-8", length=len(body))
            self.wfile.write(body)


def main():
    global picam_global, sensor_rect, VIDEO_CFG

    picam = Picamera2()
    picam_global = picam
    cfg = picam.create_video_configuration(
        main={"size": SIZE, "format": "RGB888"}, buffer_count=4)
    picam.configure(cfg)
    VIDEO_CFG = cfg
    picam.start()

    # 传感器可裁切的最大范围（ScalerCrop 的上限）
    try:
        lo, hi, _ = picam.camera_controls["ScalerCrop"]
        sensor_rect = tuple(int(v) for v in hi)
    except Exception as e:
        print("ScalerCrop max unknown:", e, file=sys.stderr)
    print(f"sensor scaler rect: {sensor_rect}", flush=True)

    try:
        picam.set_controls({"FrameDurationLimits": (int(1e6 // FPS), int(1e6 // FPS))})
    except Exception as e:  # 老版本控制项名字不同，忽略即可
        print("frame limit not set:", e, file=sys.stderr)
    # 室内偏暗，自动曝光再往上加一档，不然画面几乎全黑
    try:
        picam.set_controls({"AeEnable": True, "ExposureValue": EXPOSURE_EV})
    except Exception as e:
        print("exposure not set:", e, file=sys.stderr)
    try:
        picam.set_controls({"Sharpness": SHARPNESS})
    except Exception as e:
        print("sharpness not set:", e, file=sys.stderr)

    time.sleep(1.0)
    apply_zoom(ZOOM_DEFAULT)
    picam.start_encoder(JpegEncoder(q=QUALITY), FileOutput(out))
    print(f"serving http://0.0.0.0:{PORT}/cam.mjpg  {SIZE[0]}x{SIZE[1]} @{FPS}fps "
          f"q{QUALITY} zoom {zoom_now:.2f}x", flush=True)

    def _watchdog():
        # IMX219 排线接触不良时，管线会静默死掉（只打一行 pipeline_base 报错），
        # 后面一帧都不再出。这里发现超过 6 秒没新帧就退出，让 systemd 重启进程重建管线。
        while True:
            time.sleep(2.0)
            if not LAST_FRAME[0]:
                continue
            age = time.time() - LAST_FRAME[0]
            if age > 6.0:
                print(f"[watchdog] {age:.1f}s 没有新帧，退出以重建摄像头管线", flush=True)
                os._exit(3)

    threading.Thread(target=_watchdog, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
