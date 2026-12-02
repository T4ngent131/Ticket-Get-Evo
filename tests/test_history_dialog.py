"""运行历史弹窗测试：验证列表内容、标签着色与回放回调。

不依赖截图，直接构造窗口检查控件状态——这样在无头/被遮挡环境也能验证。
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import os

from tests.test_gui import HAS_TK

# 测试产生的日志一律写到临时目录，绝不污染项目的 logs/
os.environ.setdefault("TICKETBOT_LOG_DIR", "")


SAMPLE = """[18:47:50] [INFO] [flow] --> BUYING
[18:47:52] [RESULT] [flow] SUCCESS 已进入待付款页
"""


@unittest.skipUnless(HAS_TK, "当前环境没有可用的 Tk 显示")
class HistoryDialogTest(unittest.TestCase):
    """弹窗能正确列出日志目录里的历史运行。"""

    def setUp(self) -> None:
        import tkinter as tk

        from gui import history

        self.root = tk.Tk()
        self.root.withdraw()
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        (self.dir / "logs").mkdir()
        (self.dir / "logs" / "场次A_20261201_184750.log").write_text(SAMPLE, encoding="utf-8")
        (self.dir / "logs" / "场次B_20261201_190000.log").write_text(
            "[19:00:00] [RESULT] [flow] RISK_STOP 风控停机\n", encoding="utf-8")

        # 把 history 的默认 log 目录指到临时目录
        self._orig = history.log_dir
        history.log_dir = lambda root=None: self.dir / "logs"
        self.history = history

    def tearDown(self) -> None:
        # 同 tests/test_gui.py：先强制回收 Tk 变量再销毁窗口，避免 Tcl_AsyncDelete
        import gc

        self.history.log_dir = self._orig
        try:
            gc.collect()
            self.root.destroy()
            gc.collect()
        except Exception:
            pass
        self._tmp.cleanup()

    def _make_dialog(self, on_pick=None):
        from gui.app import HistoryDialog
        import gui.app as app_mod
        import gui.history as hist_mod

        # HistoryDialog.refresh 内部从 gui.history 导入 list_runs，这里确保它走临时目录
        hist_mod.log_dir = self.history.log_dir
        return HistoryDialog(self.root, on_pick=on_pick)

    def test_lists_all_records(self) -> None:
        dialog = self._make_dialog()
        try:
            rows = dialog.tree.get_children()
            self.assertEqual(len(rows), 2)
            # 最新在前
            values = dialog.tree.item(rows[0], "values")
            self.assertEqual(values[1], "场次B")
        finally:
            dialog.destroy()

    def test_success_and_risk_get_different_tags(self) -> None:
        dialog = self._make_dialog()
        try:
            rows = dialog.tree.get_children()
            tags = [dialog.tree.item(r, "tags") for r in rows]
            self.assertIn("bad", tags[0])   # RISK_STOP → 红
            self.assertIn("ok", tags[1])    # SUCCESS → 绿
        finally:
            dialog.destroy()

    def test_pick_invokes_callback_with_record(self) -> None:
        picked: list = []
        dialog = self._make_dialog(on_pick=lambda record: picked.append(record))
        try:
            rows = dialog.tree.get_children()
            dialog.tree.selection_set(rows[0])
            dialog._pick()
            self.assertEqual(len(picked), 1)
            self.assertEqual(picked[0].show, "场次B")
        finally:
            try:
                dialog.destroy()
            except Exception:
                pass

    def test_empty_dir_shows_hint(self) -> None:
        for path in (self.dir / "logs").glob("*.log"):
            path.unlink()
        dialog = self._make_dialog()
        try:
            self.assertEqual(dialog.tree.get_children(), ())
            self.assertIn("还没有历史记录", dialog._empty.cget("text"))
        finally:
            dialog.destroy()


if __name__ == "__main__":
    unittest.main()
