"""统一会话编排引擎：供 CLI / TUI / GUI 共用。

按顺序串起 config → selectors → device → precheck → scheduler → flow →（可选）leak，
支持 stop_event 中断与 human_event 人工确认，保证三端行为与退出码一致。
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

from core.config_loader import load_config
from core.device import Device
from core.driver import Driver
from core.errors import (
    ConfigError,
    DeviceError,
    PrecheckError,
    RiskControlError,
    SoldOutError,
    TakeoverRequired,
    TicketBotError,
)
from core.flow import Flow
from core.monitor import run_leak
from core.precheck import run_precheck
from core.scheduler import Scheduler
from core.selectors import load_selectors
from core.takeover import beep

EXIT_OK = 0
EXIT_OTHER = 1
EXIT_PRECHECK = 2
EXIT_SOLD_OUT = 3
EXIT_RISK = 4
MAX_SLIDER_RESUMES = 3

TAKEOVER_HINT = {
    "slider": "请手动拖动滑块完成验证，完成后按 Enter 让脚本继续收尾",
    "seat": "请手动选好座位并点到订单页，完成后按 Enter 继续",
    "payment": "已到付款页：请立刻在手机上完成付款，付完按 Enter",
    "viewer_confirm": "请人工核对观演人/数量是否正确，处理完按 Enter",
}


class StopRequested(Exception):
    """用户从界面请求停止。"""


def result_log(logger: logging.Logger, message: str, *args) -> None:
    """把结论写进日志；普通 Logger 没有 result() 时退回 info()。"""
    fn = getattr(logger, "result", None)
    if callable(fn):
        fn(message, *args)
    else:
        logger.info(message, *args)


def try_launch_scrcpy(logger: logging.Logger) -> None:
    """尝试拉起 scrcpy 投屏（失败只警告，不影响运行）。"""
    exe = shutil.which("scrcpy")
    if not exe:
        logger.warning("未找到 scrcpy（不在 PATH 中），请手动安装或忽略（程序不依赖它）")
        return
    try:
        subprocess.Popen([exe], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        logger.info("已尝试拉起 scrcpy 投屏：%s", exe)
    except Exception as exc:
        logger.warning("拉起 scrcpy 失败：%s", exc)


def make_sleep(stop_event: threading.Event, base: float = 0.05) -> Callable[[float], None]:
    """可中断的 sleep：把长等待切成小片，收到停止信号就抛 StopRequested。"""

    def _sleep(seconds: float) -> None:
        remaining = max(0.0, float(seconds))
        while remaining > 0:
            if stop_event.is_set():
                raise StopRequested()
            step = min(base, remaining)
            time.sleep(step)
            remaining -= step

    return _sleep


def make_wait_human(
    stop_event: threading.Event,
    human_event: threading.Event,
    logger: logging.Logger,
    on_takeover=None,
):
    """接管等待：不阻塞键盘，改为等界面的 human_event（或停止）。"""

    def _wait(driver, reason: str, log: logging.Logger, beep_enabled: bool = True) -> bool:
        human_event.clear()
        if on_takeover is not None:
            on_takeover(reason)
        if driver is not None and hasattr(driver, "screenshot"):
            try:
                shot = driver.screenshot(f"takeover_{reason}")
                if shot:
                    log.info("接管现场截图：%s", shot)
            except Exception:
                pass
        log.warning("需要人工接管（%s）：%s", reason, TAKEOVER_HINT.get(reason, "请人工处理"))
        try:
            beep(3, beep_enabled)
        except Exception:
            pass
        clear_streak = 0
        last_check = 0.0
        while not human_event.is_set():
            if stop_event.is_set():
                raise StopRequested()
            if reason == "slider" and driver is not None and hasattr(driver, "has_marker"):
                now_m = time.monotonic()
                if (now_m - last_check) >= 0.25:
                    last_check = now_m
                    try:
                        still = driver.has_marker("slider_markers", check_app_current=True)
                    except TypeError:
                        still = driver.has_marker("slider_markers")
                    except Exception:
                        still = True
                    if not still:
                        clear_streak += 1
                        if clear_streak >= 2:
                            log.info("检测到已离开滑块验证页，自动续跑")
                            return True
                    else:
                        clear_streak = 0
            time.sleep(0.1)
        human_event.clear()
        log.info("人工接管确认完成（%s），继续", reason)
        return True

    return _wait


def build_device(cfg, *, mock: bool, serial: str = ""):
    """按模式构造设备：真机 Device 或演示用 MockDevice。"""
    if mock:
        from core.mock_device import MockDevice, MockScenario

        scenario = MockScenario(
            sessions=list(cfg.target.sessions),
            prices=list(cfg.target.prices),
            viewers=list(cfg.viewers),
            quantity=cfg.target.quantity,
            keyword=cfg.show.keyword,
            sale_opens_after=0.9,
            seat_page=(cfg.seat.mode == "manual"),
        )
        device = MockDevice(scenario)
        device.connect()
        return device
    device = Device(serial or cfg.device.serial)
    device.connect()
    return device


def _run_leak_then_flow(driver, cfg, flow, logger: logging.Logger, sleep, wait_human=None) -> int:
    from datetime import datetime
    from core.config_loader import sale_timezone

    deadline = datetime.now(tz=sale_timezone()).timestamp() + float(cfg.strategy.leak_duration_min) * 60.0
    slider_resumes = 0
    while True:
        rem_s = deadline - datetime.now(tz=sale_timezone()).timestamp()
        if rem_s <= 0:
            break
        try:
            found = run_leak(driver, cfg, flow, logger, sleep_fn=sleep, duration_s=rem_s)
        except TakeoverRequired as exc:
            if exc.reason == "slider" and wait_human is not None and slider_resumes < MAX_SLIDER_RESUMES:
                slider_resumes += 1
                wait_human(driver, exc.reason, logger, cfg.human.beep)
                continue
            raise
        if not found:
            result_log(logger, "SOLD_OUT 捡漏结束，未发现可购票")
            return EXIT_SOLD_OUT
        try:
            flow.run_from_buying(stop_stream_on_exit=False)
            result_log(logger, "SUCCESS 已到待付款页")
            return EXIT_OK
        except TakeoverRequired as exc:
            if exc.reason == "slider" and wait_human is not None and slider_resumes < MAX_SLIDER_RESUMES:
                slider_resumes += 1
                wait_human(driver, exc.reason, logger, cfg.human.beep)
                try:
                    flow.resume_after_slider(stop_stream_on_exit=False)
                    result_log(logger, "SUCCESS 已到待付款页")
                    return EXIT_OK
                except SoldOutError as inner_exc:
                    exc = inner_exc
            else:
                raise
        except SoldOutError as exc:
            logger.info("本轮捡漏进选票页后仍无目标票（%s），退回详情页继续盯防", exc)
        keyword = getattr(getattr(cfg, "show", None), "keyword", "")
        for _ in range(3):
            try:
                if keyword and any(keyword in t for t in driver.current_texts()):
                    break
                driver.press_back()
                sleep(0.35)
            except Exception:
                break
        if cfg.platform == "damai" and getattr(cfg.show, "item_id", ""):
            try:
                if keyword and not any(keyword in t for t in driver.current_texts()):
                    from core.web_lookup import open_damai_item_on_device, wait_damai_detail_ready

                    serial = getattr(getattr(driver, "device", None), "serial", "")
                    if open_damai_item_on_device(cfg.show.item_id, serial):
                        wait_damai_detail_ready(serial, timeout_s=4.0)
            except Exception:
                pass
        sleep(max(2.0, float(cfg.strategy.leak_interval_s)))
    result_log(logger, "SOLD_OUT 捡漏结束，未发现可购票")
    return EXIT_SOLD_OUT


def run_session(
    config_path: str | Path,
    logger: logging.Logger,
    *,
    mock: bool = False,
    mode: str = "run",
    stop_event: threading.Event | None = None,
    human_event: threading.Event | None = None,
    on_takeover=None,
    on_phase=None,
    auto_leak: bool = False,
    ask_leak_fn: Callable[[], bool] | None = None,
    ignore_sale_time: bool = False,
    serial: str = "",
) -> int:
    """跑一次完整会话。

    参数:
        mode: "run" 完整流程 / "precheck" 只自检 / "leak" 只捡漏。
    返回:
        退出码（EXIT_OK / EXIT_OTHER / EXIT_PRECHECK / EXIT_SOLD_OUT / EXIT_RISK）。
    """
    stop_ev = stop_event if stop_event is not None else threading.Event()
    human_ev = human_event if human_event is not None else threading.Event()

    def phase(name: str) -> None:
        if on_phase is not None:
            on_phase(name)

    sleep = make_sleep(stop_ev)
    wait_human = make_wait_human(stop_ev, human_ev, logger, on_takeover)
    device = None
    driver = None
    cfg = None

    try:
        phase("加载配置")
        cfg = load_config(config_path, logger)
        selectors = load_selectors(cfg.platform)

        if cfg.platform_info.status == "skeleton":
            logger.error("该平台仅骨架，控件未回填，不能实抢，先按「抓控件并回填 selectors」抓控件")
            return EXIT_PRECHECK

        phase("连接设备")
        device = build_device(cfg, mock=mock, serial=(serial or "").strip() or cfg.device.serial)
        driver = Driver(device, selectors, logger)
        if not mock and mode != "precheck":
            start_stream = getattr(device, "start_screen_stream", None)
            if callable(start_stream):
                threading.Thread(
                    target=lambda: start_stream(logger),
                    name="ticketbot-early-stream",
                    daemon=True,
                ).start()

        phase("自检")
        result = run_precheck(device, driver, cfg, logger, sync_ntp=not mock)
        if result.failed:
            result_log(logger, "PRECHECK_FAIL 自检未通过（%d 项 FAIL）", len(result.failed))
            return EXIT_PRECHECK
        if mode == "precheck":
            result_log(logger, "PRECHECK_OK 自检通过")
            return EXIT_OK

        if cfg.human.launch_scrcpy and not mock:
            try_launch_scrcpy(logger)

        flow = Flow(
            driver,
            cfg,
            logger,
            sleep_fn=sleep,
            wait_human_fn=wait_human,
            beep_fn=(lambda *a, **k: None) if mock else beep,
        )

        if mode == "leak":
            if not mock:
                flow._warmup_media_async()
            phase("捡漏")
            return _run_leak_then_flow(driver, cfg, flow, logger, sleep, wait_human=wait_human)

        phase("确认页面")
        flow.ensure_ready()

        if mode == "run" and not ignore_sale_time:
            phase("等待开票")
            scheduler = Scheduler(cfg, logger, sleep_fn=sleep, sync_ntp=not mock)
            try:
                scheduler.sync_ntp()
            except Exception:
                pass
            scheduler.wait_until_sale(
                on_preheat=flow.preheat,
                connect_check=lambda: getattr(device, "is_connected", lambda: True)(),
                stop_check=stop_ev.is_set,
            )

        phase("抢票")
        slider_resumes = 0
        try:
            flow.run(stop_stream_on_exit=False)
        except TakeoverRequired as exc:
            while exc.reason == "slider" and slider_resumes < MAX_SLIDER_RESUMES:
                slider_resumes += 1
                beep_enabled = cfg.human.beep if cfg is not None else True
                wait_human(driver, exc.reason, logger, beep_enabled)
                try:
                    flow.resume_after_slider(stop_stream_on_exit=False)
                    break
                except TakeoverRequired as next_exc:
                    exc = next_exc
            else:
                raise exc
        except SoldOutError as exc:
            result_log(logger, "SOLD_OUT %s", exc)
            should_leak = auto_leak or (ask_leak_fn() if ask_leak_fn is not None else False)
            if should_leak:
                phase("捡漏")
                return _run_leak_then_flow(driver, cfg, flow, logger, sleep, wait_human=wait_human)
            return EXIT_SOLD_OUT

        result_log(logger, "SUCCESS 已到待付款页，请立即手动付款")
        return EXIT_OK
    except StopRequested:
        result_log(logger, "STOPPED 用户已停止")
        return EXIT_OTHER
    except PrecheckError as exc:
        logger.error("%s", exc)
        return EXIT_PRECHECK
    except SoldOutError as exc:
        result_log(logger, "SOLD_OUT %s", exc)
        return EXIT_SOLD_OUT
    except TakeoverRequired as exc:
        beep_enabled = cfg.human.beep if cfg is not None else True
        wait_human(driver, exc.reason, logger, beep_enabled)
        result_log(logger, "TAKEOVER_DONE 人工接管结束（%s）", exc.reason)
        return EXIT_OK
    except RiskControlError as exc:
        result_log(logger, "RISK_STOP %s", exc)
        return EXIT_RISK
    except DeviceError as exc:
        logger.error("设备异常：%s", exc)
        return EXIT_PRECHECK
    except ConfigError as exc:
        logger.error("配置错误：%s", exc)
        return EXIT_OTHER
    except TicketBotError as exc:
        logger.error("业务异常：%s", exc)
        return EXIT_OTHER
    except Exception as exc:  # noqa: BLE001 - 后台线程里要保证不崩
        import traceback

        logger.error("未预期异常：%s\n%s", exc, traceback.format_exc())
        return EXIT_OTHER
    finally:
        if device is not None:
            stop_stream = getattr(device, "stop_screen_stream", None)
            if callable(stop_stream):
                try:
                    stop_stream()
                except Exception:
                    pass
