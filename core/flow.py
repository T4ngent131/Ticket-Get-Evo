"""核心状态机：READY → WAITING → BUYING → 选场次 → 选票档 → 确认 → 观演人 → 提交 → SUCCESS，另含 LEAK 捡漏。

本文件不导入 uiautomator2，所有页面操作都经 Driver / 钩子完成。
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from contextlib import nullcontext
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable

from core.config_loader import ShowConfig, effective_retry_ms
from core.logger import log_result
from core.paths import writable_root
from core.errors import PrecheckError, RiskControlError, SoldOutError, TakeoverRequired
from core.flow_hooks import BaseFlowHooks, build_hooks
from core.takeover import beep as default_beep
from core.takeover import detect_takeover, wait_human as default_wait_human

def _driver_frame(driver, *, reuse_fresh_s: float = 0.0, allow_rpc_fallback: bool = True):
    """兼容真实 Driver.frame() 与测试 FakeDriver。"""
    frame_fn = getattr(driver, "frame", None)
    if not callable(frame_fn):
        return nullcontext()
    kwargs: dict[str, object] = {}
    if reuse_fresh_s > 0:
        kwargs["reuse_fresh_s"] = reuse_fresh_s
    if not allow_rpc_fallback:
        kwargs["allow_rpc_fallback"] = False
    if kwargs:
        try:
            return frame_fn(**kwargs)
        except TypeError:
            if reuse_fresh_s > 0:
                try:
                    return frame_fn(reuse_fresh_s=reuse_fresh_s)
                except TypeError:
                    pass
    return frame_fn()


def _exists_selectable(driver, text: str) -> bool:
    """优先过滤 enabled='false' 节点；FakeDriver 不支持关键字参数时自动降级。"""
    try:
        return bool(driver.exists_text(text, require_enabled=True))
    except TypeError:
        return bool(driver.exists_text(text))


def _has_marker(driver, name: str, *, check_app_current: bool = False) -> bool:
    """兼容 FakeDriver 的 has_marker(check_app_current=...) 调用。"""
    if check_app_current:
        try:
            return bool(driver.has_marker(name, check_app_current=True))
        except TypeError:
            pass
    return bool(driver.has_marker(name))


MAX_SESSION_RETRY = 5
BUY_WAIT_S = 1.2
MAX_VIEWER_SCROLL = 3
FRAME_GATE_MAX_S = 0.22
FRAME_GATE_DIFF = 0.015
VIEWER_SECTION_GRACE_S = 0.35
PRICE_REFRESH_WAIT_S = 0.45
PRICE_POLL_S = 0.04
PRICE_SELECT_SETTLE_MAX_S = 0.05
VIEWER_WAIT_TIMEOUT_S = 2.5
VIEWER_WAIT_LOADING_MAX_S = 5.0
VIEWER_APP_CHECK_AFTER_S = 0.45
VIEWER_APP_CHECK_INTERVAL_S = 0.3
MAX_CONFIRM_RECOVERY = 2
LOADING_TEXT_HINTS = ("加载中", "努力加载", "排队中", "正在排队", "正在加载", "请稍候", "请求中")
SUBMIT_SETTLE_S = 3.2
RISK_LIMIT = 3


class State(str, Enum):
    """流程状态。"""

    READY = "READY"
    WAITING = "WAITING"
    BUYING = "BUYING"
    SELECT_SESSION = "SELECT_SESSION"
    SELECT_PRICE = "SELECT_PRICE"
    CONFIRM = "CONFIRM"
    SELECT_VIEWER = "SELECT_VIEWER"
    SUBMIT = "SUBMIT"
    SUCCESS = "SUCCESS"
    LEAK = "LEAK"


@dataclass
class StepLog:
    """单步执行记录。"""

    state: str
    ok: bool
    elapsed_ms: int
    detail: str = ""


@dataclass
class FlowResult:
    """整个流程的结果。"""

    state: State
    steps: list[StepLog] = field(default_factory=list)
    risk_count: int = 0
    attempts: int = 0


class Flow:
    """抢票状态机。

    参数:
        driver: 实现 Driver 接口的对象（测试里用 FakeDriver）。
        cfg: ShowConfig。
        logger: 日志器。
        sleep_fn / now_fn / wait_human_fn / beep_fn: 便于测试注入。
        hooks: 流程变体钩子，默认按 cfg.flow_profile 构造。
    """

    def __init__(
        self,
        driver,
        cfg: ShowConfig,
        logger: logging.Logger,
        *,
        sleep_fn: Callable[[float], None] = time.sleep,
        now_fn: Callable[[], float] = time.time,
        wait_human_fn: Callable[..., bool] = default_wait_human,
        beep_fn: Callable[..., None] = default_beep,
        hooks: BaseFlowHooks | None = None,
    ) -> None:
        self.driver = driver
        self.cfg = cfg
        self.logger = logger
        self.hooks = hooks or build_hooks(cfg.flow_profile)
        self._sleep = sleep_fn
        self._now = now_fn
        self._wait_human = wait_human_fn
        self._beep = beep_fn
        self.risk_count = 0
        self.risk_limit = RISK_LIMIT
        self.attempts = 0
        self.steps: list[StepLog] = []
        self._risk_seen: set[str] = set()
        self.retry_interval_ms = effective_retry_ms(cfg)
        self._cached_buy_point: tuple[int, int] | None = None
        self._point_cache: dict[str, tuple[int, int]] = self._load_point_cache()
        self._reset_drop_state()

    def _reset_drop_state(self) -> None:
        self._last_confirm_frame: object | None = None
        self._pending_confirm_point: tuple[int, int] | None = None
        self._last_price_click_rgb: object | None = None
        self._session_switched_at: float | None = None
        self._session_switched_rgb: object | None = None
        self._active_session_index: int | None = None
        self._tried_session_indices: set[int] = set()
        self._active_price_index: int | None = None
        self._failed_price_indices: set[int] = set()
        self._active_price_text: str | None = None
        self._failed_prices: set[str] = set()
        self._confirm_recovery_attempts: int = 0
        self._confirm_retried_keys: set[str] = set()

    def _snapshot_point(self, name: str) -> tuple[int, int] | None:
        fn = getattr(self.driver, "snapshot_point_by_name", None)
        if not callable(fn):
            return None
        try:
            return fn(name)
        except Exception:
            return None

    def _wait_frame_change(self, before_rgb, max_s: float, *, step_s: float = 0.015) -> bool:
        if before_rgb is None or max_s <= 0:
            return False
        from core.pixel_probe import frame_diff_ratio

        deadline = self._now() + max_s
        while self._now() < deadline:
            cur_rgb = self._capture_live_rgb()
            if cur_rgb is not None and frame_diff_ratio(before_rgb, cur_rgb) >= FRAME_GATE_DIFF:
                return True
            self._sleep(min(step_s, max(0.0, deadline - self._now())))
        return False

    def _wait_frame_settle(
        self,
        before_rgb,
        *,
        gate_max_s: float = FRAME_GATE_MAX_S,
        settle_s: float = 0.05,
    ) -> tuple[bool, int]:
        """等待 scrcpy 画面从 before_rgb 发生跳变并短暂稳定，避开转场动画高峰。"""
        if before_rgb is None:
            return False, 0
        from core.pixel_probe import frame_diff_ratio

        started = self._now()
        gate_loops = 0
        while (self._now() - started) < gate_max_s:
            cur_rgb = self._capture_live_rgb()
            if cur_rgb is None:
                return False, gate_loops
            if frame_diff_ratio(before_rgb, cur_rgb) < FRAME_GATE_DIFF:
                gate_loops += 1
                self._sleep(0.015)
                continue
            if settle_s > 0:
                prev = cur_rgb
                settle_end = self._now() + settle_s
                while self._now() < settle_end:
                    self._sleep(0.015)
                    nxt = self._capture_live_rgb()
                    if nxt is None or frame_diff_ratio(prev, nxt) < 0.08:
                        break
                    prev = nxt
            return True, gate_loops
        return True, gate_loops

    def _wait_session_price_refresh_step(self) -> bool:
        """切场次后在 PRICE_REFRESH_WAIT_S 窗口内走本地轻量等待，替代 400ms 死等。"""
        if self._session_switched_at is None:
            return False
        if (self._now() - self._session_switched_at) >= PRICE_REFRESH_WAIT_S:
            return False
        if self._session_switched_rgb is not None:
            if self._wait_frame_change(self._session_switched_rgb, PRICE_POLL_S):
                self._session_switched_rgb = self._capture_live_rgb()
            return True
        self._sleep(PRICE_POLL_S)
        return True

    def _capture_confirm_hint_in_frame(self) -> tuple[int, int] | None:
        if self.hooks.profile != "standard" or self.cfg.seat.mode != "no_seat":
            return None
        if self.cfg.target.quantity != 1:
            return None
        return self._snapshot_point("confirm_button")

    def _current_price_key(self) -> str:
        if self._active_price_index is not None:
            return f"idx:{self._active_price_index}"
        if self._active_price_text:
            return f"txt:{self._active_price_text}"
        return "unknown"

    def _mark_current_price_failed(self) -> None:
        if self._active_price_index is not None:
            self._failed_price_indices.add(self._active_price_index)
        if self._active_price_text:
            self._failed_prices.add(self._active_price_text)

    def _has_untried_backup(self) -> bool:
        price_indices = list(getattr(self.cfg.target, "price_indices", []) or [])
        if price_indices:
            if any(idx not in self._failed_price_indices for idx in price_indices):
                return True
        else:
            prices = [p for p in self.cfg.target.prices if p]
            if any(p not in self._failed_prices for p in prices):
                return True
        if self.cfg.target.fallback:
            session_indices = list(getattr(self.cfg.target, "session_indices", []) or [])
            if session_indices and any(idx not in self._tried_session_indices for idx in session_indices):
                return True
            if len(self._session_candidates()) > 1:
                return True
        return False

    def _point_cache_path(self) -> Path:
        base = os.environ.get("TICKETBOT_LOG_DIR", "").strip()
        root = Path(base) if base else (writable_root() / "logs")
        return root / "point_cache.json"

    def _point_cache_key(self, kind: str, text: str) -> str:
        show_name = getattr(getattr(self.cfg, "show", None), "name", "")
        return f"{self.cfg.platform}|{show_name}|{kind}|{text}"

    def _load_point_cache(self) -> dict[str, tuple[int, int]]:
        try:
            raw = json.loads(self._point_cache_path().read_text(encoding="utf-8"))
            out: dict[str, tuple[int, int]] = {}
            if isinstance(raw, dict):
                for k, v in raw.items():
                    if isinstance(v, list) and len(v) == 2:
                        out[str(k)] = (int(v[0]), int(v[1]))
            return out
        except Exception:
            return {}

    def _save_point_cache(self) -> None:
        try:
            path = self._point_cache_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            data = {k: [v[0], v[1]] for k, v in self._point_cache.items()}
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    def _remember_ocr_point(self, kind: str, text: str) -> None:
        pt = getattr(self.driver, "last_ocr_point", None)
        if pt is not None:
            self._point_cache[self._point_cache_key(kind, text)] = (int(pt[0]), int(pt[1]))
            self._save_point_cache()

    def _forget_point(self, kind: str, text: str) -> None:
        key = self._point_cache_key(kind, text)
        if key in self._point_cache:
            self._point_cache.pop(key, None)
            self._save_point_cache()

    def _prefetch_buy_point(self) -> None:
        cached = self._point_cache.get(self._point_cache_key("buy", "buy_button"))
        if cached is not None:
            self._cached_buy_point = cached
            return
        locate_fn = getattr(self.driver, "locate_by_name", None)
        if callable(locate_fn):
            try:
                pt = locate_fn("buy_button")
                if pt is not None:
                    self._cached_buy_point = (int(pt[0]), int(pt[1]))
                    self._point_cache[self._point_cache_key("buy", "buy_button")] = self._cached_buy_point
                    self._save_point_cache()
            except Exception:
                pass

    def _capture_live_rgb(self):
        device = getattr(self.driver, "device", None)
        rgb_fn = getattr(device, "latest_rgb_frame", None)
        if not callable(rgb_fn):
            return None
        try:
            return rgb_fn()
        except Exception:
            return None

    # ------------------------------------------------------------ 基础
    def _retry_interval_s(self) -> float:
        return max(0.3, effective_retry_ms(self.cfg) / 1000.0)

    def _enter(self, state: State) -> None:
        self.logger.info("--> %s", state.value)

    def _record(self, state: State, start: float, ok: bool, detail: str = "") -> None:
        elapsed = int((time.perf_counter() - start) * 1000)
        self.steps.append(StepLog(state.value, ok, elapsed, detail))
        self.logger.info(
            "%s 完成 ok=%s (+%dms)%s",
            state.value,
            ok,
            elapsed,
            f" {detail}" if detail else "",
        )

    def bump_risk(self, hit: str = "") -> int:
        """累加风控计数；同一轮里同一个提示只计一次。"""
        signature = hit or "risk"
        if signature in self._risk_seen:
            return self.risk_count
        self._risk_seen.add(signature)
        self.risk_count += 1
        self.logger.warning("风控标记命中「%s」，累计 %d/%d 次", signature, self.risk_count, self.risk_limit)
        return self.risk_count

    def _check_risk(self) -> None:
        hit = self.driver.marker_hit("risk_markers")
        if not hit:
            return
        count = self.bump_risk(str(hit))
        if count >= self.risk_limit:
            log_result(self.logger, "RISK_STOP 已触发风控保护停机，今天不要再用该号高频重试（累计 %d 次）", count)
            raise RiskControlError("风控保护停机：连续命中风控提示 3 次", count)

    def _handle_congestion(self) -> bool:
        """处理高并发瞬时拥堵弹窗：点掉重试按钮并安全退避，不计入 3 次硬风控停机。"""
        hit = self.driver.marker_hit("congestion_markers")
        if not hit:
            return False
        self.logger.warning("检测到并发拥堵提示「%s」，尝试点击重试", hit)
        if self.driver.exists_by_name("congestion_retry_button"):
            self.driver.click_by_name("congestion_retry_button", timeout_ms=400)
        self._sleep(max(0.3, self._retry_interval_s()))
        return True

    def _takeover(self, reason: str, message: str = "") -> None:
        """需要人工接管：统一抛 TakeoverRequired 交给 main 处理。"""
        self.logger.warning("转人工接管（%s）%s", reason, message)
        raise TakeoverRequired(reason, message)

    # ------------------------------------------------------------ READY / 预热
    def _page_has_keyword(self) -> bool:
        try:
            texts = self.driver.current_texts()
        except Exception as exc:
            self.logger.warning("读取页面文本失败：%s", exc)
            return False
        keyword = self.cfg.show.keyword
        return any(keyword in text for text in texts)

    def _warmup_media_async(self) -> None:
        """后台并行预热 scrcpy 实时帧流与 DirectML GPU OCR，互不阻塞且不阻塞 READY。"""
        device = getattr(self.driver, "device", None)
        start_stream = getattr(device, "start_screen_stream", None)
        if not callable(start_stream):
            return

        def _stream_worker() -> None:
            try:
                ok = start_stream(self.logger)
                if ok:
                    self.logger.info("scrcpy 实时帧流已就绪（<5ms 取图）")
            except Exception as exc:
                self.logger.warning("scrcpy 帧流预热异常：%s", exc)

        def _ocr_worker() -> None:
            try:
                from core.ocr import warmup_ocr

                provider = warmup_ocr()
                self.logger.info("OCR 引擎预热完成（provider=%s）", provider)
            except Exception:
                pass

        threading.Thread(target=_stream_worker, name="ticketbot-stream-warmup", daemon=True).start()
        has_indices = bool(getattr(self.cfg.target, "session_indices", None)) and bool(
            getattr(self.cfg.target, "price_indices", None)
        )
        if not has_indices:
            threading.Thread(target=_ocr_worker, name="ticketbot-ocr-warmup", daemon=True).start()

    def ensure_ready(self) -> None:
        """确认停在目标演出详情页；不在则尝试兜底点进一次，仍失败抛 PrecheckError。"""
        start = time.perf_counter()
        self._enter(State.READY)
        if not self._page_has_keyword():
            self.logger.warning("当前页没有关键字「%s」，尝试按关键字点进详情页（仅兜底一次）", self.cfg.show.keyword)
            try:
                self.driver.click_text(self.cfg.show.keyword, timeout_ms=800)
                self._sleep(0.3)
            except Exception as exc:
                self.logger.warning("兜底点进失败：%s", exc)
            if not self._page_has_keyword():
                self._record(State.READY, start, False, "not_on_detail_page")
                raise PrecheckError(
                    f"当前页面未找到关键字「{self.cfg.show.keyword}」，请先在手机上打开目标演出详情页再运行"
                )
        self._warmup_media_async()
        self._prefetch_buy_point()
        self._record(State.READY, start, True, "detail_page_ok")

    def preheat(self) -> None:
        """开票前的预热回调：确认还在详情页 + 设备在线。"""
        self.logger.info("预热：确认设备在线并停在详情页")
        self._prefetch_buy_point()
        if not self._page_has_keyword():
            self.logger.warning("预热时未在详情页（关键字「%s」未出现），尝试点进", self.cfg.show.keyword)
            try:
                self.driver.click_text(self.cfg.show.keyword, timeout_ms=800)
            except Exception:
                pass

    # ------------------------------------------------------------ 主流程
    def run(self, *, stop_stream_on_exit: bool = True) -> FlowResult:
        """从 WAITING 开始跑完整状态机。"""
        self._enter(State.WAITING)
        self._record(State.WAITING, time.perf_counter(), True, "sale_time_reached")
        return self.run_from_buying(stop_stream_on_exit=stop_stream_on_exit)

    def run_from_buying(self, *, stop_stream_on_exit: bool = True) -> FlowResult:
        """从 BUYING 开始跑后续状态机（--leak-only 与捡漏切回也走这里）。"""
        return self._run_state_loop(State.BUYING, stop_stream_on_exit=stop_stream_on_exit)

    def resume_after_slider(self, *, stop_stream_on_exit: bool = True) -> FlowResult:
        """滑块验证人工完成后自动判页并续跑状态机。"""
        self._sleep(0.3)
        target_state: State | None = None
        with _driver_frame(self.driver, allow_rpc_fallback=False):
            if _has_marker(self.driver, "payment_page_markers", check_app_current=True):
                return self._finish_success()
            if _has_marker(self.driver, "slider_markers", check_app_current=True):
                self._takeover("slider", "滑块验证尚未通过，请继续手动完成")
            if (
                self.driver.selected_viewer_count() is not None
                or self.driver.has_marker("viewer_section_markers")
                or self.driver.exists_by_name("submit_order_button")
            ):
                target_state = State.SELECT_VIEWER
            elif (
                self.driver.exists_by_name("confirm_button")
                or self.driver.exists_by_name("session_option")
                or self.driver.exists_by_name("price_option")
            ):
                target_state = State.SELECT_SESSION
            else:
                target_state = State.BUYING
        self.logger.info("滑块验证后自动判页续跑 → %s", target_state.value)
        return self._run_state_loop(target_state, stop_stream_on_exit=stop_stream_on_exit)

    def _run_state_loop(self, start_state: State, *, stop_stream_on_exit: bool = True) -> FlowResult:
        try:
            state = start_state
            while True:
                if state == State.BUYING:
                    state = self._buying()
                elif state == State.SELECT_SESSION:
                    state = self._select_session()
                elif state == State.SELECT_PRICE:
                    state = self._select_price()
                elif state == State.CONFIRM:
                    state = self._confirm()
                elif state == State.SELECT_VIEWER:
                    state = self._select_viewer()
                elif state == State.SUBMIT:
                    state = self._submit()
                elif state == State.SUCCESS:
                    return self._finish_success()
                else:  # pragma: no cover - 防御
                    raise SoldOutError(f"状态机进入未知状态 {state}")
        finally:
            if stop_stream_on_exit:
                device = getattr(self.driver, "device", None)
                stop_stream = getattr(device, "stop_screen_stream", None)
                if callable(stop_stream):
                    try:
                        stop_stream()
                    except Exception:
                        pass

    def _finish_success(self) -> FlowResult:
        log_result(self.logger, "SUCCESS 已进入待付款页，脚本停止，请立即手动付款")
        try:
            self._beep(3, self.cfg.human.beep)
        except Exception:
            pass
        try:
            path = self.driver.screenshot("success")
            if path:
                self.logger.info("成功截图：%s", path)
        except Exception as exc:
            self.logger.warning("成功截图失败：%s", exc)
        self._record(State.SUCCESS, time.perf_counter(), True, "payment_page")
        return FlowResult(State.SUCCESS, list(self.steps), self.risk_count, self.attempts)

    # ------------------------------------------------------------ BUYING
    def _buying(self) -> State:
        start = time.perf_counter()
        self._enter(State.BUYING)
        self._reset_drop_state()
        deadline = self._now() + float(self.cfg.strategy.retry_timeout_s)
        interval = self._retry_interval_s()
        attempt = 0
        last_detail = ""

        while True:
            attempt += 1
            self.attempts = attempt
            self._risk_seen.clear()  # 进入新一轮尝试才允许风控计数 +1
            did_click = False
            used_cached_point = False
            congestion_hit = False
            before_rgb = self._capture_live_rgb()
            try:
                if attempt == 1 and self._cached_buy_point is not None and callable(getattr(self.driver, "click_point", None)):
                    # 首轮已有预热坐标时直接抢点，省去 ~450ms 的 pre-click XML 抓取
                    used_cached_point = True
                    result = self.driver.click_point(*self._cached_buy_point, label="cached_buy_point")
                    if not result.ok:
                        last_detail = result.detail or "buy_button_not_found"
                    else:
                        did_click = True
                        self.logger.info("点击购票触发成功 (+%dms, %s)", result.elapsed_ms, result.detail)
                        last_detail = "clicked"
                else:
                    # 若 scrcpy 实时帧流活跃且有缓存坐标，1-2ms 像素探测按钮亮起后再抢点，避免无效 XML 轮询
                    device = getattr(self.driver, "device", None)
                    rgb_fn = getattr(device, "latest_rgb_frame", None)
                    disp_fn = getattr(device, "display_size", None)
                    probe_warm: bool | None = None
                    if (
                        self._cached_buy_point is not None
                        and callable(rgb_fn)
                        and callable(getattr(self.driver, "click_point", None))
                    ):
                        rgb = rgb_fn()
                        if rgb is not None:
                            from core.pixel_probe import is_warm_action_button

                            disp = disp_fn() if callable(disp_fn) else None
                            probe_warm = is_warm_action_button(rgb, *self._cached_buy_point, screen_size=disp)
                    if probe_warm is True:
                        used_cached_point = True
                        result = self.driver.click_point(*self._cached_buy_point, label="pixel_buy_point")
                        if result.ok:
                            did_click = True
                            self.logger.info("像素探测命中亮色按钮并点击 (+%dms, %s)", result.elapsed_ms, result.detail)
                            last_detail = "clicked"
                        else:
                            last_detail = result.detail or "buy_button_not_found"
                    else:
                        with _driver_frame(self.driver):
                            self._check_risk()
                            takeover = detect_takeover(self.driver)
                            if takeover == "payment":
                                self._record(State.BUYING, start, True, "payment_page")
                                return State.SUCCESS
                            if takeover in ("slider", "seat"):
                                self._takeover(takeover, "BUYING 阶段检测到接管页面")
                            congestion_text = self.driver.marker_hit("congestion_markers")
                            not_started = self.driver.has_marker("not_started_markers")

                        if congestion_text:
                            self._handle_congestion()
                            congestion_hit = True
                            last_detail = f"congestion:{congestion_text}"
                        elif not_started:
                            last_detail = "not_started"
                        else:
                            result = self.driver.click_by_name("buy_button", timeout_ms=500)
                            if not result.ok:
                                last_detail = result.detail or "buy_button_not_found"
                            else:
                                did_click = True
                                if "ocr" in (result.detail or ""):
                                    self._remember_ocr_point("buy", "buy_button")
                                self.logger.info("点击购票触发成功 (+%dms, %s)", result.elapsed_ms, result.detail)
                                last_detail = "clicked"
            except TakeoverRequired:
                raise
            except RiskControlError:
                raise
            except Exception as exc:
                last_detail = f"error:{exc}"
                self.logger.warning("BUYING 第 %d 次尝试异常：%s", attempt, exc)

            # 仅在真正点击成功时轮询跳页（最多 BUY_WAIT_S=1.2s）；未开售/未点中只做 1 次轻量检查避免空等
            next_state = None
            if did_click:
                wait_start = self._now()
                ready_at = wait_start + BUY_WAIT_S
                last_app_check = wait_start
                while next_state is None and self._now() < ready_at:
                    if before_rgb is not None and (self._now() - wait_start) < FRAME_GATE_MAX_S:
                        cur_rgb = self._capture_live_rgb()
                        if cur_rgb is not None:
                            from core.pixel_probe import frame_diff_ratio

                            if frame_diff_ratio(before_rgb, cur_rgb) < FRAME_GATE_DIFF:
                                self._sleep(0.015)
                                continue
                            before_rgb = None
                    now_s = self._now()
                    check_app = False
                    if (now_s - wait_start) >= VIEWER_APP_CHECK_AFTER_S and (now_s - last_app_check) >= VIEWER_APP_CHECK_INTERVAL_S:
                        check_app = True
                        last_app_check = now_s
                    if check_app:
                        try:
                            next_state = self._classify_after_buy(check_app_current=True)
                        except TypeError:
                            next_state = self._classify_after_buy()
                    else:
                        next_state = self._classify_after_buy()
                    if next_state is not None:
                        break
                    if self._handle_congestion():
                        congestion_hit = True
                        ready_at = max(ready_at, self._now() + 0.8)
                        continue
                    self._sleep(0.025)
            else:
                next_state = self._classify_after_buy()
            if next_state is not None:
                self._record(State.BUYING, start, True, f"attempt={attempt} {last_detail}")
                return next_state

            if attempt == 1 and used_cached_point and not congestion_hit:
                self._cached_buy_point = None
                self._forget_point("buy", "buy_button")

            if self.driver.has_marker("sold_out_markers"):
                self._record(State.BUYING, start, False, "sold_out")
                raise SoldOutError("详情页显示售罄/无票")

            if self._now() >= deadline:
                self._record(State.BUYING, start, False, f"timeout after {attempt} attempts")
                raise SoldOutError(
                    f"首开重试 {self.cfg.strategy.retry_timeout_s} 秒仍未进入选票页（最后状态：{last_detail}）"
                )

            self._sleep(interval)

    def _classify_after_buy(self, *, check_app_current: bool = False) -> State | None:
        """点击购票后判断进入了哪一页。"""
        with _driver_frame(self.driver, allow_rpc_fallback=False):
            if _has_marker(self.driver, "payment_page_markers", check_app_current=check_app_current):
                return State.SUCCESS
            if _has_marker(self.driver, "slider_markers", check_app_current=check_app_current):
                self._takeover("slider", "点击购票后出现滑块验证")
            if self.driver.has_marker("seat_page_markers"):
                self._takeover("seat", "点击购票后直接进入选座页")
            for session in self.cfg.target.sessions:
                if self.driver.exists_text(session):
                    return State.SELECT_SESSION
            for price in self.cfg.target.prices:
                if self.driver.exists_text(price):
                    return State.SELECT_PRICE
            if (
                self.driver.exists_by_name("confirm_button")
                or self.driver.exists_by_name("session_option")
                or self.driver.page_contains_any(["票档", "场次", "价格明细"])
            ):
                return State.SELECT_SESSION
        return None

    # ------------------------------------------------------------ 选场次
    def _session_candidates(self) -> list[str]:
        sessions = list(self.cfg.target.sessions)
        return sessions if self.cfg.target.fallback else sessions[:1]

    def _try_select_by_index(self, kind: str, indices: list[int]) -> tuple[bool, str]:
        """按 1-based 容器序号直击（0 OCR），配合像素探测跳过置灰项。"""
        list_fn = getattr(self.driver, "list_option_boxes", None)
        click_box_fn = getattr(self.driver, "click_option_box", None)
        if not indices or not callable(list_fn) or not callable(click_box_fn):
            return False, ""
        boxes = list_fn(kind)
        if not boxes:
            return False, ""

        by_idx = {b.index: b for b in boxes}
        device = getattr(self.driver, "device", None)
        rgb_fn = getattr(device, "latest_rgb_frame", None)
        disp_fn = getattr(device, "display_size", None)
        rgb = rgb_fn() if callable(rgb_fn) else None
        disp = disp_fn() if (rgb is not None and callable(disp_fn)) else None

        candidates = indices if (self.cfg.target.fallback or kind == "price") else indices[:1]
        for idx in candidates:
            box = by_idx.get(idx)
            if box is None or not box.enabled:
                continue
            if rgb is not None:
                from core.pixel_probe import is_sku_card_available

                if is_sku_card_available(rgb, box.bounds_tuple, screen_size=disp) is False:
                    self.logger.warning("%s #%d 像素检测置灰/缺货，跳过", "场次" if kind == "session" else "票档", idx)
                    continue
            res = click_box_fn(box, label=f"{kind}_index:{idx}")
            if res.ok:
                return True, f"#{idx}"
        return False, "index_unavailable"

    def _select_session(self) -> State:
        start = time.perf_counter()
        self._enter(State.SELECT_SESSION)
        interval = self._retry_interval_s()
        click_pt_fn = getattr(self.driver, "click_point", None)
        session_indices = list(getattr(self.cfg.target, "session_indices", []) or [])
        if session_indices:
            for attempt in range(MAX_SESSION_RETRY if not self.cfg.target.fallback else 2):
                before_rgb = self._capture_live_rgb()
                with _driver_frame(self.driver, reuse_fresh_s=0.35 if attempt == 0 else 0.0):
                    ok, tag = self._try_select_by_index("session", session_indices)
                    if ok:
                        self._session_switched_at = self._now()
                        self._session_switched_rgb = before_rgb
                        if tag.startswith("#") and tag[1:].isdigit():
                            idx_val = int(tag[1:])
                            self._active_session_index = idx_val
                            self._tried_session_indices.add(idx_val)
                        self.logger.info("已按序号选场次：%s（零OCR）", tag)
                        self._record(State.SELECT_SESSION, start, True, f"session={tag}")
                        return State.SELECT_PRICE
                    self._handle_congestion()
                self._sleep(interval)

        for session_pos, session in enumerate(self._session_candidates()):
            for try_index in range(MAX_SESSION_RETRY if not self.cfg.target.fallback else 2):
                cached_pt = self._point_cache.get(self._point_cache_key("session", session)) if try_index == 0 else None
                before_rgb = self._capture_live_rgb()
                with _driver_frame(self.driver, reuse_fresh_s=0.35 if (session_pos == 0 and try_index == 0) else 0.0):
                    self._check_risk()
                    if self.driver.marker_hit("congestion_markers"):
                        congestion = True
                    else:
                        congestion = False
                        selectable = _exists_selectable(self.driver, session)
                    in_sku = selectable or self.driver.exists_by_name("session_option") or self.driver.exists_by_name("confirm_button")
                    if selectable:
                        result = self.driver.click_text(session, timeout_ms=500)
                        if result.ok:
                            self._session_switched_at = self._now()
                            self._session_switched_rgb = before_rgb
                            self.logger.info("已选场次：%s", session)
                            self._record(State.SELECT_SESSION, start, True, f"session={session}")
                            return State.SELECT_PRICE
                        self.logger.warning("场次「%s」点击失败（%s）", session, result.detail)
                    elif in_sku:
                        if cached_pt is not None and callable(click_pt_fn):
                            result = click_pt_fn(*cached_pt, label=f"cached_session:{session}")
                        else:
                            result = self.driver.click_text(session, timeout_ms=0)
                            if result.ok:
                                self._remember_ocr_point("session", session)
                        if result.ok:
                            self._session_switched_at = self._now()
                            self._session_switched_rgb = before_rgb
                            self.logger.info("已选场次：%s", session)
                            self._record(State.SELECT_SESSION, start, True, f"session={session}")
                            return State.SELECT_PRICE
                        self._forget_point("session", session)
                        # 单场次兜底：选票页内只有一个场次框时直接点它，避免文字格式差异导致误报售罄
                        list_fn = getattr(self.driver, "list_option_boxes", None)
                        click_box_fn = getattr(self.driver, "click_option_box", None)
                        if callable(list_fn) and callable(click_box_fn):
                            only_boxes = list_fn("session")
                            if len(only_boxes) == 1 and only_boxes[0].enabled:
                                if click_box_fn(only_boxes[0], label="single_session_fallback").ok:
                                    self.logger.info("单场次兜底命中唯一场次卡片，直接进入选票档")
                                    self._record(State.SELECT_SESSION, start, True, f"session=single:{session}")
                                    return State.SELECT_PRICE
                        self.logger.warning("场次「%s」点击失败（%s）", session, result.detail)
                    else:
                        self.logger.warning("场次「%s」不存在或已置灰", session)
                if congestion:
                    self._handle_congestion()
                    continue
                self._sleep(interval)
        self._record(State.SELECT_SESSION, start, False, "no_available_session")
        raise SoldOutError("所有候选场次均不可选（售罄/置灰），未找到可购票场次")

    # ------------------------------------------------------------ 选票档
    def _select_price(self) -> State:
        start = time.perf_counter()
        self._enter(State.SELECT_PRICE)
        interval = self._retry_interval_s()
        sessions = self._session_candidates()
        prices = list(self.cfg.target.prices)
        tried = 0
        rounds = 1 if self.cfg.target.fallback else MAX_SESSION_RETRY
        click_pt_fn = getattr(self.driver, "click_point", None)
        price_indices = list(getattr(self.cfg.target, "price_indices", []) or [])
        if price_indices:
            session_indices = list(getattr(self.cfg.target, "session_indices", []) or [])
            while True:
                avail_price_indices = [idx for idx in price_indices if idx not in self._failed_price_indices]
                if avail_price_indices:
                    attempt = 0
                    while attempt < rounds:
                        price_before_rgb = self._capture_live_rgb()
                        with _driver_frame(self.driver):
                            confirm_hint = self._capture_confirm_hint_in_frame()
                            ok, tag = self._try_select_by_index("price", avail_price_indices)
                            if ok:
                                self._active_price_index = int(tag[1:]) if (tag.startswith("#") and tag[1:].isdigit()) else None
                                self._active_price_text = None
                                self._pending_confirm_point = confirm_hint
                                self._last_price_click_rgb = price_before_rgb
                                self.logger.info("已按序号选票档：%s（零OCR）", tag)
                                self._record(State.SELECT_PRICE, start, True, f"price={tag}")
                                return self._after_price_selected()
                            self._handle_congestion()
                        if self._wait_session_price_refresh_step():
                            continue
                        attempt += 1
                        if attempt < rounds:
                            self._sleep(interval)
                if self.cfg.target.fallback and session_indices:
                    next_s_indices = [idx for idx in session_indices if idx not in self._tried_session_indices]
                    if next_s_indices:
                        before_rgb = self._capture_live_rgb()
                        with _driver_frame(self.driver):
                            switched, s_tag = self._try_select_by_index("session", next_s_indices)
                        if switched:
                            if s_tag.startswith("#") and s_tag[1:].isdigit():
                                idx_val = int(s_tag[1:])
                                self._active_session_index = idx_val
                                self._tried_session_indices.add(idx_val)
                            self._failed_price_indices.clear()
                            self._confirm_retried_keys.clear()
                            self._session_switched_at = self._now()
                            self._session_switched_rgb = before_rgb
                            self.logger.info("当前场次票档不可用，已切换下一场次序号：%s", s_tag)
                            continue
                break
            self._record(State.SELECT_PRICE, start, False, f"price_indices={price_indices}")
            raise SoldOutError("所有候选票档序号均不可用（售罄/置灰）")
        for attempt in range(rounds):
            if attempt > 0:
                self.logger.warning("票档全部不可用，第 %d 次重试选票档", attempt + 1)
            for session_index, session in enumerate(sessions):
                for price in prices:
                    if price in self._failed_prices:
                        continue
                    tried += 1
                    if attempt > 0:
                        self._forget_point("price", price)
                    cached_pt = self._point_cache.get(self._point_cache_key("price", price)) if attempt == 0 else None
                    if cached_pt is not None and callable(click_pt_fn):
                        self._pending_confirm_point = None
                        self._last_price_click_rgb = self._capture_live_rgb()
                        result = click_pt_fn(*cached_pt, label=f"cached_price:{price}")
                        if result.ok:
                            self._active_price_text = price
                            self._active_price_index = None
                            self.logger.info("已选票档：%s", price)
                            self._record(State.SELECT_PRICE, start, True, f"price={price}")
                            return self._after_price_selected()
                        self._forget_point("price", price)
                    while True:
                        price_before_rgb = self._capture_live_rgb()
                        with _driver_frame(self.driver):
                            self._check_risk()
                            confirm_hint = self._capture_confirm_hint_in_frame()
                            if self.driver.marker_hit("congestion_markers"):
                                congestion = True
                            else:
                                congestion = False
                                selectable = _exists_selectable(self.driver, price)
                            in_sku_page = selectable or self.driver.exists_by_name("price_option") or self.driver.exists_by_name("confirm_button")
                            sold_out_page = (not selectable) and (not in_sku_page) and self.driver.has_marker("sold_out_markers")
                            if sold_out_page:
                                self.logger.warning("票档「%s」售罄", price)
                                break
                            if selectable:
                                result = self.driver.click_text(price, timeout_ms=500)
                                if result.ok:
                                    self._active_price_text = price
                                    self._active_price_index = None
                                    self._pending_confirm_point = confirm_hint
                                    self._last_price_click_rgb = price_before_rgb
                                    self.logger.info("已选票档：%s", price)
                                    self._record(State.SELECT_PRICE, start, True, f"price={price}")
                                    return self._after_price_selected()
                                self.logger.warning("票档「%s」点击失败（%s）", price, result.detail)
                            elif in_sku_page:
                                if cached_pt is not None and callable(click_pt_fn):
                                    result = click_pt_fn(*cached_pt, label=f"cached_price:{price}")
                                else:
                                    result = self.driver.click_text(price, timeout_ms=0)
                                    if result.ok:
                                        self._remember_ocr_point("price", price)
                                if result.ok:
                                    self._active_price_text = price
                                    self._active_price_index = None
                                    self._pending_confirm_point = confirm_hint
                                    self._last_price_click_rgb = price_before_rgb
                                    self.logger.info("已选票档：%s", price)
                                    self._record(State.SELECT_PRICE, start, True, f"price={price}")
                                    return self._after_price_selected()
                                self._forget_point("price", price)
                                self.logger.warning("票档「%s」点击失败（%s）", price, result.detail)
                            else:
                                self.logger.warning("票档「%s」不存在或不可选", price)
                        if congestion:
                            self._handle_congestion()
                            break
                        if self._wait_session_price_refresh_step():
                            continue
                        self._sleep(interval)
                        break
                # 当前场次组合试满，fallback 时回退重挑下一场次
                if self.cfg.target.fallback and session_index < len(sessions) - 1:
                    next_session = sessions[session_index + 1]
                    self.logger.info(
                        "场次「%s」票档全部不可用（已试 %d 组合），回退尝试下一场次「%s」",
                        session,
                        tried,
                        next_session,
                    )
                    try:
                        self.driver.press_back()
                        self._sleep(0.3)
                    except Exception:
                        pass
                    before_rgb = self._capture_live_rgb()
                    try:
                        switch_res = self.driver.click_text(next_session, timeout_ms=500)
                        if switch_res.ok:
                            self._failed_prices.clear()
                            self._confirm_retried_keys.clear()
                            self._session_switched_at = self._now()
                            self._session_switched_rgb = before_rgb
                        else:
                            self.logger.warning("切换场次「%s」失败（%s）", next_session, switch_res.detail)
                    except Exception as exc:
                        self.logger.warning("切换场次「%s」异常：%s", next_session, exc)
        self._record(State.SELECT_PRICE, start, False, f"tried={tried}")
        raise SoldOutError("所有场次×票档组合均不可用（售罄/置灰）")

    def _after_price_selected(self) -> State:
        """票档选完后的钩子分支：standard+no_seat 且已有同帧确认坐标时跳过冗余 dump。"""
        if (
            self.hooks.profile == "standard"
            and self.cfg.seat.mode == "no_seat"
            and self._pending_confirm_point is not None
        ):
            self._wait_frame_change(self._last_price_click_rgb, PRICE_SELECT_SETTLE_MAX_S)
            return State.CONFIRM
        with _driver_frame(self.driver):
            seat_marker = self.hooks.after_price_selected(self.driver)
        if seat_marker == "seat":
            self._handle_seat_page()
            return State.SELECT_VIEWER
        return State.CONFIRM

    def _handle_seat_page(self) -> None:
        """处理选座页：按 profile 决定是人机接管后继续还是转人工结束。"""
        outcome = self.hooks.on_seat_page(self.driver)
        self.logger.info("检测到选座页，转人工选座（profile=%s, outcome=%s）", self.hooks.profile, outcome)
        if outcome == "resume":
            self._wait_human(self.driver, "seat", self.logger, self.cfg.human.beep)
            return
        self._takeover("seat", "进入选座页，需人工选座")

    # ------------------------------------------------------------ 确认
    def _confirm(self) -> State:
        start = time.perf_counter()
        self._enter(State.CONFIRM)
        interval = self._retry_interval_s()
        quantity = self.cfg.target.quantity
        if quantity > 1:
            for index in range(quantity - 1):
                result = self.driver.click_by_name("quantity_plus", timeout_ms=500)
                if not result.ok:
                    # 数量点不上去就有提交错单风险，必须转人工，不许猜
                    self._record(State.CONFIRM, start, False, f"quantity_plus_failed:{result.detail}")
                    self._takeover(
                        "viewer_confirm",
                        f"数量 + 按钮点不动（第 {index + 1}/{quantity - 1} 次，{result.detail}），请人工把数量改成 {quantity}",
                    )
                self._sleep(0.05)
        pending_pt = self._pending_confirm_point
        self._pending_confirm_point = None
        self._last_price_click_rgb = None
        self._last_confirm_frame = self._capture_live_rgb()
        result = None
        if quantity == 1 and pending_pt is not None and callable(getattr(self.driver, "click_point", None)):
            result = self.driver.click_point(*pending_pt, label="sku_snapshot_confirm")
        if result is None or not result.ok:
            with _driver_frame(self.driver, reuse_fresh_s=0.35):
                result = self.driver.click_by_name("confirm_button", timeout_ms=600)
        if not result.ok:
            try:
                path = self.driver.screenshot("confirm_failed")
                if path:
                    self.logger.warning("确认按钮找不到，已截图：%s", path)
            except Exception:
                pass
            self._record(State.CONFIRM, start, False, result.detail or "confirm_not_found")
            self._takeover("viewer_confirm", "选票页确认按钮找不到，请人工确认订单页")
        if self.hooks.profile == "standard":
            self._record(State.CONFIRM, start, True, "confirmed")
            return State.SELECT_VIEWER
        self._sleep(0.08)
        with _driver_frame(self.driver):
            if self.driver.has_marker("payment_page_markers"):
                self._record(State.CONFIRM, start, True, "payment")
                return State.SUCCESS
            if self.driver.has_marker("slider_markers"):
                self._takeover("slider", "确认后出现验证")
            need_viewer = self.hooks.viewer_required(self.driver)
        self._record(State.CONFIRM, start, True, "confirmed")
        if not need_viewer:
            self.logger.info("当前 profile 检测不到观演人区，跳过观演人选择直接提交")
            return State.SUBMIT
        return State.SELECT_VIEWER

    # ------------------------------------------------------------ 观演人
    def _wait_viewer_page(
        self,
        timeout_s: float = VIEWER_WAIT_TIMEOUT_S,
        stats: dict[str, object] | None = None,
        *,
        loading_max_s: float | None = None,
    ) -> str | None:
        """等待确认订单页渲染出观演人区或提交按钮（兼顾安全盾秒识别与高并发加载延长）。"""
        started = self._now()
        deadline = started + timeout_s
        max_loading_s = loading_max_s if loading_max_s is not None else (
            VIEWER_WAIT_LOADING_MAX_S if timeout_s >= VIEWER_WAIT_TIMEOUT_S else timeout_s
        )
        extended = False
        ever_left_sku = False
        saw_loading = False
        before_rgb = self._last_confirm_frame
        self._last_confirm_frame = None
        rounds = 0
        gate_loops = 0
        snap_none = 0
        dump_max_ms = 0
        section_seen_at: float | None = None
        last_app_check = started
        exit_reason = "timeout"
        try:
            while True:
                if before_rgb is not None and (self._now() - started) < FRAME_GATE_MAX_S:
                    settled, gl = self._wait_frame_settle(before_rgb, gate_max_s=FRAME_GATE_MAX_S, settle_s=0.05)
                    gate_loops += gl
                    if settled:
                        before_rgb = None
                rounds += 1
                congestion_text = None
                empty_frame = False
                now_s = self._now()
                check_app = False
                if (now_s - started) >= VIEWER_APP_CHECK_AFTER_S and (now_s - last_app_check) >= VIEWER_APP_CHECK_INTERVAL_S:
                    check_app = True
                    last_app_check = now_s
                with _driver_frame(self.driver, allow_rpc_fallback=False):
                    if _has_marker(self.driver, "payment_page_markers", check_app_current=check_app):
                        exit_reason = "payment"
                        return "payment"
                    if _has_marker(self.driver, "slider_markers", check_app_current=check_app):
                        exit_reason = "slider"
                        return "slider"
                    dump_ms = int(getattr(self.driver, "last_dump_ms", 0) or 0)
                    if dump_ms > dump_max_ms:
                        dump_max_ms = dump_ms
                    if getattr(self.driver, "last_frame_empty", False):
                        snap_none += 1
                        empty_frame = True
                        saw_loading = True
                    else:
                        if self.driver.has_marker("seat_page_markers"):
                            exit_reason = "seat"
                            return "seat"
                        congestion_text = self.driver.marker_hit("congestion_markers")
                        if not congestion_text:
                            risk_hit = self.driver.marker_hit("risk_markers")
                            if risk_hit:
                                exit_reason = f"risk:{risk_hit}"
                                return f"risk:{risk_hit}"
                            if self.driver.selected_viewer_count() is not None:
                                exit_reason = "checkbox"
                                return None
                            if any(self.driver.exists_text(n) for n in self.cfg.viewers if n):
                                exit_reason = "viewer_name"
                                return None
                            if self.driver.has_marker("viewer_section_markers") or self.driver.exists_by_name("submit_order_button"):
                                if section_seen_at is None:
                                    section_seen_at = now_s
                                elif (now_s - section_seen_at) >= VIEWER_SECTION_GRACE_S:
                                    exit_reason = "section_grace"
                                    return None
                            if self.driver.page_contains_any(list(LOADING_TEXT_HINTS)) is not None:
                                saw_loading = True
                            has_confirm = self.driver.exists_by_name("confirm_button")
                            if not has_confirm:
                                ever_left_sku = True
                            # 若超过 0.6s 仍停在选票页（confirm_button 还在），说明点确定未跳转，清缓存并快速退出避免白等 2.5s
                            if (
                                section_seen_at is None
                                and (now_s - started) >= 0.6
                                and has_confirm
                            ):
                                for s in self.cfg.target.sessions:
                                    self._forget_point("session", s)
                                for p in self.cfg.target.prices:
                                    self._forget_point("price", p)
                                exit_reason = "stuck_sku"
                                return "stuck_sku"
                if not empty_frame and congestion_text:
                    self._handle_congestion()
                    section_seen_at = None
                    started = self._now()
                    deadline = max(deadline, started + 1.5)
                    continue
                if self._now() >= deadline:
                    if not extended and max_loading_s > timeout_s and (ever_left_sku or saw_loading):
                        extended = True
                        deadline = started + max_loading_s
                        self.logger.info("确认订单页仍在加载/排队，延长等待至 %.1fs", max_loading_s)
                        self._sleep(0.04)
                        continue
                    exit_reason = "timeout"
                    return "timeout"
                self._sleep(0.04)
        finally:
            if stats is not None:
                stats.update(
                    {
                        "rounds": rounds,
                        "gate_loops": gate_loops,
                        "snap_none": snap_none,
                        "dump_max_ms": dump_max_ms,
                        "reason": exit_reason,
                    }
                )

    def _recover_stuck_sku(self, start: float, log_fn: Callable[..., None]) -> State:
        """点确定后仍停在选票页时的分级恢复：补点确定 → 切备选票档/场次 → 转人工。"""
        self._confirm_recovery_attempts += 1
        key = self._current_price_key()
        price_available = True
        with _driver_frame(self.driver, reuse_fresh_s=0.35):
            self._check_risk()
            if _has_marker(self.driver, "slider_markers", check_app_current=True):
                log_fn(note="stuck_sku->slider")
                self._takeover("slider", "确认后出现滑块验证")
            if self._active_price_index is not None:
                list_fn = getattr(self.driver, "list_option_boxes", None)
                if callable(list_fn):
                    boxes = {b.index: b for b in list_fn("price")}
                    box = boxes.get(self._active_price_index)
                    if box is None or not box.enabled:
                        price_available = False
                    else:
                        rgb = self._capture_live_rgb()
                        if rgb is not None:
                            from core.pixel_probe import is_sku_card_available

                            disp_fn = getattr(getattr(self.driver, "device", None), "display_size", None)
                            disp = disp_fn() if callable(disp_fn) else None
                            if is_sku_card_available(rgb, box.bounds_tuple, screen_size=disp) is False:
                                price_available = False
            elif self._active_price_text:
                if not _exists_selectable(self.driver, self._active_price_text):
                    price_available = False

        if self._confirm_recovery_attempts <= MAX_CONFIRM_RECOVERY:
            if price_available and key not in self._confirm_retried_keys:
                self._confirm_retried_keys.add(key)
                self.logger.warning("点击确定后仍停留在选票页，遵守节流补点一次确定（%s）", key)
                self._sleep(self._retry_interval_s())
                log_fn(note="stuck_sku->retry_confirm")
                return State.CONFIRM
            self._mark_current_price_failed()
            if self._has_untried_backup():
                self.logger.warning("当前票档「%s」不可用或补点失败，自动切回选票档重试备选项", key)
                self._sleep(self._retry_interval_s())
                log_fn(note="stuck_sku->fallback_price")
                return State.SELECT_PRICE

        log_fn(note="early=stuck_sku")
        try:
            self.driver.screenshot("stuck_sku")
        except Exception:
            pass
        self._record(State.SELECT_VIEWER, start, False, "stuck_sku")
        self._takeover("viewer_confirm", "点击确定后仍停留在选票页（可能该票档已售罄/缺货），请人工确认")
        return State.SELECT_VIEWER  # pragma: no cover

    def _select_viewer(self) -> State:
        start = time.perf_counter()
        self._enter(State.SELECT_VIEWER)
        quantity = self.cfg.target.quantity
        wait_stats: dict[str, object] = {}
        t_wait = time.perf_counter()
        early = self._wait_viewer_page(stats=wait_stats)
        wait_ms = int((time.perf_counter() - t_wait) * 1000)

        def _log_viewer_timing(
            *,
            click_ms: int = 0,
            scroll_ms: int = 0,
            scroll_count: int = 0,
            verify_ms: int = 0,
            note: str = "",
        ) -> None:
            suffix = f" {note}" if note else ""
            self.logger.info(
                "观演人耗时拆分：wait=%dms(rounds=%d,gate=%d,empty=%d,dump_max=%dms,by=%s) click=%dms scroll=%dms(%d次) verify=%dms%s",
                wait_ms,
                int(wait_stats.get("rounds", 0) or 0),
                int(wait_stats.get("gate_loops", 0) or 0),
                int(wait_stats.get("snap_none", 0) or 0),
                int(wait_stats.get("dump_max_ms", 0) or 0),
                str(wait_stats.get("reason", "unknown")),
                click_ms,
                scroll_ms,
                scroll_count,
                verify_ms,
                suffix,
            )

        if early == "payment":
            _log_viewer_timing(note="early=payment")
            self._record(State.SELECT_VIEWER, start, True, "payment")
            return State.SUCCESS
        if early == "slider":
            _log_viewer_timing(note="early=slider")
            self._takeover("slider", "确认后出现验证")
        if early == "seat":
            _log_viewer_timing(note="early=seat")
            self._handle_seat_page()
            return State.SELECT_VIEWER
        if isinstance(early, str) and early.startswith("risk:"):
            hit = early.split(":", 1)[1]
            count_risk = self.bump_risk(hit)
            _log_viewer_timing(note=f"early=risk:{hit}")
            if count_risk >= self.risk_limit:
                self._record(State.SELECT_VIEWER, start, False, "risk_stop")
                raise RiskControlError("风控保护停机：进入观演人页命中风控提示 3 次", count_risk)
            self._record(State.SELECT_VIEWER, start, False, f"risk:{hit}")
            self._takeover("viewer_confirm", f"进入观演人页时命中风控提示「{hit}」，请人工确认")
        if early == "stuck_sku":
            return self._recover_stuck_sku(start, _log_viewer_timing)
        if early == "timeout":
            cur_info = {}
            get_cur = getattr(self.driver, "_get_app_current", None)
            if callable(get_cur):
                try:
                    cur_info = get_cur() or {}
                except Exception:
                    cur_info = {}
            self.logger.warning("等待确认订单页超时（current=%s），严禁盲滚，转人工确认", cur_info)
            try:
                self.driver.screenshot("viewer_wait_timeout")
            except Exception:
                pass
            _log_viewer_timing(note="early=timeout")
            self._record(State.SELECT_VIEWER, start, False, "viewer_wait_timeout")
            self._takeover("viewer_confirm", "等待确认订单页超时，未检测到观演人区域，请人工确认当前页面")

        # 若平台已默认勾选且人数正好匹配，直接提交，避免重复点击反而取消勾选；合并单帧减少 RPC
        seen: set[str] = set()
        t_click = time.perf_counter()
        with _driver_frame(self.driver, reuse_fresh_s=0.35):
            count = self.driver.selected_viewer_count()
            if count == quantity:
                click_ms = int((time.perf_counter() - t_click) * 1000)
                _log_viewer_timing(click_ms=click_ms, note="preselected")
                self._record(State.SELECT_VIEWER, start, True, f"viewers={count} (preselected)")
                return State.SUBMIT
            self._click_visible_viewers(list(self.cfg.viewers), seen)
        click_ms = int((time.perf_counter() - t_click) * 1000)

        missing = [n for n in self.cfg.viewers if n and n not in seen]
        scroll_ms = 0
        scroll_count = 0
        if missing and callable(getattr(self.driver, "scroll_down", None)):
            t_scroll = time.perf_counter()
            try:
                with _driver_frame(self.driver, reuse_fresh_s=0.35):
                    prev_texts = tuple(self.driver.current_texts())
            except Exception:
                prev_texts = ()
            for _ in range(MAX_VIEWER_SCROLL):
                if not missing or not self.driver.scroll_down():
                    break
                scroll_count += 1
                self._sleep(0.15)
                self._click_visible_viewers(missing, seen)
                missing = [n for n in self.cfg.viewers if n and n not in seen]
                if not missing:
                    break
                try:
                    with _driver_frame(self.driver, reuse_fresh_s=0.35):
                        cur_texts = tuple(self.driver.current_texts())
                except Exception:
                    cur_texts = ()
                if cur_texts and cur_texts == prev_texts:
                    self.logger.info("观演人列表已滑到底部，停止继续下滑")
                    break
                prev_texts = cur_texts
            scroll_ms = int((time.perf_counter() - t_scroll) * 1000)
        for name in missing:
            self.logger.warning("观演人「%s」不在当前页面", name)
        t_verify = time.perf_counter()
        self._sleep(0.02)

        with _driver_frame(self.driver):
            count = self.driver.selected_viewer_count()
        if count is None:
            if self.hooks.viewer_count_missing() == "continue":
                verify_ms = int((time.perf_counter() - t_verify) * 1000)
                _log_viewer_timing(
                    click_ms=click_ms,
                    scroll_ms=scroll_ms,
                    scroll_count=scroll_count,
                    verify_ms=verify_ms,
                    note="count_unknown_allowed",
                )
                self.logger.warning("该平台读不到已勾选人数，按 profile 约定仅告警继续（quantity=%d）", quantity)
                self._record(State.SELECT_VIEWER, start, True, "count_unknown_allowed")
                return State.SUBMIT
            self.logger.warning("读不到已勾选观演人数量，重勾一次")
            self._reclick_viewers()
            count = self.driver.selected_viewer_count()
            if count is None:
                verify_ms = int((time.perf_counter() - t_verify) * 1000)
                _log_viewer_timing(
                    click_ms=click_ms,
                    scroll_ms=scroll_ms,
                    scroll_count=scroll_count,
                    verify_ms=verify_ms,
                    note="count_unreadable",
                )
                self._record(State.SELECT_VIEWER, start, False, "count_unreadable")
                self._takeover("viewer_confirm", "读不到已勾选观演人数量，请人工核对后再提交")

        if count != quantity:
            self.logger.warning("已勾选观演人 %d 人，期望 %d 人，重勾一次", count, quantity)
            self._reclick_viewers()
            count = self.driver.selected_viewer_count()
        verify_ms = int((time.perf_counter() - t_verify) * 1000)
        if count != quantity:
            _log_viewer_timing(
                click_ms=click_ms,
                scroll_ms=scroll_ms,
                scroll_count=scroll_count,
                verify_ms=verify_ms,
                note=f"mismatch={count}/{quantity}",
            )
            self._record(State.SELECT_VIEWER, start, False, f"count={count} expected={quantity}")
            self._takeover("viewer_confirm", f"观演人勾选数量 {count} 与购票数量 {quantity} 不一致")

        _log_viewer_timing(
            click_ms=click_ms,
            scroll_ms=scroll_ms,
            scroll_count=scroll_count,
            verify_ms=verify_ms,
        )
        self._record(State.SELECT_VIEWER, start, True, f"viewers={count}")
        return State.SUBMIT

    def _is_viewer_checked(self, name: str) -> bool | None:
        fn = getattr(self.driver, "is_viewer_checked", None)
        if not callable(fn):
            return None
        try:
            return fn(name)
        except Exception:
            return None

    def _click_visible_viewers(self, target_names: list[str], seen: set[str]) -> None:
        with _driver_frame(self.driver):
            for name in target_names:
                if not name or not self.driver.exists_text(name):
                    continue
                seen.add(name)
                if self._is_viewer_checked(name) is True:
                    self.logger.info("观演人「%s」已勾选，跳过避免反选", name)
                    continue
                result = self.driver.click_text(name, timeout_ms=500)
                if not result.ok:
                    self.logger.warning("观演人「%s」点击失败（%s）", name, result.detail)

    def _reclick_viewers(self) -> None:
        with _driver_frame(self.driver):
            for name in self.cfg.viewers:
                if name and self.driver.exists_text(name):
                    if self._is_viewer_checked(name) is True:
                        continue
                    self.driver.click_text(name, timeout_ms=500)
                    self._sleep(0.05)

    # ------------------------------------------------------------ 提交
    def _submit(self) -> State:
        start = time.perf_counter()
        self._enter(State.SUBMIT)

        # 提交前断言：观演人数、风控标记、提交按钮三件事都要过（§9.3，不可跳过）；同帧内直接点击提交按钮省掉一次 XML 抓取
        with _driver_frame(self.driver, reuse_fresh_s=0.35):
            required = self.hooks.viewer_required(self.driver)
            count = self.driver.selected_viewer_count()
            if required and count is None:
                self._record(State.SUBMIT, start, False, "viewer_count_unreadable")
                self._takeover("viewer_confirm", "提交前读不到观演人数量，请人工核对后再提交")
            if count is not None and count != self.cfg.target.quantity:
                self._record(State.SUBMIT, start, False, f"viewer_count={count}")
                self._takeover("viewer_confirm", f"提交前发现观演人 {count} 人，与购票数量不一致")

            risk_hit = self.driver.marker_hit("risk_markers")
            result = None if risk_hit else self.driver.click_by_name("submit_order_button", timeout_ms=600)
        if risk_hit:
            count_risk = self.bump_risk(str(risk_hit))
            if count_risk >= self.risk_limit:
                self._record(State.SUBMIT, start, False, "risk_stop")
                raise RiskControlError("风控保护停机：提交前命中风控提示 3 次", count_risk)
            self._record(State.SUBMIT, start, False, "risk_retry")
            return self._buying()

        if result is None or not result.ok:
            self._record(State.SUBMIT, start, False, (result.detail if result else "") or "submit_not_found")
            self._takeover("viewer_confirm", "找不到提交订单按钮，请人工确认当前页面")

        deadline = self._now() + SUBMIT_SETTLE_S
        while True:
            with _driver_frame(self.driver):
                try:
                    is_payment = self.driver.has_marker("payment_page_markers", check_app_current=True)
                except TypeError:
                    is_payment = self.driver.has_marker("payment_page_markers")
                if is_payment:
                    self._record(State.SUBMIT, start, True, "payment_page")
                    return State.SUCCESS
                if _has_marker(self.driver, "slider_markers", check_app_current=True):
                    self._record(State.SUBMIT, start, False, "slider")
                    self._takeover("slider", "提交后出现滑块验证")
                hit = self.driver.marker_hit("risk_markers")
                if hit:
                    count_risk = self.bump_risk(str(hit))
                    if count_risk >= self.risk_limit:
                        self._record(State.SUBMIT, start, False, "risk_stop")
                        raise RiskControlError("风控保护停机：提交后连续命中风控提示 3 次", count_risk)
                    self._record(State.SUBMIT, start, False, f"risk:{hit}")
                    return self._buying()
                if self.driver.has_marker("seat_page_markers"):
                    self._record(State.SUBMIT, start, False, "seat")
                    self._takeover("seat", "提交后出现选座页")
                if self._handle_congestion():
                    deadline = max(deadline, self._now() + 1.5)
                    continue
            if self._now() >= deadline:
                break
            self._sleep(0.06)

        cur_info = {}
        get_cur = getattr(self.driver, "_get_app_current", None)
        if callable(get_cur):
            try:
                cur_info = get_cur() or {}
            except Exception:
                cur_info = {}
        self.logger.warning("提交后未检测到付款页标记，交给人工确认（current=%s）", cur_info)
        self._record(State.SUBMIT, start, True, "submitted_unknown")
        self._takeover("viewer_confirm", "已点提交但未识别到付款页，请人工确认订单状态")
        return State.SUCCESS  # pragma: no cover


__all__ = ["Flow", "FlowResult", "StepLog", "State"]
