#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""轮曲 · 底部 macOS 风格悬浮毛玻璃 Dock（GTK3 + Cairo）"""
import math
import os
import subprocess

import cairo
import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk

ICON_DIR = os.path.expanduser("~/.local/share/icons/lunqu")
APP_LAUNCH = os.path.expanduser("~/bin/lunqu-app.sh")

ITEMS = [
    {"name": "开始巡检",   "icon": "patrol.png",   "cmd": [APP_LAUNCH, "http://127.0.0.1:8010/"],            "dot": True},
    {"name": "双摄监控",   "icon": "cams.png",     "cmd": [APP_LAUNCH, "http://127.0.0.1:8015/cams.html?v=14"],   "dot": True},
    {"name": "传感器遥测", "icon": "sensors.png",  "cmd": [APP_LAUNCH, "http://127.0.0.1:8015/sensors.html?v=14"],"dot": True},
    {"name": "裂缝报告",   "icon": "defects.png",  "cmd": [APP_LAUNCH, "http://127.0.0.1:8015/defects.html?v=14"],"dot": True},
    {"name": "激光建图",   "icon": "radar.png",    "cmd": [APP_LAUNCH, "http://127.0.0.1:8015/map2.html?v=14"],   "dot": True},
    {"name": "里程标定",   "icon": "calib.png",    "cmd": [APP_LAUNCH, "http://127.0.0.1:8005/"],            "dot": False},
    {"sep": True},
    {"name": "系统设置",   "icon": "settings.png", "cmd": [APP_LAUNCH, "http://127.0.0.1:8015/settings.html?v=14"], "dot": False},
    {"name": "终端",       "icon": "terminal.png", "cmd": ["lxterminal"],                                    "dot": False},
    {"name": "文件管理",   "icon": "files.png",    "cmd": ["pcmanfm"],                                       "dot": False},
]

ICON_SIZE = 48
STEP = 60
SEP_W = 18
PAD_X = 18
PILL_H = 66
TOP_SPACE = 26  # Space for floating hover tooltip & zoom lift

# Calculate exact dock width
content_w = sum(SEP_W if it.get("sep") else STEP for it in ITEMS) - (STEP - ICON_SIZE)
PILL_W = content_w + PAD_X * 2
WIN_W = PILL_W + 16
WIN_H = TOP_SPACE + PILL_H + 10
SCREEN_W, SCREEN_H = 1024, 600
WIN_X = (SCREEN_W - WIN_W) // 2
WIN_Y = SCREEN_H - WIN_H - 4


def rounded_rect(cr, x, y, w, h, r):
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


class DockWindow(Gtk.Window):
    def __init__(self):
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.set_title("lunqu-dock")
        self.set_default_size(WIN_W, WIN_H)
        self.set_size_request(WIN_W, WIN_H)
        self.set_decorated(False)
        self.set_resizable(False)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_type_hint(Gdk.WindowTypeHint.DOCK)
        self.set_keep_above(True)
        self.stick()
        self.set_app_paintable(True)

        css = Gtk.CssProvider()
        css.load_from_data(b"window { background-color: transparent; }")
        self.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        visual = self.get_screen().get_rgba_visual()
        if visual is not None:
            self.set_visual(visual)

        self.surfaces = {}
        for it in ITEMS:
            if it.get("sep"):
                continue
            path = os.path.join(ICON_DIR, it["icon"])
            if os.path.exists(path):
                self.surfaces[it["icon"]] = cairo.ImageSurface.create_from_png(path)

        # Compute hit boxes
        self.boxes = []
        cx = 8 + PAD_X
        pill_y = TOP_SPACE
        for idx, it in enumerate(ITEMS):
            if it.get("sep"):
                self.boxes.append((idx, cx + SEP_W / 2, pill_y, SEP_W, PILL_H, True))
                cx += SEP_W
            else:
                self.boxes.append((idx, cx, pill_y + (PILL_H - ICON_SIZE) / 2 - 2, ICON_SIZE, ICON_SIZE, False))
                cx += STEP

        self.hover_idx = -1
        self.press_idx = -1

        self.add_events(
            Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.LEAVE_NOTIFY_MASK
            | Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
        )
        self.connect("draw", self.on_draw)
        self.connect("motion-notify-event", self.on_motion)
        self.connect("leave-notify-event", self.on_leave)
        self.connect("button-press-event", self.on_press)
        self.connect("button-release-event", self.on_release)
        self.connect("realize", self.on_realize_dock)
        self.move(WIN_X, WIN_Y)

    def update_shape(self):
        mask = cairo.ImageSurface(cairo.FORMAT_A1, WIN_W, WIN_H)
        mcr = cairo.Context(mask)
        rounded_rect(mcr, 8, TOP_SPACE, PILL_W, PILL_H, 20)
        mcr.fill()
        if self.hover_idx != -1:
            idx, bx, by, bw, bh, _ = self.boxes[self.hover_idx]
            # Include lifted icon + tooltip area
            rounded_rect(mcr, max(2, bx - 10), 0, bw + 20, TOP_SPACE + PILL_H, 10)
            mcr.fill()
            # Wide tooltip band
            rounded_rect(mcr, max(2, bx - 36), 0, bw + 72, 26, 8)
            mcr.fill()
        self.shape_combine_region(Gdk.cairo_region_create_from_surface(mask))

    def on_realize_dock(self, *_):
        self.move(WIN_X, WIN_Y)
        self.update_shape()

    def hit_test(self, x, y):
        for idx, bx, by, bw, bh, is_sep in self.boxes:
            if is_sep:
                continue
            if bx - 6 <= x <= bx + bw + 6 and TOP_SPACE - 4 <= y <= TOP_SPACE + PILL_H + 4:
                return idx
        return -1

    def on_motion(self, widget, ev):
        h = self.hit_test(ev.x, ev.y)
        if h != self.hover_idx:
            self.hover_idx = h
            self.update_shape()
            self.queue_draw()

    def on_leave(self, widget, ev):
        if self.hover_idx != -1:
            self.hover_idx = -1
            self.press_idx = -1
            self.update_shape()
            self.queue_draw()

    def on_press(self, widget, ev):
        if ev.button == 1:
            self.press_idx = self.hit_test(ev.x, ev.y)
            self.queue_draw()

    def on_release(self, widget, ev):
        if ev.button == 1:
            idx = self.hit_test(ev.x, ev.y)
            if idx != -1 and idx == self.press_idx:
                it = ITEMS[idx]
                try:
                    subprocess.Popen(it["cmd"], start_new_session=True,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except Exception:
                    pass
            self.press_idx = -1
            self.queue_draw()

    def on_draw(self, widget, cr):
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)

        px, py = 8, TOP_SPACE
        # Frosted dark-glass macOS Dock pill
        rounded_rect(cr, px, py, PILL_W, PILL_H, 20)
        pat = cairo.LinearGradient(px, py, px, py + PILL_H)
        pat.add_color_stop_rgba(0.0, 26 / 255, 34 / 255, 50 / 255, 0.80)
        pat.add_color_stop_rgba(1.0, 15 / 255, 20 / 255, 32 / 255, 0.88)
        cr.set_source(pat)
        cr.fill_preserve()
        cr.set_line_width(2.4)
        cr.set_source_rgba(228 / 255, 186 / 255, 112 / 255, 0.72)
        cr.stroke()

        # Subtle inner top reflection line
        rounded_rect(cr, px + 1.5, py + 1.5, PILL_W - 3, PILL_H - 3, 18.5)
        cr.set_line_width(0.8)
        cr.set_source_rgba(1, 1, 1, 0.12)
        cr.stroke()

        # Draw icons & separator
        for idx, bx, by, bw, bh, is_sep in self.boxes:
            if is_sep:
                cr.set_line_width(1.2)
                cr.set_source_rgba(1, 1, 1, 0.20)
                cr.move_to(bx, py + 14)
                cr.line_to(bx, py + PILL_H - 14)
                cr.stroke()
                continue

            it = ITEMS[idx]
            surf = self.surfaces.get(it["icon"])
            if not surf:
                continue

            is_hover = (idx == self.hover_idx)
            is_press = (idx == self.press_idx)
            scale_mult = 0.94 if is_press else (1.16 if is_hover else 1.0)
            lift = 0 if is_press else (8 if is_hover else 0)

            draw_sz = ICON_SIZE * scale_mult
            dx = bx + (ICON_SIZE - draw_sz) / 2.0
            dy = by + (ICON_SIZE - draw_sz) / 2.0 - lift

            cr.save()
            cr.translate(dx, dy)
            cr.scale(draw_sz / surf.get_width(), draw_sz / surf.get_height())
            cr.set_source_surface(surf, 0, 0)
            cr.paint()
            cr.restore()

            # Small macOS-style active indicator dot below active service apps
            if it.get("dot"):
                cr.arc(bx + ICON_SIZE / 2.0, py + PILL_H - 6.5, 2.3, 0, 2 * math.pi)
                cr.set_source_rgba(245 / 255, 189 / 255, 89 / 255, 0.90)
                cr.fill()

            # Floating tooltip above hovered icon
            if is_hover:
                label = it["name"]
                cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
                cr.set_font_size(11.5)
                ext = cr.text_extents(label)
                tw = ext.width + 18
                th = 22
                tx = max(4, min(WIN_W - tw - 4, bx + ICON_SIZE / 2.0 - tw / 2.0))
                ty = 2
                rounded_rect(cr, tx, ty, tw, th, 8)
                cr.set_source_rgba(14 / 255, 20 / 255, 32 / 255, 0.92)
                cr.fill_preserve()
                cr.set_line_width(1.0)
                cr.set_source_rgba(245 / 255, 189 / 255, 89 / 255, 0.55)
                cr.stroke()
                cr.set_source_rgba(0.97, 0.98, 1.0, 0.98)
                cr.move_to(tx + 9 - ext.x_bearing, ty + 15)
                cr.show_text(label)

        return False


def main():
    win = DockWindow()
    win.show_all()
    Gtk.main()


if __name__ == "__main__":
    main()
