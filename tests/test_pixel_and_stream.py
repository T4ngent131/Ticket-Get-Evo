"""像素特征探测、scrcpy 帧流查找与 DirectML OCR 预热测试。"""

from __future__ import annotations

import unittest

import numpy as np

from core.ocr import warmup_ocr
from core.pixel_probe import frame_diff_ratio, is_sku_card_available, is_warm_action_button, match_template_roi
from core.screen_stream import find_scrcpy_server


class PixelProbeTest(unittest.TestCase):
    def test_warm_orange_button_detected(self) -> None:
        arr = np.zeros((200, 200, 3), dtype=np.uint8)
        arr[80:130, 80:130] = [255, 80, 20]  # 大麦典型橙红按钮
        self.assertTrue(is_warm_action_button(arr, 100, 100))

    def test_gray_disabled_button_returns_false(self) -> None:
        arr = np.zeros((200, 200, 3), dtype=np.uint8)
        arr[80:130, 80:130] = [190, 190, 190]  # 置灰按钮
        self.assertFalse(is_warm_action_button(arr, 100, 100))

    def test_frame_diff_ratio(self) -> None:
        a = np.zeros((100, 100, 3), dtype=np.uint8)
        b = a.copy()
        self.assertEqual(frame_diff_ratio(a, b), 0.0)
        b[20:80, 20:80] = 255
        self.assertGreater(frame_diff_ratio(a, b), 0.3)

    def test_sku_card_available_states(self) -> None:
        # 亮橙选中 -> True
        warm = np.full((100, 100, 3), 245, dtype=np.uint8)
        warm[30:50, 30:70] = [255, 90, 30]
        self.assertTrue(is_sku_card_available(warm, (10, 10, 90, 90)))
        # 黑字可选 -> True
        dark = np.full((100, 100, 3), 245, dtype=np.uint8)
        dark[40:55, 35:65] = [30, 30, 30]
        self.assertTrue(is_sku_card_available(dark, (10, 10, 90, 90)))
        # 通体浅灰置灰 -> False
        gray = np.full((100, 100, 3), 210, dtype=np.uint8)
        self.assertFalse(is_sku_card_available(gray, (10, 10, 90, 90)))

    def test_match_template_roi_finds_and_scales(self) -> None:
        rng = np.random.default_rng(42)
        frame = rng.integers(0, 80, size=(200, 100, 3), dtype=np.uint8)
        tmpl = np.zeros((20, 30, 3), dtype=np.uint8)
        tmpl[:, :, 0] = 240
        tmpl[5:15, 10:20, 1] = 220
        frame[120:140, 40:70] = tmpl  # center (55, 130)

        hit = match_template_roi(frame, tmpl, roi=(0.2, 0.5, 0.9, 0.9), threshold=0.9, screen_size=(1080, 2340))
        self.assertIsNotNone(hit)
        cx, cy, score = hit
        self.assertGreater(score, 0.95)
        self.assertAlmostEqual(cx, round(55 * 1080 / 100), delta=2)
        self.assertAlmostEqual(cy, round(130 * 2340 / 200), delta=2)
        # Wrong ROI should miss
        self.assertIsNone(match_template_roi(frame, tmpl, roi=(0.0, 0.0, 0.5, 0.4), threshold=0.9))


class ScreenStreamAndOcrTest(unittest.TestCase):
    def test_bundled_scrcpy_server_exists(self) -> None:
        srv = find_scrcpy_server()
        self.assertIsNotNone(srv)
        self.assertTrue(srv.is_file())

    def test_warmup_ocr_returns_provider(self) -> None:
        provider = warmup_ocr()
        self.assertIn(provider, ("dml", "cpu", "none"))


if __name__ == "__main__":
    unittest.main()
