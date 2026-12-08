#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""轮曲 · 透明桌面动态 HUD 仪表盘（含四路实时传感器 + 雷达/双摄/STM32 心跳）"""
import json
import math
import socket
import subprocess
import threading
import time
import urllib.request

import cairo
import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk

WIN_X, WIN_Y = 36, 120
WIN_W, WIN_H = 396, 366

STATE = {
    "cpu": 0.0,
    "mem_pct": 0.0,
    "mem_used": 0.0,
    "mem_tot": 4.0,
    "temp_c": 0.0,
    "throttled": "0x0",
    "ip": "--",
    "cam_fps": 0.0,
    "cam_ok": False,
    "usb_ok": False,
    "lidar_ok": False,
    "stm_ok": False,
    "def_ok": False,
    "flow_ok": False,
    "env_th": "--",
    "env_lig": "--",
    "env_mq2": "--",
    "env_dist": "--",
}
LOCK = threading.Lock()


def read_cpu_sample():
    with open("/proc/stat", "r") as f:
        parts = [int(x) for x in f.readline().split()[1:8]]
    return parts[3] + parts[4], sum(parts)


def read_mem():
    info = {}
    with open("/proc/meminfo", "r") as f:
        for line in f:
            k, v = line.split(":", 1)
            info[k] = int(v.strip().split()[0])
    tot = info.get("MemTotal", 1)
    used = max(0, tot - info.get("MemAvailable", 0))
    return (used / tot) * 100.0, used / (1024 * 1024), tot / (1024 * 1024)


def read_temp():
    try:
        with open("/sys/class/thermal/thermal_zone0/temp") as f:
            return int(f.read().strip()) / 1000.0
    except Exception:
        return 0.0


def read_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "离线"


def read_throttled():
    try:
        return subprocess.check_output(["vcgencmd", "get_throttled"], text=True, timeout=1.0).strip().split("=")[-1]
    except Exception:
        return "?"


def fetch_json(url, timeout=0.45):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return None


def fetch_ok(url, timeout=0.35):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return 200 <= r.status < 400
    except Exception:
        return False


def port_open(port, timeout=0.25):
    s = socket.socket()
    s.settimeout(timeout)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    except Exception:
        return False
    finally:
        s.close()


def poller():
    prev_idle, prev_tot = read_cpu_sample()
    prev_frames = None
    prev_t = time.monotonic()
    tick = 0
    while True:
        time.sleep(0.5 if tick < 2 else 1.5)
        tick += 1
        now = time.monotonic()
        idle, tot = read_cpu_sample()
        d_tot = max(1, tot - prev_tot)
        cpu = max(0.0, min(100.0, (1.0 - (idle - prev_idle) / d_tot) * 100.0))
        prev_idle, prev_tot = idle, tot

        mem_pct, mem_used, mem_tot = read_mem()
        temp_c = read_temp()

        c8001 = fetch_json("http://127.0.0.1:8001/stats.json")
        cam_ok = bool(c8001 and c8001.get("ok"))
        cam_fps = STATE["cam_fps"]
        if c8001 and "frames" in c8001:
            fr = c8001["frames"]
            if prev_frames is not None and fr >= prev_frames and (now - prev_t) > 0.2:
                cam_fps = min(60.0, (fr - prev_frames) / (now - prev_t))
            prev_frames = fr
            prev_t = now

        c8013 = fetch_json("http://127.0.0.1:8013/state")
        usb_ok = bool(c8013 and c8013.get("frames", 0) > 0 and not c8013.get("err"))

        c8002 = fetch_json("http://127.0.0.1:8002/data")
        stm_ok = bool(c8002 and c8002.get("ok"))
        env_th = f"{c8002['th']:.1f}°C" if c8002 and c8002.get("th") is not None else "--"
        env_lig = str(c8002["lig"]) if c8002 and c8002.get("lig") is not None else "--"
        env_mq2 = str(c8002["mq2"]) if c8002 and c8002.get("mq2") is not None else "--"
        dmm = c8002.get("dist_mm") if c8002 else None
        env_dist = f"{dmm/10:.0f}cm" if isinstance(dmm, (int, float)) and dmm >= 0 else "--"

        def_ok = fetch_ok("http://127.0.0.1:8003/health")
        flow_ok = fetch_ok("http://127.0.0.1:8010/api/state")
        lidar_ok = port_open(9090) or port_open(8000)

        ip = STATE["ip"]
        throt = STATE["throttled"]
        if tick == 1 or tick % 4 == 0:
            ip = read_ip()
            throt = read_throttled()

        with LOCK:
            STATE.update({
                "cpu": cpu, "mem_pct": mem_pct, "mem_used": mem_used, "mem_tot": mem_tot,
                "temp_c": temp_c, "throttled": throt, "ip": ip, "cam_fps": cam_fps,
                "cam_ok": cam_ok, "usb_ok": usb_ok, "lidar_ok": lidar_ok,
                "stm_ok": stm_ok, "def_ok": def_ok, "flow_ok": flow_ok,
                "env_th": env_th, "env_lig": env_lig, "env_mq2": env_mq2, "env_dist": env_dist,
            })


def rounded_rect(cr, x, y, w, h, r):
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def draw_ring(cr, cx, cy, r, pct, color, label, val_str, sub_str):
    start = -math.pi / 2
    cr.set_line_width(7.0)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_source_rgba(1.0, 1.0, 1.0, 0.22)
    cr.new_path()
    cr.arc(cx, cy, r, 0, 2 * math.pi)
    cr.stroke()

    frac = max(0.02, min(1.0, pct / 100.0))
    end = start + frac * 2 * math.pi
    cr.set_line_width(11.0)
    cr.set_source_rgba(color[0], color[1], color[2], 0.22)
    cr.new_path()
    cr.arc(cx, cy, r, start, end)
    cr.stroke()

    cr.set_line_width(6.5)
    cr.set_source_rgba(color[0], color[1], color[2], 0.95)
    cr.new_path()
    cr.arc(cx, cy, r, start, end)
    cr.stroke()

    cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    cr.set_font_size(14.5)
    cr.set_source_rgba(0.96, 0.96, 0.98, 0.98)
    ext = cr.text_extents(val_str)
    cr.move_to(cx - ext.width / 2 - ext.x_bearing, cy + 2)
    cr.show_text(val_str)

    cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
    cr.set_font_size(9.5)
    cr.set_source_rgba(0.74, 0.80, 0.90, 0.90)
    ext2 = cr.text_extents(sub_str)
    cr.move_to(cx - ext2.width / 2 - ext2.x_bearing, cy + 16)
    cr.show_text(sub_str)

    cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    cr.set_font_size(11.0)
    cr.set_source_rgba(0.88, 0.92, 0.97, 0.95)
    ext3 = cr.text_extents(label)
    cr.move_to(cx - ext3.width / 2 - ext3.x_bearing, cy + r + 18)
    cr.show_text(label)


class HudWindow(Gtk.Window):
    def __init__(self):
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.set_title("lunqu-hud")
        self.set_default_size(WIN_W, WIN_H)
        self.set_size_request(WIN_W, WIN_H)
        self.set_decorated(False)
        self.set_resizable(False)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_accept_focus(False)
        self.set_type_hint(Gdk.WindowTypeHint.DESKTOP)
        self.set_keep_below(True)
        self.stick()
        self.set_app_paintable(True)
        css = Gtk.CssProvider()
        css.load_from_data(b"window { background-color: transparent; }")
        self.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        visual = self.get_screen().get_rgba_visual()
        if visual is not None:
            self.set_visual(visual)

        self.connect("draw", self.on_draw)
        self.connect("realize", self.on_realize)
        self.move(WIN_X, WIN_Y)
        GLib.timeout_add(1000, self.on_tick)

    def on_realize(self, *_):
        self.move(WIN_X, WIN_Y)
        mask = cairo.ImageSurface(cairo.FORMAT_A1, WIN_W, WIN_H)
        mcr = cairo.Context(mask)
        rounded_rect(mcr, 1, 1, WIN_W - 2, WIN_H - 2, 16)
        mcr.fill()
        self.shape_combine_region(Gdk.cairo_region_create_from_surface(mask))
        self.input_shape_combine_region(cairo.Region(cairo.RectangleInt(0, 0, 0, 0)))

    def on_tick(self):
        self.queue_draw()
        return True

    def on_draw(self, widget, cr):
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)

        with LOCK:
            st = dict(STATE)

        rounded_rect(cr, 1.5, 1.5, WIN_W - 3, WIN_H - 3, 16)
        cr.set_source_rgba(16 / 255, 20 / 255, 28 / 255, 0.78)
        cr.fill_preserve()
        cr.set_line_width(2.4)
        cr.set_source_rgba(228 / 255, 178 / 255, 96 / 255, 0.78)
        cr.stroke()

        # Accent bar
        rounded_rect(cr, 18, 18, 4, 34, 2)
        cr.set_source_rgba(217 / 255, 119 / 255, 87 / 255, 0.95)
        cr.fill()

        now_t = time.localtime()
        t_str = time.strftime("%H:%M:%S", now_t)
        wds = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
        d_str = f"{time.strftime('%Y-%m-%d', now_t)}  {wds[now_t.tm_wday]}"

        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(26)
        cr.set_source_rgba(0.97, 0.96, 0.94, 0.98)
        cr.move_to(30, 41)
        cr.show_text(t_str)

        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(11.0)
        cr.set_source_rgba(0.76, 0.74, 0.70, 0.92)
        cr.move_to(30, 58)
        cr.show_text(d_str)

        pwr_ok = st["throttled"] == "0x0"
        pwr_col = (110 / 255, 231 / 255, 183 / 255) if pwr_ok else (248 / 255, 113 / 255, 113 / 255)
        pwr_txt = "供电正常" if pwr_ok else f"欠压 {st['throttled']}"

        rounded_rect(cr, WIN_W - 118, 18, 100, 20, 10)
        cr.set_source_rgba(pwr_col[0], pwr_col[1], pwr_col[2], 0.16)
        cr.fill_preserve()
        cr.set_line_width(2.0)
        cr.set_source_rgba(pwr_col[0], pwr_col[1], pwr_col[2], 0.90)
        cr.stroke()
        cr.arc(WIN_W - 106, 28, 3.5, 0, 2 * math.pi)
        cr.set_source_rgba(pwr_col[0], pwr_col[1], pwr_col[2], 0.95)
        cr.fill()
        cr.set_font_size(10.5)
        cr.move_to(WIN_W - 97, 32)
        cr.show_text(pwr_txt)

        cr.set_font_size(10.5)
        cr.set_source_rgba(245 / 255, 189 / 255, 89 / 255, 0.95)
        ip_txt = f"IP {st['ip']}"
        ext_ip = cr.text_extents(ip_txt)
        cr.move_to(WIN_W - 18 - ext_ip.width, 56)
        cr.show_text(ip_txt)

        cr.set_line_width(1.8)
        cr.set_source_rgba(1, 1, 1, 0.24)
        cr.move_to(18, 72)
        cr.line_to(WIN_W - 18, 72)
        cr.stroke()

        cy = 132
        draw_ring(cr, 72, cy, 40, st["cpu"], (56 / 255, 189 / 255, 248 / 255),
                  "CPU 负载", f"{st['cpu']:.0f}%", f"{st['temp_c']:.1f}°C")
        draw_ring(cr, 198, cy, 40, st["mem_pct"], (217 / 255, 119 / 255, 87 / 255),
                  "内存占用", f"{st['mem_pct']:.0f}%", f"{st['mem_used']:.1f}/{st['mem_tot']:.0f}G")
        fps_pct = min(100.0, (st["cam_fps"] / 30.0) * 100.0)
        draw_ring(cr, 324, cy, 40, fps_pct, (110 / 255, 231 / 255, 183 / 255),
                  "视觉帧率", f"{st['cam_fps']:.0f}", "FPS")

        cr.set_line_width(1.8)
        cr.set_source_rgba(1, 1, 1, 0.24)
        cr.move_to(18, 204)
        cr.line_to(WIN_W - 18, 204)
        cr.stroke()

        # 4 Live Sensor Cards (温度 / 光照 / 气敏 / 声呐)
        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(10.5)
        cr.set_source_rgba(0.86, 0.84, 0.80, 0.92)
        cr.move_to(18, 222)
        cr.show_text("> 车体实时传感器")

        cards = [
            ("温度", st["env_th"], (217 / 255, 119 / 255, 87 / 255)),
            ("光照", st["env_lig"], (245 / 255, 189 / 255, 89 / 255)),
            ("气敏", st["env_mq2"], (56 / 255, 189 / 255, 248 / 255)),
            ("测距", st["env_dist"], (110 / 255, 231 / 255, 183 / 255)),
        ]
        cw = 84
        gap = 8
        for i, (k, v, col) in enumerate(cards):
            cx0 = 18 + i * (cw + gap)
            rounded_rect(cr, cx0, 232, cw, 48, 8)
            cr.set_source_rgba(1, 1, 1, 0.08)
            cr.fill_preserve()
            cr.set_line_width(2.2)
            cr.set_source_rgba(col[0], col[1], col[2], 0.80)
            cr.stroke()
            cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(9.5)
            cr.set_source_rgba(0.75, 0.74, 0.70, 0.92)
            cr.move_to(cx0 + 9, 248)
            cr.show_text(k)
            cr.set_font_size(13.5)
            cr.set_source_rgba(0.97, 0.96, 0.94, 0.98)
            cr.move_to(cx0 + 9, 270)
            cr.show_text(v)

        # 6 Service Heartbeat Pills (including LD14P 雷达!)
        cr.set_font_size(10.5)
        cr.set_source_rgba(0.86, 0.84, 0.80, 0.92)
        cr.move_to(18, 300)
        cr.show_text("> 核心服务心跳")

        svcs = [
            ("IMX219", st["cam_ok"]),
            ("USB", st["usb_ok"]),
            ("雷达", st["lidar_ok"]),
            ("缺陷", st["def_ok"]),
            ("流程", st["flow_ok"]),
            ("STM32", st["stm_ok"]),
        ]
        sx = 18
        sy = 310
        for name, ok in svcs:
            pw = 58 if len(name) >= 5 else 54
            rounded_rect(cr, sx, sy, pw, 26, 13)
            col = (110 / 255, 231 / 255, 183 / 255) if ok else (248 / 255, 113 / 255, 113 / 255)
            cr.set_source_rgba(col[0], col[1], col[2], 0.14 if ok else 0.10)
            cr.fill_preserve()
            cr.set_line_width(2.0)
            cr.set_source_rgba(col[0], col[1], col[2], 0.88 if ok else 0.60)
            cr.stroke()
            cr.arc(sx + 9, sy + 13, 3.0, 0, 2 * math.pi)
            cr.set_source_rgba(col[0], col[1], col[2], 0.96)
            cr.fill()
            cr.set_font_size(9.2)
            cr.set_source_rgba(0.95, 0.95, 0.96, 0.95)
            cr.move_to(sx + 16, sy + 16.5)
            cr.show_text(name)
            sx += pw + 5

        return False


def main():
    threading.Thread(target=poller, daemon=True).start()
    win = HudWindow()
    win.show_all()
    Gtk.main()


if __name__ == "__main__":
    main()
