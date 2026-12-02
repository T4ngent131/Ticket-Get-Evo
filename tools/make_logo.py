"""生成项目 Logo：矢量 SVG + 多尺寸 PNG + Windows 图标 ICO。

设计说明
--------
图形 = 「一张票根」+「速度线」+「对勾」：
  · 票根轮廓（圆角矩形 + 两侧半圆缺口）代表"票"
  · 右上到左下的三条斜线是速度线，代表"抢"
  · 中央对勾代表"到手"
配色沿用 GUI 的单强调色：近黑主色 + 一个琥珀色高亮，深底反白版本用于图标。

用法：
    python tools/make_logo.py            # 输出到 assets/
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from PIL import Image, ImageDraw
except ImportError:  # pragma: no cover
    print("需要 Pillow：python -m pip install pillow", file=sys.stderr)
    raise SystemExit(2)

OUT = ROOT / "assets"

INK = (10, 10, 10)
AMBER = (240, 176, 64)
PAPER = (247, 247, 245)
MUTED = (154, 154, 148)

SIZE = 512


def ticket_mask(draw: ImageDraw.ImageDraw, box, radius: int, notch_r: int, fill) -> None:
    """画一张票根：圆角矩形 + 左右两侧的半圆缺口。"""
    x1, y1, x2, y2 = box
    draw.rounded_rectangle([x1, y1, x2, y2], radius=radius, fill=fill)
    cy = (y1 + y2) // 2
    draw.ellipse([x1 - notch_r, cy - notch_r, x1 + notch_r, cy + notch_r], fill=PAPER)
    draw.ellipse([x2 - notch_r, cy - notch_r, x2 + notch_r, cy + notch_r], fill=PAPER)


def draw_logo(size: int = SIZE, *, dark: bool = False, background: bool = True) -> Image.Image:
    """绘制 Logo。

    参数:
        size: 输出边长。
        dark: True 画深底反白版本（用于应用图标）。
        background: 是否填充底色；False 时输出透明背景。
    """
    scale = size / 512
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    def s(value: float) -> int:
        return int(round(value * scale))

    if background:
        draw.rounded_rectangle([0, 0, size - 1, size - 1], radius=s(112), fill=INK)

    ticket_color = PAPER

    # ---- 速度线：放在票根上方，完整露出（三条，由实到虚）
    for index, (x1, y1, x2, y2, color, width) in enumerate(
        (
            (352, 96, 306, 142, AMBER, 13),
            (394, 96, 348, 142, AMBER, 13),
            (436, 96, 390, 142, MUTED, 13),
        )
    ):
        draw.line([(s(x1), s(y1)), (s(x2), s(y2))], fill=color, width=s(width))

    # ---- 票根主体
    box = (s(84), s(168), s(428), s(368))
    radius = s(36)
    draw.rounded_rectangle(box, radius=radius, fill=ticket_color)

    # 左右撕口（用底色抠出半圆）
    notch_r = s(30)
    cy = (box[1] + box[3]) // 2
    if background:
        draw.ellipse([box[0] - notch_r, cy - notch_r, box[0] + notch_r, cy + notch_r], fill=INK)
        draw.ellipse([box[2] - notch_r, cy - notch_r, box[2] + notch_r, cy + notch_r], fill=INK)

    # ---- 撕线（竖向虚线，把票根分成两栏）
    tear_x = s(196)
    tear_y = s(192)
    tear_end = s(344)
    while tear_y < tear_end:
        draw.line([(tear_x, tear_y), (tear_x, tear_y + s(9))], fill=MUTED, width=s(5))
        tear_y += s(20)

    # ---- 对勾（右侧栏）
    draw.line(
        [(s(250), s(268)), (s(294), s(312)), (s(372), s(218))],
        fill=AMBER, width=s(30), joint="curve",
    )

    # ---- 左栏：三条"场次"横线，暗示票面信息
    for index, width_units in enumerate((70, 52, 58)):
        y = s(236 + index * 26)
        draw.line([(s(120), y), (s(120 + width_units), y)], fill=MUTED, width=s(8))

    return image



def build_svg() -> str:
    """输出矢量版本（可无损放大，用于文档/网页）。"""
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" width="512" height="512" role="img" aria-label="个人抢票框架">
  <title>个人抢票框架 · 第二档</title>
  <rect width="512" height="512" rx="112" fill="#0A0A0A"/>
  <g stroke-linecap="round">
    <path d="M330 120 L300 150" stroke="#F0B040" stroke-width="10" opacity="0.9"/>
    <path d="M358 146 L328 176" stroke="#F0B040" stroke-width="10" opacity="0.75"/>
    <path d="M386 172 L356 202" stroke="#9A9A94" stroke-width="10" opacity="0.6"/>
  </g>
  <rect x="96" y="146" width="320" height="220" rx="34" fill="#F7F7F5"/>
  <circle cx="96" cy="256" r="26" fill="#0A0A0A"/>
  <circle cx="416" cy="256" r="26" fill="#0A0A0A"/>
  <g stroke="#9A9A94" stroke-width="4" stroke-linecap="round">
    <path d="M150 256 H162"/><path d="M174 256 H186"/>
    <path d="M198 256 H210"/><path d="M222 256 H234"/>
  </g>
  <path d="M252 256 L292 296 L362 206" fill="none" stroke="#F0B040" stroke-width="26"
        stroke-linecap="round" stroke-linejoin="round"/>
  <g fill="#9A9A94">
    <circle cx="196" cy="408" r="5"/>
    <circle cx="220" cy="408" r="5"/>
    <circle cx="244" cy="408" r="5"/>
  </g>
</svg>
"""


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)

    svg_path = OUT / "logo.svg"
    svg_path.write_text(build_svg(), encoding="utf-8")

    # 主图 + 透明版本
    logo = draw_logo(512)
    logo.save(OUT / "logo.png")
    draw_logo(512, background=False).save(OUT / "logo_transparent.png")

    # 应用图标（多尺寸 ICO）
    icon_images = [draw_logo(size, dark=True).convert("RGBA")
                   for size in (16, 24, 32, 48, 64, 128, 256)]
    ico_path = OUT / "app.ico"
    icon_images[-1].save(ico_path, format="ICO",
                         sizes=[(im.width, im.height) for im in icon_images])

    print(f"SVG : {svg_path}")
    print(f"PNG : {OUT / 'logo.png'}")
    print(f"ICO : {ico_path}  ({len(icon_images)} 个尺寸)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
