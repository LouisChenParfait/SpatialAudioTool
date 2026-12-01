"""生成不变形的方形应用图标：等比缩放 + 居中留白，绝不拉伸标志。"""
from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "design" / "assets" / "brand-mark.png"
OUT = ROOT / "design"
WEB_ASSETS = ROOT / "webui" / "static" / "assets"


def make(size: int) -> Image.Image:
    mark = Image.open(SRC).convert("RGBA")
    # 等比缩放，长边占 74%，避免贴边
    scale = min(size * 0.74 / mark.width, size * 0.74 / mark.height)
    m = mark.resize((round(mark.width * scale), round(mark.height * scale)),
                    Image.Resampling.LANCZOS)
    bg = Image.new("RGBA", (size, size), (14, 15, 19, 255))
    d = ImageDraw.Draw(bg)
    r = max(4, size // 10)
    d.rounded_rectangle((0, 0, size - 1, size - 1), radius=r, fill=(18, 20, 26, 255))
    # 轻微暖色光晕
    glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((size * 0.12, size * 0.12, size * 0.88, size * 0.88),
               fill=(217, 75, 0, 26))
    bg = Image.alpha_composite(bg, glow)
    bg.alpha_composite(m, ((size - m.width) // 2, (size - m.height) // 2))
    return bg.convert("RGB")


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    WEB_ASSETS.mkdir(parents=True, exist_ok=True)
    big = make(512)
    big.save(OUT / "appicon_512.png")
    make(256).save(OUT / "appicon_256.png")
    make(64).save(WEB_ASSETS / "favicon.png")
    big.save(OUT / "appicon.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("icons ok")
