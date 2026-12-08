#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""轮曲巡检屏：远程换页 + 截图（:8011）

GET /           -> 控制页（几个常用页面按钮 + 自定义 URL）
GET /go?url=    -> 切换屏显页面（~3 秒）
GET /shot.png   -> 截一张当前屏幕（1024x600 PNG）
GET /state      -> {url, running, pids}

依赖：chromium、scrot、xdotool、X 会话 :0（lightdm 自动登录 sleeper）。
"""
import json
import os
import subprocess
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("SCREEN_PORT", "8011"))
HOME = os.path.expanduser("~")
URL_FILE = os.path.join(HOME, "kiosk_url.txt")
KIOSK = os.path.join(HOME, "kiosk.sh")
SHOT = "/tmp/kiosk_shot.png"
DEFAULT_URL = "http://127.0.0.1:8010/"

ENV = dict(os.environ)
ENV.update({
    "DISPLAY": ":0",
    "XAUTHORITY": os.path.join(HOME, ".Xauthority"),
    "XDG_RUNTIME_DIR": "/run/user/1000",
    "HOME": HOME,
})


CRASH_MARKS = ("崩溃", "Aw, Snap", "Aw Snap", "Aw,snap", "Out of Memory", "SIGILL")


def _run(cmd, timeout=8):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=ENV).stdout
    except Exception:
        return ""


def _chromium_windows():
    out = _run(["wmctrl", "-l"])
    return out, [l.split()[0] for l in out.splitlines() if "Chromium" in l]


def _reload(wid, why):
    _run(["xdotool", "windowactivate", "--sync", wid])
    time.sleep(0.6)
    _run(["xdotool", "key", "--clearmodifiers", "ctrl+r"])
    print("[watch] %s → 重载 (win=%s)" % (why, wid), flush=True)


def _renderer_max_mb():
    out = _run(["ps", "-eo", "rss,args"], timeout=8)
    mx = 0
    for line in out.splitlines():
        if "type=renderer" in line:
            try:
                mx = max(mx, int(line.split()[0]))
            except ValueError:
                pass
    return mx // 1024


def _renderer_count():
    out = _run(["ps", "-eo", "args"], timeout=8)
    return sum(1 for l in out.splitlines() if "type=renderer" in l)


def crash_watch():
    """崩溃/内存看守：页面崩了自动刷新，整个浏览器没了就重拉 kiosk.sh。"""
    missing = 0
    last_hard = time.time()
    while True:
        time.sleep(30)
        try:
            out, wids = _chromium_windows()
            if not wids:
                missing += 1
                if missing >= 3:
                    print("[watch] 没有 Chromium 窗口，重拉 %s" % KIOSK, flush=True)
                    subprocess.Popen(["bash", KIOSK], env=ENV, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, start_new_session=True)
                    missing = 0
                continue
            missing = 0
            if any(m in out for m in CRASH_MARKS):
                _reload(wids[0], "页面崩溃")
                continue
            if _renderer_count() == 0:
                _reload(wids[0], "渲染进程不在（灰屏）")
                continue
            if time.time() - last_hard > 1800:
                _reload(wids[0], "定时重载（30 分钟）")
                last_hard = time.time()
                continue
            mb = _renderer_max_mb()
            if mb > 300:
                _reload(wids[0], "渲染进程 %d MB" % mb)
        except Exception as e:
            print("[watch] err %r" % (e,), flush=True)


def chromium_pids():
    out = subprocess.run(["pgrep", "-af", "chromium"], capture_output=True, text=True).stdout
    return [l for l in out.splitlines() if "--kiosk" in l]


def current_url():
    try:
        with open(URL_FILE, "r", encoding="utf-8") as f:
            u = f.read().strip()
            return u or DEFAULT_URL
    except Exception:
        return DEFAULT_URL


def want():
    """当前想要的地址 + 版本号（文件 mtime），供宿主页轮询判断是否换页。"""
    url = current_url()
    try:
        rev = int(os.path.getmtime(URL_FILE) * 1000)
    except OSError:
        rev = 0
    return url, rev


def go(url):
    """只改文件（<100 ms）。宿主页 300 ms 内自己换 iframe，不用重启浏览器。"""
    if not url or not url.startswith(("http://", "https://", "file://")):
        raise ValueError("url 必须是 http(s):// 或 file://")
    with open(URL_FILE, "w", encoding="utf-8") as f:
        f.write(url + "\n")
    return url


HOST = """<!doctype html><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<style>html,body{margin:0;height:100%;background:#000;overflow:hidden}
iframe{border:0;width:100vw;height:100vh;display:block}</style>
<iframe id=f src="about:blank"></iframe>
<script>
let lastRev = -1;
let retryTimer = null;
async function probe(u){
  try { await fetch(u, {mode:'no-cors', cache:'no-store'}); return true; }
  catch(e){ return false; }
}
function show(u){
  const f = document.getElementById('f');
  clearInterval(retryTimer);
  f.src = 'about:blank';
  setTimeout(() => { f.src = u; }, 60);
  let n = 0;
  retryTimer = setInterval(async () => {
    n++;
    if (await probe(u)) { clearInterval(retryTimer); return; }
    if (n > 12) { clearInterval(retryTimer); return; }
    f.src = 'about:blank';
    setTimeout(() => { f.src = u; }, 60);
  }, 2000);
}
async function tick(){
  try{
    const r = await fetch('/api/want', {cache:'no-store'});
    const j = await r.json();
    if (j.url && j.rev !== lastRev && j.url.indexOf('/host') < 0){
      lastRev = j.rev;
      show(j.url);
    }
  }catch(e){}
}
tick();
setInterval(tick, 300);
</script>"""


def shot():
    if os.path.exists(SHOT):
        try:
            os.remove(SHOT)
        except OSError:
            pass
    r = subprocess.run(["scrot", "-o", SHOT], env=ENV, capture_output=True, text=True)
    if r.returncode != 0:
        return None, r.stderr.strip()
    return SHOT, ""


PAGE = """<!doctype html><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>车屏幕控制</title>
<style>
body{background:#0f1115;color:#e8eaed;font:16px/1.5 system-ui;margin:0;padding:16px}
h1{font-size:18px;margin:0 0 12px}
a.b{display:block;background:#1e2430;color:#e8eaed;text-decoration:none;padding:14px 16px;border-radius:10px;margin:8px 0;border:1px solid #2c3444}
a.b:hover{background:#263041}
.small{font-size:13px;color:#9aa4b2}
.row{display:flex;gap:8px;margin-top:12px}
input{flex:1;background:#161b24;color:#e8eaed;border:1px solid #2c3444;border-radius:8px;padding:12px}
button{background:#1a73e8;color:#fff;border:0;border-radius:8px;padding:12px 16px;font-size:15px}
#st{margin-top:12px;font-size:13px;color:#9aa4b2;word-break:break-all}
img{width:100%;border-radius:8px;margin-top:12px;border:1px solid #2c3444}
</style>
<h1>车屏幕控制</h1>
<div class=small>当前：<span id=cur>-</span></div>
<a class=b href="/go?url=http%3A%2F%2F127.0.0.1%3A8010%2F">① 巡检流程页（8010）</a>
<a class=b href="/go?url=http%3A%2F%2F127.0.0.1%3A8000%2Fsensors.html">② 传感器（8000/sensors.html）</a>
<a class=b href="/go?url=http%3A%2F%2F127.0.0.1%3A8000%2Fcams.html">③ 摄像头 · 两路（8000/cams.html）</a>
<a class=b href="/go?url=http%3A%2F%2F127.0.0.1%3A8000%2Fdefects.html">④ 裂缝报告（8000/defects.html）</a>
<a class=b href="/go?url=http%3A%2F%2F127.0.0.1%3A8000%2Fmap.html">⑤ 雷达地图（8000/map.html）</a>
<a class=b href="/go?url=http%3A%2F%2F127.0.0.1%3A8000%2Fteleop.html">⑥ 手机遥控（8000/teleop.html）</a>
<div class=row><input id=u placeholder="http://127.0.0.1:...."><button onclick="go()">切过去</button></div>
<div class=row><button onclick="snap()">截屏看看</button></div>
<img id=im style="display:none">
<div id=st></div>
<script>
async function st(){const r=await fetch('/state');const j=await r.json();
  document.getElementById('cur').textContent=j.url;
  document.getElementById('st').textContent=j.running?('浏览器在跑：'+j.pids.length+' 个进程'):'浏览器没在跑';}
function go(){const u=document.getElementById('u').value.trim();if(!u)return;
  document.getElementById('st').textContent='切换中…';
  location.href='/go?url='+encodeURIComponent(u);}
function snap(){const im=document.getElementById('im');im.style.display='block';
  im.src='/shot.png?t='+Date.now();}
st();setInterval(st,3000);
</script>"""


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
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        if u.path in ("/", "/index.html"):
            return self._send(200, PAGE, "text/html; charset=utf-8")
        if u.path == "/host":
            return self._send(200, HOST, "text/html; charset=utf-8")
        if u.path == "/api/want":
            url, rev = want()
            return self._json(200, {"url": url, "rev": rev})
        if u.path == "/state":
            pids = chromium_pids()
            url, rev = want()
            return self._json(200, {"url": url, "rev": rev, "running": bool(pids), "pids": pids})
        if u.path == "/go":
            url = (q.get("url") or [""])[0]
            try:
                go(url)
            except Exception as e:
                return self._json(400, {"ok": False, "err": str(e)})
            self.send_response(302)
            self.send_header("Location", "/")
            self.end_headers()
            return
        if u.path == "/shot.png":
            p, err = shot()
            if not p:
                return self._json(500, {"ok": False, "err": err})
            with open(p, "rb") as f:
                return self._send(200, f.read(), "image/png")
        self._json(404, {"ok": False, "err": "no such path"})


if __name__ == "__main__":
    import threading
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), H)
    threading.Thread(target=crash_watch, daemon=True).start()
    print("screen-ctl on :%d  url=%s" % (PORT, current_url()), flush=True)
    srv.serve_forever()
