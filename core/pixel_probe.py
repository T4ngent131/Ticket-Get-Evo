"""毫秒级像素特征探测：配合 scrcpy 实时帧流在 1–3ms 内判断按钮可点状态与页面跳转。"""

from __future__ import annotations

import re
from typing import Any

_BOUNDS_RE = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")


def parse_bounds_tuple(bounds: str) -> tuple[int, int, int, int] | None:
    """解析 Android XML bounds 字符串 `[x1,y1][x2,y2]` 为四元组。"""
    m = _BOUNDS_RE.search(bounds or "")
    if not m:
        return None
    x1, y1, x2, y2 = (int(g) for g in m.groups())
    if x2 <= x1 or y2 <= y1:
        return None
    return x1, y1, x2, y2


def _as_rgb_array(frame: Any):
    if frame is None:
        return None
    try:
        import numpy as np

        if isinstance(frame, np.ndarray):
            return frame
        return np.asarray(frame.convert("RGB"), dtype=np.uint8)
    except Exception:
        return None


def _scale_point(
    cx: int,
    cy: int,
    frame_w: int,
    frame_h: int,
    screen_size: tuple[int, int] | None,
) -> tuple[int, int]:
    if not screen_size or screen_size[0] <= 0 or screen_size[1] <= 0:
        return cx, cy
    sw, sh = screen_size
    if sw == frame_w and sh == frame_h:
        return cx, cy
    return int(round(cx * frame_w / sw)), int(round(cy * frame_h / sh))


def is_warm_action_button(
    frame: Any,
    cx: int,
    cy: int,
    *,
    screen_size: tuple[int, int] | None = None,
    radius: int = 18,
) -> bool | None:
    """检测坐标 `(cx, cy)` 附近是否为大麦/常见票务的高饱和橙红可点按钮。

    返回:
        True: 明显橙红高亮（可点）；
        False: 灰化/非高亮（未开售/置灰/非该按钮）；
        None: 帧不可用或坐标越界。
    """
    arr = _as_rgb_array(frame)
    if arr is None or arr.ndim != 3 or arr.shape[2] < 3:
        return None
    h, w = arr.shape[:2]
    px, py = _scale_point(cx, cy, w, h, screen_size)
    if px < 0 or py < 0 or px >= w or py >= h:
        return None

    x1 = max(0, px - radius)
    x2 = min(w, px + radius + 1)
    y1 = max(0, py - radius)
    y2 = min(h, py + radius + 1)
    patch = arr[y1:y2, x1:x2, :3].astype("int16")
    if patch.size == 0:
        return None

    r = patch[:, :, 0]
    g = patch[:, :, 1]
    b = patch[:, :, 2]
    warm_mask = (r >= 175) & ((r - b) >= 55) & (r > g)
    warm_ratio = float(warm_mask.mean())
    if warm_ratio >= 0.35:
        return True
    gray_mask = (patch.max(axis=2) - patch.min(axis=2)) <= 28
    if float(gray_mask.mean()) >= 0.65:
        return False
    return False


def frame_diff_ratio(frame_a: Any, frame_b: Any, *, band: tuple[float, float] = (0.15, 0.85)) -> float:
    """计算两帧画面在中部区域的像素变化比例（0.0~1.0），用于毫秒级检测页面是否已跳转。"""
    a = _as_rgb_array(frame_a)
    b = _as_rgb_array(frame_b)
    if a is None or b is None or a.shape != b.shape or a.ndim != 3:
        return 0.0
    h = a.shape[0]
    y1 = max(0, int(h * band[0]))
    y2 = min(h, int(h * band[1]))
    if y2 <= y1:
        return 0.0
    diff = abs(a[y1:y2:4, ::4, :3].astype("int16") - b[y1:y2:4, ::4, :3].astype("int16")).max(axis=2)
    return float((diff > 24).mean())


def is_sku_card_available(
    frame: Any,
    bounds: tuple[int, int, int, int] | None,
    *,
    screen_size: tuple[int, int] | None = None,
    inset: int = 4,
) -> bool | None:
    """基于像素特征判断场次/票档卡片是否可选（亮橙选中或黑字可选 -> True；通体浅灰置灰 -> False）。"""
    if bounds is None:
        return None
    arr = _as_rgb_array(frame)
    if arr is None or arr.ndim != 3 or arr.shape[2] < 3:
        return None
    h, w = arr.shape[:2]
    bx1, by1, bx2, by2 = bounds
    x1, y1 = _scale_point(bx1, by1, w, h, screen_size)
    x2, y2 = _scale_point(bx2, by2, w, h, screen_size)
    x1 = max(0, x1 + inset)
    y1 = max(0, y1 + inset)
    x2 = min(w, x2 - inset)
    y2 = min(h, y2 - inset)
    if x2 <= x1 or y2 <= y1:
        return None

    patch = arr[y1:y2, x1:x2, :3].astype("int16")
    if patch.size == 0:
        return None
    r = patch[:, :, 0]
    g = patch[:, :, 1]
    b = patch[:, :, 2]
    warm_ratio = float(((r >= 175) & ((r - b) >= 55) & (r > g)).mean())
    if warm_ratio >= 0.012:
        return True
    dark_ratio = float(((r < 110) & (g < 110) & (b < 110)).mean())
    if dark_ratio >= 0.005:
        return True
    return False


def match_template_roi(
    frame: Any,
    template: Any,
    *,
    roi: tuple[float, float, float, float] | None = None,
    threshold: float = 0.82,
    screen_size: tuple[int, int] | None = None,
) -> tuple[int, int, float] | None:
    """在指定归一化 ROI 区域内做模板匹配，命中返回 `(cx, cy, score)`，否则 None。"""
    arr = _as_rgb_array(frame)
    tmpl = _as_rgb_array(template)
    if arr is None or tmpl is None or arr.ndim != 3 or tmpl.ndim != 3:
        return None
    fh, fw = arr.shape[:2]
    th, tw = tmpl.shape[:2]
    if th <= 0 or tw <= 0:
        return None
    x1, y1, x2, y2 = 0, 0, fw, fh
    if roi is not None:
        rx1, ry1, rx2, ry2 = roi
        x1 = max(0, min(fw, int(round(fw * rx1))))
        y1 = max(0, min(fh, int(round(fh * ry1))))
        x2 = max(0, min(fw, int(round(fw * rx2))))
        y2 = max(0, min(fh, int(round(fh * ry2))))
    if (x2 - x1) < tw or (y2 - y1) < th:
        return None
    try:
        import cv2
    except ImportError:
        return None

    region = arr[y1:y2, x1:x2, :3]
    res = cv2.matchTemplate(region, tmpl[:, :, :3], cv2.TM_CCOEFF_NORMED)
    _min_val, max_val, _min_loc, max_loc = cv2.minMaxLoc(res)
    if float(max_val) < float(threshold):
        return None
    cx = x1 + int(max_loc[0]) + tw // 2
    cy = y1 + int(max_loc[1]) + th // 2
    if screen_size and screen_size[0] > 0 and screen_size[1] > 0 and (screen_size[0] != fw or screen_size[1] != fh):
        cx = int(round(cx * screen_size[0] / fw))
        cy = int(round(cy * screen_size[1] / fh))
    return cx, cy, float(max_val)


__all__ = [
    "frame_diff_ratio",
    "is_sku_card_available",
    "is_warm_action_button",
    "match_template_roi",
    "parse_bounds_tuple",
]
