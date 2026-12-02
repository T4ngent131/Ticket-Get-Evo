"""键盘输入：Windows 用 msvcrt 非阻塞读，POSIX 用 termios + select；统一成 Key 枚举。"""

from __future__ import annotations

import os
import sys

KEY_UP = "UP"
KEY_DOWN = "DOWN"
KEY_LEFT = "LEFT"
KEY_RIGHT = "RIGHT"
KEY_ENTER = "ENTER"
KEY_ESC = "ESC"
KEY_TAB = "TAB"
KEY_BACKSPACE = "BACKSPACE"
KEY_SPACE = "SPACE"
KEY_CTRL_C = "CTRL_C"

_ESCAPE_MAP = {
    "A": KEY_UP,
    "B": KEY_DOWN,
    "C": KEY_RIGHT,
    "D": KEY_LEFT,
}

_WINDOWS_SPECIAL = {
    "H": KEY_UP,
    "P": KEY_DOWN,
    "K": KEY_LEFT,
    "M": KEY_RIGHT,
}


class KeyReader:
    """把终端原始按键读成统一字符串标识。"""

    def __init__(self) -> None:
        self.is_windows = os.name == "nt"
        self._old_settings = None
        self._msvcrt = None

    def __enter__(self) -> "KeyReader":
        if self.is_windows:
            import msvcrt  # noqa: F401  (延迟导入，非 Windows 下不存在)

            self._msvcrt = msvcrt
        else:
            import termios
            import tty

            fd = sys.stdin.fileno()
            self._old_settings = termios.tcgetattr(fd)
            tty.setcbreak(fd)
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self.is_windows:
            return
        if self._old_settings is not None:
            import termios

            termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, self._old_settings)

    def poll(self) -> str | None:
        """非阻塞读一个按键；没有按键返回 None。"""
        if self.is_windows:
            return self._poll_windows()
        return self._poll_posix()

    def _poll_windows(self) -> str | None:
        msvcrt = self._msvcrt
        if not msvcrt.kbhit():
            return None
        ch = msvcrt.getwch()
        if ch in ("\x00", "\xe0"):
            if not msvcrt.kbhit():
                return None
            code = msvcrt.getwch()
            return _WINDOWS_SPECIAL.get(code)
        return self._normalize(ch)

    def _poll_posix(self) -> str | None:
        import select

        ready, _, _ = select.select([sys.stdin], [], [], 0)
        if not ready:
            return None
        ch = sys.stdin.read(1)
        if ch == "\x1b":
            # 可能是方向键的 CSI 序列
            ready, _, _ = select.select([sys.stdin], [], [], 0.01)
            if not ready:
                return KEY_ESC
            rest = sys.stdin.read(2)
            if rest.startswith("["):
                return _ESCAPE_MAP.get(rest[1])
            return KEY_ESC
        return self._normalize(ch)

    @staticmethod
    def _normalize(ch: str) -> str | None:
        if ch in ("\r", "\n"):
            return KEY_ENTER
        if ch == "\x03":
            return KEY_CTRL_C
        if ch == "\t":
            return KEY_TAB
        if ch in ("\x08", "\x7f"):
            return KEY_BACKSPACE
        if ch == " ":
            return KEY_SPACE
        if ch == "\x1b":
            return KEY_ESC
        return ch
