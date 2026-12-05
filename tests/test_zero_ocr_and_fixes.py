"""零 OCR 容器序号定位、日期容错匹配与 P0 修复回归测试。"""

from __future__ import annotations

import logging
import tempfile
import unittest
from pathlib import Path

from core.config_loader import load_config
from core.driver import Driver, StepResult
from core.ocr import OcrBox, match_boxes_center
from core.page_extractor import parse_page_boxes
from core.selectors import Selector, Selectors
from core.show_store import ShowStore, form_to_config_dict


class _FakeRaw:
    def __init__(self, xml: str) -> None:
        self._xml = xml
        self.clicks: list[tuple[int, int]] = []

    def dump_hierarchy(self) -> str:
        return self._xml

    def click(self, x: int, y: int) -> None:
        self.clicks.append((int(x), int(y)))


class _FakeDevice:
    def __init__(self, xml: str) -> None:
        self.raw = _FakeRaw(xml)

    def click_point(self, x: int, y: int) -> bool:
        self.raw.click(x, y)
        return True


class ZeroOcrAndFixesTest(unittest.TestCase):
    def test_extractor_strips_dirty_prefix_before_session_date(self) -> None:
        boxes = [
            OcrBox("汪峰「相信未来」演唱会-广州站", 40, 200, 800, 260),
            OcrBox("果集2027.01.09周六19:00", 60, 700, 500, 760),
        ]
        page = parse_page_boxes(boxes, package_name="cn.damai", screen_height=2340)
        self.assertEqual(page.sessions, ["2027.01.09周六19:00"])

    def test_match_boxes_center_matches_canonical_datetime(self) -> None:
        boxes = [OcrBox("2027-01-09 周六 19:00 预售", 100, 700, 400, 760)]
        hit = match_boxes_center(boxes, ["果集2027.01.09周六19:00"], exact=False)
        self.assertIsNotNone(hit)
        self.assertEqual((hit[0], hit[1]), (250, 730))

    def test_driver_list_option_boxes_splits_shared_damai_id(self) -> None:
        xml = (
            "<hierarchy>"
            '<node text="场次" bounds="[40,500][200,540]"/>'
            '<node resource-id="cn.damai:id/ll_perform_item" bounds="[40,560][500,660]" enabled="true" clickable="true"/>'
            '<node text="票档" bounds="[40,720][200,760]"/>'
            '<node resource-id="cn.damai:id/ll_perform_item" bounds="[40,780][340,880]" enabled="true" clickable="true"/>'
            '<node resource-id="cn.damai:id/ll_perform_item" bounds="[360,780][660,880]" enabled="true" clickable="true"/>'
            '<node resource-id="cn.damai:id/ll_perform_item" bounds="[40,900][340,1000]" enabled="true" clickable="true"/>'
            "</hierarchy>"
        )
        selectors = Selectors(
            "damai",
            Path("damai.yaml"),
            {
                "session_option": Selector(name="session_option", resource_id="cn.damai:id/ll_perform_item"),
                "price_option": Selector(name="price_option", resource_id="cn.damai:id/ll_perform_item"),
            },
        )
        driver = Driver(_FakeDevice(xml), selectors, logging.getLogger("test.driver"), enable_ocr_fallback=False)
        sessions = driver.list_option_boxes("session")
        prices = driver.list_option_boxes("price")
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0].index, 1)
        self.assertEqual([(p.index, p.cx, p.cy) for p in prices], [(1, 190, 830), (2, 510, 830), (3, 190, 950)])

        res = driver.click_option_box(prices[1], label="price_index:2")
        self.assertIsInstance(res, StepResult)
        self.assertTrue(res.ok)
        self.assertEqual(driver.device.raw.clicks[-1], (510, 830))

    def test_config_and_store_support_session_and_price_indices(self) -> None:
        form = {
            "platform": "damai",
            "show_name": "测试演出",
            "keyword": "测试",
            "sale_time": "2026-12-30 12:00:00",
            "sessions": "",
            "prices": "",
            "session_indices": "1",
            "price_indices": "4, 5",
            "quantity": 1,
            "viewers": "张三",
        }
        payload = form_to_config_dict(form)
        with tempfile.TemporaryDirectory() as tmp:
            store = ShowStore(Path(tmp))
            entry = store.save_show(payload)
            cfg = load_config(entry.path)
            self.assertEqual(cfg.target.session_indices, [1])
            self.assertEqual(cfg.target.price_indices, [4, 5])
            self.assertEqual(cfg.target.sessions, ["第1场"])
            self.assertEqual(cfg.target.prices, ["第4档", "第5档"])


if __name__ == "__main__":
    unittest.main()
