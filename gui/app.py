"""GUI 主窗口：左侧任务与操作，右侧实时日志，顶部状态时间轴。

界面只读 AppState 快照，所有业务动作走 tui.runner（复用 core/），
定时器每 120ms 刷新一次，不做阻塞式等待。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
import tkinter.ttk as ttk  # noqa: F401  (HistoryDialog 用 Treeview)

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.config_loader import load_config
from core.device import AdbDeviceInfo, list_adb_devices
from core.errors import ConfigError
from core.logger import setup_logger
from core.paths import resolve_resource, writable_root
from core.show_store import ShowEntry, ShowStore
from core.version import APP_VERSION
from gui import theme as T
from gui.dialogs import apply_window_icon, ask_confirm
from gui.widgets import (
    ActionBanner,
    Badge,
    Card,
    Metric,
    MeterBar,
    ModernSelect,
    Pill,
    ScrollFrame,
    SegmentControl,
    SlimScrollbar,
    Timeline,
    ToggleSwitch,
    round_rect,
)
from tui.state import AppState

CONFIG_DIR = resolve_resource("config", "shows")
REFRESH_MS = 120


def open_path(target: Path) -> None:
    """在系统文件管理器中打开目录或文件，失败静默忽略。"""
    try:
        target.mkdir(parents=True, exist_ok=True)
        if sys.platform.startswith("win"):
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])
    except Exception:
        pass


def format_device_badge(devices: list[AdbDeviceInfo], selected_serial: str = "") -> tuple[str, str]:
    """根据当前在线设备列表与用户选择的序列号生成顶栏徽章状态与文案。"""
    online = [d for d in devices if d.is_online]
    unauth = [d for d in devices if d.state == "unauthorized"]
    if selected_serial:
        for dev in online:
            if dev.serial == selected_serial:
                return "connected", f"● {dev.short_label} ▾"
        for dev in unauth:
            if dev.serial == selected_serial:
                return "unauthorized", f"● 待授权 ({selected_serial[:12]}) ▾"
        return "disconnected", f"○ 设备离线 ({selected_serial[:12]}) ▾"

    if len(online) == 1:
        return "connected", f"● {online[0].short_label} ▾"
    if len(online) > 1:
        return "connected", f"● 已连 {len(online)} 台设备 ▾"
    if unauth:
        return "unauthorized", "● 手机待授权 USB 调试 ▾"
    return "disconnected", "○ 未检测到设备 · 点此刷新 ▾"


def probe_adb_devices() -> tuple[str, str]:
    """后台探测 ADB 设备连接状态，返回 (status, label)。"""
    return format_device_badge(list_adb_devices())


def discover_configs(config_dir: Path | None = None) -> list[Path]:
    """列出 config/shows 下的全部场次配置。"""
    directory = config_dir if config_dir is not None else resolve_resource("config", "shows")
    if not directory.is_dir():
        return []
    return sorted(path for path in directory.glob("*.yaml") if path.is_file())


class SectionTitle(tk.Frame):
    """小节标题：大标题 + 可选说明。"""

    def __init__(self, master, title: str, subtitle: str = "", bg: str = T.CARD):
        super().__init__(master, bg=bg)
        tk.Label(self, text=title, bg=bg, fg=T.TEXT,
                 font=(T.FONT_FAMILY, T.SIZE_H2, "bold")).pack(anchor="w")
        if subtitle:
            tk.Label(self, text=subtitle, bg=bg, fg=T.TEXT_FAINT,
                     font=(T.FONT_FAMILY, T.SIZE_TINY), justify="left",
                     wraplength=380).pack(anchor="w", pady=(2, 0))


class Row(tk.Frame):
    """键值行：左键右值。"""

    def __init__(self, master, key: str, value: str = "-", bg: str = T.CARD, mono: bool = False):
        super().__init__(master, bg=bg)
        tk.Label(self, text=key, bg=bg, fg=T.TEXT_MUTED,
                 font=(T.FONT_FAMILY, T.SIZE_SMALL)).pack(side="left")
        font = (T.FONT_MONO, T.SIZE_SMALL) if mono else (T.FONT_FAMILY, T.SIZE_SMALL)
        self._value = tk.Label(self, text=value, bg=bg, fg=T.TEXT, font=font)
        self._value.pack(side="right")

    def set(self, value: str, color: str = T.TEXT) -> None:
        self._value.configure(text=value, fg=color)


class LogView(tk.Frame):
    """日志面板：Text 控件 + 级别着色 + 跟随末尾。

    支持两种模式：
      · 实时：显示当前运行的日志，由 MainWindow._refresh 推送
      · 回放：显示历史日志文件内容，期间冻结实时刷新，直到用户点「返回实时」
    """

    MAX_LINES = 2000

    def __init__(self, master, on_back=None, **kwargs):
        super().__init__(master, bg=T.CARD, **kwargs)
        self._on_back = on_back
        self._history_handler = None
        self.replaying = False
        self._last_seq = 0
        self._line_count = 0
        self._filter_mode = "全部"
        self._cached_lines: list = []
        self._has_placeholder = False

        toolbar = tk.Frame(self, bg=T.CARD)
        toolbar.pack(fill="x", pady=(0, 8))
        self._title = tk.Label(toolbar, text="运行日志", bg=T.CARD, fg=T.TEXT,
                               font=(T.FONT_FAMILY, T.SIZE_H2, "bold"))
        self._title.pack(side="left")
        self._count = tk.Label(toolbar, text="0 行", bg=T.CARD, fg=T.TEXT_FAINT,
                               font=(T.FONT_FAMILY, T.SIZE_TINY))
        self._count.pack(side="left", padx=(8, 10))

        self._filter_seg = SegmentControl(
            toolbar,
            ["全部", "关键", "异常"],
            initial="全部",
            on_change=self._on_filter_change,
            master_bg=T.CARD,
        )
        self._filter_seg.pack(side="left")

        # 「返回实时」只在回放时出现
        self._back_btn = Pill(toolbar, "← 返回实时", self._back_to_live,
                              width=96, height=24, font_size=T.SIZE_TINY, master_bg=T.CARD)
        self._history_btn = Pill(toolbar, "历史", self._open_history_slot,
                                 width=52, height=24, font_size=T.SIZE_TINY, ghost=True, master_bg=T.CARD)
        self._clear_btn = Pill(toolbar, "清空", self.clear,
                               width=52, height=24, font_size=T.SIZE_TINY, ghost=True, master_bg=T.CARD)
        self._copy_btn = Pill(toolbar, "复制", self._copy_all,
                              width=52, height=24, font_size=T.SIZE_TINY, ghost=True, master_bg=T.CARD)
        self._follow = tk.BooleanVar(value=True)
        self._follow_toggle = ToggleSwitch(
            toolbar,
            text="自动滚动",
            variable=self._follow,
            master_bg=T.CARD,
            font_size=T.SIZE_TINY,
            track_w=30,
            track_h=16,
        )
        self._follow_toggle.pack(side="right")
        self._history_btn.pack(side="right", padx=(0, 6))
        self._clear_btn.pack(side="right", padx=(0, 2))
        self._copy_btn.pack(side="right", padx=(0, 2))

        wrap = tk.Frame(self, bg=T.CARD, bd=0, highlightthickness=1, highlightbackground=T.BORDER)
        wrap.pack(fill="both", expand=True)
        self.text = tk.Text(
            wrap, bg=T.CARD, fg=T.TEXT, bd=0, highlightthickness=0,
            font=(T.FONT_MONO, T.SIZE_SMALL), wrap="word",
            padx=12, pady=10, spacing1=2, spacing3=2, insertwidth=0,
            state="disabled",
        )
        self.text.pack(side="left", fill="both", expand=True)
        scrollbar = SlimScrollbar(wrap, command=self.text.yview, trough_bg=T.CARD)
        scrollbar.pack(side="right", fill="y")
        self.text.configure(yscrollcommand=scrollbar.set, cursor="arrow")

        for level, color in T.LEVEL_COLORS.items():
            self.text.tag_configure(level, foreground=color, font=(
                T.FONT_MONO, T.SIZE_SMALL, "bold" if level in ("RESULT", "ERROR") else "normal"))
        self.text.tag_configure("ts", foreground=T.TEXT_FAINT)
        self.text.tag_configure("module", foreground=T.TEXT_FAINT)
        self.text.tag_configure("placeholder", foreground=T.TEXT_FAINT, font=(T.FONT_FAMILY, T.SIZE_SMALL))
        self._show_placeholder()

    def _show_placeholder(self) -> None:
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        guide = (
            "三步开始：\n"
            "  1. 手机通过 USB 连接电脑，开启「USB 调试」并确认顶栏显示已连接\n"
            "  2. 在手机上打开目标演出详情页，核对左侧场次、票档与观演人\n"
            "  3. 先点「自检」确认无误，再点「启动抢票」（如需演练可切右上角「演练」模式）\n"
        )
        self.text.insert("end", guide, "placeholder")
        self.text.configure(state="disabled")
        self._has_placeholder = True

    def _matches_filter(self, line) -> bool:
        if self._filter_mode == "全部":
            return True
        level = getattr(line, "level", "INFO")
        if self._filter_mode == "异常":
            return level in ("WARNING", "ERROR")
        # 关键：结果、错误、状态迁移与耗时汇总
        msg = getattr(line, "message", "")
        return level in ("RESULT", "ERROR", "WARNING") or "-->" in msg or "完成 ok=" in msg or "自检完成" in msg

    def _on_filter_change(self, mode: str) -> None:
        self._filter_mode = mode
        if not self.replaying:
            self._last_seq = 0
            self._line_count = 0
            self.render(self._cached_lines)

    def _copy_all(self) -> None:
        try:
            content = self.text.get("1.0", "end").strip()
            self.clipboard_clear()
            self.clipboard_append(content)
        except Exception:
            pass

    def render(self, lines) -> None:
        """增量刷新：只追加新行并裁剪超出 MAX_LINES 的顶部行。回放期间不覆盖历史内容。"""
        if self.replaying:
            return
        self._cached_lines = list(lines) if lines else []
        if not lines:
            if not self._has_placeholder:
                self._show_placeholder()
            self._last_seq = 0
            self._line_count = 0
            self._count.configure(text="0 行")
            return

        if self._has_placeholder:
            self.text.configure(state="normal")
            self.text.delete("1.0", "end")
            self.text.configure(state="disabled")
            self._has_placeholder = False

        filtered = [ln for ln in lines if self._matches_filter(ln)] if self._filter_mode != "全部" else lines

        first_seq = getattr(lines[0], "seq", 0)
        last_seq = getattr(lines[-1], "seq", 0)
        can_append = (
            self._last_seq > 0
            and first_seq > 0
            and last_seq >= self._last_seq
            and first_seq <= self._last_seq + 1
        )

        self.text.configure(state="normal")
        if can_append:
            new_lines = [line for line in filtered if getattr(line, "seq", 0) > self._last_seq]
            for line in new_lines:
                self.text.insert("end", line.ts + "  ", "ts")
                self.text.insert("end", line.message + "\n", line.level)
                self._line_count += 1
            if self._line_count > self.MAX_LINES:
                overflow = self._line_count - self.MAX_LINES
                self.text.delete("1.0", f"{overflow + 1}.0")
                self._line_count = self.MAX_LINES
            self._last_seq = last_seq
        else:
            self.text.delete("1.0", "end")
            visible = filtered[-self.MAX_LINES :]
            for line in visible:
                self.text.insert("end", line.ts + "  ", "ts")
                self.text.insert("end", line.message + "\n", line.level)
            self._line_count = len(visible)
            self._last_seq = last_seq if last_seq > 0 else 0
        self.text.configure(state="disabled")
        self._count.configure(text=f"{len(filtered)} 行" if self._filter_mode != "全部" else f"{len(lines)} 行")
        if self._follow.get():
            self.text.see("end")

    # ------------------------------------------------------------ 历史回放
    def _open_history_slot(self) -> None:
        """按钮回调：转给主窗口打开历史弹窗。"""
        if callable(self._history_handler):
            self._history_handler()

    def set_history_handler(self, handler) -> None:
        self._history_handler = handler

    def replay(self, title: str, entries: list[tuple[str, str]]) -> None:
        """进入回放模式，显示历史日志内容。"""
        self.replaying = True
        self._title.configure(text=f"回放 · {title}", fg=T.ACCENT)
        self._back_btn.pack(side="right", padx=(0, 6))
        self._history_btn.pack(side="right", padx=(0, 6))
        self._count.configure(text=f"{len(entries)} 行")
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        for level, body in entries:
            self.text.insert("end", body + "\n", level)
        self.text.configure(state="disabled")
        self.text.see("1.0")

    def _back_to_live(self) -> None:
        """退出回放，恢复实时日志。"""
        self.replaying = False
        self._last_seq = 0
        self._line_count = 0
        self._title.configure(text="运行日志", fg=T.TEXT)
        self._back_btn.pack_forget()
        self._history_btn.pack(side="right", padx=(0, 10))
        if callable(self._on_back):
            self._on_back()

    def clear(self) -> None:
        self._cached_lines = []
        self._last_seq = 0
        self._line_count = 0
        self._show_placeholder()
        self._count.configure(text="0 行")


class HistoryDialog(tk.Toplevel):
    """运行历史弹窗：列出历史日志，双击或选中后点「回放」。

    数据来自 gui/history.py 对 logs/*.log 的解析，不依赖内存状态，
    所以即使程序重启过也能看到以前的运行记录。
    """

    def __init__(self, master, on_pick=None):
        super().__init__(master)
        self.title("运行历史")
        self.configure(bg=T.BG)
        self.geometry("560x460")
        self.minsize(460, 320)
        self.transient(master)
        try:
            ico = resolve_resource("assets", "app.ico")
            if ico.is_file():
                self.iconbitmap(str(ico))
        except Exception:
            pass
        self._on_pick = on_pick
        self._records: list = []

        # 头部说明
        head = tk.Frame(self, bg=T.BG)
        head.pack(fill="x", padx=T.PAD, pady=(T.PAD, T.PAD_S))
        tk.Label(head, text="运行历史", bg=T.BG, fg=T.TEXT,
                 font=(T.FONT_FAMILY, T.SIZE_H1, "bold")).pack(anchor="w")
        tk.Label(head, text="双击一行回放该次运行的日志；数据来自 logs/ 目录",
                 bg=T.BG, fg=T.TEXT_FAINT,
                 font=(T.FONT_FAMILY, T.SIZE_TINY)).pack(anchor="w")

        # 列表
        wrap = tk.Frame(self, bg=T.CARD, highlightthickness=1, highlightbackground=T.BORDER)
        wrap.pack(fill="both", expand=True, padx=T.PAD)
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "TicketGet.Treeview",
            background=T.CARD,
            fieldbackground=T.CARD,
            foreground=T.TEXT,
            rowheight=30,
            borderwidth=0,
            font=(T.FONT_FAMILY, T.SIZE_SMALL),
        )
        style.map(
            "TicketGet.Treeview",
            background=[("selected", T.BG_ALT)],
            foreground=[("selected", T.TEXT)],
        )
        style.configure(
            "TicketGet.Treeview.Heading",
            background=T.CARD_MUTED,
            foreground=T.TEXT_MUTED,
            relief="flat",
            borderwidth=0,
            font=(T.FONT_FAMILY, T.SIZE_TINY, "bold"),
        )
        style.map("TicketGet.Treeview.Heading", background=[("active", T.SURFACE_HOVER)])
        columns = ("time", "show", "outcome", "lines")
        self.tree = ttk.Treeview(wrap, columns=columns, show="headings", height=12, style="TicketGet.Treeview")
        headings = {
            "time": ("时间", 110),
            "show": ("演出", 200),
            "outcome": ("结果", 90),
            "lines": ("行数", 60),
        }
        for key, (label, width) in headings.items():
            self.tree.heading(key, text=label)
            self.tree.column(key, width=width, anchor="w")
        scroll = SlimScrollbar(wrap, command=self.tree.yview, trough_bg=T.CARD)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", lambda e: self._pick())

        # 结果着色
        self.tree.tag_configure("ok", foreground=T.OK)
        self.tree.tag_configure("warn", foreground=T.WARN)
        self.tree.tag_configure("bad", foreground=T.ERROR)

        # 底部按钮
        foot = tk.Frame(self, bg=T.BG)
        foot.pack(fill="x", padx=T.PAD, pady=T.PAD)
        self._empty = tk.Label(foot, text="", bg=T.BG, fg=T.TEXT_FAINT,
                               font=(T.FONT_FAMILY, T.SIZE_TINY))
        self._empty.pack(side="left")
        Pill(foot, "回放", self._pick, primary=True, width=76, height=28).pack(side="right")
        Pill(foot, "刷新", self.refresh, width=76, height=28).pack(side="right", padx=(0, 8))
        Pill(foot, "关闭", self.destroy, width=76, height=28).pack(side="right", padx=(0, 8))

        self.refresh()
        self.grab_set()

    def refresh(self) -> None:
        """重新扫描 logs/ 目录。"""
        from gui.history import list_runs

        for item in self.tree.get_children():
            self.tree.delete(item)
        self._records = list_runs()
        for index, record in enumerate(self._records):
            tag = "ok" if record.is_success else ("bad" if record.outcome in
                                                  ("RISK_STOP", "PRECHECK_FAIL", "DEVICE_ERROR") else "warn")
            if not record.outcome:
                tag = ""
            self.tree.insert(
                "", "end", iid=str(index),
                values=(record.stamp_text, record.show, record.label, record.log_lines),
                tags=(tag,) if tag else (),
            )
        if self._records:
            self._empty.configure(text=f"共 {len(self._records)} 次运行")
            self.tree.selection_set("0")
        else:
            self._empty.configure(text="还没有历史记录（跑一次任务后这里会有）")

    def _pick(self) -> None:
        """回放选中的那一条。"""
        selection = self.tree.selection()
        if not selection:
            return
        index = int(selection[0])
        if 0 <= index < len(self._records) and callable(self._on_pick):
            self._on_pick(self._records[index])
            self.destroy()


class MainWindow(tk.Tk):
    """主窗口。"""

    def __init__(
        self,
        configs: list[Path] | None = None,
        *,
        mock: bool = False,
        config: Path | None = None,
        store: ShowStore | None = None,
    ):
        super().__init__()
        self.title("Ticket-Get")
        self.geometry("1200x780")
        self.minsize(T.WINDOW_MIN_W, T.WINDOW_MIN_H)
        self.configure(bg=T.BG)

        self.store = store or ShowStore()
        self.mock = mock
        self._explicit_configs = configs
        self.entries: list[ShowEntry] = []
        self.configs: list[Path] = []
        self.state = AppState()
        self.cfg = None
        self._rendered_step_count = -1
        self._log_version = -1
        self._selected = 0
        self._device_status = ("disconnected", "○ 检测设备中…")
        self._probing_device = False
        self._last_probe_at = 0.0
        self.selected_serial = ""
        self._adb_devices: list[AdbDeviceInfo] = []
        self._device_popup: tk.Toplevel | None = None
        from core.updater import UpdateManager

        self._update_manager = UpdateManager()
        self._update_listener = self._on_update_snapshot
        self._update_manager.subscribe(self._update_listener)
        self._update_dialog: tk.Toplevel | None = None

        self._set_window_icon()
        self._init_fonts()
        self._build_ui()
        self._bind_shortcuts()
        self._reload_entries(select_path=config)
        self._trigger_device_probe()
        self._trigger_auto_update_check()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._alive = True
        self._tick_job = self.after(REFRESH_MS, self._tick)

    def _set_window_icon(self) -> None:
        try:
            ico = resolve_resource("assets", "app.ico")
            if ico.is_file():
                self.iconbitmap(str(ico))
        except Exception:
            pass

    def _bind_shortcuts(self) -> None:
        self.bind("<Control-n>", lambda _e: self.new_show())
        self.bind("<Control-N>", lambda _e: self.new_show())
        self.bind("<Return>", lambda _e: self._on_enter_key())
        self.bind("<Escape>", lambda _e: self.stop_run() if self.state.running else None)

    def _on_enter_key(self) -> None:
        if self.state.snapshot_copy().waiting_for_human:
            self.confirm_human()

    # ---------------------------------------------------------- 初始化
    def _init_fonts(self) -> None:
        """统一默认字体，避免 tkinter 默认的宋体。"""
        try:
            import tkinter.font as tkfont

            for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
                tkfont.nametofont(name).configure(family=T.FONT_FAMILY, size=T.SIZE_BODY)
        except Exception:
            pass

    def _build_ui(self) -> None:
        root = tk.Frame(self, bg=T.BG)
        root.pack(fill="both", expand=True, padx=T.PAD, pady=T.PAD)

        self._build_header(root)
        self._banner_host = tk.Frame(root, bg=T.BG)
        self._banner_host.pack(fill="x", pady=(T.PAD_S, 0))
        from gui.update_dialog import UpdateBanner

        self.update_banner = UpdateBanner(
            self._banner_host,
            on_open=self.open_update_dialog,
            on_download=self._start_bg_update_download,
            on_cancel=self._update_manager.cancel_download,
            on_restart=self._install_ready_update,
            on_dismiss=self._update_manager.dismiss_banner,
        )
        body = tk.Frame(root, bg=T.BG)
        body.pack(fill="both", expand=True, pady=(T.PAD, 0))
        body.grid_columnconfigure(0, weight=0, minsize=T.SIDEBAR_W)
        body.grid_columnconfigure(1, weight=1)
        body.grid_rowconfigure(0, weight=1)

        self._build_sidebar(body)
        self._build_main(body)
        self._build_footer(root)

    def _build_header(self, parent) -> None:
        header = tk.Frame(parent, bg=T.BG)
        header.pack(fill="x")

        left = tk.Frame(header, bg=T.BG)
        left.pack(side="left", anchor="w")
        self._logo_img = None
        self.logo_label = None
        try:
            logo_path = resolve_resource("assets", "logo_36.png")
            if logo_path.is_file():
                self._logo_img = tk.PhotoImage(file=str(logo_path))
                self.logo_label = tk.Label(left, image=self._logo_img, bg=T.BG, bd=0)
                self.logo_label.pack(side="left", padx=(0, 10))
        except Exception:
            pass
        tk.Label(
            left,
            text="Ticket-Get",
            bg=T.BG,
            fg=T.TEXT,
            font=(T.FONT_FAMILY, 18, "bold"),
        ).pack(side="left")

        right = tk.Frame(header, bg=T.BG)
        right.pack(side="right", anchor="e")
        self.mode_switch = SegmentControl(
            right,
            ["真机", "演练"],
            initial="演练" if self.mock else "真机",
            on_change=self._on_mode_switch,
            master_bg=T.BG,
        )
        self.mode_switch.pack(side="right", padx=(10, 0))
        self.badge_device = Badge(right, "○ 检测设备中…", fg=T.TEXT_MUTED, bg=T.BG_ALT, master_bg=T.BG)
        self.badge_device.configure(cursor="hand2")
        self.badge_device.bind("<Button-1>", self._open_device_menu)
        self.badge_device.pack(side="right", padx=(8, 0))
        self.badge_mock = Badge(right, "演示模式", fg="#8A5A00", bg=T.WARN_BG, master_bg=T.BG)
        self.badge_status = Badge(right, "待机", fg=T.TEXT_MUTED, bg=T.BG_ALT, master_bg=T.BG)
        self.badge_status.pack(side="right")

    def _build_sidebar(self, parent) -> None:
        # 侧边栏内容可能超过窗口高度，整体放进可滚动容器
        scroller = ScrollFrame(parent, bg=T.BG, width=T.SIDEBAR_W)
        scroller.grid(row=0, column=0, sticky="nsew", padx=(0, T.PAD))
        side = scroller.body

        # 任务卡片
        card = Card(side, title="任务")
        card.pack(fill="x", pady=(0, T.PAD))
        card.body.update_idletasks()
        body = card.body

        tk.Label(body, text="当前场次", bg=T.CARD, fg=T.TEXT_MUTED,
                 font=(T.FONT_FAMILY, T.SIZE_SMALL)).pack(anchor="w")
        self.config_var = tk.StringVar()
        self.config_menu = ModernSelect(
            body,
            self.config_var,
            ["(暂无场次)"],
            command=self._on_config_change,
            master_bg=T.CARD,
        )
        self.config_menu.pack(fill="x", pady=(4, 6))

        crud_row = tk.Frame(body, bg=T.CARD)
        crud_row.pack(fill="x", pady=(0, 10))
        self.btn_new_show = Pill(crud_row, "+ 新建", self.new_show, width=76, height=24, font_size=T.SIZE_TINY, master_bg=T.CARD)
        self.btn_new_show.pack(side="left")
        self.btn_edit_show = Pill(crud_row, "编辑", self.edit_show, width=76, height=24, font_size=T.SIZE_TINY, master_bg=T.CARD)
        self.btn_edit_show.pack(side="left", padx=(6, 0))
        self.btn_del_show = Pill(crud_row, "删除", self.delete_show, danger=True, width=76, height=24, font_size=T.SIZE_TINY, master_bg=T.CARD)
        self.btn_del_show.pack(side="right")

        self.row_platform = Row(body, "平台")
        self.row_platform.pack(fill="x", pady=1)
        self.row_sale = Row(body, "开票")
        self.row_sale.pack(fill="x", pady=1)
        self.row_prices = Row(body, "票档")
        self.row_prices.pack(fill="x", pady=1)
        self.row_qty = Row(body, "票数 / 观演人")
        self.row_qty.pack(fill="x", pady=1)
        self.row_seat = Row(body, "选座")
        self.row_seat.pack(fill="x", pady=(1, 10))
        # 兼容保留（不再单独占一行）
        self.row_show = Row(body, "演出")
        self.row_viewers = Row(body, "观演人")

        buttons = tk.Frame(body, bg=T.CARD)
        buttons.pack(fill="x")
        self.btn_run = Pill(buttons, "启动抢票", self.start_run, primary=True, height=34, master_bg=T.CARD)
        self.btn_run.pack(fill="x")
        row2 = tk.Frame(buttons, bg=T.CARD)
        row2.pack(fill="x", pady=(6, 0))
        self.btn_precheck = Pill(row2, "自检", self.start_precheck, width=76, height=28, master_bg=T.CARD)
        self.btn_precheck.pack(side="left")
        self.btn_leak = Pill(row2, "捡漏", self.start_leak, width=76, height=28, master_bg=T.CARD)
        self.btn_leak.pack(side="left", padx=(6, 0))
        self.btn_stop = Pill(row2, "停止", self.stop_run, danger=True, width=76, height=28, master_bg=T.CARD)
        self.btn_stop.pack(side="right")
        self.btn_stop.set_enabled(False)

        extras = tk.Frame(body, bg=T.CARD)
        extras.pack(fill="x", pady=(8, 0))
        self.auto_leak_var = tk.BooleanVar(value=False)
        self.toggle_auto_leak = ToggleSwitch(
            extras,
            text="售罄自动转捡漏",
            variable=self.auto_leak_var,
            master_bg=T.CARD,
            font_size=T.SIZE_TINY,
            track_w=32,
            track_h=17,
        )
        self.toggle_auto_leak.pack(side="left")

        self.btn_logs = Pill(
            extras,
            "日志目录",
            lambda: open_path(writable_root() / "logs"),
            ghost=True,
            height=22,
            font_size=T.SIZE_TINY,
            master_bg=T.CARD,
        )
        self.btn_logs.pack(side="right")

        # 指标卡片
        metrics = Card(side, title="实时指标")
        metrics.pack(fill="x", pady=(0, T.PAD))
        grid = metrics.body
        grid.grid_columnconfigure(0, weight=1)
        grid.grid_columnconfigure(1, weight=1)
        self.m_chain = Metric(grid, "点击链路")
        self.m_chain.grid(row=0, column=0, sticky="w")
        self.m_try = Metric(grid, "尝试次数")
        self.m_try.grid(row=0, column=1, sticky="w")
        self.m_risk = Metric(grid, "风控计数")
        self.m_risk.grid(row=1, column=0, sticky="w", pady=(10, 0))
        self.m_phase = Metric(grid, "当前阶段")
        self.m_phase.grid(row=1, column=1, sticky="w", pady=(10, 0))
        self.risk_bar = MeterBar(grid, height=5)
        self.risk_bar.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        # 分步耗时已整合到右侧时间轴节点下方，保留空字典兼容
        self._step_rows: dict[str, Row] = {}

    def _build_main(self, parent) -> None:
        main = tk.Frame(parent, bg=T.BG)
        main.grid(row=0, column=1, sticky="nsew")
        main.grid_rowconfigure(2, weight=1)
        main.grid_columnconfigure(0, weight=1)

        # Row 0: 人工接管高对比度行动横幅（平时隐藏）
        self.action_banner = ActionBanner(main, self.confirm_human)

        # Row 1: Hero 状态与倒计时卡片
        status_card = Card(main, padding=T.PAD)
        status_card.grid(row=1, column=0, sticky="ew", pady=(0, T.PAD))
        top = tk.Frame(status_card.body, bg=T.CARD)
        top.pack(fill="x")

        top_left = tk.Frame(top, bg=T.CARD)
        top_left.pack(side="left", fill="x", expand=True)
        self.state_label = tk.Label(top_left, text="待机", bg=T.CARD, fg=T.TEXT,
                                    font=(T.FONT_FAMILY, 16, "bold"))
        self.state_label.pack(anchor="w")
        self.state_hint = tk.Label(top_left, text="选择场次后点「启动抢票」", bg=T.CARD,
                                   fg=T.TEXT_FAINT, font=(T.FONT_FAMILY, T.SIZE_SMALL))
        self.state_hint.pack(anchor="w", pady=(2, 0))

        top_right = tk.Frame(top, bg=T.CARD)
        top_right.pack(side="right", anchor="e")
        self.hero_caption = tk.Label(top_right, text="距离开票", bg=T.CARD, fg=T.TEXT_FAINT,
                                     font=(T.FONT_FAMILY, T.SIZE_TINY))
        self.hero_caption.pack(anchor="e")
        self.hero_value = tk.Label(top_right, text="--:--:--", bg=T.CARD, fg=T.TEXT,
                                   font=(T.FONT_MONO, T.SIZE_HERO, "bold"))
        self.hero_value.pack(anchor="e")

        self.timeline = Timeline(status_card.body, height=60)
        self.timeline.pack(fill="x", pady=(8, 0))

        # Row 2: 日志卡片
        log_card = Card(main, stretch=True)
        log_card.grid(row=2, column=0, sticky="nsew")
        self.log_view = LogView(log_card.body, on_back=self._on_back_to_live)
        self.log_view.set_history_handler(self.open_history)
        self.log_view.pack(fill="both", expand=True)

    def _build_footer(self, parent) -> None:
        footer = tk.Frame(parent, bg=T.BG)
        footer.pack(fill="x", pady=(T.PAD, 0))
        self.footer_label = tk.Label(footer, text="就绪", bg=T.BG, fg=T.TEXT_FAINT,
                                     font=(T.FONT_FAMILY, T.SIZE_SMALL), anchor="w")
        self.footer_label.pack(side="left")

        self.update_btn = Pill(
            footer,
            f"v{APP_VERSION} · 检查更新",
            self.open_update_dialog,
            ghost=True,
            height=22,
            font_size=T.SIZE_TINY,
            master_bg=T.BG,
        )
        self.update_btn.pack(side="right")

        tk.Label(footer, text="Ctrl+N 新建 · Enter 确认接管 · Esc 停止  |", bg=T.BG, fg=T.TEXT_FAINT,
                 font=(T.FONT_FAMILY, T.SIZE_TINY)).pack(side="right", padx=(0, 8))

    # ---------------------------------------------------------- 配置
    def _reload_entries(self, select_path: Path | None = None) -> None:
        if self._explicit_configs is not None:
            entries = [self.store.entry_from_path(p) for p in self._explicit_configs]
        elif self.mock:
            entries = [self.store.ensure_demo_entry()]
        else:
            entries = self.store.list_shows()

        # 同名演出追加序号区分，绝不暴露 .yaml 文件名
        seen: dict[str, int] = {}
        for entry in entries:
            base = entry.display_name
            count = seen.get(base, 0) + 1
            seen[base] = count
            if count > 1:
                entry.display_name = f"{base} ({count})"

        self.entries = entries
        self.configs = [e.path for e in entries]
        if select_path is not None and select_path in self.configs:
            self._selected = self.configs.index(select_path)
        elif self.entries:
            self._selected = min(self._selected, len(self.entries) - 1)
        else:
            self._selected = 0

        labels = [e.display_name for e in self.entries] or ["(暂无场次，点「+ 新建」添加)"]
        self.config_menu.set_options(labels, labels[min(self._selected, len(labels) - 1)])
        self._load_config()

    def _load_config(self) -> None:
        entry = self.current_entry
        if entry is None:
            self.cfg = None
            for row in (self.row_platform, self.row_sale, self.row_prices, self.row_qty, self.row_seat, self.row_show, self.row_viewers):
                row.set("-", T.TEXT_FAINT)
            self.btn_edit_show.set_enabled(False)
            self.btn_del_show.set_enabled(False)
            self.set_footer("暂无场次，请先点「+ 新建」添加")
            return

        can_modify = not entry.is_demo and self._explicit_configs is None
        self.btn_edit_show.set_enabled(can_modify and entry.cfg is not None)
        self.btn_del_show.set_enabled(can_modify)

        if entry.cfg is None:
            self.cfg = None
            self.set_footer(f"场次配置有误：{entry.error}", error=True)
            return
        cfg = entry.cfg
        self.cfg = cfg
        self.row_platform.set(f"{cfg.platform_info.display_name}")
        self.row_sale.set(cfg.show.sale_time.strftime("%m-%d %H:%M:%S"))
        prices_preview = " / ".join(cfg.target.prices[:2]) + ("…" if len(cfg.target.prices) > 2 else "")
        self.row_prices.set(prices_preview or "-")
        self.row_qty.set(f"{cfg.target.quantity} 张 · {'、'.join(cfg.viewers)}")
        self.row_seat.set("转人工选座" if cfg.seat.mode == "manual" else "不需要选座")
        self.row_show.set(cfg.show.name)
        self.row_viewers.set("、".join(cfg.viewers))
        self.set_footer(f"已载入：{entry.display_name}")

    @property
    def current_entry(self) -> ShowEntry | None:
        if not self.entries:
            return None
        return self.entries[min(self._selected, len(self.entries) - 1)]

    @property
    def current_config(self) -> Path | None:
        entry = self.current_entry
        return entry.path if entry is not None else None

    def _on_mode_switch(self, mode_label: str) -> None:
        if self.state.running:
            return
        self.mock = (mode_label == "演练")
        self._explicit_configs = None
        self._reload_entries()
        self._trigger_device_probe()
        self.set_footer("已切换至「演练模式」（使用内置模拟设备）" if self.mock else "已切换至「真机模式」")

    def _trigger_device_probe(self) -> None:
        if self.mock:
            self._device_status = ("mock", "● 内置模拟设备")
            self.badge_device.set("● 内置模拟设备", fg="#8A5A00", bg=T.WARN_BG)
            return
        if self._probing_device:
            return
        self._probing_device = True
        self._last_probe_at = time.time()

        def _worker() -> None:
            devices = list_adb_devices()
            self._adb_devices = devices
            self._device_status = format_device_badge(devices, self.selected_serial)
            self._probing_device = False

        threading.Thread(target=_worker, name="adb-probe", daemon=True).start()

    def select_device(self, serial: str) -> None:
        self._close_device_menu()
        self.selected_serial = (serial or "").strip()
        self._device_status = format_device_badge(self._adb_devices, self.selected_serial)
        self._sync_device_badge()
        if self.selected_serial:
            self.set_footer(f"已切换目标设备：{self.selected_serial}")
        else:
            self.set_footer("已切换为自动选择设备")

    def _close_device_menu(self) -> None:
        popup = getattr(self, "_device_popup", None)
        self._device_popup = None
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

    def _open_device_menu(self, _event=None) -> None:
        if self.mock:
            self.set_footer("当前为演练模式，切换到「真机」后可选择设备")
            return
        if self._device_popup is not None:
            self._close_device_menu()
            return

        popup = tk.Toplevel(self)
        popup.overrideredirect(True)
        popup.configure(bg=T.BORDER_STRONG)
        try:
            popup.transient(self)
        except Exception:
            pass

        inner = tk.Frame(popup, bg=T.CARD, padx=4, pady=6)
        inner.pack(fill="both", expand=True, padx=1, pady=1)

        tk.Label(
            inner,
            text="选择目标设备",
            bg=T.CARD,
            fg=T.TEXT_FAINT,
            font=(T.FONT_FAMILY, T.SIZE_TINY),
            anchor="w",
            padx=10,
            pady=2,
        ).pack(fill="x")

        def _add_row(text: str, *, selected: bool, on_click, fg: str = T.TEXT) -> None:
            prefix = "✓ " if selected else "   "
            row = tk.Label(
                inner,
                text=f"{prefix}{text}",
                bg=T.CARD,
                fg=fg,
                anchor="w",
                padx=10,
                pady=6,
                cursor="hand2",
                font=(T.FONT_FAMILY, T.SIZE_SMALL, "bold" if selected else "normal"),
            )
            row.pack(fill="x")
            row.bind("<Enter>", lambda _e, w=row: w.configure(bg=T.SURFACE_HOVER))
            row.bind("<Leave>", lambda _e, w=row: w.configure(bg=T.CARD))
            row.bind("<Button-1>", lambda _e: on_click())

        _add_row("自动选择（默认）", selected=(self.selected_serial == ""), on_click=lambda: self.select_device(""))

        online = [d for d in self._adb_devices if d.is_online]
        unauth = [d for d in self._adb_devices if d.state == "unauthorized"]

        if online:
            for dev in online:
                _add_row(
                    dev.display_name,
                    selected=(self.selected_serial == dev.serial),
                    on_click=lambda s=dev.serial: self.select_device(s),
                )
        else:
            tk.Label(
                inner,
                text="   未检测到在线设备（请确认已开启 USB 调试）",
                bg=T.CARD,
                fg=T.TEXT_FAINT,
                font=(T.FONT_FAMILY, T.SIZE_TINY),
                anchor="w",
                padx=10,
                pady=6,
            ).pack(fill="x")

        for dev in unauth:
            tk.Label(
                inner,
                text=f"   ○ {dev.serial}（待授权 USB 调试）",
                bg=T.CARD,
                fg=T.WARN,
                font=(T.FONT_FAMILY, T.SIZE_TINY),
                anchor="w",
                padx=10,
                pady=4,
            ).pack(fill="x")

        tk.Frame(inner, bg=T.BG_ALT, height=1).pack(fill="x", padx=8, pady=4)

        def _refresh() -> None:
            self._close_device_menu()
            self._trigger_device_probe(force=True)
            self.set_footer("正在刷新已连设备…")

        _add_row("↻ 刷新设备列表", selected=False, on_click=_refresh, fg=T.TEXT_MUTED)

        popup.update_idletasks()
        w = max(popup.winfo_reqwidth(), 230)
        h = popup.winfo_reqheight()
        x = self.badge_device.winfo_rootx() + self.badge_device.winfo_width() - w
        y = self.badge_device.winfo_rooty() + self.badge_device.winfo_height() + 4
        sw, sh = popup.winfo_screenwidth(), popup.winfo_screenheight()
        x = max(8, min(x, sw - w - 8))
        if y + h > sh - 24:
            y = max(8, self.badge_device.winfo_rooty() - h - 4)
        popup.geometry(f"{w}x{h}+{x}+{y}")

        def _on_outside_click(ev) -> None:
            if self._device_popup is None:
                return
            px1 = popup.winfo_rootx()
            py1 = popup.winfo_rooty()
            px2 = px1 + popup.winfo_width()
            py2 = py1 + popup.winfo_height()
            if not (px1 <= ev.x_root <= px2 and py1 <= ev.y_root <= py2):
                self._close_device_menu()

        popup.bind("<Escape>", lambda _e: self._close_device_menu())
        popup.bind("<Button-1>", _on_outside_click)
        self._device_popup = popup
        try:
            popup.grab_set()
            popup.focus_set()
        except Exception:
            pass

    def _sync_device_badge(self) -> None:
        status, label = self._device_status
        if status == "connected":
            self.badge_device.set(label, fg=T.OK, bg=T.OK_BG)
        elif status in ("unauthorized", "mock"):
            self.badge_device.set(label, fg="#8A5A00", bg=T.WARN_BG)
        else:
            self.badge_device.set(label, fg=T.TEXT_MUTED, bg=T.BG_ALT)

    def _on_config_change(self, name: str) -> None:
        self.config_var.set(name)
        for index, entry in enumerate(self.entries):
            if entry.display_name == name:
                self._selected = index
                break
        self._load_config()

    def new_show(self) -> None:
        if self.state.running:
            self.set_footer("任务运行中不能新建场次", error=True)
            return
        from gui.show_dialog import ShowEditorDialog

        ShowEditorDialog(
            self,
            self.store,
            on_saved=lambda entry: self._on_show_saved(entry),
            default_serial=self.selected_serial,
        )

    def edit_show(self) -> None:
        if self.state.running:
            self.set_footer("任务运行中不能编辑场次", error=True)
            return
        entry = self.current_entry
        if entry is None or entry.is_demo or entry.cfg is None:
            return
        from gui.show_dialog import ShowEditorDialog

        ShowEditorDialog(
            self,
            self.store,
            initial_cfg=entry.cfg,
            existing_path=entry.path,
            on_saved=lambda updated: self._on_show_saved(updated),
            default_serial=self.selected_serial,
        )

    def delete_show(self) -> None:
        if self.state.running:
            self.set_footer("任务运行中不能删除场次", error=True)
            return
        entry = self.current_entry
        if entry is None or entry.is_demo:
            return
        if not ask_confirm(
            self,
            "确认删除",
            f"确定删除场次「{entry.display_name}」吗？",
            ok_text="删除",
            danger=True,
        ):
            return
        self.store.delete_show(entry.path)
        self._reload_entries()
        self.set_footer(f"已删除：{entry.display_name}")

    def _on_show_saved(self, entry: ShowEntry) -> None:
        self._explicit_configs = None
        self._reload_entries(select_path=entry.path)
        self.set_footer(f"已保存：{entry.display_name}")

    # ---------------------------------------------------------- 动作
    def _begin(self, mode: str, label: str) -> bool:
        if self.state.running:
            self.set_footer("已有任务在运行，先点「停止」", error=True)
            return False
        path = self.current_config
        if path is None:
            self.set_footer("没有可用的场次配置", error=True)
            return False
        try:
            cfg = load_config(path)
        except ConfigError as exc:
            self.set_footer(f"配置错误：{exc}", error=True)
            return False
        self.cfg = cfg

        logger = setup_logger(f"{cfg.show.name}-{label}", console=False, prefix_hint="gui")
        self.state.attach_logger(logger)
        logger.info("GUI 启动「%s」模式，场次「%s」", label, cfg.show.name)
        if self.mock:
            logger.info("演示模式：使用内置模拟设备，不会操作真手机")
        elif self.selected_serial:
            logger.info("已指定目标设备：%s", self.selected_serial)

        auto_leak = bool(getattr(self, "auto_leak_var", None) and self.auto_leak_var.get())
        target_serial = self.selected_serial

        def target(stop_event, human_event):
            from core.runner import run_session

            return run_session(
                path, logger, mock=self.mock, mode=mode,
                stop_event=stop_event, human_event=human_event,
                auto_leak=auto_leak,
                serial=target_serial,
            )

        self.state.logs.clear()
        self.log_view.clear()
        self._reset_steps()
        self.state.start(target)
        self.btn_stop.set_enabled(True)
        self.set_footer(f"已启动：{label}")
        return True

    def start_run(self) -> None:
        self._begin("run", "完整流程")

    def start_precheck(self) -> None:
        self._begin("precheck", "自检")

    def start_leak(self) -> None:
        self._begin("leak", "捡漏")

    def stop_run(self) -> None:
        if self.state.running:
            self.state.stop()
            self.set_footer("已请求停止…")
        else:
            self.set_footer("当前没有在跑的任务")

    def confirm_human(self) -> None:
        self.state.confirm_human()
        self.set_footer("已确认人工处理完成，脚本继续")

    # ---------------------------------------------------------- 刷新
    def _tick(self) -> None:
        # 窗口销毁后回调可能仍被排进事件队列，这里做个存活检查，避免 Tcl 报错
        if not getattr(self, "_alive", False):
            return
        try:
            self._refresh()
            self._tick_job = self.after(REFRESH_MS, self._tick)
        except tk.TclError:
            self._alive = False

    def _refresh(self) -> None:
        snap = self.state.snapshot_copy()
        logs, version = self.state.logs.snapshot()

        if version != self._log_version:
            self._log_version = version
            self.log_view.render(logs)

        self.timeline.set_state(snap.state)
        label = T.STATE_LABEL.get(snap.state, snap.state)
        if snap.waiting_for_human:
            label = "需要人工接管"
        elif snap.finished:
            label = "已结束" if snap.exit_code != 0 else "完成"
        self.state_label.configure(text=label)
        self.m_phase.set(label)
        self.m_chain.set(f"{snap.chain_ms} ms",
                         T.OK if snap.chain_ms and snap.chain_ms < 3000 else T.TEXT)
        self.m_try.set(str(snap.attempts))
        self.m_risk.set(f"{snap.risk_count}/3",
                        T.ERROR if snap.risk_count else T.TEXT)
        self.risk_bar.set(min(1.0, snap.risk_count / 3),
                          T.ERROR if snap.risk_count >= 2 else T.WARN)

        if snap.waiting_for_human:
            self.badge_status.set("需要人工接管", fg="#8A5A00", bg=T.WARN_BG)
            self.state_hint.configure(text="请按上方横幅指引操作手机", fg=T.WARN)
            self.action_banner.set_reason(snap.takeover_reason)
            if not self.action_banner.winfo_ismapped():
                self.action_banner.grid(row=0, column=0, sticky="ew", pady=(0, T.PAD))
        else:
            if self.action_banner.winfo_ismapped():
                self.action_banner.grid_forget()
            if snap.running:
                self.badge_status.set("运行中", fg=T.OK, bg=T.OK_BG)
            elif snap.finished:
                ok = snap.exit_code == 0
                self.badge_status.set("已结束" if not ok else "完成",
                                      fg=T.OK if ok else T.ERROR,
                                      bg=T.OK_BG if ok else T.ERROR_BG)
            else:
                self.badge_status.set("待机", fg=T.TEXT_MUTED, bg=T.BG_ALT)
            if snap.finished and snap.exit_code == 0:
                hint, color = "已进入待付款页，请立刻在手机上完成付款", T.OK
            elif snap.finished:
                hint, color = "任务已结束，详情见日志", T.TEXT_FAINT
            elif snap.running:
                hint, color = "正在自动操作手机，请勿触碰", T.TEXT_FAINT
            else:
                hint, color = "选择场次后点「启动抢票」", T.TEXT_FAINT
            self.state_hint.configure(text=hint, fg=color)

        # Hero 大号倒计时 / 链路耗时
        if snap.finished and snap.exit_code == 0:
            self.hero_caption.configure(text="点击链路")
            self.hero_value.configure(text=f"{snap.chain_ms} ms" if snap.chain_ms else "已完成", fg=T.OK)
        elif self.cfg is not None:
            from datetime import datetime

            now_dt = datetime.now(tz=self.cfg.show.sale_time.tzinfo)
            delta_s = int((self.cfg.show.sale_time - now_dt).total_seconds())
            if delta_s > 0:
                h, rem = divmod(delta_s, 3600)
                m, s = divmod(rem, 60)
                self.hero_caption.configure(text="距离开票")
                self.hero_value.configure(
                    text=f"{h:02d}:{m:02d}:{s:02d}",
                    fg=T.WARN if delta_s <= 10 else T.TEXT,
                )
            else:
                self.hero_caption.configure(text="点击链路" if snap.chain_ms else "开票状态")
                self.hero_value.configure(
                    text=f"{snap.chain_ms} ms" if snap.chain_ms else "已开票",
                    fg=T.OK if snap.chain_ms and snap.chain_ms < 3000 else T.TEXT,
                )
        else:
            self.hero_caption.configure(text="距离开票")
            self.hero_value.configure(text="--:--:--", fg=T.TEXT_FAINT)

        self._sync_device_badge()
        if not self.mock and not snap.running and (time.time() - self._last_probe_at) >= 8.0:
            self._trigger_device_probe()

        if len(snap.steps) != self._rendered_step_count:
            self._rendered_step_count = len(snap.steps)
            self._render_steps(snap.steps)

        self.btn_stop.set_enabled(snap.running)
        self.mode_switch.set_enabled(not snap.running)
        self.config_menu.set_enabled(not snap.running)
        self.btn_new_show.set_enabled(not snap.running)
        for button in (self.btn_run, self.btn_precheck, self.btn_leak):
            button.set_enabled(not snap.running)

        # 处理线程结束事件
        try:
            while True:
                event, payload = self.state.events.get_nowait()
                if event == "done":
                    self.set_footer("任务完成（退出码 0）" if payload == 0 else f"任务结束，退出码 {payload}",
                                    error=payload != 0)
                elif event == "error":
                    self.set_footer(f"任务异常：{payload}", error=True)
        except Exception:
            pass

    def _render_steps(self, steps) -> None:
        self.timeline.set_step_timings(steps)

    def _reset_steps(self) -> None:
        self._rendered_step_count = -1
        self.timeline.set_step_timings([])

    def _ensure_confirm_button(self) -> None:
        if getattr(self, "_confirm_btn", None) is not None:
            return
        parent = self.footer_label.master
        self._confirm_btn = Pill(parent, "已处理，继续", self.confirm_human,
                                 primary=True, width=120, height=28)
        self._confirm_btn.pack(side="right", padx=(8, 0))

    def _remove_confirm_button(self) -> None:
        button = getattr(self, "_confirm_btn", None)
        if button is not None:
            button.destroy()
            self._confirm_btn = None

    def set_footer(self, text: str, *, error: bool = False) -> None:
        self.footer_label.configure(text=text, fg=T.ERROR if error else T.TEXT_MUTED)

    def destroy(self) -> None:
        """销毁前取消待执行的定时器。"""
        self._alive = False
        job = getattr(self, "_tick_job", None)
        if job is not None:
            try:
                self.after_cancel(job)
            except Exception:
                pass
            self._tick_job = None
        super().destroy()

    # ---------------------------------------------------------- 运行历史
    def _on_back_to_live(self) -> None:
        """从回放切回实时：把当前快照重新推给日志面板。"""
        logs, _ = self.state.logs.snapshot()
        self.log_view.render(logs)
        self.set_footer("已切回实时日志")

    def open_history(self) -> None:
        """打开运行历史弹窗：列出 logs/ 下所有历史运行，可回放。"""
        HistoryDialog(self, on_pick=self._replay_record)

    def open_update_dialog(self) -> None:
        """打开软件更新弹窗（已打开时直接置顶）。"""
        if self._update_dialog is not None:
            try:
                if self._update_dialog.winfo_exists():
                    self._update_dialog.lift()
                    self._update_dialog.focus_force()
                    return
            except Exception:
                self._update_dialog = None
        from gui.update_dialog import UpdateDialog

        self._update_dialog = UpdateDialog(
            self,
            manager=self._update_manager,
            on_restart_for_update=self._exit_for_update,
            is_busy_running=lambda: self.state.running,
        )

    def _exit_for_update(self) -> None:
        if self.state.running:
            self.state.stop()
        self.destroy()

    def _trigger_auto_update_check(self) -> None:
        if self.mock:
            return
        from core.updater import load_update_settings

        settings = load_update_settings()
        if not settings.auto_check or not settings.github_repo:
            return
        self._update_manager.check_async(settings, silent=True)

    def _on_update_snapshot(self, snap) -> None:
        try:
            self.after(0, lambda s=snap: self._sync_update_ui(s))
        except Exception:
            pass

    def _sync_update_ui(self, snap) -> None:
        if not self._alive:
            return
        show_banner = self.update_banner.render_snapshot(snap)
        if show_banner:
            if not self.update_banner.winfo_ismapped():
                self.update_banner.pack(fill="x")
        elif self.update_banner.winfo_ismapped():
            self.update_banner.pack_forget()

        if snap.phase == "update_available" and snap.release is not None:
            self.update_btn.set_text(f"发现新版本 v{snap.release.version}")
            self.update_btn.set_fg(T.OK)
        elif snap.phase == "downloading":
            pct = int(snap.progress_ratio * 100) if snap.total_bytes > 0 else 0
            self.update_btn.set_text(f"下载更新 {pct}%")
            self.update_btn.set_fg(T.INFO)
        elif snap.phase == "verifying":
            self.update_btn.set_text("校验更新中…")
            self.update_btn.set_fg(T.WARN)
        elif snap.phase == "ready" and snap.release is not None:
            self.update_btn.set_text(f"v{snap.release.version} 已就绪 · 点击安装")
            self.update_btn.set_fg(T.OK)
        else:
            self.update_btn.set_text(f"v{APP_VERSION} · 检查更新")
            self.update_btn.set_fg(T.TEXT_MUTED)

    def _start_bg_update_download(self) -> None:
        self._update_manager.start_download()

    def _install_ready_update(self) -> None:
        snap = self._update_manager.snapshot()
        if snap.installer_path is None:
            self.open_update_dialog()
            return
        if self.state.running:
            if not ask_confirm(
                self,
                "任务运行中",
                "当前正在执行抢票或倒计时任务，立即重启安装会中断任务。确认要停止并立即升级吗？",
                ok_text="停止并升级",
                danger=True,
            ):
                return
        from core.updater import UpdateError, launch_installer

        try:
            launch_installer(snap.installer_path)
        except UpdateError as exc:
            self.set_footer(str(exc), error=True)
            return
        self._exit_for_update()

    def _replay_record(self, record) -> None:
        """把某次历史日志加载进日志面板。"""
        from gui.history import read_log_text, to_display_lines

        if self.state.running:
            self.set_footer("任务运行中不能回放历史，先停止", error=True)
            return
        raw = read_log_text(record.path)
        entries = to_display_lines(raw)
        title = f"{record.show} · {record.stamp_text} · {record.label}"
        self.log_view.replay(title, entries)
        self.set_footer(f"正在回放 {record.path.name}（{record.label}）")

    def _on_close(self) -> None:
        if self.state.running:
            if not ask_confirm(
                self,
                "确认退出",
                "任务还在运行，退出会停止抢票。确定退出吗？",
                ok_text="停止并退出",
                danger=True,
            ):
                return
            self.state.stop()
            if self.state.thread is not None:
                self.state.thread.join(timeout=5)
        self.destroy()


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="抢票框架图形界面")
    parser.add_argument("--config", default="", help="指定场次配置")
    parser.add_argument("--mock", action="store_true", help="演示模式：用内置模拟设备，不需要真机")
    args = parser.parse_args(argv)

    if args.config:
        path = Path(args.config)
        if not path.is_absolute():
            path = Path.cwd() / path
        if not path.is_file():
            print(f"配置文件不存在：{path}", file=sys.stderr)
            return 1
        configs: list[Path] | None = [path]
        selected: Path | None = path
    else:
        configs = None
        selected = None

    try:
        window = MainWindow(configs, mock=args.mock, config=selected)
    except tk.TclError as exc:
        print(f"无法启动图形界面（可能没有可用显示环境）：{exc}", file=sys.stderr)
        return 1
    window.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
