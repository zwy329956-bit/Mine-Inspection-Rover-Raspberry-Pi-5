#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mjpeg_relay —— 把 USB 摄像头原样转成 MJPEG 网页流（不做任何解码/识别）

设计要点：
  * ffmpeg 以 `-f mpjpeg pipes:` 输出 multipart 数据流，本进程只做“字节搬运 + 多路扇出”，
    不解析 JPEG、不解码，CPU 占用接近 memcpy。
  * 每个客户端一个独立队列；客户端太慢就丢帧，绝不拖慢生产端。
  * 端口/设备/分辨率用环境变量配置，默认 8013 / /dev/video0 / 1280x720@30。

用途：巡检演示时侧视摄像头要 30 fps 实时画面；识别改成“事后处理”，所以这里不需要
      crack 服务参与。裂缝识别的入口仍在缺陷服务（:8003 /capture 会做一次分析）。

用法：
    python3 mjpeg_relay.py                 # 起在 :8013
    RELAY_PORT=8014 python3 mjpeg_relay.py
    curl -s http://<pi>:8013/stream -o test.bin
"""
import os
import queue
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("RELAY_PORT", "8013"))
DEV = os.environ.get("RELAY_DEV", "/dev/video0")
SIZE = os.environ.get("RELAY_SIZE", "1280x720")
FPS = os.environ.get("RELAY_FPS", "30")
BOUNDARY = b"ffmpeg"
MAXQ = 8                      # 每客户端最多积压 8 帧，再多就丢
CLIENTS = set()
LOCK = threading.Lock()
STAT = {"clients": 0, "bytes": 0, "frames": 0, "err": "", "last": 0.0, "restarts": 0}
STALL_S = 4.0                 # 这么久没有新数据就认定 ffmpeg 卡死，杀掉重开
PROC = {"p": None}


def ffmpeg_cmd():
    return [
        "ffmpeg", "-nostdin", "-loglevel", "error",
        "-f", "v4l2", "-input_format", "mjpeg",
        "-video_size", SIZE, "-framerate", FPS, "-i", DEV,
        "-c", "copy", "-f", "mpjpeg",
        "-boundary_tag", BOUNDARY.decode(), "pipe:1",
    ]


def pump():
    """读 ffmpeg 的 multipart 输出，按块扇出（不解析）。"""
    backoff = 2
    while True:
        proc = None
        try:
            proc = subprocess.Popen(ffmpeg_cmd(), stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, bufsize=0)
            PROC["p"] = proc
            STAT["last"] = time.time()
            print("[relay] ffmpeg pid=%d %s %s@%s" % (proc.pid, DEV, SIZE, FPS), flush=True)
            while True:
                chunk = proc.stdout.read(65536)
                if not chunk:
                    break
                STAT["bytes"] += len(chunk)
                STAT["last"] = time.time()
                STAT["frames"] += chunk.count(b"--" + BOUNDARY)
                with LOCK:
                    dead = []
                    for q in list(CLIENTS):
                        try:
                            q.put_nowait(chunk)
                        except queue.Full:
                            dead.append(q)
                    for q in dead:
                        CLIENTS.discard(q)
            err = proc.stderr.read()[-400:].decode("utf-8", "ignore") if proc.stderr else ""
            STAT["err"] = err.strip()
            print("[relay] ffmpeg 退出 rc=%s %s" % (proc.returncode, STAT["err"][:160]), flush=True)
        except Exception as e:                      # noqa: BLE001
            STAT["err"] = repr(e)
            print("[relay] err %r" % (e,), flush=True)
        finally:
            if proc and proc.poll() is None:
                try:
                    proc.kill()
                except Exception:
                    pass
        threading.Event().wait(backoff)
        backoff = min(backoff * 2, 15)


def watchdog():
    """ffmpeg 卡在 read 上（UVC 断流/欠压）时自己不会退，这里强杀让它重开。"""
    while True:
        time.sleep(1.0)
        p = PROC["p"]
        last = STAT["last"]
        if p is not None and p.poll() is None and last and (time.time() - last) > STALL_S:
            STAT["restarts"] += 1
            STAT["err"] = "stall %.1fs, killed ffmpeg" % (time.time() - last)
            print("[relay] 卡死 %.1fs，杀掉 ffmpeg 重开（第 %d 次）" % (time.time() - last, STAT["restarts"]), flush=True)
            try:
                p.kill()
            except Exception:
                pass
            STAT["last"] = time.time()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        body = (str(obj) if not isinstance(obj, dict) else __import__("json").dumps(obj)).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        p = self.path.split("?")[0]
        if p in ("/stream", "/stream.mjpg", "/cam.mjpg"):
            return self._stream()
        if p == "/state":
            with LOCK:
                STAT["clients"] = len(CLIENTS)
            return self._json(STAT)
        if p == "/":
            page = ("<h2>mjpeg_relay</h2><p>%s @ %s, %s</p>"
                    "<p><img src='/stream' width='640'></p>") % (DEV, SIZE, FPS)
            body = page.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        return self._json({"ok": False, "err": "not found"}, 404)

    def _stream(self):
        q = queue.Queue(maxsize=MAXQ)
        with LOCK:
            CLIENTS.add(q)
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=ffmpeg")
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        try:
            while True:
                try:
                    chunk = q.get(timeout=5)
                except queue.Empty:
                    # 5 s 没有数据：生产端可能卡了，直接断开让浏览器重连
                    return
                self.wfile.write(chunk)
                self.wfile.flush()
        except Exception:
            pass
        finally:
            with LOCK:
                CLIENTS.discard(q)


def main():
    threading.Thread(target=pump, daemon=True).start()
    threading.Thread(target=watchdog, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    srv.daemon_threads = True
    print("[relay] http://0.0.0.0:%d/  (dev=%s size=%s fps=%s)" % (PORT, DEV, SIZE, FPS), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
