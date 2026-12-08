<div align="center">
  <h1>Mine Inspection Rover · Raspberry Pi 5 车载桌面与前后端系统</h1>
  <p><strong>轮曲巡检机器人 · 树莓派 5 原生车载桌面引擎、零框架 Web 前端套件与多端口 Python 微服务后端</strong><br>
  GTK3+Cairo 透明 HUD 与悬浮 Dock · 7 套暖羊皮纸/深色双主题 Web 应用 · :8016 跨端口全局设置中心 · 12+ 独立 Python/Docker 后端 API</p>
  <p>
    <a href="https://robot.qinxuan.xyz/"><img alt="Web Demo · robot.qinxuan.xyz" src="https://img.shields.io/badge/Live%20Site-robot.qinxuan.xyz-C85D3B?style=flat-square&labelColor=1E1D1B"></a>
    <a href="https://github.com/zwy329956-bit/xunjianending"><img alt="Full Rover Repo · xunjianending" src="https://img.shields.io/badge/Companion%20Repo-xunjianending-2E6844?style=flat-square&labelColor=1E1D1B"></a>
    <img alt="Platform · Raspberry Pi 5" src="https://img.shields.io/badge/Platform-Raspberry%20Pi%205%20(Debian%2013)-D97757?style=flat-square&labelColor=1E1D1B">
    <img alt="Desktop · GTK3 + Cairo" src="https://img.shields.io/badge/Desktop-GTK3%20%2B%20Cairo%20HUD%20%2F%20Dock-4A7C59?style=flat-square&labelColor=1E1D1B">
    <br>
    <img alt="Frontend · Vanilla HTML/CSS/JS" src="https://img.shields.io/badge/Frontend-Zero--Framework%207%20Apps-C96442?style=flat-square&labelColor=1E1D1B">
    <img alt="Theme · 4 Themes Sync" src="https://img.shields.io/badge/Theme-4%20Themes%20Cross--Port%20Sync-B87D2B?style=flat-square&labelColor=1E1D1B">
    <img alt="Backend · Python 3 Microservices" src="https://img.shields.io/badge/Backend-12%2B%20Python%20Services-4B647D?style=flat-square&labelColor=1E1D1B">
    <img alt="Codebase · 88 Files / 11.7k+ LOC" src="https://img.shields.io/badge/Core-88%20Files%20%2F%2011.7k%2B%20LOC-3D3C38?style=flat-square&labelColor=1E1D1B">
  </p>
  <p>
    <a href="#01--实机桌面与全套前端-ui-现截展示">实机 UI 图集</a> ·
    <a href="#02--前后端分离架构与跨端口通信拓扑">前后端架构</a> ·
    <a href="#03--前端工程设计暖羊皮纸视觉跨端口插件与平滑波形">前端工程</a> ·
    <a href="#04--原生桌面引擎gtk3--cairo-实时-hud-与悬浮-dock">桌面引擎</a> ·
    <a href="#05--后端微服务集群与-api-契约手册">后端 API</a> ·
    <a href="#06--显示音频与-systemd-生产运维基线">部署与运维</a> ·
    <a href="#07--仓库目录与前后端工程踩坑复盘">目录与复盘</a>
  </p>
</div>

---

本仓库是「轮曲」煤矿井巷巡检机器人的 **Raspberry Pi 5 专属软件仓**，聚焦**车载桌面 OS 交互层、零框架多应用 Web 前端、跨端口主题与系统设置总线，以及 12+ 独立 Python/Docker 后端微服务**（不重复收录整车 STM32 固件、硬件 BOM 与线下测评表，整车全栈资料见 [`zwy329956-bit/xunjianending`](https://github.com/zwy329956-bit/xunjianending)）。

> **实机验收口径**：本页展示的所有桌面与 7 套应用 UI 截图均为 **2026-12-09 在树莓派 5（`192.168.1.111`、`HDMI-A-2` 原生 `1024×600@60`、`throttled=0x0`）上实时现截**；前端跨端口主题切换、系统亮度/PipeWire 音量控制、双摄 30 fps 推流、10 Hz 传感器平滑波形、SQLite 缺陷图墙、实时 Cartographer 地图与五步标定面板均已在实机全链路跑通。

<p align="center">
  <a href="docs/img/pi5-desktop-hud.png"><img src="docs/img/pi5-desktop-hud.png" width="820" alt="树莓派 5 实机现截桌面：巡巡专属壁纸、GTK3+Cairo 透明实时 HUD 仪表盘与底部 macOS 风格悬浮 Dock"></a><br>
  <sub><b>树莓派 5 实机桌面现截（1024×600 原生输出）</b> · 「巡巡」壁纸 + 左侧 GTK3/Cairo 透明实时 HUD（CPU/内存/31 FPS 圆环、4 路实时传感器、6 服务全绿心跳）+ 底部 XShape 圆角悬浮 Dock</sub>
</p>

### 工程体量一览

<p align="center">
  <a href="docs/architecture/kpi-banner.svg"><img src="docs/architecture/kpi-banner.svg" width="100%" alt="树莓派 5 车载桌面与前后端系统工程体量总览"></a>
</p>

| 模块分类 | 仓库路径 | 文件数 | 代码行数 | 核心交付内容 |
| :--- | :--- | ---: | ---: | :--- |
| **原生桌面与 Web 前端套件** | [`desktop/`](desktop/) | 20 | 3,090 | GTK3+Cairo 透明 HUD (`lunqu-hud.py`)、macOS 悬浮 Dock (`lunqu-dock.py`)、`:8016` 设置中心后端、`:8015` 7 套零框架 Web 应用与跨端口主题插件 |
| **边缘后端微服务集群** | [`services/`](services/) | 16 | 5,277 | Python 3 标准库 `ThreadingHTTPServer`：`:8001` IMX219 变焦流、`:8002` STM32 串口 API、`:8003` 双摄取证/SQLite/A4 PDF、`:8008` 离线裂缝、`:8009` Vosk 语音、`:8010` 六步巡检 |
| **建图代理与标定工具链** | [`slam_nav/`](slam_nav/) | 29 | 3,003 | Docker ROS 2 Jazzy + `rosbridge (:9090)`、去重 `wheel_odom.py`、`:8005` 五步标定 Web 面板、`:8013` FFmpeg USB 30fps 直通、`:8014` 自检看门狗 |
| **树莓派 5 生产运维基线** | [`system/`](system/) | 23 | 388 | 19 套 `systemd` 单元、`99-ldlidar.rules` 串口锁定、`hdmi-audio-fix.sh` 音频自愈、`/boot/firmware/{config.txt,cmdline.txt}` 实机配置 |

---

## 01 · 实机桌面与全套前端 UI 现截展示

全部界面均按 **7 寸 `1024×600` 实体 LCD 屏** 定制排版：Chromium 应用窗口锁定 `980×455` 位于顶部状态栏与底部悬浮 Dock 之间，不遮挡 Dock 且零横向滚动；默认采用 **Claude 暖羊皮纸 `#f4ede1` + WCAG AAA 浓墨 `#11100e` + `2.2px` 加粗框线**，并支持底部一键切换深色柔焦主题。

### 跨端口实时深浅主题切换对比（`sensors.html`）

<table align="center">
  <tr>
    <td align="center" width="50%">
      <a href="docs/img/ui-sensors.png"><img src="docs/img/ui-sensors.png" width="100%" alt="传感器实时遥测页 - Claude 暖羊皮纸默认浅色主题现截"></a><br>
      <sub><b>默认主题 · Claude 暖羊皮纸（<code>parchment</code>）</b> · 14.1 Hz 实时遥测 + Catmull-Rom 贝塞尔平滑波形</sub>
    </td>
    <td align="center" width="50%">
      <a href="docs/img/ui-sensors-dark.png"><img src="docs/img/ui-sensors-dark.png" width="100%" alt="传感器实时遥测页 - 巡巡深海柔焦深色主题现截"></a><br>
      <sub><b>一键切换 · 巡巡深海柔焦（<code>frost</code>）</b> · 同源壁纸高斯毛玻璃 + 高对比暗金描边与发光曲线端点</sub>
    </td>
  </tr>
</table>

### 六大核心业务应用与系统设置中心（实机现截）

<table align="center">
  <tr>
    <td align="center" width="50%">
      <a href="docs/img/ui-patrol.png"><img src="docs/img/ui-patrol.png" width="100%" alt="六步巡检手动流程页现截"></a><br>
      <sub><b>01 · 开始巡检（<code>:8010</code>）</b> · 六步大按钮引导、状态提示、3 s 防连点锁与底部急停条</sub>
    </td>
    <td align="center" width="50%">
      <a href="docs/img/ui-cams.png"><img src="docs/img/ui-cams.png" width="100%" alt="双摄实时监控页现截"></a><br>
      <sub><b>02 · 双摄监控（<code>:8015/cams.html</code>）</b> · 侧视 USB 30fps + 顶板 IMX219 1×–4× 变焦与一键拍照取证</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <a href="docs/img/ui-defects.png"><img src="docs/img/ui-defects.png" width="100%" alt="巷道裂缝检测报告与缺陷图墙现截"></a><br>
      <sub><b>03 · 裂缝报告（<code>:8015/defects.html</code>）</b> · KPI 四联卡 + 内嵌 <code>:8003</code> SQLite 缺陷图墙与 A4 PDF 导出</sub>
    </td>
    <td align="center" width="50%">
      <a href="docs/img/ui-map.png"><img src="docs/img/ui-map.png" width="100%" alt="激光雷达实时建图页现截"></a><br>
      <sub><b>04 · 激光建图（<code>:8015/map2.html</code>）</b> · <code>464×421@0.02m</code> 实时栅格与 144 点云 Canvas 2D 渲染</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <a href="docs/img/ui-calib.png"><img src="docs/img/ui-calib.png" width="100%" alt="五步图形化里程计标定面板现截"></a><br>
      <sub><b>05 · 里程标定（<code>:8005</code>）</b> · 实时 7.5–10 Hz 去重轮速、链路自检、轮距反推与直行自动标定</sub>
    </td>
    <td align="center" width="50%">
      <a href="docs/img/ui-settings.png"><img src="docs/img/ui-settings.png" width="100%" alt="系统与界面设置中心现截"></a><br>
      <sub><b>06 · 系统设置（<code>:8015/settings.html</code> + <code>:8016</code>）</b> · HDMI-2 亮度、PipeWire 音量/试听、4 主题与 HUD 显隐</sub>
    </td>
  </tr>
</table>

---

## 02 · 前后端分离架构与跨端口通信拓扑

<p align="center">
  <a href="docs/architecture/rpi5-architecture.svg"><img src="docs/architecture/rpi5-architecture.svg" width="100%" alt="Raspberry Pi 5 车载桌面与前后端分离架构拓扑"></a><br>
  <sub>三层解耦：原生 GTK3/Cairo 桌面与零框架静态前端（<code>:8015</code>）↔ 统一主题总线（<code>:8016</code>）与 12+ 独立后端 API ↔ Debian 13 系统与外设适配层</sub>
</p>

### 架构设计原则
1. **零重型前端框架**：树莓派 5 只有 4 GB 内存且需同时运行 Docker Cartographer 与双摄流，前端全部采用**原生 HTML5 + CSS Variables + Vanilla ES6 + SVG/Canvas 2D**，无 React/Vue 构建链，页面冷加载 < 150 ms、常驻内存占用极低。
2. **静态托管与动态 API 严格解耦**：[`lunqu-www.service`](system/systemd/lunqu-www.service)（`:8015`）专职提供静态页面与共享主题资产，各业务数据分别从 `:8001`/`:8002`/`:8003`/`:8005`/`:8010`/`:8013`/`:8016`/`:9090` 跨域拉取，任一后端重启不影响界面外壳。
3. **跨端口配置单一信源**：7 个应用分布在 `:8003`、`:8005`、`:8010`、`:8015` 等不同端口（不同浏览器 Origin，`localStorage` 彼此隔离），因此引入独立的 [`lunqu-settings.py`](desktop/bin/lunqu-settings.py)（`:8016`）作为全局配置中心，配合 `lunqu-claude-plugin.js` 实现一次切换、全端口即时生效。

---

## 03 · 前端工程设计：暖羊皮纸视觉、跨端口插件与平滑波形

### 1. 跨端口主题插件机制（[`desktop/www/lunqu-claude-plugin.js`](desktop/www/lunqu-claude-plugin.js)）
所有前端页面（含 `:8010`、`:8005`、`:8003` 内联模板）均通过一行 `<script>` 挂载统一插件，解决三类车载前端痛点：
- **首屏防白屏/防闪烁**：脚本在 `<head>` 阶段同步读取 `localStorage.lunqu_ui_cache` 立即写入 `data-bg` 与 `data-border`，随后异步 `GET http://127.0.0.1:8016/api/state` 校对远端最新设置。
- **4 套主题全局同步**：支持 `parchment`（Claude 暖羊皮纸）、`frost`（巡巡深海柔焦）、`topo`（暖炭暗金等高线）、`bedrock`（井巷暗岩）四档切换；点击页面底部自动挂载的快捷胶囊（`☀ 羊皮纸 · 转换深色` / `⚙ 设置`），即通过 `POST :8016/api/set` 持久化至 `~/.config/lunqu-settings.json` 并广播给同页内嵌的 `iframe`（`postMessage`）。
- **实体 LCD 屏高对比可读性优化**：针对 7 寸低成本 IPS 屏暗部易吃黑、小字发糊的特性，在 [`claude-theme.css`](desktop/www/claude-theme.css) 与 [`guizang-midnight.css`](desktop/www/guizang-midnight.css) 中将正文对比度拉升至 **WCAG AAA**（暖羊皮纸 `#f4ede1` 底 + `#fcfaf4` 卡面 + `#11100e` 浓墨正文 + `Georgia / Noto Serif CJK SC` 600–900 字重），默认启用 **`2.2px` 实体屏加粗框线**，并彻底清除浅色模式下会导致文字发糊的遗留深色 `text-shadow`。

### 2. 实时 Catmull-Rom 贝塞尔波形与无闪烁双摄流
- **平滑渐变波形（[`desktop/www/sensors.html`](desktop/www/sensors.html)）**：内置 `catmullRomPath(pts)` 将 10 Hz 离散传感采样点拟合为三次贝塞尔曲线，叠加 SVG 垂直渐变填充、发光末端圆点与动态 Min/Max 极值刻度，替代生硬折线。
- **MJPEG 零闪烁拉流（[`desktop/www/cams.html`](desktop/www/cams.html)）**：浏览器 `<img>` 加载 MJPEG 长连接时仅在首帧触发 `onload`；页面彻底废除定时重置 `src` 的旧写法，改为**仅在 `onerror` 时指数退避重连**，配合后端 `:8013` FFmpeg 直通实现稳定 30 fps 零闪烁显示。

---

## 04 · 原生桌面引擎：GTK3 + Cairo 实时 HUD 与悬浮 Dock

脱离传统单一 Chromium Kiosk 全屏黑盒，树莓派 5 桌面通过原生 **GTK3 + Cairo** 打造完整的轻量级 Car-PC 桌面体验（开机由 [`desktop/autostart/`](desktop/autostart/) 自动拉起）：

| 组件 | 源码路径 | 核心实现细节 |
| :--- | :--- | :--- |
| **透明实时 HUD** | [`desktop/bin/lunqu-hud.py`](desktop/bin/lunqu-hud.py) | 无边框置底透明窗口（`396×366`，位于桌面左侧），Cairo 自绘 CPU 负载/温度、内存占用、视觉帧率三枚动态进度圆环；后台线程异步轮询 `:8002/data`、`:8001/stats.json` 与 6 项核心服务端口心跳，并读取 `vcgencmd get_throttled` 实时展示供电健康状态；受 `:8016` `hudVisible` 开关实时控制显隐 |
| **macOS 悬浮 Dock** | [`desktop/bin/lunqu-dock.py`](desktop/bin/lunqu-dock.py) | 底部居中置顶窗口（`Gdk.WindowTypeHint.DOCK`），使用 RGBA Visual + Cairo 像素级圆角毛玻璃胶囊绘制；支持鼠标悬停弹性放大与中文浮窗提示，一键唤起 6 大业务应用 + 系统设置 + 终端/文件管理器 |
| **独立应用启动器** | [`desktop/bin/lunqu-app.sh`](desktop/bin/lunqu-app.sh) | 以 `chromium --app="$URL" --window-size=980,455 --window-position=22,36 --password-store=basic` 隔离独立用户目录启动，精准避让顶部系统栏（36 px）与底部悬浮 Dock（106 px），杜绝 Keyring 弹窗 |
| **原生分辨率锁** | [`desktop/bin/hdmi-native.sh`](desktop/bin/hdmi-native.sh) | 登录 X11 会话即锁定 `HDMI-2` 原生 `1024×600@60` 并关闭幽灵输出，配合 `cmdline.txt` 根治重启后 1024×768 比例拉伸 |

---

## 05 · 后端微服务集群与 API 契约手册

所有后端均基于 Python 3 标准库 `ThreadingHTTPServer` 编写，统一返回 JSON + CORS 响应头，支持桌面前端、手机浏览器与本机脚本并发访问：

| 端口 | 服务脚本 / `systemd` 单元 | 核心 API 端点 | 职责与容错机制 |
| ---: | :--- | :--- | :--- |
| **`:8016`** | [`desktop/bin/lunqu-settings.py`](desktop/bin/lunqu-settings.py)<br>`lunqu-settings.service` | `GET /api/state`<br>`POST /api/set`<br>`POST /api/test-audio` | 全局系统设置中心：调用 `xrandr --output HDMI-2 --brightness` 实时调亮度（40%–115%）、`wpctl` 调 PipeWire 音量（0%–150%）/静音/试听、持久化 4 主题/字号/粗框线/HUD 显隐 |
| **`:8015`** | `python3 -m http.server`<br>`lunqu-www.service` | `/sensors.html` `/cams.html`<br>`/defects.html` `/map2.html`<br>`/settings.html` `/teleop.html` | 静态前端资产与跨端口主题插件（`lunqu-claude-plugin.js` / CSS）分发 |
| **`:8002`** | [`services/sensor_reader.py`](services/sensor_reader.py)<br>`sensor-reader.service` | `GET /data` · `GET /history`<br>`GET /cmd?l=&r=`<br>`GET /tune?kp=&ki=&ff=&trim=` | STM32 `/dev/ttyAMA0`（115200）异步读桥：HTTP/1.1 Keep-Alive 10 Hz 遥测输出、30 min 滚动历史抽稀、速度限幅 `±4300` 下发 |
| **`:8001`** | [`services/cam_stream.py`](services/cam_stream.py)<br>`cam-stream.service` | `GET /stream.mjpg`<br>`GET /zoom?z=1..8`<br>`GET /snap_full` · `/stats.json` | IMX219 CSI 顶板相机 Picamera2 多播 MJPEG、传感器级 `ScalerCrop` 数字变焦、3280×2464 全幅抓拍 + **6 s 无帧自杀拉起看门狗** |
| **`:8013`** | [`slam_nav/nav/mjpeg_relay.py`](slam_nav/nav/mjpeg_relay.py)<br>`mjpeg-relay.service` | `GET /stream.mjpg`<br>`GET /snap.jpg` | USB 侧视相机（`/dev/video0`）FFmpeg 零重编码 30 fps 原样直通 + **4 s 无数据强杀重建看门狗** |
| **`:8003`** | [`services/defect_service.py`](services/defect_service.py)<br>[`services/report_page.py`](services/report_page.py)<br>`defect-service.service` | `POST /capture?cam=top\|side`<br>`GET /gallery` · `GET /report`<br>`GET /report.pdf` · `/speak` | 双摄拍照、TinyU-Net ONNX（95 ms）推理入库 SQLite、缺陷图墙、无头 Chromium 导出 A4 PDF、PipeWire HDMI 语音播报自愈 |
| **`:8008`** | [`services/crack_img/imgcrack.py`](services/crack_img/imgcrack.py)<br>`imgcrack.service` | `POST /api/detect`<br>`GET /` | 离线图像 12 方向白线顶帽裂缝检测与 PCA 长宽量测服务 |
| **`:8010`** | [`services/manual_flow.py`](services/manual_flow.py)<br>`manual-flow.service` | `GET /` · `POST /api/step`<br>`POST /api/estop` · `/api/reset` | 六步巡检流程状态机后端：3 s 防连点冷却锁、联动 `:8003` 双摄抓拍与 HDMI 播报、急停直连 `:8002`、按 `since=` 生成当次报告 |
| **`:8005`** | [`slam_nav/nav/calib_server.py`](slam_nav/nav/calib_server.py)<br>`calib-web.service` | `GET /` · `POST /api/check`<br>`POST /api/drive` · `/api/write` | 五步图形化里程标定后端：按 `/data` 时间戳 `ts` 去重积分、写入 `odom_env.sh` 与 `config.json` |
| **`:8009`** | [`services/voice_service.py`](services/voice_service.py)<br>`voice-service.service` | `GET /events`（长轮询）<br>`GET /status` | Vosk 中文离线 5 指令识别（98.9% 命中）+ `pw-dump -m` 播报回声抑制与急停直连 |
| **`:8000` / `:9090`** | [`slam_nav/scripts/stack_inner.sh`](slam_nav/scripts/stack_inner.sh)<br>`lidar-stack.service` | `ws://IP:9090`（rosbridge）<br>`GET :8000/` | Docker `lidar:2d`（ROS 2 Jazzy + Cartographer）地图与点云 WebSocket 推送，内置栅格节点自动重启环 |

---

## 06 · 显示、音频与 Systemd 生产运维基线

### 1. 底层配置文件清单（[`system/`](system/)）
- [`system/boot_firmware/cmdline.txt`](system/boot_firmware/cmdline.txt)：注入 `drm.edid_firmware=HDMI-A-2:edid/panel.bin video=HDMI-A-2:1024x600@60 consoleblank=0`，锁定 7 寸屏原生分辨率与 HDMI Audio Data Block。
- [`system/boot_firmware/config.txt`](system/boot_firmware/config.txt)：Pi 5 段启用 `dtoverlay=imx219,cam0`（无 EEPROM 相机）与 `dtoverlay=uart0-pi5`（导出 `/dev/ttyAMA0`）。
- [`system/udev/99-ldlidar.rules`](system/udev/99-ldlidar.rules)：按 CH9102 序列号固定 `/dev/ldlidar`，防设备号漂移。
- [`system/usr_local_bin/hdmi-audio-fix.sh`](system/usr_local_bin/hdmi-audio-fix.sh)：重探 HDMI DDC 并重启 `wireplumber` 恢复音频 Sink。

### 2. 一键部署与健康巡检

> **仓库外大文件与固件前置说明**：为保持 Git 仓库轻量，本仓未提交大模型权重与二进制固件。首次从零部署时需额外准备：① TinyU-Net 裂缝分割权重 `~/unet.onnx`（1.95 MB）；② Vosk 中文语音模型与播报音频 `~/voice/`；③ 7 寸屏定制 EDID 文件 `/lib/firmware/edid/panel.bin`（供 `cmdline.txt` 注入）；④ 桌面壁纸与 Dock 图标资产（`~/www/assets/`、`~/.local/share/icons/lunqu/`）。

```bash
# 1) 安装底层系统规则与音频自愈脚本
sudo cp system/udev/99-ldlidar.rules /etc/udev/rules.d/ && sudo udevadm control --reload-rules
sudo cp system/usr_local_bin/hdmi-audio-fix.sh /usr/local/bin/ && sudo chmod +x /usr/local/bin/hdmi-audio-fix.sh

# 2) 部署桌面引擎、前端套件与开机自启
mkdir -p ~/bin ~/www ~/.config/autostart
cp -r desktop/bin/* ~/bin/ && chmod +x ~/bin/*.sh ~/bin/*.py
cp -r desktop/www/* ~/www/
cp desktop/autostart/*.desktop ~/.config/autostart/

# 3) 部署后端微服务与 SLAM/导航脚本（与 systemd ExecStart 路径一一对应）
mkdir -p ~/crack_img ~/crack ~/nav/web ~/ros2_ws ~/carto ~/docker_local
cp services/*.py ~/
cp -r services/crack_img/* ~/crack_img/
cp -r services/crack_live/* ~/crack/
cp -r slam_nav/nav/* ~/nav/
cp -r slam_nav/ros2_ws/* ~/ros2_ws/
cp -r slam_nav/carto/* ~/carto/
cp -r slam_nav/docker/* ~/docker_local/
cp slam_nav/scripts/*.sh ~/ && chmod +x ~/*.sh ~/ros2_ws/*.sh

# 4) （可选）构建 Docker ROS 2 Jazzy + Cartographer 镜像
cd ~/docker_local && bash build.sh && bash build2.sh && cd -

# 5) 注册并启动全部核心 systemd 微服务（defect_service 默认 COUNTS_PER_M=8860，与 odom_env.sh 一致）
sudo cp system/systemd/*.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now \
  lunqu-www lunqu-settings sensor-reader cam-stream mjpeg-relay \
  defect-service imgcrack manual-flow calib-web voice-service lidar-stack hdmi-audio-fix

# 6) 实机一键状态核验
systemctl is-active lunqu-www lunqu-settings sensor-reader cam-stream mjpeg-relay defect-service manual-flow lidar-stack
curl -s http://127.0.0.1:8016/api/state
curl -s http://127.0.0.1:8003/health   # 核对 counts_per_m=8860.0
vcgencmd get_throttled                 # 预期输出 throttled=0x0
```

---

## 07 · 仓库目录与前后端工程踩坑复盘

### 仓库目录结构

```text
Mine-Inspection-Rover-Raspberry-Pi-5/
├── desktop/                           # 原生车载桌面引擎与零框架 Web 前端 (20 文件, 3,090 行)
│   ├── bin/                           # lunqu-hud.py / lunqu-dock.py / lunqu-settings.py / lunqu-app.sh / hdmi-native.sh
│   ├── www/                           # sensors / cams / defects / map2 / settings / teleop + claude-theme.css + lunqu-claude-plugin.js
│   └── autostart/                     # hdmi-native / lunqu-hud / lunqu-dock / noblank 开机自启
├── services/                          # Python 后端微服务集群 (16 文件, 5,277 行)
│   ├── sensor_reader.py               # :8002 STM32 串口遥测/控制 API
│   ├── cam_stream.py                  # :8001 IMX219 CSI 变焦 MJPEG 后端
│   ├── defect_service.py              # :8003 双摄取证、SQLite、图墙与 PipeWire 播报
│   ├── report_page.py                 # :8003 单趟报告与无头 Chromium A4 PDF
│   ├── manual_flow.py                 # :8010 六步巡检状态机与急停页
│   ├── voice_service.py               # :8009 Vosk 中文离线识别与回声抑制
│   ├── screen_ctl.py                  # :8011 Kiosk 宿主页与截图服务
│   ├── crack_detect.py                # TinyU-Net ONNX 推理模块
│   ├── crack_img/                     # :8008 离线图片 12 向顶帽裂缝检测
│   └── crack_live/                    # :8007/:8012 实时黑帽裂缝检测与结构守卫
├── slam_nav/                          # Docker ROS 2 地图代理、标定与 USB 推流 (29 文件, 3,003 行)
│   ├── docker/                        # Dockerfile.lidar / Dockerfile.carto / 构建脚本
│   ├── carto/ld14p_2d.lua             # Cartographer 2D 参数
│   ├── ros2_ws/                       # wheel_odom.py / odom_env.sh / localize.sh / drive_to.py
│   ├── nav/                           # calib_server.py (:8005) / mjpeg_relay.py (:8013) / selfcheck.py (:8014)
│   └── scripts/                       # stack_inner.sh / save_map.sh / carto_watch.sh / kiosk.sh
├── system/                            # 树莓派 5 生产系统配置 (23 文件, 388 行)
│   ├── systemd/                       # 19 套业务 systemd 服务单元
│   ├── udev/99-ldlidar.rules          # LD14P 序列号锁定
│   ├── usr_local_bin/hdmi-audio-fix.sh# HDMI 音频 Sink 自愈脚本
│   └── boot_firmware/                 # config.txt / cmdline.txt
└── docs/
    ├── architecture/                  # kpi-banner.svg / rpi5-architecture.svg
    └── img/                           # 9 张树莓派 5 实机现截桌面与全套前端 UI 图
```

### 前后端与桌面实战踩坑复盘

| 实战问题 | 根因定位 | 最终解决方案 |
| :--- | :--- | :--- |
| **HDMI 7 寸屏开机黑屏、抖屏或被拉成 1024×768** | 物理屏插在 `HDMI-A-2`，旧版 `cmdline.txt` 却绑了空的 `HDMI-A-1`，且旧脚本误执行 `HDMI-2 --off` | 切换 `cmdline.txt` 为 `HDMI-A-2:1024x600@60`，并用 `hdmi-native.sh` 锁原生分辨率，停用旧全屏 Kiosk |
| **多端口应用切换主题无法互通** | 7 个应用分别托管在 `:8015`、`:8010`、`:8005`、`:8003`，浏览器按端口隔离 `localStorage` | 独立部署 `:8016` `lunqu-settings.py` 作为单一配置后端，前端通过 `lunqu-claude-plugin.js` 启动拉取 + `postMessage` 联动 `iframe` |
| **浅色暖羊皮纸主题下部分页面文字发糊发灰** | 旧深色样式残留 `text-shadow: 0 1px 2px #000` 与浅灰字色，在浅色底上产生重影与低对比度 | 全面清除浅色态 `text-shadow`，正文字色统一 `#11100e`（WCAG AAA），小字号字重分级提至 600–700 |
| **MJPEG 视频画面周期性闪白重连** | 浏览器 `<img>` 仅在 MJPEG 首帧触发 `onload`，定时检查超时并重设 `src` 反而主动断流 | `cams.html` 改为仅在 `onerror` 时重连；USB 侧摄改由 `:8013` FFmpeg 零重编码直通 + 4 s 卡死强杀重拉 |
| **`systemd` 服务开机偶发不启 / 播报静默无声** | ① `hdmi-audio-fix.service` 与 `graphical.target` 构成依赖排序环被静默删除；② 服务缺 `XDG_RUNTIME_DIR=/run/user/1000` 致 `pw-play` 失败 | 修复为 `After=multi-user.target` 消除排序环；所有音频/GUI 相关 unit 显式注入 `XDG_RUNTIME_DIR` 与 `PULSE_SERVER` |

---

## 项目生态联动与在线展示网站

<table>
  <tr>
    <td width="72%" valign="middle">
      <p><strong>🔗 双仓库分工与协同</strong></p>
      <ul>
        <li><strong>本仓 · 树莓派 5 桌面与前后端仓（<code>Mine-Inspection-Rover-Raspberry-Pi-5</code>）</strong>：聚焦车载 1024×600 原生桌面（GTK3+Cairo HUD / 悬浮 Dock）、7 套零框架双主题 Web 应用、<code>:8016</code> 跨端口设置总线及 12+ 独立后端 API。</li>
        <li><strong>整车全栈主仓 · <a href="https://github.com/zwy329956-bit/xunjianending"><code>zwy329956-bit/xunjianending</code></a></strong>：收录 STM32F103 实时电控固件、完整硬件 BOM 与引脚映射、K210 边缘视觉实验、6 大类 84 项测评证据及项目海报文档。</li>
      </ul>
      <p><strong>🌐 项目在线展示网站</strong>：<a href="https://robot.qinxuan.xyz/"><strong>https://robot.qinxuan.xyz/</strong></a><br>
      <sub>支持手机扫码或 NFC 触碰直接访问，在线浏览整机三维模型、系统架构与巡检演示。</sub></p>
    </td>
    <td width="28%" align="center" valign="middle">
      <a href="https://robot.qinxuan.xyz/"><img src="docs/img/qr-robot-qinxuan.png" width="168" alt="扫码访问项目在线展示网站 https://robot.qinxuan.xyz/"></a><br>
      <sub><b>扫码直达在线网站</b><br><code>robot.qinxuan.xyz</code></sub>
    </td>
  </tr>
</table>
