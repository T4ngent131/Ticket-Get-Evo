"""TUI 无终端冒烟测试：用假 Screen 驱动 TuiApp 渲染若干帧，确认不会崩、不会超宽。"""

from __future__ import annotations

import unittest
from pathlib import Path

from tui import ansi
from tui.app import TuiApp

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "config" / "shows" / "example.yaml"


class FakeScreen:
    """记录收到的帧，不写真实终端。"""

    def __init__(self, width: int = 120, height: int = 32) -> None:
        self.width = width
        self.height = height
        self.frames: list[list[str]] = []

    def refresh_size(self):
        return self.width, self.height

    def draw(self, lines):
        self.frames.append(lines)


class AppRenderTest(unittest.TestCase):
    """应用层渲染：不同窗口尺寸与交互状态下都能出完整一帧。"""

    def setUp(self) -> None:
        self.app = TuiApp([EXAMPLE], mock=True)
        self.app.state.logs.clear()

    def tearDown(self) -> None:
        if self.app.state.running:
            self.app.state.stop()
            if self.app.state.thread is not None:
                self.app.state.thread.join(timeout=10)

    def _render(self, width: int, height: int) -> list[str]:
        screen = FakeScreen(width, height)
        self.app.render(screen)
        return screen.frames[-1]

    def test_renders_idle_frame(self) -> None:
        lines = self._render(120, 32)
        self.assertEqual(len(lines), 32)
        for line in lines:
            self.assertLessEqual(ansi.visible_width(line), 120)

    def test_renders_small_terminal(self) -> None:
        lines = self._render(70, 20)
        self.assertEqual(len(lines), 20)
        for line in lines:
            self.assertLessEqual(ansi.visible_width(line), 70)

    def test_renders_with_help(self) -> None:
        self.app.help_visible = True
        lines = self._render(110, 30)
        joined = ansi.strip_ansi("\n".join(lines))
        self.assertIn("帮助 · 快捷键", joined)

    def test_key_handling_does_not_crash(self) -> None:
        for key in ("f", "c", "h", "n", "UP", "DOWN", "ENTER", "?", "x"):
            self.assertTrue(self.app.handle_key(key))

    def test_mock_run_updates_snapshot(self) -> None:
        self.app.start_run()
        self.app.state.thread.join(timeout=30)
        snap = self.app.state.snapshot_copy()
        self.assertFalse(snap.running)
        self.assertEqual(snap.exit_code, 0)
        self.assertTrue(any(step[0] == "SUBMIT" for step in snap.steps))
        lines = self._render(120, 32)
        joined = ansi.strip_ansi("\n".join(lines))
        self.assertIn("SUCCESS", joined)


if __name__ == "__main__":
    unittest.main()
