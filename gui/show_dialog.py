"""软件内场次配置弹窗：新建/编辑场次，基础项 + 可折叠高级策略项。"""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from typing import Callable

from core.config_loader import ShowConfig
from core.errors import ConfigError
from core.selectors import load_platform_registry
from core.show_store import (
    ShowEntry,
    ShowStore,
    config_to_form_dict,
    form_to_config_dict,
)
from gui import theme as T
from gui.widgets import Pill


class ShowEditorDialog(tk.Toplevel):
    """新建或编辑场次配置的模态表单弹窗。"""

    def __init__(
        self,
        master,
        store: ShowStore,
        *,
        initial_cfg: ShowConfig | None = None,
        existing_path: Path | None = None,
        on_saved: Callable[[ShowEntry], None] | None = None,
    ) -> None:
        super().__init__(master)
        self.store = store
        self.existing_path = existing_path
        self.on_saved = on_saved
        self._advanced_open = False

        is_edit = initial_cfg is not None and existing_path is not None
        self.title("编辑场次" if is_edit else "新建场次")
        self.configure(bg=T.BG)
        self.geometry("520x620")
        self.minsize(480, 520)
        self.transient(master)

        defaults = config_to_form_dict(initial_cfg)
        self._vars: dict[str, tk.Variable] = {}
        self._platform_map: dict[str, str] = {}

        self._build_ui(defaults, is_edit=is_edit)
        self.grab_set()

    def _build_ui(self, defaults: dict, *, is_edit: bool) -> None:
        head = tk.Frame(self, bg=T.BG)
        head.pack(fill="x", padx=T.PAD, pady=(T.PAD, T.PAD_S))
        tk.Label(
            head,
            text="编辑场次" if is_edit else "新建场次",
            bg=T.BG,
            fg=T.TEXT,
            font=(T.FONT_FAMILY, T.SIZE_H1, "bold"),
        ).pack(anchor="w")
        tk.Label(
            head,
            text="配置保存在软件内部，无需手动编辑 YAML 文件",
            bg=T.BG,
            fg=T.TEXT_FAINT,
            font=(T.FONT_FAMILY, T.SIZE_TINY),
        ).pack(anchor="w")

        # 中部可滚动表单区
        outer = tk.Frame(self, bg=T.CARD, highlightthickness=1, highlightbackground=T.BORDER)
        outer.pack(fill="both", expand=True, padx=T.PAD)

        canvas = tk.Canvas(outer, bg=T.CARD, highlightthickness=0, bd=0)
        scrollbar = tk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        body = tk.Frame(canvas, bg=T.CARD)
        body.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        win_id = canvas.create_window((0, 0), window=body, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win_id, width=e.width))
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True, padx=12, pady=10)
        scrollbar.pack(side="right", fill="y")

        # 平台列表
        registry = load_platform_registry()
        platform_labels: list[str] = []
        selected_label = ""
        for info in registry:
            suffix = "（骨架）" if info.status == "skeleton" else ""
            label = f"{info.display_name}{suffix}"
            self._platform_map[label] = info.id
            platform_labels.append(label)
            if info.id == defaults["platform"]:
                selected_label = label
        if not selected_label and platform_labels:
            selected_label = platform_labels[0]

        self._vars["platform_label"] = tk.StringVar(value=selected_label)
        self._add_label(body, "购票平台")
        menu = tk.OptionMenu(body, self._vars["platform_label"], *platform_labels)
        menu.configure(
            bg=T.CARD, fg=T.TEXT, activebackground=T.CARD_MUTED,
            bd=0, highlightthickness=1, highlightbackground=T.BORDER,
            font=(T.FONT_FAMILY, T.SIZE_BODY), anchor="w",
        )
        menu.pack(fill="x", pady=(2, 8))

        self._add_entry(body, "show_name", "演出名称（仅用于软件内显示）", defaults["show_name"])
        self._add_entry(body, "keyword", "详情页关键字（用于确认停在正确演出页）", defaults["keyword"])
        self._add_entry(body, "sale_time", "开票时间（YYYY-MM-DD HH:MM:SS）", defaults["sale_time"])
        self._add_entry(body, "sessions", "目标场次（多个用逗号或顿号分隔，按优先级）", defaults["sessions"])
        self._add_entry(body, "prices", "目标票档（如 680, 580，多个用逗号分隔）", defaults["prices"])

        row_qv = tk.Frame(body, bg=T.CARD)
        row_qv.pack(fill="x", pady=(0, 8))
        row_qv.grid_columnconfigure(0, weight=0, minsize=90)
        row_qv.grid_columnconfigure(1, weight=1)

        tk.Label(row_qv, text="购票张数", bg=T.CARD, fg=T.TEXT_MUTED, font=(T.FONT_FAMILY, T.SIZE_SMALL)).grid(
            row=0, column=0, sticky="w"
        )
        self._vars["quantity"] = tk.StringVar(value=str(defaults["quantity"]))
        qty_menu = tk.OptionMenu(row_qv, self._vars["quantity"], "1", "2", "3", "4")
        qty_menu.configure(
            bg=T.CARD, fg=T.TEXT, bd=0, highlightthickness=1, highlightbackground=T.BORDER,
            font=(T.FONT_FAMILY, T.SIZE_BODY),
        )
        qty_menu.grid(row=1, column=0, sticky="ew", padx=(0, 10), pady=(2, 0))

        tk.Label(
            row_qv, text="观演人姓名（须与张数一致，逗号分隔）",
            bg=T.CARD, fg=T.TEXT_MUTED, font=(T.FONT_FAMILY, T.SIZE_SMALL),
        ).grid(row=0, column=1, sticky="w")
        self._vars["viewers"] = tk.StringVar(value=str(defaults["viewers"]))
        self._make_entry(row_qv, self._vars["viewers"]).grid(row=1, column=1, sticky="ew", pady=(2, 0))

        row_opt = tk.Frame(body, bg=T.CARD)
        row_opt.pack(fill="x", pady=(0, 8))
        self._vars["seat_mode"] = tk.StringVar(value=str(defaults["seat_mode"]))
        tk.Label(row_opt, text="选座模式", bg=T.CARD, fg=T.TEXT_MUTED, font=(T.FONT_FAMILY, T.SIZE_SMALL)).pack(
            side="left"
        )
        tk.Radiobutton(
            row_opt, text="不需要选座", variable=self._vars["seat_mode"], value="no_seat",
            bg=T.CARD, fg=T.TEXT, selectcolor=T.CARD, font=(T.FONT_FAMILY, T.SIZE_SMALL),
        ).pack(side="left", padx=(8, 4))
        tk.Radiobutton(
            row_opt, text="人工选座", variable=self._vars["seat_mode"], value="manual",
            bg=T.CARD, fg=T.TEXT, selectcolor=T.CARD, font=(T.FONT_FAMILY, T.SIZE_SMALL),
        ).pack(side="left")

        self._vars["fallback"] = tk.BooleanVar(value=bool(defaults["fallback"]))
        tk.Checkbutton(
            body, text="售罄时自动顺延尝试下一场次/票档",
            variable=self._vars["fallback"],
            bg=T.CARD, activebackground=T.CARD, fg=T.TEXT_MUTED, selectcolor=T.CARD,
            font=(T.FONT_FAMILY, T.SIZE_SMALL), bd=0, highlightthickness=0,
        ).pack(anchor="w", pady=(0, 10))

        # 可折叠高级策略区
        self._adv_toggle = tk.Label(
            body,
            text="▸ 高级策略设置（默认参数已可用）",
            bg=T.CARD,
            fg=T.ACCENT,
            font=(T.FONT_FAMILY, T.SIZE_SMALL, "bold"),
            cursor="hand2",
        )
        self._adv_toggle.pack(anchor="w", pady=(2, 6))
        self._adv_toggle.bind("<Button-1>", lambda _e: self._toggle_advanced())

        self._adv_frame = tk.Frame(body, bg=T.CARD_MUTED, padx=10, pady=8)
        self._add_entry(self._adv_frame, "preheat_seconds", "预热秒数（10-600）", str(defaults["preheat_seconds"]), bg=T.CARD_MUTED)
        self._add_entry(self._adv_frame, "early_ms", "提前触发毫秒（0-500）", str(defaults["early_ms"]), bg=T.CARD_MUTED)
        self._add_entry(self._adv_frame, "retry_interval_ms", "重试间隔毫秒（下限 300）", str(defaults["retry_interval_ms"]), bg=T.CARD_MUTED)
        self._add_entry(self._adv_frame, "retry_timeout_s", "首开重试超时秒数（10-600）", str(defaults["retry_timeout_s"]), bg=T.CARD_MUTED)
        self._add_entry(self._adv_frame, "leak_interval_s", "捡漏间隔秒数（下限 2）", str(defaults["leak_interval_s"]), bg=T.CARD_MUTED)
        self._add_entry(self._adv_frame, "leak_duration_min", "捡漏最长分钟（1-240）", str(defaults["leak_duration_min"]), bg=T.CARD_MUTED)
        self._vars["leak_refresh"] = tk.StringVar(value=str(defaults["leak_refresh"]))
        self._vars["beep"] = tk.BooleanVar(value=bool(defaults["beep"]))
        self._vars["launch_scrcpy"] = tk.BooleanVar(value=bool(defaults["launch_scrcpy"]))
        tk.Checkbutton(
            self._adv_frame, text="接管/成功时响铃提醒", variable=self._vars["beep"],
            bg=T.CARD_MUTED, fg=T.TEXT_MUTED, selectcolor=T.CARD_MUTED, font=(T.FONT_FAMILY, T.SIZE_TINY),
        ).pack(anchor="w")
        tk.Checkbutton(
            self._adv_frame, text="启动时尝试拉起 scrcpy 投屏", variable=self._vars["launch_scrcpy"],
            bg=T.CARD_MUTED, fg=T.TEXT_MUTED, selectcolor=T.CARD_MUTED, font=(T.FONT_FAMILY, T.SIZE_TINY),
        ).pack(anchor="w")
        self._add_entry(self._adv_frame, "serial", "指定设备序列号（留空用默认 USB 设备）", str(defaults["serial"]), bg=T.CARD_MUTED)

        # 底部错误提示 + 按钮
        self._error_label = tk.Label(
            self, text="", bg=T.BG, fg=T.ERROR,
            font=(T.FONT_FAMILY, T.SIZE_SMALL), justify="left", wraplength=480,
        )
        self._error_label.pack(fill="x", padx=T.PAD, pady=(6, 0))

        foot = tk.Frame(self, bg=T.BG)
        foot.pack(fill="x", padx=T.PAD, pady=T.PAD)
        Pill(foot, "保存", self.save, primary=True, width=88, height=30).pack(side="right")
        Pill(foot, "取消", self.destroy, width=76, height=30).pack(side="right", padx=(0, 8))

    def _add_label(self, parent, text: str, *, bg: str = T.CARD) -> None:
        tk.Label(parent, text=text, bg=bg, fg=T.TEXT_MUTED, font=(T.FONT_FAMILY, T.SIZE_SMALL)).pack(anchor="w")

    def _make_entry(self, parent, var: tk.Variable) -> tk.Entry:
        return tk.Entry(
            parent,
            textvariable=var,
            bg=T.CARD,
            fg=T.TEXT,
            relief="flat",
            highlightthickness=1,
            highlightbackground=T.BORDER,
            highlightcolor=T.ACCENT,
            font=(T.FONT_FAMILY, T.SIZE_BODY),
        )

    def _add_entry(self, parent, key: str, label: str, value: str, *, bg: str = T.CARD) -> None:
        self._add_label(parent, label, bg=bg)
        var = tk.StringVar(value=value)
        self._vars[key] = var
        self._make_entry(parent, var).pack(fill="x", pady=(2, 8))

    def _toggle_advanced(self) -> None:
        self._advanced_open = not self._advanced_open
        if self._advanced_open:
            self._adv_toggle.configure(text="▾ 高级策略设置（点击收起）")
            self._adv_frame.pack(fill="x", pady=(0, 8))
        else:
            self._adv_toggle.configure(text="▸ 高级策略设置（默认参数已可用）")
            self._adv_frame.pack_forget()

    def build_payload(self) -> dict:
        platform_label = str(self._vars["platform_label"].get())
        form = {
            "platform": self._platform_map.get(platform_label, "damai"),
            "show_name": self._vars["show_name"].get(),
            "keyword": self._vars["keyword"].get(),
            "sale_time": self._vars["sale_time"].get(),
            "sessions": self._vars["sessions"].get(),
            "prices": self._vars["prices"].get(),
            "quantity": self._vars["quantity"].get(),
            "viewers": self._vars["viewers"].get(),
            "fallback": self._vars["fallback"].get(),
            "seat_mode": self._vars["seat_mode"].get(),
            "preheat_seconds": self._vars["preheat_seconds"].get(),
            "early_ms": self._vars["early_ms"].get(),
            "retry_interval_ms": self._vars["retry_interval_ms"].get(),
            "retry_timeout_s": self._vars["retry_timeout_s"].get(),
            "leak_interval_s": self._vars["leak_interval_s"].get(),
            "leak_duration_min": self._vars["leak_duration_min"].get(),
            "leak_refresh": self._vars["leak_refresh"].get(),
            "beep": self._vars["beep"].get(),
            "launch_scrcpy": self._vars["launch_scrcpy"].get(),
            "serial": self._vars["serial"].get(),
        }
        return form_to_config_dict(form)

    def save(self) -> bool:
        try:
            payload = self.build_payload()
            entry = self.store.save_show(payload, existing_path=self.existing_path)
        except ConfigError as exc:
            self._error_label.configure(text=str(exc))
            return False
        if callable(self.on_saved):
            self.on_saved(entry)
        self.destroy()
        return True
