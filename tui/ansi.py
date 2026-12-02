"""终端字符工具：颜色、宽字符感知的排版、边框绘制（只用标准库，不依赖 curses）。"""

from __future__ import annotations

import unicodedata

RESET = "\x1b[0m"
BOLD = "\x1b[1m"
DIM = "\x1b[2m"
REVERSE = "\x1b[7m"

FG = {
    "black": "\x1b[30m",
    "red": "\x1b[31m",
    "green": "\x1b[32m",
    "yellow": "\x1b[33m",
    "blue": "\x1b[34m",
    "magenta": "\x1b[35m",
    "cyan": "\x1b[36m",
    "white": "\x1b[37m",
    "gray": "\x1b[90m",
}
BG = {
    "red": "\x1b[41m",
    "green": "\x1b[42m",
    "yellow": "\x1b[43m",
    "blue": "\x1b[44m",
    "magenta": "\x1b[45m",
    "cyan": "\x1b[46m",
    "white": "\x1b[47m",
    "gray": "\x1b[100m",
}

# 单线/双线边框字符
BOX_SINGLE = ("┌", "┐", "└", "┘", "─", "│", "├", "┤")
BOX_THICK = ("┏", "┓", "┗", "┛", "━", "┃", "┣", "┫")


def supports_unicode() -> bool:
    """判断当前输出编码能否安全输出制表符（不能就退化为 ASCII）。"""
    import sys

    encoding = (getattr(sys.stdout, "encoding", "") or "").lower()
    if encoding in ("", "ascii", "ansi_x3.4-1968"):
        return False
    try:
        "┌─┐│".encode(encoding)
        return True
    except (UnicodeEncodeError, LookupError):
        return False


UNICODE_OK = supports_unicode()

# 符号表：终端不支持 Unicode 时自动退化成 ASCII，保证任何控制台都能跑
SYM_UNICODE = {
    "done": "●",
    "current": "◉",
    "pending": "○",
    "bullet": "·",
    "warn": "⚠",
    "dot": "•",
    "arrow": "→",
    "bar_full": "█",
    "bar_empty": "░",
}
SYM_ASCII = {
    "done": "*",
    "current": "O",
    "pending": "o",
    "bullet": "-",
    "warn": "!",
    "dot": ".",
    "arrow": "->",
    "bar_full": "#",
    "bar_empty": ".",
}
SYM = dict(SYM_UNICODE)


def refresh_unicode_support() -> bool:
    """重新探测输出编码并切换符号表（Screen 进入全屏前调用一次）。"""
    global UNICODE_OK, SYM
    UNICODE_OK = supports_unicode()
    SYM = dict(SYM_UNICODE if UNICODE_OK else SYM_ASCII)
    return UNICODE_OK


def sym(name: str) -> str:
    """取当前终端可安全输出的符号。"""
    return SYM.get(name, "")


def char_width(ch: str) -> int:
    """单个字符在终端里占几列（CJK 全角算 2 列）。"""
    if not ch:
        return 0
    if unicodedata.combining(ch):
        return 0
    east = unicodedata.east_asian_width(ch)
    return 2 if east in ("W", "F") else 1


def wlen(text: str) -> int:
    """字符串在终端里的显示宽度。"""
    return sum(char_width(ch) for ch in text)


def truncate(text: str, width: int, ellipsis: str = "…") -> str:
    """按显示宽度截断，超长时补省略号。"""
    if width <= 0:
        return ""
    if wlen(text) <= width:
        return text
    limit = width - wlen(ellipsis)
    if limit <= 0:
        return ellipsis[:width]
    out: list[str] = []
    used = 0
    for ch in text:
        width_ch = char_width(ch)
        if used + width_ch > limit:
            break
        out.append(ch)
        used += width_ch
    return "".join(out) + ellipsis


def pad(text: str, width: int, align: str = "left", fill: str = " ") -> str:
    """按显示宽度补空格对齐。"""
    current = wlen(text)
    if current >= width:
        return truncate(text, width)
    gap = width - current
    if align == "right":
        return fill * gap + text
    if align == "center":
        left = gap // 2
        return fill * left + text + fill * (gap - left)
    return text + fill * gap


def strip_ansi(text: str) -> str:
    """去掉 ANSI 转义序列（计算宽度前用）。"""
    out: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        if text[index] == "\x1b":
            index += 1
            while index < length and text[index] not in "mKHFJ":
                index += 1
            index += 1
            continue
        out.append(text[index])
        index += 1
    return "".join(out)


def visible_width(text: str) -> int:
    """含 ANSI 颜色码的字符串在终端里的可见宽度。"""
    return wlen(strip_ansi(text))


def fit(text: str, width: int, align: str = "left") -> str:
    """带 ANSI 颜色的文本按可见宽度对齐（颜色码不占列）。"""
    plain = strip_ansi(text)
    gap = width - wlen(plain)
    if gap <= 0:
        return text
    if align == "right":
        return " " * gap + text
    if align == "center":
        left = gap // 2
        return " " * left + text + " " * (gap - left)
    return text + " " * gap


def clip_painted(text: str, width: int) -> str:
    """按可见宽度截断含 ANSI 颜色的字符串，保留颜色码完整。"""
    if width <= 0:
        return ""
    if visible_width(text) <= width:
        return text
    out: list[str] = []
    used = 0
    index = 0
    length = len(text)
    while index < length and used < width:
        ch = text[index]
        if ch == "":
            start = index
            index += 1
            while index < length and text[index] not in "mKHFJ":
                index += 1
            index += 1
            out.append(text[start:index])
            continue
        width_ch = char_width(ch)
        if used + width_ch > width:
            break
        out.append(ch)
        used += width_ch
        index += 1
    return "".join(out) + ("[0m" if "[" in "".join(out) else "")


def paint(text: str, color: str | None = None, bold: bool = False, dim: bool = False) -> str:
    """给文本加前景色/加粗/变暗。"""
    prefix = ""
    if bold:
        prefix += BOLD
    if dim:
        prefix += DIM
    if color and color in FG:
        prefix += FG[color]
    return f"{prefix}{text}{RESET}" if prefix else text


def box_top(width: int, title: str = "", thick: bool = False) -> str:
    tl, tr, bl, br, h, v, ml, mr = BOX_THICK if (thick and UNICODE_OK) else (BOX_SINGLE if UNICODE_OK else ("+", "+", "+", "+", "-", "|", "+", "+"))
    if not UNICODE_OK:
        title = f" {title} " if title else ""
        inner = title + h * max(0, width - 2 - len(title))
        return tl + inner[: width - 2] + tr
    if not title:
        return tl + h * (width - 2) + tr
    label = f" {title} "
    label = truncate(label, width - 4)
    rest = width - 2 - wlen(label)
    return tl + label + h * max(0, rest) + tr


def box_bottom(width: int, thick: bool = False) -> str:
    tl, tr, bl, br, h, v, ml, mr = BOX_THICK if (thick and UNICODE_OK) else (BOX_SINGLE if UNICODE_OK else ("+", "+", "+", "+", "-", "|", "+", "+"))
    return bl + h * max(0, width - 2) + br


def box_line(width: int, content: str = "", align: str = "left", thick: bool = False) -> str:
    tl, tr, bl, br, h, v, ml, mr = BOX_THICK if (thick and UNICODE_OK) else (BOX_SINGLE if UNICODE_OK else ("+", "+", "+", "+", "-", "|", "+", "+"))
    inner_width = max(0, width - 2)
    body = fit(content, inner_width, align)
    return v + body + v


def box_split(width: int, left: bool = True) -> str:
    return ("├" if left else "┤") + "─" * max(0, width - 2) + ("┤" if left else "├")
