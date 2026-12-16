"""捡漏：停在详情页轮询，出现可买信号就通知 Flow 回到 BUYING。"""

from __future__ import annotations

import logging
import random
import time
from contextlib import nullcontext
from typing import Callable

from core.errors import RiskControlError, TakeoverRequired
from core.logger import log_result

HEARTBEAT_S = 30.0
LEAK_MIN_INTERVAL_S = 2.0
PIXEL_WATCH_SETTLE_S = 0.35
PIXEL_WATCH_SLICE_S = 0.25


def _driver_frame(driver):
    frame_fn = getattr(driver, "frame", None)
    return frame_fn() if callable(frame_fn) else nullcontext()


def _default_jitter(interval: float) -> float:
    return max(LEAK_MIN_INTERVAL_S, interval * random.uniform(0.90, 1.10))


def _has_slider_marker(driver) -> bool:
    try:
        return bool(driver.has_marker("slider_markers", check_app_current=True))
    except TypeError:
        return bool(driver.has_marker("slider_markers"))


def _sleep_with_pixel_watch(
    driver,
    remaining: float,
    buy_pt: tuple[int, int] | None,
    *,
    sleep_fn: Callable[[float], None],
    now_fn: Callable[[], float],
) -> bool:
    """在剩余周期内借助 scrcpy 实时帧做纯内存高亮检测，命中并经单帧核验可买时提前唤醒。"""
    if remaining <= 0:
        return False
    device = getattr(driver, "device", None)
    rgb_fn = getattr(device, "latest_rgb_frame", None)
    if buy_pt is None or not callable(rgb_fn) or remaining <= PIXEL_WATCH_SETTLE_S:
        sleep_fn(remaining)
        return False

    first_rgb = rgb_fn()
    if first_rgb is None:
        sleep_fn(remaining)
        return False

    from core.pixel_probe import is_warm_action_button

    disp_fn = getattr(device, "display_size", None)
    disp = disp_fn() if callable(disp_fn) else None
    deadline = now_fn() + remaining
    settle = min(PIXEL_WATCH_SETTLE_S, remaining)
    sleep_fn(settle)
    verified_this_round = False
    while now_fn() < deadline:
        left = deadline - now_fn()
        if left <= 0:
            break
        if not verified_this_round:
            rgb = rgb_fn()
            if rgb is not None and is_warm_action_button(rgb, *buy_pt, screen_size=disp) is True:
                verified_this_round = True
                with _driver_frame(driver):
                    if _has_slider_marker(driver):
                        raise TakeoverRequired("slider", "捡漏期间出现滑块/安全验证，请人工处理")
                    if is_buyable(driver):
                        return True
        sleep_fn(min(PIXEL_WATCH_SLICE_S, max(0.0, deadline - now_fn())))
    return False


def is_buyable(driver) -> bool:
    """详情页当前是否出现可购票信号：buy_button 存在且无未开售/售罄标记。"""
    if not driver.exists_by_name("buy_button"):
        return False
    if driver.has_marker("not_started_markers"):
        return False
    if driver.has_marker("sold_out_markers"):
        return False
    return True


def run_leak(
    driver,
    cfg,
    flow,
    logger: logging.Logger,
    *,
    sleep_fn: Callable[[float], None] = time.sleep,
    now_fn: Callable[[], float] = time.time,
    max_rounds: int | None = None,
    jitter_fn: Callable[[float], float] | None = None,
    duration_s: float | None = None,
) -> bool:
    """捡漏轮询。

    参数:
        driver: Driver。
        cfg: ShowConfig。
        flow: Flow 实例（用于读取/累加风控计数）。
        max_rounds: 测试用最大轮数；正常运行时按 leak_duration_min 与 leak_interval_s。
        jitter_fn: 可选间隔抖动函数，默认在 [0.85, 1.25] 倍间随机并强制 >= 2.0s。
    返回:
        True = 检测到可买，调用方应回到 BUYING；False = 到期/中止，没有捡到。
    异常:
        RiskControlError: 捡漏过程中累计触发风控。
    """
    interval = max(LEAK_MIN_INTERVAL_S, float(cfg.strategy.leak_interval_s))
    duration = float(duration_s) if duration_s is not None else float(cfg.strategy.leak_duration_min) * 60.0
    refresh_mode = str(getattr(cfg.strategy, "leak_refresh", "pull") or "pull")
    jitter = jitter_fn or _default_jitter
    started = now_fn()
    last_heartbeat = started
    rounds = 0
    drift_warned = False
    buy_pt: tuple[int, int] | None = getattr(flow, "_cached_buy_point", None)

    logger.info(
        "进入捡漏模式：每 %.1f 秒检查一次（refresh=%s），最长 %d 分钟（开票后 15-20 分钟的未付款回流窗口最值得盯）",
        interval,
        refresh_mode,
        cfg.strategy.leak_duration_min,
    )

    while True:
        rounds += 1
        round_started = now_fn()
        with _driver_frame(driver):
            try:
                risk_hit = driver.marker_hit("risk_markers")
            except Exception as exc:
                logger.warning("捡漏检测风控标记失败：%s", exc)
                risk_hit = None
            if risk_hit:
                count = flow.bump_risk(str(risk_hit))
                if count >= getattr(flow, "risk_limit", 3):
                    log_result(logger, "RISK_STOP 捡漏期间累计触发风控 %d 次，立即停机", count)
                    raise RiskControlError("捡漏期间累计触发风控，已停机", count)
                logger.warning("捡漏检测到风控提示「%s」（第 %d 次），暂停自动重试", risk_hit, count)
                return False

            if _has_slider_marker(driver):
                raise TakeoverRequired("slider", "捡漏期间出现滑块/安全验证，请人工处理")

            if is_buyable(driver):
                logger.info("捡漏发现可购票信号（第 %d 轮），立即回到 BUYING", rounds)
                return True

            if buy_pt is None and hasattr(driver, "snapshot_point_by_name"):
                try:
                    buy_pt = driver.snapshot_point_by_name("buy_button")
                except Exception:
                    buy_pt = None

            keyword = getattr(getattr(cfg, "show", None), "keyword", "")
            if keyword and hasattr(driver, "current_texts"):
                try:
                    on_detail = any(keyword in t for t in driver.current_texts())
                except Exception:
                    on_detail = True
                if not on_detail and not drift_warned:
                    drift_warned = True
                    logger.warning("捡漏期间未检测到演出关键字「%s」，可能已离开详情页，请留意手机画面", keyword)
                elif on_detail:
                    drift_warned = False

        now = now_fn()
        if now - last_heartbeat >= HEARTBEAT_S:
            last_heartbeat = now
            avg_s = (now - started) / max(1, rounds)
            logger.info(
                "捡漏进行中：已轮询 %d 次（均 %.1fs/轮），剩余 %.0f 秒",
                rounds,
                avg_s,
                max(0.0, duration - (now - started)),
            )

        if max_rounds is not None and rounds >= max_rounds:
            logger.info("捡漏达到最大轮数 %d，结束", max_rounds)
            return False
        if now - started >= duration:
            logger.info("捡漏已持续 %.0f 分钟，未发现可购票，结束", cfg.strategy.leak_duration_min)
            return False

        target_period = max(LEAK_MIN_INTERVAL_S, float(jitter(interval)))
        if refresh_mode != "none" and hasattr(driver, "refresh_page"):
            try:
                driver.refresh_page(refresh_mode)
            except Exception as exc:
                logger.warning("捡漏刷新页面失败：%s", exc)
        elapsed = max(0.0, now_fn() - round_started)
        remaining = max(0.0, target_period - elapsed)
        if _sleep_with_pixel_watch(driver, remaining, buy_pt, sleep_fn=sleep_fn, now_fn=now_fn):
            logger.info("捡漏像素探测命中可购票信号（第 %d 轮），立即回到 BUYING", rounds)
            return True
