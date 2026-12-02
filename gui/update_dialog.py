"""软件内更新弹窗：检查 GitHub Releases、下载安装（带进度条与 SHA256）、本地安装包升级及更新源设置。"""

from __future__ import annotations

import tempfile
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog
from typing import Callable

from core.updater import (
    ReleaseInfo,
    UpdateCheckResult,
    UpdateError,
    UpdateSettings,
    check_github_release,
    download_installer,
    launch_installer,
    load_update_settings,
    save_update_settings,
)
from core.paths import resolve_resource
from core.version import APP_VERSION
from gui import theme as T
from gui.dialogs import apply_window_icon, ask_confirm
from gui.widgets import MeterBar, ModernEntry, Pill, SlimScrollbar, ToggleSwitch


class UpdateDialog(tk.Toplevel):
    """检查更新与在线/本地升级弹窗。"""

    def __init__(
        self,
        master,
        *,
        on_restart_for_update: Callable[[], None] | None = None,
        initial_result: UpdateCheckResult | None = None,
    ) -> None:
        super().__init__(master)
        self.title("软件更新")
        self.configure(bg=T.BG)
        self.geometry("520x560")
        self.minsize(480, 500)
        self.transient(master)
        try:
            ico = resolve_resource("assets", "app.ico")
            if ico.is_file():
                self.iconbitmap(str(ico))
        except Exception:
            pass
        self._on_restart = on_restart_for_update
        self._settings = load_update_settings()
        self._release: ReleaseInfo | None = None
        self._stop_event = threading.Event()
        self._busy = False

        self._build_ui()
        if initial_result is not None:
            self._apply_check_result(initial_result)
        elif self._settings.github_repo:
            self.check_now()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.grab_set()

    def _build_ui(self) -> None:
        head = tk.Frame(self, bg=T.BG)
        head.pack(fill="x", padx=T.PAD, pady=(T.PAD, T.PAD_S))
        tk.Label(
            head,
            text=f"软件更新 · 当前 v{APP_VERSION}",
            bg=T.BG,
            fg=T.TEXT,
            font=(T.FONT_FAMILY, T.SIZE_H1, "bold"),
        ).pack(anchor="w")
        self._status_lbl = tk.Label(
            head,
            text="未配置 GitHub 仓库时，可填写仓库地址或直接使用「本地安装包升级」",
            bg=T.BG,
            fg=T.TEXT_MUTED,
            font=(T.FONT_FAMILY, T.SIZE_SMALL),
            wraplength=480,
            justify="left",
        )
        self._status_lbl.pack(anchor="w", pady=(2, 0))

        # 更新说明区
        notes_wrap = tk.Frame(self, bg=T.CARD, highlightthickness=1, highlightbackground=T.BORDER)
        notes_wrap.pack(fill="both", expand=True, padx=T.PAD)
        self._notes = tk.Text(
            notes_wrap,
            bg=T.CARD,
            fg=T.TEXT,
            bd=0,
            highlightthickness=0,
            font=(T.FONT_FAMILY, T.SIZE_SMALL),
            wrap="word",
            padx=12,
            pady=10,
            height=8,
            state="disabled",
        )
        self._notes.pack(side="left", fill="both", expand=True)
        notes_scroll = SlimScrollbar(notes_wrap, command=self._notes.yview, trough_bg=T.CARD)
        notes_scroll.pack(side="right", fill="y")
        self._notes.configure(yscrollcommand=notes_scroll.set)
        self._set_notes("暂无新版本信息。")

        # 进度条
        prog = tk.Frame(self, bg=T.BG)
        prog.pack(fill="x", padx=T.PAD, pady=(T.PAD_S, 0))
        self._progress_bar = MeterBar(prog, height=6)
        self._progress_bar.pack(fill="x")
        self._progress_lbl = tk.Label(prog, text="", bg=T.BG, fg=T.TEXT_FAINT, font=(T.FONT_FAMILY, T.SIZE_TINY))
        self._progress_lbl.pack(anchor="w", pady=(2, 0))

        # 操作按钮
        actions = tk.Frame(self, bg=T.BG)
        actions.pack(fill="x", padx=T.PAD, pady=(T.PAD_S, T.PAD_S))
        self._btn_install = Pill(actions, "下载并安装", self.download_and_install, primary=True, width=108, height=30)
        self._btn_install.pack(side="left")
        self._btn_install.set_enabled(False)
        self._btn_check = Pill(actions, "检查更新", self.check_now, width=88, height=30)
        self._btn_check.pack(side="left", padx=(8, 0))
        self._btn_local = Pill(actions, "本地安装包升级…", self.install_local_file, width=128, height=30)
        self._btn_local.pack(side="left", padx=(8, 0))
        Pill(actions, "关闭", self._on_close, width=68, height=30).pack(side="right")

        # 更新源设置
        cfg_box = tk.Frame(self, bg=T.CARD, highlightthickness=1, highlightbackground=T.BORDER, padx=12, pady=10)
        cfg_box.pack(fill="x", padx=T.PAD, pady=(0, T.PAD))
        tk.Label(cfg_box, text="更新源设置（GitHub Releases）", bg=T.CARD, fg=T.TEXT, font=(T.FONT_FAMILY, T.SIZE_SMALL, "bold")).pack(
            anchor="w", pady=(0, 6)
        )

        self.repo_var = tk.StringVar(value=self._settings.github_repo)
        self.mirror_var = tk.StringVar(value=self._settings.mirror_prefix)
        self.auto_var = tk.BooleanVar(value=self._settings.auto_check)

        tk.Label(cfg_box, text="GitHub 仓库（格式：owner/repo）", bg=T.CARD, fg=T.TEXT_MUTED, font=(T.FONT_FAMILY, T.SIZE_TINY)).pack(
            anchor="w"
        )
        ModernEntry(cfg_box, self.repo_var, font_size=T.SIZE_SMALL).pack(fill="x", pady=(2, 6))

        tk.Label(cfg_box, text="国内加速镜像前缀（可选，如 https://gh-proxy.com/）", bg=T.CARD, fg=T.TEXT_MUTED, font=(T.FONT_FAMILY, T.SIZE_TINY)).pack(
            anchor="w"
        )
        ModernEntry(cfg_box, self.mirror_var, font_size=T.SIZE_SMALL).pack(fill="x", pady=(2, 6))

        opt_row = tk.Frame(cfg_box, bg=T.CARD)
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
        Pill(opt_row, "保存设置", self.save_settings, width=78, height=24, font_size=T.SIZE_TINY, master_bg=T.CARD).pack(
            side="right"
        )

    def _set_notes(self, text: str) -> None:
        self._notes.configure(state="normal")
        self._notes.delete("1.0", "end")
        self._notes.insert("end", text)
        self._notes.configure(state="disabled")

    def save_settings(self) -> UpdateSettings:
        settings = UpdateSettings(
            github_repo=self.repo_var.get().strip(),
            mirror_prefix=self.mirror_var.get().strip(),
            auto_check=bool(self.auto_var.get()),
        )
        save_update_settings(settings)
        self._settings = settings
        self._status_lbl.configure(text="更新设置已保存", fg=T.OK)
        return settings

    def check_now(self) -> None:
        if self._busy:
            return
        settings = self.save_settings()
        self._busy = True
        self._btn_check.set_enabled(False)
        self._status_lbl.configure(text="正在检查最新版本…", fg=T.TEXT_MUTED)

        def _worker() -> None:
            res = check_github_release(
                settings.github_repo,
                current_version=APP_VERSION,
                mirror_prefix=settings.mirror_prefix,
            )
            try:
                self.after(0, lambda: self._on_check_done(res))
            except Exception:
                pass

        threading.Thread(target=_worker, name="update-check", daemon=True).start()

    def _on_check_done(self, result: UpdateCheckResult) -> None:
        self._busy = False
        self._btn_check.set_enabled(True)
        self._apply_check_result(result)

    def _apply_check_result(self, result: UpdateCheckResult) -> None:
        self._release = result.release
        if result.status == "update_available" and result.release is not None:
            self._status_lbl.configure(text=result.message, fg=T.OK)
            self._set_notes(f"最新版本：v{result.release.version}\n\n{result.release.notes}")
            self._btn_install.set_enabled(True)
        elif result.status == "up_to_date":
            self._status_lbl.configure(text=result.message, fg=T.TEXT_MUTED)
            if result.release is not None:
                self._set_notes(f"当前已是最新 v{result.release.version}\n\n{result.release.notes}")
            self._btn_install.set_enabled(False)
        elif result.status == "not_configured":
            self._status_lbl.configure(text=result.message, fg=T.WARN)
            self._btn_install.set_enabled(False)
        else:
            self._status_lbl.configure(text=result.message, fg=T.ERROR)
            self._btn_install.set_enabled(False)

    def download_and_install(self) -> None:
        if self._busy or self._release is None:
            return
        release = self._release
        self._busy = True
        self._stop_event.clear()
        self._btn_install.set_enabled(False)
        self._btn_check.set_enabled(False)
        self._status_lbl.configure(text=f"正在下载 v{release.version}…", fg=T.TEXT_MUTED)

        def _on_progress(downloaded: int, total: int) -> None:
            ratio = (downloaded / total) if total > 0 else 0.0
            mb = downloaded / (1024 * 1024)
            msg = f"已下载 {mb:.1f} MB" + (f" / {total / (1024 * 1024):.1f} MB" if total > 0 else "")
            try:
                self.after(0, lambda r=ratio, m=msg: (self._progress_bar.set(r, T.ACCENT), self._progress_lbl.configure(text=m)))
            except Exception:
                pass

        def _worker() -> None:
            dest_dir = Path(tempfile.gettempdir()) / "ticketbot_updates"
            try:
                exe_path = download_installer(
                    release,
                    dest_dir,
                    on_progress=_on_progress,
                    stop_event=self._stop_event,
                )
                self.after(0, lambda: self._on_download_ready(exe_path))
            except UpdateError as exc:
                self.after(0, lambda e=str(exc): self._on_download_error(e))

        threading.Thread(target=_worker, name="update-download", daemon=True).start()

    def _on_download_ready(self, exe_path: Path) -> None:
        self._busy = False
        self._progress_bar.set(1.0, T.OK)
        self._status_lbl.configure(text="下载并校验完成，正在启动安装程序…", fg=T.OK)
        self._launch_and_exit(exe_path)

    def _on_download_error(self, message: str) -> None:
        self._busy = False
        self._btn_check.set_enabled(True)
        self._btn_install.set_enabled(self._release is not None)
        self._status_lbl.configure(text=message, fg=T.ERROR)

    def install_local_file(self) -> None:
        if self._busy:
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
            self.destroy()

    def _on_close(self) -> None:
        self._stop_event.set()
        self.destroy()
