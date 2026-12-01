"""一阶 Ambisonics (FOA, ACN/SN3D) 编码引擎。"""
from __future__ import annotations

import json
import math
import subprocess
import shutil
from pathlib import Path

import numpy as np
import soundfile as sf

from .project import Project, Source, Keyframe, sample_source

SQRT3 = math.sqrt(3.0)
HEADROOM = 0.55   # 多源叠加留余量，不影响方向


def probe_duration(path: str | Path) -> float:
    """用 ffprobe 读取媒体时长（秒）。"""
    cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=nw=1:nk=1", str(path),
    ]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.strip()
        return float(out)
    except Exception:
        return 0.0


def read_mono(path: str | Path, target_sr: int) -> np.ndarray:
    """读取音频并转为目标采样率的单声道 float32 数组。"""
    data, sr = sf.read(str(path), always_2d=True, dtype="float32")
    mono = data.mean(axis=1)
    if sr != target_sr:
        n_new = int(round(len(mono) * target_sr / sr))
        t_old = np.arange(len(mono)) / sr
        t_new = np.arange(n_new) / target_sr
        mono = np.interp(t_new, t_old, mono).astype(np.float32)
    return mono


def _sample_track_vectorized(src: Source, times: np.ndarray, sr: int):
    """向量化采样关键帧，返回 (az_deg, el_deg, gain) 三个数组。"""
    keys = src.sorted_keys()
    az_out = np.full(len(times), src.az, dtype=np.float32)
    el_out = np.full(len(times), src.el, dtype=np.float32)
    g_out = np.full(len(times), src.gain, dtype=np.float32)
    if not keys:
        return az_out, el_out, g_out
    for i in range(len(keys) - 1):
        a, b = keys[i], keys[i + 1]
        mask = (times >= a.t) & (times < b.t)
        if not mask.any():
            continue
        u = (times[mask] - a.t) / (b.t - a.t)
        d = (b.az - a.az) % 360.0
        if d > 180.0:
            d -= 360.0
        az_out[mask] = a.az + d * u
        el_out[mask] = a.el + (b.el - a.el) * u
        g_out[mask] = (a.gain + (b.gain - a.gain) * u) * src.gain
    last = keys[-1]
    mask = times >= last.t
    az_out[mask] = last.az
    el_out[mask] = last.el
    g_out[mask] = last.gain * src.gain
    return az_out, el_out, g_out


def _encode_point(out: np.ndarray, mono: np.ndarray, src: Source,
                  times: np.ndarray, sr: int, start_sample: int) -> None:
    az, el, gain = _sample_track_vectorized(src, times, sr)
    a = np.deg2rad(az)
    e = np.deg2rad(el)
    ce = np.cos(e)
    # AmbiX: ACN 顺序 W,Y,Z,X；SN3D 缩放
    w = np.ones_like(a)
    y = SQRT3 * np.sin(a) * ce
    z = SQRT3 * np.sin(e)
    x = SQRT3 * np.cos(a) * ce
    g = gain * HEADROOM
    n = min(len(mono), len(out) - start_sample)
    if n <= 0:
        return
    seg = slice(start_sample, start_sample + n)
    m = mono[:n] * g[:n]
    out[seg, 0] += m * w[:n]
    out[seg, 1] += m * y[:n]
    out[seg, 2] += m * z[:n]
    out[seg, 3] += m * x[:n]


def _encode_bed(out: np.ndarray, mono: np.ndarray, src: Source,
                times: np.ndarray, sr: int, start_sample: int) -> None:
    """氛围床：多个去相关的虚拟源围绕中心方向铺开，几乎不占点源定位预算。"""
    az, el, gain = _sample_track_vectorized(src, times, sr)
    n = min(len(mono), len(out) - start_sample)
    if n <= 0:
        return
    rng = np.random.default_rng(abs(hash(src.name)) % (2 ** 32))
    count = 8
    for i in range(count):
        # 方位围绕中心均匀分布并加抖动，仰角在 spread 范围内铺开
        jitter = (i / count - 0.5) * 2.0 * src.spread
        jitter += rng.uniform(-8.0, 8.0)
        a = np.deg2rad(az[:n] + jitter)
        e = np.deg2rad(np.clip(el[:n] + rng.uniform(-0.35, 0.35) * src.spread, -85, 85))
        ce = np.cos(e)
        # 每份副本加不同微时延去相关，避免相位干涉造成的梳状滤波
        shift = int(rng.integers(3, 60))
        m = np.roll(mono[:n], shift) * (gain[:n] * HEADROOM / count)
        seg = slice(start_sample, start_sample + n)
        out[seg, 0] += m
        out[seg, 1] += m * SQRT3 * np.sin(a) * ce
        out[seg, 2] += m * SQRT3 * np.sin(e)
        out[seg, 3] += m * SQRT3 * np.cos(a) * ce


def encode_project(project: Project, wav_path: str | Path,
                   duration: float | None = None) -> dict:
    """把工程编码为 4 声道 AmbiX WAV，返回统计信息。"""
    sr = project.sample_rate
    dur = duration if duration is not None else project.duration
    if dur <= 0 and project.sources:
        dur = max(probe_duration(s.audio_path) + s.start for s in project.sources)
    if dur <= 0:
        raise ValueError("无法确定时长，请先设置视频或声源时长")
    total = int(math.ceil(dur * sr))
    out = np.zeros((total, 4), dtype=np.float32)
    details = []
    for src in project.sources:
        if not src.audio_path or not Path(src.audio_path).is_file():
            details.append({"name": src.name, "status": "文件不存在，已跳过"})
            continue
        mono = read_mono(src.audio_path, sr)
        start_sample = int(round(src.start * sr))
        if src.end > src.start:
            end_sample = int(round(src.end * sr))
            mono = mono[:max(0, end_sample - start_sample)]
        times = np.arange(len(mono), dtype=np.float32) / sr + src.start
        if src.kind == "bed":
            _encode_bed(out, mono, src, times, sr, start_sample)
        else:
            _encode_point(out, mono, src, times, sr, start_sample)
        peak = float(np.abs(out[:, 0]).max()) if total else 0.0
        details.append({
            "name": src.name, "status": "ok", "kind": src.kind,
            "start": src.start, "samples": len(mono), "peak": round(peak, 3),
        })
    # 轻度限幅，避免叠加过载
    peak = float(np.abs(out).max())
    if peak > 0.99:
        out *= 0.99 / peak
    sf.write(str(wav_path), out, sr, subtype="FLOAT")
    return {"wav": str(wav_path), "duration": dur, "sample_rate": sr,
            "channels": 4, "sources": details, "peak": round(float(np.abs(out).max()), 3)}


def encode_project_json(project_json: str | Path, wav_path: str | Path) -> dict:
    return encode_project(Project.load(project_json), wav_path)
