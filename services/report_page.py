#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""巷道巡检报告页（T10）

把 ~/defects.db 里的抓拍记录按"巡检批次"汇总成一页可打印的报告：
  · 批次 = 相邻两条记录间隔 < 10 min 的连续段（一次巡检一趟）
  · 站点 = 按 0.3 m 里程分档去重（一次停车拍顶板+侧壁算同一站）
  · 缺陷 = pixels > 0 的记录（就是 detector 判出裂缝的那些）

由 defect_service.py 以 /report、/api/report 调用；也可单独出静态页：
    python3 report_page.py --db ~/defects.db --out /tmp/report.html
"""
import argparse
import html
import json
import os
import sqlite3
import time

GAP_S = 600.0        # 两批之间超过 10 min 就算新的一次巡检
STEP_M = 0.3         # 站距（与演示计划 §3 一致）

CAM_NAME = {"top": "顶板", "side": "侧壁"}


# ---------------- 取数 ----------------
def load_rows(db_path):
    con = sqlite3.connect(db_path, timeout=5)
    con.row_factory = sqlite3.Row
    try:
        rows = [dict(r) for r in con.execute("SELECT * FROM defects ORDER BY ts ASC")]
    finally:
        con.close()
    return rows


def split_sessions(rows, gap=GAP_S):
    """按时间间隔切批次，返回 [[row, ...], ...]（早 → 晚）"""
    out = []
    for r in rows:
        if not out or (r["ts"] or 0) - (out[-1][-1]["ts"] or 0) > gap:
            out.append([])
        out[-1].append(r)
    return out


def cam_of(row):
    note = (row.get("note") or "").strip()
    return note.split(" ")[0] if note else "top"


# ---------------- 统计 ----------------
def summarize(rows):
    st = {
        "captures": len(rows), "top": 0, "side": 0,
        "defects": 0, "stations": 0,
        "mileage_m": 0.0, "duration_s": 0.0,
        "max_width_mm": 0.0, "avg_width_mm": 0.0, "max_conf": 0.0,
    }
    if not rows:
        return st
    miles = [float(r["mileage_m"] or 0) for r in rows]
    for r in rows:
        if cam_of(r) == "side":
            st["side"] += 1
        else:
            st["top"] += 1
    defects = [r for r in rows if (r["pixels"] or 0) > 0]
    st["defects"] = len(defects)
    widths = [float(r["width_mm"] or 0) for r in defects]
    st["max_width_mm"] = round(max(widths), 2) if widths else 0.0
    st["avg_width_mm"] = round(sum(widths) / len(widths), 2) if widths else 0.0
    st["max_conf"] = round(max([float(r["conf"] or 0) for r in defects]), 3) if defects else 0.0
    st["mileage_m"] = round(max(miles) - min(miles), 2) if miles else 0.0
    st["duration_s"] = round(max(r["ts"] for r in rows) - min(r["ts"] for r in rows), 1)
    if any(m > 0 for m in miles):
        st["stations"] = len({int(round(m / STEP_M)) for m in miles})
    else:
        st["stations"] = 1          # 里程没动（静态测试），按一站算，不瞎报
    return st


def _iso(ts):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)) if ts else ""


def _hhmmss(ts):
    return time.strftime("%H:%M:%S", time.localtime(ts)) if ts else "--:--:--"


def fmt_dur(sec):
    sec = int(round(sec or 0))
    if sec < 60:
        return "%d s" % sec
    m, s = divmod(sec, 60)
    if m < 60:
        return "%d min %02d s" % (m, s)
    h, m = divmod(m, 60)
    return "%d h %02d min" % (h, m)


def dur_short(sec):
    sec = int(round(sec or 0))
    if sec < 60:
        return "%d" % sec
    m, s = divmod(sec, 60)
    if m < 60:
        return "%d:%02d" % (m, s)
    h, m = divmod(m, 60)
    return "%d:%02d" % (h, m)


def dur_unit(sec):
    sec = int(round(sec or 0))
    if sec < 60:
        return "s"
    return "min:s" if sec < 3600 else "h:min"


def collect(db_path, batch=0, since=None, until=None, all_=False, limit=2000):
    """返回报告数据（dict）。batch 从 0 = 最新一批开始数。"""
    rows = load_rows(db_path)
    sessions = split_sessions(rows)
    total_batches = len(sessions)

    if since is not None or until is not None:
        lo = since if since is not None else 0
        hi = until if until is not None else time.time()
        picked = [r for r in rows if lo <= (r["ts"] or 0) <= hi]
        batch_idx = -1
    elif all_:
        picked = rows
        batch_idx = -1
    else:
        batch_idx = max(0, min(int(batch or 0), max(0, total_batches - 1)))
        picked = sessions[-1 - batch_idx] if total_batches else []

    picked = picked[-limit:]
    stats = summarize(picked)

    out_rows = []
    for i, r in enumerate(picked):
        cam = cam_of(r)
        out_rows.append({
            "seq": i + 1,
            "id": r.get("id"),
            "ts": r.get("ts"),
            "time": _hhmmss(r.get("ts")),
            "date": _iso(r.get("ts")),
            "cam": cam,
            "cam_name": CAM_NAME.get(cam, cam),
            "mileage_m": round(float(r.get("mileage_m") or 0), 2),
            "width_mm": round(float(r.get("width_mm") or 0), 2),
            "conf": round(float(r.get("conf") or 0), 3),
            "pixels": int(r.get("pixels") or 0),
            "found": (r.get("pixels") or 0) > 0,
            "annot": os.path.basename(r.get("annot") or ""),
            "raw": os.path.basename(r.get("raw") or ""),
        })

    batches = [{
        "index": i,
        "since": s[0]["ts"], "until": s[-1]["ts"],
        "captures": len(s),
        "defects": sum(1 for r in s if (r["pixels"] or 0) > 0),
    } for i, s in enumerate(sessions)]

    return {
        "generated_at": time.time(),
        "generated": _iso(time.time()),
        "db": db_path,
        "batch": batch_idx,
        "batches_total": total_batches,
        "batches": batches,
        "all": bool(all_ or batch_idx < 0),
        "since": picked[0]["ts"] if picked else None,
        "until": picked[-1]["ts"] if picked else None,
        "stats": stats,
        "rows": out_rows,
    }


# ---------------- 页面 ----------------
CSS = """
:root{--bg:#070a12;--card:#101726;--line:#1e2a42;--fg:#dbe6f5;--dim:#8ea3bf;
 --cyan:#22d3ee;--red:#f87171;--amber:#fbbf24;--green:#34d399}
*{box-sizing:border-box}
body{margin:0;color:var(--fg);font:14px/1.55 "Noto Sans CJK SC",system-ui,sans-serif;
 background:
  radial-gradient(900px 420px at 18% -10%, rgba(34,211,238,.10), transparent 60%),
  radial-gradient(700px 380px at 88% 0%, rgba(248,113,113,.07), transparent 60%),
  repeating-linear-gradient(0deg,#0a0f1b 0 32px,#0b111e 32px 33px),
  repeating-linear-gradient(90deg,#0a0f1b 0 32px,#0b111e 32px 33px),
  var(--bg);
 padding:22px 26px 40px}
.wrap{max-width:1180px;margin:0 auto}
header{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;flex-wrap:wrap;
 border-bottom:1px solid var(--line);padding-bottom:14px;margin-bottom:18px}
.eyebrow{font:11.5px/1 "DejaVu Sans Mono",monospace;letter-spacing:2.2px;color:var(--dim);text-transform:uppercase}
h1{font:600 27px/1.2 "DejaVu Serif",serif;margin:6px 0 4px;letter-spacing:.5px}
.sub{color:var(--dim);font-size:13px}
.sub b{color:var(--fg);font-weight:600}
.actions{display:flex;gap:8px;flex-wrap:wrap}
button,.btn{background:#16233a;color:var(--fg);border:1px solid var(--line);border-radius:9px;
 padding:8px 14px;cursor:pointer;font-size:13px;text-decoration:none;display:inline-block}
button:hover,.btn:hover{border-color:var(--cyan);color:#fff}
button.primary{background:#0e3540;border-color:#1b6d7c;color:#b9f4ff}
button.primary:hover{background:#124653}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(148px,1fr));gap:12px;margin-bottom:18px}
.kpi{background:linear-gradient(180deg,#111a2c,#0d1420);border:1px solid var(--line);
 border-radius:14px;padding:12px 14px 11px;min-height:88px}
.kpi .k{font:11px/1.2 "DejaVu Sans Mono",monospace;letter-spacing:1.05px;color:var(--dim)}
.kpi .v{font:600 30px/1.15 "DejaVu Sans Mono",monospace;margin-top:8px;color:#eaf3ff}
.kpi .v small{font-size:13px;color:var(--dim);font-weight:400;margin-left:3px}
.kpi .n{font-size:11.5px;color:var(--dim);margin-top:3px;line-height:1.4}
.kpi.red .v{color:var(--red)} .kpi.cyan .v{color:var(--cyan)} .kpi.green .v{color:var(--green)}
.kpi .k{white-space:nowrap}
@media (max-width:1180px){.kpis{grid-template-columns:repeat(3,1fr)}}
.banner{display:flex;align-items:center;gap:10px;background:#171018;border:1px solid #4a2230;
 border-left:3px solid var(--red);border-radius:10px;padding:10px 14px;margin-bottom:16px;font-size:13.5px}
.banner.ok{background:#0c1a17;border-color:#1d4a3c;border-left-color:var(--green)}
.banner .mono{font-family:"DejaVu Sans Mono",monospace}
table{width:100%;border-collapse:collapse;background:rgba(16,23,38,.55);
 border:1px solid var(--line);border-radius:12px;overflow:hidden}
th{font:11.5px/1.2 "DejaVu Sans Mono",monospace;letter-spacing:1.2px;color:var(--dim);
 text-align:left;padding:9px 10px;border-bottom:1px solid var(--line);font-weight:500;white-space:nowrap}
td{padding:8px 10px;border-bottom:1px solid #162136;vertical-align:middle;font-size:13px}
tr:last-child td{border-bottom:0}
td.num{font-family:"DejaVu Sans Mono",monospace;font-size:13px}
td img{width:96px;height:72px;object-fit:cover;border-radius:7px;display:block;
 background:#04060b;cursor:zoom-in;border:1px solid #1b2740}
.badge{display:inline-block;border-radius:7px;padding:1px 8px;font-size:12px;border:1px solid}
.badge.hit{background:#2a1219;color:#ff9b9b;border-color:#5a2230}
.badge.miss{background:#0e1a22;color:#7fa8b8;border-color:#1e3a46}
.cam{font-size:12.5px;color:var(--cyan)}
.empty{padding:40px;text-align:center;color:var(--dim);border:1px dashed var(--line);border-radius:12px}
footer{margin-top:18px;color:var(--dim);font-size:12px;line-height:1.8}
footer code{font-family:"DejaVu Sans Mono",monospace;color:#a9c2df}
#view{position:fixed;inset:0;background:#000d;display:none;align-items:center;justify-content:center;z-index:9}
#view img{max-width:96vw;max-height:92vh;box-shadow:0 10px 40px #000}
@media (prefers-reduced-motion:reduce){*{transition:none!important;animation:none!important}}

/* ---- 打印 / 导出 PDF：白底 A4，去掉交互控件 ---- */
@media print{
 @page{size:A4;margin:11mm 10mm}
 body{background:#fff!important;color:#111;padding:0}
 .wrap{max-width:none}
 .noprint{display:none!important}
 header{border-color:#bbb;padding-bottom:8px;margin-bottom:10px}
 .eyebrow{color:#666} h1{color:#000;font-size:21px}
 .sub{color:#333} .sub b{color:#000}
 .kpis{grid-template-columns:repeat(3,1fr);gap:7px;margin-bottom:10px}
 .kpi{background:#fff;border:1px solid #ccc;border-radius:8px;min-height:0;padding:7px 9px}
 .kpi .k{color:#555} .kpi .v{color:#000;font-size:22px;margin-top:3px}
 .kpi .v small{color:#555} .kpi .n{color:#555}
 .banner{background:#fff;border:1px solid #c99;border-left:4px solid #b33;color:#111;margin-bottom:9px;padding:7px 10px}
 .banner.ok{border-color:#9c9;border-left-color:#2a7}
 table{background:#fff;border-color:#bbb}
 th{color:#444;border-color:#bbb;padding:5px 7px}
 td{border-color:#ddd;padding:5px 7px;font-size:11.5px}
 td img{width:74px;height:56px;border-color:#ccc}
 .cam{color:#333}
 .badge{border-color:#999;color:#333;background:#fff}
 .badge.hit{color:#a00;border-color:#a00;background:#fff}
 .badge.miss{color:#555;background:#fff}
 footer{color:#555} footer code{color:#333}
 tr{break-inside:avoid}
 thead{display:table-header-group}
}
"""

JS = """
function zoom(u){document.getElementById('vi').src=u;document.getElementById('view').style.display='flex'}
document.addEventListener('keydown',function(e){if(e.key==='Escape')document.getElementById('view').style.display='none'});
"""


def _esc(s):
    return html.escape(str(s if s is not None else ""))


def _page(title, body, extra_head="", base=""):
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        + ('<base href="' + _esc(base) + '">' if base else "") +
        "<title>" + _esc(title) + "</title>"
        "<style>" + CSS + "</style>" + extra_head + '<link rel="stylesheet" href="http://127.0.0.1:8015/guizang-midnight.css?v=14"><script src="http://127.0.0.1:8015/lunqu-claude-plugin.js?v=14"></script><style id="hc-report">@media screen {:root{--fg:var(--ink)!important;--dim:var(--muted)!important;}.eyebrow,.sub,th,.kpi .k,.kpi .v small,.kpi .n,footer,.empty{color:var(--muted)!important;font-weight:700!important;}h1,.sub b,.kpi .v,td,footer code{color:var(--ink)!important;font-weight:800!important;}.kpi.red .v{color:var(--bad-fg)!important;}.kpi.cyan .v{color:var(--accent)!important;}.kpi.green .v{color:var(--good-fg)!important;}table{background:var(--surface)!important;border:var(--bw) solid var(--line)!important;border-radius:4px!important;}th,td{border-bottom:1.5px solid var(--line)!important;}.banner{background:var(--warn-bg)!important;color:var(--ink)!important;border:2px solid var(--warn-fg)!important;}.banner.ok{background:var(--good-bg)!important;border-color:var(--good-fg)!important;}.badge.hit{background:var(--bad-bg)!important;color:var(--bad-fg)!important;border-color:var(--bad-fg)!important;font-weight:800!important;}.badge.miss{background:var(--badge-bg)!important;color:var(--muted)!important;border-color:var(--line)!important;font-weight:700!important;}.cam{color:var(--accent)!important;font-weight:800!important;}}</style>' + "</head><body><div class=\"wrap\">"
        + body +
        '<div id="view" onclick="this.style.display=\'none\'"><img id="vi" src="" alt=""></div>'
        "<script>" + JS + "</script></div></body></html>"
    )


def _kpi(k, v, unit="", note="", cls=""):
    u = ('<small>' + _esc(unit) + "</small>") if unit else ""
    n = ('<div class="n">' + _esc(note) + "</div>") if note else ""
    return ('<div class="kpi ' + cls + '"><div class="k">' + _esc(k) +
            '</div><div class="v">' + _esc(v) + u + "</div>" + n + "</div>")


def _batch_links(rep):
    if rep["all"] or rep["batch"] < 0:
        newer = ("".join([]) if rep["batches_total"] else "")
        out = []
        if rep["batches_total"]:
            out.append('<a class="btn" href="/report?batch=0">最新一批</a>')
        return "".join(out)
    out = []
    if rep["batch"] > 0:
        out.append('<a class="btn" href="/report?batch=%d">← 更新一批</a>' % (rep["batch"] - 1))
    if rep["batch"] < rep["batches_total"] - 1:
        out.append('<a class="btn" href="/report?batch=%d">更早一批 →</a>' % (rep["batch"] + 1))
    out.append('<a class="btn" href="/report?all=1">全部记录</a>')
    return "".join(out)


def render(rep, base=""):
    """base = 导出 PDF 时用，如 http://127.0.0.1:8003/（file:// 页面要能取到 /shots 图）"""
    st = rep["stats"]
    rows = rep["rows"]

    if rep["all"]:
        scope = "全部记录（共 %d 批）" % rep["batches_total"]
    elif rep["batches_total"]:
        scope = "第 %d 批 / 共 %d 批（最新为第 1 批）" % (rep["batch"] + 1, rep["batches_total"])
    else:
        scope = "暂无记录"

    if rep["since"]:
        win = "%s — %s" % (_iso(rep["since"]), _hhmmss(rep["until"]))
    else:
        win = "—"

    if st["defects"]:
        banner_cls = ""
        banner = ("本次发现 <b>%d</b> 处裂缝，最大宽度 <b>%.2f mm</b>，最高置信 %.2f"
                  % (st["defects"], st["max_width_mm"], st["max_conf"]))
    else:
        banner_cls = " ok"
        banner = "本次未发现裂缝" if st["captures"] else "本批没有抓拍记录"

    kpis = "".join([
        _kpi("站点 STATIONS", st["stations"], "站", "按里程 %.1f m 分档" % STEP_M),
        _kpi("拍照 CAPTURES", st["captures"], "张",
             "顶板 %d · 侧壁 %d" % (st["top"], st["side"])),
        _kpi("缺陷 DEFECTS", st["defects"], "处",
             ("检出率 %d%%" % round(100.0 * st["defects"] / st["captures"])) if st["captures"] else "",
             "red" if st["defects"] else ""),
        _kpi("里程 MILEAGE", "%.2f" % st["mileage_m"], "m", "本批首末差", "cyan"),
        _kpi("耗时 DURATION", dur_short(st["duration_s"]), dur_unit(st["duration_s"]),
             fmt_dur(st["duration_s"]) + " · 首张到末张"),
        _kpi("最大宽度 MAX WIDTH", "%.2f" % st["max_width_mm"], "mm",
             ("均值 %.2f mm" % st["avg_width_mm"]) if st["defects"] else "无缺陷", "amber"),
    ])

    if rows:
        trs = []
        for r in rows:
            badge = ('<span class="badge hit">裂缝</span>' if r["found"]
                     else '<span class="badge miss">无</span>')
            img = ""
            if r["annot"]:
                u = "/shots/" + _esc(r["annot"])
                img = ('<img src="' + u + '" loading="lazy" alt="" onclick="zoom(\'%s\')">' % u)
            trs.append(
                "<tr><td class=\"num\">%d</td><td class=\"num\">%s</td>"
                "<td><span class=\"cam\">%s</span></td>"
                "<td class=\"num\">%.2f</td><td class=\"num\">%.2f</td>"
                "<td class=\"num\">%.2f</td><td>%s</td><td>%s</td></tr>"
                % (r["seq"], r["time"], _esc(r["cam_name"]), r["mileage_m"],
                   r["width_mm"], r["conf"], badge, img))
        table = ("<table><thead><tr><th>#</th><th>时间</th><th>相机</th>"
                 "<th>里程 m</th><th>宽度 mm</th><th>置信</th><th>判定</th><th>图片</th>"
                 "</tr></thead><tbody>" + "".join(trs) + "</tbody></table>")
    else:
        table = '<div class="empty">本批没有抓拍记录</div>'

    head = ('<header><div><div class="eyebrow">Tunnel Inspection Report</div>'
            "<h1>巷道巡检报告</h1>"
            '<div class="sub">批次：<b>%s</b> · 时间窗：<b>%s</b></div></div>'
            % (_esc(scope), _esc(win)))
    bar = ('<div class="actions noprint">' + _batch_links(rep)
           + '<a class="btn" href="/gallery">图墙</a>'
           + '<button class="primary" onclick="location.href=\'/report.pdf\'+location.search">'
             "导出 PDF</button>"
           + '<button onclick="window.print()">打印</button>'
           + '<button onclick="location.reload()">刷新</button>'
           + "</div></header>")
    banner_html = ('<div class="banner' + banner_cls + '"><span class="mono">&#9679;</span><span>'
                   + banner + "</span></div>")
    foot = ("<footer>"
            "口径：<code>站点</code>=按 0.3 m 里程分档去重（同站顶板+侧壁算一站）；"
            "<code>缺陷</code>=检测像素数 &gt; 0 的记录；<code>里程</code>=本批首末里程差；"
            "<code>耗时</code>=本批首末记录时间差。<br>"
            "数据源：<code>" + _esc(os.path.basename(rep["db"])) + "</code> · "
            "批次划分：相邻记录间隔 &gt; " + str(int(GAP_S / 60)) + " min 视为新一趟 · "
            "生成于 <code>" + _esc(rep["generated"]) + "</code> · "
            "服务 <code>8003 defect-service</code></footer>")
    body = (head + bar + banner_html + '<div class="kpis">' + kpis + "</div>"
            + table + foot)
    return _page("巷道巡检报告 " + _esc(rep["generated"][:10]), body, base=base)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.path.expanduser("~/defects.db"))
    ap.add_argument("--out", default="/tmp/report.html")
    ap.add_argument("--batch", type=int, default=0)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--json", action="store_true", help="只打 JSON 统计")
    a = ap.parse_args()
    rep = collect(a.db, batch=a.batch, all_=a.all)
    if a.json:
        print(json.dumps({k: rep[k] for k in ("batch", "batches_total", "since", "until", "stats")},
                         ensure_ascii=False, indent=2))
        return
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write(render(rep))
    print(a.out)


if __name__ == "__main__":
    main()
