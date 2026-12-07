"""联网搜演出/读链接辅助模块单测。"""

from __future__ import annotations

import html
import json
import unittest
from unittest.mock import patch

from core.web_lookup import (
    build_damai_search_url,
    extract_damai_item_id,
    is_clipboard_damai_hint,
    parse_damai_detail_html,
    resolve_damai_item_id,
)


class WebLookupTest(unittest.TestCase):
    def test_extract_damai_item_id_variants(self) -> None:
        self.assertEqual(extract_damai_item_id("https://detail.damai.cn/item.htm?id=854321987654"), "854321987654")
        self.assertEqual(
            extract_damai_item_id("大麦分享【广州站】https://m.damai.cn/damai/detail/item.html?itemId=778899001122&foo=1"),
            "778899001122",
        )
        self.assertEqual(extract_damai_item_id("https://m.damai.cn/shows/665544332211.html"), "665544332211")
        self.assertEqual(extract_damai_item_id("  854321987654  "), "854321987654")
        self.assertIsNone(extract_damai_item_id("陈小春 广州"))

    def test_build_search_url_encodes_keyword(self) -> None:
        url = build_damai_search_url("汪峰 广州")
        self.assertTrue(url.startswith("https://search.damai.cn/search.htm?keyword="))

    def test_parse_damai_detail_html_extracts_data_default(self) -> None:
        payload = {
            "itemName": "【广州】2026 陈小春 巡回演唱会-广州站",
            "sellStartTime": 1796198400000,
            "performBases": [
                {
                    "name": "2026-12-19 周六 19:00",
                    "performs": [{"skuName": "488元"}, {"skuName": "1088元"}],
                }
            ],
        }
        escaped = html.escape(json.dumps(payload, ensure_ascii=False), quote=True)
        raw_html = f'<html><head><title>x</title></head><body><input id="dataDefault" value="{escaped}"/></body></html>'
        info = parse_damai_detail_html(raw_html, item_id="12345678")
        self.assertFalse(info.blocked)
        self.assertEqual(info.show_name, "【广州】2026 陈小春 巡回演唱会-广州站")
        self.assertEqual(info.keyword, "陈小春")
        self.assertEqual(info.sessions, ["2026-12-19 周六 19:00"])
        self.assertEqual(info.prices, ["488元", "1088元"])
        self.assertRegex(info.sale_time, r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")

    def test_parse_damai_detail_html_detects_punish_block(self) -> None:
        raw_html = '<script>var url = "//detail.damai.cn/_____tmd_____/punish?x5secdata=123";</script>'
        info = parse_damai_detail_html(raw_html, item_id="12345678")
        self.assertTrue(info.blocked)

    def test_clipboard_damai_hint_and_short_url_redirect(self) -> None:
        self.assertTrue(is_clipboard_damai_hint("我在大麦发现了一个演出 https://t.damai.cn/abc123"))
        self.assertFalse(is_clipboard_damai_hint("1234567890"))

        class _FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def geturl(self):
                return "https://m.damai.cn/damai/detail/item.html?itemId=9988776655"

            def read(self, *_args):
                return b""

        with patch("urllib.request.urlopen", return_value=_FakeResp()):
            self.assertEqual(resolve_damai_item_id("快来看 https://t.damai.cn/abc123"), "9988776655")


if __name__ == "__main__":
    unittest.main()
