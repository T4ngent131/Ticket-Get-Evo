"""手机当前页智能提取与常用观演人库单元测试。"""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from core.page_extractor import extract_keyword, parse_page_texts
from core.show_store import add_saved_viewers, load_saved_viewers


class PageExtractorTest(unittest.TestCase):
    def test_extract_keyword_strips_city_prefix(self) -> None:
        self.assertEqual(extract_keyword("【广州】2026示例歌手巡回演唱会-广州站"), "2026示例歌手")
        self.assertEqual(extract_keyword("周杰伦嘉年华世界巡回演唱会"), "周杰伦嘉年华世界")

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


if __name__ == "__main__":
    unittest.main()
