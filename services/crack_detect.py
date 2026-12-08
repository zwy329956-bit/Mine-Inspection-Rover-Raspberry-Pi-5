#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""裂缝检测（树莓派侧，OpenCV DNN 跑 ONNX，无需 torch）

模型：TinyUNet 0.49M，输入 1x1x240x320 灰度，输出同尺寸 logit
用法：
  python3 crack_detect.py 图片.png            # 单张，打印 JSON
  python3 crack_detect.py 图片.png --save out.png   # 画叠加图
"""
import argparse
import json
import os
import time

import cv2
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL = os.path.join(HERE, "unet.onnx")
IN_W, IN_H = 320, 240
THR = 0.5

_net = None


def net():
    global _net
    if _net is None:
        _net = cv2.dnn.readNetFromONNX(MODEL)
        _net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
        _net.setPreferableTarget(cv2.dnn.DNN_TARGET_CPU)
    return _net


def infer(gray):
    """灰度图 -> 概率图（原尺寸）"""
    h, w = gray.shape[:2]
    small = cv2.resize(gray, (IN_W, IN_H), interpolation=cv2.INTER_AREA)
    blob = small.astype(np.float32)[None, None] / 255.0
    n = net()
    n.setInput(blob)
    out = n.forward()[0, 0]
    prob = 1.0 / (1.0 + np.exp(-out))
    if (w, h) != (IN_W, IN_H):
        prob = cv2.resize(prob, (w, h), interpolation=cv2.INTER_LINEAR)
    return prob


def analyse(prob, mm_per_px=None):
    """二值化 + 连通域 + 骨架 / 距离变换估宽"""
    mask = (prob > THR).astype(np.uint8)
    n_px = int(mask.sum())
    res = {"found": False, "pixels": n_px, "ratio": round(n_px / mask.size, 6), "blobs": []}
    if n_px < 20:            # 太少不算
        return res
    n_lab, lab, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    for i in range(1, n_lab):
        x, y, w, h, area = stats[i]
        if area < 15:
            continue
        comp = (lab == i).astype(np.uint8)
        dt = cv2.distanceTransform(comp, cv2.DIST_L2, 5)
        wpx = float(dt.max()) * 2.0
        # 直线程度：主成分特征值比（细长裂缝比值大）
        ys, xs = np.nonzero(comp)
        pts = np.stack([xs, ys], 1).astype(np.float32)
        elong = 1.0
        if len(pts) > 6:
            cov = np.cov(pts.T)
            ev = np.sort(np.linalg.eigvalsh(cov))[::-1]
            elong = float(ev[0] / (ev[1] + 1e-6))
        blob = {
            "bbox": [int(x), int(y), int(w), int(h)],
            "area": int(area),
            "len_px": int(round(max(w, h))),
            "width_px": round(wpx, 2),
            "elong": round(elong, 1),
            "conf": round(float(prob[comp > 0].mean()), 3),
        }
        if mm_per_px:
            blob["width_mm"] = round(wpx * mm_per_px, 2)
        res["blobs"].append(blob)
    res["blobs"].sort(key=lambda b: -b["area"])
    res["found"] = len(res["blobs"]) > 0
    return res


def overlay(gray, prob, path):
    img = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
    m = (prob > THR).astype(np.uint8)
    img[m > 0] = (0, 0, 255)
    cv2.imwrite(path, img)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("--save", default=None)
    ap.add_argument("--mm", type=float, default=None, help="每像素毫米数（给了才算真实宽度）")
    ap.add_argument("--warmup", type=int, default=3, help="预热次数（第一次含加载/分配）")
    a = ap.parse_args()

    gray = cv2.imread(a.image, cv2.IMREAD_GRAYSCALE)
    if gray is None:
        raise SystemExit(f"读不到图: {a.image}")
    for _ in range(a.warmup):
        infer(gray)
    t0 = time.time()
    for _ in range(5):
        prob = infer(gray)
    ms = (time.time() - t0) / 5 * 1000

    res = analyse(prob, a.mm)
    res["latency_ms"] = round(ms, 1)
    res["size"] = [int(gray.shape[1]), int(gray.shape[0])]
    if a.save:
        overlay(gray, prob, a.save)
        res["overlay"] = a.save
    print(json.dumps(res, ensure_ascii=False))


if __name__ == "__main__":
    main()
