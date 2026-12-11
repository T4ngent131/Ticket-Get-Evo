"""自绘控件：卡片、胶囊按钮、状态时间轴、进度条、标签。

tkinter 原生控件在 Windows 上外观很旧，这里全部用 Canvas 自绘，
好处是能精确控制圆角、描边、间距，并且跨 DPI 表现一致。
"""

from __future__ import annotations

import math
import tkinter as tk
from typing import Callable

from gui import theme as T


def round_rect(canvas: tk.Canvas, x1: float, y1: float, x2: float, y2: float, radius: float, **kwargs):
    """在 Canvas 上画圆角矩形（四分之一圆弧多边形，边缘无 B 样条折角）。"""
    r = max(0.0, min(float(radius), (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    if r <= 1.0:
        return canvas.create_rectangle(x1, y1, x2, y2, **kwargs)
    steps = 8
    points: list[float] = []
    corners = [
        (x2 - r, y1 + r, -math.pi / 2, 0.0),
        (x2 - r, y2 - r, 0.0, math.pi / 2),
        (x1 + r, y2 - r, math.pi / 2, math.pi),
        (x1 + r, y1 + r, math.pi, 3 * math.pi / 2),
    ]
    for cx, cy, start, end in corners:
        for i in range(steps + 1):
            ang = start + (end - start) * i / steps
            points.append(cx + r * math.cos(ang))
            points.append(cy + r * math.sin(ang))
    return canvas.create_polygon(points, smooth=False, **kwargs)


class Card(tk.Frame):
    """白底细描边卡片：内容放 self.body。

    注意：tkinter 的 Canvas 不会因为内嵌窗口变大而自动长高，
    所以这里监听 body 的尺寸变化并同步给 Canvas，否则内容会被裁掉。
    """

    def __init__(self, master, *, title: str = "", padding: int = T.PAD,
                 stretch: bool = False, **kwargs):
        super().__init__(master, bg=T.BG, **kwargs)
        self._canvas = tk.Canvas(self, bg=T.BG, highlightthickness=0, bd=0)
        self._canvas.pack(fill="both", expand=True)
        self.body = tk.Frame(self._canvas, bg=T.CARD)
        self._window = None
        self._title = title
        self._padding = padding
        self._stretch = stretch   # True = 撑满父容器；False = 高度跟随内容
        self._last_height = -1
        self._canvas.bind("<Configure>", self._redraw)
        self.body.bind("<Configure>", self._sync_height)
        self.after_idle(self._sync_height)

    def _title_height(self) -> int:
        return 24 if self._title else 0

    def _sync_height(self, _event=None) -> None:
        """内容变高时把 Canvas 也撑高（stretch 模式下交给父容器决定）。"""
        if self._stretch:
            return
        needed = self.body.winfo_reqheight() + self._padding * 2 + self._title_height()
        if needed != self._last_height:
            self._last_height = needed
            self._canvas.configure(height=needed)
            self.configure(height=needed)
            if self._window is not None:
                self._redraw()

    def _redraw(self, event=None) -> None:
        canvas = self._canvas
        canvas.delete("bg")
        width = canvas.winfo_width()
        height = canvas.winfo_height()
        if not self._stretch:
            needed = self.body.winfo_reqheight() + self._padding * 2 + self._title_height()
            if needed > height:
                height = needed
                canvas.configure(height=needed)
        if width < 10 or height < 10:
            return
        round_rect(canvas, 1, 1, width - 1, height - 1, T.RADIUS,
                   fill=T.CARD, outline=T.BORDER, width=1, tags="bg")
        canvas.tag_lower("bg")
        top = self._padding + self._title_height()
        if self._window is None:
            self._window = canvas.create_window(self._padding, top, window=self.body, anchor="nw")
        if self._title:
            canvas.create_text(self._padding, self._padding, text=self._title, anchor="nw",
                               fill=T.TEXT, font=(T.FONT_FAMILY, T.SIZE_H2, "bold"), tags="bg")
        canvas.itemconfigure(self._window, width=max(1, width - self._padding * 2))
        if self._stretch:
            body_h = height - top - self._padding
            canvas.itemconfigure(self._window, height=max(1, body_h))



class Pill(tk.Canvas):
    """胶囊按钮：黑底白字（主）/ 白底细描边（次）/ 危险红（danger）/ 轻量透明（ghost）。"""

    def __init__(
        self,
        master,
        text: str,
        command: Callable[[], None] | None = None,
        *,
        primary: bool = False,
        danger: bool = False,
        ghost: bool = False,
        width: int | None = None,
        height: int = 30,
        font_size: int = T.SIZE_BODY,
        bold: bool = False,
        master_bg: str | None = None,
        disabled_color: str | None = None,
        fg: str | None = None,
    ):
        self._text = text
        self._command = command
        self._primary = primary
        self._danger = danger
        self._ghost = ghost
        self._hover = False
        self._pressed = False
        self._enabled = True
        self._auto_width = width is None
        self._fg_override = fg
        self._font_size = font_size
        weight = "bold" if (bold or primary) else "normal"
        self._weight = weight
        self._font = (T.FONT_FAMILY, font_size, weight)
        self._height = height
        if master_bg is None:
            try:
                master_bg = str(master.cget("bg"))
            except Exception:
                master_bg = T.BG
        canvas_width = width or self._measure_width(text)
        super().__init__(master, width=canvas_width, height=height,
                         bg=master_bg, highlightthickness=0, bd=0, cursor="hand2")
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self._draw()

    def _measure_width(self, text: str) -> int:
        pad = 18 if self._ghost else 26
        min_w = 48 if self._ghost else 68
        if _has_font():
            try:
                w = tk.font.Font(family=T.FONT_FAMILY, size=self._font_size, weight=self._weight).measure(text)
                return max(min_w, w + pad)
            except Exception:
                pass
        return max(min_w, len(text) * 8 + pad)

    def _on_enter(self, _event=None) -> None:
        self._hover = True
        self._draw()

    def _on_leave(self, _event=None) -> None:
        self._hover = False
        self._draw()

    def _on_press(self, _event=None) -> None:
        if self._enabled:
            self._pressed = True
            self._draw()

    def _on_release(self, event=None) -> None:
        if not self._pressed:
            return
        self._pressed = False
        self._draw()
        if not self._enabled:
            return
        if event is None or (0 <= event.x <= self.winfo_width() and 0 <= event.y <= self.winfo_height()):
            self._on_click()

    def _on_click(self, _event=None) -> None:
        if self._enabled and self._command:
            self._command()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        if not enabled:
            self._pressed = False
        self.configure(cursor="hand2" if enabled else "arrow")
        self._draw()

    def set_text(self, text: str) -> None:
        self._text = text
        if self._auto_width:
            self.configure(width=self._measure_width(text))
        self._draw()

    def set_fg(self, color: str | None) -> None:
        self._fg_override = color
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        width = self.winfo_width() or int(self["width"])
        height = self.winfo_height() or self._height
        if width <= 2:
            return
        if self._primary:
            if not self._enabled:
                fill = T.BORDER_STRONG
            elif self._pressed:
                fill = T.ACCENT_PRESSED
            elif self._hover:
                fill = T.ACCENT_HOVER
            else:
                fill = T.ACCENT
            outline = fill
            text_color = T.ACCENT_FG
        elif self._danger:
            if not self._enabled:
                fill = T.CARD_MUTED
                outline = T.BORDER
                text_color = T.TEXT_FAINT
            elif self._pressed:
                fill = T.DANGER_PRESSED
                outline = T.DANGER
                text_color = T.DANGER
            elif self._hover:
                fill = T.DANGER_BG
                outline = T.DANGER
                text_color = T.DANGER
            else:
                fill = T.CARD
                outline = T.DANGER_BORDER
                text_color = T.DANGER
        elif self._ghost:
            if not self._enabled:
                fill = str(self["bg"])
                text_color = T.TEXT_FAINT
            elif self._pressed:
                fill = T.SURFACE_PRESSED
                text_color = T.TEXT
            elif self._hover:
                fill = T.SURFACE_HOVER
                text_color = T.TEXT
            else:
                fill = str(self["bg"])
                text_color = T.TEXT_MUTED
            outline = ""
        else:
            if not self._enabled:
                fill = T.CARD_MUTED
                outline = T.BORDER
                text_color = T.TEXT_FAINT
            elif self._pressed:
                fill = T.SURFACE_PRESSED
                outline = T.BORDER_STRONG
                text_color = T.TEXT
            elif self._hover:
                fill = T.SURFACE_HOVER
                outline = T.BORDER_STRONG
                text_color = T.TEXT
            else:
                fill = T.CARD
                outline = T.BORDER_STRONG
                text_color = T.TEXT
        if self._enabled and self._fg_override:
            text_color = self._fg_override
        round_rect(self, 1, 1, width - 1, height - 1, min(height // 2, T.RADIUS_PILL),
                   fill=fill, outline=outline, width=1 if outline else 0)
        dy = 1 if (self._pressed and self._enabled) else 0
        self.create_text(width // 2, height // 2 + dy, text=self._text,
                         fill=text_color, font=self._font)


class SlimScrollbar(tk.Canvas):
    """极简细长圆角滚动条：无上下箭头，内容未超出时不显示，悬停与拖拽时略微加粗。"""

    def __init__(
        self,
        master,
        command: Callable | None = None,
        *,
        width: int = 10,
        trough_bg: str = T.CARD,
        min_thumb: int = 28,
    ) -> None:
        super().__init__(master, width=width, bg=trough_bg, highlightthickness=0, bd=0)
        self._command = command
        self._trough_bg = trough_bg
        self._min_thumb = min_thumb
        self._first = 0.0
        self._last = 1.0
        self._hover = False
        self._dragging = False
        self._drag_offset = 0.0
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)

    def _is_scrollable(self) -> bool:
        return not (self._first <= 0.0001 and self._last >= 0.9999)

    def set(self, first: str | float, last: str | float) -> None:
        try:
            f = max(0.0, min(1.0, float(first)))
            l = max(f, min(1.0, float(last)))
        except (TypeError, ValueError):
            return
        self._first = f
        self._last = l
        self.configure(cursor="hand2" if self._is_scrollable() else "arrow")
        self._draw()

    def _thumb_bounds(self, height: int) -> tuple[float, float]:
        pad = 3.0
        usable = max(1.0, height - pad * 2)
        span = max(0.02, self._last - self._first)
        thumb_h = max(float(self._min_thumb), span * usable)
        thumb_h = min(usable, thumb_h)
        max_top = pad + max(0.0, usable - thumb_h)
        denom = max(1e-6, 1.0 - span)
        ratio = min(1.0, max(0.0, self._first / denom))
        y1 = pad + ratio * (max_top - pad)
        return y1, y1 + thumb_h

    def _on_enter(self, _event=None) -> None:
        self._hover = True
        self._draw()

    def _on_leave(self, _event=None) -> None:
        self._hover = False
        self._draw()

    def _on_press(self, event) -> None:
        if not self._is_scrollable() or self._command is None:
            return
        h = max(1, self.winfo_height())
        y1, y2 = self._thumb_bounds(h)
        if y1 <= event.y <= y2:
            self._dragging = True
            self._drag_offset = event.y - y1
            self._draw()
        else:
            pad = 3.0
            usable = max(1.0, h - pad * 2)
            thumb_h = y2 - y1
            target = (event.y - pad - thumb_h / 2.0) / max(1.0, usable - thumb_h)
            span = max(0.0, self._last - self._first)
            frac = max(0.0, min(1.0 - span, target * (1.0 - span)))
            self._command("moveto", frac)

    def _on_drag(self, event) -> None:
        if not self._dragging or self._command is None:
            return
        h = max(1, self.winfo_height())
        pad = 3.0
        usable = max(1.0, h - pad * 2)
        y1, y2 = self._thumb_bounds(h)
        thumb_h = y2 - y1
        track = max(1.0, usable - thumb_h)
        pos = max(0.0, min(1.0, (event.y - pad - self._drag_offset) / track))
        span = max(0.0, self._last - self._first)
        self._command("moveto", pos * (1.0 - span))

    def _on_release(self, _event=None) -> None:
        if self._dragging:
            self._dragging = False
            self._draw()

    def _draw(self) -> None:
        self.delete("all")
        if not self._is_scrollable():
            return
        w = self.winfo_width() or int(self["width"])
        h = self.winfo_height()
        if w < 4 or h < 12:
            return
        y1, y2 = self._thumb_bounds(h)
        thick = 6.0 if (self._hover or self._dragging) else 4.0
        x1 = (w - thick) / 2.0
        x2 = x1 + thick
        color = (
            T.SCROLL_THUMB_ACTIVE if self._dragging
            else (T.SCROLL_THUMB_HOVER if self._hover else T.SCROLL_THUMB)
        )
        round_rect(self, x1, y1, x2, y2, thick / 2.0, fill=color, outline="")


class ScrollFrame(tk.Frame):
    """可垂直滚动的容器：内容放 self.body。"""

    def __init__(self, master, bg: str = T.BG, **kwargs):
        super().__init__(master, bg=bg, **kwargs)
        self._canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0, yscrollincrement=20)
        self._canvas.pack(side="left", fill="both", expand=True)
        self._bar = SlimScrollbar(self, command=self._canvas.yview, trough_bg=bg)
        self._bar.pack(side="right", fill="y")
        self._canvas.configure(yscrollcommand=self._on_scroll)
        self.body = tk.Frame(self._canvas, bg=bg)
        self._window = self._canvas.create_window(0, 0, window=self.body, anchor="nw")
        self._wheel_active = False
        self.body.bind("<Configure>", self._sync)
        self._canvas.bind("<Configure>", self._resize)
        self._canvas.bind("<Enter>", self._bind_wheel)
        self._canvas.bind("<Leave>", self._unbind_wheel)
        self.winfo_toplevel().bind("<MouseWheel>", self._on_wheel, add="+")

    def _sync(self, _event=None) -> None:
        self._canvas.configure(scrollregion=self._canvas.bbox("all"))

    def _resize(self, event) -> None:
        self._canvas.itemconfigure(self._window, width=event.width)
        self._sync()

    def _on_scroll(self, first: str, last: str) -> None:
        self._bar.set(first, last)

    def _bind_wheel(self, _event=None) -> None:
        self._wheel_active = True

    def _unbind_wheel(self, _event=None) -> None:
        self._wheel_active = False

    def _on_wheel(self, event) -> None:
        if not self._wheel_active or not self.winfo_exists():
            return
        top, bottom = self._canvas.yview()
        if top <= 0.0 and bottom >= 1.0:
            return
        delta = getattr(event, "delta", 0) or 0
        if delta == 0:
            return
        step = int(-delta / 120) if abs(delta) >= 120 else (-1 if delta > 0 else 1)
        self._canvas.yview_scroll(step * 2, "units")


def _has_font() -> bool:
    try:
        import tkinter.font  # noqa: F401

        return True
    except Exception:
        return False


class Timeline(tk.Canvas):
    """横向状态时间轴：已过实心、当前高亮、未到空心，节点下方展示分步耗时。"""

    def __init__(self, master, height: int = 62, **kwargs):
        super().__init__(master, height=height, bg=T.CARD, highlightthickness=0, bd=0, **kwargs)
        self._index = -1
        self._states = T.STATE_ORDER
        self._timings: dict[str, tuple[int, bool]] = {}
        self.bind("<Configure>", lambda e: self._draw())

    def set_state(self, state: str) -> None:
        try:
            self._index = self._states.index(state)
        except ValueError:
            self._index = -1 if state in ("IDLE", "LEAK") else self._index
        self._draw()

    def set_step_timings(self, steps: list[tuple[str, int, str]]) -> None:
        """根据 (state, elapsed_ms, detail) 更新各节点下方耗时标签。"""
        timings: dict[str, tuple[int, bool]] = {}
        for state, elapsed, detail in steps:
            failed = str(detail).startswith("FAIL")
            timings[state] = (int(elapsed), failed)
        self._timings = timings
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        width = self.winfo_width()
        height = self.winfo_height()
        if width < 50:
            return
        count = len(self._states)
        step = width / count
        y_dot = 14

        for index, state in enumerate(self._states):
            cx = step * index + step / 2
            done = index < self._index
            current = index == self._index
            if current:
                color = T.ACCENT
                radius = 7
            elif done:
                color = T.TEXT_MUTED
                radius = 4
            else:
                color = T.BORDER_STRONG
                radius = 4

            if index > 0:
                prev_x = step * (index - 1) + step / 2
                line_color = T.TEXT_MUTED if index <= self._index else T.BORDER
                self.create_line(prev_x + radius + 4, y_dot, cx - radius - 4, y_dot,
                                 fill=line_color, width=1)

            if done:
                self.create_oval(cx - radius, y_dot - radius, cx + radius, y_dot + radius,
                                 fill=color, outline=color)
            elif current:
                self.create_oval(cx - radius, y_dot - radius, cx + radius, y_dot + radius,
                                 fill=T.CARD, outline=color, width=2)
                self.create_oval(cx - 2, y_dot - 2, cx + 2, y_dot + 2, fill=color, outline=color)
            else:
                self.create_oval(cx - radius, y_dot - radius, cx + radius, y_dot + radius,
                                 fill=T.CARD, outline=color, width=1)

            label_color = T.TEXT if current else (T.TEXT_MUTED if done else T.TEXT_FAINT)
            font = (T.FONT_FAMILY, T.SIZE_TINY, "bold") if current else (T.FONT_FAMILY, T.SIZE_TINY)
            self.create_text(cx, y_dot + 16, text=T.STATE_SHORT.get(state, state[:2]),
                             fill=label_color, font=font)

            if state in self._timings:
                elapsed_ms, failed = self._timings[state]
                t_text = f"{elapsed_ms}ms" if elapsed_ms < 1000 else f"{elapsed_ms / 1000.0:.1f}s"
                t_color = T.ERROR if failed else (T.OK if elapsed_ms < 300 else T.WARN)
                self.create_text(cx, y_dot + 31, text=t_text, fill=t_color, font=(T.FONT_MONO, 8))


class MeterBar(tk.Canvas):
    """细进度条：用于风控计数（0/3 → 3/3）。"""

    def __init__(self, master, height: int = 6, **kwargs):
        super().__init__(master, height=height, bg=T.CARD, highlightthickness=0, bd=0, **kwargs)
        self._ratio = 0.0
        self._color = T.ERROR
        self.bind("<Configure>", lambda e: self._draw())

    def set(self, ratio: float, color: str = T.ERROR) -> None:
        self._ratio = max(0.0, min(1.0, ratio))
        self._color = color
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        width = self.winfo_width()
        height = self.winfo_height()
        if width < 4:
            return
        round_rect(self, 0, 1, width, height - 1, (height - 2) // 2,
                   fill=T.BG_ALT, outline="")
        if self._ratio > 0:
            filled = max(height, int(width * self._ratio))
            round_rect(self, 0, 1, filled, height - 1, (height - 2) // 2,
                       fill=self._color, outline="")


class Badge(tk.Canvas):
    """小徽章：例如「演示模式」「已连接」，按文字长度自适应宽度。"""

    def __init__(self, master, text: str, *, fg: str = T.TEXT, bg: str = T.BG_ALT,
                 height: int = 22, font_size: int = T.SIZE_TINY, **kwargs):
        self._text = text
        self._fg = fg
        self._bg = bg
        self._height = height
        self._font_size = font_size
        self._font = (T.FONT_FAMILY, font_size, "bold")
        width = self._measure_width(text)
        super().__init__(master, width=width, height=height, bg=kwargs.pop("master_bg", T.BG),
                         highlightthickness=0, bd=0, **kwargs)
        self.bind("<Configure>", lambda e: self._draw())
        self._draw()

    def _measure_width(self, text: str) -> int:
        if _has_font():
            try:
                w = tk.font.Font(family=T.FONT_FAMILY, size=self._font_size, weight="bold").measure(text)
                return max(48, w + 20)
            except Exception:
                pass
        return max(48, len(text) * self._font_size + 20)

    def set(self, text: str, fg: str | None = None, bg: str | None = None) -> None:
        self._text = text
        if fg:
            self._fg = fg
        if bg:
            self._bg = bg
        self.configure(width=self._measure_width(text))
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        width = self.winfo_width() or self._measure_width(self._text)
        height = self.winfo_height() or self._height
        if width <= 2:
            return
        round_rect(self, 0, 0, width, height, height // 2, fill=self._bg, outline="")
        self.create_text(width // 2, height // 2, text=self._text, fill=self._fg, font=self._font)


class Metric(tk.Frame):
    """指标块：上方小标签、下方大数值。"""

    def __init__(self, master, label: str, value: str = "-", **kwargs):
        super().__init__(master, bg=T.CARD, **kwargs)
        self._label = tk.Label(self, text=label, bg=T.CARD, fg=T.TEXT_FAINT,
                               font=(T.FONT_FAMILY, T.SIZE_TINY))
        self._label.pack(anchor="w")
        self._value = tk.Label(self, text=value, bg=T.CARD, fg=T.TEXT,
                               font=(T.FONT_MONO, 15, "bold"))
        self._value.pack(anchor="w")

    def set(self, value: str, color: str = T.TEXT) -> None:
        self._value.configure(text=value, fg=color)


class ModernSelect(tk.Canvas):
    """现代圆角下拉选择器：替代原生 tk.OptionMenu，支持悬停高亮与动态选项刷新。"""

    def __init__(
        self,
        master,
        var: tk.StringVar,
        options: list[str] | None = None,
        command: Callable[[str], None] | None = None,
        *,
        height: int = 32,
        master_bg: str = T.CARD,
    ) -> None:
        self.var = var
        self._items = list(options or [])
        self._command = command
        self._hover = False
        self._enabled = True
        self._height = height
        self._popup: tk.Toplevel | None = None
        super().__init__(master, width=200, height=height, bg=master_bg, highlightthickness=0, bd=0, cursor="hand2")
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<Button-1>", self._open_menu)
        self.bind("<Destroy>", self._on_destroy)
        self.set_options(self._items, self.var.get())

    def _on_destroy(self, event=None) -> None:
        if event is not None and event.widget is not self:
            return
        self._close_menu()

    def _set_hover(self, state: bool) -> None:
        self._hover = state
        self._draw()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        self.configure(cursor="hand2" if enabled else "arrow")
        if not enabled:
            self._close_menu()
        self._draw()

    def set_options(self, options: list[str], selected: str | None = None) -> None:
        self._items = list(options)
        if selected is not None:
            self.var.set(selected)
        self._draw()

    def _pick(self, value: str) -> None:
        self._close_menu()
        self.var.set(value)
        self._draw()
        if callable(self._command):
            self._command(value)

    def _close_menu(self) -> None:
        popup = self._popup
        self._popup = None
        if popup is not None:
            try:
                popup.grab_release()
            except Exception:
                pass
            try:
                if popup.winfo_exists():
                    popup.destroy()
            except Exception:
                pass
            try:
                top = self.winfo_toplevel()
                if isinstance(top, tk.Toplevel) and top.winfo_exists():
                    top.grab_set()
            except Exception:
                pass

    def _open_menu(self, _event=None) -> None:
        if self._popup is not None:
            self._close_menu()
            return
        if not self._enabled or not self._items:
            return
        popup = tk.Toplevel(self)
        popup.overrideredirect(True)
        popup.configure(bg=T.BORDER_STRONG)
        try:
            popup.transient(self.winfo_toplevel())
        except Exception:
            pass
        inner = tk.Frame(popup, bg=T.CARD, padx=4, pady=4)
        inner.pack(fill="both", expand=True, padx=1, pady=1)
        current = self.var.get()
        for opt in self._items:
            is_cur = opt == current
            prefix = "✓ " if is_cur else "   "
            row = tk.Label(
                inner,
                text=f"{prefix}{opt}",
                bg=T.CARD,
                fg=T.TEXT,
                anchor="w",
                padx=10,
                pady=6,
                cursor="hand2",
                font=(T.FONT_FAMILY, T.SIZE_BODY, "bold" if is_cur else "normal"),
            )
            row.pack(fill="x")
            row.bind("<Enter>", lambda _e, w=row: w.configure(bg=T.SURFACE_HOVER))
            row.bind("<Leave>", lambda _e, w=row: w.configure(bg=T.CARD))
            row.bind("<Button-1>", lambda _e, v=opt: self._pick(v))

        popup.update_idletasks()
        w = max(self.winfo_width(), popup.winfo_reqwidth(), 160)
        h = popup.winfo_reqheight()
        x = self.winfo_rootx()
        y = self.winfo_rooty() + self.winfo_height() + 2
        sw, sh = popup.winfo_screenwidth(), popup.winfo_screenheight()
        if y + h > sh - 24:
            y = max(8, self.winfo_rooty() - h - 2)
        if x + w > sw - 8:
            x = max(8, sw - w - 8)
        popup.geometry(f"{w}x{h}+{x}+{y}")

        def _on_outside_click(ev) -> None:
            if self._popup is None:
                return
            px1 = popup.winfo_rootx()
            py1 = popup.winfo_rooty()
            px2 = px1 + popup.winfo_width()
            py2 = py1 + popup.winfo_height()
            if not (px1 <= ev.x_root <= px2 and py1 <= ev.y_root <= py2):
                self._close_menu()

        popup.bind("<Escape>", lambda _e: self._close_menu())
        popup.bind("<FocusOut>", lambda _e: self.after(60, self._check_focus))
        popup.bind("<Button-1>", _on_outside_click)
        self._popup = popup
        try:
            popup.grab_set()
            popup.focus_set()
        except Exception:
            pass

    def _check_focus(self) -> None:
        if self._popup is None:
            return
        try:
            foc = self.focus_get()
            if foc is None or foc.winfo_toplevel() is not self._popup:
                self._close_menu()
        except Exception:
            self._close_menu()

    def _draw(self) -> None:
        self.delete("all")
        width = self.winfo_width() or 220
        height = self.winfo_height() or self._height
        if width <= 4:
            return
        fill = T.SURFACE_HOVER if (self._hover and self._enabled) else T.CARD
        outline = T.BORDER_STRONG if (self._hover and self._enabled) else T.BORDER
        round_rect(self, 1, 1, width - 1, height - 1, T.RADIUS_S, fill=fill, outline=outline, width=1)
        text = self.var.get() or "(未选择)"
        fg = T.TEXT if self._enabled else T.TEXT_FAINT
        self.create_text(10, height // 2, text=text, anchor="w", fill=fg, font=(T.FONT_FAMILY, T.SIZE_BODY))
        self.create_text(width - 12, height // 2, text="▾", anchor="e", fill=T.TEXT_MUTED, font=(T.FONT_FAMILY, 9))


class SegmentControl(tk.Frame):
    """分段胶囊切换器：用于「真机 / 演练」或日志「全部 / 关键 / 异常」筛选。"""

    def __init__(
        self,
        master,
        items: list[str],
        *,
        initial: str | None = None,
        on_change: Callable[[str], None] | None = None,
        master_bg: str = T.BG,
        font_size: int = T.SIZE_TINY,
    ) -> None:
        super().__init__(master, bg=T.BG_ALT, padx=2, pady=2, highlightthickness=1, highlightbackground=T.BORDER)
        self._items = list(items)
        self._on_change = on_change
        self._current = initial if initial in self._items else (self._items[0] if self._items else "")
        self._enabled = True
        self._buttons: dict[str, tk.Label] = {}
        for item in self._items:
            lbl = tk.Label(
                self,
                text=item,
                font=(T.FONT_FAMILY, font_size),
                padx=10,
                pady=2,
                cursor="hand2",
            )
            lbl.pack(side="left", padx=1)
            lbl.bind("<Button-1>", lambda _e, v=item: self.select(v))
            lbl.bind("<Enter>", lambda _e, v=item: self._on_hover(v, True))
            lbl.bind("<Leave>", lambda _e, v=item: self._on_hover(v, False))
            self._buttons[item] = lbl
        self._sync()

    def _on_hover(self, item: str, inside: bool) -> None:
        if not self._enabled or item == self._current:
            return
        lbl = self._buttons.get(item)
        if lbl is not None:
            lbl.configure(bg=T.SURFACE_HOVER if inside else T.BG_ALT)

    @property
    def current(self) -> str:
        return self._current

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        for lbl in self._buttons.values():
            lbl.configure(cursor="hand2" if enabled else "arrow")

    def select(self, value: str, *, notify: bool = True) -> None:
        if not self._enabled and notify:
            return
        if value not in self._buttons:
            return
        if value == self._current:
            return
        self._current = value
        self._sync()
        if notify and callable(self._on_change):
            self._on_change(value)

    def _sync(self) -> None:
        for item, lbl in self._buttons.items():
            if item == self._current:
                lbl.configure(bg=T.CARD, fg=T.TEXT, font=(T.FONT_FAMILY, T.SIZE_TINY, "bold"))
            else:
                lbl.configure(bg=T.BG_ALT, fg=T.TEXT_MUTED, font=(T.FONT_FAMILY, T.SIZE_TINY, "normal"))


class ActionBanner(tk.Frame):
    """高对比度人工接管行动横幅：在需要用户操作手机时于右侧顶部醒目展开。"""

    def __init__(self, master, on_confirm: Callable[[], None]) -> None:
        super().__init__(master, bg=T.WARN_BG, highlightthickness=1, highlightbackground=T.WARN)
        self._stripe = tk.Frame(self, bg=T.WARN, width=4)
        self._stripe.pack(side="left", fill="y")

        content = tk.Frame(self, bg=T.WARN_BG, padx=14, pady=10)
        content.pack(side="left", fill="both", expand=True)
        self._title = tk.Label(
            content,
            text="需要人工接管",
            bg=T.WARN_BG,
            fg=T.TEXT,
            font=(T.FONT_FAMILY, T.SIZE_H2, "bold"),
            anchor="w",
        )
        self._title.pack(anchor="w")
        self._desc = tk.Label(
            content,
            text="请在手机上完成操作后点击右侧按钮继续",
            bg=T.WARN_BG,
            fg=T.TEXT_MUTED,
            font=(T.FONT_FAMILY, T.SIZE_SMALL),
            anchor="w",
        )
        self._desc.pack(anchor="w", pady=(2, 0))

        right = tk.Frame(self, bg=T.WARN_BG, padx=12)
        right.pack(side="right", fill="y")
        self._btn = Pill(right, "我已处理，继续 (Enter)", on_confirm, primary=True, width=168, height=32, master_bg=T.WARN_BG)
        self._btn.pack(pady=10)

    def set_reason(self, reason: str | None) -> None:
        title, desc = T.TAKEOVER_TEXT.get(reason or "", ("需要人工处理当前页面", "完成后点「我已处理，继续」"))
        is_pay = reason == "payment"
        bg = T.OK_BG if is_pay else T.WARN_BG
        accent = T.OK if is_pay else T.WARN
        self.configure(bg=bg, highlightbackground=accent)
        self._stripe.configure(bg=accent)
        self._title.master.configure(bg=bg)
        self._title.configure(text=title, bg=bg)
        self._desc.configure(text=desc, bg=bg)
        self._btn.master.configure(bg=bg)
        self._btn.configure(bg=bg)


class ChipGroup(tk.Frame):
    """可点选胶囊组：支持单选、多选以及按点击顺序标注优先级（1. / 2.）。"""

    def __init__(
        self,
        master,
        items: list[str] | None = None,
        *,
        multi: bool = True,
        ordered: bool = False,
        max_cols: int = 4,
        on_change: Callable[[list[str]], None] | None = None,
        master_bg: str = T.CARD,
    ) -> None:
        super().__init__(master, bg=master_bg)
        self._master_bg = master_bg
        self._multi = multi
        self._ordered = ordered
        self._max_cols = max(1, int(max_cols))
        self._on_change = on_change
        self._items: list[str] = []
        self._selected: list[str] = []
        self._labels: dict[str, tk.Label] = {}
        self.set_items(items or [])

    @property
    def selected(self) -> list[str]:
        return list(self._selected)

    def set_items(self, items: list[str], selected: list[str] | None = None) -> None:
        self._items = [str(x).strip() for x in items if str(x).strip()]
        if selected is not None:
            self._selected = [s for s in selected if s in self._items]
        else:
            self._selected = [s for s in self._selected if s in self._items]
        self._rebuild()

    def set_selected(self, selected: list[str], *, notify: bool = False) -> None:
        self._selected = [s for s in selected if s in self._items]
        self._sync_styles()
        if notify and callable(self._on_change):
            self._on_change(list(self._selected))

    def _rebuild(self) -> None:
        for child in list(self.winfo_children()):
            child.destroy()
        self._labels.clear()
        row_frame = None
        for idx, item in enumerate(self._items):
            if idx % self._max_cols == 0:
                row_frame = tk.Frame(self, bg=self._master_bg)
                row_frame.pack(fill="x", pady=(0, 4))
            lbl = tk.Label(
                row_frame,
                text=item,
                font=(T.FONT_FAMILY, T.SIZE_TINY),
                padx=10,
                pady=3,
                cursor="hand2",
                bd=0,
                highlightthickness=1,
            )
            lbl.pack(side="left", padx=(0, 6))
            lbl.bind("<Button-1>", lambda _e, v=item: self.toggle(v))
            lbl.bind("<Enter>", lambda _e, v=item: self._on_hover(v, True))
            lbl.bind("<Leave>", lambda _e, v=item: self._on_hover(v, False))
            self._labels[item] = lbl
        self._sync_styles()

    def _on_hover(self, item: str, inside: bool) -> None:
        if item in self._selected:
            return
        lbl = self._labels.get(item)
        if lbl is not None:
            lbl.configure(bg=T.SURFACE_HOVER if inside else T.CARD_MUTED)

    def toggle(self, item: str) -> None:
        if item not in self._items:
            return
        if self._multi:
            if item in self._selected:
                self._selected.remove(item)
            else:
                self._selected.append(item)
        else:
            self._selected = [item]
        self._sync_styles()
        if callable(self._on_change):
            self._on_change(list(self._selected))

    def _sync_styles(self) -> None:
        for item, lbl in self._labels.items():
            if item in self._selected:
                prefix = f"{self._selected.index(item) + 1}. " if (self._multi and self._ordered) else ""
                lbl.configure(
                    text=f"{prefix}{item}",
                    bg=T.ACCENT,
                    fg=T.ACCENT_FG,
                    highlightbackground=T.ACCENT,
                )
            else:
                lbl.configure(
                    text=item,
                    bg=T.CARD_MUTED,
                    fg=T.TEXT,
                    highlightbackground=T.BORDER_STRONG,
                )


class ToggleSwitch(tk.Canvas):
    """极简拨动开关（iOS / Vercel 风格）：替代原生 tk.Checkbutton，支持平滑滑动动画。"""

    def __init__(
        self,
        master,
        text: str = "",
        variable: tk.BooleanVar | None = None,
        command: Callable[[bool], None] | None = None,
        *,
        master_bg: str | None = None,
        font_size: int = T.SIZE_SMALL,
        track_w: int = 34,
        track_h: int = 18,
    ) -> None:
        self._text = text
        self.variable = variable if variable is not None else tk.BooleanVar(value=False)
        self._command = command
        self._font_size = font_size
        self._font = (T.FONT_FAMILY, font_size)
        self._track_w = track_w
        self._track_h = track_h
        self._hover = False
        self._enabled = True
        self._knob_pos = 1.0 if self.variable.get() else 0.0
        self._anim_id: str | None = None

        if master_bg is None:
            try:
                master_bg = str(master.cget("bg"))
            except Exception:
                master_bg = T.CARD

        text_w = 0
        if text:
            if _has_font():
                try:
                    text_w = tk.font.Font(family=T.FONT_FAMILY, size=font_size).measure(text)
                except Exception:
                    text_w = len(text) * font_size
            else:
                text_w = len(text) * font_size
        total_w = track_w + (10 + text_w + 4 if text else 2)
        total_h = max(track_h + 4, 22)

        super().__init__(
            master,
            width=total_w,
            height=total_h,
            bg=master_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self._trace_id = self.variable.trace_add("write", self._on_var_changed)
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)
        self.bind("<Destroy>", self._on_destroy)
        self._draw()

    def _on_destroy(self, event=None) -> None:
        if event is not None and event.widget is not self:
            return
        if self._anim_id is not None:
            try:
                self.after_cancel(self._anim_id)
            except Exception:
                pass
            self._anim_id = None
        if self._trace_id:
            try:
                self.variable.trace_remove("write", self._trace_id)
            except Exception:
                pass
            self._trace_id = ""

    def get(self) -> bool:
        return bool(self.variable.get())

    def set(self, value: bool) -> None:
        self.variable.set(bool(value))

    def toggle(self) -> None:
        if not self._enabled:
            return
        new_val = not bool(self.variable.get())
        self.variable.set(new_val)
        if callable(self._command):
            self._command(new_val)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        self.configure(cursor="hand2" if enabled else "arrow")
        self._draw()

    def _on_enter(self, _event=None) -> None:
        self._hover = True
        self._draw()

    def _on_leave(self, _event=None) -> None:
        self._hover = False
        self._draw()

    def _on_click(self, _event=None) -> None:
        self.toggle()

    def _on_var_changed(self, *_args) -> None:
        target = 1.0 if self.variable.get() else 0.0
        self._animate_to(target)

    def _animate_to(self, target: float) -> None:
        if self._anim_id is not None:
            try:
                self.after_cancel(self._anim_id)
            except Exception:
                pass
            self._anim_id = None
        step_size = 0.25
        if abs(self._knob_pos - target) <= step_size:
            self._knob_pos = target
            self._draw()
            return
        self._knob_pos += step_size if target > self._knob_pos else -step_size
        self._draw()
        try:
            self._anim_id = self.after(14, lambda: self._animate_to(target))
        except tk.TclError:
            self._anim_id = None

    def _draw(self) -> None:
        try:
            self.delete("all")
        except tk.TclError:
            return
        h = self.winfo_height() or max(self._track_h + 4, 22)
        ty1 = (h - self._track_h) / 2.0
        ty2 = ty1 + self._track_h
        tx1 = 1.0
        tx2 = tx1 + self._track_w

        is_on = bool(self.variable.get())
        if not self._enabled:
            track_color = T.BORDER
        elif is_on:
            track_color = T.TOGGLE_ON_HOVER if self._hover else T.TOGGLE_ON
        else:
            track_color = T.TOGGLE_OFF_HOVER if self._hover else T.TOGGLE_OFF

        round_rect(self, tx1, ty1, tx2, ty2, self._track_h / 2.0, fill=track_color, outline="")

        pad = 2.0
        d = self._track_h - pad * 2.0
        kx = tx1 + pad + self._knob_pos * (self._track_w - self._track_h)
        ky = ty1 + pad
        self.create_oval(kx, ky, kx + d, ky + d, fill=T.CARD, outline="")

        if self._text:
            fg = T.TEXT_FAINT if not self._enabled else (T.TEXT if (is_on or self._hover) else T.TEXT_MUTED)
            self.create_text(tx2 + 8, h / 2.0, text=self._text, anchor="w", fill=fg, font=self._font)


class ModernEntry(tk.Frame):
    """现代输入框：带内边距、悬停描边与聚焦纯黑高亮。"""

    def __init__(
        self,
        master,
        textvariable: tk.Variable | None = None,
        *,
        font_size: int = T.SIZE_BODY,
        bg: str = T.CARD,
    ) -> None:
        super().__init__(
            master,
            bg=bg,
            highlightthickness=1,
            highlightbackground=T.BORDER,
            highlightcolor=T.ACCENT,
            padx=8,
            pady=4,
        )
        self._focused = False
        self._hover = False
        self.entry = tk.Entry(
            self,
            textvariable=textvariable,
            bg=bg,
            fg=T.TEXT,
            insertbackground=T.ACCENT,
            selectbackground=T.BG_ALT,
            selectforeground=T.TEXT,
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=(T.FONT_FAMILY, font_size),
        )
        self.entry.pack(fill="x", expand=True)
        self.entry.bind("<FocusIn>", self._on_focus_in)
        self.entry.bind("<FocusOut>", self._on_focus_out)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.entry.bind("<Enter>", self._on_enter)
        self.entry.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", lambda _e: self.entry.focus_set())

    def _sync_border(self) -> None:
        if self._focused:
            color = T.ACCENT
        elif self._hover:
            color = T.BORDER_STRONG
        else:
            color = T.BORDER
        self.configure(highlightbackground=color)

    def _on_focus_in(self, _event=None) -> None:
        self._focused = True
        self._sync_border()

    def _on_focus_out(self, _event=None) -> None:
        self._focused = False
        self._sync_border()

    def _on_enter(self, _event=None) -> None:
        self._hover = True
        self._sync_border()

    def _on_leave(self, _event=None) -> None:
        self._hover = False
        self._sync_border()

    def get(self) -> str:
        return self.entry.get()

    def focus_set(self) -> None:
        self.entry.focus_set()
