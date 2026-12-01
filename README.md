# 博飞空间音频工作台 / Spatial Audio Tool

为 360° VR 视频制作**世界坐标固定**的空间音频：在三维球面上摆放鸟叫、狗吠、环境声等声源，设置音量与运动轨迹，导出一阶 Ambisonics（FOA / AmbiX 4 声道）并封装进 MP4。头显里转头时，声像停在场景中的原位置，不会跟着画面一起转。

> English: A local web workbench for authoring world-locked spatial audio for 360° VR video. Sources are placed on a 3D sphere, encoded to first-order Ambisonics (ACN/SN3D), and muxed back into MP4 with Google spatial metadata.

![平台](https://img.shields.io/badge/platform-Windows%2064-bit-blue) ![Python](https://img.shields.io/badge/Python-3.10-yellow) ![格式](https://img.shields.io/badge/audio-FOA%20AmbiX%204ch-green)

## 功能

- **三维声源球体**：three.js + OrbitControls，前后左右上下在同一球面，拖拽定位，双击放置；不再是前后半球切换。
- **关键帧轨迹**：声源可随时间移动，波形时间轴上直接拖动关键帧/片段。
- **AI 预定位**：YOLOv8n 抽帧检测鸟 / 猫 / 狗，给出候选方位，再手动微调。
- **程序内双耳验收**：Web Audio HRTF，可模拟转头；既可听各声源，也可听**导出的 FOA 成品**解码结果，确认交付物真实效果。
- **导出**：48 kHz / 4 声道 AmbiX WAV → AAC（或 Opus）→ MP4，视频流直接 copy，并写入 Google `sa3d` 空间音频元数据。
- **工程保存**：JSON 工程，素材与中间文件留在 exe 同级 `webui/workspace`，不会因重启丢失。
- **撤销 / 重做**、快捷键、导出预检与进度提示。

## 快速开始（Windows 64 位）

1. 到本仓库 [Releases](https://github.com/LouisChenParfait/SpatialAudioTool/releases) 下载 `SpatialAudioTool_Web_win64_v1.0.0.zip`。
2. **先解压到固定目录**（例如 `D:\Apps\SpatialAudioTool\`），不要只在压缩包里双击，也不要单独移动 exe。
3. 双击 `SpatialAudioTool_Web.exe`，浏览器会自动打开 `http://127.0.0.1:8765`。
4. 需要安装 **ffmpeg** 并把 `ffmpeg.exe` 所在目录加入 PATH（推荐 [gyan.dev 完整版](https://www.gyan.dev/ffmpeg/builds/)），否则合成步骤会失败。
5. 用完双击 `停止工作台.bat` 关闭本地服务（脚本按端口精确查找 PID，不会误杀其它 Python 进程）。

> 如果 8765 端口已被自己手动启动的服务占用，双击 exe 只会打开浏览器指向已有服务，不会重复启动。需要换端口时设置环境变量 `SPATIAL_WEB_PORT`。

## 源码运行

```bat
py -3.10 -m pip install fastapi uvicorn numpy scipy soundfile Pillow onnxruntime python-multipart
start_webui.bat
```

依赖：Python 3.10、ffmpeg（PATH 中）。浏览器需支持 WebGL2 与 Web Audio HRTF（Edge / Chrome）。前端是原生 ES Module，无需 npm 构建。

`main.py` 是早期 DearPyGui 桌面版，仍可单独运行（需 `dearpygui` 和 `assets/simhei.ttf`），但**新功能只在 Web 工作台维护**。

## 打包

```bat
:: 精简 Web 版（onedir，剔除 CUDA 运行库与第三方字体）
py -3.10 -m PyInstaller --noconfirm --clean ^
  --distpath release_build/dist --workpath release_build/work ^
  SpatialAudioTool_Release.spec

:: 旧桌面版（onefile）
build.bat
```

打包目录 `dist/SpatialAudioTool_Web` 里的 exe 必须与 `_internal`、`webui` 一起分发。

## 空间音频约定（重要）

| 项目 | 取值 |
| --- | --- |
| 编码 | 一阶 Ambisonics，4 声道，ACN / SN3D（AmbiX） |
| 声道顺序 | W / Y / Z / X |
| 方位角 | 0° 正前，+90° 左，-90° 右，±180° 正后 |
| 仰角 | +90° 天顶，-90° 天底；0° 水平面 |
| 坐标原点 | 听者所在的世界坐标中心，不随头部转动 |
| 视频 | `-c:v copy`，不重编码画面 |
| 原声轨 | 被 4 声道 FOA 音轨替换（不会保留原双声道） |

一阶 FOA 的角度分辨率约 20°～40°：一两个方向明确的主声源 + 若干漫射氛围床效果最好；把十几个声源都压成"极窄波束"在物理上做不到。

### 播放器兼容性

- **SKYBOX Quest 2.0.0 Preview**：支持 Ambisonics，能正常体验。Steam 版 1.2.1 不支持，需等待更新。
- 文件名建议包含 `_SPATIAL_AMBIX_4`，比 `_SPATIAL_TBE` / `_3` 等后缀更准确地描述实际编码，便于播放器识别。
- **DeoVR 实测无声像**：它使用 FB360 Matroshka 元数据体系，不读取 Google `sa3d`，并非编码出错。
- 用普通播放器（如系统播放器）打开时只有 4 声道，需借助本工具的"FOA 成品验收"或支持 Ambisonics 的头显播放器。
- 旧素材中损坏/占位的 `sa3d` box 可用 `repair_spatial.py` 就地修复，无需重新编码视频。

## 目录

```
core/          音频内核：工程模型、FOA 编码、封装与元数据、YOLO 预定位
webui/         FastAPI 后端 + 原生 JS 前端 + 3D 资产
webui_launcher.py   exe 入口，负责端口检测、浏览器打开、工作目录准备
main.py        早期 DearPyGui 桌面版
repair_spatial.py   旧 MP4 元数据修复
binaural_check.py   命令行双耳验收工具
使用说明.txt     更详细的操作说明与排错记录
```

## 许可与第三方组件

本工具自身代码未附加开源许可证，保留所有权利；如需二次开发或商用授权请联系作者。第三方资产按各自许可使用：

- `assets/yolov8n.onnx`：Ultralytics YOLOv8n 导出的 ONNX 模型，遵循 **AGPL-3.0**，请按上游许可使用。
- `webui/static/vendor/`：three.js、GLTFLoader、OrbitControls 等，MIT 许可。
- `assets/simhei.ttf` 等商业字体**未随仓库和 Release 分发**，桌面版如需中文显示请自行放置同名字体文件。

本工具仅用于本地创作与学习，请确保所用音频、视频素材拥有相应权利。
