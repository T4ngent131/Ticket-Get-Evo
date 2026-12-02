"""Scheduler 单元测试：用可注入假时钟验证倒计时/预热/断连/已过开票时间，不真睡。"""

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
from core.errors import DeviceError
from core.scheduler import Scheduler
from core.selectors import load_platform_registry


def _logger() -> logging.Logger:
    logger = logging.getLogger("test.scheduler")
    if not logger.handlers:
        logger.addHandler(logging.NullHandler())
    logger.setLevel(logging.DEBUG)
    return logger


def make_cfg(sale_time: datetime, early_ms: int = 200, preheat_seconds: int = 60) -> ShowConfig:
    info = load_platform_registry().get("damai")
    return ShowConfig(
        platform="damai",
        platform_info=info,
        show=ShowSection(name="测试场", keyword="测试歌手", sale_time=sale_time),
        target=TargetSection(sessions=["场次A"], prices=["680"], quantity=1),
        viewers=["张三"],
        seat=SeatSection(mode="no_seat"),
        strategy=StrategySection(
            preheat_seconds=preheat_seconds,
            early_ms=early_ms,
            retry_interval_ms=400,
            retry_timeout_s=90,
            leak_interval_s=3,
            leak_duration_min=30,
        ),
        human=HumanSection(beep=False, launch_scrcpy=False),
        device=DeviceSection(serial=""),
        source_path=Path("memory.yaml"),
    )


class FakeClock:
    """可推进的假时钟。"""

    def __init__(self, start: float) -> None:
        self.t = float(start)
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.t += seconds


class SchedulerTest(unittest.TestCase):
    """验证返回时机、预热回调、断连与已过开票时间。"""

    def _scheduler(self, cfg: ShowConfig, clock: FakeClock) -> Scheduler:
        return Scheduler(
            cfg,
            _logger(),
            sleep_fn=clock.sleep,
            now_fn=clock.now,
            sync_ntp=False,
        )

    def test_returns_at_sale_minus_early_ms(self) -> None:
        start = datetime.now(tz=sale_timezone())
        sale = start + timedelta(seconds=100)
        cfg = make_cfg(sale, early_ms=200)
        clock = FakeClock(start.timestamp())
        scheduler = self._scheduler(cfg, clock)

        scheduler.wait_until_sale()

        target = sale.timestamp() - 0.2
        self.assertGreaterEqual(clock.t, target - 0.001)
        self.assertLessEqual(clock.t, target + 0.06)

    def test_preheat_callback_called_once(self) -> None:
        start = datetime.now(tz=sale_timezone())
        sale = start + timedelta(seconds=90)
        cfg = make_cfg(sale, preheat_seconds=30)
        clock = FakeClock(start.timestamp())
        scheduler = self._scheduler(cfg, clock)
        calls: list[float] = []

        scheduler.wait_until_sale(on_preheat=lambda: calls.append(clock.t))

        self.assertEqual(len(calls), 1)
        self.assertAlmostEqual(calls[0], sale.timestamp() - 30.0, delta=0.1)

    def test_past_sale_time_returns_immediately(self) -> None:
        start = datetime.now(tz=sale_timezone())
        sale = start - timedelta(seconds=10)
        cfg = make_cfg(sale)
        clock = FakeClock(start.timestamp())
        scheduler = self._scheduler(cfg, clock)

        scheduler.wait_until_sale()

        self.assertEqual(clock.sleeps, [])

    def test_disconnect_raises_device_error(self) -> None:
        start = datetime.now(tz=sale_timezone())
        sale = start + timedelta(seconds=300)
        cfg = make_cfg(sale)
        clock = FakeClock(start.timestamp())
        scheduler = self._scheduler(cfg, clock)

        with self.assertRaises(DeviceError):
            scheduler.wait_until_sale(connect_check=lambda: False)

    def test_early_ms_500_shifts_target(self) -> None:
        start = datetime.now(tz=sale_timezone())
        sale = start + timedelta(seconds=30)
        cfg = make_cfg(sale, early_ms=500)
        clock = FakeClock(start.timestamp())
        scheduler = self._scheduler(cfg, clock)

        scheduler.wait_until_sale()

        target = sale.timestamp() - 0.5
        self.assertGreaterEqual(clock.t, target - 0.001)
        self.assertLessEqual(clock.t, target + 0.06)

    def test_ntp_fallback_and_min_rtt_selection(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch

        start = datetime.now(tz=sale_timezone())
        cfg = make_cfg(start + timedelta(seconds=60))
        scheduler = Scheduler(
            cfg,
            _logger(),
            ntp_servers=("bad.ntp", "good.ntp"),
            ntp_samples=3,
            now_fn=lambda: start.timestamp(),
            monotonic_fn=lambda: 100.0,
        )

        samples = iter([
            SimpleNamespace(offset=0.50, delay=0.120),
            SimpleNamespace(offset=0.12, delay=0.015),  # 最小 RTT
            SimpleNamespace(offset=0.30, delay=0.080),
        ])

        class FakeNtpClient:
            def request(self, host, version=3, timeout=2.0):
                if host == "bad.ntp":
                    raise TimeoutError("timed out")
                return next(samples)

        with patch("ntplib.NTPClient", FakeNtpClient):
            offset = scheduler.sync_ntp()

        self.assertAlmostEqual(offset, 0.12, places=6)

    def test_monotonic_anchor_resists_wall_clock_jump(self) -> None:
        wall = [1000.0]
        mono = [10.0]
        cfg = make_cfg(datetime.fromtimestamp(1060.0, tz=sale_timezone()))
        scheduler = Scheduler(
            cfg,
            _logger(),
            sync_ntp=False,
            now_fn=lambda: wall[0],
            monotonic_fn=lambda: mono[0],
        )

        t0 = scheduler.now_synced().timestamp()
        # 系统时间被回拨 500 秒，但单调时钟正常前进 2.5 秒
        wall[0] -= 500.0
        mono[0] += 2.5
        t1 = scheduler.now_synced().timestamp()

        self.assertAlmostEqual(t1 - t0, 2.5, places=6)


if __name__ == "__main__":
    unittest.main()
