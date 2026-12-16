"""捡漏模块单元测试：is_buyable 判定、下拉刷新、最小间隔红线与风控停机。"""

from __future__ import annotations

import logging
import unittest
from types import SimpleNamespace

from core.device import Device
from core.errors import RiskControlError, TakeoverRequired
from core.monitor import LEAK_MIN_INTERVAL_S, is_buyable, run_leak


def _logger() -> logging.Logger:
    logger = logging.getLogger("test.monitor")
    if not logger.handlers:
        logger.addHandler(logging.NullHandler())
    logger.setLevel(logging.DEBUG)
    return logger


class _DummyDriver:
    def __init__(self, *, buy_btn: bool = False, not_started: bool = False, sold_out: bool = False, risk: str | None = None):
        self.buy_btn = buy_btn
        self.not_started = not_started
        self.sold_out = sold_out
        self.risk = risk
        self.refreshes: list[str] = []

    def exists_by_name(self, name: str) -> bool:
        return name == "buy_button" and self.buy_btn

    def has_marker(self, name: str) -> bool:
        if name == "not_started_markers":
            return self.not_started
        if name == "sold_out_markers":
            return self.sold_out
        return False

    def marker_hit(self, name: str) -> str | None:
        return self.risk if name == "risk_markers" else None

    def current_texts(self) -> list[str]:
        return ["示例歌手"]

    def refresh_page(self, mode: str = "pull") -> bool:
        self.refreshes.append(mode)
        return True


class _DummyFlow:
    def __init__(self, risk_limit: int = 3) -> None:
        self.risk_count = 0
        self.risk_limit = risk_limit

    def bump_risk(self, hit: str = "") -> int:
        self.risk_count += 1
        return self.risk_count


def _cfg(interval: float = 2.0, duration_min: int = 1, refresh: str = "pull"):
    return SimpleNamespace(
        show=SimpleNamespace(keyword="示例歌手"),
        strategy=SimpleNamespace(
            leak_interval_s=interval,
            leak_duration_min=duration_min,
            leak_refresh=refresh,
        ),
    )


class MonitorUnitTest(unittest.TestCase):
    def test_is_buyable_combinations(self) -> None:
        self.assertTrue(is_buyable(_DummyDriver(buy_btn=True)))
        self.assertFalse(is_buyable(_DummyDriver(buy_btn=False)))
        self.assertFalse(is_buyable(_DummyDriver(buy_btn=True, not_started=True)))
        self.assertFalse(is_buyable(_DummyDriver(buy_btn=True, sold_out=True)))

    def test_run_leak_refreshes_and_respects_min_interval(self) -> None:
        driver = _DummyDriver(buy_btn=True, sold_out=True)
        sleeps: list[float] = []
        now = [0.0]

        def fake_sleep(s: float) -> None:
            sleeps.append(s)
            now[0] += s

        ok = run_leak(
            driver,
            _cfg(interval=1.0, refresh="pull"),
            _DummyFlow(),
            _logger(),
            sleep_fn=fake_sleep,
            now_fn=lambda: now[0],
            max_rounds=3,
            jitter_fn=lambda _: 0.5,  # 即使 jitter 返回 0.5，也必须被钳制到 >= 2.0
        )
        self.assertFalse(ok)
        self.assertEqual(sleeps, [2.0, 2.0])
        self.assertEqual(driver.refreshes, ["pull", "pull"])

    def test_run_leak_returns_true_when_buyable(self) -> None:
        driver = _DummyDriver(buy_btn=True)
        ok = run_leak(
            driver,
            _cfg(),
            _DummyFlow(),
            _logger(),
            sleep_fn=lambda s: None,
            now_fn=lambda: 0.0,
            max_rounds=2,
        )
        self.assertTrue(ok)

    def test_run_leak_raises_on_risk_limit(self) -> None:
        driver = _DummyDriver(risk="下单人数过多")
        flow = _DummyFlow(risk_limit=1)
        with self.assertRaises(RiskControlError):
            run_leak(
                driver,
                _cfg(),
                flow,
                _logger(),
                sleep_fn=lambda s: None,
                now_fn=lambda: 0.0,
                max_rounds=2,
            )

    def test_device_pull_to_refresh_prefers_scrcpy_swipe(self) -> None:
        swipes: list[tuple] = []

        class _Stream:
            def is_control_ready(self) -> bool:
                return True

            def swipe(self, x1, y1, x2, y2, **kwargs) -> bool:
                swipes.append((x1, y1, x2, y2, kwargs))
                return True

        class _Raw:
            def swipe_ext(self, *_a, **_kw):
                raise AssertionError("should not use slow raw.swipe_ext when scrcpy is ready")

        dev = Device("serial-1")
        dev._raw = _Raw()
        dev._screen_stream = _Stream()
        dev._display_size = (1080, 2340)
        self.assertTrue(dev.pull_to_refresh())
        self.assertEqual(len(swipes), 1)
        self.assertEqual(swipes[0][:4], (540, int(2340 * 0.28), 540, int(2340 * 0.72)))

    def test_run_leak_subtracts_round_overhead_and_keeps_min_period(self) -> None:
        now = [0.0]
        sleeps: list[float] = []

        class _SlowRefreshDriver(_DummyDriver):
            def refresh_page(self, mode: str = "pull") -> bool:
                now[0] += 0.4
                return super().refresh_page(mode)

        def fake_sleep(s: float) -> None:
            sleeps.append(round(s, 3))
            now[0] += s

        ok = run_leak(
            _SlowRefreshDriver(buy_btn=True, sold_out=True),
            _cfg(interval=3.0, refresh="pull"),
            _DummyFlow(),
            _logger(),
            sleep_fn=fake_sleep,
            now_fn=lambda: now[0],
            max_rounds=3,
            jitter_fn=lambda v: v,
        )
        self.assertFalse(ok)
        self.assertEqual(sleeps, [2.6, 2.6])
        self.assertGreaterEqual(LEAK_MIN_INTERVAL_S, 2.0)

    def test_run_leak_raises_takeover_on_slider(self) -> None:
        class _SliderDriver(_DummyDriver):
            def has_marker(self, name: str, **_kwargs) -> bool:
                if name == "slider_markers":
                    return True
                return super().has_marker(name)

        with self.assertRaises(TakeoverRequired) as ctx:
            run_leak(
                _SliderDriver(),
                _cfg(),
                _DummyFlow(),
                _logger(),
                sleep_fn=lambda s: None,
                now_fn=lambda: 0.0,
                max_rounds=2,
            )
        self.assertEqual(ctx.exception.reason, "slider")

    def test_run_leak_respects_custom_duration_s(self) -> None:
        now = [0.0]

        def fake_sleep(s: float) -> None:
            now[0] += s

        ok = run_leak(
            _DummyDriver(buy_btn=True, sold_out=True),
            _cfg(interval=2.0, duration_min=30, refresh="pull"),
            _DummyFlow(),
            _logger(),
            sleep_fn=fake_sleep,
            now_fn=lambda: now[0],
            duration_s=3.5,
            jitter_fn=lambda v: v,
        )
        self.assertFalse(ok)
        self.assertLess(now[0], 6.0)


if __name__ == "__main__":
    unittest.main()
