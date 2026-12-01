# -*- mode: python ; coding: utf-8 -*-
"""GitHub Release 专用打包配置：onedir / CPU-only / 不含第三方字体。"""

a = Analysis(
    ['webui_launcher.py'],
    pathex=['.'],
    binaries=[],
    datas=[('webui/static', 'webui/static'),
           ('assets/yolov8n.onnx', 'assets'),
           ('assets/appicon.ico', 'assets')],
    hiddenimports=['uvicorn', 'fastapi', 'scipy', 'onnxruntime',
                   'core.project', 'core.ambisonics', 'core.mux',
                   'core.detect', 'webui.server'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['PyQt5', 'torch', 'torchaudio', 'matplotlib', 'tkinter'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

# 本机 onnxruntime 是 GPU 版，PyInstaller 会把 1.9GB CUDA 运行库一起收进来。
# 实际推理固定使用 CPUExecutionProvider（见 core/detect.py），这些 DLL 全部可剔除。
_drop = ('onnxruntime_providers_cuda', 'onnxruntime_providers_tensorrt',
         'onnxruntime_providers_openvino', 'cublas', 'cufft', 'cudnn',
         'cudart', 'curand', 'nvrtc', 'tensorrt', 'openvino')
_kept = [b for b in a.binaries if not any(k in b[0].lower() for k in _drop)]
print('[spec] binaries: %d -> %d (dropped CUDA/TensorRT)' % (len(a.binaries), len(_kept)))

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='SpatialAudioTool_Web',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['assets/appicon.ico'],
)
coll = COLLECT(
    exe,
    _kept,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='SpatialAudioTool_Web',
)
