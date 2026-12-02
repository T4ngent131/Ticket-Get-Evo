"""自绘控件：卡片、胶囊按钮、状态时间轴、进度条、标签。

tkinter 原生控件在 Windows 上外观很旧，这里全部用 Canvas 自绘，
好处是能精确控制圆角、描边、间距，并且跨 DPI 表现一致。
"""

from __future__ import annotations

import tkinter as tk
from typing import Callable

from gui import theme as T


def round_rect(canvas: tk.Canvas, x1: int, y1: int, x2: int, y2: int, radius: int, **kwargs):
    """在 Canvas 上画圆角矩形（用多边形 + 平滑曲线模拟）。"""
    points = [
        x1 + radius, y1, x2 - radius, y1, x2, y1,
        x2, y1 + radius, x2, y2 - radius, x2, y2,
        x2 - radius, y2, x1 + radius, y2, x1, y2,
        x1, y2 - radius, x1, y1 + radius, x1, y1,
    ]
    return canvas.create_polygon(points, smooth=True, splinesteps=12, **kwargs)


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
    """胶囊按钮：黑底白字（主）/ 透明底描边（次）/ 危险红（danger）/ 轻量透明（ghost）。"""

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
    ):
        self._text = text
        self._command = command
        self._primary = primary
        self._danger = danger
        self._ghost = ghost
        self._hover = False
        self._enabled = True
        weight = "bold" if (bold or primary) else "normal"
        self._font = (T.FONT_FAMILY, font_size, weight)
        self._height = height
        if master_bg is None:
            try:
                master_bg = str(master.cget("bg"))
            except Exception:
                master_bg = T.BG
        text_width = tk.font.Font(family=T.FONT_FAMILY, size=font_size, weight=weight).measure(text) if _has_font() else len(text) * 8
        canvas_width = width or max(68, text_width + 24)
        super().__init__(master, width=canvas_width, height=height,
                         bg=master_bg, highlightthickness=0, bd=0, cursor="hand2")
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)
        self._draw()

    def _on_enter(self, _event=None) -> None:
        self._hover = True
        self._draw()

    def _on_leave(self, _event=None) -> None:
        self._hover = False
        self._draw()

    def _on_click(self, _event=None) -> None:
        if self._enabled and self._command:
            self._command()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        self.configure(cursor="hand2" if enabled else "arrow")
        self._draw()

    def set_text(self, text: str) -> None:
        self._text = text
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        width = self.winfo_width() or int(self["width"])
        height = self.winfo_height() or self._height
        if width <= 2:
            return
        if self._primary:
            fill = T.ACCENT if self._enabled else T.BORDER_STRONG
            if self._hover and self._enabled:
                fill = T.ACCENT_HOVER
            outline = fill
            text_color = T.ACCENT_FG
        elif self._danger:
            if not self._enabled:
                fill = T.CARD_MUTED
                outline = T.BORDER
                text_color = T.TEXT_FAINT
            else:
                fill = T.DANGER_BG if self._hover else T.CARD
                outline = T.DANGER if self._hover else T.DANGER_BORDER
                text_color = T.DANGER
        elif self._ghost:
            fill = T.SURFACE_HOVER if (self._hover and self._enabled) else str(self["bg"])
            outline = ""
            text_color = T.TEXT if self._enabled else T.TEXT_FAINT
        else:
            fill = T.CARD_MUTED if not self._hover or not self._enabled else T.SURFACE_HOVER
            outline = T.BORDER_STRONG if self._enabled else T.BORDER
            text_color = T.TEXT if self._enabled else T.TEXT_FAINT
        round_rect(self, 1, 1, width - 1, height - 1, min(height // 2, T.RADIUS_PILL),
                   fill=fill, outline=outline, width=1 if outline else 0)
        self.create_text(width // 2, height // 2, text=self._text,
                         fill=text_color, font=self._font)


class ScrollFrame(tk.Frame):
    """可垂直滚动的容器：内容放 self.body。"""

    def __init__(self, master, bg: str = T.BG, **kwargs):
        super().__init__(master, bg=bg, **kwargs)
        self._canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self._canvas.pack(side="left", fill="both", expand=True)
        self._bar = tk.Scrollbar(self, orient="vertical", command=self._canvas.yview,
                                 width=8, bd=0, relief="flat", troughcolor=T.BG,
                                 bg=T.BORDER, activebackground=T.BORDER_STRONG)
        self._bar.pack(side="right", fill="y")
        self._canvas.configure(yscrollcommand=self._on_scroll)
        self.body = tk.Frame(self._canvas, bg=bg)
        self._window = self._canvas.create_window(0, 0, window=self.body, anchor="nw")
        self.body.bind("<Configure>", self._sync)
        self._canvas.bind("<Configure>", self._resize)
        self._canvas.bind("<Enter>", self._bind_wheel)
        self._canvas.bind("<Leave>", self._unbind_wheel)

    def _sync(self, _event=None) -> None:
        self._canvas.configure(scrollregion=self._canvas.bbox("all"))

    def _resize(self, event) -> None:
        self._canvas.itemconfigure(self._window, width=event.width)
        self._sync()

    def _on_scroll(self, first: str, last: str) -> None:
        # 内容不足一屏时隐藏滚动条，避免出现一条没用的灰条
        if float(first) <= 0.0 and float(last) >= 1.0:
            self._bar.pack_forget()
        elif not self._bar.winfo_ismapped():
            self._bar.pack(side="right", fill="y")
        self._bar.set(first, last)

    def _bind_wheel(self, _event=None) -> None:
        self._canvas.bind_all("<MouseWheel>", self._on_wheel)

    def _unbind_wheel(self, _event=None) -> None:
        self._canvas.unbind_all("<MouseWheel>")

    def _on_wheel(self, event) -> None:
        self._canvas.yview_scroll(int(-event.delta / 120), "units")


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
        super().__init__(master, width=200, height=height, bg=master_bg, highlightthickness=0, bd=0, cursor="hand2")
        self._menu = tk.Menu(self, tearoff=0, bg=T.CARD, fg=T.TEXT,
                             activebackground=T.BG_ALT, activeforeground=T.TEXT,
                             font=(T.FONT_FAMILY, T.SIZE_BODY), bd=1)
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<Button-1>", self._open_menu)
        self.set_options(self._items, self.var.get())

    def _set_hover(self, state: bool) -> None:
        self._hover = state
        self._draw()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        self.configure(cursor="hand2" if enabled else "arrow")
        self._draw()

    def set_options(self, options: list[str], selected: str | None = None) -> None:
        self._items = list(options)
        self._menu.delete(0, "end")
        for opt in self._items:
            self._menu.add_command(label=opt, command=lambda v=opt: self._pick(v))
        if selected is not None:
            self.var.set(selected)
        self._draw()

    def _pick(self, value: str) -> None:
        self.var.set(value)
        self._draw()
        if callable(self._command):
            self._command(value)

    def _open_menu(self, _event=None) -> None:
        if not self._enabled or not self._items:
            return
        x = self.winfo_rootx()
        y = self.winfo_rooty() + self.winfo_height() + 2
        try:
            self._menu.tk_popup(x, y)
        finally:
            self._menu.grab_release()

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
        super().__init__(master, bg=T.BG_ALT, padx=2, pady=2)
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
            self._buttons[item] = lbl
        self._sync()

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
            self._labels[item] = lbl
        self._sync_styles()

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
