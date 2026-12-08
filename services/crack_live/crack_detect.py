# -*- coding: utf-8 -*-
"""煤矿裂缝检测（固定场景）—— 自适应阈值 + 连通域 + PCA 长宽判定

标定：mm_per_px 由现场一块已知尺寸的参照物给出（默认 0 = 只报像素）。
"""
import cv2
import numpy as np

# 以 1706x1279 为基准调的参数，其他分辨率按宽度等比缩放
BASE_W = 1706.0
PARAMS = dict(
    block_size=61,        # 自适应阈值窗口（奇数）
    c_const=15,           # 自适应阈值偏置：越大越严
    min_area=250,         # 连通域最小面积(px^2)
    min_len=70,           # 最小长度(px)
    max_width=14,         # 最大平均宽度(px)，超过就不像裂缝
    min_elong=8.0,        # 最小长宽比
    margin=0.05,          # 上下边距比例（避开板边/背景）
)


def _scaled(p, w):
    s = w / BASE_W
    q = dict(p)
    q["min_area"] = max(40, int(round(p["min_area"] * s * s)))
    q["min_len"] = max(20, int(round(p["min_len"] * s)))
    q["max_width"] = max(4.0, p["max_width"] * s)
    q["c_const"] = p["c_const"]
    return q


def _pca_measure(pts):
    """用 PCA 主轴量一根裂缝：返回 (长度, 宽度, 角度°)"""
    pts = pts.reshape(-1, 2).astype(np.float32)
    mean = pts.mean(0)
    q = pts - mean
    cov = np.cov(q.T)
    w, v = np.linalg.eigh(cov)
    d = v[:, int(np.argmax(w))]
    t = q @ d
    s = q @ np.array([-d[1], d[0]])
    length = float(np.percentile(t, 97) - np.percentile(t, 3))
    width = float(2.0 * np.percentile(np.abs(s - np.median(s)), 90))
    angle = float(np.degrees(np.arctan2(d[1], d[0])) % 180)
    return length, max(width, 0.5), angle


def detect(img, mm_per_px=0.0, params=None, warn_width_mm=0.5):
    """img: BGR ndarray -> dict(n, cracks[], image_mean, std, dark)"""
    p = dict(PARAMS)
    if params:
        p.update(params)
    H, W = img.shape[:2]
    p = _scaled(p, W)

    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    dark = float(gray.mean()) < 6.0 and float(gray.std()) < 4.0

    bs = p["block_size"] | 1
    m = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C,
                              cv2.THRESH_BINARY_INV, bs, p["c_const"])
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))

    n, lab, st, _ = cv2.connectedComponentsWithStats(m, 8)
    cracks = []
    for i in range(1, n):
        x, y, w, h, area = (int(v) for v in st[i][:5])
        if area < p["min_area"]:
            continue
        if y < H * p["margin"] or y + h > H * (1 - p["margin"]):
            continue
        ys, xs = np.where(lab[y:y + h, x:x + w] == i)
        pts = np.stack([xs + x, ys + y], 1)
        L, Wd, ang = _pca_measure(pts)
        if L < p["min_len"] or Wd > p["max_width"] or L / max(Wd, .1) < p["min_elong"]:
            continue
        # 距离变换量"实际缝宽"：掩膜边缘比真实裂缝略胖，PCA 的 W 只用于判形状
        comp = (lab[y:y + h, x:x + w] == i).astype(np.uint8)
        dt = cv2.distanceTransform(comp, cv2.DIST_L2, 5)
        w_dt = float(2.0 * np.median(dt[comp > 0]))
        c = dict(
            id=0, cx=int(pts[:, 0].mean()), cy=int(pts[:, 1].mean()),
            x0=int(x + xs.min()), y0=int(y + ys.min()),
            x1=int(x + xs.max()), y1=int(y + ys.max()),
            L=round(L, 1), W=round(Wd, 1), w_px=round(w_dt, 2),
            elong=round(L / max(Wd, .1), 1),
            angle=round(ang, 1), area=area,
            width_mm=None, length_mm=None, level="ok",
        )
        if mm_per_px > 0:
            c["length_mm"] = round(L * mm_per_px, 1)
            c["width_mm"] = round(w_dt * mm_per_px, 2)
            c["level"] = "warn" if (w_dt * mm_per_px) >= warn_width_mm else "ok"
        cracks.append(c)

    cracks.sort(key=lambda d: -d["L"])
    for k, c in enumerate(cracks):
        c["id"] = k + 1
    return dict(
        n=len(cracks), cracks=cracks, mm_per_px=mm_per_px,
        warn_width_mm=warn_width_mm, dark=dark,
        image_mean=round(float(gray.mean()), 1), image_std=round(float(gray.std()), 1),
        size=[W, H],
    )


def draw(img, res, thick=3):
    """在原图上画线 + 标签（带底色，避免压住裂缝）"""
    vis = img.copy()
    for c in res["cracks"]:
        a = np.radians(c["angle"])
        L = c["L"] / 2.0
        dx, dy = np.cos(a) * L, np.sin(a) * L
        p1 = (int(c["cx"] - dx), int(c["cy"] - dy))
        p2 = (int(c["cx"] + dx), int(c["cy"] + dy))
        color = (0, 0, 255) if c["level"] == "warn" else (0, 255, 255)
        cv2.line(vis, p1, p2, color, thick, cv2.LINE_AA)

        if c["width_mm"] is not None:
            txt = f"#{c['id']}  {c['length_mm']:.0f}mm  W{c['width_mm']:.2f}mm"
        else:
            txt = f"#{c['id']}  L{c['L']:.0f}px  W{c['W']:.1f}px"
        (tw, th), base = cv2.getTextSize(txt, cv2.FONT_HERSHEY_SIMPLEX, 0.8, 2)
        ty = max(th + 10, int(c["cy"]) - 24)
        cv2.rectangle(vis, (int(c["cx"]) - 10, ty - th - 8),
                      (int(c["cx"]) + tw + 12, ty + base), (16, 20, 30), -1)
        cv2.putText(vis, txt, (int(c["cx"]), ty), cv2.FONT_HERSHEY_SIMPLEX, 0.8,
                    color, 2, cv2.LINE_AA)
    if res["dark"]:
        cv2.putText(vis, "DARK: lens covered?", (20, 60),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 0, 255), 3, cv2.LINE_AA)
    cv2.rectangle(vis, (8, 8), (210, 46), (16, 20, 30), -1)
    cv2.putText(vis, f"cracks: {res['n']}", (18, 38),
                cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 0), 2, cv2.LINE_AA)
    return vis


# ---------- 固定区域（ROI）检测：只认框里的那几条固定裂缝 ----------
def _line_resp(gray, L=21, w=3, step=15):
    """黑白双向的线状响应，取所有方向最大"""
    resp = np.zeros_like(gray)
    for a in range(0, 180, step):
        k = np.zeros((L, L), np.uint8)
        k[L // 2 - w // 2:L // 2 + w // 2 + 1, :] = 1
        M = cv2.getRotationMatrix2D((L / 2 - .5, L / 2 - .5), a, 1.0)
        k = (cv2.warpAffine(k, M, (L, L)) > 0).astype(np.uint8)
        bh = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, k)
        wh = cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, k)
        resp = np.maximum(resp, np.maximum(bh, wh))
    return resp


def detect_rois(img, rois, mm_per_px=0.0, warn_width_mm=0.5, sens=1.6):
    """rois: [{name,x0,y0,x1,y1}] 像素坐标；每个框里找最长的一根线"""
    out = []
    H, W = img.shape[:2]
    for r in rois:
        x0 = max(0, min(int(r["x0"]), W - 2)); x1 = max(x0 + 2, min(int(r["x1"]), W - 1))
        y0 = max(0, min(int(r["y0"]), H - 2)); y1 = max(y0 + 2, min(int(r["y1"]), H - 1))
        crop = img[y0:y1, x0:x1]
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        gray = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(6, 6)).apply(gray)
        resp = _line_resp(gray)
        thr = max(5.0, float(resp.mean() + sens * resp.std()))
        m = (resp > thr).astype(np.uint8) * 255
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
        n, lab, st, _ = cv2.connectedComponentsWithStats(m, 8)
        best = None
        for i in range(1, n):
            x, y, w, h, area = (int(v) for v in st[i][:5])
            if area < 40:
                continue
            ys, xs = np.where(lab[y:y + h, x:x + w] == i)
            pts = np.stack([xs + x, ys + y], 1)
            L, Wd, ang = _pca_measure(pts)
            if L < 18 or Wd > 8 or L / max(Wd, .1) < 4:
                continue
            if best is None or L > best[0]:
                best = (L, Wd, ang, pts, x, y, w, h, i)
        if best is None:
            out.append(dict(name=r.get("name", "roi"), x0=x0, y0=y0, x1=x1, y1=y1,
                            found=False, L=0, W=0, w_px=0, level="ok",
                            length_mm=None, width_mm=None))
            continue
        L, Wd, ang, pts, x, y, w, h, i = best
        comp = (lab[y:y + h, x:x + w] == i).astype(np.uint8)
        dt = cv2.distanceTransform(comp, cv2.DIST_L2, 5)
        w_dt = float(2.0 * np.median(dt[comp > 0]))
        cx = int(pts[:, 0].mean()) + x0; cy = int(pts[:, 1].mean()) + y0
        c = dict(name=r.get("name", "roi"), x0=x0, y0=y0, x1=x1, y1=y1, found=True,
                 cx=cx, cy=cy, L=round(L, 1), W=round(Wd, 1), w_px=round(w_dt, 2),
                 angle=round(ang, 1), level="ok",
                 length_mm=None, width_mm=None)
        if mm_per_px > 0:
            c["length_mm"] = round(L * mm_per_px, 1)
            c["width_mm"] = round(w_dt * mm_per_px, 2)
            c["level"] = "warn" if c["width_mm"] >= warn_width_mm else "ok"
        out.append(c)
    return out


def draw_rois(img, rois, thick=2):
    vis = img.copy()
    for k, c in enumerate(rois):
        found = c["found"]
        col = (0, 200, 0) if found else (120, 120, 120)
        if found and c["level"] == "warn":
            col = (0, 0, 255)
        cv2.rectangle(vis, (c["x0"], c["y0"]), (c["x1"], c["y1"]), col, thick)
        txt = c["name"]
        if found:
            txt += f"  {c['L']:.0f}px"
            if c["width_mm"] is not None:
                txt += f" / {c['width_mm']:.2f}mm"
        else:
            txt += "  --"
        (tw, th), base = cv2.getTextSize(txt, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 2)
        tx = c["x0"]; ty = max(th + 6, c["y0"] - 8)
        cv2.rectangle(vis, (tx - 3, ty - th - 4), (tx + tw + 5, ty + base), (16, 20, 30), -1)
        cv2.putText(vis, txt, (tx, ty), cv2.FONT_HERSHEY_SIMPLEX, 0.6, col, 2, cv2.LINE_AA)
        if found:
            a = np.radians(c["angle"]); L = c["L"] / 2.0
            dx, dy = np.cos(a) * L, np.sin(a) * L
            cv2.line(vis, (int(c["cx"] - dx), int(c["cy"] - dy)),
                     (int(c["cx"] + dx), int(c["cy"] + dy)), (0, 255, 255), 2, cv2.LINE_AA)
    cv2.rectangle(vis, (8, 8), (250, 46), (16, 20, 30), -1)
    nf = sum(1 for c in rois if c["found"])
    cv2.putText(vis, f"cracks: {nf}/{len(rois)}", (18, 38),
                cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 0), 2, cv2.LINE_AA)
    return vis
