<div align="center">
  <h1>Mine Inspection Rover · Raspberry Pi 5 边缘计算平台</h1>
  <p><strong>轮曲井巷巡检机器人 · 树莓派 5 全栈边缘软件、Docker ROS 2 SLAM 与车载桌面系统</strong><br>
  12+ 独立边缘微服务（:8000–:8016） · Docker ROS 2 Jazzy + Cartographer 2D · IMX219/USB 双摄与裂缝取证 · 「巡巡」1024×600 车载桌面与四主题同步 · Vosk 离线语音与回声抑制</p>
  <p>
    <img alt="Edge · Raspberry Pi 5" src="https://img.shields.io/badge/Edge-Raspberry%20Pi%205%20(4GB)-D97757?style=flat-square&labelColor=1E1D1B">
    <img alt="OS · Debian 13 trixie" src="https://img.shields.io/badge/OS-Debian%2013%20aarch64-5E5D59?style=flat-square&labelColor=1E1D1B">
    <img alt="SLAM · ROS 2 Jazzy + Cartographer" src="https://img.shields.io/badge/SLAM-ROS%202%20Jazzy%20%2B%20Cartographer-4B647D?style=flat-square&labelColor=1E1D1B">
    <img alt="Vision · Picamera2 + OpenCV + ONNX" src="https://img.shields.io/badge/Vision-Picamera2%20%2B%20ONNX-C96442?style=flat-square&labelColor=1E1D1B">
    <br>
    <img alt="Voice · Vosk + PipeWire" src="https://img.shields.io/badge/Voice-Vosk%20%2B%20PipeWire-4A7C59?style=flat-square&labelColor=1E1D1B">
    <img alt="Desktop · 1024×600 HUD + Dock" src="https://img.shields.io/badge/Desktop-1024%C3%97600%20HUD%20%2B%20Dock-B87D2B?style=flat-square&labelColor=1E1D1B">
    <img alt="Ops · 20 Systemd Units" src="https://img.shields.io/badge/Ops-20%20Systemd%20Units-7A776E?style=flat-square&labelColor=1E1D1B">
    <img alt="Codebase · 88 Files / 11.7k+ LOC" src="https://img.shields.io/badge/Core-88%20Files%20%2F%2011.7k%2B%20LOC-3D3C38?style=flat-square&labelColor=1E1D1B">
  </p>
  <p>
    <a href="#01--系统架构与微服务拓扑">系统架构</a> ·
    <a href="#02--边缘微服务矩阵与全栈通信协议手册">服务与协议</a> ·
    <a href="#03--核心子系统深度工程实现">核心实现</a> ·
    <a href="#04--树莓派-5-硬件接口内核-overlay-与外设基线">硬件与内核</a> ·
    <a href="#05--实测性能指标与车载实拍展示">实测与界面</a> ·
    <a href="#06--项目完成度与验证矩阵">完成度</a> ·
    <a href="#07--快速部署systemd-运维手册与仓库全景目录">部署与目录</a> ·
    <a href="#08--工程踩坑复盘与关键架构决策adr">复盘与 ADR</a>
  </p>
</div>

---

本仓库为 **「轮曲（Lunqu）」模拟煤矿井巷巡检机器人** 的 **Raspberry Pi 5 边缘计算端独立核心代码仓**，完整归档了树莓派 5（Debian 13 trixie aarch64，4 GB RAM）上的**边缘微服务集群、Docker 容器化 ROS 2 Jazzy 二维激光 SLAM 与里程计标定工具链、IMX219 CSI + USB 双摄视觉裂缝检测与 SQLite/PDF 取证服务、Vosk 离线中文语音交互、「巡巡」1024×600 车载桌面套件（HUD / 悬浮 Dock / 四套主题系统设置中心）**，以及生产环境 `systemd` / `udev` / `/boot/firmware` 底层配置。

> **演示与验证口径**：现场演示链路采用 **人工遥控 + 到点双摄抓拍与裂缝评估 + 车载 HDMI PipeWire 语音播报 + SQLite 归档与无头 Chromium A4 PDF 自动报告**；车载 1024×600 原生桌面（`HDMI-A-2`、`throttled=0x0`）、实时 HUD、悬浮 Dock 与四套主题设置中心均已完成实机截屏验收；Docker ROS 2 二维建图、Cartographer 纯定位与 2.03 m 直线里程闭环（误差 0.8%）作为独立实验模块完成验证，完整自主往返导航仍在分段联调阶段。徽章用于标识涉及技术，验证边界以正文「06 · 项目完成度与验证矩阵」为准。

<p align="center">
  <a href="docs/img/pi5-desktop-live.png"><img src="docs/img/pi5-desktop-live.png" width="760" alt="树莓派 5 1024×600 实机车载桌面截屏：Claude 暖羊皮纸主题六步巡检引导页与底部 macOS 悬浮 Dock"></a><br>
  <sub><b>Raspberry Pi 5 实机桌面截屏（1024×600 原生分辨率）</b> · 「巡巡」桌面 + Claude 暖羊皮纸主题六步巡检引导页 + 底部 7 图标悬浮 Dock + 一键深浅切换与系统设置入口</sub>
</p>

### 工程规模量化明细

<p align="center">
  <a href="docs/architecture/kpi-banner.svg"><img src="docs/architecture/kpi-banner.svg" width="100%" alt="树莓派 5 边缘计算平台工程规模总览：88 个核心文件、11,758 行源码与配置、12+ 常驻微服务、Docker ROS 2 Jazzy、双摄取证、1024×600 车载桌面与 98.9% 离线语音识别"></a>
</p>

本仓剔除了大体积权重模型、虚拟环境、运行日志与历史临时文件，精选归档树莓派 5 端可直接复用与部署的 **88 个核心源码与配置文件（11,758 行）** 及配套架构图、实拍与实测图集：

| 工程子系统 | 仓库路径 | 文件数 | 代码 / 配置行数 | 核心技术栈与交付内容 |
| :--- | :--- | ---: | ---: | :--- |
| **核心边缘微服务** | [`services/`](services/) | 16 | 5,277 | Python 3 标准库 + Picamera2 + OpenCV + ONNX Runtime + Vosk：串口桥接、CSI 变焦流、双摄取证入库、A4 PDF 报告、离线/实时裂缝检测、中文离线语音与六步巡检引导 |
| **车载「巡巡」桌面与前端** | [`desktop/`](desktop/) | 20 | 3,090 | GTK/Tk 桌面实时 HUD（4 传感 + 6 服务心跳）、macOS 悬浮 Dock、`:8016` 系统设置中心（亮度/音量/4 主题同步）、`:8015` 暖羊皮纸与深色双主题 Web 应用套件 |
| **SLAM、里程标定与导航** | [`slam_nav/`](slam_nav/) | 29 | 3,003 | Docker `ros:jazzy-ros-base` 构建、Cartographer 2D Lua、去重轮速里程计、五步图形化标定面板（`:8005`）、纯定位与点停闭环脚本、FFmpeg USB 推流与自检看门狗 |
| **生产运维与内核基线** | [`system/`](system/) | 23 | 388 | 19 套业务 `systemd` 单元、`99-ldlidar.rules` 串口锁定、`hdmi-audio-fix.sh` 音频自愈、`/boot/firmware/{config.txt,cmdline.txt}` 实机基线 |

### 核心技术亮点总览

| 零重型框架微服务解耦 | Docker ROS 2 二维 SLAM | 双摄视觉与三路裂缝检测 | 车载桌面、语音与运维自愈 |
| :--- | :--- | :--- | :--- |
| Python 标准库 `ThreadingHTTPServer` | Debian 13 + Docker `lidar:2d` 镜像 | IMX219 3280×2464 全幅 + 1–8× `ScalerCrop` | 1024×600 原生 `HDMI-A-2` 根治黑屏抖屏 |
| 端口 `:8000`–`:8016` 按职拆分为独立进程 | LD14P 6 Hz 扫描 + udev 序列号绑定 | TinyU-Net ONNX 95 ms CPU 推理 + 宽度估计 | 「巡巡」HUD + 7 图标悬浮 Dock 桌面套件 |
| `sensor_reader` Keep-Alive 10 Hz 遥测 | 去重 `wheel_odom.py`（误差 0.8%） | 12 方向顶帽离线检测（`:8008`）+ 4 向黑帽守卫 | 暖羊皮纸 `#f4ede1` 默认 + 4 主题跨端口同步 |
| 6 s CSI 看门狗 + 4 s FFmpeg 强杀重拉 | 栅格节点自动重启环规避 4 GB OOM | SQLite 缺陷库 + 无头 Chromium 一键 A4 PDF | Vosk 98.9% 识别 + `pw-dump -m` 回声抑制 |

---

## 01 · 系统架构与微服务拓扑

### 树莓派 5 边缘软件分层架构

<p align="center">
  <a href="docs/architecture/rpi5-architecture.svg"><img src="docs/architecture/rpi5-architecture.svg" width="100%" alt="Raspberry Pi 5 边缘计算软件架构与微服务拓扑图"></a><br>
  <sub>三层解耦边缘架构：硬件总线与内核驱动层 → 宿主机 Python 微服务集群 + Docker ROS 2 Jazzy（<code>--network host</code>）→ 1024×600 车载桌面与跨端交互层</sub>
</p>

### 六步巡检端到端交互时序

<p align="center">
  <a href="docs/img/diag2-inspection-sequence.png"><img src="docs/img/diag2-inspection-sequence.gif" width="880" alt="六步巡检端到端业务交互时序动态演示"></a><br>
  <sub>六步巡检端到端业务交互时序演示（<a href="docs/img/diag2-inspection-sequence.png">点击查看高清静态版</a>）</sub>
</p>

### ROS 2 TF 坐标系树与建图 / 纯定位模式分工

<p align="center">
  <a href="docs/img/diag3-tf-tree.png"><img src="docs/img/diag3-tf-tree.png" width="840" alt="ROS 2 TF 坐标系树与建图/纯定位模式分工"></a><br>
  <sub>容器内 TF 树：<code>wheel_odom.py</code> 发布 <code>odom → base_link</code>，Cartographer 按模式切换建图或冻结状态纯定位发布 <code>map → odom</code></sub>
</p>

---

## 02 · 边缘微服务矩阵与全栈通信协议手册

### 边缘服务端口与 `systemd` 编排总表

所有常驻服务均通过 [`system/systemd/`](system/systemd/) 托管，单模块崩溃由 `Restart=always` 自动拉起，互不阻塞：

| 端口 | 仓库源码路径 | `systemd` 单元 | 运行态 | 核心职责与关键接口 |
| ---: | :--- | :--- | :---: | :--- |
| `:8000` | [`slam_nav/scripts/stack_inner.sh`](slam_nav/scripts/stack_inner.sh) | `lidar-stack.service` | **active** | Docker `lidar:2d`：LD14P `/scan` + `wheel_odom` + Cartographer + `rosbridge (:9090)` + 地图页 |
| `:8001` | [`services/cam_stream.py`](services/cam_stream.py) | `cam-stream.service` | **active** | IMX219 CSI 顶板相机：`/stream.mjpg`、`/zoom?z=1..8`、`/snap_full`、`/stats.json`、6 s 无帧看门狗 |
| `:8002` | [`services/sensor_reader.py`](services/sensor_reader.py) | `sensor-reader.service` | **active** | STM32 `/dev/ttyAMA0` 桥接：`/data` (10 Hz)、`/cmd?l=&r=` (限幅 ±4300)、`/tune`、`/history` |
| `:8003` | [`services/defect_service.py`](services/defect_service.py) · [`services/report_page.py`](services/report_page.py) | `defect-service.service` | **active** | 双摄拍照取证 `/capture?cam=top\|side`、ONNX 评估、SQLite 图墙 `/gallery`、`/report.pdf`、`/speak` |
| `:8005` | [`slam_nav/nav/calib_server.py`](slam_nav/nav/calib_server.py) | `calib-web.service` | **active** | 五步图形化里程计标定面板：自检 / 原地转圈求轨距 / 直行求 CPM / 写入 `odom_env.sh` |
| `:8008` | [`services/crack_img/imgcrack.py`](services/crack_img/imgcrack.py) | `imgcrack.service` | **active** | 离线图片裂缝检测服务（12 方向白线顶帽 + PCA 长宽量测 + 共线段合并 + 历史标注） |
| `:8009` | [`services/voice_service.py`](services/voice_service.py) | `voice-service.service` | **active** | Vosk 中文离线 5 指令识别：长轮询 `/events`、`pw-dump -m` 播报回声抑制、ack 语音与急停直连 |
| `:8010` | [`services/manual_flow.py`](services/manual_flow.py) | `manual-flow.service` | **active** | 六步巡检大按钮引导页：3 s 防连点冷却、`/api/estop` 急停、按 `since=` 过滤当次报告 |
| `:8013` | [`slam_nav/nav/mjpeg_relay.py`](slam_nav/nav/mjpeg_relay.py) | `mjpeg-relay.service` | **active** | Microdia USB 侧视相机 FFmpeg 30 fps 原样直通 + 4 s 无数据强杀重拉看门狗 |
| `:8015` | [`desktop/www/`](desktop/www/) | `lunqu-www.service` | **active** | 静态 Web 应用套件（`sensors` / `cams` / `defects` / `map2` / `settings` / `teleop`） |
| `:8016` | [`desktop/bin/lunqu-settings.py`](desktop/bin/lunqu-settings.py) | `lunqu-settings.service` | **active** | 系统设置中心 API：`xrandr` HDMI-2 亮度、`wpctl` 音量/静音/试听、4 主题跨端口同步与 HUD 显隐 |
| `:8011` | [`services/screen_ctl.py`](services/screen_ctl.py) | `kiosk-ctl.service` | optional | Kiosk 宿主页 `/host` + iframe 1 s 无白屏切页、远程截图 `/shot.png` |
| `:8007`/`:8012` | [`services/crack_live/live.py`](services/crack_live/live.py) | `crack.service` / `crack-imx.service` | optional | USB / IMX219 实时裂缝检测（4 方向黑帽 + 吊顶长直线结构场景误报守卫） |
| `:8014` | [`slam_nav/nav/selfcheck.py`](slam_nav/nav/selfcheck.py) | `selfcheck.service` | optional | 整机服务健康巡检与自愈守护进程 |

### STM32 ↔ 树莓派 5 串口协议（`/dev/ttyAMA0`, 115200 8N1）

- **上行遥测（10 Hz）**：`#TH=<温度>,LIG=<光照>,MQ2=<烟雾>,MQR=<原始ADC>,DIST=<超声mm>,VL=<左轮counts/s>,VR=<右轮counts/s>`
- **下行控制**：
  - `$C,<vL>,<vR>`：左右轮目标速度（`counts/s`，树莓派侧限幅 `±4300`，底盘 600 ms 失联自动急停清零）
  - `$P,<kpdiv>,<kidiv>,<ffpct>,<trimlim>`：在线修改底层级联 PI 与前馈参数（默认 `4/40/30/300`）

---

## 03 · 核心子系统深度工程实现

### 1. Docker ROS 2 Jazzy + Cartographer 2D SLAM 与里程计标定
- **容器化适配 Debian 13**：Raspberry Pi OS（Debian 13 trixie）官方软件源无 ROS 2 运行时且无法安装 ROS 1 Noetic，项目通过 [`slam_nav/docker/Dockerfile.lidar`](slam_nav/docker/Dockerfile.lidar) 与 [`Dockerfile.carto`](slam_nav/docker/Dockerfile.carto) 自建 `lidar:2d`（基于 `ros:jazzy-ros-base`），以 `--network host` 与宿主机无缝互通。
- **里程计去重与双参数实测标定**：[`slam_nav/ros2_ws/wheel_odom.py`](slam_nav/ros2_ws/wheel_odom.py) 按 `/data` 遥测时间戳 `ts` 严格去重，根治 20 Hz 轮询积分 10 Hz 遥测导致的 **2× 里程双计 Bug**；经 [`calib_server.py`](slam_nav/nav/calib_server.py)（`:8005`）实测标定得到 `counts_per_m = 8860`、`wheel_base = 0.245 m`（履带刮地等效轨距较几何卷尺 0.185 m 偏大 32%），写入 [`odom_env.sh`](slam_nav/ros2_ws/odom_env.sh) 后 2.03 m 直线复核实测 `x = 2.047 m`（误差 **0.8%**）。
- **4 GB 内存防 OOM 自愈**：在 [`stack_inner.sh`](slam_nav/scripts/stack_inner.sh) 中将 `cartographer_occupancy_grid_node` 封装在守护重启环内，配合 [`carto_watch.sh`](slam_nav/scripts/carto_watch.sh) 监测 `/scan_matched_points2` 断流，避免 4 GB 内存峰值触发 OOM 导致建图静默停摆。

### 2. 双摄视频流水线与三路裂缝检测取证
- **IMX219 顶板相机（`:8001`）**：[`services/cam_stream.py`](services/cam_stream.py) 基于 `Picamera2` 实现多客户端 MJPEG 分发、传感器级 `ScalerCrop`（1×–8×）数字变焦、`/snap_full`（3280×2464 全幅抓拍），并内置 **>6 s 无新帧自杀拉起看门狗**（应对 CSI 排线抖动引发的 `pipeline_base.cpp` 静默冻帧）。
- **USB 侧壁相机（`:8013`）**：[`slam_nav/nav/mjpeg_relay.py`](slam_nav/nav/mjpeg_relay.py) 直接调用 `ffmpeg` 零重编码直通 30 fps MJPG 流，并监控管道字节流，**4 s 无数据立即 `SIGKILL` 重建**。
- **三路裂缝检测与取证报告**：
  - **TinyU-Net ONNX（`:8003`）**：[`services/crack_detect.py`](services/crack_detect.py) + [`defect_service.py`](services/defect_service.py) 在 CPU 上约 95 ms 完成分割与像素宽度估计，入库 SQLite 并通过 [`report_page.py`](services/report_page.py) 调用无头 Chromium 导出 A4 PDF 报告。
  - **离线图像精细检测（`:8008`）**：[`services/crack_img/crack_img.py`](services/crack_img/crack_img.py) 针对模拟岩壁自动圈面 → 12 方向白线顶帽 → PCA 量长宽 → 共线段合并。
  - **实时结构场景守卫（`:8007`/`:8012`）**：[`services/crack_live/crack_detect.py`](services/crack_live/crack_detect.py) 采用 4 方向黑帽 + 霍夫长直线计数，自动识别吊顶格栅等结构场景并整帧静默抑制误报。

### 3. 「巡巡」1024×600 车载桌面套件与跨端口主题同步
- **原生桌面与实时监控**：[`desktop/bin/lunqu-hud.py`](desktop/bin/lunqu-hud.py) 常驻桌面展示 4 路环境传感与 6 项核心服务全绿心跳；[`desktop/bin/lunqu-dock.py`](desktop/bin/lunqu-dock.py) 提供底部 7 图标 macOS 风格悬浮 Dock（巡检 / 双摄 / 传感 / 缺陷 / 建图 / 标定 / 设置），通过 [`lunqu-app.sh`](desktop/bin/lunqu-app.sh) 以 Chromium `--app` 模式独立唤起。
- **Claude 暖羊皮纸美学与系统设置中心（`:8016`）**：[`desktop/bin/lunqu-settings.py`](desktop/bin/lunqu-settings.py) 与 [`desktop/www/settings.html`](desktop/www/settings.html) 统一管理 `HDMI-2` 硬件亮度（40%–115%）、PipeWire 音量（0%–150%）/静音/语音试听、桌面 HUD 显隐及 **4 套视觉主题**（默认 Claude 暖羊皮纸 `#f4ede1` + `Georgia`/`Noto Serif CJK SC` + `2.2px` 实体屏高对比粗框线），由 [`lunqu-claude-plugin.js`](desktop/www/lunqu-claude-plugin.js) 自动跨端口同步至所有业务页面。

### 4. Vosk 离线中文语音与 PipeWire 回声抑制
- [`services/voice_service.py`](services/voice_service.py)（`:8009`）基于 Vosk 中文模型离线识别 5 条巡检指令（开始巡检 / 停 / 拍照 / 继续 / 返回），95 条测试语料命中 **94/95（98.9%）**，20 条负样本 **0 误触发**。
- **PipeWire 播报回声抑制**：通过监听 `pw-dump -m` 音频输出流状态，在 HDMI 喇叭播报语音提示或 ack 确认期间自动静音麦克风识别并在播报结束 0.6 s 后恢复，防止机器人“自己听自己说话”触发误指令。

---

## 04 · 树莓派 5 硬件接口、内核 Overlay 与外设基线

本仓库 [`system/`](system/) 完整留存了实机验证通过的底层配置文件，确保新卡复现零踩坑：

| 配置文件 | 关键配置项 | 解决的硬件与驱动问题 |
| :--- | :--- | :--- |
| [`system/boot_firmware/config.txt`](system/boot_firmware/config.txt) | `dtoverlay=imx219,cam0`<br>`dtoverlay=uart0-pi5`<br>`dtoverlay=nospi10` | 无 EEPROM 的 IMX219 必须手动声明 `cam0` 覆盖；Pi 5 需 `uart0-pi5` 才能在 GPIO14/15 导出 `/dev/ttyAMA0`（区别于蓝牙 `ttyAMA10`） |
| [`system/boot_firmware/cmdline.txt`](system/boot_firmware/cmdline.txt) | `drm.edid_firmware=HDMI-A-2:edid/panel.bin`<br>`video=HDMI-A-2:1024x600@60`<br>`consoleblank=0` | 注入定制 EDID 锁死 7 寸屏原生 `1024×600@60` 并暴露 HDMI Audio Data Block，根治开机黑屏、抖屏与 1024×768 比例拉伸 |
| [`system/udev/99-ldlidar.rules`](system/udev/99-ldlidar.rules) | `ATTRS{idVendor}=="1a86"`, `idProduct=="55d4"` → `SYMLINK+="ldlidar"` | 按 USB 串口芯片（CH9102）序列号锁定 `/dev/ldlidar`（`MODE="0666"`），杜绝重插或欠压枚举导致的 `ttyACM0→1→2` 漂移 |
| [`system/usr_local_bin/hdmi-audio-fix.sh`](system/usr_local_bin/hdmi-audio-fix.sh) | DDC 重探 + `wireplumber` 重启 + `wpctl 150%` | 解决 Pi 5 `xrandr` 切分辨率后 PipeWire HDMI 音频 Sink 静默消失的问题；`defect_service.py` 播报前自动调用自愈 |
| **供电红线** | 独立 **5V / 5A (27W)** 官方标准电源 | 实测欠压（`vcgencmd get_throttled != 0x0`）会导致 USB CH9102 反复重枚举与重启；切换独立供电后实测 `throttled=0x0` |

---

## 05 · 实测性能指标与车载实拍展示

### 关键实测指标汇总

| 维度 | 实测指标 | 测试口径与证据来源 |
| :--- | :--- | :--- |
| **轮速里程标定精度** | `2.047 m` vs 卷尺 `2.03 m`（误差 **0.8%**） | `counts_per_m=8860`、`wheel_base=0.245 m`，直行 9 s@2000 实测 |
| **激光雷达扫描频率** | LD14P `/scan` **6.0 Hz**（~667 束/圈） | Docker `lidar:2d` 容器内 `ros2 topic hz /scan` 实测 |
| **二维建图分辨率** | 2–3 cm/px（直段 900 mm 精度 **±8 mm**） | 模拟巷道冻结地图 `tunnel_1131` 实测复核 |
| **顶板/侧壁视频流** | IMX219 1–8× 变焦 + USB **30 fps** 直通 | `:8001` Picamera2 + `:8013` FFmpeg 零重编码直通 |
| **端侧裂缝分割耗时** | TinyU-Net ONNX 约 **95 ms / 帧**（Pi 5 CPU） | `defect_service.py` 单图评估实测 |
| **离线中文语音识别** | **94 / 95（98.9%）**，20 负样本 **0 误触发** | Vosk 5 指令语料集 + PipeWire 回声抑制实测 |
| **车载显示与电源健康** | `1024×600@60` 原生输出，`throttled=0x0` | `HDMI-A-2` 实机验收（2026-12-08） |

### 车载多页 Web 仪表与实测建图画廊

<table align="center">
  <tr>
    <td align="center" width="50%">
      <a href="docs/img/hdmi-sensors.png"><img src="docs/img/hdmi-sensors.png" width="100%" alt="车载传感器遥测与控制界面"></a><br>
      <sub><b>传感器遥测页（:8015/sensors.html）</b> · 温度 / 光照 / MQ-2 / 超声 / 双轮速实时波形</sub>
    </td>
    <td align="center" width="50%">
      <a href="docs/img/hdmi-cameras.png"><img src="docs/img/hdmi-cameras.png" width="100%" alt="顶板与侧壁双摄监控界面"></a><br>
      <sub><b>双摄监控页（:8015/cams.html）</b> · IMX219 顶板 1–8× 变焦 + USB 侧壁 30 fps 实时流</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <a href="docs/img/hdmi-defects.png"><img src="docs/img/hdmi-defects.png" width="100%" alt="缺陷取证图墙与报告界面"></a><br>
      <sub><b>缺陷图墙与报告页（:8003/gallery & /report）</b> · SQLite 归档 + 一键 A4 PDF 导出</sub>
    </td>
    <td align="center" width="50%">
      <a href="docs/img/hdmi-map.png"><img src="docs/img/hdmi-map.png" width="100%" alt="二维激光雷达实时建图界面"></a><br>
      <sub><b>二维激光建图页（:8015/map2.html）</b> · rosbridge WebSocket 实时栅格与位姿轨迹</sub>
    </td>
  </tr>
</table>

<table align="center">
  <tr>
    <td align="center" width="50%">
      <a href="docs/img/tunnel_1131-annotated.webp"><img src="docs/img/tunnel_1131-annotated.webp" width="100%" alt="模拟巷道 2.86m Cartographer 实测建图结果"></a><br>
      <sub><b>模拟巷道 2D 冻结栅格图</b> · 2.86 m 巷道结构轮廓与尺寸复核</sub>
    </td>
    <td align="center" width="50%">
      <a href="docs/img/fig2-slam-vision.png"><img src="docs/img/fig2-slam-vision.png" width="100%" alt="SLAM 建图与视觉检测实测指标图"></a><br>
      <sub><b>SLAM 与视觉实测数据图</b> · 扫描频率、推理耗时与定位精度统计</sub>
    </td>
  </tr>
</table>

---

## 06 · 项目完成度与验证矩阵

| 子系统 / 功能模块 | 当前状态 | 验证方式与已知边界 |
| :--- | :---: | :--- |
| STM32 串口桥接与遥测/控制（`:8002`） | ✅ 已验收 | 10 Hz `/data`、`/cmd`、`/tune` 与 30 min 历史全通；依赖独立 5V/5A 供电 |
| IMX219 顶板变焦流 & USB 30 fps 推流（`:8001`/`:8013`） | ✅ 已验收 | 6 s CSI 看门狗与 4 s FFmpeg 强杀重拉均经 SIGSTOP / 断流实测 |
| 双摄取证、SQLite 缺陷库、HDMI 播报与 A4 PDF（`:8003`） | ✅ 已验收 | 实测多批次入库、HDMI PipeWire 自愈播报与单页 A4 PDF 生成 |
| 「巡巡」1024×600 车载桌面、HUD、Dock 与设置中心（`:8015`/`:8016`） | ✅ 已验收 | `HDMI-A-2` 原生分辨率、`throttled=0x0`、4 主题跨端口同步实机截屏验收 |
| 五步图形化里程计标定（`:8005`）与 `wheel_odom.py` | ✅ 已验收 | 合成数据单测 0.00% 误差；实车 2.03 m 直线复核误差 0.8% |
| Vosk 离线中文语音与 PipeWire 回声抑制（`:8009`） | ✅ 语料验收 | 95 条语料 98.9% 命中、0 负样本误触发；真机远场麦克风待现场补测 |
| Docker ROS 2 Jazzy + Cartographer 2D 建图与纯定位（`:8000`） | 🟡 分段验证 | 2D 建图与纯定位已通；整圈自主往返因原地转向位姿图跳变仍在收口 |
| 裂缝真实物理毫米标定（`:8003`/`:8008`） | 🟡 待锁机位 | 当前像素→毫米比例按正对假设估算，需现场锁定机位后做一次标定 |

---

## 07 · 快速部署、Systemd 运维手册与仓库全景目录

### 1. 基础环境与系统配置部署

```bash
# 1) 安装 udev 规则与 HDMI 音频自愈脚本
sudo cp system/udev/99-ldlidar.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules && sudo udevadm trigger
sudo cp system/usr_local_bin/hdmi-audio-fix.sh /usr/local/bin/
sudo chmod +x /usr/local/bin/hdmi-audio-fix.sh

# 2) 按需比对并应用 /boot/firmware/config.txt 与 cmdline.txt（建议先备份原文件）
#    关键项：dtoverlay=imx219,cam0、dtoverlay=uart0-pi5、video=HDMI-A-2:1024x600@60

# 3) 构建 Docker ROS 2 Jazzy + Cartographer 镜像
cd slam_nav/docker && bash build.sh && bash build2.sh
```

### 2. 注册并启动核心 `systemd` 服务

```bash
sudo cp system/systemd/*.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now \
  sensor-reader cam-stream mjpeg-relay defect-service imgcrack \
  calib-web manual-flow voice-service lidar-stack \
  lunqu-www lunqu-settings hdmi-audio-fix
```

### 3. 一键健康检查命令

```bash
# 检查所有核心微服务状态
systemctl is-active sensor-reader cam-stream mjpeg-relay defect-service \
  imgcrack calib-web manual-flow voice-service lidar-stack lunqu-www lunqu-settings

# 检查电源欠压标志（0x0 为健康）、CSI 相机与 HDMI 音频 Sink
vcgencmd get_throttled
curl -s http://127.0.0.1:8001/stats.json
curl -s http://127.0.0.1:8002/data
XDG_RUNTIME_DIR=/run/user/1000 wpctl status | sed -n '/Sinks:/,+3p'
```

### 4. 仓库全景目录

```text
Mine-Inspection-Rover-Raspberry-Pi-5/
├── services/                          # 核心边缘微服务 (16 文件, 5,277 行)
│   ├── cam_stream.py                  # :8001 IMX219 CSI MJPEG + 1-8x ScalerCrop + 6s 看门狗
│   ├── sensor_reader.py               # :8002 STM32 UART 桥接 + /data + /cmd + /tune
│   ├── defect_service.py              # :8003 双摄取证 + SQLite + 图墙 + PipeWire 播报
│   ├── report_page.py                 # :8003 /report & 无头 Chromium A4 PDF 导出
│   ├── crack_detect.py                # TinyU-Net ONNX 裂缝分割与宽度估计
│   ├── voice_service.py               # :8009 Vosk 中文离线识别 + pw-dump 回声抑制
│   ├── manual_flow.py                 # :8010 六步巡检引导页 + 急停
│   ├── screen_ctl.py                  # :8011 Kiosk 宿主页 + iframe 切页 + /shot.png
│   ├── crack_img/                     # :8008 离线图片 12 方向顶帽裂缝检测
│   └── crack_live/                    # :8007/:8012 实时黑帽裂缝检测 + 吊顶结构守卫
├── desktop/                           # 1024×600 「巡巡」车载桌面套件 (20 文件, 3,090 行)
│   ├── bin/                           # lunqu-hud.py / lunqu-dock.py / lunqu-settings.py / hdmi-native.sh
│   ├── www/                           # :8015 sensors / cams / defects / map2 / settings + 四主题插件
│   └── autostart/                     # LXDE/Openbox 开机自启 .desktop
├── slam_nav/                          # Docker ROS 2 SLAM + 标定与导航 (29 文件, 3,003 行)
│   ├── docker/                        # Dockerfile.lidar / Dockerfile.carto / 构建脚本
│   ├── carto/ld14p_2d.lua             # Cartographer 2D 参数配置
│   ├── ros2_ws/                       # wheel_odom.py / odom_env.sh / localize.sh / drive_to.py
│   ├── nav/                           # calib_server.py (:8005) / mjpeg_relay.py (:8013) / selfcheck.py (:8014)
│   └── scripts/                       # stack_inner.sh / save_map.sh / carto_watch.sh / kiosk.sh
├── system/                            # 生产环境系统配置基线 (23 文件, 388 行)
│   ├── systemd/                       # 19 套业务 systemd 服务单元
│   ├── udev/99-ldlidar.rules          # LD14P CH9102 串口序列号绑定
│   ├── usr_local_bin/hdmi-audio-fix.sh# HDMI 音频 Sink 自愈脚本
│   └── boot_firmware/                 # config.txt / cmdline.txt 实机基线
└── docs/
    ├── architecture/                  # kpi-banner.svg / rpi5-architecture.svg
    └── img/                           # 实机桌面截屏、车载多页 UI、建图与指标图
```

---

## 08 · 工程踩坑复盘与关键架构决策（ADR）

| 踩过的典型工程坑 | 根因定位 | 最终落地修复与决策 |
| :--- | :--- | :--- |
| **开机部分 systemd 服务神秘不启动** | `hdmi-audio-fix.service` 同时写了 `After=graphical.target` 与 `WantedBy=multi-user.target`，与系统默认依赖构成 **ordering cycle**，systemd 静默删任务 | 改为 `After=multi-user.target` 后 dmesg 零循环告警，全部 12+ 服务稳定自启 |
| **systemd 服务调用 `pw-play` 静默无声** | 系统服务进程缺少 `XDG_RUNTIME_DIR=/run/user/1000` 与 `PULSE_SERVER`；且 RP1 平台 `aplay` 直通不发声 | 统一在 service 单元注入 PipeWire 环境变量，并由 `hdmi-audio-fix.sh` 兜底重探 DDC + 150% 增益 |
| **MJPEG 视频页周期性闪烁白屏** | 浏览器 `<img>` 加载 MJPEG 长流时仅在首帧触发 `onload`，旧版按定时器刷新 `src` 反而强制断流重连 | `cams.html` 改为仅在 `onerror` 时指数退避重连，配合 `:8013` FFmpeg 4 s 看门狗实现 30 fps 零闪烁 |
| **轮速里程计实测虚高 2×（早期甚至 100×）** | ① `wheel_odom.py` 以 20 Hz 重复积分 10 Hz 遥测；② 固件 `VL/VR` 已是 `counts/s` 却被二次乘以 100 | 按 `/data` 帧时间戳 `ts` 严格去重并修正单位换算，合成数据误差 0.00%、实车 2.03 m 误差 0.8% |
| **Pi 5 4 GB 内存同跑浏览器与建图触发 OOM** | Chromium 峰值 ~515 MB + Cartographer 建图，内核 OOM Killer 优先查杀 `cartographer_node` | 放弃重型 Nav2 全家桶，改用轻量自研控制 + 栅格节点重启环 + 独立服务按需启停 |
| **欠压引发雷达串口飘移与随机重启** | 非标准 5V 供电下 `vcgencmd get_throttled=0x50000`，USB CH9102 反复重枚举 `ttyACM0→1→2` | 换独立 5V/5A 电源（实测 `throttled=0x0`）+ `99-ldlidar.rules` 按序列号锁定 `/dev/ldlidar` |

---

<div align="center">
  <sub>关联整车全栈仓库：<a href="https://github.com/zwy329956-bit/xunjianending"><code>zwy329956-bit/xunjianending</code></a>（含 STM32 固件、K210 实验与 6 类 84 项测评证据）</sub>
</div>
