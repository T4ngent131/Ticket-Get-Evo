"""演练：对已开票的冷门演出跑完整流程，并输出分步计时表（不改变抢票逻辑）。

用法：
    python tools/dry_run.py --config config/shows/xxx.yaml
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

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
from core.logger import setup_logger
from core.precheck import ensure_precheck
from core.selectors import load_selectors
from core.takeover import wait_human


@dataclass
class TimingTable:
    """分步计时表。"""

    rows: list[tuple[str, int, str]] = field(default_factory=list)

    def add(self, state: str, elapsed_ms: int, detail: str = "") -> None:
        self.rows.append((state, elapsed_ms, detail))

    def render(self) -> str:
        width = max([len(row[0]) for row in self.rows] + [10])
        lines = ["", "分步计时表", "-" * (width + 24)]
        lines.append(f"{'状态'.ljust(width)}  {'耗时(ms)':>8}  说明")
        for state, elapsed, detail in self.rows:
            lines.append(f"{state.ljust(width)}  {elapsed:>8}  {detail}")
        click_chain = sum(e for s, e, _ in self.rows if s in (
            "BUYING", "SELECT_SESSION", "SELECT_PRICE", "CONFIRM", "SELECT_VIEWER", "SUBMIT"
        ))
        lines.append("-" * (width + 24))
        lines.append(f"点击链路合计：{click_chain} ms（不含页面加载等待；文档目标 < 3000ms）")
        return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="演练：对已开票演出跑全程并输出分步计时")
    parser.add_argument("--config", required=True, help="场次配置路径")
    args = parser.parse_args(argv)

    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print(f"[配置错误] {exc}", file=sys.stderr)
        return 1

    logger = setup_logger(f"dryrun_{cfg.show.name}")
    logger.info("演练开始：平台 %s / 流程 %s", cfg.platform_info.display_name, cfg.platform_info.flow_profile)
    if cfg.show.sale_time.timestamp() > __import__("time").time():
        logger.warning("该场次尚未开票，演练请用已开票的冷门演出，或确认文字写法后再跑")

    try:
        selectors = load_selectors(cfg.platform)
    except ConfigError as exc:
        logger.error("加载控件表失败：%s", exc)
        return 1

    device = Device(cfg.device.serial)
    try:
        device.connect()
    except DeviceError as exc:
        logger.error("设备连接失败：%s", exc)
        return 2

    driver = Driver(device, selectors, logger)
    try:
        ensure_precheck(device, driver, cfg, logger)
    except PrecheckError as exc:
        logger.error("自检未通过：\n%s", exc)
        return 2

    flow = Flow(driver, cfg, logger)
    table = TimingTable()
    exit_code = 0
    try:
        flow.ensure_ready()
        flow.run()
    except SoldOutError as exc:
        logger.result("SOLD_OUT %s", exc)
        exit_code = 3
    except TakeoverRequired as exc:
        logger.result("TAKEOVER %s", exc.reason)
        wait_human(driver, exc.reason, logger, cfg.human.beep)
        exit_code = 0
    except RiskControlError as exc:
        logger.result("RISK_STOP %s", exc)
        exit_code = 4
    except TicketBotError as exc:
        logger.error("演练中断：%s", exc)
        exit_code = 1

    for step in flow.steps:
        table.add(step.state, step.elapsed_ms, step.detail)
    print(table.render())
    logger.info("演练结束，退出码 %d；日志：%s", exit_code, logger.log_file)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
