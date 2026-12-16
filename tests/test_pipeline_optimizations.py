"""核心 UI 自动化链路优化单元测试：BUYING 时序、快照直击、观演人下滑、scrcpy 静止帧、流生命周期与 ADB 解析。"""

from __future__ import annotations

import logging
import os
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import numpy as np

from core.device import resolve_adb_exe
from core.driver import Driver
from core.flow import BUY_WAIT_S, Flow, State
from core.screen_stream import ScrcpyScreenStream, _adb_exe
from core.selectors import Selector, Selectors
from core.web_lookup import open_damai_item_on_device
from tests.test_flow_mock import FakeDriver, _logger, make_cfg


class _Clock:
    def __init__(self, start: float = 100.0) -> None:
        self.t = start

    def now(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += max(0.0, float(s))


class BuyingTimingAndCongestionTest(unittest.TestCase):
    def test_buying_waits_up_to_1_2s_for_slow_page_transition(self) -> None:
        self.assertEqual(BUY_WAIT_S, 1.2)
        clock = _Clock(100.0)
        click_at: list[float] = []

        class _SlowJumpDriver(FakeDriver):
            def click_by_name(self, name: str, timeout_ms: int = 500):
                res = super().click_by_name(name, timeout_ms=timeout_ms)
                if name == "buy_button" and res.ok:
                    click_at.append(clock.now())
                return res

            def exists_text(self, text: str) -> bool:
                if click_at and (clock.now() - click_at[0]) >= 0.95:
                    self.page = "session"
                return super().exists_text(text)

        drv = _SlowJumpDriver()
        cfg = make_cfg(retry_timeout_s=3)
        flow = Flow(drv, cfg, _logger(), sleep_fn=clock.sleep, now_fn=clock.now)
        next_state = flow._buying()
        self.assertEqual(next_state, State.SELECT_SESSION)
        self.assertEqual(flow.attempts, 1)

    def test_not_started_skips_1_2s_spin_wait(self) -> None:
        clock = _Clock(100.0)
        sleeps: list[float] = []

        def _sleep(s: float) -> None:
            sleeps.append(s)
            clock.sleep(s)

        drv = FakeDriver(not_started=True)

        class _OpenAfterTwoAttempts(FakeDriver):
            def __init__(self) -> None:
                super().__init__(not_started=True)
                self.calls = 0

            def has_marker(self, name: str) -> bool:
                if name == "not_started_markers":
                    self.calls += 1
                    if self.calls >= 2:
                        self.not_started = False
                return super().has_marker(name)

        drv = _OpenAfterTwoAttempts()
        cfg = make_cfg(retry_interval_ms=300, retry_timeout_s=5)
        flow = Flow(drv, cfg, _logger(), sleep_fn=_sleep, now_fn=clock.now)
        next_state = flow._buying()
        self.assertEqual(next_state, State.SELECT_SESSION)
        self.assertNotIn(0.025, sleeps)
        self.assertLess(clock.now() - 100.0, 0.8)

    def test_wait_viewer_page_handles_congestion_without_stuck_sku(self) -> None:
        clock = _Clock(100.0)

        class _CongestionThenOrderDriver(FakeDriver):
            def __init__(self) -> None:
                super().__init__()
                self.page = "price"
                self.congested = True
                self.retry_clicks = 0

            def marker_hit(self, name: str) -> str | None:
                if name == "congestion_markers" and self.congested:
                    return "前方拥堵"
                return None

            def exists_by_name(self, name: str) -> bool:
                if name == "congestion_retry_button" and self.congested:
                    return True
                if name == "confirm_button" and self.page == "price":
                    return True
                return super().exists_by_name(name)

            def click_by_name(self, name: str, timeout_ms: int = 500):
                if name == "congestion_retry_button" and self.congested:
                    self.retry_clicks += 1
                    self.congested = False
                    self.page = "order"
                    from core.driver import StepResult

                    return StepResult(True, 10, "congestion_retry")
                return super().click_by_name(name, timeout_ms=timeout_ms)

        drv = _CongestionThenOrderDriver()
        cfg = make_cfg()
        flow = Flow(drv, cfg, _logger(), sleep_fn=clock.sleep, now_fn=clock.now)
        res = flow._wait_viewer_page(timeout_s=1.0)
        self.assertIsNone(res)
        self.assertEqual(drv.retry_clicks, 1)
        self.assertEqual(flow.risk_count, 0)


class DriverSnapshotAndViewerTest(unittest.TestCase):
    def test_frame_snapshot_direct_click_avoids_rpc(self) -> None:
        xml = (
            "<hierarchy>"
            '<node text="立即提交" bounds="[100,2000][900,2140]" enabled="true" clickable="true"/>'
            '<node text="张三" bounds="[120,600][400,660]" enabled="true" clickable="true"/>'
            "</hierarchy>"
        )

        class _Raw:
            def __init__(self) -> None:
                self.queries = 0

            def dump_hierarchy(self, compressed: bool = True) -> str:
                return xml

            def __call__(self, **_kwargs):
                self.queries += 1
                raise AssertionError("should not fall back to RPC when snapshot hits")

        class _Dev:
            def __init__(self) -> None:
                self.raw = _Raw()
                self.clicks: list[tuple[int, int]] = []

            def click_point(self, x: int, y: int) -> bool:
                self.clicks.append((x, y))
                return True

        selectors = Selectors(
            "damai",
            Path("damai.yaml"),
            {"submit_order_button": Selector(name="submit_order_button", texts=("立即提交",))},
        )
        dev = _Dev()
        drv = Driver(dev, selectors, logging.getLogger("test.snap"), enable_ocr_fallback=False)
        with drv.frame():
            res1 = drv.click_by_name("submit_order_button", timeout_ms=0)
            res2 = drv.click_text("张三", timeout_ms=0)
        self.assertTrue(res1.ok)
        self.assertTrue(res2.ok)
        self.assertEqual(dev.clicks, [(500, 2070), (260, 630)])
        self.assertEqual(dev.raw.queries, 0)

    def test_is_viewer_checked_and_scroll_down_finds_offscreen_viewer(self) -> None:
        xml_page1 = (
            "<hierarchy>"
            '<node text="张三" bounds="[120,600][300,660]" enabled="true"/>'
            '<node resource-id="cn.damai:id/checkbox" checked="true" bounds="[900,600][980,660]" enabled="true"/>'
            '<node text="王五" bounds="[120,760][300,820]" enabled="true"/>'
            '<node resource-id="cn.damai:id/checkbox" checked="false" bounds="[900,760][980,820]" enabled="true"/>'
            "</hierarchy>"
        )
        xml_page2 = (
            "<hierarchy>"
            '<node text="李四" bounds="[120,600][300,660]" enabled="true"/>'
            '<node resource-id="cn.damai:id/checkbox" checked="false" bounds="[900,600][980,660]" enabled="true"/>'
            "</hierarchy>"
        )

        class _ScrollRaw:
            def __init__(self) -> None:
                self.page = 1

            def dump_hierarchy(self, compressed: bool = True) -> str:
                return xml_page1 if self.page == 1 else xml_page2

            def swipe_ext(self, direction: str, scale: float = 0.55) -> None:
                if direction == "up":
                    self.page = 2

        class _ScrollDev:
            def __init__(self) -> None:
                self.raw = _ScrollRaw()

            def scroll_down(self, scale: float = 0.55) -> bool:
                self.raw.swipe_ext("up", scale=scale)
                return True

        selectors = Selectors(
            "damai",
            Path("damai.yaml"),
            {"viewer_checkbox": Selector(name="viewer_checkbox", resource_id="cn.damai:id/checkbox")},
        )
        drv = Driver(_ScrollDev(), selectors, logging.getLogger("test.viewer"), enable_ocr_fallback=False)
        self.assertTrue(drv.is_viewer_checked("张三"))
        self.assertFalse(drv.is_viewer_checked("王五"))
        self.assertTrue(drv.scroll_down())
        self.assertFalse(drv.is_viewer_checked("李四"))

    def test_flow_select_viewer_scrolls_and_skips_already_checked(self) -> None:
        clock = _Clock(100.0)

        class _ViewerScrollDriver(FakeDriver):
            def __init__(self) -> None:
                super().__init__(quantity=2, viewer_count=1)
                self.page = "order"
                self.scrolled = 0
                self.checked_state = {"张三": True, "李四": False}

            def _texts(self) -> set[str]:
                if self.page == "order":
                    visible = {"张三"} if self.scrolled == 0 else {"李四"}
                    return visible | {"提交订单", "选择观演人"}
                return super()._texts()

            def is_viewer_checked(self, name: str) -> bool | None:
                return self.checked_state.get(name)

            def scroll_down(self, scale: float = 0.55) -> bool:
                self.scrolled += 1
                return True

            def click_text(self, text: str, timeout_ms: int = 500):
                res = super().click_text(text, timeout_ms=timeout_ms)
                if res.ok and text in self.checked_state:
                    self.checked_state[text] = not self.checked_state[text]
                    self.viewer_count = sum(1 for v in self.checked_state.values() if v)
                return res

        drv = _ViewerScrollDriver()
        cfg = make_cfg(quantity=2, viewers=["张三", "李四"])
        flow = Flow(drv, cfg, _logger(), sleep_fn=clock.sleep, now_fn=clock.now)
        next_state = flow._select_viewer()
        self.assertEqual(next_state, State.SUBMIT)
        self.assertEqual(drv.scrolled, 1)
        self.assertEqual(drv.clicks, ["李四"])

    def test_wait_viewer_page_waits_for_viewer_after_header_only_frame(self) -> None:
        clock = _Clock(100.0)

        class _HeaderThenViewerDriver(FakeDriver):
            def __init__(self) -> None:
                super().__init__(quantity=1, viewer_count=0)
                self.page = "order"
                self.polls = 0
                self.scrolled = 0
                self.checked = False

            def has_marker(self, name: str, **_kwargs) -> bool:
                if name == "viewer_section_markers":
                    return True
                return super().has_marker(name)

            def selected_viewer_count(self) -> int | None:
                self.polls += 1
                if self.polls == 1:
                    return None
                return 1 if self.checked else 0

            def _texts(self) -> set[str]:
                if self.polls <= 1:
                    return {"选择观演人", "提交订单"}
                return {"选择观演人", "提交订单", "张三"}

            def scroll_down(self, scale: float = 0.55) -> bool:
                self.scrolled += 1
                return True

            def click_text(self, text: str, timeout_ms: int = 500):
                res = super().click_text(text, timeout_ms=timeout_ms)
                if res.ok and text == "张三":
                    self.checked = True
                return res

        drv = _HeaderThenViewerDriver()
        cfg = make_cfg(quantity=1, viewers=["张三"])
        log_records: list[str] = []
        logger = _logger()
        handler = logging.Handler()
        handler.emit = lambda record: log_records.append(record.getMessage())  # type: ignore[method-assign]
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)

        flow = Flow(drv, cfg, logger, sleep_fn=clock.sleep, now_fn=clock.now)
        next_state = flow._select_viewer()
        self.assertEqual(next_state, State.SUBMIT)
        self.assertEqual(drv.scrolled, 0)
        self.assertEqual(drv.clicks, ["张三"])
        self.assertTrue(any("观演人耗时拆分：" in msg for msg in log_records))

    def test_wait_viewer_page_exits_after_grace_when_only_header_visible(self) -> None:
        clock = _Clock(100.0)

        class _HeaderOnlyDriver(FakeDriver):
            def __init__(self) -> None:
                super().__init__(quantity=1, viewer_count=0)
                self.page = "order"

            def has_marker(self, name: str, **_kwargs) -> bool:
                if name == "viewer_section_markers":
                    return True
                return super().has_marker(name)

            def selected_viewer_count(self) -> int | None:
                return None

            def _texts(self) -> set[str]:
                return {"选择观演人", "提交订单"}

        drv = _HeaderOnlyDriver()
        cfg = make_cfg(quantity=1, viewers=["张三"])
        flow = Flow(drv, cfg, _logger(), sleep_fn=clock.sleep, now_fn=clock.now)
        stats: dict[str, object] = {}
        res = flow._wait_viewer_page(timeout_s=2.5, stats=stats)
        self.assertIsNone(res)
        self.assertEqual(stats.get("reason"), "section_grace")
        self.assertLess(clock.now() - 100.0, 0.6)

    def test_wait_viewer_page_counts_empty_frames_without_rpc_storm(self) -> None:
        clock = _Clock(100.0)
        order_xml = (
            "<hierarchy>"
            '<node package="cn.damai" text="选择观演人" bounds="[40,300][300,360]" enabled="true"/>'
            '<node package="cn.damai" text="张三" bounds="[120,600][300,660]" enabled="true"/>'
            '<node package="cn.damai" resource-id="cn.damai:id/checkbox" checked="false" bounds="[900,600][980,660]" enabled="true"/>'
            "</hierarchy>"
        )

        class _Raw:
            def __init__(self) -> None:
                self.calls = 0
                self.app_current_calls = 0

            def dump_hierarchy(self, **_kwargs) -> str:
                self.calls += 1
                return "" if self.calls == 1 else order_xml

            def app_current(self) -> dict[str, str]:
                self.app_current_calls += 1
                return {"package": "cn.damai", "activity": ".OrderActivity"}

            def __call__(self, **_kwargs):
                raise AssertionError("should not fall back to RPC on empty frame")

        class _Dev:
            def __init__(self) -> None:
                self.raw = _Raw()

        selectors = Selectors(
            "damai",
            Path("damai.yaml"),
            {
                "payment_page_markers": Selector("payment_page_markers", texts=("立即支付",)),
                "slider_markers": Selector("slider_markers", texts=("滑块",)),
                "congestion_markers": Selector("congestion_markers", texts=("前方拥堵",)),
                "risk_markers": Selector("risk_markers", texts=("下单人数过多",)),
                "viewer_section_markers": Selector("viewer_section_markers", texts=("选择观演人",)),
                "viewer_checkbox": Selector("viewer_checkbox", resource_id="cn.damai:id/checkbox"),
                "confirm_button": Selector("confirm_button", texts=("确定",)),
            },
        )
        dev = _Dev()
        drv = Driver(dev, selectors, logging.getLogger("test.empty_wait"), enable_ocr_fallback=False)
        drv._sleep = clock.sleep
        drv._monotonic = clock.now
        cfg = make_cfg(quantity=1, viewers=["张三"])
        flow = Flow(drv, cfg, _logger(), sleep_fn=clock.sleep, now_fn=clock.now)
        stats: dict[str, object] = {}
        res = flow._wait_viewer_page(timeout_s=1.0, stats=stats)
        self.assertIsNone(res)
        self.assertEqual(stats.get("snap_none"), 1)
        self.assertEqual(stats.get("rounds"), 2)
        self.assertEqual(dev.raw.app_current_calls, 0)


class ScrcpyStaticAndAdbTest(unittest.TestCase):
    def test_scrcpy_static_frame_kept_when_alive(self) -> None:
        stream = ScrcpyScreenStream("serial-1")
        stream._latest_rgb = np.zeros((10, 10, 3), dtype=np.uint8)
        stream._latest_at = time.monotonic() - 5.0
        stream._alive = True

        self.assertIsNotNone(stream.latest_rgb(max_age_s=0.6))
        self.assertIsNone(stream.latest_rgb(max_age_s=0.6, allow_static=False))
        stream._alive = False
        self.assertIsNone(stream.latest_rgb(max_age_s=0.6))

    def test_flow_stop_stream_on_exit_flag(self) -> None:
        class _StreamFakeDriver(FakeDriver):
            def __init__(self) -> None:
                super().__init__()
                self.stopped = 0

                class _D:
                    pass

                self.device = _D()
                self.device.stop_screen_stream = self._stop

            def _stop(self) -> None:
                self.stopped += 1

        drv1 = _StreamFakeDriver()
        drv1.page = "payment"
        flow1 = Flow(drv1, make_cfg(), _logger())
        flow1.run_from_buying(stop_stream_on_exit=False)
        self.assertEqual(drv1.stopped, 0)

        drv2 = _StreamFakeDriver()
        drv2.page = "payment"
        flow2 = Flow(drv2, make_cfg(), _logger())
        flow2.run_from_buying(stop_stream_on_exit=True)
        self.assertEqual(drv2.stopped, 1)

    def test_resolve_adb_exe_prefers_env_across_modules(self) -> None:
        with patch.dict(os.environ, {"ADBUTILS_ADB_PATH": r"D:\custom\adb.exe"}):
            self.assertEqual(resolve_adb_exe(), r"D:\custom\adb.exe")
            self.assertEqual(_adb_exe(), r"D:\custom\adb.exe")
            with patch("subprocess.run") as mock_run:
                mock_run.return_value.returncode = 0
                self.assertTrue(open_damai_item_on_device("12345678"))
                cmd = mock_run.call_args[0][0]
                self.assertEqual(cmd[0], r"D:\custom\adb.exe")


class FrameDiffGatingTest(unittest.TestCase):
    def test_buying_skips_rpc_while_frame_static_and_wakes_on_change(self) -> None:
        clock = _Clock(100.0)
        static_frame = np.zeros((100, 100, 3), dtype=np.uint8)
        changed_frame = np.full((100, 100, 3), 255, dtype=np.uint8)
        classify_calls = 0

        class _GatedDriver(FakeDriver):
            def __init__(self) -> None:
                super().__init__()
                self.frame_reads = 0

                class _D:
                    pass

                self.device = _D()
                self.device.latest_rgb_frame = self._get_frame

            def _get_frame(self):
                self.frame_reads += 1
                # 1st read: before_rgb; 2nd & 3rd: static; 4th+: changed
                return static_frame if self.frame_reads <= 3 else changed_frame

        drv = _GatedDriver()
        flow = Flow(drv, make_cfg(retry_timeout_s=3), _logger(), sleep_fn=clock.sleep, now_fn=clock.now)
        orig_classify = flow._classify_after_buy

        def _counting_classify():
            nonlocal classify_calls
            classify_calls += 1
            if classify_calls == 1:
                drv.page = "session"
            return orig_classify()

        flow._classify_after_buy = _counting_classify  # type: ignore[method-assign]
        next_state = flow._buying()
        self.assertEqual(next_state, State.SELECT_SESSION)
        self.assertEqual(classify_calls, 1)
        self.assertGreaterEqual(drv.frame_reads, 4)


class PaymentDetectionAndFrameReuseTest(unittest.TestCase):
    def test_payment_marker_detects_alipay_and_cashier_even_with_systemui_snapshot(self) -> None:
        sysui_xml = '<hierarchy><node package="com.android.systemui" text="21:02" bounds="[0,0][100,50]"/></hierarchy>'
        damai_xml = '<hierarchy><node package="cn.damai" text="提交订单" bounds="[0,0][100,50]"/></hierarchy>'

        class _Raw:
            def __init__(self, pkg: str, act: str, xml: str) -> None:
                self.pkg = pkg
                self.act = act
                self.xml = xml
                self.app_current_calls = 0

            def dump_hierarchy(self, compressed: bool = True, **_kwargs) -> str:
                return self.xml

            def app_current(self) -> dict[str, str]:
                self.app_current_calls += 1
                return {"package": self.pkg, "activity": self.act}

        class _Dev:
            def __init__(self, pkg: str, act: str, xml: str) -> None:
                self.raw = _Raw(pkg, act, xml)

        selectors = Selectors("damai", Path("damai.yaml"), {"payment_page_markers": Selector("payment_page_markers", texts=("立即支付",))})

        # Normal Damai screen: check_app_current=False should NOT pay app_current() RPC cost
        drv_order = Driver(_Dev("cn.damai", ".trade.order.DmOrderConfirmActivity", damai_xml), selectors, logging.getLogger("test.pay"), enable_ocr_fallback=False)
        with drv_order.frame():
            self.assertFalse(drv_order.has_marker("payment_page_markers"))
        self.assertEqual(drv_order.device.raw.app_current_calls, 0)

        # FLAG_SECURE Alipay screen (only systemui in XML): auto-triggers app_current()
        drv_alipay = Driver(_Dev("com.eg.android.AlipayGphone", ".AlipayLogin", sysui_xml), selectors, logging.getLogger("test.pay"), enable_ocr_fallback=False)
        with drv_alipay.frame():
            self.assertTrue(drv_alipay.has_marker("payment_page_markers"))
        self.assertEqual(drv_alipay.device.raw.app_current_calls, 1)

        # In-app MspContainerActivity during SUBMIT: check_app_current=True detects it
        drv_msp = Driver(_Dev("cn.damai", "com.alipay.android.msp.ui.views.MspContainerActivity", damai_xml), selectors, logging.getLogger("test.pay"), enable_ocr_fallback=False)
        with drv_msp.frame():
            self.assertTrue(drv_msp.has_marker("payment_page_markers", check_app_current=True))
        self.assertEqual(drv_msp.device.raw.app_current_calls, 1)

    def test_dump_hierarchy_fast_prefers_root_in_active_and_falls_back(self) -> None:
        calls: list[dict] = []

        class _RawFull:
            def dump_hierarchy(self, **kwargs) -> str:
                calls.append(kwargs)
                return "<hierarchy/>"

        class _Dev:
            def __init__(self, raw) -> None:
                self.raw = raw

        drv1 = Driver(_Dev(_RawFull()), Selectors("damai", Path("damai.yaml"), {}), logging.getLogger("test.dump"))
        self.assertEqual(drv1._dump_hierarchy_fast(), "<hierarchy/>")
        self.assertEqual(calls[0], {"compressed": True, "root_in_active": True, "max_depth": 30})

    def test_frame_reuse_fresh_s_avoids_duplicate_dump_until_invalidated(self) -> None:
        xml = '<hierarchy><node text="立即提交" bounds="[100,2000][900,2140]" enabled="true"/></hierarchy>'

        class _Raw:
            def __init__(self) -> None:
                self.dumps = 0

            def dump_hierarchy(self, compressed: bool = True) -> str:
                self.dumps += 1
                return xml

        class _Dev:
            def __init__(self) -> None:
                self.raw = _Raw()

            def click_point(self, _x: int, _y: int) -> bool:
                return True

        selectors = Selectors("damai", Path("damai.yaml"), {"submit_order_button": Selector("submit_order_button", texts=("立即提交",))})
        dev = _Dev()
        drv = Driver(dev, selectors, logging.getLogger("test.reuse"), enable_ocr_fallback=False)

        with drv.frame():
            self.assertTrue(drv.exists_by_name("submit_order_button"))
        with drv.frame(reuse_fresh_s=0.35):
            self.assertTrue(drv.exists_by_name("submit_order_button"))
        self.assertEqual(dev.raw.dumps, 1)

        with drv.frame(reuse_fresh_s=0.35):
            self.assertTrue(drv.click_by_name("submit_order_button").ok)
        with drv.frame(reuse_fresh_s=0.35):
            self.assertTrue(drv.exists_by_name("submit_order_button"))
        self.assertEqual(dev.raw.dumps, 2)


class SecurityShieldAndRecoveryTest(unittest.TestCase):
    def test_slider_marker_detects_container_activity_without_extra_rpc_on_normal_page(self) -> None:
        damai_xml = '<hierarchy><node package="cn.damai" text="提交订单" bounds="[0,0][100,50]"/></hierarchy>'

        class _Raw:
            def __init__(self, act: str) -> None:
                self.act = act
                self.app_current_calls = 0

            def dump_hierarchy(self, **_kwargs) -> str:
                return damai_xml

            def app_current(self) -> dict[str, str]:
                self.app_current_calls += 1
                return {"package": "cn.damai", "activity": self.act}

        class _Dev:
            def __init__(self, act: str) -> None:
                self.raw = _Raw(act)

        selectors = Selectors(
            "damai",
            Path("damai.yaml"),
            {"slider_markers": Selector("slider_markers", texts=("滑块", "安全验证"))},
        )
        drv_norm = Driver(_Dev(".OrderActivity"), selectors, logging.getLogger("test.shield"), enable_ocr_fallback=False)
        with drv_norm.frame():
            self.assertFalse(drv_norm.has_marker("slider_markers"))
        self.assertEqual(drv_norm.device.raw.app_current_calls, 0)

        drv_shield = Driver(
            _Dev("com.alibaba.wireless.security.open.middletier.fc.ui.ContainerActivity"),
            selectors,
            logging.getLogger("test.shield"),
            enable_ocr_fallback=False,
        )
        with drv_shield.frame():
            self.assertTrue(drv_shield.has_marker("slider_markers", check_app_current=True))
        self.assertEqual(drv_shield.device.raw.app_current_calls, 1)

    def test_submit_detects_container_activity_immediately_sharing_app_current(self) -> None:
        clock = _Clock(100.0)
        damai_xml = (
            '<hierarchy>'
            '<node package="cn.damai" text="选择观演人" bounds="[40,300][300,360]" enabled="true"/>'
            '<node package="cn.damai" text="张三" bounds="[120,600][300,660]" enabled="true"/>'
            '<node package="cn.damai" resource-id="cn.damai:id/checkbox" checked="true" bounds="[900,600][980,660]" enabled="true"/>'
            '<node package="cn.damai" text="提交订单" bounds="[100,2000][900,2140]" enabled="true" clickable="true"/>'
            '</hierarchy>'
        )

        class _Raw:
            def __init__(self) -> None:
                self.app_current_calls = 0
                self.submitted = False

            def dump_hierarchy(self, **_kwargs) -> str:
                return damai_xml

            def app_current(self) -> dict[str, str]:
                self.app_current_calls += 1
                if self.submitted:
                    return {"package": "cn.damai", "activity": "com.alibaba.wireless.security.open.middletier.fc.ui.ContainerActivity"}
                return {"package": "cn.damai", "activity": ".OrderActivity"}

        class _Dev:
            def __init__(self) -> None:
                self.raw = _Raw()

            def click_point(self, _x: int, _y: int) -> bool:
                self.raw.submitted = True
                return True

        selectors = Selectors(
            "damai",
            Path("damai.yaml"),
            {
                "viewer_section_markers": Selector("viewer_section_markers", texts=("选择观演人",)),
                "viewer_checkbox": Selector("viewer_checkbox", resource_id="cn.damai:id/checkbox"),
                "submit_order_button": Selector("submit_order_button", texts=("提交订单",)),
                "payment_page_markers": Selector("payment_page_markers", texts=("立即支付",)),
                "slider_markers": Selector("slider_markers", texts=("滑块",)),
                "risk_markers": Selector("risk_markers", texts=("下单人数过多",)),
                "seat_page_markers": Selector("seat_page_markers", texts=("选座",)),
                "congestion_markers": Selector("congestion_markers", texts=("前方拥堵",)),
            },
        )
        dev = _Dev()
        drv = Driver(dev, selectors, logging.getLogger("test.submit_shield"), enable_ocr_fallback=False)
        drv._sleep = clock.sleep
        drv._monotonic = clock.now
        cfg = make_cfg(quantity=1, viewers=["张三"])
        flow = Flow(drv, cfg, _logger(), sleep_fn=clock.sleep, now_fn=clock.now)

        from core.errors import TakeoverRequired

        with self.assertRaises(TakeoverRequired) as ctx:
            flow._submit()
        self.assertEqual(ctx.exception.reason, "slider")
        self.assertLess(clock.now() - 100.0, 0.5)
        self.assertEqual(dev.raw.app_current_calls, 1)

    def test_wait_viewer_page_detects_container_activity_after_0_45s(self) -> None:
        clock = _Clock(100.0)

        class _Raw:
            def __init__(self) -> None:
                self.app_current_calls = 0

            def dump_hierarchy(self, **_kwargs) -> str:
                return ""

            def app_current(self) -> dict[str, str]:
                self.app_current_calls += 1
                if clock.now() >= 100.45:
                    return {"package": "cn.damai", "activity": "com.alibaba.wireless.security.open.middletier.fc.ui.ContainerActivity"}
                return {"package": "cn.damai", "activity": ".SkuActivity"}

        class _Dev:
            def __init__(self) -> None:
                self.raw = _Raw()

        selectors = Selectors(
            "damai",
            Path("damai.yaml"),
            {
                "payment_page_markers": Selector("payment_page_markers", texts=("立即支付",)),
                "slider_markers": Selector("slider_markers", texts=("滑块",)),
                "congestion_markers": Selector("congestion_markers", texts=("前方拥堵",)),
                "risk_markers": Selector("risk_markers", texts=("下单人数过多",)),
                "viewer_section_markers": Selector("viewer_section_markers", texts=("选择观演人",)),
                "confirm_button": Selector("confirm_button", texts=("确定",)),
            },
        )
        dev = _Dev()
        drv = Driver(dev, selectors, logging.getLogger("test.wait_shield"), enable_ocr_fallback=False)
        drv._sleep = clock.sleep
        drv._monotonic = clock.now
        flow = Flow(drv, make_cfg(quantity=1, viewers=["张三"]), _logger(), sleep_fn=clock.sleep, now_fn=clock.now)
        res = flow._wait_viewer_page(timeout_s=2.5)
        self.assertEqual(res, "slider")
        self.assertLess(clock.now() - 100.0, 1.0)

    def test_wait_human_slider_checks_app_current(self) -> None:
        from core.takeover import wait_human

        calls: list[dict] = []

        class _Drv:
            def __init__(self) -> None:
                self.n = 0

            def has_marker(self, name: str, **kwargs) -> bool:
                calls.append({"name": name, **kwargs})
                self.n += 1
                return self.n == 1

        clock = _Clock(100.0)
        ok = wait_human(_Drv(), "slider", _logger(), beep_enabled=False, poll_s=0.1, sleep_fn=clock.sleep, now_fn=clock.now)
        self.assertTrue(ok)
        self.assertTrue(all(c.get("check_app_current") is True for c in calls))

    def test_select_price_fast_poll_after_session_switch_and_zero_dump_confirm(self) -> None:
        clock = _Clock(100.0)
        sleeps: list[float] = []

        def _sleep(s: float) -> None:
            sleeps.append(s)
            clock.sleep(s)

        sku_loading_xml = (
            '<hierarchy>'
            '<node package="cn.damai" text="场次" bounds="[40,300][200,340]"/>'
            '<node package="cn.damai" resource-id="cn.damai:id/ll_perform_item" bounds="[40,360][300,440]" enabled="true"/>'
            '<node package="cn.damai" resource-id="cn.damai:id/ll_perform_item" bounds="[320,360][580,440]" enabled="true"/>'
            '<node package="cn.damai" text="票档" bounds="[40,500][200,540]"/>'
            '<node package="cn.damai" resource-id="cn.damai:id/btn_buy_view" text="确定" bounds="[100,2000][900,2140]" enabled="true"/>'
            '</hierarchy>'
        )
        sku_ready_xml = (
            '<hierarchy>'
            '<node package="cn.damai" text="场次" bounds="[40,300][200,340]"/>'
            '<node package="cn.damai" resource-id="cn.damai:id/ll_perform_item" bounds="[40,360][300,440]" enabled="true"/>'
            '<node package="cn.damai" resource-id="cn.damai:id/ll_perform_item" bounds="[320,360][580,440]" enabled="true"/>'
            '<node package="cn.damai" text="票档" bounds="[40,500][200,540]"/>'
            '<node package="cn.damai" resource-id="cn.damai:id/ll_perform_item" bounds="[40,560][300,640]" enabled="true"/>'
            '<node package="cn.damai" resource-id="cn.damai:id/btn_buy_view" text="确定" bounds="[100,2000][900,2140]" enabled="true"/>'
            '</hierarchy>'
        )

        class _Raw:
            def __init__(self) -> None:
                self.dumps = 0
                self.price_dumps = 0

            def dump_hierarchy(self, **_kwargs) -> str:
                self.dumps += 1
                self.price_dumps += 1
                return sku_loading_xml if self.price_dumps == 1 else sku_ready_xml

        class _Dev:
            def __init__(self) -> None:
                self.raw = _Raw()
                self.clicks: list[tuple[int, int]] = []
                self.frame_calls = 0

            def click_point(self, x: int, y: int) -> bool:
                self.clicks.append((x, y))
                return True

            def latest_rgb_frame(self):
                self.frame_calls += 1
                return np.zeros((10, 10, 3), dtype=np.uint8)

        selectors = Selectors(
            "damai",
            Path("damai.yaml"),
            {
                "session_option": Selector("session_option", resource_id="cn.damai:id/ll_perform_item"),
                "price_option": Selector("price_option", resource_id="cn.damai:id/ll_perform_item"),
                "confirm_button": Selector("confirm_button", resource_id="cn.damai:id/btn_buy_view", texts=("确定",)),
                "congestion_markers": Selector("congestion_markers", texts=("前方拥堵",)),
                "seat_page_markers": Selector("seat_page_markers", texts=("选座",)),
            },
        )
        dev = _Dev()
        drv = Driver(dev, selectors, logging.getLogger("test.fast_sku"), enable_ocr_fallback=False)
        drv._sleep = _sleep
        drv._monotonic = clock.now

        cfg = make_cfg(quantity=1, viewers=["张三"], fallback=True)
        cfg = replace(cfg, target=replace(cfg.target, session_indices=[2], price_indices=[1]))
        flow = Flow(drv, cfg, _logger(), sleep_fn=_sleep, now_fn=clock.now)
        flow._session_switched_at = clock.now()

        nxt = flow._select_price()
        self.assertEqual(nxt, State.CONFIRM)
        self.assertNotIn(0.4, sleeps)
        dumps_before_confirm = dev.raw.dumps
        nxt2 = flow._confirm()
        self.assertEqual(nxt2, State.SELECT_VIEWER)
        self.assertEqual(dev.raw.dumps, dumps_before_confirm)
        self.assertEqual(dev.clicks[-1], (500, 2070))

    def test_stuck_sku_retries_confirm_then_falls_back_to_next_price_and_never_blind_scrolls_on_timeout(self) -> None:
        clock = _Clock(100.0)
        from core.errors import TakeoverRequired

        class _StuckThenBackupDriver(FakeDriver):
            def __init__(self) -> None:
                super().__init__(quantity=1, viewer_count=1, available_prices={"680", "580"})
                self.viewers = ["张三"]
                self.page = "price"
                self.confirm_attempts = 0
                self.scrolled = 0

            def click_by_name(self, name: str, timeout_ms: int = 500):
                if name == "confirm_button" and self.page == "price":
                    self.confirm_attempts += 1
                    self.clicks.append(name)
                    from core.driver import StepResult

                    if self.confirm_attempts >= 1:
                        self.page = "order"
                    return StepResult(True, 5, "confirm")
                return super().click_by_name(name, timeout_ms=timeout_ms)

            def scroll_down(self, scale: float = 0.55) -> bool:
                self.scrolled += 1
                return True

        drv = _StuckThenBackupDriver()
        cfg = make_cfg(quantity=1, viewers=["张三"], prices=["680", "580"])
        flow = Flow(drv, cfg, _logger(), sleep_fn=clock.sleep, now_fn=clock.now)
        flow._active_price_text = "680"
        state = flow._select_viewer()
        self.assertEqual(state, State.CONFIRM)
        state = flow._confirm()
        self.assertEqual(state, State.SELECT_VIEWER)
        state = flow._select_viewer()
        self.assertEqual(state, State.SUBMIT)
        self.assertEqual(drv.scrolled, 0)

        class _TimeoutBlankDriver(FakeDriver):
            def __init__(self) -> None:
                super().__init__(quantity=1, viewer_count=1)
                self.viewers = ["张三"]
                self.page = "blank"
                self.scrolled = 0

            def scroll_down(self, scale: float = 0.55) -> bool:
                self.scrolled += 1
                return True

        drv_to = _TimeoutBlankDriver()
        flow_to = Flow(drv_to, cfg, _logger(), sleep_fn=clock.sleep, now_fn=clock.now)
        with self.assertRaises(TakeoverRequired) as ctx:
            flow_to._select_viewer()
        self.assertEqual(ctx.exception.reason, "viewer_confirm")
        self.assertEqual(drv_to.scrolled, 0)

    def test_resume_after_slider_routes_payment_order_sku_and_detail(self) -> None:
        clock = _Clock(100.0)
        cfg = make_cfg(quantity=1, viewers=["张三"])

        drv_pay = FakeDriver(quantity=1, viewer_count=1)
        drv_pay.page = "payment"
        res_pay = Flow(drv_pay, cfg, _logger(), sleep_fn=clock.sleep, now_fn=clock.now).resume_after_slider()
        self.assertEqual(res_pay.state, State.SUCCESS)

        drv_ord = FakeDriver(quantity=1, viewer_count=1)
        drv_ord.viewers = ["张三"]
        drv_ord.page = "order"
        res_ord = Flow(drv_ord, cfg, _logger(), sleep_fn=clock.sleep, now_fn=clock.now).resume_after_slider()
        self.assertEqual(res_ord.state, State.SUCCESS)
        self.assertEqual(drv_ord.submit_clicks, 1)

        drv_sku = FakeDriver(quantity=1, viewer_count=1)
        drv_sku.viewers = ["张三"]
        drv_sku.page = "session"
        res_sku = Flow(drv_sku, cfg, _logger(), sleep_fn=clock.sleep, now_fn=clock.now).resume_after_slider()
        self.assertEqual(res_sku.state, State.SUCCESS)


if __name__ == "__main__":
    unittest.main()
