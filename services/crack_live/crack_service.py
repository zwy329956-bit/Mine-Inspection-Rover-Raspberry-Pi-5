# -*- coding: utf-8 -*-
"""裂缝检测服务（树莓派，端口 8007）—— 常驻取帧 + 连续检测 + MJPEG 流

- /            看板页（/stream 连续画面 + JSON 面板 + 标定）
- /stream      带标注的 MJPEG 流（约 10 fps）
- /crack.jpg   单帧标注图
- /crack.json  最新检测结果（含 fps/age）
- /calib?mm_per_px=..&warn_mm=..   标定
- /src?src=imx|usb                切相机
- /health
"""
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from crack_detect import detect, draw, detect_rois, draw_rois  # noqa: E402

PORT = 8007
SNAP_URL = "http://127.0.0.1:8001/snap.jpg"
STREAM_URL = "http://127.0.0.1:8001/cam.mjpg"
HERE = os.path.dirname(os.path.abspath(__file__))
CONF = os.path.join(HERE, "config.json")
TARGET_FPS = 10.0

LOCK = threading.Lock()
ST = dict(mm=0.0, warn_mm=0.5, src="usb", usb_dev="", err="", rois=[], roi_sens=1.6)
RAW = dict(jpg=None, t=0.0)          # 最新原始帧
OUT = dict(jpg=None, res=None, t=0.0)  # 最新标注帧 + 结果
FPS = dict(v=0.0)


# ---------- 配置 ----------
def load_conf():
    try:
        with open(CONF, "r", encoding="utf-8") as f:
            c = json.load(f)
        ST["mm"] = float(c.get("mm_per_px", 0) or 0)
        ST["warn_mm"] = float(c.get("warn_width_mm", 0.5) or 0.5)
        ST["src"] = (c.get("src") or "usb").lower()
        ST["rois"] = list(c.get("rois") or [])
        ST["roi_sens"] = float(c.get("roi_sens", 1.6) or 1.6)
    except Exception:
        pass


def save_conf():
    try:
        with open(CONF, "w", encoding="utf-8") as f:
            json.dump(dict(mm_per_px=ST["mm"], warn_width_mm=ST["warn_mm"], src=ST["src"],
                           rois=ST["rois"], roi_sens=ST["roi_sens"]),
                      f, ensure_ascii=False, indent=1)
    except Exception as e:
        print("save conf:", e, file=sys.stderr)


def find_usb_dev():
    try:
        out = subprocess.check_output(["v4l2-ctl", "--list-devices"], text=True,
                                      stderr=subprocess.DEVNULL, timeout=5)
    except Exception:
        return ""
    hit, cur = False, []
    for line in out.splitlines():
        if not line.startswith("\t") and line.strip():
            if hit and cur:
                return cur[0]
            hit = bool(re.search(r"webcam|microdia|usb", line, re.I))
            cur = []
        elif hit:
            m = re.search(r"/dev/video\d+", line)
            if m:
                cur.append(m.group(0))
    return cur[0] if hit and cur else ""


# ---------- 取帧 ----------
def split_jpeg(buf):
    """从字节流里切出若干完整 JPEG，返回 (frames, rest)"""
    frames = []
    while True:
        i = buf.find(b"\xff\xd8")
        if i < 0:
            return frames, b""
        j = buf.find(b"\xff\xd9", i + 2)
        if j < 0:
            return frames, buf[i:]
        frames.append(buf[i:j + 2])
        buf = buf[j + 2:]


class Grabber(threading.Thread):
    """常驻取帧：USB 用 ffmpeg 流，IMX219 用 8001 的 MJPEG"""

    def __init__(self):
        super().__init__(daemon=True)
        self.cur = None
        self.proc = None

    def stop_proc(self):
        if self.proc:
            try:
                self.proc.kill()
                self.proc.wait(timeout=2)
            except Exception:
                pass
            self.proc = None

    def pump_usb(self, dev):
        if self.proc is None:
            self.proc = subprocess.Popen(
                ["ffmpeg", "-nostdin", "-loglevel", "quiet", "-f", "v4l2",
                 "-input_format", "mjpeg", "-video_size", "1280x720",
                 "-framerate", "15", "-i", dev, "-c", "copy", "-f", "mjpeg", "pipe:1"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
            self.buf = b""
        chunk = self.proc.stdout.read(65536)
        if not chunk:
            raise RuntimeError("ffmpeg 无输出")
        self.buf += chunk
        frames, self.buf = split_jpeg(self.buf)
        if frames:
            RAW["jpg"] = frames[-1]
            RAW["t"] = time.time()

    def pump_http(self):
        if self.proc is None:
            self.proc = urllib.request.urlopen(STREAM_URL, timeout=6)
            self.buf = b""
        chunk = self.proc.read(65536)
        if not chunk:
            raise RuntimeError("8001 流断开")
        self.buf += chunk
        frames, self.buf = split_jpeg(self.buf)
        if frames:
            RAW["jpg"] = frames[-1]
            RAW["t"] = time.time()

    def run(self):
        while True:
            src = ST["src"]
            if src != self.cur:
                self.stop_proc()
                self.cur = src
                self.buf = b""
            try:
                if src == "usb":
                    dev = ST["usb_dev"] or find_usb_dev()
                    if not dev:
                        raise RuntimeError("没有找到 USB 摄像头")
                    ST["usb_dev"] = dev
                    self.pump_usb(dev)
                else:
                    self.pump_http()
            except Exception as e:
                ST["err"] = "%s: %s" % (src, e)
                self.stop_proc()
                time.sleep(1.0)
            else:
                ST["err"] = ""


class Detector(threading.Thread):
    """常驻检测：有新帧就处理，产出标注帧"""

    def __init__(self):
        super().__init__(daemon=True)
        self.seen = 0.0
        self.last_t = 0.0

    def run(self):
        while True:
            t = RAW["t"]
            if not RAW["jpg"] or t <= self.seen:
                time.sleep(0.01)
                continue
            self.seen = t
            t0 = time.time()
            try:
                img = cv2.imdecode(np.frombuffer(RAW["jpg"], np.uint8), cv2.IMREAD_COLOR)
                if img is None:
                    raise RuntimeError("decode fail")
                rois = list(ST["rois"])
                if rois:
                    rr = detect_rois(img, rois, mm_per_px=ST["mm"],
                                     warn_width_mm=ST["warn_mm"], sens=ST["roi_sens"])
                    res = dict(n=sum(1 for c in rr if c["found"]),
                               cracks=[dict(id=c["name"], L=c["L"], W=c["W"], w_px=c["w_px"],
                                            length_mm=c["length_mm"], width_mm=c["width_mm"],
                                            angle=c.get("angle"), level=c["level"]) for c in rr],
                               size=[img.shape[1], img.shape[0]],
                               image_mean=round(float(img.mean()), 1),
                               image_std=round(float(img.std()), 1),
                               dark=bool(float(img.mean()) < 25), roi_mode=True, rois=rr,
                               params=dict(mode="roi", sens=ST["roi_sens"]))
                    vis = draw_rois(img, rr)
                else:
                    res = detect(img, mm_per_px=ST["mm"], warn_width_mm=ST["warn_mm"])
                    res["roi_mode"] = False
                    vis = draw(img, res)
                res["src"] = ST["src"]
                res["age"] = round(time.time() - t, 2)
                ok, enc = cv2.imencode(".jpg", vis, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
                with LOCK:
                    OUT.update(jpg=enc.tobytes(), res=res, t=time.time())
                dt = time.time() - self.last_t if self.last_t else 0
                self.last_t = time.time()
                if dt > 0:
                    FPS["v"] = 0.9 * FPS["v"] + 0.1 * (1.0 / dt)
            except Exception as e:
                ST["err"] = "detect: %s" % e
            cost = time.time() - t0
            if cost < 1.0 / TARGET_FPS:
                time.sleep(1.0 / TARGET_FPS - cost)


def current():
    """拿最新结果（若太旧就等一小会）"""
    for _ in range(40):
        if OUT["res"] is not None and time.time() - OUT["t"] < 1.0:
            return OUT["jpg"], OUT["res"]
        time.sleep(0.02)
    if OUT["res"] is not None:
        return OUT["jpg"], OUT["res"]
    img = np.zeros((480, 640, 3), np.uint8)
    cv2.putText(img, "waiting for camera...", (20, 240), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (200, 200, 200), 2)
    cv2.putText(img, ST.get("err", "")[:60], (20, 290), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
    _, enc = cv2.imencode(".jpg", img)
    res = dict(n=0, cracks=[], err=ST.get("err", ""), dark=False, src=ST["src"],
               size=[640, 480], image_mean=0.0, image_std=0.0,
               mm_per_px=ST["mm"], warn_width_mm=ST["warn_mm"], age=None)
    with LOCK:
        OUT.update(jpg=enc.tobytes(), res=res, t=time.time())
    return enc.tobytes(), res


PAGE = r"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>裂缝检测</title>
<style>
:root{--bg:#0b1220;--pan:#111a2c;--line:#22304a;--fg:#dbe6f5;--dim:#8ea3c0;--ok:#3ddc97;--warn:#ff5c5c}
*{box-sizing:border-box}html,body{margin:0;height:100%;background:var(--bg);color:var(--fg);
font:14px/1.5 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
#wrap{display:flex;gap:12px;padding:12px;height:100%}
#left{flex:1;min-width:0;display:flex;flex-direction:column;gap:8px}
#stage{position:relative;flex:1;background:#000;border:1px solid var(--line);border-radius:10px;overflow:hidden}
#v{width:100%;height:100%;object-fit:contain;display:block;cursor:crosshair}
#mark{position:absolute;pointer-events:none}
#right{width:330px;flex:0 0 330px;background:var(--pan);border:1px solid var(--line);border-radius:10px;
padding:12px;display:flex;flex-direction:column;gap:10px;overflow:auto}
h1{font-size:15px;margin:0 0 2px}
.big{font-size:30px;font-weight:600;line-height:1.1}
.ok{color:var(--ok)}.warn{color:var(--warn)}.dim{color:var(--dim)}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th,td{text-align:left;padding:4px 6px;border-bottom:1px solid var(--line)}
th{color:var(--dim);font-weight:500}
input{background:#0e1728;color:var(--fg);border:1px solid var(--line);border-radius:7px;padding:6px 8px;width:100%}
button{background:#1b2942;color:var(--fg);border:1px solid var(--line);border-radius:8px;padding:7px 10px;cursor:pointer}
button:hover{background:#243555}
.row{display:flex;gap:8px;align-items:center}
.hint{font-size:12px;color:var(--dim)}
</style></head><body><div id="wrap">
<div id="left">
  <div id="stage"><img id="v" src="/stream" alt=""><canvas id="mark"></canvas></div>
  <div class="hint">标定：在画面上点两处已知距离的点（如板子上的参照线），右边填真实毫米数。</div>
</div>
<div id="right">
  <div><h1>裂缝检测</h1><div class="hint" id="src">cam 8001 → 8007</div></div>
  <div class="row">
    <button onclick="setsrc('imx')">前视 IMX219</button>
    <button onclick="setsrc('usb')">USB 相机</button>
  </div>
  <div class="row">
    <button id="roibtn" onclick="toggleRoi()">框选裂缝</button>
    <button onclick="clearRoi()">清空框选</button>
  </div>
  <div class="hint" id="roihint">未框选：全画面检测</div>
  <div><span class="big" id="n">–</span> <span class="dim">条裂缝</span></div>
  <div class="hint" id="stat"></div>
  <table><thead><tr><th>#</th><th>长</th><th>宽</th></tr></thead><tbody id="rows"></tbody></table>
  <div class="hint" id="note"></div>
  <hr style="border:0;border-top:1px solid var(--line);width:100%">
  <div class="hint">标定 mm/px</div>
  <div class="row"><input id="mm" placeholder="如 0.25"><button onclick="setmm()">保存</button></div>
  <div class="hint" id="calibhint">未标定：只显示像素</div>
  <div class="hint" style="margin-top:6px">报警阈值（mm）</div>
  <div class="row"><input id="warn" placeholder="0.5"><button onclick="setwarn()">保存</button></div>
</div></div>
<script>
const $=id=>document.getElementById(id);
let mm=0, lastSize=null;
function fit(){
  const img=$('v'), r=img.getBoundingClientRect(), c=$('mark');
  c.width=r.width; c.height=r.height; c.style.left=r.left+'px'; c.style.top=r.top+'px';
}
window.addEventListener('resize',()=>{fit();redraw();});
function refresh(){
  fetch('/crack.json').then(r=>r.json()).then(j=>{
    lastSize=j.size||null;
    $('n').textContent=j.n;
    $('rows').innerHTML=j.cracks.map(c=>`<tr><td>#${c.id}</td>
      <td>${c.length_mm!=null?c.length_mm.toFixed(0)+' mm':c.L.toFixed(0)+' px'}</td>
      <td>${c.width_mm!=null?c.width_mm.toFixed(2)+' mm':c.W.toFixed(1)+' px'}</td></tr>`).join('');
    $('stat').textContent=`${j.size?j.size.join('×'):''} · 均值 ${j.image_mean} · ${j.fps!=null?j.fps.toFixed(1)+' fps':''} · mm/px ${j.mm_per_px||'未标定'}`;
    $('src').textContent='取帧：'+(j.src==='usb'?'USB 相机':'前视 IMX219(8001)');
    $('note').textContent = j.dark ? '⚠ 画面几乎全黑：检查镜头遮挡/朝向' : (j.err? '⚠ '+j.err : '');
    $('n').className='big '+(j.cracks.some(c=>c.level==='warn')?'warn':'ok');
    mm=j.mm_per_px||0; $('mm').value=mm||''; $('warn').value=j.warn_width_mm||'';
    $('calibhint').textContent = mm? ('已标定：1 px = '+mm+' mm') : '未标定：只显示像素';
    const nr=(j.rois||[]).length;
    $('roihint').textContent = j.roi_mode
      ? ('固定区域模式：'+nr+' 个框，只认框里的裂缝')
      : '全画面模式：噪声会更多，建议框选固定裂缝';
  }).catch(()=>{$('note').textContent='服务没响应';});
}
function setmm(){
  const v=parseFloat($('mm').value); if(!(v>0)){$('calibhint').textContent='请输入正数';return;}
  fetch('/calib?mm_per_px='+v).then(r=>r.json()).then(()=>setTimeout(refresh,300));
}
function setwarn(){
  const v=parseFloat($('warn').value); if(!(v>0))return;
  fetch('/calib?warn_mm='+v).then(r=>r.json()).then(()=>setTimeout(refresh,300));
}
function setsrc(s){
  fetch('/src?src='+s).then(()=>{const i=$('v'); i.src='/stream?t='+Date.now(); setTimeout(refresh,500);});
}
let pts=[];
function toImg(ev){
  const img=$('v'), r=img.getBoundingClientRect();
  const nw=(lastSize&&lastSize[0])||img.naturalWidth||1280, nh=(lastSize&&lastSize[1])||img.naturalHeight||720;
  const scale=Math.min(r.width/nw, r.height/nh);
  const ox=(r.width-nw*scale)/2, oy=(r.height-nh*scale)/2;
  return {x:(ev.clientX-r.left-ox)/scale, y:(ev.clientY-r.top-oy)/scale};
}
let roiMode=false, roiPts=[];
function toggleRoi(){
  roiMode=!roiMode; roiPts=[];
  $('roibtn').style.background = roiMode? '#2c4a74' : '';
  $('roibtn').textContent = roiMode? '框选中…（再点取消）' : '框选裂缝';
  redraw();
}
function clearRoi(){ fetch('/roi/clear').then(()=>{roiPts=[];redraw();setTimeout(refresh,300);}); }
$('v').addEventListener('click',ev=>{
  if(roiMode){
    roiPts.push(toImg(ev)); if(roiPts.length>2) roiPts=roiPts.slice(-2); redraw();
    if(roiPts.length===2){
      const a=roiPts[0], b=roiPts[1];
      fetch(`/roi/add?x0=${Math.round(a.x)}&y0=${Math.round(a.y)}&x1=${Math.round(b.x)}&y1=${Math.round(b.y)}`)
        .then(()=>{roiPts=[];redraw();setTimeout(refresh,300);});
    }
    return;
  }
  pts.push(toImg(ev)); if(pts.length>2) pts=pts.slice(-2); redraw();
  if(pts.length===2){
    const d=Math.hypot(pts[0].x-pts[1].x, pts[0].y-pts[1].y);
    const mmv=prompt('这两点在现实里相距多少毫米？','100');
    if(mmv && parseFloat(mmv)>0){ $('mm').value=(d/parseFloat(mmv)).toFixed(4); setmm(); }
  }
});
function redraw(){
  const img=$('v'), r=img.getBoundingClientRect(), c=$('mark');
  const nw=(lastSize&&lastSize[0])||img.naturalWidth||1280, nh=(lastSize&&lastSize[1])||img.naturalHeight||720;
  const scale=Math.min(r.width/nw, r.height/nh);
  const ox=(r.width-nw*scale)/2, oy=(r.height-nh*scale)/2;
  const g=c.getContext('2d'); g.clearRect(0,0,c.width,c.height);
  if(roiPts.length){
    g.strokeStyle='#ffd166'; g.setLineDash([6,4]); g.lineWidth=2;
    if(roiPts.length===1){ g.beginPath(); g.arc(ox+roiPts[0].x*scale, oy+roiPts[0].y*scale,4,0,7); g.stroke(); }
    else { g.strokeRect(ox+Math.min(roiPts[0].x,roiPts[1].x)*scale, oy+Math.min(roiPts[0].y,roiPts[1].y)*scale,
                        Math.abs(roiPts[0].x-roiPts[1].x)*scale, Math.abs(roiPts[0].y-roiPts[1].y)*scale); }
    g.setLineDash([]);
  }
  if(pts.length===2){
    g.strokeStyle='#3ddc97'; g.lineWidth=2; g.beginPath();
    g.moveTo(ox+pts[0].x*scale, oy+pts[0].y*scale);
    g.lineTo(ox+pts[1].x*scale, oy+pts[1].y*scale); g.stroke();
  }
}
setInterval(refresh, 900); refresh(); fit();
</script></body></html>"""


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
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

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        try:
            if u.path == "/":
                return self._send(200, PAGE, "text/html; charset=utf-8")
            if u.path == "/health":
                return self._send(200, json.dumps(dict(ok=True, port=PORT, fps=round(FPS["v"], 1))))
            if u.path == "/roi/add":
                with LOCK:
                    x0, y0, x1, y1 = (int(float(q[k][0])) for k in ("x0", "y0", "x1", "y1"))
                    name = (q.get("name") or ["裂缝%d" % (len(ST["rois"]) + 1)])[0]
                    ST["rois"].append(dict(name=name, x0=min(x0, x1), y0=min(y0, y1),
                                           x1=max(x0, x1), y1=max(y0, y1)))
                    save_conf()
                    return self._send(200, json.dumps(dict(ok=True, rois=ST["rois"]), ensure_ascii=False))
            if u.path == "/roi/clear":
                with LOCK:
                    ST["rois"] = []
                    save_conf()
                return self._send(200, json.dumps(dict(ok=True, rois=[])))
            if u.path == "/roi/sens":
                with LOCK:
                    if "v" in q:
                        ST["roi_sens"] = max(0.5, min(4.0, float(q["v"][0])))
                    save_conf()
                return self._send(200, json.dumps(dict(ok=True, sens=ST["roi_sens"])))
            if u.path == "/roi/list":
                with LOCK:
                    return self._send(200, json.dumps(dict(rois=ST["rois"]), ensure_ascii=False))
            if u.path == "/calib":
                with LOCK:
                    if "mm_per_px" in q:
                        ST["mm"] = float(q["mm_per_px"][0])
                    if "warn_mm" in q:
                        ST["warn_mm"] = float(q["warn_mm"][0])
                    save_conf()
                return self._send(200, json.dumps(dict(ok=True, mm_per_px=ST["mm"])))
            if u.path == "/src":
                with LOCK:
                    s = (q.get("src", ["usb"])[0] or "usb").lower()
                    ST["src"] = "usb" if s == "usb" else "imx"
                    ST["err"] = ""
                    save_conf()
                RAW["t"] = 0
                return self._send(200, json.dumps(dict(ok=True, src=ST["src"])))
            if u.path == "/raw.jpg":
                jpg = RAW["jpg"]
                if not jpg:
                    current()
                    jpg = RAW["jpg"] or OUT["jpg"]
                return self._send(200, jpg or b"", "image/jpeg")
            if u.path == "/crack.jpg":
                jpg, res = current()
                return self._send(200, jpg, "image/jpeg")
            if u.path == "/crack.json":
                jpg, res = current()
                res = dict(res)
                res["fps"] = round(FPS["v"], 1)
                return self._send(200, json.dumps(res, ensure_ascii=False))
            if u.path == "/stream":
                return self.stream()
            return self._send(404, json.dumps(dict(error="not found")))
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            self._send(500, json.dumps(dict(error=str(e))))

    def stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        last = 0
        while True:
            jpg, res = current()
            if OUT["t"] == last:
                time.sleep(0.01)
                continue
            last = OUT["t"]
            try:
                self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n"
                                 % len(jpg))
                self.wfile.write(jpg)
                self.wfile.write(b"\r\n")
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                return
            time.sleep(0.005)


if __name__ == "__main__":
    load_conf()
    Grabber().start()
    Detector().start()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), H)
    srv.daemon_threads = True
    print(f"crack service on http://0.0.0.0:{PORT}  src={ST['src']}", flush=True)
    srv.serve_forever()
