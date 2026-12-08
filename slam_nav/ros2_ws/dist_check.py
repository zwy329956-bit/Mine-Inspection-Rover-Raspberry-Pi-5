import json, time, urllib.request
def get(u, t=1.0):
    try:
        with urllib.request.urlopen(u, timeout=t) as r: return r.read().decode()
    except Exception: return ""
def pose():
    try:
        ln = open("/tmp/pose.log").readlines()[-1].split(); return float(ln[1]), float(ln[2]), float(ln[3])
    except Exception: return None
def dist():
    try: return int(json.loads(get("http://127.0.0.1:8002/data")).get("dist_mm") or -1)
    except Exception: return -1
def cmd(l, r):
    get("http://127.0.0.1:8002/cmd?l=%d&r=%d" % (l, r), 0.4)
p = pose(); print("pose %.2f %.2f %.0f°  DIST=%d" % (p[0], p[1], p[2]*57.3, dist()))
for k in range(4):
    t0 = time.time()
    while time.time()-t0 < 1.05:
        cmd(1000, -1000); time.sleep(0.12)
    cmd(0,0); time.sleep(0.06); cmd(0,0); time.sleep(1.2)
    p = pose(); print("turn%d: yaw=%.0f°  DIST=%d" % (k+1, p[2]*57.3, dist()))
print("stop")
