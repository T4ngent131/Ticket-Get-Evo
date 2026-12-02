"""全局统一现代模态弹窗：替代原生 simpledialog / messagebox。

所有提示、确认、文本输入弹窗均遵循当前极简浅色设计令牌（#F5F5F4 / #FFFFFF / #0A0A0A），
使用 ModernEntry 与 Pill 按钮，并在关闭时自动恢复父级 Toplevel 的模态锁定。
"""

from __future__ import annotations

import tkinter as tk

from core.paths import resolve_resource
from gui import theme as T
from gui.widgets import ModernEntry, Pill


def apply_window_icon(win: tk.Misc) -> None:
    """为窗口或弹窗应用 Ticket-Get 图标。"""
    try:
        ico = resolve_resource("assets", "app.ico")
        if ico.is_file():
            win.iconbitmap(str(ico))
    except Exception:
        pass


def center_on_parent(win: tk.Toplevel, parent: tk.Misc | None) -> None:
    """将弹窗居中定位在父窗口（或屏幕）中央，并限制在屏幕范围内。"""
    win.update_idletasks()
    w = max(win.winfo_reqwidth(), win.winfo_width())
    h = max(win.winfo_reqheight(), win.winfo_height())
    sw = win.winfo_screenwidth()
    sh = win.winfo_screenheight()
    if parent is not None and parent.winfo_exists() and parent.winfo_ismapped():
        px = parent.winfo_rootx() + (parent.winfo_width() - w) // 2
        py = parent.winfo_rooty() + (parent.winfo_height() - h) // 2
    else:
        px = (sw - w) // 2
        py = (sh - h) // 2
    x = max(16, min(px, sw - w - 16))
    y = max(16, min(py, sh - h - 48))
    win.geometry(f"+{x}+{y}")


class _BaseModal(tk.Toplevel):
    """现代极简模态基类：白底卡片 + 底部胶囊按钮 + 父窗口 grab 恢复。"""

    def __init__(self, parent: tk.Misc | None, title: str, *, width: int = 400) -> None:
        super().__init__(parent)
        self._parent_ref = parent
        self.title(title)
        self.configure(bg=T.BG)
        self.resizable(False, False)
        apply_window_icon(self)
        if parent is not None:
            try:
                self.transient(parent)
            except Exception:
                pass

        outer = tk.Frame(self, bg=T.BG, padx=T.PAD, pady=T.PAD)
        outer.pack(fill="both", expand=True)

        self.card = tk.Frame(
            outer,
            bg=T.CARD,
            highlightthickness=1,
            highlightbackground=T.BORDER,
            padx=18,
            pady=16,
            width=width,
        )
        self.card.pack(fill="both", expand=True)

        tk.Label(
            self.card,
            text=title,
            bg=T.CARD,
            fg=T.TEXT,
            font=(T.FONT_FAMILY, T.SIZE_H1, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 8))

        self.body = tk.Frame(self.card, bg=T.CARD)
        self.body.pack(fill="both", expand=True)

        self.footer = tk.Frame(outer, bg=T.BG)
        self.footer.pack(fill="x", pady=(12, 0))

        self.bind("<Escape>", lambda _e: self._on_cancel())
        self.bind("<Return>", lambda _e: self._on_ok())
        self.protocol("WM_DELETE_WINDOW", self._on_cancel)

    def _finish(self) -> None:
        try:
            self.grab_release()
        except Exception:
            pass
        self.destroy()
        if isinstance(self._parent_ref, tk.Toplevel):
            try:
                if self._parent_ref.winfo_exists():
                    self._parent_ref.grab_set()
                    self._parent_ref.focus_set()
            except Exception:
                pass

    def _on_ok(self) -> None:
        self._finish()

    def _on_cancel(self) -> None:
        self._finish()


class TextInputDialog(_BaseModal):
    """现代单行文本输入弹窗（替代 simpledialog.askstring）。"""

    def __init__(
        self,
        parent: tk.Misc | None,
        title: str,
        prompt: str,
        *,
        initial: str = "",
        ok_text: str = "确定",
        cancel_text: str = "取消",
    ) -> None:
        super().__init__(parent, title, width=380)
        self.result: str | None = None
        self._var = tk.StringVar(value=initial)

        tk.Label(
            self.body,
            text=prompt,
            bg=T.CARD,
            fg=T.TEXT_MUTED,
            font=(T.FONT_FAMILY, T.SIZE_SMALL),
            wraplength=344,
            justify="left",
            anchor="w",
        ).pack(fill="x", pady=(0, 8))

        self._entry = ModernEntry(self.body, textvariable=self._var, font_size=T.SIZE_BODY)
        self._entry.pack(fill="x")

        Pill(self.footer, ok_text, self._on_ok, primary=True, width=78, height=30, master_bg=T.BG).pack(side="right")
        Pill(self.footer, cancel_text, self._on_cancel, width=74, height=30, master_bg=T.BG).pack(side="right", padx=(0, 8))

        self.after_idle(self._focus_input)

    def _focus_input(self) -> None:
        try:
            self._entry.focus_set()
            if self._var.get():
                self._entry.entry.selection_range(0, "end")
        except Exception:
            pass

    def _on_ok(self) -> None:
        self.result = self._var.get()
        self._finish()

    def _on_cancel(self) -> None:
        self.result = None
        self._finish()


class ConfirmDialog(_BaseModal):
    """现代确认弹窗（替代 messagebox.askyesno）。"""

    def __init__(
        self,
        parent: tk.Misc | None,
        title: str,
        message: str,
        *,
        ok_text: str = "确定",
        cancel_text: str = "取消",
        danger: bool = False,
    ) -> None:
        super().__init__(parent, title, width=380)
        self.result: bool = False

        tk.Label(
            self.body,
            text=message,
            bg=T.CARD,
            fg=T.TEXT_MUTED,
            font=(T.FONT_FAMILY, T.SIZE_BODY),
            wraplength=344,
            justify="left",
            anchor="w",
        ).pack(fill="x")

        Pill(
            self.footer,
            ok_text,
            self._on_ok,
            primary=not danger,
            danger=danger,
            width=88,
            height=30,
            master_bg=T.BG,
        ).pack(side="right")
        Pill(self.footer, cancel_text, self._on_cancel, width=74, height=30, master_bg=T.BG).pack(side="right", padx=(0, 8))

    def _on_ok(self) -> None:
        self.result = True
        self._finish()

    def _on_cancel(self) -> None:
        self.result = False
        self._finish()


class InfoDialog(_BaseModal):
    """现代信息提示弹窗（替代 messagebox.showinfo）。"""

    def __init__(self, parent: tk.Misc | None, title: str, message: str, *, ok_text: str = "知道了") -> None:
        super().__init__(parent, title, width=380)
        tk.Label(
            self.body,
            text=message,
            bg=T.CARD,
            fg=T.TEXT_MUTED,
            font=(T.FONT_FAMILY, T.SIZE_BODY),
            wraplength=344,
            justify="left",
            anchor="w",
        ).pack(fill="x")
        Pill(self.footer, ok_text, self._on_ok, primary=True, width=84, height=30, master_bg=T.BG).pack(side="right")


def _run_modal(dlg: _BaseModal, parent: tk.Misc | None) -> None:
    center_on_parent(dlg, parent)
    try:
        dlg.grab_set()
    except Exception:
        pass
    dlg.wait_window()


def ask_text(
    parent: tk.Misc | None,
    title: str,
    prompt: str,
    *,
    initial: str = "",
    ok_text: str = "确定",
    cancel_text: str = "取消",
) -> str | None:
    dlg = TextInputDialog(parent, title, prompt, initial=initial, ok_text=ok_text, cancel_text=cancel_text)
    _run_modal(dlg, parent)
    return dlg.result


def ask_confirm(
    parent: tk.Misc | None,
    title: str,
    message: str,
    *,
    ok_text: str = "确定",
    cancel_text: str = "取消",
    danger: bool = False,
) -> bool:
    dlg = ConfirmDialog(parent, title, message, ok_text=ok_text, cancel_text=cancel_text, danger=danger)
    _run_modal(dlg, parent)
    return dlg.result


def show_info(parent: tk.Misc | None, title: str, message: str, *, ok_text: str = "知道了") -> None:
    dlg = InfoDialog(parent, title, message, ok_text=ok_text)
    _run_modal(dlg, parent)
