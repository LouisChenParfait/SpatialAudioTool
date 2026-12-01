"""音画封装 + MP4 空间元数据 (sa3d / gvhd) 注入。

Google Spatial Media Metadata 标准：
  sa3d box 放在音频 sample entry (mp4a) 内，声明该音轨为 Ambisonics。
  gvhd box 放在 moov/udta 内，声明等距柱状全景视点。
"""
from __future__ import annotations

import struct
import subprocess
import shutil
from pathlib import Path

from .ambisonics import probe_duration

CONTAINERS = {"moov", "trak", "mdia", "minf", "stbl", "stsd", "udta",
              "edts", "dinf", "mvex", "moof", "traf", "mfra", "tref"}


class Box:
    __slots__ = ("type", "start", "size", "header", "prefix", "children", "raw")

    def __init__(self, typ, start, size, header, prefix=b"", children=None, raw=b""):
        self.type = typ
        self.start = start
        self.size = size
        self.header = header
        self.prefix = prefix
        self.children = children
        self.raw = raw

    def serialize(self) -> bytes:
        if self.children is not None:
            payload = self.prefix + b"".join(c.serialize() for c in self.children)
            size = len(payload) + 8
            return struct.pack(">I", size) + self.type.encode("latin1") + payload
        return self.raw


def _parse_boxes(data: bytes, start: int, end: int) -> list[Box]:
    boxes = []
    p = start
    while p + 8 <= end:
        size = struct.unpack(">I", data[p:p + 4])[0]
        typ = data[p + 4:p + 8].decode("latin1")
        header = 8
        if size == 1:
            if p + 16 > end:
                break
            size = struct.unpack(">Q", data[p + 8:p + 16])[0]
            header = 16
        elif size == 0:
            size = end - p
        if size < header or p + size > end:
            break
        prefix = b""
        children = None
        raw = b""
        if typ in CONTAINERS or typ == "mp4a":
            cs = p + header
            if typ == "stsd":
                prefix = data[cs:cs + 8]
                cs += 8
            elif typ == "mp4a":
                prefix = data[cs:cs + 28]
                cs += 28
            children = _parse_boxes(data, cs, p + size)
            # 确认子 box 覆盖了全部剩余区域，否则退回原始字节以免破坏结构
            covered = sum(c.size for c in children)
            if cs + covered != p + size:
                children = None
        if children is None:
            raw = data[p:p + size]
        boxes.append(Box(typ, p, size, header, prefix, children, raw))
        p += size
    return boxes


def _find(boxes: list[Box], typ: str) -> Box | None:
    for b in boxes:
        if b.type == typ:
            return b
    return None


def make_sa3d_box(order: int = 1, head_locked: bool = False) -> Box:
    """按 Google Spatial Audio RFC 生成完整 SA3D box。

    旧版只写了 13 字节（一个占位 render_type），播放器解析失败会当成
    普通多声道处理，导致空间效果完全失效。标准格式（acn/sn3d，一阶 4ch）：
      size(4) | 'sa3d'(4) | version(1) | type+headlocked(1) |
      order(4) | channel_ordering(1) | normalization(1) |
      num_channels(4) | channel_map[0..n-1](4*n)
    共 36 字节。
    """
    n = (order + 1) ** 2
    payload = b"sa3d"
    payload += bytes([0, 1 if head_locked else 0])   # version=0, type=0(periphonic), 头锁位
    payload += struct.pack(">I", order)              # ambisonic_order
    payload += bytes([0, 0])                         # channel_ordering=ACN, normalization=SN3D
    payload += struct.pack(">I", n)                  # num_channels
    payload += struct.pack(">" + "I" * n, *range(n)) # channel_map: 0,1,2,3 (W,Y,Z,X)
    raw = struct.pack(">I", 4 + len(payload)) + payload
    return Box("sa3d", 0, len(raw), 8, raw=raw)


def make_gvhd_box(yaw: float = 0.0, pitch: float = 0.0, roll: float = 0.0) -> Box:
    """全景视点声明：FullBox version 0 + 三个 float32 角度。"""
    # size(4) + 'gvhd'(4) + version/flags(4) + 3*float32(12) = 24
    payload = b"gvhd" + struct.pack(">I", 0) + struct.pack(">fff", yaw, pitch, roll)
    raw = struct.pack(">I", 4 + len(payload)) + payload
    return Box("gvhd", 0, len(raw), 8, raw=raw)


def inject_spatial_metadata(path: str | Path, yaw: float = 0.0,
                            pitch: float = 0.0, roll: float = 0.0) -> dict:
    """就地给 MP4 注入 sa3d + gvhd box。返回注入结果。"""
    path = Path(path)
    data = path.read_bytes()
    top = _parse_boxes(data, 0, len(data))
    moov = _find(top, "moov")
    if moov is None:
        raise ValueError("MP4 中找不到 moov box")
    mdat = _find(top, "mdat")
    if mdat is not None and moov.start < mdat.start:
        raise ValueError("moov 位于 mdat 之前，注入会破坏 chunk offset；请用不带 faststart 的 ffmpeg 重新封装")

    # 解析 moov 直接子节点
    if moov.children is None:
        raise ValueError("moov 解析失败")
    audio_entry = None
    for trak in moov.children:
        if trak.type != "trak" or trak.children is None:
            continue
        mdia = _find(trak.children, "mdia")
        if mdia is None or mdia.children is None:
            continue
        hdlr = _find(mdia.children, "hdlr")
        if hdlr is None:
            continue
        handler = hdlr.raw[16:20].decode("latin1", errors="ignore")
        if handler != "soun":
            continue
        minf = _find(mdia.children, "minf")
        if minf is None or minf.children is None:
            continue
        stbl = _find(minf.children, "stbl")
        if stbl is None or stbl.children is None:
            continue
        stsd = _find(stbl.children, "stsd")
        if stsd is None or stsd.children is None:
            continue
        for entry in stsd.children:
            if entry.type in ("mp4a", "Opus", "ac-3", "ec-3"):
                audio_entry = entry
                break
        if audio_entry is not None:
            break

    sa3d_added = False
    if audio_entry is not None:
        sa3d = make_sa3d_box()
        if audio_entry.children is not None and _find(audio_entry.children, "sa3d") is None:
            audio_entry.children.append(sa3d)
            sa3d_added = True
        elif audio_entry.children is None and b"sa3d" not in audio_entry.raw:
            # 内部子 box 无法干净解析时，直接把 sa3d 字节追加到原始 sample entry 末尾。
            audio_entry.raw = audio_entry.raw + sa3d.raw
            audio_entry.size = len(audio_entry.raw)
            sa3d_added = True

    gvhd_added = False
    udta = _find(moov.children, "udta")
    gvhd = make_gvhd_box(yaw, pitch, roll)
    if udta is None:
        moov.children.append(Box("udta", 0, 0, 8, children=[gvhd]))
        gvhd_added = True
    elif udta.children is not None:
        if _find(udta.children, "gvhd") is None:
            udta.children.append(gvhd)
            gvhd_added = True
    elif b"gvhd" not in udta.raw:
        udta.raw = udta.raw + gvhd.raw
        udta.size = len(udta.raw)
        gvhd_added = True

    new_moov = moov.serialize()
    patched = data[:moov.start] + new_moov + data[moov.start + moov.size:]
    # 原子写入
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(patched)
    tmp.replace(path)
    return {"sa3d": sa3d_added, "gvhd": gvhd_added, "moov_bytes": len(new_moov)}


def mux(video: str | Path, wav: str | Path, output: str | Path,
        container: str = "mp4", codec: str = "aac", bitrate: str = "256k",
        inject: bool = True, progress=None, total_duration: float = 0.0) -> dict:
    """封装视频与 4 声道 Ambisonics WAV，可选注入空间元数据。

    progress: 可选回调 progress(fraction, message)，fraction ∈ [0,1]。
    """
    if shutil.which("ffmpeg") is None:
        raise RuntimeError("找不到 ffmpeg，请确保它在 PATH 中")
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
    ]
    if progress is not None:
        cmd += ["-progress", "pipe:1", "-nostats"]
    cmd += [
        "-i", str(video), "-i", str(wav),
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "copy",
    ]
    if codec == "opus":
        cmd += ["-c:a", "libopus", "-b:a", bitrate]
    else:
        cmd += ["-c:a", "aac", "-b:a", bitrate, "-af", "aformat=channel_layouts=4.0"]
    cmd += ["-shortest"]
    if container == "mp4":
        cmd += ["-f", "mp4"]
    else:
        cmd += ["-f", "matroska"]
    cmd.append(str(output))

    if progress is None:
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f"ffmpeg 失败：{proc.stderr.strip()[-1200:]}")
    else:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, encoding="utf-8", errors="replace")
        last_err = []
        for line in proc.stdout:
            line = line.strip()
            if line.startswith("out_time_ms="):
                try:
                    us = int(line.split("=", 1)[1])
                    sec = us / 1_000_000.0
                    if total_duration > 0:
                        frac = min(0.99, sec / total_duration)
                        progress(frac, f"封装中 {sec:.0f}s / {total_duration:.0f}s")
                except (ValueError, IndexError):
                    pass
            elif "=" not in line and line:
                last_err.append(line)
        proc.stdout.close()
        stderr = proc.stderr.read()
        proc.stderr.close()
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"ffmpeg 失败：{(stderr or ' '.join(last_err)).strip()[-1200:]}")
        progress(1.0, "封装完成")
    result = {"output": str(output), "size": Path(output).stat().st_size,
              "duration": probe_duration(output)}
    if inject and container == "mp4":
        result["metadata"] = inject_spatial_metadata(output)
    return result
