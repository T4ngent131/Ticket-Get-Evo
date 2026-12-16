"""CLI 入口：自检 → 等待开票 → 首开抢票 →（失败）捡漏。退出码见 README。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

if __package__ in (None, ""):  # 允许 python main.py 直接运行
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from core.config_loader import effective_retry_ms, load_config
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
from core.logger import session_logger
from core.monitor import run_leak
from core.precheck import ensure_precheck
from core.runner import (
    EXIT_OK,
    EXIT_OTHER,
    EXIT_PRECHECK,
    EXIT_RISK,
    EXIT_SOLD_OUT,
    try_launch_scrcpy,
)
from core.scheduler import Scheduler
from core.selectors import load_platform_registry, load_selectors
from core.takeover import wait_human

SKELETON_HINT = "该平台仅骨架，控件未回填，不能实抢，先按「抓控件并回填 selectors」的步骤抓控件"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="个人抢票框架 · 第二档（真机半自动）")
    parser.add_argument("--config", required=True, help="场次配置路径，如 config/shows/example.yaml")
    parser.add_argument("--precheck-only", action="store_true", help="只跑自检")
    parser.add_argument("--leak-only", action="store_true", help="跳过首开，直接捡漏")
    parser.add_argument("--auto-leak", action="store_true", help="首开失败不询问、直接转捡漏")
    parser.add_argument("--now", action="store_true", help="忽略开票时间立即开始（演练/已开票场次）")
    return parser


def ask_yes_no(prompt: str, default: bool = False) -> bool:
    """交互式是否确认；非交互终端直接返回默认值。"""
    try:
        if not sys.stdin or not sys.stdin.isatty():
            return default
    except Exception:
        return default
    try:
        answer = input(prompt).strip().lower()
    except (EOFError, KeyboardInterrupt):
        return default
    if not answer:
        return default
    return answer[0] in ("y", "是")


def run_leak_then_flow(driver, cfg, flow, logger) -> int:
    """捡漏模式：先轮询捡漏，捡到后从 BUYING 继续。"""
    found = run_leak(driver, cfg, flow, logger)
    if not found:
        logger.result("SOLD_OUT 捡漏结束，未发现可购票")
        return EXIT_SOLD_OUT
    try:
        result = flow.run_from_buying()
        return EXIT_OK if result else EXIT_SOLD_OUT
    except TakeoverRequired as exc:
        wait_human(driver, exc.reason, logger, cfg.human.beep)
        logger.result("TAKEOVER_DONE 人工接管结束（%s）", exc.reason)
        return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print(f"[配置错误] {exc}", file=sys.stderr)
        return EXIT_OTHER

    with session_logger(cfg.show.name) as logger:
        return _run_cli(args, cfg, logger)


def _run_cli(args, cfg, logger) -> int:
    logger.info("日志文件：%s", logger.log_file)
    logger.info(
        "平台: %s (%s) / 流程: %s / 状态: %s",
        cfg.platform_info.display_name,
        cfg.platform,
        cfg.platform_info.flow_profile,
        cfg.platform_info.status,
    )
    logger.info(
        "场次 %s / 开票 %s / 购票 %d 张 / 观演人 %s / 重试间隔 %dms",
        cfg.show.name,
        cfg.show.sale_time.strftime("%Y-%m-%d %H:%M:%S"),
        cfg.target.quantity,
        "、".join(cfg.viewers),
        effective_retry_ms(cfg),
    )

    # 平台注册表与 selectors：skeleton 平台在这里拦截
    try:
        registry = load_platform_registry()
        selectors = load_selectors(cfg.platform)
    except ConfigError as exc:
        logger.error("加载平台/控件失败：%s", exc)
        return EXIT_OTHER
    logger.info("控件表：%s", selectors.describe())

    if cfg.platform_info.status == "skeleton":
        logger.warning("骨架平台结构检查：注册表与 selectors 文件结构正常（不验证详情页）")
        logger.error(SKELETON_HINT)
        logger.result("PRECHECK_FAIL 平台 %s 仅骨架，已拦截", cfg.platform)
        return EXIT_PRECHECK

    if not cfg.platform_info.package:
        logger.warning("平台 %s 的包名尚未确认，precheck 会跳过装机检查", cfg.platform)

    device = Device(cfg.device.serial)
    try:
        device.connect()
    except DeviceError as exc:
        logger.error("设备连接失败：%s", exc)
        logger.result("DEVICE_ERROR 无法连接设备")
        return EXIT_PRECHECK

    driver = Driver(device, selectors, logger)

    try:
        ensure_precheck(device, driver, cfg, logger)
    except PrecheckError as exc:
        logger.error("自检未通过：\n%s", exc)
        logger.result("PRECHECK_FAIL 自检未通过，已退出")
        return EXIT_PRECHECK
    except DeviceError as exc:
        logger.error("自检期间设备异常：%s", exc)
        return EXIT_PRECHECK

    if args.precheck_only:
        logger.info("--precheck-only：自检通过，退出")
        return EXIT_OK

    if cfg.human.launch_scrcpy:
        try_launch_scrcpy(logger)

    flow = Flow(driver, cfg, logger)

    # 从自检之后的每一步都共用同一套异常映射，保证退出码一致
    try:
        if args.leak_only:
            return run_leak_then_flow(driver, cfg, flow, logger)

        flow.ensure_ready()

        if not args.now:
            scheduler = Scheduler(cfg, logger)
            scheduler.sync_ntp()
            scheduler.wait_until_sale(on_preheat=flow.preheat, connect_check=device.is_connected)
        else:
            logger.info("--now：忽略开票时间，立即开始")

        flow.run()
        logger.result("SUCCESS 已到待付款页，请立即手动付款")
        return EXIT_OK
    except TakeoverRequired as exc:
        slider_resumes = 0
        while exc.reason == "slider" and slider_resumes < 3:
            slider_resumes += 1
            logger.result("TAKEOVER %s", exc.reason)
            wait_human(driver, exc.reason, logger, cfg.human.beep)
            try:
                flow.resume_after_slider()
                logger.result("SUCCESS 已到待付款页，请立即手动付款")
                return EXIT_OK
            except TakeoverRequired as next_exc:
                exc = next_exc
            except SoldOutError as inner_sold:
                logger.result("SOLD_OUT %s", inner_sold)
                return EXIT_SOLD_OUT
        logger.result("TAKEOVER %s", exc.reason)
        wait_human(driver, exc.reason, logger, cfg.human.beep)
        logger.result("TAKEOVER_DONE 人工接管结束（%s）", exc.reason)
        return EXIT_OK
    except PrecheckError as exc:
        logger.error("%s", exc)
        logger.result("PRECHECK_FAIL 自检未通过，已退出")
        return EXIT_PRECHECK
    except SoldOutError as exc:
        logger.result("SOLD_OUT %s", exc)
        if args.auto_leak or ask_yes_no("转入捡漏模式？[y/N] "):
            try:
                return run_leak_then_flow(driver, cfg, flow, logger)
            except TakeoverRequired as inner:
                logger.result("TAKEOVER %s", inner.reason)
                wait_human(driver, inner.reason, logger, cfg.human.beep)
                logger.result("TAKEOVER_DONE 人工接管结束（%s）", inner.reason)
                return EXIT_OK
            except RiskControlError as inner:
                logger.result("RISK_STOP %s", inner)
                return EXIT_RISK
        return EXIT_SOLD_OUT
    except TakeoverRequired as exc:
        logger.result("TAKEOVER %s", exc.reason)
        wait_human(driver, exc.reason, logger, cfg.human.beep)
        logger.result("TAKEOVER_DONE 人工接管结束（%s）", exc.reason)
        return EXIT_OK
    except RiskControlError as exc:
        logger.result("RISK_STOP %s", exc)
        return EXIT_RISK
    except DeviceError as exc:
        logger.error("设备异常：%s", exc)
        return EXIT_PRECHECK
    except KeyboardInterrupt:
        logger.result("INTERRUPTED 用户中断（Ctrl+C）")
        return EXIT_OTHER
    except TicketBotError as exc:
        logger.error("业务异常：%s", exc)
        return EXIT_OTHER
    except Exception as exc:  # 兜底：记录完整堆栈后按"其他异常"退出
        import traceback

        logger.error("未预期异常：%s\n%s", exc, traceback.format_exc())
        return EXIT_OTHER


if __name__ == "__main__":
    sys.exit(main())
