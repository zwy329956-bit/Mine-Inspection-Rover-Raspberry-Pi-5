#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""语音关键词服务（树莓派，端口 8009）—— T6

职责：
  · 麦克风 16 kHz 单声道 → Vosk 中文小模型离线识别 → 关键词（开始巡检/停/拍照/继续/返回）
  · 每识别到一个命令，播一句短确认（`~/voice/t6/*.wav`，pw-play），推一条事件：
    内存队列 + `~/voice/events.jsonl` + 可选的 HTTP 回调
  · 播报/任何 PipeWire 输出流在响时，自动暂停喂 Vosk（`pw-dump -m` 盯 Stream/Output/Audio），
    防止 TTS 回声被再识别成命令（冷却 0.6 s；可用 --no-ack 关确认语音）
  · “停”默认同时直连 8002 `/cmd?l=0&r=0` 急停（安全兜底，可用 --no-stop 关）
  · 网页 `/` 显示实时听到的文字 + 5 个大按钮（网页按钮 = 兜底，和语音走同一事件流）
  · `/events?since=N&wait=25` 长轮询，给 `patrol.py` / HUD 取命令，不依赖额外库

不依赖 pyserial / cv2；只用标准库 + vosk（`~/voice/.venv` 里装）。
模型默认 `~/voice/models/vosk-model-small-cn-0.22`。

用法：
  python3 ~/voice_service.py                          # 起服务 8009（没麦克风也能起，网页按钮可用）
  python3 ~/voice_service.py --device plughw:1,0      # 指定麦克风
  python3 ~/voice_service.py --test ~/voice/start.wav # 离线回放 WAV 验识别（不占麦克风）
  python3 ~/voice_service.py --selftest ~/voice/test  # 批量验收，文件名前缀 = 期望命令
  python3 ~/voice_service.py --hook http://127.0.0.1:8010/voice  # 命令回调给巡逻状态机

事件 JSON：
  {"seq":3,"cmd":"start","label":"开始巡检","text":"开始 巡检","src":"voice","ts":1795945000.1}
"""
import argparse
import codecs
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

try:
    from vosk import Model, KaldiRecognizer, SetLogLevel
    VOSK_OK = True
except Exception as _exc:          # 没装 vosk 也让网页/按钮能起来
    VOSK_OK = False
    VOSK_ERR = str(_exc)

HERE = os.path.dirname(os.path.abspath(__file__))
VOICE_DIR = os.path.expanduser("~/voice")
DEFAULT_MODEL = os.path.join(VOICE_DIR, "models", "vosk-model-small-cn-0.22")
GAG_WAV = os.path.join(VOICE_DIR, "jiangbai.wav")
GAG_RE = re.compile(r"操.*妈|妈.*(的|是|操)")
WAKE_RE = re.compile(r"灵潼|灵瞳|临潼|临童|灵童|林同|林彤|玲珑")  # Vosk 把“灵瞳”听成“临潼”
WAKE_WINDOW = 60.0
WAKE_REQUIRED = True
_wake_until = 0.0
_wake_lock = threading.Lock()
EVENT_LOG = os.path.join(VOICE_DIR, "events.jsonl")
SENSOR = "http://127.0.0.1:8002"
SAMPLE_RATE = 16000
CHUNK = 4000

# (命令 id, 显示名, 同义词/常见误识别)
COMMANDS = [
    ("start", "开始巡检", ["开始巡检", "开始检查", "开始", "出发", "启动巡检", "启动", "出罚", "处罚"]),
    ("stop", "停", ["紧急停止", "急停", "停下", "停车", "停止", "停"]),
    ("shot", "拍照", ["拍照", "拍张照", "拍一张", "拍个照", "照一张", "牌照"]),
    ("cont", "继续", ["继续巡检", "继续", "接着走", "往下走"]),
    ("return", "返回", ["返回", "返航", "调头", "掉头"]),
]
LABEL = {c[0]: c[1] for c in COMMANDS}

# 播报确认（edge-tts 生成在 ~/voice/t6/；故意不含任何命令关键词，回声再被识别也安全）
ACK_TEXT = {
    "start": "巡检已就绪",
    "stop": "已刹车",
    "shot": "好，拍到了",
    "cont": "好，前行",
    "return": "好，回程",
}
ACK_DIR = os.path.join(VOICE_DIR, "t6")

_lock = threading.Lock()
_cond = threading.Condition()
_events = deque(maxlen=300)
_seq = 0
_model = None
_state = {
    "ok": True, "listening": False, "source": "init", "device": "",
    "model_ok": False, "model": DEFAULT_MODEL, "partial": "",
    "heard": "", "heard_ts": 0.0, "last_event": None,
    "error": "", "muted": False, "started": time.time(),
}
_opts = {"grammar": None, "hook": "", "stop_url": SENSOR + "/cmd?l=0&r=0"}


# ---------------- 文本匹配 ----------------
def norm(s):
    """去掉空格/标点，只留中文数字字母，方便子串匹配"""
    return re.sub(r"[\s\W_]+", "", s or "").lower()


def match_command(text):
    """返回 (cmd, label, 命中的关键词) 或 None；最长关键词优先"""
    t = norm(text)
    if not t:
        return None
    best = None
    neg_stop = re.search(r"[不别没]停", t)
    for name, label, words in COMMANDS:
        if name == "stop" and neg_stop:
            continue
        for w in words:
            nw = norm(w)
            if nw and nw in t and (best is None or len(nw) > best[3]):
                best = (name, label, w, len(nw))
    return best[:3] if best else None


# T7 自动播报的整句特征（`pw-dump` 有 ~0.3 s 检测延迟，这里兜底；只认整句特征，不误伤短命令）
ECHO_PHRASES = ["请稍候", "已停车", "注意安全", "已记录", "准备返回", "请查看报告"]


def is_echo_text(text):
    t = norm(text)
    return any(norm(p) in t for p in ECHO_PHRASES)


# ---------------- 事件 ----------------
def _append_log(ev):
    try:
        with open(EVENT_LOG, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _load_last_seq():
    """从事件日志恢复 seq：服务重启后消费者手里的 since 不会失效"""
    last = 0
    try:
        with open(EVENT_LOG, encoding="utf-8") as fh:
            for line in fh:
                try:
                    last = max(last, int(json.loads(line).get("seq") or 0))
                except Exception:
                    continue
    except OSError:
        pass
    return last


def _fire_and_forget(fn, *args):
    threading.Thread(target=fn, args=args, daemon=True).start()


def _post_json(url, obj):
    try:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=data,
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=2).read()
    except Exception:
        pass


def _get_quiet(url):
    try:
        urllib.request.urlopen(url, timeout=2).read()
    except Exception:
        pass


# ---------------- 播报确认（T6 自己的短语音） ----------------
# 复用 T7 验证过的 HDMI 自愈链路：wpctl 查 sink / hdmi-audio-fix.sh / 音量 150% / pw-play
# 播报队列：每按一下都排进去，一条不落；连按时按顺序播（最多积压 8 条）
_ack_q = deque()
_ack_q_lock = threading.Lock()
_ack_ev = threading.Event()
_ack_thread = None
_ack_on = True
_audio = {"playing": False, "last_end": 0.0, "last_cmd": "", "count": 0,
          "error": "", "ok": None}


def _audio_env():
    """systemd 服务里没有 XDG_RUNTIME_DIR，PipeWire 需要它"""
    env = dict(os.environ)
    if "XDG_RUNTIME_DIR" not in env:
        env["XDG_RUNTIME_DIR"] = "/run/user/%d" % os.getuid()
    return env


def _has_sink():
    try:
        r = subprocess.run(["wpctl", "inspect", "@DEFAULT_AUDIO_SINK@"],
                           env=_audio_env(), timeout=6,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return r.returncode == 0
    except Exception:
        return False


def _ensure_sink():
    """没 sink 就执行 hdmi-audio-fix.sh（T7 会话写的自愈脚本，需要 sudo -n）"""
    if _has_sink():
        return True
    try:
        subprocess.run(["sudo", "-n", "/usr/local/bin/hdmi-audio-fix.sh"],
                       env=_audio_env(), timeout=40,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass
    return _has_sink()


def _ensure_volume(level="1.5"):
    try:
        subprocess.run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", level],
                       env=_audio_env(), timeout=6,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def _warm_audio():
    """启动先把 sink/音量修好，避免第一条确认音被自愈脚本重启 wireplumber 吞掉"""
    try:
        time.sleep(1.0)
        _ensure_sink()
        _ensure_volume("1.5")
    except Exception:
        pass


def _ack_player():
    while True:
        _ack_ev.wait()
        while True:
            with _ack_q_lock:
                if not _ack_q:
                    _ack_ev.clear()
                    break
                path, cmd = _ack_q.popleft()
            _play_owned(path, cmd)


def ack_async(cmd):
    """播报确认：进队列，一条不落；连按时按顺序播"""
    global _ack_thread
    if not _ack_on:
        return
    path = os.path.join(ACK_DIR, cmd + ".wav")
    if not os.path.exists(path):
        return
    with _ack_q_lock:
        if len(_ack_q) >= 8:
            _ack_q.popleft()
        _ack_q.append((path, cmd))
    _ack_ev.set()
    if _ack_thread is None:
        _ack_thread = threading.Thread(target=_ack_player, daemon=True)
        _ack_thread.start()


def _play_owned(path, cmd):
    try:
        _audio["playing"] = True
        _audio["last_cmd"] = cmd
        _ensure_sink()
        _ensure_volume("1.5")
        ok = False
        for cmdline in (["pw-play", path],
                        ["aplay", "-q", "-D", "plughw:0,0", path]):
            try:
                r = subprocess.run(cmdline, timeout=15, env=_audio_env(),
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if r.returncode == 0:
                    ok = True
                    break
            except Exception:
                continue
        _audio["ok"] = ok
        if not ok:
            _audio["error"] = "播放失败: " + path
    except Exception as exc:
        _audio["error"] = "播放异常: %s" % exc
    finally:
        _audio["playing"] = False
        _audio["last_end"] = time.time()
        _audio["count"] += 1


class EchoGuard(threading.Thread):
    """盯 PipeWire 输出流（pw-play/aplay 都走它），在响时让识别闭嘴。

    T7 的自动播报（/speak？）不经过本服务，所以不能只靠“自己播报时静音”；
    用 `pw-dump -m` 增量解析 Stream/Output/Audio 的 state==running。
    """
    def __init__(self):
        super().__init__(daemon=True, name="echo-guard")
        self._cls = {}
        self._st = {}
        self._playing = False
        self._last_true = 0.0
        self._error = ""
        self._events = 0

    def playing(self):
        if _audio["playing"] or self._playing:
            return True
        return time.time() - self._last_true < 0.6

    def snapshot(self):
        return {"playing": self.playing(),
                "streams": sum(1 for v in self._st.values() if v == "running"),
                "error": self._error, "events": self._events}

    def run(self):
        while True:
            try:
                self._watch()
            except Exception as exc:
                self._error = str(exc)
                self._playing = False
                time.sleep(2)

    def _watch(self):
        p = subprocess.Popen(["pw-dump", "-m"], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, bufsize=0, env=_audio_env())
        dec = json.JSONDecoder()
        txt = codecs.getincrementaldecoder("utf-8")()
        buf = ""
        self._error = ""
        fd = p.stdout.fileno()
        try:
            while True:
                chunk = os.read(fd, 65536)
                if not chunk:
                    raise RuntimeError("pw-dump 已退出")
                buf += txt.decode(chunk)
                while True:
                    s = buf.lstrip()
                    if not s:
                        buf = ""
                        break
                    try:
                        obj, idx = dec.raw_decode(s)
                    except json.JSONDecodeError:
                        buf = s
                        break
                    buf = s[idx:]
                    self._apply(obj)
        finally:
            try:
                p.kill()
            except Exception:
                pass

    def _apply(self, obj):
        items = obj if isinstance(obj, list) else [obj]
        for item in items:
            if not isinstance(item, dict):
                continue
            nid = item.get("id")
            if item.get("info") is None:     # 流结束/节点销毁（这类消息只有 id+info，没有 type）
                self._cls.pop(nid, None)
                self._st.pop(nid, None)
                continue
            if item.get("type") != "PipeWire:Interface:Node":
                continue
            info = item.get("info") or {}
            props = info.get("props") or {}
            cls = props.get("media.class")
            if cls:
                self._cls[nid] = cls
            if str(self._cls.get(nid, "")).startswith("Stream/Output/"):
                st = info.get("state", "")
                if st:
                    if self._st.get(nid) != st:
                        self._events += 1
                    self._st[nid] = st
        playing = any(v == "running" for v in self._st.values())
        if playing:
            self._last_true = time.time()
        self._playing = playing


_echo = EchoGuard()


def _echo_playing():
    try:
        return _echo.playing()
    except Exception:
        return _audio["playing"]


def push_event(cmd, label, text, src="voice"):
    """入队 + 落盘 + 触发回调；同命令 1.5 s 内去重"""
    global _seq
    now = time.time()
    with _cond:
        if _events and _events[-1]["cmd"] == cmd and now - _events[-1]["ts"] < 1.5:
            return None
        _seq += 1
        ev = {"seq": _seq, "cmd": cmd, "label": label, "text": text,
              "src": src, "ts": round(now, 3)}
        _events.append(ev)
        _state["last_event"] = ev
        _cond.notify_all()
    _append_log(ev)
    if cmd in ACK_TEXT:
        ack_async(cmd)
    if cmd == "stop" and _opts["stop_url"]:
        _fire_and_forget(_get_quiet, _opts["stop_url"])
    if _opts["hook"]:
        _fire_and_forget(_post_json, _opts["hook"], ev)
    print("[voice] %s <- %r (%s)" % (label, text, src), flush=True)
    return ev


# ---------------- 麦克风 ----------------
def find_mic():
    try:
        out = subprocess.run(["arecord", "-l"], capture_output=True, text=True,
                             timeout=3).stdout
    except Exception:
        return None
    m = re.search(r"card\s+(\d+):.*?device\s+(\d+):", out)
    return "plughw:%s,%s" % m.groups() if m else None


def _set(**kw):
    with _lock:
        _state.update(kw)


def _recognizer():
    if _opts["grammar"]:
        return KaldiRecognizer(_model, SAMPLE_RATE,
                               json.dumps(_opts["grammar"], ensure_ascii=False))
    return KaldiRecognizer(_model, SAMPLE_RATE)


def _wake():
    global _wake_until
    with _wake_lock:
        _wake_until = time.time() + WAKE_WINDOW


def _wake_loop():
    global _wake_until
    while True:
        time.sleep(1.0)
        with _wake_lock:
            left = _wake_until - time.time()
            if _wake_until and left <= 0:
                _wake_until = 0.0
                _set(wake_left=0)
                ack_async("come_back")
            else:
                _set(wake_left=int(max(0, left)))


def _handle_final(res):
    text = res.get("text", "")
    if not text:
        return
    _set(heard=text, heard_ts=time.time(), partial="")
    if is_echo_text(text):        # TTS 回声中转出的整句，不当作命令
        return
    if GAG_RE.search(text):       # 彩蛋：骂车就回“江柏是啥比”
        ack_async("gag")
        return
    if WAKE_RE.search(text):      # 唤醒“灵瞳”→ 回“我在”，开 60 s 窗口
        _wake()
        ack_async("here")
        return
    if WAKE_REQUIRED and time.time() > _wake_until:   # 未唤醒：只响应唤醒词
        return
    hit = match_command(text)
    if hit:
        _wake()                    # 命令也算关键词，窗口续 60 s
        push_event(hit[0], hit[1], text, "voice")


SV_DIR = "/home/sleeper/voice/models/sensevoice"
_sv = None
_sv_lock = threading.Lock()


def _sv_model():
    global _sv
    with _sv_lock:
        if _sv is None:
            import sherpa_onnx
            _sv = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=SV_DIR + "/model.int8.onnx",
                tokens=SV_DIR + "/tokens.txt",
                num_threads=4, use_itn=False, language="zh")
        return _sv


def _sv_text(samples):
    r = _sv_model()
    st = r.create_stream()
    st.accept_waveform(SAMPLE_RATE, samples)
    r.decode_stream(st)
    return (st.result.text or "").strip()

def mic_loop():
    import array
    import math
    while True:
        if not _state["model_ok"]:
            _set(source="none", error="模型未加载")
            time.sleep(4)
            continue
        dev = _state["device"] or find_mic()
        if not dev:
            _set(source="none", listening=False, error="没有麦克风（arecord -l 为空）")
            time.sleep(5)
            continue
        _set(device=dev, source="mic", error="")
        try:
            proc = subprocess.Popen(
                ["arecord", "-q", "-D", dev, "-f", "S16_LE", "-r", str(SAMPLE_RATE),
                 "-c", "1", "-t", "raw"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        except Exception as exc:
            _set(error="arecord: %s" % exc)
            time.sleep(3)
            continue
        _set(listening=True, partial="")
        try:
            _sv_model()                      # 预加载，避免第一句卡 2~3 s
        except Exception as exc:
            _set(error="SenseVoice 加载失败: %s" % exc)
            try:
                proc.kill()
            except Exception:
                pass
            time.sleep(5)
            continue
        muted = False
        buf = array.array('h')
        speaking = False
        quiet = 0
        noise = None
        th = 500
        try:
            while True:
                data = proc.stdout.read(640)          # 20 ms
                if not data:
                    break
                want = _echo_playing()
                if want != muted:                     # TTS 播放开始/结束
                    muted = want
                    _set(muted=muted, partial="")
                    buf = array.array('h')
                    speaking = False
                    quiet = 0
                    continue
                if muted:
                    continue
                if len(data) % 2:
                    data = data[:-1]
                a = array.array('h', data)
                n = len(a)
                if n == 0:
                    continue
                s = 0
                for x in a:
                    s += x * x
                rms = int(math.sqrt(s / n))
                if not speaking:
                    if noise is None:
                        noise = rms
                        th = max(500, noise * 3)
                    if rms > th:
                        speaking = True
                        buf = array.array('h', a)
                        quiet = 0
                        _set(partial="…")
                else:
                    buf.extend(a)
                    if rms > th:
                        quiet = 0
                    else:
                        quiet += 1
                        if quiet >= 25:               # 0.5 s 静音 = 一句结束
                            speaking = False
                            _set(partial="")
                            if len(buf) >= SAMPLE_RATE * 0.20:
                                text = _sv_text([x / 32768.0 for x in buf])
                                if text:
                                    _handle_final({"text": text})
                            buf = array.array('h')
                            quiet = 0
                            noise = rms
                            th = max(500, noise * 3)
                if speaking and len(buf) >= SAMPLE_RATE * 6:   # 兜底：最长 6 s
                    speaking = False
                    _set(partial="")
                    text = _sv_text([x / 32768.0 for x in buf])
                    if text:
                        _handle_final({"text": text})
                    buf = array.array('h')
                    quiet = 0
        except Exception as exc:
            _set(error="识别中断: %s" % exc)
        finally:
            try:
                proc.kill()
            except Exception:
                pass
            _set(listening=False, partial="", muted=False)
        time.sleep(2)

# ---------------- 离线测试 ----------------
def _decode_file(path):
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", path, "-f", "s16le", "-acodec", "pcm_s16le",
         "-ac", "1", "-ar", str(SAMPLE_RATE), "-"],
        capture_output=True, timeout=120).stdout
    if not raw:
        raise RuntimeError("ffmpeg 解码失败: " + path)
    rec = KaldiRecognizer(_model, SAMPLE_RATE)
    if hasattr(rec, "SetWords"):
        rec.SetWords(True)
    for i in range(0, len(raw), CHUNK):
        rec.AcceptWaveform(raw[i:i + CHUNK])
    return json.loads(rec.FinalResult())


def run_test(files, expect_from_name=False):
    global _model
    if not VOSK_OK:
        print("vosk 未安装: " + VOSK_ERR)
        return 2
    _model = Model(_state["model"])
    _set(model_ok=True)
    total = passed = 0
    for f in files:
        if not os.path.exists(f):
            print("缺失:", f)
            continue
        try:
            res = _decode_file(f)
        except Exception as exc:
            print("失败:", os.path.basename(f), exc)
            continue
        text = res.get("text", "")
        hit = match_command(text)
        got = hit[0] if hit else "-"
        total += 1
        exp = None
        if expect_from_name:
            base = os.path.basename(f)
            exp = base.split("_")[0].split("-")[0]
            if exp == "neg":          # 非命令样本：期望“不触发”
                exp = "-"
            elif exp not in LABEL:
                exp = None
        ok = exp is None or got == exp
        passed += ok
        print("%-28s %-24s -> %-8s %s" % (os.path.basename(f), text[:24] or "(空)", got,
                                          "PASS" if ok else ("FAIL 期望 " + str(exp))), flush=True)
    if expect_from_name:
        rate = passed / total * 100 if total else 0
        print("\n合计 %d 条，匹配 %d 条，%0.1f%%" % (total, passed, rate), flush=True)
        return 0 if total and rate >= 90 else 1
    return 0


# ---------------- 网页 ----------------
def _ui_html():
    cmds = json.dumps([{"cmd": c[0], "label": c[1]} for c in COMMANDS], ensure_ascii=False)
    return """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>语音巡检 · 8009</title><style>
:root{--bg:#070a12;--card:#101726;--line:#1e2a42;--fg:#dbe6f5;--dim:#8ea3bf;--cyan:#22d3ee;--green:#34d399;--red:#ef4444;--amber:#fbbf24}
*{box-sizing:border-box}html,body{height:100%%}
body{margin:0;background:radial-gradient(circle at 50%% 0%%,#0d1728,#070a12 60%%);color:var(--fg);
font:15px/1.5 "Noto Sans CJK SC",system-ui;display:flex;flex-direction:column;padding:16px 20px;gap:12px}
header{display:flex;align-items:center;justify-content:space-between;gap:12px}
h1{font-size:22px;margin:0;letter-spacing:1px}h1 small{color:var(--dim);font-size:13px;font-weight:400;margin-left:8px}
#badge{font-size:14px;padding:6px 14px;border-radius:999px;border:1px solid var(--line);background:#111a2b;color:var(--dim);white-space:nowrap}
#badge.on{color:#062b22;background:var(--green);border-color:var(--green);font-weight:700}
#badge.err{color:#fff;background:#7f1d1d;border-color:var(--red)}
#badge.mute{color:#231a02;background:var(--amber);border-color:var(--amber);font-weight:700}
.hear{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:14px 18px;flex:0 0 auto}
.hear .lab{color:var(--dim);font-size:12px;letter-spacing:2px}
#final{font-size:30px;font-weight:700;min-height:42px;letter-spacing:2px}
#partial{color:var(--cyan);font-size:17px;min-height:24px;opacity:.85}
.cmds{display:grid;grid-template-columns:repeat(5,1fr);gap:10px}
.cmd{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:16px 10px;text-align:center;
cursor:pointer;transition:.15s;user-select:none}
.cmd .big{font-size:26px;font-weight:800;letter-spacing:2px}
.cmd .id{color:var(--dim);font-size:11px;letter-spacing:1px;margin-top:4px}
.cmd:hover{border-color:var(--cyan)}.cmd.active{border-color:var(--green);box-shadow:0 0 0 2px #34d39933;background:#0d2420}
.foot{display:flex;gap:14px;align-items:center;color:var(--dim);font-size:12px}
.foot .dot{width:8px;height:8px;border-radius:50%%;background:#334155;display:inline-block;margin-right:6px}
#log{flex:1;overflow:auto;background:#0a0f1a;border:1px solid var(--line);border-radius:14px;padding:8px 12px;font-size:13px}
.ev{display:flex;gap:10px;padding:4px 0;border-bottom:1px dashed #162033}
.ev:last-child{border-bottom:0}.ev b{color:var(--cyan);min-width:74px}.ev .t{color:var(--dim);margin-left:auto;font-variant-numeric:tabular-nums}
</style></head><body>
<header><h1>语音巡检<small>8009 · Vosk 离线关键词</small></h1><div id="badge">初始化…</div></header>
<div class="hear"><div class="lab">听到的内容</div><div id="final">—</div><div id="partial"></div></div>
<div class="cmds" id="cmds"></div>
<div class="foot"><span><span class="dot" id="dot"></span><span id="dev">设备检测中…</span></span>
<span>说话或点按钮都会触发同一事件流</span></div>
<div id="log"></div>
<script>
const CMDS = %s;
const badge = document.getElementById('badge'), fin = document.getElementById('final'),
      par = document.getElementById('partial'), log = document.getElementById('log'),
      dev = document.getElementById('dev'), dot = document.getElementById('dot');
const box = document.getElementById('cmds');
box.innerHTML = CMDS.map(c => `<div class="cmd" data-cmd="${c.cmd}"><div class="big">${c.label}</div><div class="id">${c.cmd}</div></div>`).join('');
box.addEventListener('click', e => {
  const el = e.target.closest('.cmd'); if (!el) return;
  fetch('/cmd?name=' + el.dataset.cmd, {method:'POST'});
});
async function status(){
  try {
    const s = await (await fetch('/status')).json();
    if (s.muted) { badge.className = 'mute'; badge.textContent = '🔇 播报中，暂不识别'; }
    else { badge.className = s.listening ? 'on' : (s.model_ok ? '' : 'err');
           badge.textContent = s.listening ? '● 监听中' : (s.model_ok ? '待麦克风' : '模型未加载'); }
    fin.textContent = s.heard || '—';
    par.textContent = s.partial ? '… ' + s.partial : '';
    dev.textContent = s.device || (s.error || '无设备');
    dot.style.background = s.listening ? '#34d399' : '#334155';
    const ev = s.last_event;
    for (const el of document.querySelectorAll('.cmd')) {
      el.classList.toggle('active', !!ev && ev.cmd === el.dataset.cmd && (Date.now()/1000 - ev.ts < 2));
    }
  } catch(e) { badge.className='err'; badge.textContent='服务未响应'; }
}
async function logs(){
  try {
    const r = await (await fetch('/api/log?limit=40')).json();
    log.innerHTML = r.events.slice().reverse().map(e =>
      `<div class="ev"><b>${e.label}</b><span>${e.src === 'voice' ? '🎙' : '🖱'} ${e.text || ''}</span><span class="t">${new Date(e.ts*1000).toLocaleTimeString('zh-CN',{hour12:false})}</span></div>`
    ).join('') || '<div style="color:#8ea3bf">还没有命令事件</div>';
  } catch(e) {}
}
status(); logs(); setInterval(status, 500); setInterval(logs, 1500);
</script></body></html>""" % cmds


# ---------------- HTTP ----------------
class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "voice/1.0"

    def log_message(self, fmt, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def do_POST(self):
        self.do_GET()

    def do_GET(self):
        u = urlparse(self.path)
        path = u.path
        q = parse_qs(u.query)
        try:
            if path == "/health":
                self._json({"ok": True, "listening": _state["listening"],
                            "muted": _state["muted"],
                            "model_ok": _state["model_ok"], "seq": _seq})
            elif path == "/status":
                with _lock:
                    st = dict(_state)
                st["uptime_s"] = round(time.time() - st["started"], 1)
                st["seq"] = _seq
                st["commands"] = [{"cmd": c[0], "label": c[1]} for c in COMMANDS]
                st["echo"] = _echo.snapshot()
                st["ack"] = {"on": _ack_on, "playing": _audio["playing"],
                             "count": _audio["count"],
                             "last_cmd": _audio["last_cmd"],
                             "ok": _audio["ok"], "error": _audio["error"]}
                self._json(st)
            elif path == "/events":
                try:
                    since = int(q.get("since", ["0"])[0])
                except ValueError:
                    since = 0
                try:
                    wait = max(0, min(60, float(q.get("wait", ["0"])[0])))
                except ValueError:
                    wait = 0
                with _cond:
                    if _seq <= since and wait:
                        _cond.wait(wait)
                    evs = [e for e in _events if e["seq"] > since]
                self._json({"seq": _seq, "events": evs[-20:]})
            elif path == "/api/log":
                try:
                    limit = max(1, min(200, int(q.get("limit", ["50"])[0])))
                except ValueError:
                    limit = 50
                self._json({"events": list(_events)[-limit:]})
            elif path == "/api/commands":
                self._json({"commands": [{"cmd": c[0], "label": c[1], "words": c[2]}
                                         for c in COMMANDS]})
            elif path == "/cmd":
                name = q.get("name", [""])[0]
                if name not in LABEL:
                    self._json({"ok": False, "error": "unknown cmd"}, 400)
                    return
                ev = push_event(name, LABEL[name], "网页按钮", "web")
                self._json({"ok": True, "event": ev})
            elif path == "/":
                self._send(200, _ui_html(), "text/html; charset=utf-8")
            else:
                self.send_error(404, "not found")
        except Exception as exc:
            import traceback
            traceback.print_exc()
            self._json({"ok": False, "error": str(exc)}, 500)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=os.environ.get("VOICE_MODEL", DEFAULT_MODEL))
    ap.add_argument("--port", type=int, default=int(os.environ.get("VOICE_PORT", "8009")))
    ap.add_argument("--device", default=os.environ.get("VOICE_DEV", ""))
    ap.add_argument("--hook", default=os.environ.get("VOICE_HOOK", ""),
                    help="命令回调 URL（POST JSON），给 patrol.py 用")
    ap.add_argument("--stop-url", default=os.environ.get("VOICE_STOP_URL", SENSOR + "/cmd?l=0&r=0"),
                    help="说“停”时额外调用的急停 URL")
    ap.add_argument("--no-stop", action="store_true")
    ap.add_argument("--no-ack", action="store_true", help="不播报确认语音")
    ap.add_argument("--grammar", action="store_true", help="限制词表识别（实验）")
    ap.add_argument("--test", nargs="+", metavar="WAV")
    ap.add_argument("--selftest", metavar="DIR")
    args = ap.parse_args()

    _state["model"] = os.path.abspath(args.model)
    if args.test or args.selftest:
        files = args.test or sorted(
            os.path.join(args.selftest, f) for f in os.listdir(args.selftest)
            if f.lower().endswith((".wav", ".mp3")))
        return run_test(files, expect_from_name=bool(args.selftest))

    global _seq, _ack_on, _model
    _seq = _load_last_seq()
    _ack_on = not args.no_ack

    _set(model_ok=False)
    if not VOSK_OK:
        _set(error="vosk 未安装（用 ~/voice/.venv/bin/python 启动）: " + VOSK_ERR)
        print("[voice] " + _state["error"], flush=True)
    elif not os.path.isdir(_state["model"]):
        _set(error="模型目录不存在: " + _state["model"])
        print("[voice] " + _state["error"], flush=True)
    else:
        try:
            SetLogLevel(-1)
            t0 = time.time()
            _model = Model(_state["model"])
            _set(model_ok=True)
            print("[voice] 模型加载 %.1fs: %s" % (time.time() - t0, _state["model"]), flush=True)
        except Exception as exc:
            _set(error="模型加载失败: %s" % exc)
            print("[voice] " + _state["error"], flush=True)

    if args.device:
        _set(device=args.device)
    elif not find_mic():
        print("[voice] 没检测到麦克风：网页按钮/HTTP 仍可用，插上后自动重试", flush=True)
    if args.no_stop:
        _opts["stop_url"] = ""
    else:
        _opts["stop_url"] = args.stop_url
    _opts["hook"] = args.hook

    threading.Thread(target=_warm_audio, daemon=True).start()
    threading.Thread(target=_wake_loop, daemon=True).start()
    _echo.start()
    threading.Thread(target=mic_loop, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", args.port), H)
    srv.daemon_threads = True
    print("[voice] http://0.0.0.0:%d  hook=%r stop=%r ack=%r" % (
        args.port, _opts["hook"], _opts["stop_url"], _ack_on), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
