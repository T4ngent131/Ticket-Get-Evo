"""生成 Ticket-Get Logo：矢量 SVG + 多尺寸 PNG + Windows 图标 ICO。

设计说明（方案 B · 瑞士几何 T 标）
----------------------------------
- 深色微渐变圆角矩形底（#181816 → #0A0A0A），带极细内高光描边
- 白色圆角票券外框，左右两侧半圆缺口
- 中央建筑感几何字母「T」+ 右下角翡翠绿（#22C55E）状态圆点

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

INK = (10, 10, 10, 255)
WHITE = (255, 255, 255, 255)
EMERALD = (34, 197, 94, 255)

SIZE = 512


def _make_squircle_bg(sz: int) -> Image.Image:
    grad = Image.new("RGBA", (sz, sz), (0, 0, 0, 0))
    px = grad.load()
    c1 = (24, 24, 22)
    c2 = (10, 10, 10)
    for y in range(sz):
        t = y / max(1, sz - 1)
        r = int(c1[0] + (c2[0] - c1[0]) * t)
        g = int(c1[1] + (c2[1] - c1[1]) * t)
        b = int(c1[2] + (c2[2] - c1[2]) * t)
        for x in range(sz):
            px[x, y] = (r, g, b, 255)
    mask = Image.new("L", (sz, sz), 0)
    md = ImageDraw.Draw(mask)
    rad = int(sz * 0.23)
    md.rounded_rectangle([0, 0, sz - 1, sz - 1], radius=rad, fill=255)
    out = Image.new("RGBA", (sz, sz), (0, 0, 0, 0))
    out.paste(grad, (0, 0), mask)

    rim = Image.new("RGBA", (sz, sz), (0, 0, 0, 0))
    rd = ImageDraw.Draw(rim)
    rd.rounded_rectangle(
        [2, 2, sz - 3, sz - 3],
        radius=max(4, rad - 2),
        outline=(255, 255, 255, 26),
        width=max(2, sz // 128),
    )
    return Image.alpha_composite(out, rim)


def draw_logo(size: int = SIZE, *, dark: bool = False, background: bool = True) -> Image.Image:
    """绘制 Ticket-Get Logo（2x 超采样抗锯齿）。"""
    S = max(512, size * 2)

    def s(value: float) -> int:
        return int(round(value * S / 512))

    if background:
        base = _make_squircle_bg(S)
        fg = WHITE
    else:
        base = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        fg = INK

    mark = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    fd = ImageDraw.Draw(mark)

    x1, y1, x2, y2 = s(92), s(112), s(420), s(400)
    fd.rounded_rectangle([x1, y1, x2, y2], radius=s(44), outline=fg, width=s(26))

    cy = (y1 + y2) // 2
    nr = s(30)
    fd.ellipse([x1 - nr + s(8), cy - nr, x1 + nr + s(8), cy + nr], fill=(0, 0, 0, 0))
    fd.ellipse([x2 - nr - s(8), cy - nr, x2 + nr - s(8), cy + nr], fill=(0, 0, 0, 0))

    # 几何 T
    fd.rounded_rectangle([s(164), s(182), s(348), s(222)], radius=s(12), fill=fg)
    fd.rounded_rectangle([s(236), s(182), s(276), s(338)], radius=s(12), fill=fg)

    # 翡翠绿状态圆点
    r = s(22)
    fd.ellipse([s(334) - r, s(316) - r, s(334) + r, s(316) + r], fill=EMERALD)

    out = Image.alpha_composite(base, mark)
    return out.resize((size, size), Image.Resampling.LANCZOS)


def build_svg() -> str:
    """输出矢量版本（可无损放大，用于文档/网页）。"""
    return """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" width="512" height="512" role="img" aria-label="Ticket-Get">
  <title>Ticket-Get</title>
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#181816"/>
      <stop offset="100%" stop-color="#0A0A0A"/>
    </linearGradient>
    <mask id="ticket-notches">
      <rect width="512" height="512" fill="white"/>
      <circle cx="100" cy="256" r="30" fill="black"/>
      <circle cx="412" cy="256" r="30" fill="black"/>
    </mask>
  </defs>
  <rect width="512" height="512" rx="118" fill="url(#bg)"/>
  <rect x="2" y="2" width="508" height="508" rx="116" fill="none" stroke="#FFFFFF" stroke-opacity="0.1" stroke-width="4"/>
  <rect x="92" y="112" width="328" height="288" rx="44" fill="none" stroke="#FFFFFF" stroke-width="26" mask="url(#ticket-notches)"/>
  <rect x="164" y="182" width="184" height="40" rx="12" fill="#FFFFFF"/>
  <rect x="236" y="182" width="40" height="156" rx="12" fill="#FFFFFF"/>
  <circle cx="334" cy="316" r="22" fill="#22C55E"/>
</svg>
"""


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)

    svg_path = OUT / "logo.svg"
    svg_path.write_text(build_svg(), encoding="utf-8")

    draw_logo(512).save(OUT / "logo.png")
    draw_logo(36).save(OUT / "logo_36.png")
    draw_logo(512, background=False).save(OUT / "logo_transparent.png")

    icon_images = [
        draw_logo(size, dark=True).convert("RGBA")
        for size in (16, 24, 32, 48, 64, 128, 256)
    ]
    ico_path = OUT / "app.ico"
    icon_images[-1].save(ico_path, format="ICO", append_images=icon_images[:-1])

    print(f"SVG : {svg_path}")
    print(f"PNG : {OUT / 'logo.png'} (+ logo_36.png)")
    print(f"ICO : {ico_path} ({len(icon_images)} 个尺寸)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
