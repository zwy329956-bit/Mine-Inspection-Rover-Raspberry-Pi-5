# -*- coding: utf-8 -*-
"""图片裂缝识别：模拟岩壁上画的白线裂缝
用法: python crack_img.py [--mm=0.28] [--json] 图1 图2 ...
输出: 同名 *_cracks.jpg（标注图）+ 终端摘要/JSON
"""
import sys, json, os
import cv2
import numpy as np

MIN_LEN = 75      # 像素
MAX_W = 7.0
MIN_ELONG = 7.0
THR = 14


def panel_mask(hsv):
    """岩壁大致是青灰色；取最大连通块当工作面"""
    m = ((hsv[..., 0] > 60) & (hsv[..., 0] < 115) & (hsv[..., 1] > 35) &
         (hsv[..., 2] > 70) & (hsv[..., 2] < 185)).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((7, 7), np.uint8))
    n, lab, st, _ = cv2.connectedComponentsWithStats(m, 8)
    if n <= 1:
        return np.ones(hsv.shape[:2], np.uint8)
    i = int(np.argmax(st[1:, 4])) + 1
    return (lab == i).astype(np.uint8)


def _lk(L, w, a):
    k = np.zeros((L, L), np.uint8)
    k[L // 2 - w // 2:L // 2 + w // 2 + 1, :] = 1
    M = cv2.getRotationMatrix2D((L / 2 - .5, L / 2 - .5), a, 1.0)
    return (cv2.warpAffine(k, M, (L, L)) > 0).astype(np.uint8)


def line_resp(g, L=25, w=3, step=15):
    r = np.zeros_like(g)
    for a in range(0, 180, step):
        r = np.maximum(r, cv2.morphologyEx(g, cv2.MORPH_TOPHAT, _lk(L, w, a)))
    return r


def components(resp, mask, thr=THR, min_area=80):
    m = ((resp > thr) & (mask > 0)).astype(np.uint8) * 255
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    n, lab, st, _ = cv2.connectedComponentsWithStats(m, 8)
    out = []
    for k in range(1, n):
        x, y, w, h, area = (int(v) for v in st[k][:5])
        if area < min_area:
            continue
        sub = (lab[y:y + h, x:x + w] == k).astype(np.uint8)
        dt = cv2.distanceTransform(sub, cv2.DIST_L2, 5)
        wd = 2 * float(np.median(dt[sub > 0]))
        ys, xs = np.where(sub)
        pts = np.stack([xs + x, ys + y], 1).astype(np.float32)
        c = pts.mean(0); q = pts - c
        ev, evec = np.linalg.eigh(np.cov(q.T))
        ax = evec[:, np.argmax(ev)]
        t = q @ ax
        L = float(np.percentile(t, 97) - np.percentile(t, 3))
        out.append(dict(cx=float(c[0]), cy=float(c[1]), L=L, W=wd,
                        ang=float(np.degrees(np.arctan2(ax[1], ax[0]))), area=area))
    return out


def merge(cs, ang_tol=18, perp_tol=26, gap_tol=60):
    """把同一条裂缝被截断的几段并起来"""
    used = [False] * len(cs)
    out = []
    for i, a in enumerate(cs):
        if used[i]:
            continue
        grp = [a]; used[i] = True
        changed = True
        while changed:
            changed = False
            for j, b in enumerate(cs):
                if used[j]:
                    continue
                da = abs(((a["ang"] - b["ang"]) + 90) % 180 - 90)
                if da > ang_tol:
                    continue
                th = np.radians(a["ang"])
                ux, uy = np.cos(th), np.sin(th)
                dpx, dpy = b["cx"] - a["cx"], b["cy"] - a["cy"]
                perp = abs(-dpx * uy + dpy * ux)
                along = abs(dpx * ux + dpy * uy)
                if perp <= perp_tol and along <= (a["L"] + b["L"]) / 2 + gap_tol:
                    # 加权合并
                    tot = sum(g["L"] for g in grp) + b["L"]
                    cx = (sum(g["cx"] * g["L"] for g in grp) + b["cx"] * b["L"]) / tot
                    cy = (sum(g["cy"] * g["L"] for g in grp) + b["cy"] * b["L"]) / tot
                    L = tot
                    grp.append(b); used[j] = True; changed = True
                    a = dict(cx=cx, cy=cy, L=L, W=max(g["W"] for g in grp),
                             ang=a["ang"], area=sum(g["area"] for g in grp))
        out.append(a)
    return out


def detect(img, mm=0.0):
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    pm = panel_mask(hsv)
    resp = cv2.bitwise_and(line_resp(g), line_resp(g), mask=pm * 255)
    cs = components(resp, pm)
    cs = [c for c in cs if c["L"] >= MIN_LEN and c["W"] <= MAX_W and c["L"] / max(c["W"], .1) >= MIN_ELONG]
    cs = merge(cs)
    cs.sort(key=lambda d: -d["L"])
    for k, c in enumerate(cs, 1):
        c["id"] = k
        c["L"] = round(c["L"], 1); c["W"] = round(c["W"], 2); c["ang"] = round(c["ang"], 1)
        if mm > 0:
            c["length_mm"] = round(c["L"] * mm, 1)
            c["width_mm"] = round(c["W"] * mm, 2)
    return cs


def draw(img, cs, mm=0.0):
    vis = img.copy()
    for c in cs:
        a = np.radians(c["ang"]); h = c["L"] / 2
        p1 = (int(c["cx"] - np.cos(a) * h), int(c["cy"] - np.sin(a) * h))
        p2 = (int(c["cx"] + np.cos(a) * h), int(c["cy"] + np.sin(a) * h))
        cv2.line(vis, p1, p2, (0, 220, 255), 3, cv2.LINE_AA)
        txt = f"#{c['id']} {c['L']:.0f}px W{c['W']:.1f}"
        if mm > 0:
            txt += f" {c.get('length_mm', 0):.0f}mm"
        (tw, th), b = cv2.getTextSize(txt, cv2.FONT_HERSHEY_SIMPLEX, 0.75, 2)
        tx = max(4, min(p1[0] - tw // 2, vis.shape[1] - tw - 10))
        ty = max(th + 10, min(p1[1], p2[1]) - 12)
        cv2.rectangle(vis, (tx - 4, ty - th - 4), (tx + tw + 6, ty + b + 2), (16, 20, 30), -1)
        cv2.putText(vis, txt, (tx, ty), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (0, 215, 255), 2, cv2.LINE_AA)
    cv2.rectangle(vis, (10, 10), (300, 56), (16, 20, 30), -1)
    cv2.putText(vis, f"cracks: {len(cs)}", (20, 46), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 225, 255), 2, cv2.LINE_AA)
    return vis


def main(argv):
    mm = 0.0; as_json = False; files = []
    for a in argv[1:]:
        if a.startswith("--mm="):
            mm = float(a.split("=")[1])
        elif a == "--json":
            as_json = True
        else:
            files.append(a)
    res = {}
    for f in files:
        img = cv2.imread(f)
        if img is None:
            print("skip", f); continue
        cs = detect(img, mm)
        out = os.path.splitext(f)[0] + "_cracks.jpg"
        cv2.imwrite(out, draw(img, cs, mm), [int(cv2.IMWRITE_JPEG_QUALITY), 88])
        res[os.path.basename(f)] = cs
        print(f"{os.path.basename(f)} ({img.shape[1]}x{img.shape[0]}): {len(cs)} 条 -> {os.path.basename(out)}")
        for c in cs:
            print(f"   #{c['id']} 长{c['L']:.0f}px 宽{c['W']:.1f}px 角度{c['ang']:.0f}°" +
                  (f" = {c['length_mm']:.0f}mm x {c['width_mm']:.2f}mm" if mm else ""))
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(sys.argv)
