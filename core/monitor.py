"""捡漏：停在详情页轮询，出现可买信号就通知 Flow 回到 BUYING。"""

from __future__ import annotations

import logging
import random
import time
from contextlib import nullcontext
from typing import Callable

from core.errors import RiskControlError
from core.logger import log_result

HEARTBEAT_S = 30.0
LEAK_MIN_INTERVAL_S = 2.0


def _driver_frame(driver):
    frame_fn = getattr(driver, "frame", None)
    return frame_fn() if callable(frame_fn) else nullcontext()


def _default_jitter(interval: float) -> float:
    return max(LEAK_MIN_INTERVAL_S, interval * random.uniform(0.85, 1.25))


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
    duration = float(cfg.strategy.leak_duration_min) * 60.0
    refresh_mode = str(getattr(cfg.strategy, "leak_refresh", "pull") or "pull")
    jitter = jitter_fn or _default_jitter
    started = now_fn()
    last_heartbeat = started
    rounds = 0
    drift_warned = False

    logger.info(
        "进入捡漏模式：每 %.1f 秒检查一次（refresh=%s），最长 %d 分钟（开票后 15-20 分钟的未付款回流窗口最值得盯）",
        interval,
        refresh_mode,
        cfg.strategy.leak_duration_min,
    )

    while True:
        rounds += 1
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

            if is_buyable(driver):
                logger.info("捡漏发现可购票信号（第 %d 轮），立即回到 BUYING", rounds)
                return True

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
            logger.info("捡漏进行中：已轮询 %d 次，剩余 %.0f 秒", rounds, max(0.0, duration - (now - started)))

        if max_rounds is not None and rounds >= max_rounds:
            logger.info("捡漏达到最大轮数 %d，结束", max_rounds)
            return False
        if now - started >= duration:
            logger.info("捡漏已持续 %.0f 分钟，未发现可购票，结束", cfg.strategy.leak_duration_min)
            return False

        sleep_fn(max(LEAK_MIN_INTERVAL_S, float(jitter(interval))))
        if refresh_mode != "none" and hasattr(driver, "refresh_page"):
            try:
                driver.refresh_page(refresh_mode)
            except Exception as exc:
                logger.warning("捡漏刷新页面失败：%s", exc)
