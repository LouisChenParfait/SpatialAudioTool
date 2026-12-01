"""修复已生成 MP4 的 sa3d 空间元数据（无需重新编码视频）。

用法：
    python repair_spatial.py "H:/path/to/xxx_SPATIAL_AMBIX_4.mp4"
    python repair_spatial.py 文件1.mp4 文件2.mp4 ...

旧版工具生成的 sa3d box 只有 13 字节的占位内容，播放器解析失败会当成
普通多声道处理。本脚本把 moov 里的 sa3d 替换为符合 Google Spatial Audio
RFC 的完整 36 字节版本（ACN/SN3D 一阶四声道）。只改 moov，不碰 mdat，
因此视频画面和音频数据完全不变，秒级完成。
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from core.mux import Box, _parse_boxes, _find, CONTAINERS, make_sa3d_box, make_gvhd_box


def repair(path: str | Path) -> dict:
    path = Path(path)
    data = path.read_bytes()
    top = _parse_boxes(data, 0, len(data))
    moov = _find(top, "moov")
    if moov is None:
        raise ValueError("找不到 moov box")
    mdat = _find(top, "mdat")
    if mdat is not None and moov.start < mdat.start:
        raise ValueError("moov 在 mdat 之前，就地修改会破坏 chunk offset；请用不带 faststart 的文件")
    if moov.children is None:
        raise ValueError("moov 解析失败")

    sa3d_old = None
    audio_entry = None
    for trak in moov.children:
        if trak.type != "trak" or trak.children is None:
            continue
        mdia = _find(trak.children, "mdia")
        if mdia is None or mdia.children is None:
            continue
        hdlr = _find(mdia.children, "hdlr")
        if hdlr is None or hdlr.raw[16:20].decode("latin1", errors="ignore") != "soun":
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
            if audio_entry.children is not None:
                sa3d_old = _find(audio_entry.children, "sa3d")
            break

    if audio_entry is None:
        raise ValueError("找不到音频 sample entry")

    old_size = sa3d_old.size if sa3d_old is not None else None
    new_sa3d = make_sa3d_box()
    replaced = False
    if sa3d_old is not None and audio_entry.children is not None:
        idx = audio_entry.children.index(sa3d_old)
        audio_entry.children[idx] = new_sa3d
        replaced = True
    elif b"sa3d" in audio_entry.raw:
        # 子 box 解析失败但原始字节里有 sa3d：粗暴定位并替换 13 字节旧 box
        pos = audio_entry.raw.find(b"sa3d")
        start = pos - 4  # 指向 size 字段
        old_len = struct.unpack(">I", audio_entry.raw[start:start + 4])[0]
        audio_entry.raw = audio_entry.raw[:start] + new_sa3d.raw + audio_entry.raw[start + old_len:]
        audio_entry.size = len(audio_entry.raw)
        replaced = True
    else:
        if audio_entry.children is None:
            raise ValueError("音频 sample entry 内部结构无法解析，无法插入 sa3d")
        audio_entry.children.append(new_sa3d)
        replaced = True

    # 确保 gvhd 存在
    gvhd_added = False
    udta = _find(moov.children, "udta")
    if udta is None:
        moov.children.append(Box("udta", 0, 0, 8, children=[make_gvhd_box()]))
        gvhd_added = True
    elif udta.children is not None and _find(udta.children, "gvhd") is None:
        udta.children.append(make_gvhd_box())
        gvhd_added = True

    new_moov = moov.serialize()
    patched = data[:moov.start] + new_moov + data[moov.start + moov.size:]
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(patched)
    tmp.replace(path)
    return {"path": str(path), "old_sa3d_size": old_size,
            "new_sa3d_size": new_sa3d.size, "replaced": replaced,
            "gvhd_added": gvhd_added, "moov_bytes": len(new_moov)}


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    for arg in sys.argv[1:]:
        p = Path(arg)
        if not p.is_file():
            print(f"跳过（文件不存在）：{p}")
            continue
        try:
            info = repair(p)
            print(f"已修复：{info['path']}")
            print(f"  sa3d: {info['old_sa3d_size']} -> {info['new_sa3d_size']} 字节"
                  f"（替换={info['replaced']}），gvhd新增={info['gvhd_added']}")
        except Exception as e:
            print(f"修复失败：{p} -> {e}")


if __name__ == "__main__":
    main()
