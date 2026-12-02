"""打包路径解析与 Logger 资源清理的单元测试。"""

from __future__ import annotations

import logging
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import logger as logmod
from core.selectors import default_selectors_dir
from gui import history as histmod


class FrozenPathsTest(unittest.TestCase):
    """验证 PyInstaller 打包（sys.frozen=True）下的路径解析。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.exe_dir = self.root / "app"
        self.meipass = self.root / "meipass"
        self.exe_dir.mkdir(parents=True)
        self.meipass.mkdir(parents=True)
        self.exe_path = self.exe_dir / "TicketBot.exe"
        self.exe_path.write_bytes(b"")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _frozen_patches(self):
        return (
            patch.object(sys, "frozen", True, create=True),
            patch.object(sys, "_MEIPASS", str(self.meipass), create=True),
            patch.object(sys, "executable", str(self.exe_path)),
        )

    def test_selectors_dir_prefers_exe_dir_then_falls_back_to_meipass(self) -> None:
        p1, p2, p3 = self._frozen_patches()
        with p1, p2, p3:
            (self.meipass / "selectors").mkdir()
            self.assertEqual(default_selectors_dir(), self.meipass / "selectors")

            (self.exe_dir / "selectors").mkdir()
            self.assertEqual(default_selectors_dir(), self.exe_dir / "selectors")

    def test_logger_and_history_use_exe_logs_dir(self) -> None:
        p1, p2, p3 = self._frozen_patches()
        with p1, p2, p3, patch.dict("os.environ", {"TICKETBOT_LOG_DIR": ""}):
            self.assertEqual(histmod.log_dir(), self.exe_dir / "logs")
            logger = logmod.setup_logger("测试场", console=False)
            try:
                self.assertEqual(logger.log_dir, self.exe_dir / "logs")
                self.assertEqual(logger.screenshot_path("ok").parent, self.exe_dir / "logs")
            finally:
                logmod.close_logger(logger)
                self.assertNotIn(logger.name, logging.Logger.manager.loggerDict)

    def test_discover_configs_uses_exe_dir_when_present(self) -> None:
        from gui.app import discover_configs as gui_discover
        from tui.app import discover_configs as tui_discover

        p1, p2, p3 = self._frozen_patches()
        with p1, p2, p3:
            shows = self.exe_dir / "config" / "shows"
            shows.mkdir(parents=True)
            cfg_file = shows / "my_show.yaml"
            cfg_file.write_text("platform: damai\n", encoding="utf-8")

            self.assertEqual(gui_discover(), [cfg_file])
            self.assertEqual(tui_discover(), [cfg_file])

    def test_writable_root_falls_back_to_appdata_when_exe_dir_unwritable(self) -> None:
        from core import paths as pathsmod

        appdata = self.root / "appdata"
        p1, p2, p3 = self._frozen_patches()
        with (
            p1,
            p2,
            p3,
            patch.dict("os.environ", {"APPDATA": str(appdata)}),
            patch.object(pathsmod, "_is_dir_writable", return_value=False),
        ):
            self.assertEqual(pathsmod.writable_root(), appdata / "TicketBot")

    def test_setup_bundled_adb_prepends_path_and_sets_env(self) -> None:
        from core import paths as pathsmod
        import os

        adb_dir = self.exe_dir / "adb"
        adb_dir.mkdir(parents=True)
        adb_exe = adb_dir / "adb.exe"
        adb_exe.write_bytes(b"")

        p1, p2, p3 = self._frozen_patches()
        with p1, p2, p3, patch.dict("os.environ", {"PATH": "C:\\Windows\\System32", "ADBUTILS_ADB_PATH": ""}):
            os.environ.pop("ADBUTILS_ADB_PATH", None)
            found = pathsmod.setup_bundled_adb()
            self.assertEqual(found, adb_exe)
            self.assertTrue(os.environ["PATH"].startswith(str(adb_dir)))
            self.assertEqual(os.environ.get("ADBUTILS_ADB_PATH"), str(adb_exe))


if __name__ == "__main__":
    unittest.main()
