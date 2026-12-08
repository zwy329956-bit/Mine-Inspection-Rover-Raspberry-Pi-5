#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""手动巡检演示 · 流程页（:8010）

车由人手动开，本服务只管"该说的话 / 该拍的照 / 最后的报告"：
  GET  /                    手机流程页（大按钮，一屏走完）
  GET  /api/state           当前状态（步骤 / 照片 / 裂缝数）
  GET  /api/step?n=1..6     执行第 n 步
  GET  /api/reset           重置本次流程（照片记录不清）
  GET  /api/estop           急停（8002 /cmd l=0 r=0）
  GET  /shots/<f>           转发 8003 的标注图/原图

依赖（都已在线）：
  8003 defect-service  /capture?cam=top|side   /speak?key=  /gallery  /report
  8002 sensor-reader   /cmd?l=&r=
  本地 ~/voice/*.wav   pw-play 播放（got_it 等 8003 不认的短句）
"""
import json
import os
import re
import subprocess
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.environ.get("FLOW_STATE", os.path.join(HERE, "flow_state.json"))
PORT = int(os.environ.get("FLOW_PORT", "8010"))
DEFECT = os.environ.get("DEFECT_URL", "http://127.0.0.1:8003")
SENSOR = os.environ.get("SENSOR_URL", "http://127.0.0.1:8002")

LOCK = threading.Lock()
STEP_LOCK = threading.Lock()          # 同一时刻只跑一步，防止连点
COOLDOWN = 3.0                        # 同一步 3 秒内不重复执行

STEPS = [
    {"n": 1, "title": "开始巡检", "say": "start", "hint": "起身，车头朝巷道"},
    {"n": 2, "title": "进入巷道", "say": "enter", "hint": "停在巷口再按"},
    {"n": 3, "title": "拍第一处", "say": "crack", "hint": "巷道中段停下，车停稳"},
    {"n": 4, "title": "拍第二处", "say": "crack", "hint": "再往前一段，停稳"},
    {"n": 5, "title": "到达尽头", "say": "turn", "hint": "尽头停下"},
    {"n": 6, "title": "巡检结束", "say": "done", "hint": "出报告"},
]

STATE = {
    "step": 0,            # 已完成的最后一步
    "started_at": None,
    "started_ts": None,
    "shots": [],          # [{id, cam, found, width_mm, url_annot, ts}]
    "found": 0,
    "log": [],            # 最近操作
    "busy": False,
}


# ---------------------------------------------------------------- 持久化
def save():
    try:
        with open(STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(STATE, f, ensure_ascii=False, indent=1)
    except Exception as e:
        print("save failed:", e)


def load():
    global STATE
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            d = json.load(f)
        for k in ("step", "started_at", "started_ts", "shots", "found", "log"):
            if k in d:
                STATE[k] = d[k]
    except FileNotFoundError:
        pass
    except Exception as e:
        print("load failed:", e)


# ---------------------------------------------------------------- 外部调用
def http_get(url, timeout=25):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read()


def get_json(url, timeout=25):
    return json.loads(http_get(url, timeout).decode("utf-8", "replace"))


def speak(key):
    try:
        get_json("%s/speak?key=%s" % (DEFECT, key), timeout=6)
        return True
    except Exception as e:
        print("speak %s failed: %s" % (key, e))
        return False


def play_local(name):
    """播放 ~/voice/<name>.wav（车端喇叭；失败要能被看见，别再静默返回 True）。"""
    path = os.path.expanduser("~/voice/%s.wav" % name)
    if not os.path.exists(path):
        print("play %s: 文件不存在" % path)
        return False
    env = dict(os.environ)
    env.setdefault("XDG_RUNTIME_DIR", "/run/user/1000")
    try:
        r = subprocess.run(["pw-play", "--volume=1.5", path], timeout=30,
                           capture_output=True, env=env)
        err = (r.stderr or b"").decode("utf-8", "replace").strip()
        if r.returncode != 0:
            print("pw-play rc=%s: %s" % (r.returncode, err[-300:]))
            return False
        if err:
            print("pw-play ok(有告警): %s" % err[-200:])
        return True
    except Exception as e:
        print("pw-play 异常:", e)
        return False


def capture(cam, note):
    """抓一张；返回 dict 或 {'ok': False}。"""
    url = "%s/capture?cam=%s&note=%s&dist=300&quiet=1" % (DEFECT, cam, urllib.parse.quote(note))
    try:
        d = get_json(url, timeout=40)
        return d if isinstance(d, dict) else {"ok": False, "error": "bad json"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


class ESTOP(object):
    pass


def estop():
    try:
        get_json("%s/cmd?l=0&r=0" % SENSOR, timeout=4)
        return True
    except Exception as e:
        print("estop failed:", e)
        return False


# ---------------------------------------------------------------- 步骤
def do_step(n):
    """执行第 n 步；返回 {ok, step, result...}。"""
    step = next((s for s in STEPS if s["n"] == n), None)
    if step is None:
        return {"ok": False, "error": "没有这一步"}

    with STEP_LOCK:
        STATE["busy"] = True
        t0 = time.time()
        out = {"ok": True, "n": n, "title": step["title"]}
        try:
            if n == 1:
                STATE["started_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                STATE["started_ts"] = time.time()
                STATE["shots"] = []
                STATE["found"] = 0
                STATE["log"] = []
                out["said"] = play_local("start")

            elif n == 2:
                out["said"] = play_local("enter")

            elif n in (3, 4):
                st = 1 if n == 3 else 2
                tag = "station%d" % st
                shots = []
                for cam in ("top", "side"):
                    d = capture(cam, "%s %s" % (tag, cam))
                    if d.get("ok"):
                        shots.append({
                            "id": d.get("id"),
                            "cam": cam,
                            "found": bool(d.get("found")),
                            "blobs": d.get("blobs"),
                            "width_mm": d.get("width_mm"),
                            "url_annot": d.get("url_annot"),
                            "url_raw": d.get("url_raw"),
                            "ts": time.strftime("%H:%M:%S"),
                        })
                    else:
                        shots.append({"cam": cam, "found": False,
                                      "error": d.get("error", "capture failed")})
                STATE["shots"].extend(shots)
                hit = sum(1 for s in shots if s.get("found"))
                STATE["found"] = sum(1 for s in STATE["shots"] if s.get("found"))
                out["shots"] = shots
                out["hit"] = hit
                # 第一处 / 第二处说不同的话（2026-12-01 用户要求）
                key = ("p%d_crack" % st) if hit else ("p%d_ok" % st)
                out["said"] = play_local(key) % key

            elif n == 5:
                out["said"] = play_local("turn")

            elif n == 6:
                out["said"] = play_local("done")
                # 报告只含本次巡检：用 since= 起点时间过滤（batch=0 会混进之前的批次）
                since = int(STATE.get("started_ts") or (time.time() - 3600)) - 2
                out["report"] = "%s/report?since=%d" % (DEFECT, since)
                out["report_pdf"] = "%s/report.pdf?since=%d" % (DEFECT, since)

            out["ms"] = int((time.time() - t0) * 1000)
            STATE["step"] = max(STATE["step"], n)
            STATE["log"].append({"n": n, "t": time.strftime("%H:%M:%S"),
                                 "ms": out["ms"], "hit": out.get("hit")})
            STATE["log"] = STATE["log"][-20:]
        except Exception as e:
            out = {"ok": False, "n": n, "error": str(e)}
        finally:
            STATE["busy"] = False
            save()
        return out


# ---------------------------------------------------------------- 页面
PAGE = r"""<!doctype html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">
<title>巷道巡检 · 手动流程</title>
<style>
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
body{margin:0;background:#181818 center/cover no-repeat fixed;color:#f4f2ed;font-family:system-ui,-apple-system,"PingFang SC","Microsoft YaHei",sans-serif}
.wrap{max-width:640px;margin:0 auto;padding:12px 12px 24px}
/* 7 寸屏 1024x600：压紧一点，整页不滚动 */
@media (max-height:660px){
 .wrap{padding:6px 10px 10px;zoom:0.9}
 h1{font-size:16px;margin:2px 0 8px}
 .cur{padding:10px;margin-bottom:8px}
 .cur .t{font-size:22px;margin:2px 0 4px}
 .cur .r{margin-top:4px}
 .big{padding:16px;font-size:21px}
 .grid button{padding:10px 6px;font-size:14px}
 .stop{padding:12px;font-size:15px;margin-top:4px}
 .restart{padding:10px;font-size:14px;margin-top:6px}
 .shots{margin-top:8px}
}
h1{font-size:17px;margin:4px 0 10px;font-weight:600;display:flex;justify-content:space-between;align-items:center;text-shadow:0 1px 6px #000}
.stat{font-size:12px;color:#adada6;font-weight:400}
.cur{background:linear-gradient(135deg,#2b2721,#232019);border:1px solid #433d34;border-radius:14px;padding:14px;margin-bottom:12px}
.cur .now{font-size:13px;color:#f5bd59;letter-spacing:.5px}
.cur .t{font-size:26px;font-weight:700;margin:4px 0 6px}
.cur .h{font-size:13px;color:#d8d4ca}
.cur .r{font-size:12px;color:#adada6;margin-top:8px}
.big{display:block;width:100%;border:0;border-radius:16px;padding:22px;font-size:22px;font-weight:700;color:#241b08;
 background:linear-gradient(135deg,#f5bd59,#dfa644);box-shadow:0 6px 18px rgba(245,189,89,.22);margin-bottom:10px}
.big:active{transform:scale(.985)}
.big[disabled]{background:#2b2721;color:#6b675f;box-shadow:none}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin:10px 0}
.grid button{border:1px solid #433d34;background:#282521;color:#f4f2ed;border-radius:12px;padding:14px 8px;font-size:15px}
.grid button.done{border-color:#8dd5a9;color:#8dd5a9}
.grid button:active{background:#3a342c}
.stop{width:100%;border:1px solid #7a3a34;background:#3a1f1c;color:#f5a59a;border-radius:12px;padding:16px;font-size:17px;font-weight:700;margin-top:6px}
.restart{width:100%;border:1px solid #433d34;background:#201e1b;color:#adada6;border-radius:12px;padding:13px;font-size:15px;margin-top:8px}
.shots{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:10px}
.shot{background:#201e1b;border:1px solid #433d34;border-radius:10px;overflow:hidden}
.shot img{width:100%;display:block;background:#000}
.shot .m{padding:6px 8px;font-size:11px;color:#adada6;line-height:1.5}
.hit{color:#f5bd59;font-weight:600}
.ok{color:#8dd5a9}
a.link{display:block;text-align:center;background:#392f1e;color:#f5bd59;border-radius:12px;padding:14px;margin-top:10px;text-decoration:none;font-size:16px;font-weight:600}
.toast{position:fixed;left:50%;bottom:24px;transform:translateX(-50%);background:#392f1e;border:1px solid #73572a;color:#f4f2ed;
 padding:10px 16px;border-radius:10px;font-size:14px;opacity:0;transition:.25s;pointer-events:none}
.toast.on{opacity:1}
</style>

<link rel="stylesheet" href="http://127.0.0.1:8015/guizang-midnight.css?v=14"><script src="http://127.0.0.1:8015/lunqu-claude-plugin.js?v=14"></script><style id="guizang-midnight">h1,.cur .t{color:var(--ink)!important;font-weight:800!important;}.stat,.cur .h,.cur .r,.shot .m{color:var(--muted)!important;font-weight:700!important;}.cur .now{background:var(--badge-bg)!important;color:var(--accent)!important;font-weight:800!important;border:2px solid var(--line)!important;padding:3px 9px!important;border-radius:3px!important;}.grid button,.restart{background:var(--surface)!important;color:var(--ink)!important;border:var(--bw) solid var(--line)!important;font-weight:800!important;}.grid button.done{background:var(--good-bg)!important;color:var(--good-fg)!important;border-color:var(--good-fg)!important;}button.big,.go,#mainBtn{background:var(--accent)!important;color:var(--accent-ink)!important;border:var(--bw) solid var(--line-strong)!important;font-weight:800!important;}.stop{background:var(--bad-bg)!important;color:var(--bad-fg)!important;border:var(--bw) solid var(--bad-fg)!important;font-weight:800!important;}a.link{background:var(--surface-2)!important;color:var(--ink)!important;border:var(--bw) solid var(--line-strong)!important;border-radius:4px!important;font-weight:800!important;}.hit{color:var(--bad-fg)!important;font-weight:800!important;}.ok{color:var(--good-fg)!important;font-weight:800!important;}.toast{background:var(--surface)!important;color:var(--ink)!important;border:2px solid var(--line-strong)!important;font-weight:800!important;}</style></head><body><div class="wrap">

<h1>巷道巡检 <span class="stat" id="stat">连接中…</span></h1>

<div class="cur">
  <div class="now">当前应做</div>
  <div class="t" id="curT">—</div>
  <div class="h" id="curH"></div>
  <div class="r" id="curR"></div>
</div>

<button class="big" id="next" onclick="nextStep()">下一步</button>

<div class="grid" id="steps"></div>

<div class="shots" id="shots"></div>

<a class="link" id="rep" href="#" style="display:none" target="_blank">打开报告页</a>
<button class="stop" onclick="estop()">■ 急停</button>
<button class="restart" id="rst" onclick="askReset()">↻ 重新开始（清空本次进度，从 ① 再来一遍）</button>
<div style="text-align:center;font-size:11px;color:#6b675f;margin-top:10px">页面 v9 · 声音只从车出（任何设备都不播）</div>
</div>
<div class="toast" id="toast"></div>
<script>
const STEPS=[{n:1,t:"开始巡检",h:"起身，车头朝巷道"},{n:2,t:"进入巷道",h:"停在巷口再按"},
 {n:3,t:"拍第一处",h:"巷道中段停下，车停稳"},{n:4,t:"拍第二处",h:"再往前一段，停稳"},
 {n:5,t:"到达尽头",h:"尽头停下"},{n:6,t:"巡检结束",h:"出报告"}];
let S={},busy=false;
function toast(m){const el=document.getElementById('toast');el.textContent=m;el.classList.add('on');
 clearTimeout(window._t);window._t=setTimeout(()=>el.classList.remove('on'),2200);}
function fmt(n){return n;}
function render(){
 const done=S.step||0;
 const cur=STEPS.find(s=>s.n===done+1);
 document.getElementById('stat').textContent=(done>=1&&done<6)?("进行中 "+done+"/6"):(done>=6?"已完成":"未开始");
 document.getElementById('curT').textContent=cur?cur.t:"已全部完成 ✓";
 document.getElementById('curH').textContent=cur?cur.h:(S.step>=6?"可以打印报告了":"");
 document.getElementById('curR').textContent=(S.found?("已检出裂缝 "+S.found+" 处 · "):"")+(S.shots?("已拍 "+S.shots.length+" 张"):"");
 const nb=document.getElementById('next');
 nb.disabled=busy||!cur; nb.textContent=cur?("▶ "+cur.t):"✓ 全部完成";
 const box=document.getElementById('steps');box.innerHTML='';
 STEPS.forEach(s=>{const b=document.createElement('button');
  b.textContent=(s.n<=done?"✓ ":"")+s.n+" "+s.t;
  if(s.n<=done)b.className='done';
  b.onclick=()=>go(s.n,true);box.appendChild(b);});
 const sh=document.getElementById('shots');sh.innerHTML='';
 (S.shots||[]).slice(-6).forEach(x=>{
  if(!x.url_annot){return;}
  const d=document.createElement('div');d.className='shot';
  d.innerHTML='<img src="'+x.url_annot+'"><div class="m">'+x.cam+' · '+
   (x.found?'<span class="hit">裂缝 '+(x.width_mm||"")+' mm</span>':'<span class="ok">未见裂缝</span>')+
   ' · '+(x.ts||'')+'</div>';
  sh.appendChild(d);});
 document.getElementById('rep').style.display=(done>=6)?'block':'none';
}
async function go(n,force){
 if(busy)return;busy=true;document.getElementById('next').disabled=true;
 try{
  const r=await fetch('/api/step?n='+n+'&t='+Date.now());
  const d=await r.json();
  if(d.ok){toast("第"+n+"步完成 "+d.ms+" ms");}
  else{toast("失败："+(d.error||"?"));}
 }catch(e){toast("网络错误");}
 busy=false;await refresh();
}
function nextStep(){const n=(S.step||0)+1;if(n<=6)go(n);}
async function estop(){
 toast("已急停");
 try{await fetch('/api/estop?t='+Date.now(),{cache:'no-store'});}catch(e){toast("急停指令没发出去！直接关车电");}
}
let rstArmed=false,rstTimer=null;
const RST_TEXT='↻ 重新开始（清空本次进度，从 ① 再来一遍）';
function rstStyle(b,armed){
  b.textContent=armed?'⚠ 再按一次，确认清空进度':RST_TEXT;
  b.style.borderColor=armed?'#d6a24a':'#433d34';
  b.style.color=armed?'#f5bd59':'#adada6';
}
function askReset(){
  const b=document.getElementById('rst');
  if(!rstArmed){
    rstArmed=true;rstStyle(b,true);toast('再按一次确认清空');
    clearTimeout(rstTimer);
    rstTimer=setTimeout(()=>{rstArmed=false;rstStyle(b,false);},5000);
    return;
  }
  clearTimeout(rstTimer);rstArmed=false;rstStyle(b,false);
  doReset();
}
async function doReset(){
  toast('正在重置…');
  try{
    const r=await fetch('/api/reset?t='+Date.now(),{cache:'no-store'});
    const d=await r.json();
    toast(d.ok?'已重置，从 ① 开始':'重置失败');
  }catch(e){toast('网络错误，检查是否连着车');}
  await refresh();
}
async function refresh(){
 try{const r=await fetch('/api/state');S=await r.json();}catch(e){}
 render();
}
document.getElementById('rep').href='http://'+location.hostname+':8003/report?batch=0';
refresh();setInterval(refresh,1000);
</script></body></html>"""


# ---------------------------------------------------------------- HTTP
class H(BaseHTTPRequestHandler):
    server_version = "manual-flow/1.0"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="text/html; charset=utf-8", extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8")

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        p = u.path

        if p == "/":
            return self._send(200, PAGE, extra={"Server-Timing": "flow"})

        if p == "/api/state":
            with LOCK:
                snap = dict(STATE)
            snap["steps"] = STEPS
            return self._json(snap)

        if p == "/api/step":
            try:
                n = int(q.get("n", ["0"])[0])
            except ValueError:
                return self._json({"ok": False, "error": "n 不是数字"}, 400)
            last = STATE.get("_last", {})
            if not q.get("force") and last.get("n") == n and time.time() - last.get("t", 0) < COOLDOWN:
                return self._json({"ok": False, "error": "刚按过，等一下"})
            res = do_step(n)
            if res.get("ok"):
                STATE["_last"] = {"n": n, "t": time.time()}
            return self._json(res)

        if p == "/api/reset":
            with LOCK:
                STATE.update({"step": 0, "started_at": None, "shots": [], "found": 0, "log": []})
                STATE.pop("_last", None)
                save()
            return self._json({"ok": True})

        if p == "/api/estop":
            return self._json({"ok": estop()})

        m = re.match(r"^/shots/(.+)$", p)
        if m:
            try:
                data = http_get("%s/shots/%s" % (DEFECT, m.group(1)), timeout=10)
                return self._send(200, data, "image/jpeg")
            except Exception as e:
                return self._json({"ok": False, "error": str(e)}, 404)

        if p == "/health":
            ok = True
            info = {}
            for name, url in (("defect", DEFECT + "/health"), ("sensor", SENSOR + "/")):
                try:
                    http_get(url, timeout=3)
                    info[name] = True
                except Exception:
                    info[name] = False
                    ok = False
            return self._json({"ok": ok, "deps": info})

        return self._send(404, "not found", "text/plain; charset=utf-8")


def main():
    load()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), H)
    print("manual-flow on :%d  state=%s" % (PORT, STATE_PATH))
    srv.serve_forever()


if __name__ == "__main__":
    main()
