"""驱动层：把 selectors 里的逻辑名翻译成真机上的原子操作（点按/判断/取文本）。

定位策略固定为：resource_id（非空时）→ text 精确 → xpath。
本文件与 core/device.py 是仅有的两个允许接触 uiautomator2 的地方。
"""

from __future__ import annotations

import time
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator

from core.device import Device
from core.errors import ConfigError
from core.selectors import Selectors

CLICK_TIMEOUT_MS = 500
POLL_MS = 30
PAYMENT_PACKAGES = frozenset({"com.eg.android.AlipayGphone", "com.tencent.mm", "com.unionpay"})
PAYMENT_ACTIVITY_KEYWORDS = ("mspcontainer", "cashier", "alipay", "wxpay", "payactivity", "payment")
SLIDER_ACTIVITY_KEYWORDS = (
    "wireless.security.open.middletier.fc",
    "middletier.fc.ui.containeractivity",
    "captcha",
    "baxia",
    "sec.verify",
    "verifyactivity",
    "nocaptcha",
    "slider",
)


@dataclass
class StepResult:
    """单个原子操作的执行结果。"""

    ok: bool
    elapsed_ms: int
    detail: str = ""


@dataclass(frozen=True)
class UiNode:
    """控件树里的单个节点摘要。"""

    text: str
    content_desc: str
    resource_id: str
    enabled: bool
    clickable: bool
    checked: str
    bounds: str


@dataclass(frozen=True)
class OptionBox:
    """选票页场次/票档容器的结构化框（1-based 序号）。"""

    index: int
    x1: int
    y1: int
    x2: int
    y2: int
    enabled: bool = True
    clickable: bool = True
    text: str = ""

    @property
    def cx(self) -> int:
        return (self.x1 + self.x2) // 2

    @property
    def cy(self) -> int:
        return (self.y1 + self.y2) // 2

    @property
    def bounds_tuple(self) -> tuple[int, int, int, int]:
        return self.x1, self.y1, self.x2, self.y2


@dataclass(frozen=True)
class PageSnapshot:
    """单帧控件树快照，用于在同一轮检测中避免重复 RPC。"""

    nodes: tuple[UiNode, ...]
    texts: frozenset[str]
    enabled_texts: frozenset[str]
    resource_ids: frozenset[str]
    captured_at: float
    packages: frozenset[str] = frozenset()


def _parse_hierarchy(xml: str, captured_at: float) -> PageSnapshot | None:
    """把 dump_hierarchy() XML 解析成 PageSnapshot；空树或非法 XML 返回 None。"""
    if not xml:
        return None
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return None
    nodes: list[UiNode] = []
    texts: set[str] = set()
    enabled_texts: set[str] = set()
    resource_ids: set[str] = set()
    packages: set[str] = set()
    for elem in root.iter("node"):
        text = (elem.get("text") or "").strip()
        desc = (elem.get("content-desc") or "").strip()
        rid = (elem.get("resource-id") or "").strip()
        pkg = (elem.get("package") or "").strip()
        enabled = (elem.get("enabled") or "").lower() != "false"
        clickable = (elem.get("clickable") or "").lower() == "true"
        checked = (elem.get("checked") or "").lower()
        bounds = elem.get("bounds") or ""
        nodes.append(UiNode(text, desc, rid, enabled, clickable, checked, bounds))
        if text:
            texts.add(text)
            if enabled:
                enabled_texts.add(text)
        if desc:
            texts.add(desc)
            if enabled:
                enabled_texts.add(desc)
        if rid:
            resource_ids.add(rid)
        if pkg:
            packages.add(pkg)
    if not nodes:
        return None
    return PageSnapshot(
        nodes=tuple(nodes),
        texts=frozenset(texts),
        enabled_texts=frozenset(enabled_texts),
        resource_ids=frozenset(resource_ids),
        captured_at=captured_at,
        packages=frozenset(packages),
    )


class Driver:
    """按逻辑名操作当前真机页面。"""

    QUICK_WAIT_MS = 120

    def __init__(
        self,
        device: Device,
        selectors: Selectors,
        logger,
        *,
        enable_ocr_fallback: bool = True,
        ocr_finder: Callable[..., tuple[int, int, str] | None] | None = None,
    ) -> None:
        self.device = device
        self.selectors = selectors
        self.logger = logger
        self._sleep: Callable[[float], None] = time.sleep
        self._monotonic: Callable[[], float] = time.monotonic
        self._frame_depth = 0
        self._frame_snapshot: PageSnapshot | None = None
        self._frame_tried = False
        self._frame_allow_rpc_fallback = True
        self.last_frame_empty = False
        self.last_dump_ms: int = 0
        self._last_snapshot: PageSnapshot | None = None
        self._frame_app_current: dict[str, Any] | None = None
        self._frame_app_current_tried = False
        self._enable_ocr_fallback = enable_ocr_fallback
        self._ocr_finder = ocr_finder
        self._ocr_cache: tuple[float, list] | None = None
        self.last_ocr_point: tuple[int, int] | None = None

    # ------------------------------------------------------------ 单帧快照
    @contextmanager
    def frame(self, *, reuse_fresh_s: float = 0.0, allow_rpc_fallback: bool = True) -> Iterator[None]:
        """在同一轮检测内缓存一次 dump_hierarchy()，把 20+ 次 RPC 压成 1 次。"""
        self._frame_depth += 1
        if self._frame_depth == 1:
            self._frame_app_current = None
            self._frame_app_current_tried = False
            self._frame_allow_rpc_fallback = allow_rpc_fallback
            self.last_frame_empty = False
            if (
                reuse_fresh_s > 0
                and self._last_snapshot is not None
                and (self._monotonic() - self._last_snapshot.captured_at) <= reuse_fresh_s
            ):
                self._frame_snapshot = self._last_snapshot
                self._frame_tried = True
            else:
                self._frame_snapshot = None
                self._frame_tried = False
        try:
            yield
        finally:
            self._frame_depth = max(0, self._frame_depth - 1)
            if self._frame_depth == 0:
                self._frame_snapshot = None
                self._frame_tried = False
                self._frame_allow_rpc_fallback = True
                self._frame_app_current = None
                self._frame_app_current_tried = False

    def invalidate_frame(self) -> None:
        """页面发生操作后立即失效快照，避免读到脏状态。"""
        self._frame_snapshot = None
        self._frame_tried = False
        self._last_snapshot = None
        self._frame_app_current = None
        self._frame_app_current_tried = False

    def _dump_hierarchy_fast(self) -> str | None:
        t0 = time.perf_counter()
        try:
            try:
                return self.d.dump_hierarchy(compressed=True, root_in_active=True, max_depth=30)
            except TypeError:
                try:
                    return self.d.dump_hierarchy(compressed=True)
                except TypeError:
                    try:
                        return self.d.dump_hierarchy()
                    except Exception:
                        return None
                except Exception:
                    return None
            except Exception:
                return None
        finally:
            self.last_dump_ms = int((time.perf_counter() - t0) * 1000)

    def _suppress_rpc_fallback(self) -> bool:
        """在严格快照帧内（allow_rpc_fallback=False）若本次抓树为空，禁止退化成逐条远程 RPC。"""
        return self._frame_depth > 0 and self._frame_tried and not self._frame_allow_rpc_fallback

    def _get_frame_snapshot(self) -> PageSnapshot | None:
        if self._frame_depth <= 0:
            return None
        if not self._frame_tried:
            self._frame_tried = True
            xml = self._dump_hierarchy_fast()
            if xml:
                self._frame_snapshot = _parse_hierarchy(xml, self._monotonic())
                if self._frame_snapshot is not None:
                    self._last_snapshot = self._frame_snapshot
            self.last_frame_empty = self._frame_snapshot is None
        return self._frame_snapshot

    # ------------------------------------------------------------ 底层工具
    @property
    def d(self):
        return self.device.raw

    def _exists(self, obj: Any) -> bool:
        """uiautomator2 不同版本 exists 有属性/方法两种形态，这里统一。"""
        try:
            value = getattr(obj, "exists", False)
            if callable(value):
                return bool(value())
            return bool(value)
        except Exception:
            return False

    def _attempts(self, name: str) -> list[dict[str, str]]:
        selector = self.selectors.get(name)
        attempts: list[dict[str, str]] = []
        if selector.resource_id:
            attempts.append({"resourceId": selector.resource_id})
        for text in selector.texts:
            attempts.append({"text": text})
        if selector.xpath:
            attempts.append({"xpath": selector.xpath})
        return attempts

    def _find(self, attempts: list[dict[str, str]], timeout_ms: int) -> tuple[Any | None, str]:
        """在给定策略列表里按顺序轮询，返回 (控件, 命中的策略描述)。"""
        deadline = self._monotonic() + max(0, timeout_ms) / 1000.0
        while True:
            for kwargs in attempts:
                try:
                    obj = self.d(**kwargs)
                    if self._exists(obj):
                        return obj, str(kwargs)
                except Exception:
                    continue
            if self._monotonic() >= deadline:
                return None, ""
            self._sleep(POLL_MS / 1000.0)

    def _click_obj(self, obj: Any) -> bool:
        try:
            obj.click()
            return True
        except Exception:
            return False

    def _ocr_click_candidates(
        self,
        texts: list[str],
        *,
        exact: bool,
        region_bottom_ratio: float | None = None,
        reuse_cache: bool = False,
    ) -> tuple[bool, str]:
        """XML 找不到控件时的 OCR 坐标点击兜底（正常命中 XML 时零开销）。"""
        if not self._enable_ocr_fallback or not texts:
            return False, ""
        shot_fn = getattr(self.device, "screenshot_image", None)
        click_fn = getattr(self.device, "click_point", None)
        if not callable(shot_fn) or not callable(click_fn):
            return False, ""
        try:
            # 若同页刚刚跑过全屏 OCR（例如选场次紧接着选票档），先直接查缓存坐标，省掉 ~2 秒重复识别
            if reuse_cache and self._ocr_cache is not None:
                cached_at, cached_boxes = self._ocr_cache
                if (self._monotonic() - cached_at) <= 4.0 and cached_boxes:
                    from core.ocr import match_boxes_center

                    hit_cached = match_boxes_center(cached_boxes, texts, exact=exact)
                    if hit_cached is not None:
                        cx, cy, matched = hit_cached
                        if click_fn(cx, cy):
                            self.last_ocr_point = (cx, cy)
                            self.invalidate_frame()
                            if self.logger is not None:
                                self.logger.info("OCR 缓存命中「%s」并点击 (%d, %d)", matched, cx, cy)
                            return True, f"ocr_cache:{matched}"

            img = shot_fn()
            finder = self._ocr_finder
            if finder is None and region_bottom_ratio is None:
                from core.ocr import OcrBox, match_boxes_center, recognize_image

                # 选票区集中在屏幕 18%~78% 纵向区域，裁掉上下无关区可大幅提速 OCR
                w, h = img.size
                offset_y = int(h * 0.18)
                crop_img = img.crop((0, offset_y, w, int(h * 0.78)))
                res = recognize_image(crop_img, crop_top_ratio=0.0, min_confidence=0.45, max_side=680)
                mapped_boxes = [
                    OcrBox(b.text, b.x1, b.y1 + offset_y, b.x2, b.y2 + offset_y, b.confidence, b.source)
                    for b in res.boxes
                ]
                if mapped_boxes:
                    self._ocr_cache = (self._monotonic(), mapped_boxes)
                hit = match_boxes_center(mapped_boxes, texts, exact=exact)
            else:
                if finder is None:
                    from core.ocr import find_text_center

                    finder = find_text_center
                try:
                    hit = finder(img, texts, exact=exact, region_bottom_ratio=region_bottom_ratio)
                except TypeError:
                    hit = finder(img, texts, exact=exact)
            if not hit:
                return False, ""
            cx, cy, matched = hit
            if click_fn(cx, cy):
                self.last_ocr_point = (cx, cy)
                self.invalidate_frame()
                if self.logger is not None:
                    self.logger.info("OCR 兜底命中「%s」并点击 (%d, %d)", matched, cx, cy)
                return True, f"ocr:{matched}"
        except Exception:
            return False, ""
        return False, ""

    @staticmethod
    def _elapsed(start: float) -> int:
        return int((time.perf_counter() - start) * 1000)

    # ------------------------------------------------------------ 对外接口
    def click_point(self, x: int, y: int, label: str = "fast_point") -> StepResult:
        """直接按预缓存坐标点击一次（毫秒级直击，跳过控件树查找）。"""
        start = time.perf_counter()
        click_fn = getattr(self.device, "click_point", None)
        if not callable(click_fn):
            return StepResult(False, self._elapsed(start), "no_click_point")
        if click_fn(int(x), int(y)):
            self.invalidate_frame()
            return StepResult(True, self._elapsed(start), label)
        return StepResult(False, self._elapsed(start), "click_failed")

    def locate_by_name(self, name: str) -> tuple[int, int] | None:
        """预热阶段提前定位控件屏幕中心坐标 `(cx, cy)`，供开票瞬间毫秒级直击。"""
        selector = self.selectors.get(name)
        if selector.resource_id:
            try:
                obj = self.d(resourceId=selector.resource_id)
                if self._exists(obj):
                    info = getattr(obj, "info", {}) or {}
                    bounds = info.get("bounds") or {}
                    if isinstance(bounds, dict) and {"left", "top", "right", "bottom"} <= bounds.keys():
                        cx = (int(bounds["left"]) + int(bounds["right"])) // 2
                        cy = (int(bounds["top"]) + int(bounds["bottom"])) // 2
                        return cx, cy
            except Exception:
                pass
        if self._enable_ocr_fallback and selector.texts:
            shot_fn = getattr(self.device, "screenshot_image", None)
            if callable(shot_fn):
                try:
                    img = shot_fn()
                    finder = self._ocr_finder
                    if finder is None:
                        from core.ocr import find_text_center

                        finder = find_text_center
                    bottom_ratio = 0.22 if name == "buy_button" else None
                    try:
                        hit = finder(img, list(selector.texts), exact=True, region_bottom_ratio=bottom_ratio)
                    except TypeError:
                        hit = finder(img, list(selector.texts), exact=True)
                    if hit is not None:
                        return int(hit[0]), int(hit[1])
                except Exception:
                    pass
        return None

    def _find_snapshot_point(
        self,
        *,
        resource_id: str = "",
        texts: tuple[str, ...] | list[str] = (),
    ) -> tuple[int, int, str] | None:
        """在 frame() 上下文中直接从已解析的控件树快照提取可点坐标，省去远程 RPC。"""
        if self._frame_depth <= 0:
            return None
        snap = self._get_frame_snapshot()
        if snap is None:
            return None
        from core.pixel_probe import parse_bounds_tuple

        if resource_id:
            for node in snap.nodes:
                if node.resource_id == resource_id and node.enabled:
                    bt = parse_bounds_tuple(node.bounds)
                    if bt is not None:
                        return (bt[0] + bt[2]) // 2, (bt[1] + bt[3]) // 2, f"frame_rid:{resource_id}"
        for text in texts:
            if not text:
                continue
            for node in snap.nodes:
                if (node.text == text or node.content_desc == text) and node.enabled:
                    bt = parse_bounds_tuple(node.bounds)
                    if bt is not None:
                        return (bt[0] + bt[2]) // 2, (bt[1] + bt[3]) // 2, f"frame_text:{text}"
        return None

    def snapshot_point_by_name(self, name: str) -> tuple[int, int] | None:
        """在 frame() 上下文中从当前快照直接提取逻辑控件坐标（0 RPC）。"""
        if self._frame_depth <= 0 or name not in self.selectors:
            return None
        selector = self.selectors.get(name)
        hit = self._find_snapshot_point(resource_id=selector.resource_id, texts=selector.texts)
        if hit is None:
            return None
        return hit[0], hit[1]

    def click_by_name(self, name: str, timeout_ms: int = CLICK_TIMEOUT_MS) -> StepResult:
        """点击 selectors 里的一个逻辑控件。

        参数:
            name: 逻辑名（如 buy_button）。
            timeout_ms: 最长等待毫秒，默认 500ms。
        返回:
            StepResult；找不到控件时 ok=False、detail="not_found"。
        异常:
            ConfigError: selectors 里没有这个逻辑名。
        """
        start = time.perf_counter()
        attempts = self._attempts(name)
        if not attempts:
            return StepResult(False, self._elapsed(start), "empty_selector")
        click_fn = getattr(self.device, "click_point", None)
        if self._frame_depth > 0 and callable(click_fn):
            selector = self.selectors.get(name)
            hit = self._find_snapshot_point(resource_id=selector.resource_id, texts=selector.texts)
            if hit is not None and click_fn(hit[0], hit[1]):
                self.invalidate_frame()
                return StepResult(True, self._elapsed(start), hit[2])
        obj, matched = self._find(attempts, timeout_ms)
        if obj is None:
            selector = self.selectors.get(name)
            bottom_ratio = 0.22 if name in ("buy_button", "confirm_button", "submit_order_button") else None
            ok, ocr_detail = self._ocr_click_candidates(
                list(selector.texts), exact=False, region_bottom_ratio=bottom_ratio
            )
            if ok:
                return StepResult(True, self._elapsed(start), ocr_detail)
            return StepResult(False, self._elapsed(start), "not_found")
        if not self._click_obj(obj):
            return StepResult(False, self._elapsed(start), "click_failed")
        self.invalidate_frame()
        return StepResult(True, self._elapsed(start), matched)

    def click_text(self, text: str, timeout_ms: int = CLICK_TIMEOUT_MS) -> StepResult:
        """按精确文字点击动态元素（场次/票档/观演人）。

        只做精确匹配：没有精确命中就返回 not_found，绝不点模糊匹配项。
        """
        start = time.perf_counter()
        if not text:
            return StepResult(False, self._elapsed(start), "empty_text")
        click_fn = getattr(self.device, "click_point", None)
        if self._frame_depth > 0 and callable(click_fn):
            hit = self._find_snapshot_point(texts=(text,))
            if hit is not None and click_fn(hit[0], hit[1]):
                self.invalidate_frame()
                return StepResult(True, self._elapsed(start), hit[2])
        attempts = [{"text": text}, {"textMatches": _exact_regex(text)}]
        obj, matched = self._find(attempts, timeout_ms)
        if obj is None:
            ok, ocr_detail = self._ocr_click_candidates([text], exact=True, reuse_cache=True)
            if ok:
                return StepResult(True, self._elapsed(start), ocr_detail)
            return StepResult(False, self._elapsed(start), "not_found")
        if not self._click_obj(obj):
            return StepResult(False, self._elapsed(start), "click_failed")
        self.invalidate_frame()
        return StepResult(True, self._elapsed(start), matched)

    def exists_by_name(self, name: str) -> bool:
        """无等待判断逻辑控件是否存在。"""
        snap = self._get_frame_snapshot()
        if snap is None and self._suppress_rpc_fallback():
            return False
        if snap is not None:
            selector = self.selectors.get(name)
            if selector.resource_id and selector.resource_id in snap.resource_ids:
                return True
            if any(text in snap.texts for text in selector.texts):
                return True
            if not selector.xpath:
                return False
            try:
                return self._exists(self.d(xpath=selector.xpath))
            except Exception:
                return False
        for kwargs in self._attempts(name):
            try:
                if self._exists(self.d(**kwargs)):
                    return True
            except Exception:
                continue
        return False

    def exists_text(self, text: str, *, require_enabled: bool = False) -> bool:
        """无等待判断精确文字是否存在。"""
        if not text:
            return False
        snap = self._get_frame_snapshot()
        if snap is None and self._suppress_rpc_fallback():
            return False
        if snap is not None:
            pool = snap.enabled_texts if require_enabled else snap.texts
            return text in pool
        try:
            return self._exists(self.d(text=text))
        except Exception:
            return False

    def page_contains_any(self, keywords: list[str]) -> str | None:
        """当前页是否含任一关键词，命中返回该关键词，否则 None。"""
        snap = self._get_frame_snapshot()
        if snap is None and self._suppress_rpc_fallback():
            return None
        if snap is not None:
            for keyword in keywords:
                if keyword and keyword in snap.texts:
                    return keyword
            return None
        for keyword in keywords:
            if keyword and self.exists_text(keyword):
                return keyword
        return None

    def current_texts(self) -> list[str]:
        """当前页全部可见文本（委托 Device）。"""
        snap = self._get_frame_snapshot()
        if snap is not None:
            out: list[str] = []
            for node in snap.nodes:
                if node.text:
                    out.append(node.text)
                if node.content_desc:
                    out.append(node.content_desc)
            return out
        return self.device.current_texts()

    # ------------------------------------------------------------ 标记集合
    def marker_texts(self, name: str) -> list[str]:
        """取标记类控件（payment_page_markers 等）的文字列表，缺失时返回空列表。"""
        if name not in self.selectors:
            return []
        return self.selectors.texts(name)

    def _get_app_current(self) -> dict[str, Any]:
        if self._frame_depth > 0 and self._frame_app_current_tried:
            return self._frame_app_current or {}
        try:
            fn = getattr(self.d, "app_current", None)
            cur = (fn() or {}) if callable(fn) else {}
        except Exception:
            cur = {}
        if self._frame_depth > 0:
            self._frame_app_current_tried = True
            self._frame_app_current = cur
        return cur

    def has_marker(self, name: str, *, check_app_current: bool = False) -> bool:
        """当前页是否出现某个标记集合里的任一文字（付款页与安全盾 Activity 同步识别）。"""
        if self.page_contains_any(self.marker_texts(name)) is not None:
            return True
        if name in ("payment_page_markers", "slider_markers"):
            snap = self._get_frame_snapshot()
            if name == "payment_page_markers" and snap is not None and (snap.packages & PAYMENT_PACKAGES):
                return True
            if (
                check_app_current
                or (snap is None and not self._suppress_rpc_fallback())
                or (snap is not None and not (snap.packages - {"com.android.systemui"}))
            ):
                cur = self._get_app_current()
                pkg = str(cur.get("package") or "")
                act = str(cur.get("activity") or "").lower()
                if name == "payment_page_markers":
                    if pkg in PAYMENT_PACKAGES or any(kw in act for kw in PAYMENT_ACTIVITY_KEYWORDS):
                        return True
                elif any(kw in act for kw in SLIDER_ACTIVITY_KEYWORDS):
                    return True
        return False

    def detect_markers(self, names: list[str]) -> str | None:
        """按给定顺序检测多个标记集合，返回第一个命中的集合名。"""
        for name in names:
            if self.has_marker(name):
                return name
        return None

    def marker_hit(self, name: str) -> str | None:
        """返回命中的具体标记文字（日志用）。"""
        return self.page_contains_any(self.marker_texts(name))

    # ------------------------------------------------------------ 观演人
    def selected_viewer_count(self) -> int | None:
        """读取观演人页已勾选数量，读不到返回 None（Flow 必须转人工，不许盲提交）。

        实现方式 [待真机抓取]：优先按 selectors 的 viewer_checkbox.resource_id 限定范围，
        统计 checked="true" 的节点；抓不到可靠数据时返回 None。
        """
        scope_id = ""
        if "viewer_checkbox" in self.selectors:
            scope_id = self.selectors.get("viewer_checkbox").resource_id

        snap = self._get_frame_snapshot()
        if snap is None and self._suppress_rpc_fallback():
            return None
        if snap is not None:
            checked = 0
            checked_any = False
            for node in snap.nodes:
                if node.checked not in ("true", "false"):
                    continue
                if scope_id and node.resource_id != scope_id:
                    continue
                checked_any = True
                if node.checked == "true":
                    checked += 1
            return checked if checked_any else None

        try:
            hierarchy = self.d.dump_hierarchy()
        except Exception:
            return None
        try:
            root = ET.fromstring(hierarchy)
        except ET.ParseError:
            return None
        checked = 0
        checked_any = False
        for node in root.iter():
            is_checked = (node.get("checked") or "").lower()
            if is_checked not in ("true", "false"):
                continue
            if scope_id:
                resource_id = node.get("resource-id") or ""
                if resource_id != scope_id:
                    continue
            checked_any = True
            if is_checked == "true":
                checked += 1
        if not checked_any:
            return None
        return checked

    def is_viewer_checked(self, name: str) -> bool | None:
        """判断指定观演人当前是否已勾选（同帧行坐标带匹配 checkbox，读不到返回 None）。"""
        if not name:
            return None
        snap = self._ensure_snapshot()
        if snap is None:
            return None
        from core.pixel_probe import parse_bounds_tuple

        target_bt: tuple[int, int, int, int] | None = None
        for node in snap.nodes:
            if node.text == name or node.content_desc == name:
                if node.checked in ("true", "false"):
                    return node.checked == "true"
                target_bt = parse_bounds_tuple(node.bounds)
                if target_bt is not None:
                    break
        if target_bt is None or target_bt == (0, 0, 100, 100):
            return None

        ty = (target_bt[1] + target_bt[3]) // 2
        tol = max(30, (target_bt[3] - target_bt[1]) // 2)
        scope_id = self.selectors.get("viewer_checkbox").resource_id if "viewer_checkbox" in self.selectors else ""

        best_dist: int | None = None
        best_checked: bool | None = None
        for node in snap.nodes:
            if node.checked not in ("true", "false"):
                continue
            if scope_id and node.resource_id != scope_id:
                continue
            cb_bt = parse_bounds_tuple(node.bounds)
            if cb_bt is None:
                continue
            cb_cy = (cb_bt[1] + cb_bt[3]) // 2
            dist = abs(cb_cy - ty)
            overlaps = cb_bt[1] <= target_bt[3] and cb_bt[3] >= target_bt[1]
            if not overlaps and dist > tol:
                continue
            if best_dist is None or dist < best_dist:
                best_dist = dist
                best_checked = node.checked == "true"
        return best_checked

    # ------------------------------------------------------------ 容器序号定位
    def _ensure_snapshot(self) -> PageSnapshot | None:
        snap = self._get_frame_snapshot()
        if snap is not None:
            return snap
        try:
            xml = self.d.dump_hierarchy()
        except Exception:
            return None
        return _parse_hierarchy(xml, self._monotonic())

    def list_option_boxes(self, kind: str) -> list[OptionBox]:
        """按容器 resource_id 列出选票页场次/票档卡片（按阅读顺序赋 1-based 序号）。"""
        if kind not in ("session", "price"):
            raise ValueError(f"未知选项类型: {kind!r}")
        sel_name = "session_option" if kind == "session" else "price_option"
        if sel_name not in self.selectors:
            return []
        rid = (self.selectors.get(sel_name).resource_id or "").strip()
        if not rid:
            return []

        snap = self._ensure_snapshot()
        if snap is None:
            return []

        from core.pixel_probe import parse_bounds_tuple

        raw_items: list[tuple[tuple[int, int, int, int], UiNode]] = []
        for node in snap.nodes:
            if node.resource_id != rid:
                continue
            bt = parse_bounds_tuple(node.bounds)
            if bt is not None:
                raw_items.append((bt, node))
        if not raw_items:
            return []

        # 大麦等平台 session_option 与 price_option 共用同一 resource_id，需按「票档」标题或最大纵向间距拆分
        other_name = "price_option" if kind == "session" else "session_option"
        other_rid = (self.selectors.get(other_name).resource_id or "").strip() if other_name in self.selectors else ""
        if other_rid == rid:
            split_y: int | None = None
            for node in snap.nodes:
                txt = (node.text or "").strip()
                if txt == "票档" or (txt.startswith("票档") and "说明" not in txt):
                    bt = parse_bounds_tuple(node.bounds)
                    if bt is not None:
                        split_y = bt[1]
                        break
            if split_y is None and len(raw_items) >= 2:
                by_y = sorted(raw_items, key=lambda it: (it[0][1], it[0][0]))
                heights = [bt[3] - bt[1] for bt, _ in by_y]
                median_h = sorted(heights)[len(heights) // 2]
                min_gap = max(40, int(median_h * 0.9))
                best_gap = 0
                for idx in range(len(by_y) - 1):
                    gap = by_y[idx + 1][0][1] - by_y[idx][0][3]
                    if gap > best_gap and gap > min_gap:
                        best_gap = gap
                        split_y = (by_y[idx][0][3] + by_y[idx + 1][0][1]) // 2

            if split_y is not None:
                if kind == "session":
                    raw_items = [it for it in raw_items if ((it[0][1] + it[0][3]) // 2) < split_y]
                else:
                    raw_items = [it for it in raw_items if ((it[0][1] + it[0][3]) // 2) > split_y]
            elif kind == "price":
                return []

        if not raw_items:
            return []

        heights = [bt[3] - bt[1] for bt, _ in raw_items]
        median_h = sorted(heights)[len(heights) // 2]
        row_unit = max(24, int(median_h * 0.6))
        ordered = sorted(raw_items, key=lambda it: (round(((it[0][1] + it[0][3]) // 2) / row_unit), it[0][0]))
        return [
            OptionBox(
                index=idx,
                x1=bt[0],
                y1=bt[1],
                x2=bt[2],
                y2=bt[3],
                enabled=node.enabled,
                clickable=node.clickable,
                text=(node.text or node.content_desc or "").strip(),
            )
            for idx, (bt, node) in enumerate(ordered, start=1)
        ]

    def click_option_box(self, box: OptionBox, *, label: str = "") -> StepResult:
        """按结构化容器框中心坐标点击（零 OCR）。"""
        return self.click_point(box.cx, box.cy, label=label or f"option_{box.index}")

    # ------------------------------------------------------------ 其它
    def screenshot(self, tag: str = "shot") -> Path | None:
        """按日志前缀截图，失败只记录 WARN 并返回 None。"""
        try:
            path = self.logger.screenshot_path(tag)
            return self.device.screenshot(path)
        except Exception as exc:
            self.logger.warning("截图失败（%s）：%s", tag, exc)
            return None

    def press_back(self) -> None:
        self.device.press_back()
        self.invalidate_frame()

    def refresh_page(self, mode: str = "pull") -> bool:
        """刷新当前页面（用于捡漏等场景），并失效帧快照。"""
        if mode == "none":
            return False
        if mode == "pull":
            fn = getattr(self.device, "pull_to_refresh", None)
            if callable(fn):
                ok = bool(fn())
                self.invalidate_frame()
                return ok
        return False

    def scroll_down(self, scale: float = 0.55) -> bool:
        """向下滚动当前列表并失效帧快照。"""
        fn = getattr(self.device, "scroll_down", None)
        if callable(fn) and bool(fn(scale=scale)):
            self.invalidate_frame()
            return True
        return False


def _exact_regex(text: str) -> str:
    """把文字转成完全匹配的正则（用于 textMatches 兜底）。"""
    import re

    return "^" + re.escape(text) + "$"
