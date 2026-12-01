# 博飞空间音频工作台（Web / three.js 版）

这是在原 DearPyGui 工具之外新增的一套本地工作台，保留 `core/*` 音频内核不动。
启动后浏览器打开 `http://127.0.0.1:8765`。

## 启动

双击项目根目录的 `start_webui.bat`，或：

```
py -3.10 webui/server.py
```

依赖：Python 3.10（fastapi / uvicorn / soundfile / numpy / scipy）、ffmpeg 在 PATH 中。
浏览器需支持 WebGL2 与 Web Audio HRTF（Edge / Chrome 均可）。

## 相比原版的变化

- **真三维声音球体**：three.js + OrbitControls，前后左右上下都在一个球上，取消"半区切换"；拖拽空白处环绕观察，拖拽标记定位，双击球面放置选中声源。
- **听者头像**：使用 `webui/assets/avatar.stl`（用户提供的戴耳机头像），经 Blender 居中、降面、导出为 `static/assets/stage.glb`。生成命令见下方。
- **程序内双耳验收**：Web Audio `PannerNode` 的 HRTF 模式。两种监听方式：
  - `声源监听`：直接按工程坐标渲染各声源；
  - `FOA 成品验收`：把导出的 4 声道 AmbiX 解码到四面体虚拟扬声器再渲染，听的就是最终交付物。
  调整"头部方位 / 俯仰"或按住 `Shift` 拖动画布即可模拟转头，声源方向应保持不变；也可点"陀螺仪"用手机传感器控制。
- **播放头抽帧**：时间轴/滑块移动时按时间重新抽帧（带缓存与末帧回退），不再只显示首帧。
- **波形时间轴**：显示素材波形、关键帧菱形、播放头。播放头只由下方滑块/播放器控制；拖动声源条可平移该音频的起始发音时间；拖动菱形改关键帧时间；双击空白处加帧。
- **撤销/重做、快捷键**：`Ctrl+Z/Y`、`空格` 播放、`←/→` 步进、`K` 加帧、`1/2` 切视图、`Delete` 删除。
- **导出预检与进度**：检查素材缺失、同名覆盖二次确认、阶段进度/耗时、取消、结果路径与复制。
- **品牌规范**：顶栏只保留一处"火焰 V + 博飞文化"锁住；侧栏改为中性 3D 标记，不再重复 LOGO。应用图标由 `webui/tools/make_app_icons.py` 以等比内缩方式生成，不拉伸变形。

## 重新生成 3D 资产（Blender）

```
"D:\Program Files\Blender Foundation\Blender 5.2\blender.exe" -b \
  --python webui/tools/blender_stage.py -- \
  --out webui/static/assets/stage.glb \
  --avatar webui/assets/avatar.stl
```

脚本会自动居中、按最长边归一化到 0.34、降面到约 18%，并导出 GLB。

## 目录

- `server.py`：静态资源 + API + 后台合成
- `static/`：前端（原生 ES Module，无构建步骤）
- `tools/blender_stage.py`：Blender 资产生成
- `tools/make_app_icons.py`：不变形应用图标
- `workspace/`：上传的素材、抽帧缓存、FOA、工程文件（运行时生成）

原始 `main.py` 仍可独立运行；其窗口图标已改为 `assets/appicon.ico`。
