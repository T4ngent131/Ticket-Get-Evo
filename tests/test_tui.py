"""TUI 层单元测试：不连真机也不起全屏终端，验证渲染、状态桥接与演示模式全链路。"""

from __future__ import annotations

import logging
import threading
import unittest
from pathlib import Path

from tui import ansi, views
from tui.mock_device import MockDevice, MockScenario
from tui.runner import run_session
from tui.state import AppState, LogBuffer, LogLine, RunSnapshot

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "config" / "shows" / "example.yaml"


def quiet_logger(name: str) -> logging.Logger:
    logger = logging.getLogger(name)
    logger.handlers.clear()
    logger.addHandler(logging.NullHandler())
    logger.setLevel(logging.INFO)
    logger.propagate = False
    return logger


class AnsiTest(unittest.TestCase):
    """宽字符排版与裁剪。"""

    def test_cjk_width(self) -> None:
        self.assertEqual(ansi.wlen("中文"), 4)
        self.assertEqual(ansi.wlen("ab"), 2)

    def test_truncate_keeps_width(self) -> None:
        text = "中文测试" * 5
        out = ansi.truncate(text, 10)
        self.assertLessEqual(ansi.wlen(out), 10)

    def test_clip_painted_preserves_colors(self) -> None:
        painted = ansi.paint("中文测试" * 3, "red", bold=True)
        clipped = ansi.clip_painted(painted, 9)
        self.assertLessEqual(ansi.visible_width(clipped), 9)
        self.assertIn("\x1b[", clipped)

    def test_pad_aligns_visually(self) -> None:
        self.assertEqual(ansi.wlen(ansi.pad("中文", 8)), 8)
        self.assertEqual(ansi.wlen(ansi.pad("ab", 6, "right")), 6)


class ViewsTest(unittest.TestCase):
    """整屏渲染在多个尺寸下不超宽、行数正确。"""

    def _frame(self, width: int, height: int, state: str = "BUYING") -> list[str]:
        snap = RunSnapshot(state=state, phase="点击购票", running=True, chain_ms=1200, risk_count=1, attempts=3)
        logs = [LogLine("10:00:01", "INFO", "flow", "--> BUYING"), LogLine("10:00:02", "RESULT", "flow", "BUYING 完成 ok=True (+52ms)")]
        return views.render_frame(width, height, snap, None, logs, 0, False, True, "example.yaml", "就绪")

    def test_no_line_exceeds_width(self) -> None:
        for width, height in ((80, 24), (100, 30), (140, 40), (200, 50)):
            with self.subTest(width=width, height=height):
                lines = self._frame(width, height)
                self.assertEqual(len(lines), height)
                for line in lines:
                    self.assertLessEqual(ansi.visible_width(line), width)

    def test_takeover_banner_shown(self) -> None:
        snap = RunSnapshot(state="SUBMIT", running=True, waiting_for_human=True, takeover_reason="slider")
        lines = views.render_frame(100, 30, snap, None, [], 0, False, True, "x.yaml")
        joined = ansi.strip_ansi("\n".join(lines))
        self.assertIn("需要人工接管", joined)

    def test_all_states_render(self) -> None:
        for state in ("READY", "WAITING", "BUYING", "SELECT_SESSION", "SELECT_PRICE", "CONFIRM", "SELECT_VIEWER", "SUBMIT", "SUCCESS", "LEAK"):
            with self.subTest(state=state):
                lines = views.render_frame(100, 28, RunSnapshot(state=state, phase=state), None, [], 0, False, False, "c.yaml")
                self.assertEqual(len(lines), 28)


class StateTest(unittest.TestCase):
    """日志缓冲与状态桥接。"""

    def test_log_buffer_caps_lines(self) -> None:
        buffer = LogBuffer(max_lines=5)
        logger = quiet_logger("state.test.buffer")
        logger.addHandler(buffer)
        for index in range(12):
            logger.info("line %d", index)
        lines, _ = buffer.snapshot()
        self.assertEqual(len(lines), 5)
        self.assertIn("line 11", lines[-1].message)

    def test_bridge_tracks_state_and_steps(self) -> None:
        app = AppState()
        logger = quiet_logger("state.test.bridge")
        app.attach_logger(logger)
        logger.info("--> BUYING")
        logger.info("BUYING 完成 ok=True (+52ms) attempt=1")
        snap = app.snapshot_copy()
        self.assertEqual(snap.state, "BUYING")
        self.assertEqual(snap.chain_ms, 52)
        self.assertEqual(snap.steps[0][0], "BUYING")

    def test_bridge_records_takeover(self) -> None:
        app = AppState()
        logger = quiet_logger("state.test.takeover")
        app.attach_logger(logger)
        logger.warning("需要人工接管（slider）：请手动拖动滑块")
        snap = app.snapshot_copy()
        self.assertTrue(snap.waiting_for_human)
        self.assertEqual(snap.takeover_reason, "slider")


class MockDeviceTest(unittest.TestCase):
    """模拟设备：没有真机也能把页面语义跑一遍。"""

    def test_full_page_flow(self) -> None:
        device = MockDevice(MockScenario(sale_opens_after=0.0, latencies_ms=(0, 0)))
        device.connect()
        self.assertEqual(device.texts().count("立即购票"), 1)
        self.assertTrue(device.click("立即购票"))
        self.assertEqual(device.page, "session")
        self.assertTrue(device.click("2026-01-10 周六 19:30"))
        self.assertEqual(device.page, "price")
        self.assertTrue(device.click("680"))
        self.assertTrue(device.click("确定"))
        self.assertEqual(device.page, "order")
        self.assertTrue(device.click("张三"))
        self.assertTrue(device.click("李四"))
        self.assertTrue(device.click("提交订单"))
        self.assertEqual(device.page, "payment")

    def test_seat_page_marks_marker(self) -> None:
        device = MockDevice(MockScenario(sale_opens_after=0.0, seat_page=True, latencies_ms=(0, 0)))
        device.page = "price"
        device.click("确定")
        self.assertEqual(device.page, "seat")
        self.assertIn("seat_page_markers", device.markers())


class RunnerMockTest(unittest.TestCase):
    """演示模式端到端：跑完整链路应到 SUCCESS（退出码 0）。"""

    def test_mock_session_reaches_payment(self) -> None:
        logger = quiet_logger("runner.mock")
        code = run_session(
            EXAMPLE, logger, mock=True, mode="run",
            stop_event=threading.Event(), human_event=threading.Event(),
        )
        self.assertEqual(code, 0)

    def test_mock_precheck_only(self) -> None:
        logger = quiet_logger("runner.precheck")
        code = run_session(
            EXAMPLE, logger, mock=True, mode="precheck",
            stop_event=threading.Event(), human_event=threading.Event(),
        )
        self.assertEqual(code, 0)

    def test_stop_event_interrupts(self) -> None:
        logger = quiet_logger("runner.stop")
        stop = threading.Event()
        stop.set()
        code = run_session(EXAMPLE, logger, mock=True, mode="run", stop_event=stop, human_event=threading.Event())
        self.assertNotEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
