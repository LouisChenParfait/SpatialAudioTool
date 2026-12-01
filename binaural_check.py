"""FOA (AmbiX ACN/SN3D) -> 双耳立体声 验证解码器。

用途
----
在本地用普通立体声耳机，直接验证 SpatialAudioTool 生成的 4 声道声场
方向是否正确 —— 不依赖播放器是否支持 Ambisonics。

原理
----
1) 把 FOA (W,Y,Z,X) 解码到球面上一组虚拟扬声器；
2) 每个虚拟扬声器用简化的 ITD(时间差) + ILD(音量差) HRTF 合成左右耳。

这是"方向验证"用的简化解码，不是物理精确的 HRTF 渲染，但足以判断
"左前方的声源是否真的在左耳更响、更早到达"。

用法
----
  python binaural_check.py 输入.mp4 [输出.wav]
  python binaural_check.py 输入.wav [输出.wav]
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf


def frac_delay(x: np.ndarray, d: float) -> np.ndarray:
    """分数样本延迟，d>0 表示延后。边界补零。"""
    n = len(x)
    idx = np.arange(n, dtype=np.float64) - d
    i0 = np.floor(idx).astype(np.int64)
    frac = idx - i0
    out = np.zeros(n, dtype=np.float64)
    m0 = (i0 >= 0) & (i0 < n)
    m1 = (i0 + 1 >= 0) & (i0 + 1 < n)
    out[m0] += x[i0[m0]] * (1.0 - frac[m0])
    out[m1] += x[i0[m1] + 1] * frac[m1]
    return out


def load_foa(path: Path) -> tuple[np.ndarray, int]:
    """读取 4 声道 FOA 数据。MP4 走 ffmpeg 解码为 f32le。"""
    if path.suffix.lower() in (".mp4", ".mkv", ".mov", ".m4v"):
        with tempfile.TemporaryDirectory() as td:
            raw = Path(td) / "a.raw"
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-i", str(path),
                 "-map", "0:a:0", "-ac", "4", "-ar", "48000",
                 "-f", "f32le", str(raw)],
                check=True,
            )
            data = np.fromfile(raw, dtype="<f4").astype(np.float64)
        return data.reshape(-1, 4), 48000
    data, sr = sf.read(str(path), always_2d=True)
    if data.shape[1] != 4:
        raise ValueError(f"需要 4 声道 FOA 文件，实际 {data.shape[1]} 声道")
    return data.astype(np.float64), sr


def decode_binaural(foa: np.ndarray, sr: int) -> tuple[np.ndarray, np.ndarray]:
    """FOA -> (左耳, 右耳)。返回两个一维数组。"""
    w = foa[:, 0]
    y = foa[:, 1]  # ACN1 = 左 (+az)
    z = foa[:, 2]  # ACN2 = 上
    x = foa[:, 3]  # ACN3 = 前

    # 虚拟扬声器：水平面每 15°，另加上下各一圈
    dirs = [(az, 0) for az in range(-180, 180, 15)]
    for el in (-50, 50):
        dirs += [(az, el) for az in range(-180, 180, 30)]
    n = len(dirs)

    left = np.zeros(len(w), dtype=np.float64)
    right = np.zeros(len(w), dtype=np.float64)
    max_itd = 0.00065 * sr  # 最大耳间时间差约 0.65 ms（换算成样本）

    for az, el in dirs:
        a = np.deg2rad(az)
        e = np.deg2rad(el)
        # FOA 虚拟扬声器解码（SN3D，实值全向 + 三个 8 字形）
        g = (w
             + y * (np.cos(e) * np.sin(a))
             + z * np.sin(e)
             + x * (np.cos(e) * np.cos(a))) / n

        s = np.sin(a) * np.cos(e)   # >0 表示声源在左
        d = max_itd * s             # 左耳提前、右耳延后
        il = 1.0 + 0.75 * s         # 左耳更响
        ir = 1.0 - 0.75 * s
        il = max(0.15, il)
        ir = max(0.15, ir)

        left += frac_delay(g, -d) * il
        right += frac_delay(g, d) * ir

    # 峰值归一化，留 1 dB 余量
    peak = max(np.max(np.abs(left)), np.max(np.abs(right)), 1e-9)
    scale = 0.89 / peak
    return left * scale, right * scale


def main() -> None:
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(0)
    src = Path(sys.argv[1]).resolve()
    if not src.is_file():
        print(f"找不到输入文件：{src}")
        sys.exit(1)
    if len(sys.argv) >= 3:
        dst = Path(sys.argv[2]).resolve()
    else:
        dst = src.with_name(src.stem + "_BINAURAL.wav")

    foa, sr = load_foa(src)
    left, right = decode_binaural(foa, sr)
    stereo = np.stack([left, right], axis=1)
    sf.write(str(dst), stereo, sr, subtype="PCM_16")

    # 数值报告：左右耳能量差 + 主声源方向估计
    lr = np.sqrt(np.mean(left ** 2))
    rr = np.sqrt(np.mean(right ** 2))
    w, y, z, x = (foa[:, i] for i in range(4))
    mag = np.sqrt(np.mean(x ** 2) + np.mean(y ** 2) + np.mean(z ** 2))
    az = np.degrees(np.arctan2(np.mean(y * w), np.mean(x * w))) if mag > 0 else 0.0
    el = np.degrees(np.arcsin(np.clip(np.mean(z * w) / (np.mean(w * w) + 1e-12), -1, 1)))
    print(f"输入      : {src}")
    print(f"输出      : {dst}")
    print(f"采样率    : {sr} Hz, 时长 {len(foa)/sr:.2f}s")
    print(f"左耳 RMS  : {lr:.5f}")
    print(f"右耳 RMS  : {rr:.5f}")
    print(f"声源方向  : az={az:+.0f}° el={el:+.0f}°")
    print("戴立体声耳机试听：声源应出现在上述方向。")


if __name__ == "__main__":
    main()
