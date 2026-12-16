"""自检：设备、App、详情页、配置、场次票档文字、校时、常亮、网络提醒，逐项 PASS/WARN/FAIL。"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from core.config_loader import ShowConfig
from core.errors import PrecheckError
from core.scheduler import Scheduler

PASS = "PASS"
WARN = "WARN"
FAIL = "FAIL"


@dataclass
class CheckResult:
    """一项自检结果。"""

    index: int
    name: str
    status: str
    message: str

    def line(self) -> str:
        return f"[{self.status}] {self.index}. {self.name} — {self.message}"


@dataclass
class PrecheckResult:
    """全部自检结果汇总。"""

    results: list[CheckResult] = field(default_factory=list)

    @property
    def failed(self) -> list[CheckResult]:
        return [item for item in self.results if item.status == FAIL]

    @property
    def warned(self) -> list[CheckResult]:
        return [item for item in self.results if item.status == WARN]

    def lines(self) -> list[str]:
        return [item.line() for item in self.results]

    def summary(self) -> str:
        return (
            f"自检完成：{len(self.results)} 项，"
            f"FAIL {len(self.failed)} 项，WARN {len(self.warned)} 项"
        )


class _Collector:
    def __init__(self) -> None:
        self.items: list[CheckResult] = []

    def add(self, name: str, status: str, message: str) -> None:
        self.items.append(CheckResult(len(self.items) + 1, name, status, message))


def run_precheck(
    device,
    driver,
    cfg: ShowConfig,
    logger: logging.Logger,
    *,
    sync_ntp: bool = True,
) -> PrecheckResult:
    """逐项自检，返回结果；不主动抛异常，由调用方决定是否 raise PrecheckError。

    参数:
        device: Device 实例（或同接口替身）。
        driver: Driver 实例（或 FakeDriver）。
        cfg: ShowConfig。
        logger: 日志器。
    """
    box = _Collector()
    package = cfg.platform_info.package

    # 1 设备已连接
    connected = True
    try:
        if hasattr(device, "is_connected"):
            connected = bool(device.is_connected())
    except Exception as exc:
        connected = False
        logger.warning("连接检查异常：%s", exc)
    if connected:
        box.add("设备已连接", PASS, f"serial={getattr(device, 'serial', '') or '(默认)'}")
    else:
        box.add(
            "设备已连接",
            FAIL,
            "设备不在线：检查 USB 线/USB 调试授权，在手机上点「允许 USB 调试」，并运行 adb devices 确认",
        )
        return _finish(box, logger)

    # 2 App 已安装
    if not package:
        box.add(
            "平台 App 已安装",
            WARN,
            f"平台 {cfg.platform!r} 的包名尚未在 selectors/platforms.yaml 中确认（留空），跳过装机检查",
        )
    else:
        try:
            installed = device.is_app_installed(package)
        except Exception as exc:
            installed = False
            logger.warning("读取应用列表异常：%s", exc)
        if installed:
            box.add("平台 App 已安装", PASS, package)
        else:
            box.add(
                "平台 App 已安装",
                FAIL,
                f"未检测到 {package}；未安装或包名不对，去真机确认包名后改 selectors/platforms.yaml",
            )

    # 3 停在详情页
    keyword = cfg.show.keyword
    try:
        texts = device.current_texts()
    except Exception as exc:
        texts = []
        logger.warning("读取当前页文本失败：%s", exc)
    detail_check = f"{cfg.platform_info.display_name}停在目标演出详情页"
    if any(keyword in text for text in texts):
        box.add(detail_check, PASS, f"关键字「{keyword}」已出现")
    elif cfg.platform == "damai" and getattr(cfg.show, "item_id", ""):
        pulled = False
        try:
            from core.web_lookup import open_damai_item_on_device, wait_damai_detail_ready

            serial = getattr(device, "serial", "")
            if open_damai_item_on_device(cfg.show.item_id, serial):
                wait_damai_detail_ready(serial, timeout_s=4.0)
                texts = device.current_texts()
                pulled = any(keyword in text for text in texts)
        except Exception as exc:
            logger.warning("自动拉回详情页失败：%s", exc)
        if pulled:
            box.add(detail_check, PASS, f"已自动拉回目标演出详情页（关键字「{keyword}」已出现）")
        else:
            box.add(detail_check, FAIL, f"当前页未出现关键字「{keyword}」；请手动打开目标演出详情页再跑")
    else:
        box.add(detail_check, FAIL, f"当前页未出现关键字「{keyword}」；请手动打开目标演出详情页再跑")

    # 4 观演人配置
    if cfg.viewers and len(cfg.viewers) == cfg.target.quantity:
        box.add(
            "观演人配置一致",
            PASS,
            f"{len(cfg.viewers)} 人：{'、'.join(cfg.viewers)}（请与 {cfg.platform_info.display_name} App 内实名观演人逐字核对）",
        )
    else:
        box.add("观演人配置一致", FAIL, "观演人数量与购票数量不一致（ConfigLoader 应已拦截，请检查配置）")

    # 5 场次/票档文字可见（找不到只 WARN；零 OCR 序号模式直接 PASS）
    session_indices = list(getattr(cfg.target, "session_indices", []) or [])
    price_indices = list(getattr(cfg.target, "price_indices", []) or [])
    if session_indices or price_indices:
        box.add(
            "场次/票档配置",
            PASS,
            f"已启用零 OCR 序号定位（场次 {session_indices or '文字'}，票档 {price_indices or '文字'}）",
        )
    else:
        session_hits = [s for s in cfg.target.sessions if any(s in t for t in texts)]
        price_hits = [p for p in cfg.target.prices if any(p in t for t in texts)]
        if session_hits or price_hits:
            box.add(
                "场次/票档文字可见",
                PASS,
                f"场次命中 {len(session_hits)} 个、票档命中 {len(price_hits)} 个",
            )
        else:
            box.add(
                "场次/票档文字可见",
                WARN,
                "当前详情页看不到配置里的场次/票档文字（未开售时可能收起），开票前请手动展开一次购票页确认文字写法",
            )

    # 6 时间同步
    try:
        scheduler = Scheduler(cfg, logger, sync_ntp=sync_ntp)
        offset = scheduler.sync_ntp()
        if offset is None:
            box.add("时间同步", WARN, "NTP 校时失败，使用本机时间；请确认手机自动时间与电脑时间准确")
        elif abs(offset) < 2.0:
            box.add("时间同步", PASS, f"偏差 {offset:+.3f} 秒")
        else:
            box.add("时间同步", WARN, f"偏差 {offset:+.3f} 秒偏大，请校准系统时间/手机自动时间")
    except Exception as exc:
        box.add("时间同步", WARN, f"校时异常：{exc}；使用本机时间")

    # 7 屏幕常亮
    try:
        ok = device.keep_awake() if hasattr(device, "keep_awake") else False
    except Exception as exc:
        ok = False
        logger.warning("设置常亮异常：%s", exc)
    if ok:
        box.add("屏幕常亮", PASS, "已尝试设置 stay awake")
    else:
        box.add("屏幕常亮", WARN, "无法自动设置常亮，请手动去设置里开常亮/延长息屏")

    # 8 网络提醒
    box.add("网络提醒", PASS, "请关闭代理/VPN，使用 5G 或家庭 WiFi；同号同 IP 低频最稳妥")

    return _finish(box, logger)


def _finish(box: _Collector, logger: logging.Logger) -> PrecheckResult:
    result = PrecheckResult(results=box.items)
    for item in result.results:
        if item.status == FAIL:
            logger.error(item.line())
        elif item.status == WARN:
            logger.warning(item.line())
        else:
            logger.info(item.line())
    logger.info(result.summary())
    return result


def ensure_precheck(device, driver, cfg: ShowConfig, logger: logging.Logger) -> PrecheckResult:
    """跑自检并在有 FAIL 时抛出 PrecheckError（携带完整清单）。"""
    result = run_precheck(device, driver, cfg, logger)
    if result.failed:
        lines = "\n".join(result.lines())
        raise PrecheckError(f"自检未通过：\n{lines}", results=result.results)
    return result
