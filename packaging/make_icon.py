# -*- coding: utf-8 -*-
"""生成桌面版应用图标（assets/app.ico、assets/app.icns 与 assets/app-icon.png）。"""

from __future__ import annotations

import os
from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(ROOT, "assets")
os.makedirs(ASSETS, exist_ok=True)

SIZE = 1024


def pick_font(size: int) -> ImageFont.FreeTypeFont:
    candidates = (
        r"C:\Windows\Fonts\simsun.ttc",
        r"C:\Windows\Fonts\STZHONGS.TTF",
        r"C:\Windows\Fonts\msyhbd.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/System/Library/Fonts/Supplemental/Songti.ttc",
        "/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc",
    )
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def make_base() -> Image.Image:
    img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    # 深绿渐变圆角底
    grad = Image.new("RGB", (SIZE, SIZE))
    px = grad.load()
    c1 = (27, 82, 64)
    c2 = (12, 45, 34)
    for y in range(SIZE):
        for x in range(SIZE):
            t = (x * 0.35 + y * 0.65) / SIZE
            px[x, y] = (
                int(c1[0] + (c2[0] - c1[0]) * t),
                int(c1[1] + (c2[1] - c1[1]) * t),
                int(c1[2] + (c2[2] - c1[2]) * t),
            )
    mask = Image.new("L", (SIZE, SIZE), 0)
    ImageDraw.Draw(mask).rounded_rectangle((24, 24, SIZE - 24, SIZE - 24), radius=224, fill=255)
    img.paste(grad, (0, 0), mask)

    draw = ImageDraw.Draw(img)
    # 金线内框与圆环
    draw.rounded_rectangle((50, 50, SIZE - 50, SIZE - 50), radius=202, outline=(201, 160, 84, 150), width=10)
    draw.ellipse((196, 196, SIZE - 196, SIZE - 196), outline=(214, 172, 88, 120), width=9)

    # 中央 “息” 字
    font = pick_font(590)
    bbox = draw.textbbox((0, 0), "息", font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    tx = (SIZE - tw) / 2 - bbox[0]
    ty = (SIZE - th) / 2 - bbox[1] - 12
    # 轻微阴影
    draw.text((tx + 8, ty + 12), "息", font=font, fill=(6, 24, 18, 120))
    draw.text((tx, ty), "息", font=font, fill=(246, 235, 208))

    # 右下角金色圆点点缀
    draw.ellipse((746, 730, 830, 814), fill=(213, 165, 74))
    return img


def write_android_icons(base: Image.Image) -> None:
    res_dir = os.path.join(ROOT, "android", "app", "src", "main", "res")
    sizes = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}
    for density, size in sizes.items():
        folder = os.path.join(res_dir, f"mipmap-{density}")
        os.makedirs(folder, exist_ok=True)
        base.resize((size, size), Image.LANCZOS).save(os.path.join(folder, "ic_launcher.png"))


def main():
    base = make_base()
    base.resize((512, 512), Image.LANCZOS).save(os.path.join(ASSETS, "app-icon.png"))
    sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    base.save(os.path.join(ASSETS, "app.ico"), format="ICO", sizes=sizes)
    base.save(os.path.join(ASSETS, "app.icns"), format="ICNS")
    base.resize((256, 256), Image.LANCZOS).save(os.path.join(ASSETS, "app-preview.png"))
    write_android_icons(base)
    print("icon written:", os.path.join(ASSETS, "app.ico"), os.path.join(ASSETS, "app.icns"), "android mipmaps")


if __name__ == "__main__":
    main()
