# -*- coding: utf-8 -*-
"""图片裂缝识别服务（树莓派 8008）
- GET  /                上传/粘贴图片，看标注结果
- POST /api/detect      请求体=图片字节，返回 JSON（并保存标注图）
- GET  /api/detect?url= 拉一张图来检测
- GET  /stream          最近一次检测的标注图（MJPEG，兼容原来的视频格）
- GET  /out/<name>      标注图
- GET  /api/list        最近检测记录
"""
import io, json, os, sys, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, unquote

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crack_img as CI  # noqa: E402

PORT = 8008
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "out")
os.makedirs(OUT, exist_ok=True)
LOCK = threading.Lock()
REC = []          # 最近记录
LAST = dict(jpg=None, t=0.0)
MM = 0.0


def run_detect(data, mm=MM):
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("不是有效图片")
    t0 = time.time()
    cs = CI.detect(img, mm)
    vis = CI.draw(img, cs, mm)
    name = "crack_%d.jpg" % int(time.time() * 1000)
    ok, enc = cv2.imencode(".jpg", vis, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
    with open(os.path.join(OUT, name), "wb") as f:
        f.write(enc.tobytes())
    rec = dict(name=name, ts=time.strftime("%Y-%m-%d %H:%M:%S"), n=len(cs),
               size=[img.shape[1], img.shape[0]], ms=int((time.time() - t0) * 1000),
               cracks=cs)
    try:
        with open(os.path.join(OUT, name + ".json"), "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False)
    except Exception:
        pass
    with LOCK:
        REC.insert(0, rec)
        del REC[60:]
        LAST.update(jpg=enc.tobytes(), t=time.time())
    return rec


PAGE = r"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>图片裂缝识别</title>
<style>
:root{--bg:#0b1220;--pan:#111a2c;--line:#22304a;--fg:#dbe6f5;--dim:#8ea3c0;--ok:#3ddc97}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.6 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
#wrap{display:flex;gap:12px;padding:12px;height:100vh}
#left{flex:1;display:flex;flex-direction:column;gap:8px;min-width:0}
#stage{flex:1;background:#000;border:1px solid var(--line);border-radius:10px;display:flex;align-items:center;justify-content:center;overflow:hidden;position:relative}
#stage img{max-width:100%;max-height:100%;display:block}
#drop{border:2px dashed var(--line);border-radius:10px;padding:26px;text-align:center;color:var(--dim);cursor:pointer}
#drop.hover{border-color:var(--ok);color:var(--ok)}
#right{width:330px;flex:0 0 330px;background:var(--pan);border:1px solid var(--line);border-radius:10px;padding:12px;overflow:auto;display:flex;flex-direction:column;gap:10px}
h1{font-size:15px;margin:0}
.big{font-size:30px;font-weight:600;color:var(--ok);line-height:1.1}
table{width:100%;border-collapse:collapse;font-size:12.5px}th,td{text-align:left;padding:4px 6px;border-bottom:1px solid var(--line)}th{color:var(--dim);font-weight:500}
input,button{background:#0e1728;color:var(--fg);border:1px solid var(--line);border-radius:8px;padding:7px 9px;font-size:13px}
button{cursor:pointer}button:hover{background:#243555}
.row{display:flex;gap:8px}.dim{color:var(--dim);font-size:12px}
</style></head><body><div id="wrap"><div id="left">
  <div id="stage"><div class="dim">还没有图片：把图片拖进来，或点下面选文件</div></div>
  <div id="drop">拖图片到这里 / 点击选择文件<input id="file" type="file" accept="image/*" style="display:none"></div>
  <div class="row"><input id="url" placeholder="或者粘贴图片 URL，例如 http://127.0.0.1:8003/shots/xxx_raw.jpg" style="flex:1"><button onclick="byUrl()">识别 URL</button></div>
</div><div id="right">
  <h1>图片裂缝识别</h1><div class="dim">白线裂缝 · 固定场景</div>
  <div><span class="big" id="n">–</span> <span class="dim">条</span></div>
  <div class="dim" id="meta"></div>
  <table><thead><tr><th>#</th><th>长</th><th>宽</th></tr></thead><tbody id="rows"></tbody></table>
  <hr style="border:0;border-top:1px solid var(--line)">
  <div class="dim">标定 mm/px（可选，填了就出毫米）</div>
  <div class="row"><input id="mm" placeholder="如 0.28" style="flex:1"><button onclick="setmm()">应用</button></div>
  <div class="dim">最近</div><div id="recent" class="dim"></div>
</div></div>
<script>
const $=id=>document.getElementById(id);
let mm=0;
function show(j){
  $('n').textContent=j.n; $('meta').textContent=`${j.size[0]}×${j.size[1]} · ${j.ms} ms · ${j.ts||''}`;
  $('rows').innerHTML=j.cracks.map(c=>`<tr><td>#${c.id}</td><td>${c.length_mm!=null?c.length_mm+' mm':c.L.toFixed(0)+' px'}</td><td>${c.width_mm!=null?c.width_mm+' mm':c.W.toFixed(1)+' px'}</td></tr>`).join('');
  $('stage').innerHTML=`<img src="/out/${j.name}?t=${Date.now()}">`;
  hist();
}
async function send(blob){
  const r=await fetch('/api/detect'+(mm?'?mm='+mm:''),{method:'POST',body:blob});
  const j=await r.json(); if(j.error){alert(j.error);return;} show(j);
}
async function byUrl(){
  const u=$('url').value.trim(); if(!u)return;
  const r=await fetch('/api/detect?url='+encodeURIComponent(u)+(mm?'&mm='+mm:''));
  const j=await r.json(); if(j.error){alert(j.error);return;} show(j);
}
function setmm(){ mm=parseFloat($('mm').value)||0; }
async function hist(){
  const j=await (await fetch('/api/list')).json();
  $('recent').innerHTML=j.recs.map(r=>`<div>${r.ts} · ${r.n} 条 · ${r.name}</div>`).join('');
}
$('drop').onclick=()=>$('file').click();
$('file').onchange=e=>{const f=e.target.files[0]; if(f) send(f);};
['dragover','dragleave','drop'].forEach(ev=>$('drop').addEventListener(ev,e=>{
  e.preventDefault(); $('drop').classList.toggle('hover',ev==='dragover');
  if(ev==='drop'&&e.dataTransfer.files[0]) send(e.dataTransfer.files[0]);
}));
$('stage').ondragover=e=>e.preventDefault();
$('stage').ondrop=e=>{e.preventDefault(); if(e.dataTransfer.files[0]) send(e.dataTransfer.files[0]);};
hist();
fetch('/api/last').then(r=>r.json()).then(j=>{ if(j && j.name) show(j); }).catch(()=>{});
</script></body></html>"""


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        global MM
        if "mm" in q:
            try:
                MM = float(q["mm"][0])
            except ValueError:
                pass
        if u.path == "/":
            return self._send(200, PAGE, "text/html; charset=utf-8")
        if u.path == "/api/last":
            with LOCK:
                return self._send(200, json.dumps(REC[0] if REC else {}, ensure_ascii=False))
        if u.path == "/api/list":
            with LOCK:
                recs = [{k: r[k] for k in ("name", "ts", "n", "size", "ms")} for r in REC[:20]]
            return self._send(200, json.dumps(dict(recs=recs), ensure_ascii=False))
        if u.path == "/api/detect":
            url = q.get("url", [None])[0]
            try:
                if url:
                    data = urllib.request.urlopen(url, timeout=20).read()
                elif "data" in q:  # 也支持 ?data= 路径
                    data = open(q["data"][0], "rb").read()
                else:
                    return self._send(400, json.dumps(dict(error="需要 url 参数或 POST 图片体")))
                rec = run_detect(data, MM)
                return self._send(200, json.dumps(rec, ensure_ascii=False))
            except Exception as e:
                return self._send(500, json.dumps(dict(error=str(e)), ensure_ascii=False))
        if u.path.startswith("/out/"):
            name = os.path.basename(unquote(u.path[5:]))
            p = os.path.join(OUT, name)
            if not os.path.isfile(p):
                return self._send(404, "no such image")
            return self._send(200, open(p, "rb").read(), "image/jpeg")
        if u.path == "/stream":
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=f")
            self.end_headers()
            while True:
                with LOCK:
                    jpg = LAST["jpg"]
                if jpg:
                    try:
                        self.wfile.write(b"--f\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(jpg))
                        self.wfile.write(jpg)
                        self.wfile.write(b"\r\n")
                    except Exception:
                        return
                time.sleep(2.0)
        if u.path == "/health":
            return self._send(200, json.dumps(dict(ok=True, port=PORT, recs=len(REC))))
        return self._send(404, "not found")

    def do_POST(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        n = int(self.headers.get("Content-Length") or 0)
        data = self.rfile.read(n) if n else b""
        if u.path != "/api/detect":
            return self._send(404, "not found")
        try:
            mm = float(q.get("mm", [0])[0])
            rec = run_detect(data, mm)
            return self._send(200, json.dumps(rec, ensure_ascii=False))
        except Exception as e:
            return self._send(500, json.dumps(dict(error=str(e)), ensure_ascii=False))


def load_history(limit=20):
    """重启后把最近的结果读回来，页面一打开就有东西"""
    try:
        fs = [os.path.join(OUT, f) for f in os.listdir(OUT) if f.endswith(".json")]
        fs.sort(key=lambda p: os.path.getmtime(p), reverse=True)
        for p in fs[:limit]:
            try:
                rec = json.load(open(p, encoding="utf-8"))
                REC.append(rec)
            except Exception:
                pass
        if REC:
            jp = os.path.join(OUT, REC[0]["name"])
            if os.path.isfile(jp):
                LAST.update(jpg=open(jp, "rb").read(), t=time.time())
    except Exception as e:
        print("history:", e, file=sys.stderr)


if __name__ == "__main__":
    load_history()
    print("imgcrack on :%d" % PORT, flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
