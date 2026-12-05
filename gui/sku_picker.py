"""选票页可视化格子点选弹窗：抓一张真机截图 + 容器框，点选场次/票档序号实现零 OCR 直击。"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable
import tkinter as tk

from core.device import Device
from core.driver import Driver, OptionBox
from core.pixel_probe import is_sku_card_available
from core.selectors import load_selectors
from gui import theme as T
from gui.dialogs import apply_window_icon
from gui.widgets import Pill


@dataclass
class SkuSnapshot:
    image: object
    sessions: list[OptionBox]
    prices: list[OptionBox]
    price_available: dict[int, bool | None]


def capture_sku_snapshot(serial: str = "", platform: str = "damai") -> SkuSnapshot:
    """从当前手机选票页抓取截图与场次/票档容器框。"""
    logger = logging.getLogger("ticketbot.sku_picker")
    device = Device(serial)
    device.connect()
    selectors = load_selectors(platform or "damai")
    driver = Driver(device, selectors, logger, enable_ocr_fallback=False)
    img = device.screenshot_image()
    disp = device.display_size()
    with driver.frame():
        sessions = driver.list_option_boxes("session")
        prices = driver.list_option_boxes("price")
    avail: dict[int, bool | None] = {}
    for p in prices:
        avail[p.index] = is_sku_card_available(img, p.bounds_tuple, screen_size=disp)
    return SkuSnapshot(image=img, sessions=sessions, prices=prices, price_available=avail)


class SkuPickerDialog(tk.Toplevel):
    """在手机选票页截图上直接点选场次与票档格子，生成 1-based 序号。"""

    def __init__(
        self,
        master,
        snapshot: SkuSnapshot,
        *,
        initial_sessions: list[int] | None = None,
        initial_prices: list[int] | None = None,
        on_apply: Callable[[list[int], list[int]], None] | None = None,
    ) -> None:
        super().__init__(master)
        self.snapshot = snapshot
        self.on_apply = on_apply
        self.sel_sessions: list[int] = list(initial_sessions or [])
        self.sel_prices: list[int] = list(initial_prices or [])
        self._photo = None
        self._hit_rects: list[tuple[str, int, int, int, int, int]] = []

        self.title("从选票页点选格子（零 OCR 序号）")
        self.configure(bg=T.BG)
        self.transient(master)
        apply_window_icon(self)

        img = snapshot.image
        iw, ih = img.size
        max_h = 640
        scale = min(1.0, max_h / max(1, ih))
        self._scale = scale
        cw = max(240, int(iw * scale))
        ch = max(360, int(ih * scale))

        head = tk.Frame(self, bg=T.BG)
        head.pack(fill="x", padx=T.PAD, pady=(T.PAD_S, 4))
        tk.Label(
            head,
            text="点击画面上的场次（蓝框）与票档（橙框）格子，按点击顺序排序",
            bg=T.BG,
            fg=T.TEXT_MUTED,
            font=(T.FONT_FAMILY, T.SIZE_SMALL),
        ).pack(anchor="w")

        self._status = tk.Label(head, text="", bg=T.BG, fg=T.ACCENT, font=(T.FONT_FAMILY, T.SIZE_SMALL, "bold"))
        self._status.pack(anchor="w", pady=(2, 0))

        self._canvas = tk.Canvas(self, width=cw, height=ch, bg="#111111", highlightthickness=1, highlightbackground=T.BORDER)
        self._canvas.pack(padx=T.PAD, pady=4)
        self._canvas.bind("<Button-1>", self._on_canvas_click)

        from PIL import Image, ImageTk

        resized = img.resize((cw, ch), Image.Resampling.BILINEAR)
        self._photo = ImageTk.PhotoImage(resized)
        self._redraw()

        foot = tk.Frame(self, bg=T.BG)
        foot.pack(fill="x", padx=T.PAD, pady=T.PAD_S)
        Pill(foot, "应用序号", self._apply, primary=True, width=92, height=30, master_bg=T.BG).pack(side="right")
        Pill(foot, "取消", self.destroy, width=72, height=30, master_bg=T.BG).pack(side="right", padx=(0, 8))
        Pill(foot, "清空重选", self._clear, width=82, height=30, master_bg=T.BG).pack(side="left")

        self.grab_set()

    def _redraw(self) -> None:
        self._canvas.delete("all")
        if self._photo is not None:
            self._canvas.create_image(0, 0, anchor="nw", image=self._photo)
        self._hit_rects.clear()
        s = self._scale

        def _draw_group(kind: str, boxes: list[OptionBox], selected: list[int], base_color: str) -> None:
            for b in boxes:
                x1, y1, x2, y2 = int(b.x1 * s), int(b.y1 * s), int(b.x2 * s), int(b.y2 * s)
                is_sel = b.index in selected
                avail = self.snapshot.price_available.get(b.index, True) if kind == "price" else True
                color = "#10B981" if is_sel else ("#9CA3AF" if avail is False else base_color)
                width = 3 if is_sel else 2
                self._canvas.create_rectangle(x1, y1, x2, y2, outline=color, width=width)
                prefix = "场" if kind == "session" else "档"
                suffix = "(无票)" if (kind == "price" and avail is False) else ""
                tag = f"{prefix}{b.index}{suffix}"
                if is_sel:
                    tag = f"✓{tag}"
                self._canvas.create_rectangle(x1, max(0, y1 - 16), x1 + len(tag) * 11 + 8, y1 + 2, fill=color, outline="")
                self._canvas.create_text(x1 + 4, max(8, y1 - 7), anchor="w", text=tag, fill="#FFFFFF", font=(T.FONT_FAMILY, 9, "bold"))
                self._hit_rects.append((kind, b.index, x1, y1, x2, y2))

        _draw_group("session", self.snapshot.sessions, self.sel_sessions, "#2563EB")
        _draw_group("price", self.snapshot.prices, self.sel_prices, "#EA580C")
        s_txt = ", ".join(str(i) for i in self.sel_sessions) or "未选"
        p_txt = ", ".join(str(i) for i in self.sel_prices) or "未选"
        self._status.configure(text=f"已选场次序号：[{s_txt}]    已选票档序号：[{p_txt}]")

    def _on_canvas_click(self, event) -> None:
        for kind, idx, x1, y1, x2, y2 in reversed(self._hit_rects):
            if x1 <= event.x <= x2 and y1 <= event.y <= y2:
                target = self.sel_sessions if kind == "session" else self.sel_prices
                if idx in target:
                    target.remove(idx)
                else:
                    target.append(idx)
                self._redraw()
                return

    def _clear(self) -> None:
        self.sel_sessions.clear()
        self.sel_prices.clear()
        self._redraw()

    def _apply(self) -> None:
        if self.on_apply is not None:
            self.on_apply(list(self.sel_sessions), list(self.sel_prices))
        self.destroy()
