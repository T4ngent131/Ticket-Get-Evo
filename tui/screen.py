"""全屏渲染：备用屏缓冲、逐帧输出、尺寸自适应；Windows 下开启 VT 处理。"""

from __future__ import annotations

import os
import shutil
import sys

ENTER_ALT = "\x1b[?1049h"
EXIT_ALT = "\x1b[?1049l"
HIDE_CURSOR = "\x1b[?25l"
SHOW_CURSOR = "\x1b[?25h"
HOME = "\x1b[H"
CLEAR_END = "\x1b[J"
CLEAR_LINE = "\x1b[K"
SYNC_START = "\x1b[?2026h"
SYNC_END = "\x1b[?2026l"


def enable_windows_vt() -> bool:
    """在 Windows 控制台开启 ANSI 转义支持；失败返回 False。"""
    if os.name != "nt":
        return True
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
        ENABLE_PROCESSED_OUTPUT = 0x0001
        return bool(
            kernel32.SetConsoleMode(handle, mode.value | ENABLE_VIRTUAL_TERMINAL_PROCESSING | ENABLE_PROCESSED_OUTPUT)
        )
    except Exception:
        return False


def setup_stdout() -> None:
    """尽量把 stdout 切到 UTF-8，避免中文在 GBK 控制台里变问号。"""
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass
    try:
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass


class Screen:
    """终端全屏画布。

    用法：
        with Screen() as scr:
            while running:
                scr.draw(build_frame(scr.width, scr.height))
    """

    def __init__(self) -> None:
        self.width = 100
        self.height = 30
        self._entered = False

    # ---------------------------------------------------------- 生命周期
    def __enter__(self) -> "Screen":
        setup_stdout()
        enable_windows_vt()
        self.enter()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.leave()

    def enter(self) -> None:
        if self._entered:
            return
        from tui import ansi

        ansi.refresh_unicode_support()
        self.refresh_size()
        sys.stdout.write(ENTER_ALT + HIDE_CURSOR)
        sys.stdout.flush()
        self._entered = True

    def leave(self) -> None:
        if not self._entered:
            return
        try:
            sys.stdout.write(SHOW_CURSOR + EXIT_ALT)
            sys.stdout.flush()
        except Exception:
            pass
        self._entered = False

    # ---------------------------------------------------------- 尺寸
    def refresh_size(self) -> tuple[int, int]:
        size = shutil.get_terminal_size(fallback=(100, 30))
        self.width = max(40, size.columns)
        self.height = max(12, size.lines)
        return self.width, self.height

    # ---------------------------------------------------------- 输出
    def draw(self, lines: list[str]) -> None:
        """整屏重绘：光标回原点，逐行输出，末尾清屏。"""
        self.refresh_size()
        buffer = [SYNC_START, HOME]
        target = self.height
        for index in range(target):
            line = lines[index] if index < len(lines) else ""
            buffer.append(line + CLEAR_LINE)
            if index < target - 1:
                buffer.append("\r\n")
        buffer.append(CLEAR_END)
        buffer.append(SYNC_END)
        sys.stdout.write("".join(buffer))
        sys.stdout.flush()
