"""场次配置加载与校验：把 config/shows/*.yaml 读成带默认值、已完成钳制的 ShowConfig。"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

from core.errors import ConfigError
from core.selectors import PlatformInfo, load_platform_registry

TZ_NAME = "Asia/Shanghai"

# 安全红线里的硬下限/硬区间，见需求文档 §0/§5.1
RETRY_MIN_MS = 300
RETRY_MAX_MS = 2000
EARLY_MS_MIN = 0
EARLY_MS_MAX = 500
LEAK_MIN_S = 2.0
PREHEAT_RANGE = (10, 600)
RETRY_TIMEOUT_RANGE = (10, 600)
LEAK_DURATION_RANGE = (1, 240)
SEAT_MODES = ("no_seat", "manual")
LEAK_REFRESH_MODES = ("none", "pull")
QUANTITY_RANGE = (1, 4)

DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def sale_timezone() -> timezone:
    """返回 Asia/Shanghai 时区；没有 tzdata 时退化为固定的 UTC+8。"""
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(TZ_NAME)  # type: ignore[return-value]
    except Exception:
        return timezone(timedelta(hours=8), TZ_NAME)


@dataclass(frozen=True)
class ShowSection:
    name: str
    keyword: str
    sale_time: datetime
    item_id: str = ""


@dataclass(frozen=True)
class TargetSection:
    sessions: list[str]
    prices: list[str]
    quantity: int
    fallback: bool = False
    session_indices: list[int] = field(default_factory=list)
    price_indices: list[int] = field(default_factory=list)


@dataclass(frozen=True)
class SeatSection:
    mode: str = "no_seat"


@dataclass(frozen=True)
class StrategySection:
    preheat_seconds: int = 60
    early_ms: int = 200
    retry_interval_ms: int = 400
    retry_timeout_s: int = 90
    leak_interval_s: float = 3.0
    leak_duration_min: int = 30
    leak_refresh: str = "pull"


@dataclass(frozen=True)
class HumanSection:
    beep: bool = True
    launch_scrcpy: bool = False


@dataclass(frozen=True)
class DeviceSection:
    serial: str = ""


@dataclass(frozen=True)
class ShowConfig:
    """一份场次配置的完整运行参数。"""

    platform: str
    platform_info: PlatformInfo
    show: ShowSection
    target: TargetSection
    viewers: list[str]
    seat: SeatSection = field(default_factory=SeatSection)
    strategy: StrategySection = field(default_factory=StrategySection)
    human: HumanSection = field(default_factory=HumanSection)
    device: DeviceSection = field(default_factory=DeviceSection)
    platform_extra: dict[str, Any] = field(default_factory=dict)
    source_path: Path = field(default_factory=Path)

    @property
    def flow_profile(self) -> str:
        return self.platform_info.flow_profile


def _mapping(raw: dict, key: str, required: bool = True) -> dict:
    value = raw.get(key)
    if value is None:
        if required:
            raise ConfigError(f"缺少必填字段 {key}")
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"字段 {key} 必须是映射，当前为 {type(value).__name__}")
    return value


def _as_str(value: Any, path: str, default: str | None = None) -> str:
    if value is None:
        if default is None:
            raise ConfigError(f"缺少必填字段 {path}")
        return default
    if not isinstance(value, str):
        raise ConfigError(f"字段 {path} 必须是字符串，当前为 {type(value).__name__}")
    text = value.strip()
    if not text and default is None:
        raise ConfigError(f"字段 {path} 不能为空")
    return text or (default or "")


def _as_int(value: Any, path: str, default: int | None = None) -> int:
    if value is None:
        if default is None:
            raise ConfigError(f"缺少必填字段 {path}")
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"字段 {path} 必须是整数，当前为 {value!r}")
    return int(value)


def _as_float(value: Any, path: str, default: float | None = None) -> float:
    if value is None:
        if default is None:
            raise ConfigError(f"缺少必填字段 {path}")
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"字段 {path} 必须是数字，当前为 {value!r}")
    return float(value)


def _as_bool(value: Any, path: str, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "yes", "y", "1", "on"):
            return True
        if lowered in ("false", "no", "n", "0", "off"):
            return False
    raise ConfigError(f"字段 {path} 必须是布尔值，当前为 {value!r}")


def _as_str_list(value: Any, path: str) -> list[str]:
    if not isinstance(value, list) or not value:
        raise ConfigError(f"字段 {path} 必须是非空列表，当前为 {value!r}")
    result: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            raise ConfigError(f"字段 {path}[{index}] 必须是非空字符串，当前为 {item!r}")
        result.append(item.strip())
    return result


def _as_index_list(value: Any, path: str) -> list[int]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ConfigError(f"字段 {path} 必须是整数列表，当前为 {value!r}")
    out: list[int] = []
    seen: set[int] = set()
    for index, item in enumerate(value):
        if isinstance(item, bool) or not isinstance(item, int) or item < 1:
            raise ConfigError(f"字段 {path}[{index}] 必须是 >= 1 的正整数，当前为 {item!r}")
        if item not in seen:
            seen.add(item)
            out.append(int(item))
    return out


def _check_range(value: int, low: int, high: int, path: str) -> int:
    if value < low or value > high:
        raise ConfigError(f"字段 {path} 必须在 {low}-{high} 之间，当前为 {value}")
    return value


def _clamp(value: float, low: float, high: float, path: str, log: logging.Logger) -> float:
    if value < low:
        log.warning("字段 %s=%s 低于下限，已按 %s 执行（安全红线，不可关闭）", path, value, low)
        return low
    if value > high:
        log.warning("字段 %s=%s 高于上限，已按 %s 执行", path, value, high)
        return high
    return value


def effective_retry_ms(config: ShowConfig) -> int:
    """真实执行时再一次兜底钳制重试间隔，保证任何配置都 >= 300ms。"""
    return max(RETRY_MIN_MS, min(RETRY_MAX_MS, int(config.strategy.retry_interval_ms)))


def load_config(path: str | Path, logger: logging.Logger | None = None) -> ShowConfig:
    """加载并校验一份场次配置。

    参数:
        path: config/shows/*.yaml 路径。
        logger: 可选日志器，用于输出钳制/过期等 warning。
    返回:
        ShowConfig。
    异常:
        ConfigError: 文件不存在、YAML 语法错误、缺字段、人数不一致、平台未注册等。
    """
    log = logger or logging.getLogger("ticketbot.config")
    source = Path(path)
    if not source.is_file():
        raise ConfigError(f"配置文件不存在: {source}")
    try:
        raw = yaml.safe_load(source.read_text(encoding="utf-8"))
    except UnicodeDecodeError as exc:
        raise ConfigError(f"配置文件不是 UTF-8 编码: {source}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"配置文件 YAML 语法错误 {source}: {exc}") from exc
    except OSError as exc:
        raise ConfigError(f"配置文件读取失败 {source}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"配置文件 {source} 顶层必须是一个 YAML 映射")

    platform_id = _as_str(raw.get("platform"), "platform")
    registry = load_platform_registry()
    platform_info = registry.get(platform_id)

    show_raw = _mapping(raw, "show")
    name = _as_str(show_raw.get("name"), "show.name")
    keyword = _as_str(show_raw.get("keyword"), "show.keyword")
    sale_text = _as_str(show_raw.get("sale_time"), "show.sale_time")
    item_id = _as_str(show_raw.get("item_id"), "show.item_id", default="")
    try:
        naive = datetime.strptime(sale_text, DATE_FORMAT)
    except ValueError as exc:
        raise ConfigError(
            f"字段 show.sale_time 必须是 {DATE_FORMAT} 格式（例如 2026-01-01 12:00:00），当前为 {sale_text!r}"
        ) from exc
    sale_time = naive.replace(tzinfo=sale_timezone())
    if sale_time < datetime.now(tz=sale_timezone()):
        log.warning("开票时间 %s 已过，将进入补跑/捡漏模式（不拦截）", sale_text)

    target_raw = _mapping(raw, "target")
    sessions = _as_str_list(target_raw.get("sessions"), "target.sessions")
    prices = _as_str_list(target_raw.get("prices"), "target.prices")
    quantity = _as_int(target_raw.get("quantity"), "target.quantity")
    low, high = QUANTITY_RANGE
    if quantity < low or quantity > high:
        raise ConfigError(f"字段 target.quantity 必须在 {low}-{high} 之间，当前为 {quantity}")
    fallback = _as_bool(target_raw.get("fallback"), "target.fallback", False)
    session_indices = _as_index_list(target_raw.get("session_indices"), "target.session_indices")
    price_indices = _as_index_list(target_raw.get("price_indices"), "target.price_indices")

    viewers = _as_str_list(raw.get("viewers"), "viewers")
    if quantity != len(viewers):
        raise ConfigError(
            f"字段 target.quantity={quantity} 与 viewers 人数 {len(viewers)} 不一致；"
            "人数对不上会提交错单，已拒绝加载"
        )

    seat_raw = _mapping(raw, "seat", required=False)
    default_mode = "manual" if platform_info.flow_profile == "seat_first" else "no_seat"
    seat_mode = _as_str(seat_raw.get("mode"), "seat.mode", default=default_mode)
    if seat_mode not in SEAT_MODES:
        raise ConfigError(f"字段 seat.mode 只能是 {'/'.join(SEAT_MODES)}，当前为 {seat_mode!r}")

    strategy_raw = _mapping(raw, "strategy", required=False)
    preheat = _as_int(strategy_raw.get("preheat_seconds"), "strategy.preheat_seconds", 60)
    _check_range(preheat, *PREHEAT_RANGE, path="strategy.preheat_seconds")
    early_raw = _as_int(strategy_raw.get("early_ms"), "strategy.early_ms", 200)
    early = int(_clamp(early_raw, EARLY_MS_MIN, EARLY_MS_MAX, "strategy.early_ms", log))
    retry_raw = _as_int(strategy_raw.get("retry_interval_ms"), "strategy.retry_interval_ms", 400)
    retry = int(_clamp(retry_raw, RETRY_MIN_MS, RETRY_MAX_MS, "strategy.retry_interval_ms", log))
    retry_timeout = _as_int(strategy_raw.get("retry_timeout_s"), "strategy.retry_timeout_s", 90)
    _check_range(retry_timeout, *RETRY_TIMEOUT_RANGE, path="strategy.retry_timeout_s")
    leak_interval_raw = _as_float(strategy_raw.get("leak_interval_s"), "strategy.leak_interval_s", 3.0)
    leak_interval = _clamp(leak_interval_raw, LEAK_MIN_S, 86400.0, "strategy.leak_interval_s", log)
    leak_duration = _as_int(strategy_raw.get("leak_duration_min"), "strategy.leak_duration_min", 30)
    _check_range(leak_duration, *LEAK_DURATION_RANGE, path="strategy.leak_duration_min")
    leak_refresh = _as_str(strategy_raw.get("leak_refresh"), "strategy.leak_refresh", default="pull")
    if leak_refresh not in LEAK_REFRESH_MODES:
        raise ConfigError(f"字段 strategy.leak_refresh 只能是 {'/'.join(LEAK_REFRESH_MODES)}，当前为 {leak_refresh!r}")

    human_raw = _mapping(raw, "human", required=False)
    beep = _as_bool(human_raw.get("beep"), "human.beep", True)
    launch_scrcpy = _as_bool(human_raw.get("launch_scrcpy"), "human.launch_scrcpy", False)

    device_raw = _mapping(raw, "device", required=False)
    if "package" in device_raw:
        log.warning("device.package 已废弃：包名改由 selectors/platforms.yaml 按 platform 提供，本次忽略该字段")
    serial = _as_str(device_raw.get("serial"), "device.serial", default="")

    platform_extra = raw.get("platform_extra") or {}
    if not isinstance(platform_extra, dict):
        raise ConfigError("字段 platform_extra 必须是映射")

    return ShowConfig(
        platform=platform_id,
        platform_info=platform_info,
        show=ShowSection(name=name, keyword=keyword, sale_time=sale_time, item_id=item_id),
        target=TargetSection(
            sessions=sessions,
            prices=prices,
            quantity=quantity,
            fallback=fallback,
            session_indices=session_indices,
            price_indices=price_indices,
        ),
        viewers=viewers,
        seat=SeatSection(mode=seat_mode),
        strategy=StrategySection(
            preheat_seconds=preheat,
            early_ms=early,
            retry_interval_ms=retry,
            retry_timeout_s=retry_timeout,
            leak_interval_s=float(leak_interval),
            leak_duration_min=leak_duration,
            leak_refresh=leak_refresh,
        ),
        human=HumanSection(beep=beep, launch_scrcpy=launch_scrcpy),
        device=DeviceSection(serial=serial),
        platform_extra=dict(platform_extra),
        source_path=source,
    )
