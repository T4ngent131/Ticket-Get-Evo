"""统一异常定义：所有业务异常都从 TicketBotError 派生，main 据此映射退出码。"""

from __future__ import annotations

from typing import Any


class TicketBotError(Exception):
    """所有抢票框架异常的基类。"""


class ConfigError(TicketBotError):
    """配置/注册表/selectors 加载或校验失败。

    main 捕获后打印可读信息，退出码 1（配置问题属于"其他异常"）。
    """


class DeviceError(TicketBotError):
    """设备连接失败、连接断开或设备通讯异常。"""


class PrecheckError(TicketBotError):
    """自检未通过：main 捕获后打印完整清单并以退出码 2 结束。

    参数:
        message: 汇总文案（含完整清单）。
        results: CheckResult 列表，便于调用方再次格式化。
    """

    def __init__(self, message: str, results: Any = None) -> None:
        super().__init__(message)
        self.results = results or []


class SoldOutError(TicketBotError):
    """目标场次与票档全部售罄，或首开重试超时，且没有可继续的组合。"""


class RiskControlError(TicketBotError):
    """风控标记累计达到上限（默认 3 次），必须停机。

    参数:
        message: 停机说明。
        count: 累计命中的风控次数。
    """

    def __init__(self, message: str, count: int = 0) -> None:
        super().__init__(message)
        self.count = count


class TakeoverRequired(TicketBotError):
    """流程到达必须由人工接管的位置。

    参数:
        reason: "slider" | "seat" | "payment" | "viewer_confirm"。
        message: 补充说明（会写进日志）。
    """

    REASONS = ("slider", "seat", "payment", "viewer_confirm")

    def __init__(self, reason: str, message: str = "") -> None:
        self.reason = reason
        super().__init__(message or f"需要人工接管: {reason}")
