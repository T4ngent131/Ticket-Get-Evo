"""双引擎 OCR 与同行框合并单元测试。"""

from __future__ import annotations

import unittest
from pathlib import Path

from core.ocr import OcrBox, find_text_center, merge_same_line_boxes, recognize_image


class OcrTest(unittest.TestCase):
    def test_merge_same_line_boxes_joins_split_price_and_time_keeps_side_by_side_separate(self) -> None:
        boxes = [
            OcrBox("¥", x1=40, y1=200, x2=60, y2=232),
            OcrBox("680", x1=64, y1=200, x2=110, y2=232),
            OcrBox("12月15日", x1=40, y1=120, x2=140, y2=150),
            OcrBox("13:18", x1=150, y1=120, x2=215, y2=150),
            OcrBox("开抢", x1=224, y1=120, x2=275, y2=150),
            OcrBox("看台380", x1=40, y1=320, x2=160, y2=356),
            OcrBox("看台580", x1=260, y1=320, x2=380, y2=356),
        ]
        merged = merge_same_line_boxes(boxes)
        texts = [b.text for b in merged]
        self.assertIn("12月15日13:18开抢", texts)
        self.assertIn("¥680", texts)
        self.assertIn("看台380", texts)
        self.assertIn("看台580", texts)

    def test_rapidocr_reads_rendered_chinese_ticket_image(self) -> None:
        from PIL import Image, ImageDraw, ImageFont

        font_path = Path(r"C:\Windows\Fonts\msyh.ttc")
        if not font_path.is_file():
            self.skipTest("缺少微软雅黑字体用于渲染测试图")

        img = Image.new("RGB", (680, 260), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        font_lg = ImageFont.truetype(str(font_path), 28)
        font_sm = ImageFont.truetype(str(font_path), 22)
        draw.text((28, 30), "【北京】单依纯2026演唱会", fill=(15, 15, 15), font=font_lg)
        draw.text((28, 95), "12月15日 13:18 开抢", fill=(200, 40, 40), font=font_sm)
        draw.text((28, 165), "立即购票", fill=(15, 15, 15), font=font_lg)

        res = recognize_image(img, crop_top_ratio=0.0)
        self.assertEqual(res.engine, "rapidocr")
        joined = " ".join(b.text for b in res.boxes)
        self.assertIn("单依纯", joined)
        self.assertIn("13:18", joined)

        hit = find_text_center(img, ["立即购票"], exact=True)
        self.assertIsNotNone(hit)
        cx, cy, _matched = hit
        self.assertGreater(cx, 20)
        self.assertGreater(cy, 150)

    def test_norm_text_matches_dot_and_dash_dates_with_presale_tag(self) -> None:
        from core.ocr import _norm_text

        self.assertEqual(_norm_text("2026.12.19周六19:00"), _norm_text("2026-12-19 周六 19:00"))

    def test_find_text_center_matches_numeric_price_with_yuan_without_stock_out(self) -> None:
        from PIL import Image, ImageDraw, ImageFont

        font_path = Path(r"C:\Windows\Fonts\msyh.ttc")
        if not font_path.is_file():
            self.skipTest("缺少微软雅黑字体用于渲染测试图")

        img = Image.new("RGB", (500, 180), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        font = ImageFont.truetype(str(font_path), 26)
        draw.text((24, 30), "488元 缺货登记", fill=(120, 120, 120), font=font)
        draw.text((24, 100), "1088元", fill=(20, 20, 20), font=font)

        self.assertIsNone(find_text_center(img, ["488"], exact=True))
        hit = find_text_center(img, ["1088"], exact=True)
        self.assertIsNotNone(hit)
        self.assertGreater(hit[1], 80)


if __name__ == "__main__":
    unittest.main()
