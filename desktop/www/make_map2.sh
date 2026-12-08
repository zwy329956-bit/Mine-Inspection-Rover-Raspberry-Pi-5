#!/bin/bash
# 从巡检屏 hdmi.html 生成"纯地图页" map2.html
# 改了 hdmi.html 之后重新跑一遍：bash make_map2.sh
set -e
cd "$(dirname "$0")"
cp hdmi.html map2.html
python3 - <<'PY'
import io
p = 'map2.html'
s = io.open(p, encoding='utf-8').read()
s = s.replace('if(m && m !== cur && !location.hash){ manual = false; setState(m); }',
              'if(false){ setState(m); }', 1)          # 关掉 state.json 自动切屏
s = s.replace('<div id="bar">', '<div id="bar" style="display:none">', 1)  # 藏掉顶栏
if 'setState("d");' not in s:
    s = s.replace('onRos();\npoll();', 'onRos();\npoll();\nsetState("d");', 1)  # 固定在地图视图
io.open(p, 'w', encoding='utf-8', newline='\n').write(s)
print('map2.html 已生成（隐藏顶栏 / 固定地图视图 / 关闭自动切屏）')
PY
