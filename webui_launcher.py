"""博飞空间音频工作台 —— 双击 exe 入口。

行为：
  1. 若 127.0.0.1:8765 已有服务在跑（例如用户手动启动过 start_webui.bat），
     直接打开浏览器指向它，不重复启动。
  2. 否则在后台线程启动内置的 WebUI 服务，再打开浏览器。
  3. 工作目录（上传的音视频、工程 json）固定放在 exe 同级的 webui/workspace，
     而不是 PyInstaller 的临时解压目录，避免每次运行工程丢失。
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path


PORT = int(os.environ.get("SPATIAL_WEB_PORT", "8765"))
URL = f"http://127.0.0.1:{PORT}"


def trace(msg: str):
    """启动阶段追踪日志，便于无窗口模式排查。"""
    try:
        p = Path(sys.executable).resolve().parent / "webui_launcher_trace.log" \
            if getattr(sys, "frozen", False) else Path(__file__).parent / "webui_launcher_trace.log"
        with open(p, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
    except Exception:
        pass


trace(f"=== launcher loaded, frozen={getattr(sys,'frozen',False)}, port={PORT}")


def app_dir() -> Path:
    """exe 所在目录（打包后）或脚本所在目录（源码运行）。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def resource_dir() -> Path:
    """只读资源目录：打包后是 _MEIPASS，源码运行时是项目根目录。"""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


def port_in_use(host: str = "127.0.0.1", port: int = PORT) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.4)
        return s.connect_ex((host, port)) == 0


def wait_port(timeout: float = 15.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if port_in_use():
            return True
        time.sleep(0.15)
    return False


def prepare_environment():
    """把工作区与资源路径通过环境变量传给 server.py，并让 core 可导入。"""
    base = app_dir()
    res = resource_dir()

    # 工作区落在 exe 旁边，持久保存
    work = base / "webui" / "workspace"
    work.mkdir(parents=True, exist_ok=True)
    for sub in ("audio", "videos", "frames", "foa", "tmp"):
        (work / sub).mkdir(parents=True, exist_ok=True)
    os.environ["SPATIAL_WORKSPACE"] = str(work)

    # 让 server.py 从打包资源目录读取 static 与 core
    os.environ["SPATIAL_RESOURCE_ROOT"] = str(res)
    if str(res) not in sys.path:
        sys.path.insert(0, str(res))
    # 兼容源码运行：项目根目录
    proj = Path(__file__).resolve().parent
    if str(proj) not in sys.path:
        sys.path.insert(0, str(proj))

    return work


def start_server():
    """在当前进程内启动 uvicorn（后台线程），供 exe 常驻使用。"""
    import uvicorn
    from webui import server as srv

    def run():
        try:
            # --windowed 下 sys.stderr 为 None，uvicorn 默认日志配置会崩；
            # 传 log_config=None 用最小日志，避免依赖终端。
            uvicorn.run(srv.app, host="127.0.0.1", port=PORT,
                        log_level="warning", log_config=None)
        except Exception:
            log_error(traceback.format_exc())

    threading.Thread(target=run, daemon=True).start()
    if not wait_port():
        raise RuntimeError("WebUI 服务启动失败（端口未监听）")


def log_error(text: str):
    """无控制台窗口时把错误写到 exe 旁边的日志。"""
    try:
        p = app_dir() / "webui_launcher_error.log"
        with open(p, "a", encoding="utf-8") as f:
            f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n{text}\n")
    except Exception:
        pass


def show_error(msg: str):
    """尽力弹一个系统错误框（无控制台时）。"""
    log_error(msg)
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, msg, "Spatial Audio Tool", 0x10)
    except Exception:
        pass


def run_tray():
    """系统托盘图标：右键菜单可打开工作台或退出程序。"""
    try:
        import win32api
        import win32con
        import win32gui
        from PIL import Image, ImageDraw
    except Exception:
        # 托盘不可用时退化为永久阻塞（仍可从任务管理器结束）
        while True:
            time.sleep(3600)

    hicon = None
    try:
        img = Image.new("RGBA", (64, 64), (24, 22, 22, 255))
        d = ImageDraw.Draw(img)
        d.ellipse((10, 10, 54, 54), outline=(230, 110, 45, 255), width=4)
        d.polygon([(32, 16), (24, 34), (32, 30), (28, 48), (42, 28), (33, 30)],
                  fill=(245, 140, 40, 255))
        # 用 PIL 生成 ICO 临时文件再加载，最稳
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".ico", delete=False) as tf:
            image_path = tf.name
        img.save(image_path, format="ICO", sizes=[(32, 32)])
        hicon = win32gui.LoadImage(0, image_path, win32con.IMAGE_ICON,
                                   32, 32, win32con.LR_LOADFROMFILE)
    except Exception:
        pass

    class Tray:
        def __init__(self):
            self.msg = win32con.WM_USER + 20
            self.hwnd = None
            self.running = True

        def create(self):
            wc = win32gui.WNDCLASS()
            wc.lpfnWndProc = self.wnd_proc
            wc.hInstance = win32api.GetModuleHandle(None)
            wc.lpszClassName = "SpatialAudioTray"
            win32gui.RegisterClass(wc)
            self.hwnd = win32gui.CreateWindow(
                wc.lpszClassName, "SpatialAudioTray", 0, 0, 0, 0, 0,
                0, 0, wc.hInstance, None)
            win32gui.Shell_NotifyIcon(win32gui.NIM_ADD, (
                self.hwnd, 1, win32gui.NIF_ICON | win32gui.NIF_MESSAGE | win32gui.NIF_TIP,
                self.msg, hicon, "博飞空间音频工作台"))

        def wnd_proc(self, hwnd, msg, wparam, lparam):
            if msg == self.msg and lparam == win32con.WM_RBUTTONUP:
                menu = win32gui.CreatePopupMenu()
                win32gui.AppendMenu(menu, win32con.MF_STRING, 1, "打开工作台")
                win32gui.AppendMenu(menu, win32con.MF_STRING, 2, "退出")
                pos = win32gui.GetCursorPos()
                win32gui.SetForegroundWindow(hwnd)
                cmd = win32gui.TrackPopupMenu(menu, win32con.TPM_RETURNCMD,
                                              pos[0], pos[1], 0, hwnd, None)
                win32gui.DestroyMenu(menu)
                if cmd == 1:
                    webbrowser.open(URL)
                elif cmd == 2:
                    self.running = False
                    win32gui.PostQuitMessage(0)
                    return 0
            return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)

        def cleanup(self):
            if self.hwnd:
                win32gui.Shell_NotifyIcon(win32gui.NIM_DELETE, (self.hwnd, 1))

    tray = Tray()
    try:
        tray.create()
        while tray.running:
            win32gui.PumpWaitingMessages()
            time.sleep(0.05)
    except Exception:
        log_error(traceback.format_exc())
    finally:
        tray.cleanup()


def main():
    try:
        trace("main() entered")
        prepare_environment()
        trace(f"env prepared, work={os.environ.get('SPATIAL_WORKSPACE')}")
        started = False
        if not port_in_use():
            trace("port free, starting server")
            start_server()
            started = True
            trace("server started")
        else:
            trace("port already in use, will just open browser")
        webbrowser.open(URL)
        trace("browser opened")

        if started:
            # 主线程永久阻塞以维持服务进程。
            # 托盘在部分无窗口打包环境下不稳定，改为纯阻塞；
            # 停止服务请用 exe 旁边的 停止工作台.bat。
            while True:
                time.sleep(3600)
    except Exception as e:
        trace(f"EXCEPTION: {e}")
        show_error(f"启动失败：{e}\n\n{traceback.format_exc()[-600:]}")


if __name__ == "__main__":
    trace("__main__ calling main()")
    main()
    trace("main() returned")
