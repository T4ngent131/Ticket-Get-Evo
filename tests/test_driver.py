"""Driver 定位策略单元测试：不连真机，用假 uiautomator2 对象验证尝试顺序与失败语义。

Driver 是全项目最核心的一层（每个点击都经过它），但此前零覆盖。
这里锁定三件事：
  1. 定位顺序必须是 resourceId → text 精确 → xpath，顺序错了会点错控件
  2. 找不到时返回 not_found 而不是抛异常，让 Flow 能走重试逻辑
  3. 精确匹配的语义：不许模糊命中
"""

from __future__ import annotations

import logging
import unittest
from dataclasses import dataclass, field
from pathlib import Path

from core.driver import Driver, StepResult, _exact_regex
from core.errors import ConfigError
from core.selectors import Selector, Selectors


def quiet_logger(name: str = "test.driver") -> logging.Logger:
    logger = logging.getLogger(name)
    logger.handlers.clear()
    logger.addHandler(logging.NullHandler())
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    if not hasattr(logger, "result"):
        logger.result = logger.info  # type: ignore[attr-defined]
    return logger


def make_selectors(items: dict[str, Selector]) -> Selectors:
    """直接构造 Selectors，跳过 yaml 文件。"""
    return Selectors(platform_id="damai", source=Path("memory.yaml"), items=items)


@dataclass
class FakeNode:
    """假 UiObject：exists / click。"""

    found: bool = True
    click_raises: bool = False
    clicks: int = 0

    @property
    def exists(self) -> bool:
        return self.found

    def click(self) -> None:
        if self.click_raises:
            raise RuntimeError("element not clickable")
        self.clicks += 1


@dataclass
class FakeRaw:
    """假 uiautomator2 Device：d(**kwargs) 返回 FakeNode，并记录查询顺序。"""

    # 命中的策略：key 是 kwargs 的字符串形式（如 "resourceId" / "text" / "xpath"）
    match_on: str = ""
    match_value: str = ""
    click_raises: bool = False
    queries: list[dict] = field(default_factory=list)
    available: set[str] = field(default_factory=set)

    def __call__(self, **kwargs) -> FakeNode:
        self.queries.append(kwargs)
        # 优先用 available 精确判定；否则用 match_on / match_value
        if self.available:
            key = next(iter(kwargs))
            value = str(kwargs[key])
            found = f"{key}={value}" in self.available
        elif self.match_on and self.match_on in kwargs:
            found = str(kwargs[self.match_on]) == self.match_value
        else:
            found = False
        return FakeNode(found=found, click_raises=self.click_raises)

    def dump_hierarchy(self) -> str:
        return "<hierarchy></hierarchy>"


class FakeDevice:
    """假 Device，只实现 Driver 用到的接口。"""

    def __init__(self, raw: FakeRaw) -> None:
        self._raw = raw
        self.texts: list[str] = []
        self.back_pressed = 0

    @property
    def raw(self) -> FakeRaw:
        return self._raw

    def current_texts(self) -> list[str]:
        return list(self.texts)

    def press_back(self) -> None:
        self.back_pressed += 1

    def screenshot(self, path) -> Path:
        return Path(path)


def build_driver(
    selectors: Selectors,
    raw: FakeRaw | None = None,
    *,
    sleep: list[float] | None = None,
    clock: list[float] | None = None,
) -> Driver:
    """构造 Driver，注入假时钟与假 sleep，避免测试真的等待。"""
    device = FakeDevice(raw or FakeRaw())
    driver = Driver(device, selectors, quiet_logger())
    sleeps = sleep if sleep is not None else []
    state = clock if clock is not None else [0.0]

    driver._sleep = lambda seconds: (sleeps.append(seconds), state.__setitem__(0, state[0] + seconds))
    driver._monotonic = lambda: state[0]
    driver.device.texts = []
    return driver


class StrategyOrderTest(unittest.TestCase):
    """定位策略的优先级：resourceId → text → xpath。"""

    def test_resource_id_tried_first(self) -> None:
        selectors = make_selectors({
            "buy_button": Selector(
                name="buy_button",
                resource_id="com.damai:id/buy",
                texts=("立即购票",),
                xpath="//node[@text='立即购票']",
            )
        })
        raw = FakeRaw(available={"resourceId=com.damai:id/buy"})
        driver = build_driver(selectors, raw)

        result = driver.click_by_name("buy_button", timeout_ms=0)

        self.assertTrue(result.ok)
        self.assertEqual(result.detail, str({"resourceId": "com.damai:id/buy"}))
        # 命中第一个策略后就该停止，不许继续试探 text / xpath
        self.assertEqual(len(raw.queries), 1)
        self.assertIn("resourceId", raw.queries[0])

    def test_falls_back_to_text_when_no_resource_id(self) -> None:
        selectors = make_selectors({
            "buy_button": Selector(
                name="buy_button",
                resource_id="",
                texts=("立即购票", "立即预订"),
            )
        })
        raw = FakeRaw(available={"text=立即预订"})
        driver = build_driver(selectors, raw)

        result = driver.click_by_name("buy_button", timeout_ms=0)

        self.assertTrue(result.ok)
        # 第一个 text 不中，第二个中；查询里应出现两个 text 策略
        texts = [q.get("text") for q in raw.queries if "text" in q]
        self.assertEqual(texts[:2], ["立即购票", "立即预订"])

    def test_falls_back_to_xpath_last(self) -> None:
        selectors = make_selectors({
            "submit_order_button": Selector(
                name="submit_order_button",
                resource_id="",
                texts=(),
                xpath="//node[@text='提交订单']",
            )
        })
        raw = FakeRaw(available={"xpath=//node[@text='提交订单']"})
        driver = build_driver(selectors, raw)

        result = driver.click_by_name("submit_order_button", timeout_ms=0)

        self.assertTrue(result.ok)
        self.assertIn("xpath", raw.queries[0])

    def test_empty_selector_returns_empty_selector(self) -> None:
        selectors = make_selectors({"buy_button": Selector(name="buy_button")})
        driver = build_driver(selectors)

        result = driver.click_by_name("buy_button", timeout_ms=0)

        self.assertFalse(result.ok)
        self.assertEqual(result.detail, "empty_selector")

    def test_unknown_name_raises_config_error(self) -> None:
        selectors = make_selectors({"buy_button": Selector(name="buy_button", texts=("x",))})
        driver = build_driver(selectors)

        with self.assertRaises(ConfigError):
            driver.click_by_name("不存在的控件")

    def test_not_found_after_timeout(self) -> None:
        selectors = make_selectors({"buy_button": Selector(name="buy_button", texts=("立即购票",))})
        raw = FakeRaw()  # 什么都不命中
        sleeps: list[float] = []
        clock = [0.0]
        driver = build_driver(selectors, raw, sleep=sleeps, clock=clock)

        result = driver.click_by_name("buy_button", timeout_ms=150)

        self.assertFalse(result.ok)
        self.assertEqual(result.detail, "not_found")
        # 超时前应该在轮询而不是死循环
        self.assertGreaterEqual(len(sleeps), 1)
        self.assertLess(clock[0], 1.0)

    def test_click_failure_reports_click_failed(self) -> None:
        selectors = make_selectors({"buy_button": Selector(name="buy_button", texts=("立即购票",))})
        raw = FakeRaw(available={"text=立即购票"}, click_raises=True)
        driver = build_driver(selectors, raw)

        result = driver.click_by_name("buy_button", timeout_ms=0)

        self.assertFalse(result.ok)
        self.assertEqual(result.detail, "click_failed")


class ExactMatchTest(unittest.TestCase):
    """click_text 只做精确匹配，绝不点模糊结果。"""

    def test_click_text_uses_exact_then_regex(self) -> None:
        selectors = make_selectors({})
        raw = FakeRaw(available={"textMatches=^680$"})
        driver = build_driver(selectors, raw)

        result = driver.click_text("680", timeout_ms=0)

        self.assertTrue(result.ok)
        keys = [next(iter(q)) for q in raw.queries]
        self.assertEqual(keys[:2], ["text", "textMatches"])

    def test_click_text_empty_returns_error(self) -> None:
        driver = build_driver(make_selectors({}))
        result = driver.click_text("", timeout_ms=0)
        self.assertFalse(result.ok)
        self.assertEqual(result.detail, "empty_text")

    def test_exact_regex_escapes_special_chars(self) -> None:
        import re

        # 括号、点号、加号这类正则元字符都必须转义，否则会变成分组/通配
        regex = _exact_regex("680元(含服务费)+")
        self.assertTrue(regex.startswith("^"))
        self.assertTrue(regex.endswith("$"))
        self.assertIn(r"\(", regex)
        self.assertIn(r"\)", regex)
        self.assertIn(r"\+", regex)
        self.assertIn(r"\.", _exact_regex("v1.0"))
        # 转义后必须能精确匹配原文本，且不匹配超集
        self.assertTrue(re.fullmatch(regex, "680元(含服务费)+"))
        self.assertIsNone(re.fullmatch(regex, "680元含服务费"))
        # 中文 + 空格 + 冒号要能原样匹配（场次文字常见）
        session = "2026-01-10 周六 19:30"
        self.assertTrue(re.fullmatch(_exact_regex(session), session))

    def test_exists_by_name_is_immediate(self) -> None:
        selectors = make_selectors({"buy_button": Selector(name="buy_button", texts=("立即购票",))})
        raw = FakeRaw(available={"text=立即购票"})
        driver = build_driver(selectors, raw)

        self.assertTrue(driver.exists_by_name("buy_button"))

    def test_exists_by_name_false_when_missing(self) -> None:
        selectors = make_selectors({"buy_button": Selector(name="buy_button", texts=("立即购票",))})
        driver = build_driver(selectors, FakeRaw())
        self.assertFalse(driver.exists_by_name("buy_button"))


class MarkerTest(unittest.TestCase):
    """标记集合检测：风控/滑块/售罄都靠它。"""

    def _driver(self, texts_on_page: list[str]) -> Driver:
        selectors = make_selectors({
            "risk_markers": Selector(name="risk_markers", texts=("F-10012", "下单人数过多")),
            "sold_out_markers": Selector(name="sold_out_markers", texts=("售罄", "缺货登记")),
        })
        raw = FakeRaw(available={f"text={t}" for t in texts_on_page})
        device = FakeDevice(raw)
        driver = Driver(device, selectors, quiet_logger())
        driver._sleep = lambda s: None
        driver._monotonic = lambda: 0.0
        return driver

    def test_marker_hit_returns_text(self) -> None:
        driver = self._driver(["下单人数过多"])
        self.assertEqual(driver.marker_hit("risk_markers"), "下单人数过多")

    def test_marker_miss_returns_none(self) -> None:
        driver = self._driver(["正常页面"])
        self.assertIsNone(driver.marker_hit("risk_markers"))

    def test_detect_markers_respects_order(self) -> None:
        driver = self._driver(["售罄", "F-10012"])
        self.assertEqual(driver.detect_markers(["risk_markers", "sold_out_markers"]), "risk_markers")

    def test_unknown_marker_name_returns_empty(self) -> None:
        driver = self._driver([])
        self.assertEqual(driver.marker_texts("does_not_exist"), [])
        self.assertFalse(driver.has_marker("does_not_exist"))


class ViewerCountTest(unittest.TestCase):
    """观演人勾选数量：读不到必须返回 None，让 Flow 转人工。"""

    def _driver_with_hierarchy(self, xml: str, scope_id: str = "") -> Driver:
        selectors = make_selectors({
            "viewer_checkbox": Selector(name="viewer_checkbox", resource_id=scope_id),
        })
        raw = FakeRaw()
        raw.dump_hierarchy = lambda: xml  # type: ignore[method-assign]
        device = FakeDevice(raw)
        driver = Driver(device, selectors, quiet_logger())
        driver._sleep = lambda s: None
        driver._monotonic = lambda: 0.0
        return driver

    def test_counts_checked_nodes(self) -> None:
        xml = (
            "<hierarchy>"
            '<node resource-id="v" checked="true"/>'
            '<node resource-id="v" checked="true"/>'
            '<node resource-id="v" checked="false"/>'
            "</hierarchy>"
        )
        driver = self._driver_with_hierarchy(xml, scope_id="v")
        self.assertEqual(driver.selected_viewer_count(), 2)

    def test_returns_none_when_no_checkable_node(self) -> None:
        xml = '<hierarchy><node text="无勾选框"/></hierarchy>'
        driver = self._driver_with_hierarchy(xml)
        self.assertIsNone(driver.selected_viewer_count())

    def test_returns_none_on_bad_xml(self) -> None:
        driver = self._driver_with_hierarchy("<hierarchy><未闭合>")
        self.assertIsNone(driver.selected_viewer_count())

    def test_returns_none_when_dump_fails(self) -> None:
        selectors = make_selectors({"viewer_checkbox": Selector(name="viewer_checkbox")})
        raw = FakeRaw()

        def boom() -> str:
            raise RuntimeError("device disconnected")

        raw.dump_hierarchy = boom  # type: ignore[method-assign]
        driver = Driver(FakeDevice(raw), selectors, quiet_logger())
        self.assertIsNone(driver.selected_viewer_count())

    def test_scope_id_filters_other_checkboxes(self) -> None:
        """有 scope_id 时只统计该 resource-id 下的勾选，避免把无关勾选框算进来。"""
        xml = (
            "<hierarchy>"
            '<node resource-id="wanted" checked="true"/>'
            '<node resource-id="other" checked="true"/>'
            '<node resource-id="other" checked="true"/>'
            "</hierarchy>"
        )
        driver = self._driver_with_hierarchy(xml, scope_id="wanted")
        self.assertEqual(driver.selected_viewer_count(), 1)


class StepResultTest(unittest.TestCase):
    """StepResult 的基本契约。"""

    def test_defaults(self) -> None:
        result = StepResult(ok=True, elapsed_ms=12)
        self.assertTrue(result.ok)
        self.assertEqual(result.elapsed_ms, 12)
        self.assertEqual(result.detail, "")


class SnapshotFrameTest(unittest.TestCase):
    """单帧快照：同一 frame() 内只 dump 一次控件树，且写操作立即失效快照。"""

    def _driver_with_xml(self, xml: str):
        selectors = make_selectors({
            "buy_button": Selector(name="buy_button", texts=("立即购票",)),
            "risk_markers": Selector(name="risk_markers", texts=("下单人数过多",)),
            "sold_out_markers": Selector(name="sold_out_markers", texts=("售罄",)),
            "viewer_checkbox": Selector(name="viewer_checkbox", resource_id="v"),
        })
        raw = FakeRaw(available={"text=立即购票"})
        dumps = {"count": 0}

        def dump_hierarchy(compressed: bool = True) -> str:
            dumps["count"] += 1
            return xml

        raw.dump_hierarchy = dump_hierarchy  # type: ignore[method-assign]
        device = FakeDevice(raw)
        driver = Driver(device, selectors, quiet_logger())
        driver._sleep = lambda s: None
        driver._monotonic = lambda: 0.0
        return driver, dumps, raw

    def test_frame_caches_single_dump_for_multiple_queries(self) -> None:
        xml = (
            "<hierarchy>"
            '<node text="立即购票" enabled="true" clickable="true"/>'
            '<node text="680" enabled="true"/>'
            '<node text="580" enabled="false"/>'
            '<node resource-id="v" checked="true"/>'
            '<node resource-id="v" checked="false"/>'
            "</hierarchy>"
        )
        driver, dumps, raw = self._driver_with_xml(xml)

        with driver.frame():
            self.assertTrue(driver.exists_by_name("buy_button"))
            self.assertFalse(driver.has_marker("risk_markers"))
            self.assertIsNone(driver.marker_hit("sold_out_markers"))
            self.assertIsNone(driver.detect_markers(["risk_markers", "sold_out_markers"]))
            self.assertTrue(driver.exists_text("680", require_enabled=True))
            self.assertFalse(driver.exists_text("580", require_enabled=True))
            self.assertTrue(driver.exists_text("580", require_enabled=False))
            self.assertEqual(driver.selected_viewer_count(), 1)

        self.assertEqual(dumps["count"], 1)
        self.assertEqual(raw.queries, [])

    def test_click_invalidates_frame_snapshot(self) -> None:
        xml = '<hierarchy><node text="立即购票" enabled="true"/></hierarchy>'
        driver, dumps, _ = self._driver_with_xml(xml)

        with driver.frame():
            self.assertTrue(driver.exists_text("立即购票"))
            driver.click_by_name("buy_button", timeout_ms=0)
            self.assertTrue(driver.exists_text("立即购票"))

        self.assertEqual(dumps["count"], 2)

    def test_empty_hierarchy_falls_back_to_rpc(self) -> None:
        driver, dumps, raw = self._driver_with_xml("<hierarchy></hierarchy>")
        with driver.frame():
            self.assertTrue(driver.exists_by_name("buy_button"))
        self.assertEqual(dumps["count"], 1)
        self.assertGreaterEqual(len(raw.queries), 1)

    def test_strict_frame_suppresses_rpc_fallback_and_marks_empty(self) -> None:
        driver, dumps, raw = self._driver_with_xml("<hierarchy></hierarchy>")
        app_current_calls = {"count": 0}

        def app_current() -> dict[str, str]:
            app_current_calls["count"] += 1
            return {"package": "cn.damai", "activity": ".MainActivity"}

        raw.app_current = app_current  # type: ignore[attr-defined]
        with driver.frame(allow_rpc_fallback=False):
            self.assertFalse(driver.has_marker("payment_page_markers"))
            self.assertFalse(driver.exists_by_name("buy_button"))
            self.assertFalse(driver.exists_text("立即购票"))
            self.assertIsNone(driver.page_contains_any(["立即购票", "下单人数过多"]))
            self.assertIsNone(driver.selected_viewer_count())
        self.assertTrue(driver.last_frame_empty)
        self.assertEqual(dumps["count"], 1)
        self.assertEqual(raw.queries, [])
        self.assertEqual(app_current_calls["count"], 0)


class DeviceSerialPickTest(unittest.TestCase):
    """默认序列号选择：兼容模拟器双入口，多真机时明确报错。"""

    def test_pick_serial_handles_single_emulator_and_multi_physical(self) -> None:
        from core.device import _pick_serial_from_list
        from core.errors import DeviceError

        self.assertEqual(_pick_serial_from_list([]), "")
        self.assertEqual(_pick_serial_from_list(["ABC123"]), "ABC123")
        self.assertEqual(_pick_serial_from_list(["emulator-5554", "127.0.0.1:16384"]), "127.0.0.1:16384")
        with self.assertRaises(DeviceError):
            _pick_serial_from_list(["PHY001", "PHY002"])

    def test_parse_adb_devices_output(self) -> None:
        from core.device import parse_adb_devices_output

        raw = (
            "List of devices attached\n"
            "127.0.0.1:16384       device product:MuMu model:2211133C device:mumu\n"
            "RFC12345678            device usb:1-2 product:XQ model:Pixel_8\n"
            "UNAUTH999              unauthorized\n"
            "\n"
        )
        devs = parse_adb_devices_output(raw)
        self.assertEqual(len(devs), 3)
        self.assertEqual(devs[0].serial, "127.0.0.1:16384")
        self.assertTrue(devs[0].is_online)
        self.assertEqual(devs[1].clean_model, "Pixel 8")
        self.assertEqual(devs[1].display_name, "Pixel 8 (RFC12345678)")
        self.assertFalse(devs[2].is_online)
        self.assertEqual(devs[2].state, "unauthorized")


class DriverOcrFallbackTest(unittest.TestCase):
    """XML 找不到时走 OCR 坐标点击兜底；XML 命中时零开销不触发 OCR。"""

    def test_ocr_fallback_runs_only_when_xml_misses(self) -> None:
        selectors = make_selectors({"buy_button": Selector(name="buy_button", texts=("立即购票",))})

        class OcrFakeDevice(FakeDevice):
            def __init__(self, raw):
                super().__init__(raw)
                self.clicks: list[tuple[int, int]] = []
                self.shots = 0

            def screenshot_image(self):
                self.shots += 1
                return object()

            def click_point(self, x: int, y: int) -> bool:
                self.clicks.append((x, y))
                return True

        # 1. XML 命中时不触发 OCR
        dev_hit = OcrFakeDevice(FakeRaw(available={"text=立即购票"}))
        drv_hit = Driver(dev_hit, selectors, quiet_logger(), ocr_finder=lambda *a, **k: (100, 200, "立即购票"))
        res_hit = drv_hit.click_by_name("buy_button", timeout_ms=0)
        self.assertTrue(res_hit.ok)
        self.assertEqual(dev_hit.shots, 0)
        self.assertEqual(dev_hit.clicks, [])

        # 2. XML 未命中时触发 OCR 坐标点击
        dev_miss = OcrFakeDevice(FakeRaw(available=set()))
        drv_miss = Driver(dev_miss, selectors, quiet_logger(), ocr_finder=lambda *a, **k: (540, 1800, "立即购票"))
        res_miss = drv_miss.click_by_name("buy_button", timeout_ms=0)
        self.assertTrue(res_miss.ok)
        self.assertEqual(res_miss.detail, "ocr:立即购票")
        self.assertEqual(dev_miss.shots, 1)
        self.assertEqual(dev_miss.clicks, [(540, 1800)])


if __name__ == "__main__":
    unittest.main()
