#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自检：用合成帧验证 calib.Sampler 的积分数学（不依赖硬件，不占 8002）。

期望：vl=vr=100（counts/秒，见 calib.py 顶部订正说明），跑 5 s -> 每轮 100*5 = 500 counts。
"""
import threading
import time

import calib
import fake_data

PORT = 8999
URL = "http://127.0.0.1:%d/data" % PORT


def serve():
    fake_data.STATE.update({"vl": 100, "vr": 100, "ok": True})
    threading.Thread(target=fake_data.ticker, daemon=True,
                     args=(0.1, 100, 100, 0.0, 0, 0)).start()
    srv = fake_data.HTTPServer(("127.0.0.1", PORT), fake_data.H)
    srv.serve_forever()


threading.Thread(target=serve, daemon=True).start()
time.sleep(0.5)

s = calib.Sampler(URL)
s.start()
time.sleep(5.0)
a = s.snap()
s.running = False

exp = a["span"] * 100.0       # 帧到帧的积分时长 × 100 counts/s
err = abs(a["cnt_l"] - exp) / exp
print("cnt_l=%.0f cnt_r=%.0f frames=%d dup=%d gap=%.3f span=%.2fs"
      % (a["cnt_l"], a["cnt_r"], a["frames"], s.dups, s.gap_max, a["span"]))
print("帧率 %.1f Hz（期望 ≈10）" % (a["frames"] / 5.0))
print("期望 %.0f counts，误差 %.2f%%  %s" % (exp, err * 100, "✓" if err < 0.01 else "✗"))
print("每米计数（若推了 10 m）= %.0f" % (a["cnt_l"] / 10.0))
