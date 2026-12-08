# -*- coding: utf-8 -*-
"""板子实时裂缝检测（8008 改版：摄像头实时，只认框里的板子）
- /              实时画面 + 框选板子 + 结果列表
- /stream        带标注的 MJPEG
- /crack.json    当前结果
- /roi?x0=&y0=&x1=&y1=   设定检测区域（像素坐标）；/roi/clear 清空
- /calib?mm_per_px=
"""
import json, os, re, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import cv2
import numpy as np

SRC = os.environ.get("CRACK_SRC", "usb")          # usb=侧视 USB 相机, imx=前视 IMX219
PORT = int(os.environ.get("CRACK_PORT", "8007"))
HERE = os.path.dirname(os.path.abspath(__file__))
CONF = os.path.join(HERE, "live_conf_%s.json" % SRC)
IMX_URL = os.environ.get("CRACK_URL", "http://127.0.0.1:8001/cam.mjpg")
SIZE = (1280, 720)
FPS_TARGET = 3.0

LOCK = threading.Lock()
ST = dict(roi=None, mm=0.0, warn_mm=0.5, dev="", err="")
RAW = dict(jpg=None, t=0.0)
OUT = dict(jpg=None, res=None, t=0.0)
FPS = dict(v=0.0)
STREAM_GEN = dict(v=0)


def load_conf():
    try:
        c = json.load(open(CONF, encoding="utf-8"))
        ST["roi"] = c.get("roi")
        ST["mm"] = float(c.get("mm_per_px", 0) or 0)
        ST["warn_mm"] = float(c.get("warn_width_mm", 0.5) or 0.5)
        ST["dev"] = c.get("dev", "") or ""
    except Exception:
        pass


def save_conf():
    try:
        json.dump(dict(roi=ST["roi"], mm_per_px=ST["mm"], warn_width_mm=ST["warn_mm"], dev=ST["dev"]),
                  open(CONF, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    except Exception as e:
        print("save:", e, file=sys.stderr)


def find_usb():
    if ST["dev"] and os.path.exists(ST["dev"]):
        return ST["dev"]
    try:
        out = subprocess.check_output(["v4l2-ctl", "--list-devices"], text=True,
                                      stderr=subprocess.DEVNULL, timeout=5)
        blocks = out.split("\n\n")
        for b in blocks:
            low = b.lower()
            if any(k in low for k in ("webcam", "microdia", "usb camera", "usb2.0")):
                m = re.search(r"/dev/video\d+", b)
                if m:
                    ST["dev"] = m.group(0); save_conf()
                    return ST["dev"]
    except Exception as e:
        ST["err"] = "v4l2-ctl: %s" % e
    return None


def split_jpeg(buf):
    frames = []
    i = 0
    while True:
        s = buf.find(b"\xff\xd8", i)
        if s < 0:
            break
        e = buf.find(b"\xff\xd9", s + 2)
        if e < 0:
            break
        frames.append(buf[s:e + 2])
        i = e + 2
    return frames, buf[i:]


class Grabber(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.proc = None

    def stop_proc(self):
        p = self.proc
        self.proc = None
        if p:
            try:
                p.kill(); p.wait(timeout=2)
            except Exception:
                pass

    def run_http(self):
        import urllib.request
        buf = b""
        try:
            r = urllib.request.urlopen(IMX_URL, timeout=10)
            while True:
                chunk = r.read(65536)
                if not chunk:
                    break
                buf += chunk
                frames, buf = split_jpeg(buf)
                for f in frames:
                    RAW["jpg"] = f; RAW["t"] = time.time()
                if len(buf) > 4_000_000:
                    buf = b""
        except Exception as e:
            ST["err"] = "http: %s" % e
            time.sleep(2)

    def run(self):
        while True:
            if SRC == "imx":
                self.run_http()
                time.sleep(1)
                continue
            dev = find_usb()
            if not dev:
                time.sleep(3); continue
            cmd = ["ffmpeg", "-nostdin", "-loglevel", "quiet", "-f", "v4l2",
                   "-input_format", "mjpeg", "-video_size", "%dx%d" % SIZE,
                   "-framerate", "30", "-i", dev, "-c", "copy", "-f", "mjpeg", "-"]
            try:
                self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                             stderr=subprocess.DEVNULL, bufsize=0)
            except Exception as e:
                ST["err"] = "ffmpeg: %s" % e; time.sleep(2); continue
            buf = b""
            while True:
                chunk = self.proc.stdout.read(65536)
                if not chunk:
                    break
                buf += chunk
                frames, buf = split_jpeg(buf)
                for f in frames:
                    RAW["jpg"] = f; RAW["t"] = time.time()
                if len(buf) > 4_000_000:
                    buf = b""
            self.stop_proc()
            time.sleep(1)


def _lk(L, w, a):
    k = np.zeros((L, L), np.uint8)
    k[L // 2 - w // 2:L // 2 + w // 2 + 1, :] = 1
    M = cv2.getRotationMatrix2D((L / 2 - .5, L / 2 - .5), a, 1.0)
    return (cv2.warpAffine(k, M, (L, L)) > 0).astype(np.uint8)


def detect_board(img, roi, mm=0.0, warn_mm=0.5):
    """只在 roi 内找线；明暗双向，板子上的裂缝是暗线也能找"""
    H, W = img.shape[:2]
    x0, y0, x1, y1 = roi
    x0 = max(0, min(x0, W - 3)); x1 = min(W - 1, max(x1, x0 + 3))
    y0 = max(0, min(y0, H - 3)); y1 = min(H - 1, max(y1, y0 + 3))
    crop = img[y0:y1, x0:x1]
    k = 1.0
    MIN_L = max(60.0, 0.06 * W)
    MAX_W = max(4.0, 0.007 * W)
    cw = crop.shape[1]
    if cw > 960:
        k = 960.0 / cw
        crop = cv2.resize(crop, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    g = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8)).apply(g)
    resp = np.zeros_like(g)
    for a in range(0, 180, 30):
        kern = _lk(21, 3, a)
        resp = np.maximum(resp, cv2.morphologyEx(g, cv2.MORPH_BLACKHAT, kern))
        resp = np.maximum(resp, cv2.morphologyEx(g, cv2.MORPH_TOPHAT, kern))
    thr = max(12.0, float(resp.mean() + 2.2 * resp.std()))
    m = (resp > thr).astype(np.uint8) * 255
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    med = cv2.medianBlur(g, 31)
    diff = cv2.absdiff(g, med)
    n, lab, st, _ = cv2.connectedComponentsWithStats(m, 8)
    cs = []
    for i in range(1, n):
        x, y, w, h, area = (int(v) for v in st[i][:5])
        if area < 60:
            continue
        sub = (lab[y:y + h, x:x + w] == i).astype(np.uint8)
        dt = cv2.distanceTransform(sub, cv2.DIST_L2, 5)
        wd = 2 * float(np.median(dt[sub > 0]))
        ys, xs = np.where(sub)
        pts = np.stack([xs + x, ys + y], 1).astype(np.float32)
        c = pts.mean(0); q = pts - c
        ev, evec = np.linalg.eigh(np.cov(q.T))
        ax = evec[:, np.argmax(ev)]
        t = q @ ax
        L = float(np.percentile(t, 97) - np.percentile(t, 3))
        cm = float(np.percentile(diff[ys, xs], 75))
        if L < MIN_L * k or wd > MAX_W * k or L / max(wd, .1) < 10 or cm < 10:
            continue
        cs.append(dict(cx=float(c[0]), cy=float(c[1]), L=L, W=wd, C=cm,
                       ang=float(np.degrees(np.arctan2(ax[1], ax[0])))))
    # 合并同一条线上被拆开的段
    out = []
    while cs:
        a = cs.pop(0); grp = [a]; changed = True
        while changed:
            changed = False
            j = 0
            while j < len(cs):
                b = cs[j]
                da = abs(((a["ang"] - b["ang"]) + 90) % 180 - 90)
                if da > 18:
                    j += 1
                    continue
                th = np.radians(a["ang"]); ux, uy = np.cos(th), np.sin(th)
                dx, dy = b["cx"] - a["cx"], b["cy"] - a["cy"]
                perp = abs(-dx * uy + dy * ux); along = abs(dx * ux + dy * uy)
                if perp <= 20 and along <= (a["L"] + b["L"]) / 2 + 40:
                    tot = sum(g["L"] for g in grp) + b["L"]
                    a = dict(cx=(sum(g["cx"] * g["L"] for g in grp) + b["cx"] * b["L"]) / tot,
                             cy=(sum(g["cy"] * g["L"] for g in grp) + b["cy"] * b["L"]) / tot,
                             L=tot, W=max(g["W"] for g in grp), ang=a["ang"])
                    grp.append(b); cs.pop(j); changed = True
                else:
                    j += 1
        out.append(a)
    res = []
    for idx, c in enumerate(sorted(out, key=lambda d: -d["L"]), 1):
        item = dict(id=idx, cx=round(c["cx"] / k + x0, 1), cy=round(c["cy"] / k + y0, 1),
                    L=round(c["L"] / k, 1), W=round(c["W"] / k, 2),
                    ang=round(c["ang"], 1), level="ok")
        if mm > 0:
            item["length_mm"] = round(c["L"] / k * mm, 1)
            item["width_mm"] = round(c["W"] / k * mm, 2)
            item["level"] = "warn" if item["width_mm"] >= warn_mm else "ok"
        res.append(item)
    return res


def draw(img, roi, cs, mm=0.0):
    vis = img.copy()
    if roi:
        cv2.rectangle(vis, (roi[0], roi[1]), (roi[2], roi[3]), (80, 200, 255), 2)
    for c in cs:
        a = np.radians(c["ang"]); h = c["L"] / 2
        p1 = (int(c["cx"] - np.cos(a) * h), int(c["cy"] - np.sin(a) * h))
        p2 = (int(c["cx"] + np.cos(a) * h), int(c["cy"] + np.sin(a) * h))
        col = (0, 0, 255) if c["level"] == "warn" else (0, 230, 255)
        cv2.line(vis, p1, p2, col, 2, cv2.LINE_AA)
        txt = f"#{c['id']} {c['L']:.0f}px"
        if mm > 0:
            txt += f" {c['width_mm']:.2f}mm"
        cv2.putText(vis, txt, (p1[0] - 30, max(18, p1[1] - 8)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.65, col, 2, cv2.LINE_AA)
    cv2.rectangle(vis, (8, 8), (250, 46), (16, 20, 30), -1)
    cv2.putText(vis, f"cracks: {len(cs)}", (16, 38), cv2.FONT_HERSHEY_SIMPLEX, 0.85,
                (0, 225, 255), 2, cv2.LINE_AA)
    return vis


class Detector(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.seen = 0.0; self.last = 0.0

    def run(self):
        while True:
            t = RAW["t"]
            if not RAW["jpg"] or t <= self.seen:
                time.sleep(0.01); continue
            self.seen = t
            try:
                img = cv2.imdecode(np.frombuffer(RAW["jpg"], np.uint8), cv2.IMREAD_COLOR)
                if img is None:
                    raise RuntimeError("decode fail")
                roi = ST["roi"] or [0, 0, img.shape[1] - 1, img.shape[0] - 1]
                cs = detect_board(img, roi, ST["mm"], ST["warn_mm"])
                vis = draw(img, roi, cs, ST["mm"])
                ok, enc = cv2.imencode(".jpg", vis, [int(cv2.IMWRITE_JPEG_QUALITY), 78])
                res = dict(n=len(cs), cracks=cs, size=[img.shape[1], img.shape[0]],
                           roi=roi, mm_per_px=ST["mm"], warn_width_mm=ST["warn_mm"],
                           age=round(time.time() - t, 2), dev=ST["dev"], err=ST["err"], src=SRC,
                           fps=round(FPS["v"], 1))
                with LOCK:
                    OUT.update(jpg=enc.tobytes(), res=res, t=time.time())
                now = time.time()
                if self.last:
                    FPS["v"] = 0.9 * FPS["v"] + 0.1 / max(1e-3, now - self.last)
                self.last = now
            except Exception as e:
                ST["err"] = "detect: %s" % e
            cost = time.time() - self.seen
            if cost < 1.0 / FPS_TARGET:
                time.sleep(1.0 / FPS_TARGET - cost)


PAGE = r"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>板子裂缝·实时</title>
<style>
:root{--bg:#0b1220;--pan:#111a2c;--line:#22304a;--fg:#dbe6f5;--dim:#8ea3c0}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.6 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
#wrap{display:flex;gap:12px;padding:12px;height:100vh}
#left{flex:1;display:flex;flex-direction:column;gap:8px;min-width:0}
#stage{position:relative;flex:1;background:#000;border:1px solid var(--line);border-radius:10px;overflow:hidden}
#v{width:100%;height:100%;object-fit:contain;display:block;cursor:crosshair}
#mark{position:absolute;pointer-events:none}
#right{width:320px;flex:0 0 320px;background:var(--pan);border:1px solid var(--line);border-radius:10px;padding:12px;overflow:auto}
h1{font-size:15px;margin:0 0 4px}.big{font-size:30px;color:#3ddc97;font-weight:600}
table{width:100%;border-collapse:collapse;font-size:12.5px}th,td{text-align:left;padding:4px 6px;border-bottom:1px solid var(--line)}th{color:var(--dim);font-weight:500}
button,input{background:#0e1728;color:var(--fg);border:1px solid var(--line);border-radius:8px;padding:6px 9px}
button{cursor:pointer}.dim{color:var(--dim);font-size:12px}.row{display:flex;gap:8px}
</style></head><body><div id="wrap"><div id="left">
<div id="stage"><img id="v" src="/stream"><canvas id="mark"></canvas></div>
<div class="dim">框选：点「框选板子」后在画面上点两个对角；只在这个框里找裂缝，框外一律不报。</div>
</div><div id="right">
<h1>板子裂缝 · 实时 · <span id="srcname" class="dim"></span></h1>
<div class="row"><button id="rb" onclick="toggleRoi()">框选板子</button><button onclick="clearRoi()">清空</button></div>
<div class="dim" id="roihint"></div>
<div><span class="big" id="n">–</span> <span class="dim">条</span></div>
<div class="dim" id="meta"></div>
<table><thead><tr><th>#</th><th>长</th><th>宽</th></tr></thead><tbody id="rows"></tbody></table>
<div class="dim" style="margin-top:8px">mm/px（可选）</div>
<div class="row"><input id="mm" placeholder="0.28" style="flex:1"><button onclick="setmm()">应用</button></div>
</div></div>
<script>
const $=id=>document.getElementById(id);
let roiMode=false, pts=[], size=[1280,720];
function toImg(ev){
  const r=$('v').getBoundingClientRect(), W=size[0], H=size[1];
  const s=Math.min(r.width/W, r.height/H), ox=(r.width-W*s)/2, oy=(r.height-H*s)/2;
  return {x:(ev.clientX-r.left-ox)/s, y:(ev.clientY-r.top-oy)/s};
}
function fit(){const r=$('v').getBoundingClientRect(),c=$('mark');c.width=r.width;c.height=r.height;}
function redraw(){
  const r=$('v').getBoundingClientRect(), c=$('mark'), g=c.getContext('2d');
  g.clearRect(0,0,c.width,c.height);
  const W=size[0],H=size[1],s=Math.min(r.width/W,r.height/H),ox=(r.width-W*s)/2,oy=(r.height-H*s)/2;
  if(pts.length){
    g.strokeStyle='#ffd166';g.lineWidth=2;g.setLineDash([6,4]);
    const a=pts[0], b=pts[1]||pts[0];
    g.strokeRect(ox+Math.min(a.x,b.x)*s, oy+Math.min(a.y,b.y)*s, Math.abs(a.x-b.x)*s, Math.abs(a.y-b.y)*s);
    g.setLineDash([]);
  }
}
function toggleRoi(){roiMode=!roiMode;pts=[];$('rb').style.background=roiMode?'#2c4a74':'';redraw();}
function clearRoi(){fetch('/roi/clear').then(()=>setTimeout(refresh,300));}
$('v').addEventListener('click',ev=>{
  if(!roiMode)return;
  pts.push(toImg(ev));
  if(pts.length===2){
    const a=pts[0],b=pts[1];
    fetch(`/roi?x0=${Math.round(Math.min(a.x,b.x))}&y0=${Math.round(Math.min(a.y,b.y))}&x1=${Math.round(Math.max(a.x,b.x))}&y1=${Math.round(Math.max(a.y,b.y))}`)
      .then(()=>{pts=[];roiMode=false;$('rb').style.background='';redraw();setTimeout(refresh,300);});
  }
  redraw();
});
function setmm(){const v=parseFloat($('mm').value)||0;fetch('/calib?mm_per_px='+v).then(()=>setTimeout(refresh,300));}
function refresh(){
  fetch('/crack.json').then(r=>r.json()).then(j=>{
    size=j.size||size;
    $('n').textContent=j.n;
    $('rows').innerHTML=j.cracks.map(c=>`<tr><td>#${c.id}</td><td>${c.length_mm!=null?c.length_mm+' mm':c.L.toFixed(0)+' px'}</td><td>${c.width_mm!=null?c.width_mm+' mm':c.W.toFixed(1)+' px'}</td></tr>`).join('');
    $('srcname').textContent=(j.src==='imx'?'前视 IMX219':'侧视 USB');
    $('meta').textContent=`${j.size.join('×')} · ${j.fps} fps · ${j.dev||''} ${j.err?(' · '+j.err):''}`;
    $('roihint').textContent=j.roi? ('只检测框内：('+j.roi.join(',')+')') : '整幅画面（建议先框板子）';
    $('mm').value=j.mm_per_px||'';
  }).catch(()=>{});
}
setInterval(refresh,800);refresh();fit();
window.addEventListener('resize',()=>{fit();redraw();});
</script></body></html>"""


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path); q = parse_qs(u.query)
        if u.path == "/":
            return self._send(200, PAGE, "text/html; charset=utf-8")
        if u.path == "/crack.json":
            with LOCK:
                res = OUT["res"] or dict(n=0, cracks=[], size=list(SIZE), roi=ST["roi"],
                                         fps=0, dev=ST["dev"], err=ST["err"],
                                         mm_per_px=ST["mm"], warn_width_mm=ST["warn_mm"])
            return self._send(200, json.dumps(res, ensure_ascii=False))
        if u.path == "/roi":
            with LOCK:
                ST["roi"] = [int(float(q[k][0])) for k in ("x0", "y0", "x1", "y1")]
                save_conf()
                return self._send(200, json.dumps(dict(ok=True, roi=ST["roi"])))
        if u.path == "/roi/clear":
            with LOCK:
                ST["roi"] = None; save_conf()
            return self._send(200, json.dumps(dict(ok=True)))
        if u.path == "/calib":
            with LOCK:
                if "mm_per_px" in q:
                    ST["mm"] = float(q["mm_per_px"][0])
                if "warn_mm" in q:
                    ST["warn_mm"] = float(q["warn_mm"][0])
                save_conf()
            return self._send(200, json.dumps(dict(ok=True, mm_per_px=ST["mm"])))
        if u.path == "/crack.jpg":
            with LOCK:
                jpg = OUT["jpg"]
            if not jpg:
                return self._send(503, "no frame", "text/plain")
            return self._send(200, jpg, "image/jpeg")

        if u.path == "/health":
            return self._send(200, json.dumps(dict(ok=True, fps=round(FPS["v"], 1), dev=ST["dev"], err=ST["err"])))
        if u.path == "/stream":
            with LOCK:
                STREAM_GEN["v"] += 1; mygen = STREAM_GEN["v"]
            try:
                self.request.settimeout(5)
            except Exception:
                pass
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=f")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            last_t = 0.0
            while True:
                if STREAM_GEN["v"] != mygen:
                    return
                with LOCK:
                    jpg = RAW["jpg"]; t = RAW["t"]
                # 每路最多 8 fps，别把浏览器/局域网压爆
                if t - last_t < 0.125:
                    time.sleep(0.02); continue
                last_t = t
                if jpg:
                    try:
                        self.wfile.write(b"--f\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(jpg))
                        self.wfile.write(jpg); self.wfile.write(b"\r\n")
                    except Exception:
                        return
                time.sleep(0.05)
        return self._send(404, "not found")


if __name__ == "__main__":
    load_conf()
    Grabber().start()
    Detector().start()
    print("live on :%d" % PORT, flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
