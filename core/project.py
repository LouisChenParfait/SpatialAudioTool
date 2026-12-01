"""工程数据模型：声源、关键帧、插值、JSON 读写。"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field, asdict
from pathlib import Path


@dataclass
class Keyframe:
    t: float          # 秒
    az: float         # 方位角，度：0=正前，正=向左，负=向右
    el: float         # 仰角，度：正=上，负=下
    gain: float = 1.0 # 该时刻音量倍率


@dataclass
class Source:
    name: str = "声源"
    audio_path: str = ""
    kind: str = "point"      # point=点源, bed=氛围床
    gain: float = 1.0
    az: float = 0.0          # 无关键帧时的固定方位
    el: float = 0.0
    spread: float = 60.0     # 氛围床扩散角（度）
    start: float = 0.0       # 起始时间，秒
    end: float = 0.0         # 结束时间，秒；0=直到音频结束
    keyframes: list[Keyframe] = field(default_factory=list)

    def sorted_keys(self) -> list[Keyframe]:
        return sorted(self.keyframes, key=lambda k: k.t)


@dataclass
class Project:
    video_path: str = ""
    duration: float = 0.0
    sample_rate: int = 48000
    sources: list[Source] = field(default_factory=list)
    title: str = "Spatial Audio Project"

    def save(self, path: str | Path) -> None:
        Path(path).write_text(
            json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8"
        )

    @classmethod
    def load(cls, path: str | Path) -> "Project":
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        srcs = []
        for s in d.get("sources", []):
            kfs = [Keyframe(**k) for k in s.pop("keyframes", [])]
            srcs.append(Source(keyframes=kfs, **s))
        d["sources"] = srcs
        return cls(**d)


def _wrap_delta(a: float, b: float) -> float:
    """从 a 到 b 的最短角差，单位度，范围 (-180, 180]。"""
    d = (b - a) % 360.0
    if d > 180.0:
        d -= 360.0
    return d


def sample_source(src: Source, t: float) -> tuple[float, float, float]:
    """在时刻 t 采样声源的方位、仰角与增益。"""
    keys = src.sorted_keys()
    if not keys:
        return src.az, src.el, src.gain
    if t <= keys[0].t:
        k = keys[0]
        return k.az, k.el, k.gain * src.gain
    if t >= keys[-1].t:
        k = keys[-1]
        return k.az, k.el, k.gain * src.gain
    for i in range(len(keys) - 1):
        a, b = keys[i], keys[i + 1]
        if a.t <= t <= b.t:
            u = (t - a.t) / (b.t - a.t)
            az = a.az + _wrap_delta(a.az, b.az) * u
            el = a.el + (b.el - a.el) * u
            g = (a.gain + (b.gain - a.gain) * u) * src.gain
            return az, el, g
    return keys[-1].az, keys[-1].el, keys[-1].gain * src.gain


def pixel_to_sphere(x: float, y: float, w: int, h: int) -> tuple[float, float]:
    """等距柱状投影像素坐标 -> (方位角, 仰角)，0=正前，正=向左。"""
    az = x / w * 360.0 - 180.0
    el = 90.0 - y / h * 180.0
    return az, el


def sphere_to_pixel(az: float, el: float, w: int, h: int) -> tuple[float, float]:
    x = ((az + 180.0) % 360.0) / 360.0 * w
    y = (90.0 - el) / 180.0 * h
    return x, y
