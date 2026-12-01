"""博飞空间音频工作台 —— 本地 Web 后端。

职责：静态资源、媒体上传/抽帧、波形分析、工程存取、AI 预定位、
FOA 生成、后台合成导出。音频内核继续复用 ../core/*，不重复实现。

运行：
    py -3.10 webui/server.py
然后浏览器打开 http://127.0.0.1:8765
"""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import threading
import time
import traceback
import uuid
from pathlib import Path

import numpy as np
import soundfile as sf
from fastapi import FastAPI, File, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parent.parent
# 打包为 exe 时，启动器把只读资源根目录放在 _MEIPASS（含 core/ 与 webui/static/）。
_res_root = os.environ.get("SPATIAL_RESOURCE_ROOT")
if _res_root:
    ROOT = Path(_res_root)
sys_path = str(ROOT)
if sys_path not in __import__("sys").path:
    __import__("sys").path.insert(0, sys_path)

from core.project import Project, Source, Keyframe  # noqa: E402
from core.ambisonics import encode_project, probe_duration  # noqa: E402
from core.mux import mux  # noqa: E402
from core.detect import prelocate, extract_frame, model_path  # noqa: E402

app = FastAPI(title="Parfait Spatial Audio Studio")


@app.middleware("http")
async def no_cache(request, call_next):
    # 本地工具：静态资源不缓存，改完 JS/CSS 刷新即可生效
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store"
    return response


WEB = Path(__file__).resolve().parent
# 打包后 static 随资源放进 _MEIPASS/webui/static
STATIC = (ROOT / "webui" / "static") if _res_root else (WEB / "static")
# 工作区落在 exe 旁边，持久保存；源码运行时仍用 webui/workspace
_work_override = os.environ.get("SPATIAL_WORKSPACE")
WORK = Path(_work_override) if _work_override else (WEB / "workspace")
for d in ("audio", "videos", "frames", "foa", "tmp"):
    (WORK / d).mkdir(parents=True, exist_ok=True)
STATE_FILE = WORK / "project.json"
VIDEO = WORK / "videos" / "current.mp4"

MAX_WAVE_BUCKETS = 1600

app_state: dict = {
    "video_path": "",
    "video_name": "",
    "duration": 0.0,
}
frame_cache: dict[tuple[str, int], Path] = {}
render_job: dict = {
    "running": False, "phase": "空闲", "pct": 0.0, "detail": "",
    "result": None, "error": None, "cancel": False, "elapsed": 0.0,
}


# ---------- 工具 ----------
def _safe_name(name: str) -> str:
    keep = "-_.() "
    return "".join(c for c in Path(name).name if c.isalnum() or c in keep).strip() or "media"


def _atomic_json(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _wave_peaks(path: Path, buckets: int = MAX_WAVE_BUCKETS) -> tuple[list[float], int, int]:
    data, sr = sf.read(str(path), always_2d=True, dtype="float32")
    mono = data.mean(axis=1)
    n = len(mono)
    if n == 0:
        return [0.0] * buckets, sr, 0
    edges = np.linspace(0, n, buckets + 1).astype(int)
    peaks = []
    for a, b in zip(edges[:-1], edges[1:]):
        seg = mono[a:b]
        peaks.append(round(float(np.max(np.abs(seg))) if seg.size else 0.0, 4))
    return peaks, sr, int(data.shape[1])


def _project_from_dict(d: dict) -> Project:
    sources = []
    for s in d.get("sources", []):
        s = dict(s)
        keys = [Keyframe(**k) for k in s.pop("keyframes", [])]
        s.pop("peaks", None)
        s.pop("duration", None)
        s.pop("muted", None)
        s.pop("solo", None)
        s.pop("audio_url", None)
        s.pop("audioUrl", None)
        s.pop("id", None)
        s.setdefault("audio_path", "")
        sources.append(Source(keyframes=keys, **s))
    return Project(
        title=d.get("title", "Spatial Audio Project"),
        video_path=d.get("video_path") or str(VIDEO),
        duration=float(d.get("duration") or 0.0),
        sample_rate=int(d.get("sample_rate") or 48000),
        sources=sources,
    )


def _set_render(**kw):
    render_job.update(kw)


# ---------- 静态资源 ----------
app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/health")
def health():
    ffmpeg = shutil.which("ffmpeg") or ""
    ffprobe = shutil.which("ffprobe") or ""
    return {
        "ffmpeg": ffmpeg, "ffprobe": ffprobe,
        "model": model_path().is_file(), "model_path": str(model_path()),
        "has_video": bool(app_state["video_path"]),
    }


@app.get("/api/bootstrap")
def bootstrap():
    data = None
    if STATE_FILE.is_file():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = None
    return {
        "state": data,
        "videoName": app_state["video_name"],
        "duration": app_state["duration"],
        "health": health(),
    }


# ---------- 工程 ----------
@app.post("/api/project")
async def save_project(body: dict):
    try:
        _atomic_json(STATE_FILE, body)
        return {"ok": True, "path": str(STATE_FILE)}
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


@app.post("/api/project/download")
async def download_project(body: dict):
    name = _safe_name(body.get("title", "project")) + ".spatial.json"
    p = WORK / "tmp" / name
    _atomic_json(p, body)
    return FileResponse(p, filename=name, media_type="application/json")


@app.post("/api/project/upload")
async def upload_project(file: UploadFile = File(...)):
    try:
        p = WORK / "tmp" / (_safe_name(file.filename or "project.json"))
        with p.open("wb") as f:
            shutil.copyfileobj(file.file, f, 1024 * 1024)
        d = json.loads(p.read_text(encoding="utf-8"))
        # 校验结构
        _project_from_dict(d)
        return {"ok": True, "state": d}
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


# ---------- 视频 ----------
@app.post("/api/video")
async def upload_video(file: UploadFile = File(...)):
    try:
        suffix = Path(file.filename or "video.mp4").suffix.lower() or ".mp4"
        # 保留原始文件名用于导出命名
        original = _safe_name(Path(file.filename or "video.mp4").stem)
        dst = WORK / "videos" / f"current{suffix}"
        with dst.open("wb") as f:
            shutil.copyfileobj(file.file, f, 4 * 1024 * 1024)
        old = VIDEO if VIDEO.exists() and VIDEO != dst else None
        if dst != VIDEO:
            if old:
                old.unlink()
            dst.rename(VIDEO)
        app_state.update(video_path=str(VIDEO), video_name=original,
                         duration=probe_duration(VIDEO))
        frame_cache.clear()
        return {"ok": True, "duration": app_state["duration"],
                "videoName": original, "frameUrl": "/api/frame?t=0"}
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


@app.get("/api/frame")
def frame(t: float = 0.0):
    if not VIDEO.is_file():
        return JSONResponse({"error": "尚未载入视频"}, status_code=404)
    dur = float(app_state.get("duration") or 0.0)
    t = max(0.0, float(t))
    if dur > 0:
        t = min(t, max(0.0, dur - 0.08))   # 末帧 ffmpeg 可能取不到
    key = (str(VIDEO), int(round(t * 10)))
    p = frame_cache.get(key)
    if p and p.is_file():
        return FileResponse(p, media_type="image/jpeg")
    out = WORK / "frames" / f"{uuid.uuid4().hex}.jpg"
    try:
        cmd = ["ffmpeg", "-y", "-v", "error", "-ss", f"{t:.3f}", "-i", str(VIDEO),
               "-frames:v", "1", "-vf", "scale=960:-2", str(out)]
        subprocess.run(cmd, check=True, capture_output=True, timeout=60)
        if not out.is_file():
            raise RuntimeError("ffmpeg 未输出帧")
    except Exception:
        try:
            cmd[4] = "0.000"   # 回退到首帧
            subprocess.run(cmd, check=True, capture_output=True, timeout=60)
            if not out.is_file():
                raise RuntimeError("首帧也不可用")
        except Exception as e:
            return JSONResponse({"error": f"抽帧失败：{e}"}, status_code=500)
    if len(frame_cache) > 120:
        for k, old in list(frame_cache.items())[:40]:
            try:
                old.unlink()
            except Exception:
                pass
            frame_cache.pop(k, None)
    frame_cache[key] = out
    return FileResponse(out, media_type="image/jpeg")


# ---------- 音频素材 ----------
@app.post("/api/audio")
async def upload_audio(files: list[UploadFile] = File(...)):
    results = []
    try:
        for f in files:
            name = _safe_name(f.filename or "audio.wav")
            sid = uuid.uuid4().hex[:10]
            dst = WORK / "audio" / f"{sid}_{name}"
            with dst.open("wb") as out:
                shutil.copyfileobj(f.file, out, 1024 * 1024)
            peaks, sr, channels = _wave_peaks(dst)
            results.append({
                "id": sid, "name": Path(name).stem, "fileName": name,
                "audioPath": str(dst), "audioUrl": f"/api/audio/{sid}",
                "duration": round(len(peaks) and probe_duration(dst) or 0.0, 3),
                "peaks": peaks, "sr": sr, "channels": channels,
            })
        return {"ok": True, "sources": results}
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


@app.get("/api/audio/{sid}")
def audio_file(sid: str):
    for p in (WORK / "audio").glob(f"{sid}_*"):
        return FileResponse(p, filename=p.name)
    return JSONResponse({"error": "未找到音频"}, status_code=404)


# ---------- AI 预定位 ----------
@app.post("/api/ai")
async def ai_prelocate(body: dict):
    t = float(body.get("t") or 0.0)
    try:
        res = prelocate(app_state["video_path"] or VIDEO, seek=t)
        return {"ok": True, "detections": res["detections"], "frameSize": res["frame_size"]}
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


# ---------- FOA（用于浏览器内 HRTF 验收） ----------
@app.post("/api/foa")
async def make_foa(body: dict):
    try:
        project = _project_from_dict(body)
        out = WORK / "foa" / "verify.ambisonic.wav"
        info = encode_project(project, out, duration=project.duration or app_state["duration"])
        return {"ok": True, "url": f"/api/foa/file?ts={int(time.time())}",
                "duration": info["duration"], "sources": info["sources"]}
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


@app.get("/api/foa/file")
def foa_file(ts: int = 0):
    p = WORK / "foa" / "verify.ambisonic.wav"
    if not p.is_file():
        return JSONResponse({"error": "尚未生成 FOA"}, status_code=404)
    return FileResponse(p, media_type="audio/wav")


# ---------- 合成导出 ----------
@app.post("/api/render")
async def start_render(body: dict):
    if render_job["running"]:
        return {"ok": False, "error": "合成正在进行中"}
    if not app_state["video_path"] or not Path(app_state["video_path"]).is_file():
        return {"ok": False, "error": "请先载入视频"}
    sources = body.get("sources") or []
    if not sources:
        return {"ok": False, "error": "请至少添加一个声源"}
    missing = [s.get("name") for s in sources
               if not s.get("audio_path") or not Path(s["audio_path"]).is_file()]
    if missing:
        return {"ok": False, "error": "以下声源文件不存在，请先重新添加：" + "、".join(missing)}

    render_job.update(running=True, phase="准备中", pct=0.0, detail="", result=None,
                      error=None, cancel=False, elapsed=0.0, start=time.time())
    project_json = dict(body)
    project_json["video_path"] = app_state["video_path"]
    project_json["duration"] = project_json.get("duration") or app_state["duration"]

    def worker():
        t0 = time.time()
        try:
            if render_job["cancel"]:
                raise RuntimeError("已取消")
            p = WORK / "tmp" / "render_project.json"
            _atomic_json(p, project_json)
            project = _project_from_dict(project_json)

            def setp(phase, pct, detail=""):
                render_job.update(phase=phase, pct=pct, detail=detail,
                                  elapsed=round(time.time() - t0, 1))

            setp("编码 Ambisonics 声场", 0.03, f"{len(project.sources)} 个声源")
            wav = WORK / "tmp" / "render.ambisonic.wav"
            info = encode_project(project, wav)
            if render_job["cancel"]:
                raise RuntimeError("已取消")
            stem = app_state["video_name"] or Path(app_state["video_path"]).stem
            out = Path(app_state["video_path"]).with_name(stem + "_SPATIAL_AMBIX_4.mp4")
            setp("封装音画并注入元数据", 0.38, "大文件需要一些时间")
            if out.exists():
                out.unlink()

            def progress(frac, detail):
                render_job.update(phase="封装音画并注入元数据",
                                  pct=0.38 + 0.60 * float(frac), detail=str(detail),
                                  elapsed=round(time.time() - t0, 1))

            res = mux(app_state["video_path"], wav, out, container="mp4", codec="aac",
                      inject=True, progress=progress, total_duration=info["duration"])
            if render_job["cancel"]:
                raise RuntimeError("已取消")
            setp("完成", 1.0, "")
            render_job["result"] = {
                "out": str(out), "size": round(res["size"] / 1048576, 1),
                "duration": res["duration"], "metadata": res.get("metadata"),
            }
        except Exception as e:
            render_job["error"] = str(e)
            render_job["trace"] = traceback.format_exc()[-800:]
        finally:
            render_job["running"] = False

    threading.Thread(target=worker, daemon=True).start()
    return {"ok": True}


@app.get("/api/render/status")
def render_status():
    d = dict(render_job)
    d.pop("start", None)
    return d


@app.post("/api/render/cancel")
def render_cancel():
    render_job["cancel"] = True
    return {"ok": True}


@app.get("/api/download-export")
def download_export():
    r = render_job.get("result")
    if not r or not Path(r["out"]).is_file():
        return JSONResponse({"error": "没有可下载的成品"}, status_code=404)
    return FileResponse(r["out"], filename=Path(r["out"]).name)


if __name__ == "__main__":
    import uvicorn
    _port = int(os.environ.get("SPATIAL_WEB_PORT", "8765"))
    print(f"博飞空间音频工作台 → http://127.0.0.1:{_port}")
    uvicorn.run(app, host="127.0.0.1", port=_port, log_level="warning")
