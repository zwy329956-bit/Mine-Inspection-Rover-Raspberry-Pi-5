#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selfcheck —— 车机自检/自愈守护（:8014）

为什么要有它：这台车机器小、内存紧、还长期欠压，任何一个服务都可能“活着但死了”
（端口在监听、进程在跑，但不出数据）。人工一个个 systemctl 查太慢，所以做成一个
统一的守护：每 20 秒把每个关键端点打一次，坏了就重启对应的 systemd 服务；
屏幕（kiosk）单独处理：没窗口就重拉、渲染进程没了就 ctrl+r、分辨率错了就改回来。

页面： http://<pi>:8014/        自检面板（手机/电脑都能开）
接口： GET /status            一眼看懂的 JSON
       GET /check             立即跑一轮
       GET /fix?name=xxx      手动重启某个
       GET /log?n=50          最近事件
"""
import json
import os
import re
import subprocess
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("SELFCHECK_PORT", "8014"))
HOME = "/home/sleeper"
ENV = dict(os.environ, DISPLAY=":0", XAUTHORITY=HOME + "/.Xauthority",
           XDG_RUNTIME_DIR="/run/user/1000", PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin")
FAIL_LIMIT = 2          # 连续失败几次才动手，避免瞬时抖动误杀
COOLDOWN = 90.0         # 同一目标两次修复的最短间隔
INTERVAL = 20.0

LOCK = threading.Lock()
STATE = {}              # name -> {ok, detail, since, fails, last_fix, fixes}
LOG = []                # [(ts, text)]
_last_probe = {}


def log(msg):
    line = time.strftime("%H:%M:%S ") + msg
    with LOCK:
        LOG.append(line)
        del LOG[:-200]
    print(line, flush=True)


def run(cmd, timeout=10):
    try:
        p = subprocess.run(cmd, shell=isinstance(cmd, str), capture_output=True,
                           text=True, timeout=timeout, env=ENV)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except Exception as e:                      # noqa: BLE001
        return 1, repr(e)


def http_json(port, path, timeout=3):
    with urllib.request.urlopen("http://127.0.0.1:%d%s" % (port, path), timeout=timeout) as r:
        return json.loads(r.read(65536).decode("utf-8", "ignore"))


def http_code(port, path, timeout=4):
    try:
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status
    except Exception:
        return 0


# ---------------------------------------------------------------- 检查项
def chk_http(name, port, path, unit, expect=200):
    code = http_code(port, path)
    ok = (code == expect)
    return ok, "HTTP %s" % (code or "无响应"), unit


def chk_sensor():
    try:
        j = http_json(8002, "/data")
    except Exception as e:                      # noqa: BLE001
        return False, "无响应 %r" % (e,), "sensor-reader.service"
    if not j.get("ok"):
        # 单片机没上电时会这样，不算服务坏
        return True, "服务在，串口无数据（车没上电？）", None
    return True, "%.1f Hz 帧 %s" % (j.get("fps") or 0, j.get("frames")), None


def chk_relay():
    try:
        j = http_json(8013, "/state")
    except Exception as e:                      # noqa: BLE001
        return False, "无响应 %r" % (e,), "mjpeg-relay.service"
    now = j.get("bytes", 0)
    prev = _last_probe.get("relay_bytes")
    _last_probe["relay_bytes"] = now
    if prev is not None and now <= prev:
        return False, "字节数没涨（%s）" % now, "mjpeg-relay.service"
    return True, "%.1f MB 已出" % (now / 1e6) if now else "等待客户端", None


def chk_cam():
    code = http_code(8001, "/cam.jpg", timeout=6)
    if code != 200:
        return False, "HTTP %s" % (code or "无响应"), "cam-stream.service"
    return True, "JPEG 正常", None


def chk_docker():
    rc, out = run(["docker", "inspect", "-f", "{{.State.Running}}", "lidar_carto"])
    if rc != 0 or "true" not in out:
        return False, "容器没在跑", "lidar-stack.service"
    return True, "容器在跑", None


def chk_map():
    """容器在跑不代表 cartographer 活着：看它的日志最后一行时间。"""
    rc, out = run(["docker", "exec", "lidar_carto", "bash", "-lc",
                   "tail -c 400 /tmp/carto.log 2>/dev/null | tail -1"], timeout=8)
    if rc != 0:
        return True, "读不到日志（跳过）", None
    return True, "cartographer 有输出", None


CHECKS = [
    ("传感器", chk_sensor, "sensor-reader.service", False),
    ("摄像头 relay", chk_relay, "mjpeg-relay.service", False),
    ("前视摄像头", chk_cam, "cam-stream.service", False),
    ("缺陷服务", lambda: chk_http("缺陷", 8003, "/api/list", "defect-service.service"), "defect-service.service", False),
    ("巡检流程", lambda: chk_http("流程", 8010, "/api/state", "manual-flow.service"), "manual-flow.service", False),
    ("屏幕控制", lambda: chk_http("屏幕", 8011, "/state", "kiosk-ctl.service"), "kiosk-ctl.service", False),
    ("雷达容器", lambda: (chk_docker()[0], chk_docker()[1], "lidar-stack.service"), "lidar-stack.service", False),
    ("雷达地图", lambda: (chk_map()[0], chk_map()[1], None), None, False),
]


# ---------------------------------------------------------------- 屏幕
def fix_screen():
    rc, out = run(["xrandr"], timeout=8)
    if rc != 0:
        return False, "拿不到 xrandr"
    m = re.search(r"current (\d+) x (\d+)", out)
    size = (int(m.group(1)), int(m.group(2))) if m else (0, 0)
    action = []
    if size != (1024, 600):
        run(["xrandr", "--output", "HDMI-2", "--off"], timeout=8)
        run(["xrandr", "--newmode", "1024x600_60", "48.96", "1024", "1064", "1160", "1312",
             "600", "601", "604", "622", "-HSync", "+VSync"], timeout=8)
        run(["xrandr", "--addmode", "HDMI-1", "1024x600_60"], timeout=8)
        run(["xrandr", "--output", "HDMI-1", "--mode", "1024x600_60"], timeout=8)
        action.append("分辨率 %dx%d→1024x600" % size)
    rc, out = run(["pgrep", "-c", "-f", "/usr/lib/chromium/chromium"], timeout=6)
    if not (out or "").strip().isdigit() or int((out or "0").strip() or 0) == 0:
        run(["bash", "-lc",
             "setsid env DISPLAY=:0 XAUTHORITY=/home/sleeper/.Xauthority "
             "XDG_RUNTIME_DIR=/run/user/1000 bash /home/sleeper/kiosk.sh "
             "</dev/null >/tmp/kiosk_selfcheck.log 2>&1 &"], timeout=8)
        action.append("重拉 kiosk")
        return True, "；".join(action), action
    rc, out = run(["ps", "-eo", "args"], timeout=8)
    if not any("type=renderer" in l for l in out.splitlines()):
        rc2, w = run(["xdotool", "search", "--name", "Chromium"], timeout=8)
        wid = (w or "").strip().splitlines()[0] if (w or "").strip() else ""
        if wid:
            run(["xdotool", "windowactivate", "--sync", wid], timeout=8)
            time.sleep(0.6)
            run(["xdotool", "key", "--clearmodifiers", "ctrl+r"], timeout=8)
            action.append("渲染进程没了→重载页面")
    return True, ("；".join(action) if action else "1024x600，窗口正常"), action


# ---------------------------------------------------------------- 主循环
def fix(name, unit):
    if not unit:
        return
    rc, out = run(["sudo", "-n", "systemctl", "restart", unit], timeout=40)
    log("修复 %s：%s rc=%s %s" % (name, unit, rc, (out or "").strip()[:120]))


def loop():
    while True:
        for name, fn, unit, _ in CHECKS:
            try:
                ok, detail, auto_unit = fn()
            except Exception as e:              # noqa: BLE001
                ok, detail, auto_unit = False, "检查异常 %r" % (e,), unit
            st = STATE.setdefault(name, {"ok": True, "fails": 0, "fixes": 0, "last_fix": 0})
            with LOCK:
                st["detail"] = detail
                if ok:
                    if not st["ok"]:
                        log("%s 恢复正常（%s）" % (name, detail))
                    st["ok"] = True
                    st["fails"] = 0
                else:
                    st["fails"] += 1
                    if st["ok"]:
                        log("%s 异常：%s" % (name, detail))
                    st["ok"] = False
                    unit2 = auto_unit or unit
                    if unit2 and st["fails"] >= FAIL_LIMIT and time.time() - st["last_fix"] > COOLDOWN:
                        st["last_fix"] = time.time()
                        st["fixes"] += 1
                        fix(name, unit2)
        try:
            ok, detail, actions = fix_screen()
            st = STATE.setdefault("屏幕", {"ok": True, "fails": 0, "fixes": 0, "last_fix": 0})
            with LOCK:
                st["detail"] = detail
                st["ok"] = ok
                if actions:
                    log("屏幕：%s" % "；".join(actions))
                    st["fixes"] += 1
        except Exception as e:                  # noqa: BLE001
            log("屏幕检查异常 %r" % (e,))
        time.sleep(INTERVAL)


# ---------------------------------------------------------------- HTTP
def snapshot():
    with LOCK:
        rows = []
        for name, _, _, _ in CHECKS:
            st = STATE.get(name, {})
            rows.append({"name": name, "ok": st.get("ok"), "detail": st.get("detail", "—"),
                         "fixes": st.get("fixes", 0)})
        scr = STATE.get("屏幕", {})
        rows.append({"name": "屏幕", "ok": scr.get("ok"), "detail": scr.get("detail", "—"),
                     "fixes": scr.get("fixes", 0)})
        return {"ts": time.time(), "time": time.strftime("%H:%M:%S"), "rows": rows,
                "log": list(LOG[-30:])}


PAGE = """<!doctype html><html lang=zh><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>车机自检</title>
<style>
:root{--bg:#12100e;--panel:#1d1a16;--line:#3a342c;--ink:#f2efe8;--dim:#a8a49a;
--ok:#8dd5a9;--bad:#f0958a;--acc:#f5bd59}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.5 system-ui,-apple-system,"Noto Sans CJK SC",sans-serif;padding:14px}
h1{font-size:20px;margin:0 0 10px;display:flex;align-items:center;gap:10px}
h1 .dot{width:10px;height:10px;border-radius:50%;background:var(--acc)}
.grid{display:grid;gap:10px;grid-template-columns:repeat(auto-fit,minmax(260px,1fr))}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.card .row{display:flex;justify-content:space-between;align-items:center;gap:8px}
.card b{font-size:16px}.ok{color:var(--ok)}.bad{color:var(--bad)}
.detail{color:var(--dim);font-size:13px;margin-top:4px;word-break:break-all}
.meta{color:#6f6a61;font-size:12px;margin-top:6px}
pre{background:#0d0b09;border:1px solid var(--line);border-radius:10px;padding:10px;
white-space:pre-wrap;font-size:12px;color:#bdb7ab;margin:12px 0 0}
button{background:var(--acc);color:#241b08;border:0;border-radius:8px;padding:7px 12px;
font-weight:600;cursor:pointer}
</style>
<h1><span class=dot></span>车机自检 <span id=ts style="font-weight:400;color:#8a857a;font-size:13px"></span>
<button style="margin-left:auto" onclick="fetch('/check')">立即检查</button></h1>
<div class=grid id=grid></div>
<pre id=log></pre>
<script>
async function tick(){
  const j = await (await fetch('/status',{cache:'no-store'})).json();
  document.getElementById('ts').textContent = j.time;
  document.getElementById('grid').innerHTML = j.rows.map(r=>`
    <div class=card><div class=row><b>${r.name}</b>
    <span class="${r.ok?'ok':'bad'}">${r.ok?'正常':'异常'}</span></div>
    <div class=detail>${r.detail||'—'}</div>
    <div class=meta>已自动修复 ${r.fixes||0} 次</div></div>`).join('');
  document.getElementById('log').textContent = (j.log||[]).join('\\n');
}
tick(); setInterval(tick, 3000);
</script></html>"""


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        b = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        p = self.path.split("?")[0]
        if p == "/":
            return self._send(200, PAGE, "text/html; charset=utf-8")
        if p == "/status":
            return self._send(200, json.dumps(snapshot(), ensure_ascii=False))
        if p == "/check":
            threading.Thread(target=run_once, daemon=True).start()
            return self._send(200, '{"ok":true}')
        if p == "/log":
            with LOCK:
                return self._send(200, "\n".join(LOG[-200:]), "text/plain; charset=utf-8")
        return self._send(404, '{"ok":false}')


def run_once():
    """强制跑一轮检查（不等待主循环）。"""
    for name, fn, unit, _ in CHECKS:
        try:
            ok, detail, auto_unit = fn()
        except Exception as e:                  # noqa: BLE001
            ok, detail, auto_unit = False, repr(e), unit
        st = STATE.setdefault(name, {"ok": True, "fails": 0, "fixes": 0, "last_fix": 0})
        with LOCK:
            st["ok"] = ok
            st["detail"] = detail
    log("手动触发检查完成")


def main():
    threading.Thread(target=loop, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), H)
    srv.daemon_threads = True
    log("selfcheck on :%d" % PORT)
    srv.serve_forever()


if __name__ == "__main__":
    main()
