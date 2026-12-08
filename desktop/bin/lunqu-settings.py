#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""轮曲 · 系统设置中心后端 (:8016)：屏幕亮度 / PipeWire 音量 / 全局 UI 主题与排版 / 桌面 HUD 开关"""
import json
import os
import re
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CFG_PATH = os.path.expanduser("~/.config/lunqu-settings.json")
DEFAULTS = {
    "theme": "parchment",   # Claude 暖羊皮纸默认!
    "fontScale": 100,       # 94 / 100 / 108
    "boldBorder": True,     # 2.2px 粗框线默认开启
    "brightness": 100,      # 40 .. 115 (%)
    "volume": 100,          # 0 .. 150 (%)
    "muted": False,
    "hudVisible": True
}

ENV_GUI = dict(os.environ, DISPLAY=":0", XDG_RUNTIME_DIR="/run/user/1000")


def load_cfg():
    cfg = dict(DEFAULTS)
    try:
        if os.path.exists(CFG_PATH):
            with open(CFG_PATH, "r", encoding="utf-8") as f:
                cfg.update(json.load(f))
    except Exception:
        pass
    return cfg


def save_cfg(cfg):
    os.makedirs(os.path.dirname(CFG_PATH), exist_ok=True)
    with open(CFG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def apply_brightness(pct):
    pct = max(40, min(115, int(pct)))
    val = f"{pct / 100.0:.2f}"
    subprocess.run(["xrandr", "--output", "HDMI-2", "--brightness", val], env=ENV_GUI, check=False)
    return pct


def get_live_audio():
    try:
        r = subprocess.run(
            ["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"],
            env=ENV_GUI, capture_output=True, text=True, timeout=2
        )
        out = r.stdout.strip()
        m = re.search(r"([0-9]+\.[0-9]+)", out)
        vol = int(round(float(m.group(1)) * 100)) if m else None
        muted = "MUTED" in out.upper()
        return vol, muted
    except Exception:
        return None, None


def apply_volume(pct):
    pct = max(0, min(150, int(pct)))
    subprocess.run(
        ["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{pct / 100.0:.2f}"],
        env=ENV_GUI, check=False
    )
    return pct


def apply_mute(muted):
    subprocess.run(
        ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1" if muted else "0"],
        env=ENV_GUI, check=False
    )
    return bool(muted)


def play_test_voice():
    for cand in ("/home/sleeper/voice/done.wav", "/home/sleeper/voice/crack.wav"):
        if os.path.exists(cand):
            subprocess.Popen(["pw-play", cand], env=ENV_GUI, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
    return False


def is_hud_running():
    r = subprocess.run(["pgrep", "-f", "lunqu-hud.py"], capture_output=True)
    return r.returncode == 0


def apply_hud(visible):
    running = is_hud_running()
    if visible and not running:
        subprocess.Popen(
            ["python3", "/home/sleeper/bin/lunqu-hud.py"],
            env=ENV_GUI, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
        )
    elif not visible and running:
        subprocess.run(["pkill", "-f", "lunqu-hud.py"], check=False)
    return bool(visible)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Cache-Control", "no-store")

    def _json(self, code, obj):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self._cors()
        self.end_headers()
        self.wfile.write(raw)

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        if self.path.startswith("/api/state"):
            cfg = load_cfg()
            vol, muted = get_live_audio()
            if vol is not None:
                cfg["volume"] = vol
            if muted is not None:
                cfg["muted"] = muted
            cfg["hudVisible"] = is_hud_running()
            return self._json(200, {"ok": True, "settings": cfg})
        self._json(404, {"ok": False})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length) if length > 0 else b"{}"
        try:
            req = json.loads(body.decode("utf-8"))
        except Exception:
            req = {}

        if self.path.startswith("/api/test-audio"):
            ok = play_test_voice()
            return self._json(200, {"ok": ok})

        if self.path.startswith("/api/set"):
            cfg = load_cfg()
            if "theme" in req and req["theme"] in ("parchment", "frost", "topo", "bedrock"):
                cfg["theme"] = req["theme"]
            if "fontScale" in req:
                cfg["fontScale"] = max(85, min(120, int(req["fontScale"])))
            if "boldBorder" in req:
                cfg["boldBorder"] = bool(req["boldBorder"])
            if "brightness" in req:
                cfg["brightness"] = apply_brightness(req["brightness"])
            if "volume" in req:
                cfg["volume"] = apply_volume(req["volume"])
            if "muted" in req:
                cfg["muted"] = apply_mute(req["muted"])
            if "hudVisible" in req:
                cfg["hudVisible"] = apply_hud(req["hudVisible"])
            save_cfg(cfg)
            return self._json(200, {"ok": True, "settings": cfg})

        self._json(404, {"ok": False})


if __name__ == "__main__":
    cfg0 = load_cfg()
    save_cfg(cfg0)
    try:
        apply_brightness(cfg0.get("brightness", 100))
    except Exception:
        pass
    srv = ThreadingHTTPServer(("0.0.0.0", 8016), Handler)
    srv.serve_forever()
