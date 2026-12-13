"""软件内更新 UI：Markdown 富文本排版、三段式进度指示、非打扰顶部横幅与极简更新弹窗。"""

from __future__ import annotations

import re
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog
from typing import Callable

from core.paths import resolve_resource
from core.updater import (
    ReleaseInfo,
    UpdateCheckResult,
    UpdateError,
    UpdateManager,
    UpdateSettings,
    UpdateSnapshot,
    format_bytes,
    format_eta,
    format_speed,
    launch_installer,
)
from core.version import APP_VERSION
from gui import theme as T
from gui.dialogs import apply_window_icon, ask_confirm
from gui.widgets import Badge, MeterBar, ModernEntry, Pill, SlimScrollbar, ToggleSwitch

_INLINE_TOKEN_RE = re.compile(r"(\*\*[^*]+\*\*|`[^`]+`)")


def _insert_inline_markdown(widget: tk.Text, text: str, base_tags: tuple[str, ...]) -> None:
    pos = 0
    for m in _INLINE_TOKEN_RE.finditer(text):
        if m.start() > pos:
            widget.insert("end", text[pos:m.start()], base_tags)
        token = m.group(0)
        if token.startswith("**") and token.endswith("**") and len(token) > 4:
            widget.insert("end", token[2:-2], (*base_tags, "bold"))
        elif token.startswith("`") and token.endswith("`") and len(token) > 2:
            widget.insert("end", token[1:-1], (*base_tags, "code"))
        else:
            widget.insert("end", token, base_tags)
        pos = m.end()
    if pos < len(text):
        widget.insert("end", text[pos:], base_tags)


def render_markdown_to_text(widget: tk.Text, md_text: str) -> None:
    """把 GitHub Release Markdown 排版为干净的富文本（标题/列表/加粗/行内代码）。"""
    widget.tag_configure("h1", font=(T.FONT_FAMILY, T.SIZE_H2, "bold"), foreground=T.TEXT, spacing1=6, spacing3=4)
    widget.tag_configure("h2", font=(T.FONT_FAMILY, T.SIZE_H2, "bold"), foreground=T.TEXT, spacing1=8, spacing3=4)
    widget.tag_configure("h3", font=(T.FONT_FAMILY, T.SIZE_BODY, "bold"), foreground=T.TEXT, spacing1=6, spacing3=3)
    widget.tag_configure("body", font=(T.FONT_FAMILY, T.SIZE_SMALL), foreground=T.TEXT, spacing1=2, spacing3=2)
    widget.tag_configure("bullet", font=(T.FONT_FAMILY, T.SIZE_SMALL), foreground=T.TEXT, lmargin1=8, lmargin2=20, spacing1=2, spacing3=2)
    widget.tag_configure("sub_bullet", font=(T.FONT_FAMILY, T.SIZE_SMALL), foreground=T.TEXT, lmargin1=22, lmargin2=34, spacing1=1, spacing3=1)
    widget.tag_configure("bullet_dot", foreground=T.TEXT_FAINT)
    widget.tag_configure("bold", font=(T.FONT_FAMILY, T.SIZE_SMALL, "bold"), foreground=T.TEXT)
    widget.tag_configure("code", font=(T.FONT_MONO, T.SIZE_TINY), foreground=T.TEXT, background=T.BG_ALT)

    widget.configure(state="normal")
    widget.delete("1.0", "end")
    lines = (md_text or "").replace("\r\n", "\n").splitlines()
    for raw_line in lines:
        stripped = raw_line.strip()
        if not stripped:
            widget.insert("end", "\n", ("body",))
            continue
        heading_match = re.match(r"^(#{1,3})\s+(.+)$", stripped)
        if heading_match:
            level = len(heading_match.group(1))
            tag = f"h{level}"
            _insert_inline_markdown(widget, heading_match.group(2).strip(), (tag,))
            widget.insert("end", "\n", (tag,))
            continue
        sub_bullet = re.match(r"^(?:\s{2,}|\t)[-*•]\s+(.+)$", raw_line)
        if sub_bullet:
            widget.insert("end", "◦ ", ("sub_bullet", "bullet_dot"))
            _insert_inline_markdown(widget, sub_bullet.group(1).strip(), ("sub_bullet",))
            widget.insert("end", "\n", ("sub_bullet",))
            continue
        bullet = re.match(r"^[-*•]\s+(.+)$", stripped)
        if bullet:
            widget.insert("end", "• ", ("bullet", "bullet_dot"))
            _insert_inline_markdown(widget, bullet.group(1).strip(), ("bullet",))
            widget.insert("end", "\n", ("bullet",))
            continue
        _insert_inline_markdown(widget, stripped, ("body",))
        widget.insert("end", "\n", ("body",))
    widget.configure(state="disabled")


class UpdateStageBar(tk.Canvas):
    """三段式更新阶段指示器：下载安装包 → SHA256 校验 → 重启安装。"""

    STAGES = ("下载安装包", "SHA256 校验", "重启安装")

    def __init__(self, master, *, bg: str = T.CARD, height: int = 44) -> None:
        super().__init__(master, height=height, bg=bg, highlightthickness=0, bd=0)
        self._bg = bg
        self._phase = "downloading"
        self.bind("<Configure>", lambda _e: self._draw())

    def set_phase(self, phase: str) -> None:
        self._phase = phase
        self._draw()

    def _stage_state(self, index: int) -> str:
        active_idx = {"downloading": 0, "verifying": 1, "ready": 2}.get(self._phase, 0)
        if index < active_idx:
            return "done"
        if index == active_idx:
            return "active"
        return "pending"

    def _draw(self) -> None:
        self.delete("all")
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 120:
            return
        xs = [w * 0.17, w * 0.50, w * 0.83]
        y = 14
        r = 6
        for i in range(len(self.STAGES) - 1):
            st = self._stage_state(i)
            line_color = T.OK if st == "done" else T.BORDER_STRONG
            self.create_line(xs[i] + r + 3, y, xs[i + 1] - r - 3, y, fill=line_color, width=2)

        for i, label in enumerate(self.STAGES):
            cx = xs[i]
            st = self._stage_state(i)
            if st == "done":
                self.create_oval(cx - r, y - r, cx + r, y + r, fill=T.OK, outline=T.OK)
                self.create_text(cx, y, text="✓", fill=T.ACCENT_FG, font=(T.FONT_FAMILY, 7, "bold"))
                text_fg = T.OK
                text_font = (T.FONT_FAMILY, T.SIZE_TINY, "bold")
            elif st == "active":
                self.create_oval(cx - r - 3, y - r - 3, cx + r + 3, y + r + 3, fill="", outline=T.BORDER_STRONG, width=1)
                self.create_oval(cx - r, y - r, cx + r, y + r, fill=T.ACCENT, outline=T.ACCENT)
                text_fg = T.TEXT
                text_font = (T.FONT_FAMILY, T.SIZE_TINY, "bold")
            else:
                self.create_oval(cx - r, y - r, cx + r, y + r, fill=self._bg, outline=T.BORDER_STRONG, width=1.5)
                text_fg = T.TEXT_FAINT
                text_font = (T.FONT_FAMILY, T.SIZE_TINY)
            self.create_text(cx, y + 18, text=label, fill=text_fg, font=text_font)


class UpdateBanner(tk.Frame):
    """主界面顶部非打扰更新横幅：支持查看更新、后台下载、取消与一键重启安装。"""

    def __init__(
        self,
        master,
        *,
        on_open: Callable[[], None],
        on_download: Callable[[], None],
        on_cancel: Callable[[], None],
        on_restart: Callable[[], None],
        on_dismiss: Callable[[], None],
    ) -> None:
        super().__init__(master, bg=T.CARD, highlightthickness=1, highlightbackground=T.BORDER)
        self._on_open = on_open
        self._on_download = on_download
        self._on_cancel = on_cancel
        self._on_restart = on_restart
        self._on_dismiss = on_dismiss

        self._stripe = tk.Frame(self, bg=T.INFO, width=3)
        self._stripe.pack(side="left", fill="y")

        left = tk.Frame(self, bg=T.CARD, padx=12, pady=8)
        left.pack(side="left", fill="both", expand=True)

        top_row = tk.Frame(left, bg=T.CARD)
        top_row.pack(fill="x")
        self._badge = Badge(top_row, "新版本", fg=T.INFO, bg=T.INFO_BG, height=20, font_size=T.SIZE_TINY, master_bg=T.CARD)
        self._badge.pack(side="left", padx=(0, 8))
        self._title_lbl = tk.Label(
            top_row,
            text="",
            bg=T.CARD,
            fg=T.TEXT,
            font=(T.FONT_FAMILY, T.SIZE_SMALL, "bold"),
            anchor="w",
        )
        self._title_lbl.pack(side="left", fill="x", expand=True)

        self._bar_wrap = tk.Frame(left, bg=T.CARD)
        self._meter = MeterBar(self._bar_wrap, height=4)
        self._meter.pack(fill="x", pady=(6, 0))

        right = tk.Frame(self, bg=T.CARD, padx=10)
        right.pack(side="right", fill="y")
        self._btn_row = tk.Frame(right, bg=T.CARD)
        self._btn_row.pack(pady=8)

        self._btn_secondary = Pill(self._btn_row, "查看更新", self._on_open, ghost=True, width=76, height=26, font_size=T.SIZE_TINY, master_bg=T.CARD)
        self._btn_primary = Pill(self._btn_row, "后台下载", self._on_download, primary=True, width=82, height=26, font_size=T.SIZE_TINY, master_bg=T.CARD)
        self._btn_dismiss = Pill(self._btn_row, "×", self._on_dismiss, ghost=True, width=26, height=26, font_size=T.SIZE_SMALL, master_bg=T.CARD)

    def render_snapshot(self, snap: UpdateSnapshot) -> bool:
        if not snap.should_show_banner or snap.release is None:
            return False

        ver = snap.release.version
        for w in (self._btn_secondary, self._btn_primary, self._btn_dismiss):
            w.pack_forget()

        if snap.phase == "update_available":
            self._stripe.configure(bg=T.INFO)
            self._badge.set("新版本", fg=T.INFO, bg=T.INFO_BG)
            size_hint = f" · {format_bytes(snap.release.size_bytes)}" if snap.release.size_bytes > 0 else ""
            self._title_lbl.configure(text=f"发现新版本 v{ver}{size_hint}")
            self._bar_wrap.pack_forget()
            self._btn_secondary.set_text("查看更新")
            self._btn_secondary._command = self._on_open
            self._btn_primary.set_text("后台下载")
            self._btn_primary._command = self._on_download
            self._btn_secondary.pack(side="left", padx=(0, 6))
            self._btn_primary.pack(side="left", padx=(0, 4))
            self._btn_dismiss.pack(side="left")
        elif snap.phase == "downloading":
            self._stripe.configure(bg=T.INFO)
            self._badge.set("下载中", fg=T.INFO, bg=T.INFO_BG)
            pct = f"{int(snap.progress_ratio * 100)}%" if snap.total_bytes > 0 else format_bytes(snap.downloaded_bytes)
            parts = [f"正在后台下载 v{ver}", pct]
            spd = format_speed(snap.speed_bps)
            eta = format_eta(snap.eta_s)
            if spd:
                parts.append(spd)
            if eta:
                parts.append(eta)
            self._title_lbl.configure(text=" · ".join(parts))
            self._bar_wrap.pack(fill="x")
            self._meter.set(snap.progress_ratio, T.ACCENT)
            self._btn_secondary.set_text("查看进度")
            self._btn_secondary._command = self._on_open
            self._btn_primary.set_text("取消")
            self._btn_primary._command = self._on_cancel
            self._btn_secondary.pack(side="left", padx=(0, 6))
            self._btn_primary.pack(side="left")
        elif snap.phase == "verifying":
            self._stripe.configure(bg=T.WARN)
            self._badge.set("校验中", fg=T.WARN, bg=T.WARN_BG)
            self._title_lbl.configure(text=f"v{ver} 下载完成，正在校验 SHA256…")
            self._bar_wrap.pack(fill="x")
            self._meter.set(1.0, T.WARN)
            self._btn_secondary.set_text("查看进度")
            self._btn_secondary._command = self._on_open
            self._btn_secondary.pack(side="left")
        elif snap.phase == "ready":
            self._stripe.configure(bg=T.OK)
            self._badge.set("已就绪", fg=T.OK, bg=T.OK_BG)
            self._title_lbl.configure(text=f"v{ver} 已下载并校验完成，可随时重启安装")
            self._bar_wrap.pack_forget()
            self._btn_secondary.set_text("查看详情")
            self._btn_secondary._command = self._on_open
            self._btn_primary.set_text("重启并安装")
            self._btn_primary._command = self._on_restart
            self._btn_secondary.pack(side="left", padx=(0, 6))
            self._btn_primary.pack(side="left")
        return True


class UpdateDialog(tk.Toplevel):
    """大厂风软件更新弹窗：版本对比卡片、Markdown 排版日志、分阶段下载进度与可折叠高级设置。"""

    def __init__(
        self,
        master,
        *,
        on_restart_for_update: Callable[[], None] | None = None,
        initial_result: UpdateCheckResult | None = None,
        manager: UpdateManager | None = None,
        is_busy_running: Callable[[], bool] | None = None,
    ) -> None:
        super().__init__(master)
        self.title("软件更新")
        self.configure(bg=T.BG)
        self.geometry("540x480")
        self.minsize(500, 440)
        self.transient(master)
        apply_window_icon(self)

        self._on_restart = on_restart_for_update
        self._is_busy_running = is_busy_running or (lambda: False)
        self._manager = manager or UpdateManager()
        self._settings = self._manager._settings_loader()
        self._drawer_open = False
        self._release: ReleaseInfo | None = None
        self._logo_img = None
        self._listener = self._on_manager_snapshot
        self._manager.subscribe(self._listener)

        self._build_ui()
        self._center_over_master(master)

        if initial_result is not None:
            self._manager.apply_check_result(initial_result)
        else:
            cur = self._manager.snapshot()
            self._render_snapshot(cur)
            if cur.phase == "idle" and self._settings.github_repo:
                self.check_now()

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.grab_set()

    def _center_over_master(self, master) -> None:
        try:
            self.update_idletasks()
            mx = master.winfo_rootx()
            my = master.winfo_rooty()
            mw = master.winfo_width() or 1080
            mh = master.winfo_height() or 720
            w, h = 540, 480
            x = max(20, mx + (mw - w) // 2)
            y = max(20, my + (mh - h) // 2)
            self.geometry(f"{w}x{h}+{x}+{y}")
        except Exception:
            pass

    def _build_ui(self) -> None:
        # 1. 顶部版本卡片
        hero = tk.Frame(self, bg=T.CARD, highlightthickness=1, highlightbackground=T.BORDER, padx=14, pady=12)
        hero.pack(fill="x", padx=T.PAD, pady=(T.PAD, T.PAD_S))

        try:
            logo_path = resolve_resource("assets", "logo_36.png")
            if logo_path.is_file():
                self._logo_img = tk.PhotoImage(file=str(logo_path))
                tk.Label(hero, image=self._logo_img, bg=T.CARD, bd=0).pack(side="left", padx=(0, 12))
        except Exception:
            pass

        hero_mid = tk.Frame(hero, bg=T.CARD)
        hero_mid.pack(side="left", fill="both", expand=True)
        tk.Label(hero_mid, text="Ticket-Get 软件更新", bg=T.CARD, fg=T.TEXT, font=(T.FONT_FAMILY, T.SIZE_H1, "bold")).pack(anchor="w")

        ver_row = tk.Frame(hero_mid, bg=T.CARD)
        ver_row.pack(anchor="w", pady=(3, 0))
        self._ver_lbl = tk.Label(ver_row, text=f"当前 v{APP_VERSION}", bg=T.CARD, fg=T.TEXT_MUTED, font=(T.FONT_FAMILY, T.SIZE_SMALL))
        self._ver_lbl.pack(side="left")
        self._link_lbl = tk.Label(ver_row, text="", bg=T.CARD, fg=T.INFO, font=(T.FONT_FAMILY, T.SIZE_TINY), cursor="hand2")
        self._link_lbl.pack(side="left", padx=(10, 0))
        self._link_lbl.bind("<Button-1>", lambda _e: self._open_release_page())

        self._status_lbl = tk.Label(
            hero_mid,
            text="准备检查更新…",
            bg=T.CARD,
            fg=T.TEXT_MUTED,
            font=(T.FONT_FAMILY, T.SIZE_TINY),
            anchor="w",
        )
        self._status_lbl.pack(anchor="w", pady=(3, 0))

        self._state_badge = Badge(hero, "检查中", fg=T.TEXT_MUTED, bg=T.BG_ALT, height=22, font_size=T.SIZE_TINY, master_bg=T.CARD)
        self._state_badge.pack(side="right", anchor="n")

        # 2. 更新内容富文本卡片
        notes_card = tk.Frame(self, bg=T.CARD, highlightthickness=1, highlightbackground=T.BORDER)
        notes_card.pack(fill="both", expand=True, padx=T.PAD)

        notes_head = tk.Frame(notes_card, bg=T.CARD, padx=12, pady=6)
        notes_head.pack(fill="x")
        tk.Label(notes_head, text="更新内容", bg=T.CARD, fg=T.TEXT_FAINT, font=(T.FONT_FAMILY, T.SIZE_TINY, "bold")).pack(side="left")
        tk.Frame(notes_card, bg=T.BORDER, height=1).pack(fill="x")

        notes_body = tk.Frame(notes_card, bg=T.CARD)
        notes_body.pack(fill="both", expand=True)
        self._notes = tk.Text(
            notes_body,
            bg=T.CARD,
            fg=T.TEXT,
            bd=0,
            highlightthickness=0,
            font=(T.FONT_FAMILY, T.SIZE_SMALL),
            wrap="word",
            padx=12,
            pady=8,
            height=8,
            state="disabled",
        )
        self._notes.pack(side="left", fill="both", expand=True)
        notes_scroll = SlimScrollbar(notes_body, command=self._notes.yview, trough_bg=T.CARD)
        notes_scroll.pack(side="right", fill="y")
        self._notes.configure(yscrollcommand=notes_scroll.set)
        render_markdown_to_text(self._notes, "暂无新版本信息。")

        # 3. 下载与校验进度卡片（仅下载/校验/就绪时显示）
        self._prog_card = tk.Frame(self, bg=T.CARD, highlightthickness=1, highlightbackground=T.BORDER, padx=12, pady=8)
        self._stage_bar = UpdateStageBar(self._prog_card, bg=T.CARD, height=42)
        self._stage_bar.pack(fill="x")
        self._progress_bar = MeterBar(self._prog_card, height=8)
        self._progress_bar.pack(fill="x", pady=(4, 4))
        metrics = tk.Frame(self._prog_card, bg=T.CARD)
        metrics.pack(fill="x")
        self._prog_left_lbl = tk.Label(metrics, text="", bg=T.CARD, fg=T.TEXT_MUTED, font=(T.FONT_FAMILY, T.SIZE_TINY))
        self._prog_left_lbl.pack(side="left")
        self._prog_right_lbl = tk.Label(metrics, text="", bg=T.CARD, fg=T.TEXT_FAINT, font=(T.FONT_FAMILY, T.SIZE_TINY))
        self._prog_right_lbl.pack(side="right")

        # 4. 主操作栏
        self._actions = tk.Frame(self, bg=T.BG)
        self._actions.pack(fill="x", padx=T.PAD, pady=(T.PAD_S, T.PAD_S))

        self._btn_skip = Pill(self._actions, "跳过此版本", self._skip_current_release, ghost=True, width=84, height=30, font_size=T.SIZE_SMALL)
        self._btn_check = Pill(self._actions, "重新检查", self.check_now, ghost=True, width=82, height=30, font_size=T.SIZE_SMALL)
        self._btn_cancel = Pill(self._actions, "取消下载", self._cancel_download, ghost=True, width=82, height=30, font_size=T.SIZE_SMALL)
        self._btn_later = Pill(self._actions, "稍后重启", self._on_close, ghost=True, width=82, height=30, font_size=T.SIZE_SMALL)
        self._btn_primary = Pill(self._actions, "立即更新", self.download_and_install, primary=True, width=108, height=30, font_size=T.SIZE_SMALL)

        # 5. 可折叠高级设置抽屉
        drawer_wrap = tk.Frame(self, bg=T.BG)
        drawer_wrap.pack(fill="x", padx=T.PAD, pady=(0, T.PAD))

        self._drawer_toggle_lbl = tk.Label(
            drawer_wrap,
            text="更新设置与本地升级 ▸",
            bg=T.BG,
            fg=T.TEXT_MUTED,
            font=(T.FONT_FAMILY, T.SIZE_TINY, "bold"),
            cursor="hand2",
            anchor="w",
        )
        self._drawer_toggle_lbl.pack(fill="x", pady=(2, 4))
        self._drawer_toggle_lbl.bind("<Button-1>", lambda _e: self.toggle_drawer())
        self._drawer_toggle_lbl.bind("<Enter>", lambda _e: self._drawer_toggle_lbl.configure(fg=T.TEXT))
        self._drawer_toggle_lbl.bind("<Leave>", lambda _e: self._drawer_toggle_lbl.configure(fg=T.TEXT_MUTED))

        self._drawer_panel = tk.Frame(drawer_wrap, bg=T.CARD, highlightthickness=1, highlightbackground=T.BORDER, padx=12, pady=10)
        self.repo_var = tk.StringVar(value=self._settings.github_repo)
        self.mirror_var = tk.StringVar(value=self._settings.mirror_prefix)
        self.auto_var = tk.BooleanVar(value=self._settings.auto_check)

        tk.Label(self._drawer_panel, text="GitHub 仓库（owner/repo）", bg=T.CARD, fg=T.TEXT_MUTED, font=(T.FONT_FAMILY, T.SIZE_TINY)).pack(anchor="w")
        ModernEntry(self._drawer_panel, self.repo_var, font_size=T.SIZE_SMALL).pack(fill="x", pady=(2, 6))

        tk.Label(self._drawer_panel, text="国内加速镜像前缀（可选，如 https://gh-proxy.com/）", bg=T.CARD, fg=T.TEXT_MUTED, font=(T.FONT_FAMILY, T.SIZE_TINY)).pack(anchor="w")
        ModernEntry(self._drawer_panel, self.mirror_var, font_size=T.SIZE_SMALL).pack(fill="x", pady=(2, 8))

        opt_row = tk.Frame(self._drawer_panel, bg=T.CARD)
        opt_row.pack(fill="x")
        ToggleSwitch(
            opt_row,
            text="启动时自动检查更新",
            variable=self.auto_var,
            master_bg=T.CARD,
            font_size=T.SIZE_TINY,
            track_w=30,
            track_h=16,
        ).pack(side="left")
        Pill(opt_row, "保存设置", self.save_settings, width=76, height=24, font_size=T.SIZE_TINY, master_bg=T.CARD).pack(side="right")
        Pill(opt_row, "本地安装包升级…", self.install_local_file, ghost=True, width=114, height=24, font_size=T.SIZE_TINY, master_bg=T.CARD).pack(side="right", padx=(0, 6))

    def toggle_drawer(self, force: bool | None = None) -> None:
        target = (not self._drawer_open) if force is None else bool(force)
        if target == self._drawer_open:
            return
        self._drawer_open = target
        if self._drawer_open:
            self._drawer_toggle_lbl.configure(text="更新设置与本地升级 ▾")
            self._drawer_panel.pack(fill="x")
            self._resize_height(640)
        else:
            self._drawer_toggle_lbl.configure(text="更新设置与本地升级 ▸")
            self._drawer_panel.pack_forget()
            self._resize_height(480)

    def _resize_height(self, target_h: int) -> None:
        try:
            self.update_idletasks()
            w = max(540, self.winfo_width() or 540)
            self.geometry(f"{w}x{target_h}")
        except Exception:
            pass

    def _on_manager_snapshot(self, snap: UpdateSnapshot) -> None:
        try:
            self.after(0, lambda s=snap: self._render_snapshot(s))
        except Exception:
            pass

    def _render_snapshot(self, snap: UpdateSnapshot) -> None:
        self._release = snap.release
        if snap.release is not None and snap.phase in ("update_available", "downloading", "verifying", "ready"):
            size_txt = f" · {format_bytes(snap.release.size_bytes)}" if snap.release.size_bytes > 0 else ""
            self._ver_lbl.configure(text=f"v{APP_VERSION}  →  v{snap.release.version}{size_txt}")
        else:
            self._ver_lbl.configure(text=f"当前 v{APP_VERSION}")

        if snap.release is not None and snap.release.html_url:
            self._link_lbl.configure(text="GitHub Release ↗")
        else:
            self._link_lbl.configure(text="")

        badge_map = {
            "idle": ("待检查", T.TEXT_MUTED, T.BG_ALT),
            "checking": ("检查中", T.INFO, T.INFO_BG),
            "update_available": ("有新版本", T.OK, T.OK_BG),
            "up_to_date": ("已是最新", T.TEXT_MUTED, T.BG_ALT),
            "not_configured": ("未配置", T.WARN, T.WARN_BG),
            "downloading": ("下载中", T.INFO, T.INFO_BG),
            "verifying": ("校验中", T.WARN, T.WARN_BG),
            "ready": ("已就绪", T.OK, T.OK_BG),
            "error": ("出错", T.ERROR, T.ERROR_BG),
        }
        b_text, b_fg, b_bg = badge_map.get(snap.phase, ("更新", T.TEXT_MUTED, T.BG_ALT))
        self._state_badge.set(b_text, fg=b_fg, bg=b_bg)

        status_fg = {
            "update_available": T.OK,
            "ready": T.OK,
            "not_configured": T.WARN,
            "verifying": T.WARN,
            "error": T.ERROR,
        }.get(snap.phase, T.TEXT_MUTED)
        self._status_lbl.configure(text=snap.message or "就绪", fg=status_fg)

        if snap.release is not None:
            render_markdown_to_text(self._notes, snap.release.notes)
        elif snap.phase == "checking":
            render_markdown_to_text(self._notes, "正在获取最新 Release 说明…")
        else:
            render_markdown_to_text(self._notes, "暂无新版本信息。")

        if snap.phase in ("downloading", "verifying", "ready"):
            self._prog_card.pack(fill="x", padx=T.PAD, pady=(T.PAD_S, 0), before=self._actions)
            self._stage_bar.set_phase(snap.phase)
            bar_color = T.OK if snap.phase == "ready" else (T.WARN if snap.phase == "verifying" else T.ACCENT)
            self._progress_bar.set(snap.progress_ratio, bar_color)
            if snap.phase == "downloading":
                dl = format_bytes(snap.downloaded_bytes)
                tot = f" / {format_bytes(snap.total_bytes)}" if snap.total_bytes > 0 else ""
                pct = f" · {int(snap.progress_ratio * 100)}%" if snap.total_bytes > 0 else ""
                self._prog_left_lbl.configure(text=f"{dl}{tot}{pct}")
                right_parts = [p for p in (format_speed(snap.speed_bps), format_eta(snap.eta_s)) if p]
                self._prog_right_lbl.configure(text=" · ".join(right_parts))
            elif snap.phase == "verifying":
                self._prog_left_lbl.configure(text="下载完成，正在核对 SHA256 摘要…")
                self._prog_right_lbl.configure(text="")
            else:
                self._prog_left_lbl.configure(text="安装包校验通过，可立即重启安装")
                self._prog_right_lbl.configure(text=snap.release.asset_name if snap.release else "")
        else:
            self._prog_card.pack_forget()

        for btn in (self._btn_skip, self._btn_check, self._btn_cancel, self._btn_later, self._btn_primary):
            btn.pack_forget()

        if snap.phase == "update_available":
            self._btn_skip.pack(side="left", padx=(0, 6))
            self._btn_check.pack(side="left")
            self._btn_primary.set_text("立即更新")
            self._btn_primary.set_enabled(True)
            self._btn_primary._command = self.download_and_install
            self._btn_primary.pack(side="right")
        elif snap.phase == "downloading":
            self._btn_cancel.pack(side="left")
            self._btn_primary.set_text("转入后台")
            self._btn_primary.set_enabled(True)
            self._btn_primary._command = self._on_close
            self._btn_primary.pack(side="right")
        elif snap.phase == "verifying":
            self._btn_primary.set_text("校验中…")
            self._btn_primary.set_enabled(False)
            self._btn_primary.pack(side="right")
        elif snap.phase == "ready":
            self._btn_later.pack(side="left")
            self._btn_primary.set_text("重启并安装")
            self._btn_primary.set_enabled(True)
            self._btn_primary._command = self._install_ready
            self._btn_primary.pack(side="right")
        else:
            self._btn_check.set_enabled(snap.phase != "checking")
            self._btn_check.pack(side="left")
            self._btn_primary.set_text("关闭")
            self._btn_primary.set_enabled(True)
            self._btn_primary._command = self._on_close
            self._btn_primary.pack(side="right")

        if snap.phase == "not_configured" and not self._drawer_open:
            self.toggle_drawer(True)

    def _open_release_page(self) -> None:
        if self._release is not None and self._release.html_url:
            try:
                webbrowser.open(self._release.html_url)
            except Exception:
                pass

    def save_settings(self) -> UpdateSettings:
        saved = self._manager.save_settings(
            self.repo_var.get(),
            self.mirror_var.get(),
            bool(self.auto_var.get()),
        )
        self._settings = saved
        self._status_lbl.configure(text="更新设置已保存", fg=T.OK)
        return saved

    def check_now(self) -> None:
        settings = self.save_settings()
        self._manager.check_async(settings, silent=False)

    def download_and_install(self) -> None:
        self._manager.start_download(self._release)

    def _cancel_download(self) -> None:
        self._manager.cancel_download()

    def _skip_current_release(self) -> None:
        if self._release is None:
            return
        self._manager.skip_version(self._release.version)
        self._on_close()

    def _install_ready(self) -> None:
        snap = self._manager.snapshot()
        if snap.installer_path is None:
            return
        if self._is_busy_running():
            if not ask_confirm(
                self,
                "任务运行中",
                "当前正在执行抢票或倒计时任务，立即重启安装会中断任务。确认要停止并立即升级吗？",
                ok_text="停止并升级",
                danger=True,
            ):
                return
        self._launch_and_exit(snap.installer_path)

    def install_local_file(self) -> None:
        snap = self._manager.snapshot()
        if snap.phase in ("downloading", "verifying"):
            return
        picked = filedialog.askopenfilename(
            parent=self,
            title="选择新版安装包",
            filetypes=[("安装包", "TicketBot-Setup-*.exe"), ("可执行文件", "*.exe")],
        )
        if not picked:
            return
        path = Path(picked)
        if not ask_confirm(
            self,
            "确认升级",
            f"将使用 {path.name} 静默覆盖升级并重启软件，已保存的场次配置会保留。继续吗？",
            ok_text="立即升级",
        ):
            return
        self._launch_and_exit(path)

    def _launch_and_exit(self, installer_path: Path) -> None:
        try:
            launch_installer(installer_path)
        except UpdateError as exc:
            self._status_lbl.configure(text=str(exc), fg=T.ERROR)
            return
        if callable(self._on_restart):
            self._on_restart()
        else:
            self._on_close()

    def _on_close(self) -> None:
        self._manager.unsubscribe(self._listener)
        self.destroy()
