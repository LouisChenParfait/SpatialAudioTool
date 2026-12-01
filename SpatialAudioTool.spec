# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['webui_launcher.py'],
    pathex=['.'],
    binaries=[],
    datas=[('webui/static', 'webui/static'), ('assets/yolov8n.onnx', 'assets'), ('assets/simhei.ttf', 'assets'), ('assets/appicon.ico', 'assets')],
    hiddenimports=['uvicorn', 'fastapi', 'scipy', 'onnxruntime', 'core.project', 'core.ambisonics', 'core.mux', 'core.detect', 'webui.server'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

_drop = ('onnxruntime_providers_cuda', 'onnxruntime_providers_tensorrt',
         'cublas', 'cufft', 'cudnn', 'PyQt5', 'torch', 'torchaudio')
_kept = [b for b in a.binaries
         if not any(k.lower() in b[0].lower() for k in _drop)]
print('[spec] binaries: %d -> %d (dropped CUDA/PyQt5/torch)' % (len(a.binaries), len(_kept)))

exe = EXE(
    pyz,
    a.scripts,
    _kept,
    a.datas,
    [],
    name='SpatialAudioTool',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['assets/appicon.ico'],
)
