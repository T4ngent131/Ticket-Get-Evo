"""GUI 层测试：渲染逻辑、格式、卡片的可计算逻辑（不打开真实窗口）。

窗口类需要显示环境，所以在无头环境下只测不依赖 Tk 根窗口的部分，
Tk 相关用例用 skipUnless 保护。
"""

from __future__ import annotations

import os
import unittest
from pathlib import Path

from gui import theme as T

ROOT = Path(__file__).resolve().parents[1]


def _can_open_tk() -> bool:
    """判断当前环境能否创建 Tk 窗口。"""
    try:
        import tkinter as tk

        root = tk.Tk()
        root.destroy()
        return True
    except Exception:
        return False


HAS_TK = _can_open_tk()


class ThemeTest(unittest.TestCase):
    """设计令牌完整性。"""

    def test_all_states_have_labels(self) -> None:
        for state in T.STATE_ORDER:
            self.assertIn(state, T.STATE_LABEL)
            self.assertIn(state, T.STATE_SHORT)
            self.assertIn(state, T.STEP_SHORT)

    def test_level_colors_cover_log_levels(self) -> None:
        for level in ("DEBUG", "INFO", "WARNING", "ERROR", "RESULT"):
            self.assertIn(level, T.LEVEL_COLORS)

    def test_takeover_text_has_all_reasons(self) -> None:
        for reason in ("slider", "seat", "payment", "viewer_confirm"):
            self.assertIn(reason, T.TAKEOVER_TEXT)

    def test_palette_is_neutral_with_single_accent(self) -> None:
        self.assertEqual(T.CARD, "#FFFFFF")
        self.assertEqual(T.ACCENT, "#0A0A0A")
        # 背景应接近白而不是深色
        self.assertGreater(int(T.BG[1:3], 16), 200)

    def test_no_legacy_native_tk_widgets_or_dialogs(self) -> None:
        """门禁：gui/ 下禁止出现老式原生 Tk 控件或 simpledialog/messagebox。"""
        import ast

        forbidden_tk_attrs = {
            "Checkbutton", "Radiobutton", "Button", "Scrollbar",
            "OptionMenu", "Spinbox", "Menu",
        }
        forbidden_imports = {"simpledialog", "messagebox"}
        violations: list[str] = []

        for py_file in sorted((ROOT / "gui").glob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module == "tkinter":
                    for alias in node.names:
                        if alias.name in forbidden_imports:
                            violations.append(f"{py_file.name}:{node.lineno}: from tkinter import {alias.name}")
                elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "tk":
                    if node.attr in forbidden_tk_attrs:
                        violations.append(f"{py_file.name}:{node.lineno}: tk.{node.attr}")
                    elif node.attr == "Entry" and py_file.name != "widgets.py":
                        violations.append(f"{py_file.name}:{node.lineno}: raw tk.Entry outside widgets.py")

        self.assertEqual(violations, [], f"发现禁止的原生控件/弹窗:\n" + "\n".join(violations))


@unittest.skipUnless(HAS_TK, "当前环境没有可用的 Tk 显示")
class WidgetTest(unittest.TestCase):
    """自绘控件的行为。"""

    def setUp(self) -> None:
        import tkinter as tk

        self.root = tk.Tk()
        self.root.geometry("400x300")
        self.root.update_idletasks()

    def tearDown(self) -> None:
        self.root.destroy()

    def test_card_syncs_height_to_content(self) -> None:
        from gui.widgets import Card
        import tkinter as tk

        card = Card(self.root, title="测试")
        card.pack(fill="x")
        for _ in range(5):
            tk.Label(card.body, text="内容行").pack()
        self.root.update_idletasks()
        self.root.update()
        card._sync_height()
        self.assertGreaterEqual(int(card._canvas["height"]), 5 * 18)

    def test_pill_disable_changes_state(self) -> None:
        from gui.widgets import Pill

        clicked: list[int] = []
        pill = Pill(self.root, "按钮", lambda: clicked.append(1))
        pill.pack()
        self.root.update()
        pill.set_enabled(False)
        self.assertFalse(pill._enabled)
        pill.set_enabled(True)
        pill._on_click()
        self.assertEqual(clicked, [1])

    def test_timeline_accepts_every_state(self) -> None:
        from gui.widgets import Timeline

        timeline = Timeline(self.root)
        timeline.pack(fill="x")
        self.root.update()
        for state in T.STATE_ORDER + ["IDLE", "LEAK"]:
            timeline.set_state(state)
        self.root.update()

    def test_logview_replay_freezes_live_updates(self) -> None:
        """回放历史时必须冻结实时推送，否则历史内容会被瞬间覆盖。"""
        from gui.widgets import Card
        from gui.app import LogView

        view = LogView(self.root)
        view.pack(fill="both", expand=True)
        self.root.update()

        backlog = [("INFO", "历史第一行"), ("RESULT", "历史第二行")]
        view.replay("测试 · 12-01 18:47", backlog)
        self.assertTrue(view.replaying)
        self.assertIn("回放", view._title.cget("text"))

        # 回放期间推送实时日志应被忽略
        view.render([type("L", (), {"ts": "00:00:00", "level": "INFO", "message": "实时新行"})()])
        self.root.update()
        content = view.text.get("1.0", "end")
        self.assertIn("历史第一行", content)
        self.assertNotIn("实时新行", content)

        view._back_to_live()
        self.assertFalse(view.replaying)
        self.assertEqual(view._title.cget("text"), "运行日志")

    def test_logview_history_button_has_handler(self) -> None:
        """「历史」按钮必须挂上回调，否则点了没反应。"""
        from gui.app import LogView

        called: list[int] = []
        view = LogView(self.root)
        view.set_history_handler(lambda: called.append(1))
        view.pack()
        self.root.update()
        view._open_history_slot()
        self.assertEqual(called, [1])

    def test_badge_and_meter(self) -> None:
        from gui.widgets import Badge, MeterBar

        badge = Badge(self.root, "演示模式")
        badge.pack()
        meter = MeterBar(self.root)
        meter.pack(fill="x")
        self.root.update()
        badge.set("运行中", fg=T.OK, bg=T.OK_BG)
        meter.set(0.66, T.WARN)
        self.root.update()

    def test_logview_incremental_render_appends_only_new_lines(self) -> None:
        from gui.app import LogView
        from tui.state import LogLine

        view = LogView(self.root)
        view.pack(fill="both", expand=True)
        self.root.update()

        lines = [
            LogLine(ts="00:00:01", level="INFO", module="flow", message="第一行", seq=1),
            LogLine(ts="00:00:02", level="INFO", module="flow", message="第二行", seq=2),
        ]
        view.render(lines)
        self.assertEqual(view._last_seq, 2)
        self.assertEqual(view._line_count, 2)

        # 追加第 3 行时不应全量清空重写
        lines.append(LogLine(ts="00:00:03", level="RESULT", module="flow", message="第三行", seq=3))
        view.render(lines)
        self.assertEqual(view._last_seq, 3)
        self.assertEqual(view._line_count, 3)
        content = view.text.get("1.0", "end")
        self.assertIn("第一行", content)
        self.assertIn("第三行", content)

    def test_modern_select_and_segment_control(self) -> None:
        from gui.widgets import ModernSelect, SegmentControl
        import tkinter as tk

        var = tk.StringVar(value="场次A")
        picked: list[str] = []
        sel = ModernSelect(self.root, var, ["场次A", "场次B"], command=picked.append)
        sel.pack(fill="x")
        sel._pick("场次B")
        self.assertEqual(var.get(), "场次B")
        self.assertEqual(picked, ["场次B"])

        modes: list[str] = []
        seg = SegmentControl(self.root, ["全部", "关键", "异常"], initial="全部", on_change=modes.append)
        seg.pack()
        seg.select("异常")
        self.assertEqual(seg.current, "异常")
        self.assertEqual(modes, ["异常"])

    def test_action_banner_and_timeline_timings(self) -> None:
        from gui.widgets import ActionBanner, Timeline

        confirmed: list[int] = []
        banner = ActionBanner(self.root, lambda: confirmed.append(1))
        banner.set_reason("payment")
        self.assertIn("付款", banner._title.cget("text"))

        tl = Timeline(self.root)
        tl.pack(fill="x")
        tl.set_step_timings([("BUYING", 120, "ok"), ("SUBMIT", 1250, "FAIL")])
        self.root.update()
        self.assertEqual(tl._timings["BUYING"], (120, False))
        self.assertEqual(tl._timings["SUBMIT"], (1250, True))

    def test_chip_group_ordered_and_single_select(self) -> None:
        from gui.widgets import ChipGroup

        events: list[list[str]] = []
        chips = ChipGroup(self.root, ["680", "580", "380"], multi=True, ordered=True, on_change=events.append)
        chips.pack()
        chips.toggle("580")
        chips.toggle("680")
        self.assertEqual(chips.selected, ["580", "680"])
        self.assertEqual(chips._labels["580"].cget("text"), "1. 580")
        self.assertEqual(chips._labels["680"].cget("text"), "2. 680")

        single = ChipGroup(self.root, ["今天", "明天"], multi=False)
        single.pack()
        single.toggle("今天")
        single.toggle("明天")
        self.assertEqual(single.selected, ["明天"])

    def test_show_dialog_one_click_chips_and_extract(self) -> None:
        import tempfile
        from core.page_extractor import ExtractedPage
        from core.show_store import ShowStore, add_saved_viewers
        from gui.show_dialog import ShowEditorDialog

        with tempfile.TemporaryDirectory() as tmp:
            store = ShowStore(Path(tmp))
            add_saved_viewers(["张三", "李四"], store.directory)
            dlg = ShowEditorDialog(self.root, store)
            try:
                dlg.apply_extracted_page(
                    ExtractedPage(
                        platform="damai",
                        show_name="【杭州】陈奕迅演唱会",
                        keyword="陈奕迅",
                        sale_time="2026-12-25 13:18:00",
                        sessions=["2026-12-30 周三 19:30"],
                        prices=["680", "580"],
                    )
                )
                self.assertEqual(dlg._vars["show_name"].get(), "【杭州】陈奕迅演唱会")
                self.assertEqual(dlg._vars["keyword"].get(), "陈奕迅")
                self.assertEqual(dlg._vars["sale_time"].get(), "2026-12-25 13:18:00")
                # 点选 2 个观演人自动同步张数 = 2
                dlg._viewer_chips.toggle("张三")
                dlg._viewer_chips.toggle("李四")
                self.assertEqual(dlg._vars["quantity"].get(), "2")
                self.assertEqual(dlg._qty_seg.current, "2")
            finally:
                dlg.destroy()

    def test_toggle_switch_syncs_and_toggles(self) -> None:
        from gui.widgets import ToggleSwitch
        import tkinter as tk

        var = tk.BooleanVar(value=False)
        events: list[bool] = []
        sw = ToggleSwitch(self.root, text="自动捡漏", variable=var, command=events.append)
        sw.pack()
        self.root.update()
        self.assertFalse(sw.get())
        sw.toggle()
        self.assertTrue(sw.get())
        self.assertTrue(var.get())
        self.assertEqual(events, [True])

        sw.set_enabled(False)
        sw.toggle()
        self.assertTrue(sw.get())
        self.assertEqual(events, [True])

    def test_slim_scrollbar_and_modern_entry(self) -> None:
        from gui.widgets import ModernEntry, SlimScrollbar
        import tkinter as tk

        bar = SlimScrollbar(self.root)
        bar.pack(side="right", fill="y")
        self.root.update()
        bar.set(0.0, 1.0)
        self.assertEqual(len(bar.find_all()), 0)
        bar.set(0.0, 0.4)
        self.assertGreater(len(bar.find_all()), 0)

        var = tk.StringVar(value="初始值")
        entry = ModernEntry(self.root, textvariable=var)
        entry.pack(fill="x")
        self.root.update()
        self.assertEqual(entry.get(), "初始值")
        entry._on_focus_in()
        self.assertEqual(entry.cget("highlightbackground"), T.ACCENT)

    def test_pill_pressed_and_dynamic_text(self) -> None:
        from gui.widgets import Pill

        pill = Pill(self.root, "短", ghost=True)
        pill.pack()
        self.root.update()
        w1 = int(pill["width"])
        pill.set_text("发现新版本 v1.0.1")
        pill.set_fg(T.OK)
        self.root.update()
        w2 = int(pill["width"])
        self.assertGreater(w2, w1)
        self.assertEqual(pill._fg_override, T.OK)

    def test_custom_modal_dialogs_and_select_popup(self) -> None:
        from gui.dialogs import ConfirmDialog, TextInputDialog
        from gui.widgets import ModernSelect
        import tkinter as tk

        inp = TextInputDialog(self.root, "输入", "请输入姓名", initial="张三")
        self.root.update()
        inp._var.set("李四")
        inp._on_ok()
        self.assertEqual(inp.result, "李四")

        cfm = ConfirmDialog(self.root, "确认", "确定执行？", danger=True)
        self.root.update()
        cfm._on_cancel()
        self.assertFalse(cfm.result)

        var = tk.StringVar(value="大麦")
        sel = ModernSelect(self.root, var, ["大麦", "猫眼"])
        sel.pack()
        self.root.update()
        sel._open_menu()
        self.assertIsNotNone(sel._popup)
        sel._pick("猫眼")
        self.assertEqual(var.get(), "猫眼")
        self.assertIsNone(sel._popup)


@unittest.skipUnless(HAS_TK, "当前环境没有可用的 Tk 显示")
class WindowTest(unittest.TestCase):
    """主窗口能构建并响应状态更新。"""

    def setUp(self) -> None:
        from gui.app import MainWindow, discover_configs

        configs = discover_configs() or [ROOT / "config" / "shows" / "example.yaml"]
        self.window = MainWindow(configs, mock=True, config=configs[0])
        self.window.update()

    def tearDown(self) -> None:
        # tkinter 的 Variable.__del__ 会在 GC 时回调 Tcl；
        # 如果窗口已销毁、main loop 不在跑，就会触发 Tcl_AsyncDelete 崩溃。
        # 所以先停线程、再在窗口仍存活时强制回收，最后才 destroy。
        import gc

        try:
            self.window.state.stop()
            if self.window.state.thread is not None:
                self.window.state.thread.join(timeout=10)
            gc.collect()
            self.window.destroy()
            gc.collect()
        except Exception:
            pass

    def test_window_builds(self) -> None:
        self.assertIsNotNone(self.window.cfg)
        self.assertEqual(self.window.title(), "Ticket-Get")
        self.assertIsNotNone(self.window._logo_img)
        self.assertIsNotNone(self.window.logo_label)

    def test_first_tick_renders(self) -> None:
        self.window._refresh()
        self.window.update()
        self.assertEqual(self.window.m_risk._value.cget("text"), "0/3")

    def test_mock_run_reaches_success(self) -> None:
        self.window.start_run()
        self.window.state.thread.join(timeout=40)
        for _ in range(5):
            self.window._refresh()
            self.window.update()
        snap = self.window.state.snapshot_copy()
        self.assertEqual(snap.exit_code, 0)
        self.assertIn("SUBMIT", [step[0] for step in snap.steps])

    def test_dropdown_hides_yaml_extension(self) -> None:
        self.assertNotIn(".yaml", self.window.config_var.get())
        self.assertIn("示例歌手巡演-广州站", self.window.config_var.get())

    def test_empty_store_opens_cleanly_and_dialog_saves(self) -> None:
        import tempfile
        from core.show_store import ShowStore
        from gui.app import MainWindow
        from gui.show_dialog import ShowEditorDialog

        with tempfile.TemporaryDirectory() as tmp:
            store = ShowStore(Path(tmp))
            win = MainWindow(None, mock=False, store=store)
            try:
                self.assertIsNone(win.cfg)
                self.assertEqual(win.entries, [])

                saved_entries = []
                dlg = ShowEditorDialog(win, store, on_saved=lambda e: saved_entries.append(e))
                dlg._vars["show_name"].set("林俊杰-上海站")
                dlg._vars["keyword"].set("林俊杰")
                dlg._vars["sessions"].set("2026-12-28 周六 19:30")
                dlg._vars["prices"].set("680")
                dlg._vars["quantity"].set("1")
                dlg._vars["viewers"].set("张三")
                self.assertTrue(dlg.save())
                self.assertEqual(len(saved_entries), 1)
                win._on_show_saved(saved_entries[0])
                self.assertEqual(win.config_var.get(), "林俊杰-上海站")
                self.assertNotIn(".yaml", win.config_var.get())
            finally:
                win.destroy()

    def test_all_controls_mapped_and_within_window_bounds(self) -> None:
        """所有核心按钮与指标在 1200x780 窗口下必须可见且不被裁切。"""
        self.window.geometry("1200x780")
        self.window.update()
        self.window._refresh()
        self.window.update()

        names = (
            "badge_status", "badge_device", "mode_switch",
            "config_menu", "btn_new_show", "btn_edit_show", "btn_del_show",
            "btn_run", "btn_precheck", "btn_leak", "btn_stop",
            "toggle_auto_leak", "btn_logs", "update_btn",
            "m_chain", "m_risk", "state_label", "hero_value", "timeline", "log_view",
        )
        wx = self.window.winfo_rootx()
        wy = self.window.winfo_rooty()
        for name in names:
            widget = getattr(self.window, name)
            self.assertEqual(widget.winfo_ismapped(), 1, f"{name} 未显示")
            w = widget.winfo_width()
            h = widget.winfo_height()
            rx = widget.winfo_rootx() - wx
            ry = widget.winfo_rooty() - wy
            self.assertGreaterEqual(w, 40, f"{name} 宽度过小: {w}")
            self.assertGreaterEqual(h, 20, f"{name} 高度过小: {h}")
            self.assertGreaterEqual(rx, 0, f"{name} 左越界: {rx}")
            self.assertGreaterEqual(ry, 0, f"{name} 上越界: {ry}")
            self.assertLessEqual(rx + w, 1200, f"{name} 右越界: {rx + w}")
            self.assertLessEqual(ry + h, 780, f"{name} 下越界: {ry + h}")

    def test_device_picker_selects_and_updates_badge(self) -> None:
        from core.device import AdbDeviceInfo
        from gui.app import format_device_badge

        devs = [
            AdbDeviceInfo(serial="127.0.0.1:16384", state="device", model="MuMu"),
            AdbDeviceInfo(serial="RFC12345", state="device", model="Pixel_8"),
        ]
        status, label = format_device_badge(devs, "")
        self.assertEqual(status, "connected")
        self.assertIn("2 台设备", label)

        self.window.mock = False
        self.window._adb_devices = devs
        self.window._open_device_menu()
        self.assertIsNotNone(self.window._device_popup)
        self.window.select_device("RFC12345")
        self.assertIsNone(self.window._device_popup)
        self.assertEqual(self.window.selected_serial, "RFC12345")
        self.assertIn("Pixel 8", self.window.badge_device._text)

    def test_pill_survives_spurious_leave_and_cancels_outside_release(self) -> None:
        from types import SimpleNamespace
        from gui.widgets import Pill

        clicked: list[int] = []
        pill = Pill(self.window, "测试按钮", lambda: clicked.append(1), width=120, height=32)
        pill.pack()
        self.window.update()

        pill._on_press()
        pill._on_leave()
        pill._on_release(SimpleNamespace(x=20, y=15))
        self.assertEqual(clicked, [1])

        pill._on_press()
        pill._on_release(SimpleNamespace(x=-10, y=15))
        self.assertEqual(clicked, [1])

    def test_show_editor_dialog_mousewheel_scrolls(self) -> None:
        from types import SimpleNamespace
        from gui.show_dialog import ShowEditorDialog

        dlg = ShowEditorDialog(self.window, self.window.store)
        try:
            dlg.update()
            top0, _ = dlg._form_canvas.yview()
            self.assertEqual(top0, 0.0)

            dlg._on_wheel_fn(SimpleNamespace(delta=-120))
            dlg.update()
            top1, _ = dlg._form_canvas.yview()
            self.assertGreater(top1, 0.0)

            dlg._on_wheel_fn(SimpleNamespace(delta=-40))
            dlg.update()
            top2, _ = dlg._form_canvas.yview()
            self.assertGreater(top2, top1)
        finally:
            dlg.destroy()


if __name__ == "__main__":
    unittest.main()
