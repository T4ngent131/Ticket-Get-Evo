"""人工接管：识别付款/滑块/选座页，响铃并阻塞等待真人处理。"""

from __future__ import annotations

import logging
import sys
import threading
import time
from contextlib import nullcontext
from typing import Callable

from core.errors import TakeoverRequired
from core.logger import log_result

TAKEOVER_TIMEOUT_S = 600.0
POLL_S = 2.0

REASON_HINTS = {
    "slider": "出现滑块/安全验证：请手动拖动滑块完成验证，完成后脚本会继续收尾",
    "seat": "进入选座页：请手动选好座位并点提交，脚本会等你操作完",
    "payment": "已到付款页：请手动完成付款（脚本不会碰支付），付完按回车或让页面变化",
    "viewer_confirm": "观演人无法确认：请手动核对观演人勾选是否正确，然后再继续",
}


def _driver_frame(driver):
    frame_fn = getattr(driver, "frame", None)
    return frame_fn() if callable(frame_fn) else nullcontext()


def detect_takeover(driver) -> str | None:
    """按 payment → slider → seat 顺序检测接管点，命中返回 reason。"""
    with _driver_frame(driver):
        if driver.has_marker("payment_page_markers"):
            return "payment"
        if driver.has_marker("slider_markers"):
            return "slider"
        if driver.has_marker("seat_page_markers"):
            return "seat"
    return None


def _beep_sync(times: int) -> None:
    try:
        import winsound  # type: ignore[import-not-found]

        for index in range(times):
            winsound.Beep(1000, 300)
            if index < times - 1:
                time.sleep(0.2)
        return
    except Exception:
        pass
    try:
        for _ in range(times):
            print("\a", end="", flush=True)
    except Exception:
        pass


def beep(times: int = 3, enabled: bool = True, *, blocking: bool = False) -> None:
    """响铃提醒（Windows 用 winsound，其他平台降级为控制台提示）。

    默认在后台守护线程异步执行，避免阻塞抢票/接管主流程。
    """
    if not enabled or times <= 0:
        return
    if blocking:
        _beep_sync(times)
        return
    threading.Thread(
        target=_beep_sync,
        args=(times,),
        name="ticketbot-beep",
        daemon=True,
    ).start()


def _start_enter_listener() -> threading.Event | None:
    """如果当前是交互式终端，起一个后台线程监听回车。"""
    try:
        if not sys.stdin or not sys.stdin.isatty():
            return None
    except Exception:
        return None
    done = threading.Event()

    def _listen() -> None:
        try:
            input()
            done.set()
        except Exception:
            done.set()

    thread = threading.Thread(target=_listen, name="enter-listener", daemon=True)
    thread.start()
    return done


def wait_human(
    driver,
    reason: str,
    logger: logging.Logger,
    beep_enabled: bool = True,
    *,
    timeout_s: float = TAKEOVER_TIMEOUT_S,
    poll_s: float = POLL_S,
    sleep_fn: Callable[[float], None] = time.sleep,
    now_fn: Callable[[], float] = time.time,
    enter_event: threading.Event | None = None,
) -> bool:
    """阻塞等待人工处理，返回页面是否已离开接管标记。

    参数:
        driver: 需实现 has_marker(name)。
        reason: "slider" | "seat" | "payment" | "viewer_confirm"。
        timeout_s: 最长等待秒数，默认 600（10 分钟），超时后正常返回 False。
    """
    hint = REASON_HINTS.get(reason, "需要人工处理当前页面")
    logger.warning("需要人工接管（%s）：%s", reason, hint)
    log_result(logger, "TAKEOVER %s — 脚本已暂停自动操作，等待人工处理", reason.upper())
    beep(3, beep_enabled)

    marker = {
        "slider": "slider_markers",
        "seat": "seat_page_markers",
        "payment": "payment_page_markers",
        "viewer_confirm": "",
    }.get(reason, "slider_markers")

    listener = enter_event if enter_event is not None else _start_enter_listener()
    if listener is None and not marker:
        # 非交互终端又没有任何可检测的标记：等下去也没有意义，立刻交还给人
        logger.warning("当前不是交互式终端，无法等待回车；请在人工处理完后重新运行脚本")
        return False
    deadline = now_fn() + timeout_s
    while True:
        if listener is not None and listener.is_set():
            logger.info("检测到人工确认（回车），继续")
            return True
        if marker:
            if marker in ("slider_markers", "payment_page_markers"):
                try:
                    still_present = driver.has_marker(marker, check_app_current=True)
                except TypeError:
                    still_present = driver.has_marker(marker)
            else:
                still_present = driver.has_marker(marker)
            if not still_present:
                logger.info("页面已离开「%s」，人工接管完成", reason)
                return True
        if now_fn() >= deadline:
            logger.warning("人工接管等待超时（%.0f 秒），请自行确认订单状态（票可能已超时释放）", timeout_s)
            return False
        sleep_fn(poll_s)


def require_human(driver, reason: str, logger: logging.Logger, beep_enabled: bool = True) -> bool:
    """包装 wait_human，便于 Flow 用一行调用。"""
    return wait_human(driver, reason, logger, beep_enabled)


def ensure_reason(reason: str) -> str:
    """校验 reason 属于已定义取值。"""
    if reason not in TakeoverRequired.REASONS:
        raise ValueError(f"未知接管原因: {reason}")
    return reason
