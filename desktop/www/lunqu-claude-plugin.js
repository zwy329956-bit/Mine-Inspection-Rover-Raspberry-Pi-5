(function () {
  const API = "http://127.0.0.1:8016";
  const LABELS = {
    parchment: "☀ 羊皮纸 · 转换深色",
    frost:     "☾ 巡巡柔焦 · 转换羊皮纸",
    topo:      "◈ 等高线 · 转换羊皮纸",
    bedrock:   "▣ 暗岩 · 转换羊皮纸"
  };

  function applySettingsLocal(s) {
    if (!s) return;
    const theme = s.theme || "parchment";
    document.documentElement.setAttribute("data-bg", theme);
    document.documentElement.setAttribute("data-border", s.boldBorder === false ? "thin" : "bold");
    if (s.fontScale && s.fontScale !== 100) {
      document.documentElement.style.zoom = (s.fontScale / 100).toFixed(2);
    } else {
      document.documentElement.style.zoom = "";
    }
    try { localStorage.setItem("lunqu_ui_cache", JSON.stringify(s)); } catch (e) {}
    const tbtn = document.getElementById("lunqu-toggle-btn");
    if (tbtn) tbtn.textContent = LABELS[theme] || LABELS.parchment;
    window.dispatchEvent(new CustomEvent("lunqu-bg-change", { detail: theme }));
    document.querySelectorAll("iframe").forEach(f => { try { f.contentWindow.postMessage({ lunquSettings: s }, "*"); } catch(e){} });
  }

  let bootCfg = { theme: "parchment", fontScale: 100, boldBorder: true };
  try {
    const raw = localStorage.getItem("lunqu_ui_cache");
    if (raw) Object.assign(bootCfg, JSON.parse(raw));
  } catch (e) {}
  applySettingsLocal(bootCfg);

  async function syncFromServer() {
    try {
      const r = await fetch(API + "/api/state", { cache: "no-store" });
      const d = await r.json();
      if (d && d.ok && d.settings) {
        bootCfg = d.settings;
        applySettingsLocal(bootCfg);
      }
    } catch (e) {}
  }

  async function saveToServer(patch) {
    Object.assign(bootCfg, patch);
    applySettingsLocal(bootCfg);
    try {
      const r = await fetch(API + "/api/set", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patch)
      });
      const d = await r.json();
      if (d && d.ok && d.settings) {
        bootCfg = d.settings;
        applySettingsLocal(bootCfg);
      }
    } catch (e) {}
  }

  window.LunquSettings = {
    get: () => bootCfg,
    set: saveToServer,
    sync: syncFromServer
  };

  function mountQuickBar() {
    if (window.self !== window.top || !document.body || document.getElementById("lunqu-quick-bar")) return;
    const isSettingsPage = location.pathname.indexOf("settings.html") !== -1;
    const bar = document.createElement("div");
    bar.id = "lunqu-quick-bar";

    const tbtn = document.createElement("button");
    tbtn.id = "lunqu-toggle-btn";
    tbtn.className = "qbtn";
    const cur = document.documentElement.getAttribute("data-bg") || "parchment";
    tbtn.textContent = LABELS[cur] || LABELS.parchment;
    tbtn.title = "一键转换浅色羊皮纸 / 深色柔焦主题";
    tbtn.addEventListener("click", function () {
      const now = document.documentElement.getAttribute("data-bg") || "parchment";
      const next = (now === "parchment") ? "frost" : "parchment";
      saveToServer({ theme: next });
    });
    bar.appendChild(tbtn);

    if (!isSettingsPage) {
      const sbtn = document.createElement("a");
      sbtn.className = "qbtn";
      sbtn.href = "http://127.0.0.1:8015/settings.html?v=14";
      sbtn.textContent = "⚙ 设置";
      bar.appendChild(sbtn);
    }

    document.body.appendChild(bar);
  }

  function catmullRomPath(pts) {
    if (pts.length === 0) return "";
    if (pts.length === 1) return `M ${pts[0][0].toFixed(1)} ${pts[0][1].toFixed(1)}`;
    let d = `M ${pts[0][0].toFixed(1)} ${pts[0][1].toFixed(1)}`;
    for (let i = 0; i < pts.length - 1; i++) {
      const p0 = pts[i === 0 ? i : i - 1];
      const p1 = pts[i];
      const p2 = pts[i + 1];
      const p3 = pts[i + 2 < pts.length ? i + 2 : i + 1];
      const cp1x = p1[0] + (p2[0] - p0[0]) / 6;
      const cp1y = p1[1] + (p2[1] - p0[1]) / 6;
      const cp2x = p2[0] - (p3[0] - p1[0]) / 6;
      const cp2y = p2[1] - (p3[1] - p1[1]) / 6;
      d += ` C ${cp1x.toFixed(1)} ${cp1y.toFixed(1)}, ${cp2x.toFixed(1)} ${cp2y.toFixed(1)}, ${p2[0].toFixed(1)} ${p2[1].toFixed(1)}`;
    }
    return d;
  }

  window.LunquSparkline = {
    render: function (svgEl, values, opts) {
      if (!svgEl) return;
      opts = opts || {};
      const bg = document.documentElement.getAttribute("data-bg") || "parchment";
      const isLight = (bg === "parchment");
      const W = opts.width || 420;
      const H = opts.height || 58;
      const padT = 8, padB = 8, padL = 4, padR = 48;
      const plotW = W - padL - padR;
      const plotH = H - padT - padB;
      const stroke = isLight ? (opts.strokeLight || "#b86b1f") : (opts.stroke || "#e0aa4f");
      const gridCol = isLight ? "rgba(28,25,21,0.24)" : "rgba(236,226,207,0.22)";
      const baseCol = isLight ? "rgba(28,25,21,0.42)" : "rgba(236,226,207,0.36)";
      const txtCol  = isLight ? "#2c261e" : "#f3ead8";
      const gid = "grad_" + (svgEl.id || Math.random().toString(36).slice(2, 8));
      const clean = (values || []).filter(v => typeof v === "number" && isFinite(v));

      let gridHtml =
        `<line x1="${padL}" y1="${padT}" x2="${padL + plotW}" y2="${padT}" stroke="${gridCol}" stroke-dasharray="3 4" stroke-width="1.3"/>` +
        `<line x1="${padL}" y1="${(padT + plotH / 2).toFixed(1)}" x2="${padL + plotW}" y2="${(padT + plotH / 2).toFixed(1)}" stroke="${gridCol}" stroke-dasharray="3 4" stroke-width="1.2"/>` +
        `<line x1="${padL}" y1="${padT + plotH}" x2="${padL + plotW}" y2="${padT + plotH}" stroke="${baseCol}" stroke-width="1.7"/>`;

      if (clean.length < 2) {
        svgEl.setAttribute("viewBox", `0 0 ${W} ${H}`);
        svgEl.innerHTML = gridHtml +
          `<text x="${padL + 6}" y="${padT + plotH / 2 + 4}" fill="${txtCol}" font-size="11" font-weight="800">等待采样曲线…</text>`;
        return;
      }

      let mn = Math.min.apply(null, clean);
      let mx = Math.max.apply(null, clean);
      const span = mx - mn;
      const pad = span < 1e-4 ? Math.max(Math.abs(mx) * 0.08, 1) : span * 0.18;
      const lo = mn - pad;
      const hi = mx + pad;

      const maxPts = 40;
      const data = clean.slice(-maxPts);
      const stepX = plotW / Math.max(maxPts - 1, 1);
      const startX = padL + plotW - (data.length - 1) * stepX;

      const pts = data.map((v, i) => {
        const x = startX + i * stepX;
        const y = padT + plotH - ((v - lo) / (hi - lo)) * plotH;
        return [x, Math.max(padT, Math.min(padT + plotH, y))];
      });

      const lineD = catmullRomPath(pts);
      const last = pts[pts.length - 1];
      const first = pts[0];
      const areaD = `${lineD} L ${last[0].toFixed(1)} ${(padT + plotH).toFixed(1)} L ${first[0].toFixed(1)} ${(padT + plotH).toFixed(1)} Z`;
      const fmt = opts.fmt || (v => (Math.abs(v) >= 100 ? v.toFixed(0) : v.toFixed(1)));

      svgEl.setAttribute("viewBox", `0 0 ${W} ${H}`);
      svgEl.innerHTML = `
        <defs>
          <linearGradient id="${gid}" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="${stroke}" stop-opacity="${isLight ? '0.28' : '0.38'}"/>
            <stop offset="88%" stop-color="${stroke}" stop-opacity="0.05"/>
            <stop offset="100%" stop-color="${stroke}" stop-opacity="0"/>
          </linearGradient>
        </defs>
        ${gridHtml}
        <path d="${areaD}" fill="url(#${gid})"/>
        <path d="${lineD}" fill="none" stroke="${stroke}" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"/>
        <circle cx="${last[0].toFixed(1)}" cy="${last[1].toFixed(1)}" r="6" fill="${stroke}" fill-opacity="0.24"/>
        <circle cx="${last[0].toFixed(1)}" cy="${last[1].toFixed(1)}" r="3.2" fill="${isLight ? '#fffdf8' : '#f7f0e2'}" stroke="${stroke}" stroke-width="2.2"/>
        <text x="${W - 2}" y="${padT + 4}" text-anchor="end" fill="${txtCol}" font-size="10.5" font-weight="900">${fmt(mx)}</text>
        <text x="${W - 2}" y="${padT + plotH + 2}" text-anchor="end" fill="${txtCol}" font-size="10.5" font-weight="800">${fmt(mn)}</text>
      `;
    }
  };

  window.addEventListener("message", e => { if (e.data && e.data.lunquSettings) applySettingsLocal(e.data.lunquSettings); });
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", function () { mountQuickBar(); syncFromServer(); });
  } else {
    mountQuickBar();
    syncFromServer();
  }
})();
