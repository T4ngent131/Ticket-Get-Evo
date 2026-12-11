"""软件内场次配置弹窗：一键读取手机当前页 + 快捷点选（时间/场次/票档/常用观演人）+ 可折叠高级策略。"""

from __future__ import annotations

import threading
import tkinter as tk
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from core.config_loader import ShowConfig, sale_timezone
from core.errors import ConfigError
from core.page_extractor import ExtractedPage, capture_from_device, extract_keyword
from core.paths import resolve_resource
from core.selectors import load_platform_registry
from core.show_store import (
    ShowEntry,
    ShowStore,
    add_saved_viewers,
    config_to_form_dict,
    form_to_config_dict,
    load_saved_viewers,
    parse_index_items,
    split_items,
)
from gui import theme as T
from gui.dialogs import apply_window_icon, ask_text
from gui.widgets import (
    ChipGroup,
    ModernEntry,
    ModernSelect,
    Pill,
    SegmentControl,
    SlimScrollbar,
    ToggleSwitch,
)

DEFAULT_PRICE_CHIPS = ["380", "580", "680", "880", "1080", "1280"]
QUICK_TIMES = ["10:00", "11:00", "12:00", "13:18", "15:00", "18:00", "20:00"]


def _set_dialog_icon(win: tk.Toplevel) -> None:
    try:
        ico = resolve_resource("assets", "app.ico")
        if ico.is_file():
            win.iconbitmap(str(ico))
    except Exception:
        pass


class ShowEditorDialog(tk.Toplevel):
    """新建或编辑场次配置的模态表单弹窗（以一键点选为主，极少手打）。"""

    def __init__(
        self,
        master,
        store: ShowStore,
        *,
        initial_cfg: ShowConfig | None = None,
        existing_path: Path | None = None,
        on_saved: Callable[[ShowEntry], None] | None = None,
        default_serial: str = "",
    ) -> None:
        super().__init__(master)
        self.store = store
        self.existing_path = existing_path
        self.on_saved = on_saved
        self._default_serial = (default_serial or "").strip()
        self._advanced_open = False
        self._keyword_touched = bool(initial_cfg is not None)
        self._selected_day_offset = 1
        self._selected_hm = "12:00"

        is_edit = initial_cfg is not None and existing_path is not None
        self.title("编辑场次" if is_edit else "新建场次")
        self.configure(bg=T.BG)
        self.geometry("560x700")
        self.minsize(500, 560)
        self.transient(master)
        apply_window_icon(self)

        defaults = config_to_form_dict(initial_cfg)
        self._vars: dict[str, tk.Variable] = {}
        self._platform_map: dict[str, str] = {}
        self._platform_rev: dict[str, str] = {}

        self._build_ui(defaults, is_edit=is_edit)
        self._prefill_from_clipboard()
        self.update_idletasks()
        self.lift()
        self.focus_force()
        try:
            self.grab_set()
        except Exception:
            pass

    def _prefill_from_clipboard(self) -> None:
        try:
            clip = str(self.clipboard_get() or "").strip()
        except Exception:
            return
        from core.web_lookup import is_clipboard_damai_hint

        if clip and not str(self._vars["web_query"].get()).strip() and is_clipboard_damai_hint(clip):
            self._vars["web_query"].set(clip)
            self._capture_hint.configure(text="已自动识别剪贴板大麦链接，可点「读链接」或「手机打开」", fg=T.ACCENT)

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
            text="手机打开演出详情页后点「一键读取」，或直接点选下方胶囊快速配置",
            bg=T.BG,
            fg=T.TEXT_FAINT,
            font=(T.FONT_FAMILY, T.SIZE_TINY),
        ).pack(anchor="w")

        # 顶部一键读取手机当前页
        capture_bar = tk.Frame(self, bg=T.CARD_MUTED, highlightthickness=1, highlightbackground=T.BORDER, padx=12, pady=8)
        capture_bar.pack(fill="x", padx=T.PAD, pady=(0, T.PAD_S))
        btn_row = tk.Frame(capture_bar, bg=T.CARD_MUTED)
        btn_row.pack(fill="x")
        self._btn_capture = Pill(
            btn_row, "一键读取手机当前页", self.capture_current_page,
            primary=True, width=142, height=28, font_size=T.SIZE_SMALL, master_bg=T.CARD_MUTED,
        )
        self._btn_capture.pack(side="left")
        self._btn_pick_sku = Pill(
            btn_row, "从选票页点选格子", self.open_sku_picker,
            width=126, height=28, font_size=T.SIZE_SMALL, master_bg=T.CARD_MUTED,
        )
        self._btn_pick_sku.pack(side="left", padx=(6, 0))
        self._capture_hint = tk.Label(
            capture_bar,
            text="自动识别演出信息，或打开选票页点选序号（零OCR）",
            bg=T.CARD_MUTED,
            fg=T.TEXT_MUTED,
            font=(T.FONT_FAMILY, T.SIZE_TINY),
            wraplength=480,
            justify="left",
        )
        self._capture_hint.pack(anchor="w", pady=(6, 0))

        # 联网搜索 / 分享链接直读辅助栏
        web_bar = tk.Frame(self, bg=T.CARD_MUTED, highlightthickness=1, highlightbackground=T.BORDER, padx=12, pady=6)
        web_bar.pack(fill="x", padx=T.PAD, pady=(0, T.PAD_S))
        self._vars["web_query"] = tk.StringVar(value="")
        web_entry = ModernEntry(web_bar, self._vars["web_query"], font_size=T.SIZE_SMALL)
        web_entry.pack(side="left", fill="x", expand=True)
        self._btn_web_search = Pill(
            web_bar, "搜演出", self.open_web_search,
            width=64, height=26, font_size=T.SIZE_TINY, master_bg=T.CARD_MUTED,
        )
        self._btn_web_search.pack(side="left", padx=(6, 0))
        self._btn_web_fetch = Pill(
            web_bar, "读链接", self.fetch_web_link,
            width=64, height=26, font_size=T.SIZE_TINY, master_bg=T.CARD_MUTED,
        )
        self._btn_web_fetch.pack(side="left", padx=(4, 0))
        self._btn_phone_open = Pill(
            web_bar, "手机打开", self.open_link_on_phone,
            width=72, height=26, font_size=T.SIZE_TINY, master_bg=T.CARD_MUTED,
        )
        self._btn_phone_open.pack(side="left", padx=(4, 0))

        # 中部可滚动表单区
        outer = tk.Frame(self, bg=T.CARD, highlightthickness=1, highlightbackground=T.BORDER)
        outer.pack(fill="both", expand=True, padx=T.PAD)

        canvas = tk.Canvas(outer, bg=T.CARD, highlightthickness=0, bd=0, yscrollincrement=20)
        scrollbar = SlimScrollbar(outer, command=canvas.yview, trough_bg=T.CARD)
        body = tk.Frame(canvas, bg=T.CARD)

        def _sync_scrollregion(_e=None) -> None:
            canvas.configure(scrollregion=canvas.bbox("all"))

        body.bind("<Configure>", _sync_scrollregion)
        win_id = canvas.create_window((0, 0), window=body, anchor="nw")
        canvas.bind("<Configure>", lambda e: (canvas.itemconfigure(win_id, width=e.width), _sync_scrollregion()))
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True, padx=12, pady=10)
        scrollbar.pack(side="right", fill="y")
        self._form_canvas = canvas
        self._sync_scrollregion = _sync_scrollregion
        self.after_idle(_sync_scrollregion)

        def _on_wheel(event) -> None:
            top, bottom = canvas.yview()
            if top <= 0.0 and bottom >= 1.0:
                return
            delta = getattr(event, "delta", 0) or 0
            if delta == 0:
                return
            step = int(-delta / 120) if abs(delta) >= 120 else (-1 if delta > 0 else 1)
            canvas.yview_scroll(step * 2, "units")

        self._on_wheel_fn = _on_wheel
        self.bind("<MouseWheel>", _on_wheel)

        # 平台选择（ModernSelect）
        registry = load_platform_registry()
        platform_labels: list[str] = []
        selected_label = ""
        for info in registry:
            suffix = "（骨架）" if info.status == "skeleton" else ""
            label = f"{info.display_name}{suffix}"
            self._platform_map[label] = info.id
            self._platform_rev[info.id] = label
            platform_labels.append(label)
            if info.id == defaults["platform"]:
                selected_label = label
        if not selected_label and platform_labels:
            selected_label = platform_labels[0]

        self._vars["platform_label"] = tk.StringVar(value=selected_label)
        self._add_label(body, "购票平台")
        self._platform_select = ModernSelect(
            body, self._vars["platform_label"], platform_labels, master_bg=T.CARD
        )
        self._platform_select.pack(fill="x", pady=(2, 8))

        # 演出名称 + 智能联动关键字
        self._add_entry(body, "show_name", "演出名称（仅用于软件内显示）", defaults["show_name"])
        self._vars["show_name"].trace_add("write", lambda *_: self._on_show_name_change())

        self._add_entry(body, "keyword", "详情页关键字（自动提取，可微调）", defaults["keyword"])
        self._vars["keyword"].trace_add("write", lambda *_: self._on_keyword_edit())

        # 开票时间 + 快捷点选胶囊
        self._add_label(body, "开票时间（点选快捷时间或微调）")
        day_row = tk.Frame(body, bg=T.CARD)
        day_row.pack(fill="x", pady=(2, 4))
        self._day_chips = ChipGroup(
            day_row, ["今天", "明天", "后天"], multi=False, max_cols=3,
            on_change=self._on_day_pick, master_bg=T.CARD,
        )
        self._day_chips.pack(side="left")
        self._time_chips = ChipGroup(
            body, QUICK_TIMES, multi=False, max_cols=7,
            on_change=self._on_time_pick, master_bg=T.CARD,
        )
        self._time_chips.pack(fill="x", pady=(0, 4))
        self._vars["sale_time"] = tk.StringVar(value=defaults["sale_time"])
        self._make_entry(body, self._vars["sale_time"]).pack(fill="x", pady=(0, 8))

        # 目标场次 + 候选胶囊
        self._add_label(body, "目标场次（点选按优先级排序，也可手动补充）")
        self._session_chips = ChipGroup(
            body, [], multi=True, ordered=True, max_cols=2,
            on_change=self._on_sessions_pick, master_bg=T.CARD,
        )
        self._session_chips.pack(fill="x")
        self._vars["sessions"] = tk.StringVar(value=defaults["sessions"])
        self._make_entry(body, self._vars["sessions"]).pack(fill="x", pady=(2, 4))
        self._add_entry(body, "session_indices", "场次序号（零OCR直击，留空走文字，如 1）", defaults.get("session_indices", ""))

        # 目标票档 + 常用/抓取票档胶囊
        self._add_label(body, "目标票档（点选按优先级排序，也可手动补充）")
        initial_prices = split_items(defaults["prices"])
        price_pool = list(dict.fromkeys([*DEFAULT_PRICE_CHIPS, *initial_prices]))
        self._price_chips = ChipGroup(
            body, price_pool, multi=True, ordered=True, max_cols=6,
            on_change=self._on_prices_pick, master_bg=T.CARD,
        )
        self._price_chips.set_selected(initial_prices)
        self._price_chips.pack(fill="x", pady=(2, 2))
        self._vars["prices"] = tk.StringVar(value=defaults["prices"])
        self._make_entry(body, self._vars["prices"]).pack(fill="x", pady=(2, 4))
        self._add_entry(body, "price_indices", "票档序号（零OCR直击，留空走文字，如 4, 5）", defaults.get("price_indices", ""))

        # 常用观演人勾选 + 自动联动张数
        v_head = tk.Frame(body, bg=T.CARD)
        v_head.pack(fill="x")
        tk.Label(v_head, text="观演人（勾选自动同步张数）", bg=T.CARD, fg=T.TEXT_MUTED, font=(T.FONT_FAMILY, T.SIZE_SMALL)).pack(
            side="left"
        )
        Pill(v_head, "+ 添加常用人", self._add_viewer_prompt, width=88, height=22, font_size=T.SIZE_TINY, master_bg=T.CARD).pack(
            side="right"
        )

        saved_viewers = load_saved_viewers(self.store.directory)
        current_viewers = split_items(defaults["viewers"])
        viewer_pool = list(dict.fromkeys([*saved_viewers, *current_viewers]))
        self._viewer_chips = ChipGroup(
            body, viewer_pool, multi=True, ordered=False, max_cols=4,
            on_change=self._on_viewers_pick, master_bg=T.CARD,
        )
        self._viewer_chips.set_selected(current_viewers)
        self._viewer_chips.pack(fill="x", pady=(4, 2))
        self._vars["viewers"] = tk.StringVar(value=defaults["viewers"])
        self._make_entry(body, self._vars["viewers"]).pack(fill="x", pady=(2, 8))

        # 购票张数 + 选座模式（SegmentControl）
        row_qs = tk.Frame(body, bg=T.CARD)
        row_qs.pack(fill="x", pady=(0, 8))
        self._vars["quantity"] = tk.StringVar(value=str(defaults["quantity"]))
        tk.Label(row_qs, text="张数", bg=T.CARD, fg=T.TEXT_MUTED, font=(T.FONT_FAMILY, T.SIZE_SMALL)).pack(side="left")
        self._qty_seg = SegmentControl(
            row_qs, ["1", "2", "3", "4"], initial=str(defaults["quantity"]),
            on_change=lambda v: self._vars["quantity"].set(v), master_bg=T.CARD,
        )
        self._qty_seg.pack(side="left", padx=(6, 14))

        self._vars["seat_mode"] = tk.StringVar(value=str(defaults["seat_mode"]))
        tk.Label(row_qs, text="选座", bg=T.CARD, fg=T.TEXT_MUTED, font=(T.FONT_FAMILY, T.SIZE_SMALL)).pack(side="left")
        seat_init = "人工选座" if defaults["seat_mode"] == "manual" else "不需要选座"
        self._seat_seg = SegmentControl(
            row_qs, ["不需要选座", "人工选座"], initial=seat_init,
            on_change=lambda v: self._vars["seat_mode"].set("manual" if v == "人工选座" else "no_seat"),
            master_bg=T.CARD,
        )
        self._seat_seg.pack(side="left", padx=(6, 0))

        self._vars["fallback"] = tk.BooleanVar(value=bool(defaults["fallback"]))
        ToggleSwitch(
            body,
            text="售罄时自动顺延尝试下一场次/票档",
            variable=self._vars["fallback"],
            master_bg=T.CARD,
            font_size=T.SIZE_SMALL,
        ).pack(anchor="w", pady=(2, 8))

        # 可折叠高级策略区
        self._adv_toggle = Pill(
            body,
            "▸ 高级策略设置（默认参数已可用）",
            self._toggle_advanced,
            ghost=True,
            height=26,
            font_size=T.SIZE_SMALL,
            bold=True,
            fg=T.ACCENT,
            master_bg=T.CARD,
        )
        self._adv_toggle.pack(anchor="w", pady=(0, 6))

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
        ToggleSwitch(
            self._adv_frame,
            text="接管/成功时响铃提醒",
            variable=self._vars["beep"],
            master_bg=T.CARD_MUTED,
            font_size=T.SIZE_TINY,
            track_w=30,
            track_h=16,
        ).pack(anchor="w", pady=2)
        ToggleSwitch(
            self._adv_frame,
            text="启动时尝试拉起 scrcpy 投屏",
            variable=self._vars["launch_scrcpy"],
            master_bg=T.CARD_MUTED,
            font_size=T.SIZE_TINY,
            track_w=30,
            track_h=16,
        ).pack(anchor="w", pady=2)
        self._add_entry(self._adv_frame, "serial", "指定设备序列号（留空用默认设备）", str(defaults["serial"]), bg=T.CARD_MUTED)

        # 底部错误提示 + 按钮
        self._error_label = tk.Label(
            self, text="", bg=T.BG, fg=T.ERROR,
            font=(T.FONT_FAMILY, T.SIZE_SMALL), justify="left", wraplength=520,
        )
        self._error_label.pack(fill="x", padx=T.PAD, pady=(6, 0))

        foot = tk.Frame(self, bg=T.BG)
        foot.pack(fill="x", padx=T.PAD, pady=T.PAD)
        Pill(foot, "保存", self.save, primary=True, width=88, height=30, master_bg=T.BG).pack(side="right")
        Pill(foot, "取消", self.destroy, width=76, height=30, master_bg=T.BG).pack(side="right", padx=(0, 8))

    # ---------------------------------------------------------- 快捷点选联动
    def _on_show_name_change(self) -> None:
        if self._keyword_touched:
            return
        kw = extract_keyword(str(self._vars["show_name"].get()))
        self._vars["keyword"].set(kw)
        self._keyword_touched = False

    def _on_keyword_edit(self) -> None:
        if str(self._vars["keyword"].get()).strip():
            self._keyword_touched = True

    def _on_day_pick(self, picked: list[str]) -> None:
        if not picked:
            return
        mapping = {"今天": 0, "明天": 1, "后天": 2}
        self._selected_day_offset = mapping.get(picked[0], 1)
        self._apply_quick_sale_time()

    def _on_time_pick(self, picked: list[str]) -> None:
        if not picked:
            return
        self._selected_hm = picked[0]
        self._apply_quick_sale_time()

    def _apply_quick_sale_time(self) -> None:
        h, m = (int(x) for x in self._selected_hm.split(":"))
        dt = (datetime.now(tz=sale_timezone()) + timedelta(days=self._selected_day_offset)).replace(
            hour=h, minute=m, second=0, microsecond=0
        )
        self._vars["sale_time"].set(dt.strftime("%Y-%m-%d %H:%M:%S"))

    def _on_sessions_pick(self, picked: list[str]) -> None:
        self._vars["sessions"].set(", ".join(picked))

    def _on_prices_pick(self, picked: list[str]) -> None:
        self._vars["prices"].set(", ".join(picked))

    def _on_viewers_pick(self, picked: list[str]) -> None:
        self._vars["viewers"].set(", ".join(picked))
        if 1 <= len(picked) <= 4:
            q = str(len(picked))
            self._vars["quantity"].set(q)
            self._qty_seg.select(q, notify=False)

    def _add_viewer_prompt(self) -> None:
        name = ask_text(self, "添加常用观演人", "输入观演人姓名（与 App 实名一致）：", ok_text="添加")
        if not name or not name.strip():
            return
        cleaned = name.strip()
        pool = add_saved_viewers([cleaned], self.store.directory)
        selected = self._viewer_chips.selected
        if cleaned not in selected:
            selected.append(cleaned)
        self._viewer_chips.set_items(pool, selected=selected)
        self._on_viewers_pick(selected)

    # ---------------------------------------------------------- 一键抓取手机当前页
    def capture_current_page(self) -> None:
        self._btn_capture.set_enabled(False)
        self._capture_hint.configure(text="正在读取手机页面…", fg=T.TEXT_MUTED)
        serial = str(self._vars["serial"].get()).strip() or self._default_serial

        def _worker() -> None:
            try:
                page = capture_from_device(serial)
                self.after(0, lambda: self._on_capture_ok(page))
            except Exception as exc:
                self.after(0, lambda e=str(exc): self._on_capture_err(e))

        threading.Thread(target=_worker, name="capture-page", daemon=True).start()

    def _on_capture_ok(self, page: ExtractedPage) -> None:
        self._btn_capture.set_enabled(True)
        self.apply_extracted_page(page)
        hits = []
        if page.show_name:
            hits.append("演出名")
        if page.sale_time:
            hits.append("开票时间")
        if page.sessions:
            hits.append(f"{len(page.sessions)}个场次")
        if page.prices:
            hits.append(f"{len(page.prices)}个票档")
        if page.viewers:
            hits.append(f"{len(page.viewers)}位观演人")
        src_map = {"rapidocr": "RapidOCR", "winrt": "WinOCR", "XML": "XML"}
        src_str = "+".join(src_map.get(s, s) for s in getattr(page, "sources", ()))
        elapsed = getattr(page, "elapsed_ms", 0)
        meta = f"（{src_str}，{elapsed / 1000.0:.1f}s）" if src_str and elapsed > 0 else ""
        msg = (f"已识别{meta}：" + "、".join(hits)) if hits else "已读取页面，未识别到场次/票档（可先点开购票页再读一次）"
        self._capture_hint.configure(text=msg, fg=T.OK if hits else T.WARN)

    def _on_capture_err(self, err: str) -> None:
        self._btn_capture.set_enabled(True)
        self._capture_hint.configure(text=f"读取失败：{err}", fg=T.ERROR)

    def open_sku_picker(self) -> None:
        self._btn_pick_sku.set_enabled(False)
        self._capture_hint.configure(text="正在读取手机选票页格子…", fg=T.TEXT_MUTED)
        serial = str(self._vars["serial"].get()).strip() or self._default_serial
        platform_label = str(self._vars["platform_label"].get())
        platform = self._platform_map.get(platform_label, "damai")

        def _worker() -> None:
            try:
                from gui.sku_picker import capture_sku_snapshot

                snap = capture_sku_snapshot(serial, platform)
                self.after(0, lambda: self._on_sku_snap_ok(snap))
            except Exception as exc:
                self.after(0, lambda e=str(exc): self._on_sku_snap_err(e))

        threading.Thread(target=_worker, name="capture-sku", daemon=True).start()

    def _on_sku_snap_ok(self, snap) -> None:
        self._btn_pick_sku.set_enabled(True)
        if not snap.sessions and not snap.prices:
            self._capture_hint.configure(text="未检测到场次/票档格子，请先在手机上点开大麦选票弹窗", fg=T.WARN)
            return
        from gui.sku_picker import SkuPickerDialog

        try:
            init_s = parse_index_items(str(self._vars["session_indices"].get()))
        except ConfigError:
            init_s = []
        try:
            init_p = parse_index_items(str(self._vars["price_indices"].get()))
        except ConfigError:
            init_p = []
        self._capture_hint.configure(
            text=f"已识别 {len(snap.sessions)} 个场次、{len(snap.prices)} 个票档格子", fg=T.OK
        )
        SkuPickerDialog(
            self,
            snap,
            initial_sessions=init_s,
            initial_prices=init_p,
            on_apply=self._apply_sku_indices,
        )

    def _on_sku_snap_err(self, err: str) -> None:
        self._btn_pick_sku.set_enabled(True)
        self._capture_hint.configure(text=f"读取选票页失败：{err}", fg=T.ERROR)

    def _apply_sku_indices(self, sessions: list[int], prices: list[int]) -> None:
        self._vars["session_indices"].set(", ".join(str(i) for i in sessions))
        self._vars["price_indices"].set(", ".join(str(i) for i in prices))
        if sessions and not str(self._vars["sessions"].get()).strip():
            self._vars["sessions"].set(", ".join(f"第{i}场" for i in sessions))
        if prices and not str(self._vars["prices"].get()).strip():
            self._vars["prices"].set(", ".join(f"第{i}档" for i in prices))

    # ---------------------------------------------------------- 联网搜演出 / 读链接 / 手机直达
    def open_web_search(self) -> None:
        import webbrowser
        from core.web_lookup import build_damai_search_url

        kw = str(self._vars["web_query"].get()).strip() or str(self._vars["show_name"].get()).strip()
        webbrowser.open(build_damai_search_url(kw))
        self._capture_hint.configure(text="已在浏览器打开大麦搜索页，找到演出后复制链接点「读链接」或「手机打开」", fg=T.TEXT_MUTED)

    def fetch_web_link(self) -> None:
        raw = str(self._vars["web_query"].get()).strip()
        if not raw:
            self._capture_hint.configure(text="请先在输入框粘贴大麦演出链接、短链或数字 ID", fg=T.WARN)
            return
        self._btn_web_fetch.set_enabled(False)
        self._capture_hint.configure(text="正在解析链接并读取公开详情…", fg=T.TEXT_MUTED)

        def _worker() -> None:
            try:
                from core.web_lookup import fetch_damai_detail_html, resolve_damai_item_id

                item_id = resolve_damai_item_id(raw)
                if not item_id:
                    self.after(0, lambda: self._on_web_fetch_err("未能从链接中解析出大麦演出 ID（若为验证短链请直接用「手机打开」）"))
                    return
                info = fetch_damai_detail_html(item_id)
                self.after(0, lambda: self._on_web_fetch_ok(info))
            except Exception as exc:
                self.after(0, lambda e=str(exc): self._on_web_fetch_err(e))

        threading.Thread(target=_worker, name="web-fetch", daemon=True).start()

    def _on_web_fetch_ok(self, info) -> None:
        self._btn_web_fetch.set_enabled(True)
        if info.blocked:
            self._capture_hint.configure(text=info.detail, fg=T.WARN)
            return
        hits = []
        if info.show_name:
            self._vars["show_name"].set(info.show_name)
            hits.append("演出名")
        if info.keyword:
            self._vars["keyword"].set(info.keyword)
            self._keyword_touched = True
        if info.sale_time:
            self._vars["sale_time"].set(info.sale_time)
            hits.append("开票时间")
        if info.sessions:
            self._session_chips.set_items(info.sessions, selected=[info.sessions[0]])
            self._vars["sessions"].set(info.sessions[0])
            hits.append(f"{len(info.sessions)}个场次")
        if info.prices:
            self._price_chips.set_items(info.prices, selected=[info.prices[0]])
            self._vars["prices"].set(info.prices[0])
            hits.append(f"{len(info.prices)}个票档")
        if hits:
            msg = "联网已读取：" + "、".join(hits)
            if not info.sessions or not info.prices:
                msg += "（完整场次/票档可点「手机打开」自动读取）"
            self._capture_hint.configure(text=msg, fg=T.OK)
        else:
            self._capture_hint.configure(text="网页未返回静态场次（动态加载），请点「手机打开」直接读取 App", fg=T.WARN)

    def _on_web_fetch_err(self, err: str) -> None:
        self._btn_web_fetch.set_enabled(True)
        self._capture_hint.configure(text=f"联网读取失败：{err}", fg=T.ERROR)

    def open_link_on_phone(self) -> None:
        raw = str(self._vars["web_query"].get()).strip()
        if not raw:
            self._capture_hint.configure(text="请先在输入框粘贴大麦演出链接、短链或数字 ID", fg=T.WARN)
            return
        serial = str(self._vars["serial"].get()).strip() or self._default_serial
        self._btn_phone_open.set_enabled(False)
        self._capture_hint.configure(text="正在解析链接并唤醒手机大麦…", fg=T.TEXT_MUTED)

        def _worker() -> None:
            try:
                import logging
                import time
                from core.device import Device
                from core.driver import Driver
                from core.selectors import load_selectors
                from core.web_lookup import open_damai_item_on_device, resolve_damai_item_id, wait_damai_detail_ready

                item_id = resolve_damai_item_id(raw)
                if not item_id:
                    self.after(0, lambda: self._on_phone_open_err("未能解析出大麦演出 ID，请检查链接"))
                    return
                ok = open_damai_item_on_device(item_id, serial)
                if not ok:
                    self.after(0, lambda: self._on_phone_open_err("ADB 唤起大麦失败，请检查 USB 连接"))
                    return

                wait_damai_detail_ready(serial, timeout_s=4.0)
                page = capture_from_device(serial)
                # 两段连读：若详情页收起了场次/票档，自动点开一次购票弹窗补读
                if not page.sessions or not page.prices:
                    try:
                        dev = Device(serial)
                        dev.connect()
                        drv = Driver(dev, load_selectors("damai"), logging.getLogger("ticketbot.deeplink"))
                        if drv.click_by_name("buy_button", timeout_ms=800).ok:
                            time.sleep(0.65)
                            sku_page = capture_from_device(serial)
                            if not page.sessions and sku_page.sessions:
                                page.sessions = sku_page.sessions
                            if not page.prices and sku_page.prices:
                                page.prices = sku_page.prices
                    except Exception:
                        pass
                self.after(0, lambda: self._on_phone_opened_with_page(page))
            except Exception as exc:
                self.after(0, lambda e=str(exc): self._on_phone_open_err(e))

        threading.Thread(target=_worker, name="phone-open", daemon=True).start()

    def _on_phone_opened_with_page(self, page: ExtractedPage) -> None:
        self._btn_phone_open.set_enabled(True)
        self._on_capture_ok(page)

    def _on_phone_open_err(self, err: str) -> None:
        self._btn_phone_open.set_enabled(True)
        self._capture_hint.configure(text=err, fg=T.ERROR)

    def apply_extracted_page(self, page: ExtractedPage) -> None:
        """把识别结果回填到表单与候选胶囊。"""
        if page.platform and page.platform in self._platform_rev:
            self._platform_select.set_options(list(self._platform_map.keys()), self._platform_rev[page.platform])
        if page.show_name:
            self._vars["show_name"].set(page.show_name)
        if page.keyword:
            self._vars["keyword"].set(page.keyword)
            self._keyword_touched = True
        if page.sale_time:
            self._vars["sale_time"].set(page.sale_time)
        if page.sessions:
            self._session_chips.set_items(page.sessions, selected=[page.sessions[0]])
            self._vars["sessions"].set(page.sessions[0])
        if page.prices:
            self._price_chips.set_items(page.prices, selected=[page.prices[0]])
            self._vars["prices"].set(page.prices[0])
        if page.viewers:
            pool = add_saved_viewers(page.viewers, self.store.directory)
            self._viewer_chips.set_items(pool, selected=self._viewer_chips.selected)

    # ---------------------------------------------------------- 通用辅助
    def _add_label(self, parent, text: str, *, bg: str = T.CARD) -> None:
        tk.Label(parent, text=text, bg=bg, fg=T.TEXT_MUTED, font=(T.FONT_FAMILY, T.SIZE_SMALL)).pack(anchor="w")

    def _make_entry(self, parent, var: tk.Variable) -> ModernEntry:
        return ModernEntry(parent, var, font_size=T.SIZE_BODY)

    def _add_entry(self, parent, key: str, label: str, value: str, *, bg: str = T.CARD) -> None:
        self._add_label(parent, label, bg=bg)
        var = tk.StringVar(value=value)
        self._vars[key] = var
        self._make_entry(parent, var).pack(fill="x", pady=(2, 8))

    def _toggle_advanced(self) -> None:
        self._advanced_open = not self._advanced_open
        if self._advanced_open:
            self._adv_toggle.set_text("▾ 高级策略设置（点击收起）")
            self._adv_frame.pack(fill="x", pady=(0, 8))
        else:
            self._adv_toggle.set_text("▸ 高级策略设置（默认参数已可用）")
            self._adv_frame.pack_forget()
        if hasattr(self, "_sync_scrollregion"):
            self.after_idle(self._sync_scrollregion)

    def build_payload(self) -> dict:
        platform_label = str(self._vars["platform_label"].get())
        form = {
            "platform": self._platform_map.get(platform_label, "damai"),
            "show_name": self._vars["show_name"].get(),
            "keyword": self._vars["keyword"].get(),
            "sale_time": self._vars["sale_time"].get(),
            "sessions": self._vars["sessions"].get(),
            "prices": self._vars["prices"].get(),
            "session_indices": self._vars["session_indices"].get(),
            "price_indices": self._vars["price_indices"].get(),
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
