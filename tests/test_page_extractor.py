"""手机当前页智能提取与常用观演人库单元测试。"""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from core.ocr import OcrBox
from core.page_extractor import extract_keyword, fuse_xml_and_ocr_boxes, parse_page_boxes, parse_page_texts
from core.show_store import add_saved_viewers, load_saved_viewers


class PageExtractorTest(unittest.TestCase):
    def test_extract_keyword_strips_city_prefix(self) -> None:
        self.assertEqual(extract_keyword("【广州】2026示例歌手巡回演唱会-广州站"), "2026示例歌手")
        self.assertEqual(extract_keyword("周杰伦嘉年华世界巡回演唱会"), "周杰伦嘉年华世界")
        self.assertEqual(extract_keyword("演唱会广州·梁咏琪 LOVE GiGi爱自己 巡回演唱会-广州站"), "梁咏琪")
        self.assertEqual(extract_keyword("广州·2026 陈小春 BIGMAN人一個 巡回演唱会 - 广州站"), "陈小春")

    def test_parse_damai_detail_and_ticket_texts(self) -> None:
        texts = [
            "10:32",
            "信号满格",
            "【上海】林俊杰JJ20世界巡回演唱会",
            "12月20日 13:18 开抢",
            "2026-12-28 周六 19:30",
            "2026-12-29 周日 19:30",
            "看台380元",
            "看台680元",
            "内场1280元",
            "立即购票",
        ]
        page = parse_page_texts(texts, package_name="cn.damai", now=datetime(2026, 12, 2, 10, 0, 0))
        self.assertEqual(page.platform, "damai")
        self.assertEqual(page.show_name, "【上海】林俊杰JJ20世界巡回演唱会")
        self.assertTrue(page.keyword.startswith("林俊杰"))
        self.assertEqual(page.sale_time, "2026-12-20 13:18:00")
        self.assertEqual(page.sessions, ["2026-12-28 周六 19:30", "2026-12-29 周日 19:30"])
        self.assertEqual(page.prices, ["看台380元", "看台680元", "内场1280元"])

    def test_parse_viewer_page_extracts_names(self) -> None:
        texts = ["选择观演人", "张三", "李四", "提交订单"]
        page = parse_page_texts(texts, package_name="cn.damai")
        self.assertEqual(page.viewers, ["张三", "李四"])

    def test_saved_viewers_library_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            shows_dir = Path(tmp) / "shows"
            shows_dir.mkdir()
            self.assertEqual(load_saved_viewers(shows_dir), [])
            merged = add_saved_viewers(["张三", "李四", "张三"], shows_dir)
            self.assertEqual(merged, ["张三", "李四"])
            self.assertEqual(load_saved_viewers(shows_dir), ["张三", "李四"])

    def test_filters_system_notifications_and_fuses_split_ocr_boxes(self) -> None:
        xml_boxes = [
            OcrBox("日历通知：【北京】误导通知", 0, 10, 500, 50, source="xml"),
            OcrBox("vivo 官网通知：发现新版本", 0, 60, 500, 100, source="xml"),
            OcrBox("大麦", 20, 120, 100, 150, source="xml"),
        ]
        ocr_boxes = [
            OcrBox("【北京】单依纯「纯妹妹2.0」2026演唱会-北京站", 24, 220, 960, 290, source="rapidocr"),
            OcrBox("明天", 24, 340, 90, 376, source="rapidocr"),
            OcrBox("13:18", 96, 340, 175, 376, source="rapidocr"),
            OcrBox("开抢", 182, 340, 240, 376, source="rapidocr"),
            OcrBox("¥", 24, 520, 44, 556, source="rapidocr"),
            OcrBox("680", 48, 520, 110, 556, source="rapidocr"),
        ]
        fused = fuse_xml_and_ocr_boxes(xml_boxes, ocr_boxes)
        page = parse_page_boxes(fused, package_name="com.tencent.mm", screen_height=2400, now=datetime(2026, 12, 2, 10, 0, 0))
        self.assertEqual(page.platform, "damai")
        self.assertEqual(page.show_name, "【北京】单依纯「纯妹妹2.0」2026演唱会-北京站")
        self.assertEqual(page.keyword, "单依纯")
        self.assertEqual(page.sale_time, "2026-12-03 13:18:00")
        self.assertIn("¥680", page.prices)

    def test_detail_page_strips_duration_filters_range_bounds_and_cleans_viewer_noise(self) -> None:
        texts = [
            "【杭州】某歌手2026演唱会",
            "2026.12.05周六19:00 | 约120分钟",
            "￥399-1699",
            "399",
            "1699",
            "全部视频",
            "帮助",
            "广州站",
            "预约",
            "特惠购票",
            "123人想看",
        ]
        page = parse_page_texts(texts, package_name="cn.damai")
        self.assertEqual(page.sessions, ["2026.12.05周六19:00"])
        self.assertEqual(page.prices, [])
        self.assertEqual(page.viewers, [])

        sku_page = parse_page_texts(["488元", "688元缺货登记", "888元缺货登记", "1088元"], package_name="cn.damai")
        self.assertEqual(sku_page.prices, ["488元", "688元", "888元", "1088元"])

        # 详情页 XML 拆开的区间（¥ 488 1288）及同场次空格差异去重
        detail_dup = parse_page_texts(
            ["2026.12.19周六19:00", "2026.12.19 周六 19:00", "¥488 1288", "488", "1288"],
            package_name="cn.damai",
        )
        self.assertEqual(detail_dup.sessions, ["2026.12.19周六19:00"])
        self.assertEqual(detail_dup.prices, [])

        with tempfile.TemporaryDirectory() as tmp:
            shows_dir = Path(tmp) / "shows"
            shows_dir.mkdir()
            merged = add_saved_viewers(["谭聪宜", "帮助", "全部视频", "广州站", "预约"], shows_dir)
            self.assertEqual(merged, ["谭聪宜"])


if __name__ == "__main__":
    unittest.main()
