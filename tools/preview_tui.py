"""把 TUI 的真实画面渲染成 PNG 预览图（开发工具，运行抢票不需要它）。

用法：
    python tools/preview_tui.py                 # 生成 docs/preview_*.png
    python tools/preview_tui.py --out preview   # 指定输出目录

原理：调用 tui/views.py 里真正的渲染函数拿到一屏字符（含 ANSI 颜色），
再用 Pillow 按「等宽网格 + 中文双宽」逐字符画出来。所以图上看到的就是程序真实输出，
不是手绘示意图。依赖：Pillow（仅此脚本需要）。
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tui import ansi
from tui.state import LogLine, RunSnapshot

try:  # 预览图专用依赖，缺失时给出可读提示
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # pragma: no cover
    print("需要 Pillow 才能生成预览图：python -m pip install pillow", file=sys.stderr)
    raise SystemExit(2)

# ---------------------------------------------------------------- 配色（接近 Windows Terminal Campbell）
THEME = {
    "bg": (12, 12, 12),
    "fg": (204, 204, 204),
    "black": (12, 12, 12),
    "red": (231, 72, 86),
    "green": (22, 198, 12),
    "yellow": (249, 241, 165),
    "blue": (59, 120, 255),
    "magenta": (180, 0, 158),
    "cyan": (97, 214, 214),
    "white": (242, 242, 242),
    "gray": (118, 118, 118),
}

FG_CODES = {
    "30": "black", "31": "red", "32": "green", "33": "yellow",
    "34": "blue", "35": "magenta", "36": "cyan", "37": "white",
    "90": "gray", "91": "red", "92": "green", "93": "yellow",
    "94": "blue", "95": "magenta", "96": "cyan", "97": "white",
}
BG_CODES = {
    "40": "black", "41": "red", "42": "green", "43": "yellow",
    "44": "blue", "45": "magenta", "46": "cyan", "47": "white",
    "100": "gray", "101": "red", "102": "green", "103": "yellow",
    "104": "blue", "105": "magenta", "106": "cyan", "107": "white",
}

WINDOW_BG = (30, 30, 30)
WINDOW_EDGE = (58, 58, 58)
TITLE_BG = (38, 38, 38)
DOT_COLORS = [(255, 95, 86), (255, 189, 46), (39, 201, 63)]

MONO = "C:/Windows/Fonts/consola.ttf"
MONO_BOLD = "C:/Windows/Fonts/consolab.ttf"
CJK = "C:/Windows/Fonts/msyh.ttc"
CJK_BOLD = "C:/Windows/Fonts/msyhbd.ttc"
SYMBOL = "C:/Windows/Fonts/seguisym.ttf"


@dataclass
class Style:
    fg: str = "fg"
    bg: str | None = None
    bold: bool = False
    dim: bool = False


@dataclass
class Cell:
    ch: str
    style: Style


def parse_ansi_line(line: str) -> list[Cell]:
    """把一行带 ANSI 的字符串解析成逐字符 + 样式。"""
    cells: list[Cell] = []
    style = Style()
    index = 0
    length = len(line)
    while index < length:
        ch = line[index]
        if ch == "\x1b":
            start = index
            index += 1
            while index < length and line[index] not in "mKHFJ":
                index += 1
            code = line[start : index + 1]
            index += 1
            if code.endswith("m") and code.startswith("\x1b["):
                params = code[2:-1]
                apply_sgr(params, style)
            continue
        cells.append(Cell(ch, Style(style.fg, style.bg, style.bold, style.dim)))
        index += 1
    return cells


def apply_sgr(params: str, style: Style) -> None:
    """解析 SGR 参数并就地修改样式。"""
    if params in ("", "0"):
        style.fg, style.bg, style.bold, style.dim = "fg", None, False, False
        return
    for part in params.split(";"):
        if part == "0":
            style.fg, style.bg, style.bold, style.dim = "fg", None, False, False
        elif part == "1":
            style.bold = True
        elif part == "2":
            style.dim = True
        elif part in FG_CODES:
            style.fg = FG_CODES[part]
        elif part in BG_CODES:
            style.bg = BG_CODES[part]
        elif part == "39":
            style.fg = "fg"
        elif part == "49":
            style.bg = None


@dataclass
class Fonts:
    mono: ImageFont.FreeTypeFont
    mono_bold: ImageFont.FreeTypeFont
    cjk: ImageFont.FreeTypeFont
    cjk_bold: ImageFont.FreeTypeFont
    symbol: ImageFont.FreeTypeFont


def load_fonts(size: int) -> Fonts:
    """按字号加载等宽/中文字体；缺失时退回可用字体。"""
    def pick(*paths: str) -> ImageFont.FreeTypeFont:
        for path in paths:
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
        return ImageFont.load_default()

    cjk_size = max(8, round(size * 1.06))
    return Fonts(
        mono=pick(MONO, "C:/Windows/Fonts/lucon.ttf"),
        mono_bold=pick(MONO_BOLD, MONO, "C:/Windows/Fonts/lucon.ttf"),
        cjk=pick(CJK, "C:/Windows/Fonts/simsun.ttc"),
        cjk_bold=pick(CJK_BOLD, CJK, "C:/Windows/Fonts/simsun.ttc"),
        symbol=pick(SYMBOL, CJK),
    )


def measure_cell(fonts: Fonts) -> tuple[int, int]:
    """量出单字符格的宽高（高度留足中文字形，避免行间挤压）。"""
    probe = fonts.mono.getlength("M")
    cell_w = max(6, int(round(probe)))
    ascent, descent = fonts.mono.getmetrics()
    cell_h = max(10, int(round((ascent + descent) * 1.22)))
    return cell_w, cell_h


def vertical_offset(font: ImageFont.FreeTypeFont, probe: str, cell_h: int) -> int:
    """把字形垂直居中到单元格里时需要的 y 偏移。"""
    try:
        left, top, right, bottom = font.getbbox(probe)
    except Exception:
        return 0
    glyph_h = bottom - top
    return int(round((cell_h - glyph_h) / 2 - top))


def is_wide(ch: str) -> bool:
    return ansi.char_width(ch) == 2


def font_for(ch: str, style: Style, fonts: Fonts) -> tuple[ImageFont.FreeTypeFont, int]:
    """按字符类型与样式挑字体，并给出该字体在单元格内的垂直偏移。"""
    offsets = getattr(fonts, "offsets", {})
    if is_wide(ch):
        key = "cjk_bold" if style.bold else "cjk"
        return getattr(fonts, key), offsets.get(key, 0)
    # 圆点/箭头/制表符等符号：Consolas 缺字时退回 Segoe UI Symbol
    if ord(ch) > 0x2100:
        return fonts.symbol, offsets.get("symbol", 0)
    key = "mono_bold" if style.bold else "mono"
    return getattr(fonts, key), offsets.get(key, 0)


def draw_terminal(lines: list[str], *, cell_pad: int = 2, font_size: int = 15, title: str = "") -> Image.Image:
    """把一屏字符渲染成带窗口边框的终端图片。"""
    fonts = load_fonts(font_size)
    cell_w, cell_h = measure_cell(fonts)
    # 每种字体在单元格里的垂直基线偏移（中文和等宽字体度量不同，必须分开算）
    offsets = {
        "mono": vertical_offset(fonts.mono, "Mg", cell_h),
        "mono_bold": vertical_offset(fonts.mono_bold, "Mg", cell_h),
        "cjk": vertical_offset(fonts.cjk, "中书", cell_h),
        "cjk_bold": vertical_offset(fonts.cjk_bold, "中书", cell_h),
        "symbol": vertical_offset(fonts.symbol, "●", cell_h),
    }
    fonts.offsets = offsets  # type: ignore[attr-defined]
    cols = max((ansi.visible_width(line) for line in lines), default=80)
    rows = len(lines)

    content_w = cols * cell_w + cell_pad * 2
    content_h = rows * cell_h + cell_pad * 2
    title_h = 30 if title else 0
    margin = 14

    image = Image.new("RGB", (content_w + margin * 2, content_h + margin * 2 + title_h), (20, 20, 22))
    draw = ImageDraw.Draw(image)

    # 窗口阴影
    shadow = Image.new("RGBA", image.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle(
        [margin - 2, margin + 2, image.width - margin + 2, image.height - margin + 4],
        radius=10, fill=(0, 0, 0, 110),
    )
    image = Image.alpha_composite(image.convert("RGBA"), shadow).convert("RGB")
    draw = ImageDraw.Draw(image)

    # 窗口主体
    draw.rounded_rectangle(
        [margin, margin, image.width - margin, image.height - margin],
        radius=10, fill=WINDOW_BG, outline=WINDOW_EDGE,
    )

    # 标题栏
    if title:
        draw.rounded_rectangle(
            [margin, margin, image.width - margin, margin + title_h],
            radius=10, fill=TITLE_BG,
        )
        draw.rectangle([margin, margin + title_h - 10, image.width - margin, margin + title_h], fill=TITLE_BG)
        for index, color in enumerate(DOT_COLORS):
            cx = margin + 20 + index * 20
            cy = margin + title_h // 2
            draw.ellipse([cx - 6, cy - 6, cx + 6, cy + 6], fill=color)
        # 标题可能含中文，逐字符按类型选字体并居中绘制
        title_cells: list[tuple[str, ImageFont.FreeTypeFont]] = []
        for ch in title:
            font = fonts.cjk if is_wide(ch) else fonts.mono
            title_cells.append((ch, font))
        text_w = sum(draw.textlength(ch, font=font) for ch, font in title_cells)
        cursor = (image.width - text_w) / 2
        for ch, font in title_cells:
            draw.text((cursor, margin + 7), ch, font=font, fill=(176, 176, 176))
            cursor += draw.textlength(ch, font=font)

    # 终端内容底色
    term_top = margin + title_h
    draw.rectangle(
        [margin + 1, term_top, image.width - margin - 1, image.height - margin - 1],
        fill=THEME["bg"],
    )

    origin_x = margin + cell_pad
    origin_y = term_top + cell_pad

    for row, line in enumerate(lines):
        cells = parse_ansi_line(line)
        col = 0
        y = origin_y + row * cell_h
        for cell in cells:
            ch = cell.ch
            if ch in ("\r", "\n"):
                continue
            width_cols = 2 if is_wide(ch) else 1
            x = origin_x + col * cell_w
            style = cell.style
            fg = THEME.get(style.fg, THEME["fg"])
            if style.dim:
                fg = tuple(int(c * 0.62) for c in fg)
            bg = THEME.get(style.bg, None) if style.bg else None
            if bg:
                draw.rectangle([x, y, x + width_cols * cell_w - 1, y + cell_h - 1], fill=bg)
            if ch.strip():
                font, dy = font_for(ch, style, fonts)
                draw.text((x, y + dy), ch, font=font, fill=fg)
            col += width_cols

    return image


# ---------------------------------------------------------------- 场景数据
def scene_frame(kind: str):
    """构造几种典型界面状态（用的是真实 RunSnapshot / LogLine 数据结构）。"""
    import logging

    from core.config_loader import load_config
    from tui import views

    quiet = logging.getLogger("ticketbot.config")
    quiet.addHandler(logging.NullHandler())
    quiet.propagate = False
    quiet.disabled = True
    cfg = load_config(ROOT / "config" / "shows" / "example.yaml")

    if kind == "idle":
        snap = RunSnapshot(state="IDLE", phase="空闲")
        logs: list[LogLine] = []
        return views.render_frame(112, 30, snap, cfg, logs, 0, False, True, "example.yaml", ""), "空闲"

    if kind == "running":
        snap = RunSnapshot(
            state="SELECT_VIEWER", phase="勾观演人", running=True, chain_ms=1128,
            risk_count=1, attempts=2,
            steps=[
                ("READY", 14, "detail_page_ok"),
                ("WAITING", 0, "sale_time_reached"),
                ("BUYING", 545, "attempt=2 clicked"),
                ("SELECT_SESSION", 38, "session=2026-01-10 周六 19:30"),
                ("SELECT_PRICE", 41, "price=680"),
                ("CONFIRM", 459, "confirmed"),
            ],
        )
        logs = [
            LogLine("19:29:58", "INFO", "precheck", "[PASS] 1. 设备已连接 — serial=8HXPM1903001234"),
            LogLine("19:29:58", "INFO", "precheck", "[PASS] 2. 大麦已安装 — cn.damai"),
            LogLine("19:29:58", "INFO", "precheck", "[PASS] 3. 大麦停在目标演出详情页 — 关键字「示例歌手」已出现"),
            LogLine("19:29:59", "WARNING", "precheck", "[WARN] 5. 场次/票档文字可见 — 未开售时收起，开票前请手动展开确认"),
            LogLine("19:29:59", "INFO", "precheck", "自检完成：8 项，FAIL 0 项，WARN 1 项"),
            LogLine("19:30:00", "INFO", "flow", "--> READY"),
            LogLine("19:30:00", "INFO", "flow", "--> WAITING"),
            LogLine("19:30:00", "INFO", "flow", "距开票还有 60 秒，保持待命"),
            LogLine("19:30:00", "INFO", "flow", "进入预热窗口（开票前 60 秒），执行预热检查"),
            LogLine("19:30:00", "INFO", "flow", "已到触发时刻（开票前 200 ms），立即进入抢票"),
            LogLine("19:30:00", "INFO", "flow", "--> BUYING"),
            LogLine("19:30:00", "WARNING", "flow", "风控标记命中「请稍后再试」，累计 1/3 次"),
            LogLine("19:30:01", "INFO", "flow", "BUYING 完成 ok=True (+545ms) attempt=2 clicked"),
            LogLine("19:30:01", "INFO", "flow", "--> SELECT_SESSION"),
            LogLine("19:30:01", "INFO", "flow", "已选场次：2026-01-10 周六 19:30"),
            LogLine("19:30:01", "INFO", "flow", "--> SELECT_PRICE"),
            LogLine("19:30:01", "INFO", "flow", "已选票档：680"),
            LogLine("19:30:01", "INFO", "flow", "--> CONFIRM"),
            LogLine("19:30:02", "INFO", "flow", "CONFIRM 完成 ok=True (+459ms) confirmed"),
            LogLine("19:30:02", "INFO", "flow", "--> SELECT_VIEWER"),
            LogLine("19:30:02", "INFO", "flow", "勾选观演人：张三"),
            LogLine("19:30:02", "INFO", "flow", "勾选观演人：李四"),
        ]
        return views.render_frame(112, 30, snap, cfg, logs, 0, False, True, "example.yaml", ""), "抢票中"

    if kind == "takeover":
        snap = RunSnapshot(
            state="SUBMIT", phase="提交订单", running=True, chain_ms=2380,
            risk_count=0, attempts=1, waiting_for_human=True, takeover_reason="slider",
            steps=[
                ("READY", 14, "detail_page_ok"), ("WAITING", 0, "sale_time_reached"),
                ("BUYING", 512, "attempt=1 clicked"), ("SELECT_SESSION", 38, "session=2026-01-10 周六 19:30"),
                ("SELECT_PRICE", 44, "price=680"), ("CONFIRM", 468, "confirmed"),
                ("SELECT_VIEWER", 501, "viewers=2"),
            ],
        )
        logs = [
            LogLine("19:30:01", "INFO", "flow", "--> SELECT_VIEWER"),
            LogLine("19:30:02", "INFO", "flow", "SELECT_VIEWER 完成 ok=True (+501ms) viewers=2"),
            LogLine("19:30:02", "INFO", "flow", "--> SUBMIT"),
            LogLine("19:30:03", "WARNING", "flow", "转人工接管（slider）提交后出现滑块验证"),
            LogLine("19:30:03", "WARNING", "takeover", "需要人工接管（slider）：出现滑块/安全验证：请手动拖动滑块完成验证"),
            LogLine("19:30:03", "RESULT", "takeover", "TAKEOVER SLIDER — 脚本已暂停自动操作，等待人工处理"),
        ]
        return views.render_frame(112, 30, snap, cfg, logs, 0, False, True, "example.yaml", ""), "人工接管"

    if kind == "success":
        snap = RunSnapshot(
            state="SUCCESS", phase="成功：请立刻手动付款", running=False, finished=True, exit_code=0,
            chain_ms=2386, risk_count=0, attempts=1,
            steps=[
                ("READY", 14, "detail_page_ok"), ("WAITING", 0, "sale_time_reached"),
                ("BUYING", 512, "attempt=1 clicked"), ("SELECT_SESSION", 38, "session=2026-01-10 周六 19:30"),
                ("SELECT_PRICE", 44, "price=680"), ("CONFIRM", 468, "confirmed"),
                ("SELECT_VIEWER", 501, "viewers=2"), ("SUBMIT", 823, "payment_page"),
                ("SUCCESS", 0, "payment_page"),
            ],
        )
        logs = [
            LogLine("19:30:02", "INFO", "flow", "--> SUBMIT"),
            LogLine("19:30:03", "INFO", "flow", "SUBMIT 完成 ok=True (+823ms) payment_page"),
            LogLine("19:30:03", "RESULT", "flow", "SUCCESS 已进入待付款页，脚本停止，请立即手动付款"),
            LogLine("19:30:03", "INFO", "flow", "成功截图：logs/示例歌手巡演-广州站_20260110_193003_success.png"),
            LogLine("19:30:03", "RESULT", "runner", "SUCCESS 已到待付款页，请立即手动付款"),
        ]
        return views.render_frame(112, 30, snap, cfg, logs, 0, False, True, "example.yaml", "任务完成（退出码 0）"), "抢票成功"

    if kind == "help":
        snap = RunSnapshot(state="IDLE", phase="空闲")
        return views.render_frame(112, 30, snap, cfg, [], 0, False, True, "example.yaml", "", help_visible=True), "快捷键帮助"

    raise ValueError(kind)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成 TUI 预览图")
    parser.add_argument("--out", default="docs", help="输出目录，默认 docs/")
    parser.add_argument("--font-size", type=int, default=15, help="等宽字号，默认 15")
    args = parser.parse_args(argv)

    out_dir = Path(args.out)
    if not out_dir.is_absolute():
        out_dir = ROOT / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    titles = {
        "idle": "python -m tui --mock  ·  待机",
        "running": "python -m tui --mock  ·  抢票中",
        "takeover": "python -m tui --mock  ·  需要人工接管",
        "success": "python -m tui --mock  ·  已到付款页",
        "help": "python -m tui --mock  ·  快捷键",
    }
    for kind, title in titles.items():
        lines, _label = scene_frame(kind)
        image = draw_terminal(lines, font_size=args.font_size, title=title)
        path = out_dir / f"preview_{kind}.png"
        image.save(path)
        print(f"已生成 {path}  ({image.width}x{image.height})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
