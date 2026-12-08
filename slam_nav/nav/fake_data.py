#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""假 /data：10 Hz 造 vl/vr/ts，没有硬件时验证 wheel_odom / nav_service 用。

  python3 fake_data.py --port 8999 --vl 100 --vr 100          # 两轮同速，0.1 帧间隔
  SENSOR_URL=http://127.0.0.1:8999/data python3 wheel_odom.py

vl/vr 的单位与真固件一致：counts / 10 ms（×100 才是 counts/s）。
vl=vr=100 -> 10000 counts/s；COUNTS_PER_M=5000 时是 2.0 m/s。
"""
import argparse
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

STATE = {"vl": 0, "vr": 0, "ts": 0.0, "ok": True}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.split("?")[0] != "/data":
            self.send_error(404)
            return
        with lock:
            d = {
                "rd": 1, "ok": STATE["ok"],
                "th": 250, "lig": 0, "mq2": 265, "mqr": 100, "dist_mm": 259,
                "vl": STATE["vl"], "vr": STATE["vr"],
                "ts": STATE["ts"], "port": "fake", "raw": "#TH=fake",
                "hist_n": 1, "frames": n_frames[0], "fps": 10.0,
                "age_ms": max(0, int((time.time() - STATE["ts"]) * 1000)),
            }
        body = json.dumps(d).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


lock = threading.Lock()
n_frames = [0]


def ticker(period, vl, vr, toggle_every, vl2, vr2):
    t0 = time.time()
    while True:
        with lock:
            STATE["ts"] = time.time()
            if toggle_every > 0 and int((time.time() - t0) / toggle_every) % 2:
                STATE["vl"], STATE["vr"] = vl2, vr2
            else:
                STATE["vl"], STATE["vr"] = vl, vr
            n_frames[0] += 1
        time.sleep(period)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8999)
    ap.add_argument("--vl", type=int, default=100)
    ap.add_argument("--vr", type=int, default=100)
    ap.add_argument("--period", type=float, default=0.1)
    ap.add_argument("--toggle-every", type=float, default=0.0,
                    help="每这么多秒在 (vl,vr) 与 --vl2/--vr2 之间切换，测跳变")
    ap.add_argument("--vl2", type=int, default=0)
    ap.add_argument("--vr2", type=int, default=0)
    args = ap.parse_args()
    threading.Thread(target=ticker, daemon=True,
                     args=(args.period, args.vl, args.vr,
                           args.toggle_every, args.vl2, args.vr2)).start()
    srv = HTTPServer(("0.0.0.0", args.port), H)
    print("fake /data on :%d  vl=%d vr=%d period=%.3f" % (args.port, args.vl, args.vr, args.period), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
