"""Flow 状态机单元测试：FakeDriver 按页面剧本回答 exists/click，覆盖三个 flow_profile。"""

from __future__ import annotations

import logging
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from core.config_loader import (
    DeviceSection,
    HumanSection,
    SeatSection,
    ShowConfig,
    ShowSection,
    StrategySection,
    TargetSection,
    sale_timezone,
)
from core.errors import RiskControlError, SoldOutError, TakeoverRequired
from core.flow import Flow, State
from core.selectors import load_platform_registry

MARKER_TEXTS = {
    "payment_page_markers": ["立即支付"],
    "slider_markers": ["滑块"],
    "seat_page_markers": ["选座"],
    "risk_markers": ["下单人数过多"],
    "sold_out_markers": ["售罄"],
    "not_started_markers": ["开售提醒"],
    "viewer_section_markers": ["选择观演人"],
}


def _logger() -> logging.Logger:
    logger = logging.getLogger("test.flow")
    if not logger.handlers:
        logger.addHandler(logging.NullHandler())
    logger.setLevel(logging.DEBUG)
    if not hasattr(logger, "result"):
        logger.result = logger.info  # type: ignore[attr-defined]
    return logger


def make_cfg(
    platform: str = "damai",
    *,
    quantity: int = 2,
    viewers: list[str] | None = None,
    fallback: bool = False,
    retry_interval_ms: int = 400,
    retry_timeout_s: int = 5,
    sessions: list[str] | None = None,
    prices: list[str] | None = None,
) -> ShowConfig:
    info = load_platform_registry().get(platform)
    return ShowConfig(
        platform=platform,
        platform_info=info,
        show=ShowSection(
            name="测试场",
            keyword="测试歌手",
            sale_time=datetime.now(tz=sale_timezone()) + timedelta(seconds=10),
        ),
        target=TargetSection(
            sessions=sessions or ["场次A", "场次B"],
            prices=prices or ["680", "580"],
            quantity=quantity,
            fallback=fallback,
        ),
        viewers=viewers or ["张三", "李四"][:quantity],
        seat=SeatSection(mode="no_seat"),
        strategy=StrategySection(
            preheat_seconds=60,
            early_ms=200,
            retry_interval_ms=retry_interval_ms,
            retry_timeout_s=retry_timeout_s,
            leak_interval_s=2,
            leak_duration_min=1,
        ),
        human=HumanSection(beep=False),
        device=DeviceSection(serial=""),
        source_path=Path("memory.yaml"),
    )


class FakeDriver:
    """按页面剧本回答 exists/click 的假驱动。"""

    def __init__(
        self,
        *,
        sessions: list[str] | None = None,
        available_sessions: set[str] | None = None,
        available_prices: set[str] | None = None,
        seats_page: bool = False,
        viewer_count: int | None = 2,
        viewer_readable: bool = True,
        slider_after_submit: bool = False,
        risk_on_detail: bool = False,
        not_started: bool = False,
        viewer_section: bool = True,
        quantity: int = 2,
    ) -> None:
        self.page = "detail"
        self.keyword = "测试歌手"
        self.sessions = sessions or ["场次A", "场次B"]
        self.available_sessions = available_sessions if available_sessions is not None else set(self.sessions)
        self.available_prices = available_prices if available_prices is not None else {"680", "580"}
        self.seats_page = seats_page
        self.viewer_count = viewer_count
        self.viewer_readable = viewer_readable
        self.slider_after_submit = slider_after_submit
        self.risk_on_detail = risk_on_detail
        self.not_started = not_started
        self.viewer_section = viewer_section
        self.quantity = quantity
        self.viewers = ["张三", "李四"][:quantity]
        self.clicks: list[str] = []
        self.submit_clicks = 0
        self.human_takeover_pages: list[str] = []

    # -- 页面内容 ------------------------------------------------------
    def _texts(self) -> set[str]:
        if self.page == "detail":
            texts = {self.keyword}
            if self.not_started or self.risk_on_detail:
                texts.add("开售提醒")
            return texts
        if self.page == "session":
            return set(self.available_sessions)
        if self.page == "price":
            return set(self.available_prices) | {"确定"} | ({"选择观演人"} if self.viewer_section else set())
        if self.page == "order":
            return set(self.viewers) | {"提交订单"} | ({"选择观演人"} if self.viewer_section else set())
        return set()

    def _markers(self) -> set[str]:
        markers: set[str] = set()
        if self.page == "detail":
            if self.not_started:
                markers.add("not_started_markers")
            if self.risk_on_detail:
                markers.add("risk_markers")
        if self.page == "seat":
            markers.add("seat_page_markers")
        if self.page == "slider":
            markers.add("slider_markers")
        if self.page == "payment":
            markers.add("payment_page_markers")
        if self.page == "order" and self.viewer_section:
            markers.add("viewer_section_markers")
        return markers

    # -- Driver 接口 ---------------------------------------------------
    def current_texts(self) -> list[str]:
        return sorted(self._texts())

    def exists_text(self, text: str) -> bool:
        return text in self._texts()

    def click_text(self, text: str, timeout_ms: int = 500):
        self.clicks.append(text)
        result = _result()
        if text not in self._texts():
            return _result(ok=False, detail="not_found")
        if self.page == "session" and text in self.available_sessions:
            self.page = "price"
        elif self.page == "price" and text in self.available_prices:
            self.page = "seat" if self.seats_page else "price"
        return result

    def click_by_name(self, name: str, timeout_ms: int = 500):
        self.clicks.append(name)
        if name == "buy_button" and self.page == "detail":
            if self.not_started:
                return _result(ok=False, detail="not_found")
            self.page = "session"
            return _result()
        if name == "quantity_plus":
            return _result() if self.page == "price" else _result(ok=False, detail="not_found")
        if name == "confirm_button" and self.page == "price":
            self.page = "order"
            return _result()
        if name == "submit_order_button" and self.page == "order":
            self.submit_clicks += 1
            if self.slider_after_submit:
                self.page = "slider"
            else:
                self.page = "payment"
            return _result()
        return _result(ok=False, detail="not_found")

    def exists_by_name(self, name: str) -> bool:
        if name == "buy_button":
            if self.page == "detail":
                return True
            return False
        if name == "confirm_button":
            return self.page == "price"
        if name == "submit_order_button":
            return self.page == "order"
        return False

    def page_contains_any(self, keywords: list[str]) -> str | None:
        for keyword in keywords:
            if keyword in self._texts():
                return keyword
        return None

    def marker_texts(self, name: str) -> list[str]:
        return MARKER_TEXTS.get(name, [])

    def has_marker(self, name: str) -> bool:
        return name in self._markers()

    def marker_hit(self, name: str) -> str | None:
        if not self.has_marker(name):
            return None
        texts = MARKER_TEXTS.get(name) or []
        return texts[0] if texts else name

    def selected_viewer_count(self) -> int | None:
        if not self.viewer_readable:
            return None
        if self.page == "order":
            return self.viewer_count
        return None

    def screenshot(self, tag: str = "shot"):
        return None

    def press_back(self) -> None:
        if self.page == "price":
            self.page = "session"


def _result(ok: bool = True, detail: str = ""):
    from core.driver import StepResult

    return StepResult(ok=ok, elapsed_ms=0, detail=detail)


class FlowTestBase(unittest.TestCase):
    """测试基类：静默日志、假睡眠、可脚本化的人工接管。"""

    def setUp(self) -> None:
        self.logger = _logger()
        self.sleeps: list[float] = []
        self.clock = 1_000_000.0

    def make_flow(self, driver: FakeDriver, cfg: ShowConfig, human_action=None) -> Flow:
        def _sleep(seconds: float) -> None:
            self.sleeps.append(seconds)
            self.clock += max(0.0, float(seconds))  # 假时钟随睡眠推进，避免死循环

        def _now() -> float:
            return self.clock

        def _wait_human(drv, reason, logger, beep_enabled=True):
            if human_action is not None:
                human_action(drv, reason)
            return True

        return Flow(
            driver,
            cfg,
            self.logger,
            sleep_fn=_sleep,
            now_fn=_now,
            wait_human_fn=_wait_human,
            beep_fn=lambda *a, **k: None,
        )

    def states(self, flow: Flow) -> list[str]:
        return [step.state for step in flow.steps]


class StandardProfileTest(FlowTestBase):
    """standard 流程（大麦）的核心用例。"""

    def test_happy_path_reaches_success(self) -> None:
        driver = FakeDriver(quantity=2)
        cfg = make_cfg(quantity=2)
        flow = self.make_flow(driver, cfg)

        flow.ensure_ready()
        result = flow.run()

        self.assertEqual(result.state, State.SUCCESS)
        self.assertEqual(
            self.states(flow),
            ["READY", "WAITING", "BUYING", "SELECT_SESSION", "SELECT_PRICE", "CONFIRM", "SELECT_VIEWER", "SUBMIT", "SUCCESS"],
        )
        self.assertEqual(driver.submit_clicks, 1)

    def test_fallback_on_tries_second_session(self) -> None:
        driver = FakeDriver(available_sessions={"场次B"}, quantity=1, viewer_count=1)
        cfg = make_cfg(quantity=1, viewers=["张三"], fallback=True)
        driver.viewers = ["张三"]
        flow = self.make_flow(driver, cfg)

        flow.ensure_ready()
        result = flow.run()

        self.assertEqual(result.state, State.SUCCESS)
        self.assertIn("场次B", driver.clicks)

    def test_fallback_off_raises_sold_out(self) -> None:
        driver = FakeDriver(available_sessions={"场次B"}, quantity=1, viewer_count=1)
        cfg = make_cfg(quantity=1, viewers=["张三"], fallback=False, retry_timeout_s=5)
        driver.viewers = ["张三"]
        flow = self.make_flow(driver, cfg)

        flow.ensure_ready()
        with self.assertRaises(SoldOutError):
            flow.run()
        self.assertNotIn("场次B", driver.clicks)

    def test_viewer_count_none_requires_takeover(self) -> None:
        driver = FakeDriver(viewer_readable=False, quantity=2)
        cfg = make_cfg(quantity=2)
        flow = self.make_flow(driver, cfg)

        flow.ensure_ready()
        with self.assertRaises(TakeoverRequired) as ctx:
            flow.run()

        self.assertEqual(ctx.exception.reason, "viewer_confirm")
        self.assertEqual(driver.submit_clicks, 0)
        self.assertNotIn("SUBMIT", self.states(flow))

    def test_risk_three_rounds_stops(self) -> None:
        driver = FakeDriver(risk_on_detail=True, not_started=True, quantity=2)
        cfg = make_cfg(quantity=2, retry_timeout_s=30)
        flow = self.make_flow(driver, cfg)

        flow.ensure_ready()
        with self.assertRaises(RiskControlError) as ctx:
            flow.run()

        self.assertGreaterEqual(ctx.exception.count, 3)
        buy_clicks = driver.clicks.count("buy_button")
        self.assertEqual(buy_clicks, 0)  # 风控命中即停，未再点击
        self.assertEqual(flow.risk_count, 3)

    def test_slider_after_submit_requires_takeover(self) -> None:
        driver = FakeDriver(slider_after_submit=True, quantity=2)
        cfg = make_cfg(quantity=2)
        flow = self.make_flow(driver, cfg)

        flow.ensure_ready()
        with self.assertRaises(TakeoverRequired) as ctx:
            flow.run()

        self.assertEqual(ctx.exception.reason, "slider")
        self.assertEqual(driver.submit_clicks, 1)

    def test_retry_interval_clamped_to_300ms(self) -> None:
        driver = FakeDriver(not_started=True, quantity=2)
        cfg = make_cfg(quantity=2, retry_interval_ms=50, retry_timeout_s=1)
        flow = self.make_flow(driver, cfg)

        flow.ensure_ready()
        with self.assertRaises(SoldOutError):
            flow.run()

        self.assertEqual(flow.retry_interval_ms, 300)
        self.assertIn(0.3, self.sleeps)
        self.assertNotIn(0.05, self.sleeps)

    def test_seat_page_requires_takeover(self) -> None:
        driver = FakeDriver(seats_page=True, quantity=2)
        cfg = make_cfg(quantity=2)
        flow = self.make_flow(driver, cfg)

        flow.ensure_ready()
        with self.assertRaises(TakeoverRequired) as ctx:
            flow.run()

        self.assertEqual(ctx.exception.reason, "seat")

    def test_price_fallback_switches_to_next_session(self) -> None:
        """场次A 无可用票档时，fallback=True 必须回退并点击下一候选场次「场次B」。"""
        class SessionPriceSwitchingDriver(FakeDriver):
            def __init__(self) -> None:
                super().__init__(
                    sessions=["场次A", "场次B"],
                    available_sessions={"场次A", "场次B"},
                    available_prices=set(),
                    quantity=1,
                    viewer_count=1,
                )
                self.viewers = ["张三"]
                self.current_session = ""

            def click_text(self, text: str, timeout_ms: int = 500):
                if text == "场次A" and self.page == "session":
                    self.current_session = "场次A"
                    self.available_prices = set()  # 场次A 票档全售罄
                elif text == "场次B" and self.page == "session":
                    self.current_session = "场次B"
                    self.available_prices = {"680"}  # 场次B 有 680 票档
                return super().click_text(text, timeout_ms=timeout_ms)

        driver = SessionPriceSwitchingDriver()
        cfg = make_cfg(
            quantity=1,
            viewers=["张三"],
            fallback=True,
            sessions=["场次A", "场次B"],
            prices=["680"],
        )
        flow = self.make_flow(driver, cfg)

        flow.ensure_ready()
        result = flow.run()

        self.assertEqual(result.state, State.SUCCESS)
        self.assertEqual(driver.clicks.count("场次A"), 1)
        self.assertIn("场次B", driver.clicks)


class SimpleProfileTest(FlowTestBase):
    """simple 流程（如秀动）：没有观演人区时跳过 SELECT_VIEWER。"""

    def test_skips_viewer_when_no_viewer_section(self) -> None:
        driver = FakeDriver(viewer_section=False, viewer_readable=False, quantity=1)
        cfg = make_cfg(platform="showstart", quantity=1, viewers=["张三"])
        flow = self.make_flow(driver, cfg)

        flow.ensure_ready()
        result = flow.run()

        self.assertEqual(result.state, State.SUCCESS)
        self.assertNotIn("SELECT_VIEWER", self.states(flow))
        self.assertIn("SUBMIT", self.states(flow))


class SeatFirstProfileTest(FlowTestBase):
    """seat_first 流程（如猫眼）：选座转人工后回到 SELECT_VIEWER。"""

    def test_seat_then_resume_to_viewer(self) -> None:
        driver = FakeDriver(seats_page=True, quantity=2)
        cfg = make_cfg(platform="maoyan", quantity=2)

        def human_action(drv, reason):
            drv.human_takeover_pages.append(reason)
            drv.page = "order"

        flow = self.make_flow(driver, cfg, human_action=human_action)

        flow.ensure_ready()
        result = flow.run()

        self.assertEqual(result.state, State.SUCCESS)
        self.assertEqual(driver.human_takeover_pages, ["seat"])
        self.assertEqual(
            self.states(flow),
            ["READY", "WAITING", "BUYING", "SELECT_SESSION", "SELECT_PRICE", "SELECT_VIEWER", "SUBMIT", "SUCCESS"],
        )


class MonitorTest(FlowTestBase):
    """捡漏（§9.6）：售罄→第 N 轮可买时切回 BUYING。"""

    def _flow_for_leak(self, driver: FakeDriver):
        cfg = make_cfg(quantity=1, viewers=["张三"])
        flow = self.make_flow(driver, cfg)
        return cfg, flow

    def test_leak_returns_true_when_buyable(self) -> None:
        from core.monitor import run_leak

        driver = FakeDriver(quantity=1, not_started=True)
        cfg, flow = self._flow_for_leak(driver)
        rounds = {"n": 0}

        def fake_sleep(seconds: float) -> None:
            rounds["n"] += 1
            if rounds["n"] >= 3:
                driver.not_started = False  # 第 3 轮出现可买信号

        ok = run_leak(driver, cfg, flow, self.logger, sleep_fn=fake_sleep, now_fn=lambda: self.clock, max_rounds=6)
        self.assertTrue(ok)
        self.assertEqual(rounds["n"], 3)

    def test_leak_times_out(self) -> None:
        from core.monitor import run_leak

        driver = FakeDriver(quantity=1, not_started=True)
        cfg, flow = self._flow_for_leak(driver)
        ok = run_leak(driver, cfg, flow, self.logger, sleep_fn=lambda s: None, now_fn=lambda: self.clock, max_rounds=4)
        self.assertFalse(ok)


class TakeoverTest(FlowTestBase):
    """接管检测（§9.5）：payment → slider → seat 的判定顺序与 wait_human 返回。"""

    def test_detect_payment_first(self) -> None:
        from core.takeover import detect_takeover

        driver = FakeDriver(quantity=1)
        driver.page = "payment"
        self.assertEqual(detect_takeover(driver), "payment")

    def test_detect_slider(self) -> None:
        from core.takeover import detect_takeover

        driver = FakeDriver(quantity=1)
        driver.page = "slider"
        self.assertEqual(detect_takeover(driver), "slider")

    def test_wait_human_returns_when_page_changes(self) -> None:
        from core.takeover import wait_human

        driver = FakeDriver(quantity=1)
        driver.page = "slider"
        ticks = {"n": 0}

        def fake_sleep(seconds: float) -> None:
            ticks["n"] += 1
            driver.page = "payment"  # 人工拖完滑块后页面变化

        ok = wait_human(
            driver, "slider", self.logger, False,
            sleep_fn=fake_sleep, now_fn=lambda: self.clock, enter_event=None, poll_s=0.01,
        )
        self.assertTrue(ok)
        self.assertGreaterEqual(ticks["n"], 1)


if __name__ == "__main__":
    unittest.main()
