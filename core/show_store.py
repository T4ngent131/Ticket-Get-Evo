"""内置场次存储：把场次配置保存在用户数据目录（%APPDATA%\\TicketBot\\shows），
对 GUI 用户隐藏 .yaml 文件名，并通过 load_config() 复用全部业务与安全红线校验。
"""

from __future__ import annotations

import json
import os
import re
import sys
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

from core.config_loader import ShowConfig, load_config, sale_timezone
from core.errors import ConfigError

DEMO_FILENAME = "_demo_builtin.yaml"

BUILTIN_DEMO_DATA: dict[str, Any] = {
    "platform": "damai",
    "show": {
        "name": "示例歌手巡演-广州站",
        "keyword": "示例歌手",
        "sale_time": "2026-01-01 12:00:00",
    },
    "target": {
        "sessions": ["2026-01-10 周六 19:30", "2026-01-11 周日 19:30"],
        "prices": ["680", "580"],
        "quantity": 2,
        "fallback": False,
    },
    "viewers": ["张三", "李四"],
    "seat": {"mode": "no_seat"},
    "strategy": {
        "preheat_seconds": 60,
        "early_ms": 200,
        "retry_interval_ms": 400,
        "retry_timeout_s": 90,
        "leak_interval_s": 3,
        "leak_duration_min": 30,
        "leak_refresh": "pull",
    },
    "human": {"beep": True, "launch_scrcpy": False},
    "device": {"serial": ""},
}


def user_shows_dir() -> Path:
    """返回软件内部场次存储目录（默认 %APPDATA%\\TicketBot\\shows，支持 TICKETBOT_SHOWS_DIR 覆盖）。"""
    override = os.environ.get("TICKETBOT_SHOWS_DIR", "").strip()
    if override:
        base = Path(override)
    elif sys.platform.startswith("win"):
        appdata = os.environ.get("APPDATA", "").strip()
        base = (Path(appdata) / "TicketBot" / "shows") if appdata else (Path.home() / "TicketBot" / "shows")
    else:
        base = Path.home() / ".ticketbot" / "shows"
    base.mkdir(parents=True, exist_ok=True)
    return base


@dataclass
class ShowEntry:
    """GUI 下拉框中的一条场次记录。"""

    path: Path
    display_name: str
    cfg: ShowConfig | None = None
    is_demo: bool = False
    error: str = ""


def split_items(text: str) -> list[str]:
    """把逗号/顿号/换行分隔的文本拆成去空列表。"""
    parts = re.split(r"[,，、\r\n]+", text or "")
    return [item.strip() for item in parts if item.strip()]


def parse_index_items(text: str, label: str = "序号") -> list[int]:
    """把逗号/顿号/空格分隔的 1-based 序号拆成去重正整数列表。"""
    raw = (text or "").strip()
    if not raw:
        return []
    parts = re.split(r"[,，、\s\r\n]+", raw)
    out: list[int] = []
    seen: set[int] = set()
    for part in parts:
        if not part:
            continue
        try:
            val = int(part)
        except ValueError as exc:
            raise ConfigError(f"{label}必须是正整数（如 1, 2），当前包含 {part!r}") from exc
        if val < 1:
            raise ConfigError(f"{label}必须 >= 1，当前包含 {val}")
        if val not in seen:
            seen.add(val)
            out.append(val)
    return out


def _as_int_field(value: Any, label: str) -> int:
    try:
        return int(str(value).strip())
    except ValueError as exc:
        raise ConfigError(f"{label} 必须是整数，当前为 {value!r}") from exc


def _as_float_field(value: Any, label: str) -> float:
    try:
        return float(str(value).strip())
    except ValueError as exc:
        raise ConfigError(f"{label} 必须是数字，当前为 {value!r}") from exc


def form_to_config_dict(form: dict[str, Any]) -> dict[str, Any]:
    """把表单输入字典转换为标准场次配置 dict。"""
    session_indices = parse_index_items(str(form.get("session_indices", "")), "场次序号")
    price_indices = parse_index_items(str(form.get("price_indices", "")), "票档序号")
    sessions = split_items(str(form.get("sessions", "")))
    if not sessions and session_indices:
        sessions = [f"第{i}场" for i in session_indices]
    prices = split_items(str(form.get("prices", "")))
    if not prices and price_indices:
        prices = [f"第{i}档" for i in price_indices]
    viewers = split_items(str(form.get("viewers", "")))
    quantity = _as_int_field(form.get("quantity", 1), "购票张数")

    target_dict: dict[str, Any] = {
        "sessions": sessions,
        "prices": prices,
        "quantity": quantity,
        "fallback": bool(form.get("fallback", False)),
    }
    if session_indices:
        target_dict["session_indices"] = session_indices
    if price_indices:
        target_dict["price_indices"] = price_indices

    show_dict: dict[str, Any] = {
        "name": str(form.get("show_name", "")).strip(),
        "keyword": str(form.get("keyword", "")).strip(),
        "sale_time": str(form.get("sale_time", "")).strip(),
    }
    item_id = str(form.get("item_id", "")).strip()
    if item_id:
        show_dict["item_id"] = item_id

    return {
        "platform": str(form.get("platform", "damai")).strip(),
        "show": show_dict,
        "target": target_dict,
        "viewers": viewers,
        "seat": {
            "mode": str(form.get("seat_mode", "no_seat")).strip() or "no_seat",
        },
        "strategy": {
            "preheat_seconds": _as_int_field(form.get("preheat_seconds", 60), "预热秒数"),
            "early_ms": _as_int_field(form.get("early_ms", 200), "提前触发毫秒"),
            "retry_interval_ms": _as_int_field(form.get("retry_interval_ms", 400), "重试间隔"),
            "retry_timeout_s": _as_int_field(form.get("retry_timeout_s", 90), "重试超时"),
            "leak_interval_s": _as_float_field(form.get("leak_interval_s", 3.0), "捡漏间隔"),
            "leak_duration_min": _as_int_field(form.get("leak_duration_min", 30), "捡漏时长"),
            "leak_refresh": str(form.get("leak_refresh", "pull")).strip() or "pull",
        },
        "human": {
            "beep": bool(form.get("beep", True)),
            "launch_scrcpy": bool(form.get("launch_scrcpy", False)),
        },
        "device": {
            "serial": str(form.get("serial", "")).strip(),
        },
    }


def config_to_form_dict(cfg: ShowConfig | None = None) -> dict[str, Any]:
    """把 ShowConfig 还原为表单默认值；None 时生成新建场次的默认表单。"""
    if cfg is None:
        tomorrow = (datetime.now(tz=sale_timezone()) + timedelta(days=1)).replace(
            hour=12, minute=0, second=0, microsecond=0
        )
        return {
            "platform": "damai",
            "show_name": "",
            "keyword": "",
            "sale_time": tomorrow.strftime("%Y-%m-%d %H:%M:%S"),
            "sessions": "",
            "prices": "",
            "session_indices": "",
            "price_indices": "",
            "quantity": 1,
            "viewers": "",
            "fallback": False,
            "seat_mode": "no_seat",
            "preheat_seconds": 60,
            "early_ms": 200,
            "retry_interval_ms": 400,
            "retry_timeout_s": 90,
            "leak_interval_s": 3.0,
            "leak_duration_min": 30,
            "leak_refresh": "pull",
            "beep": True,
            "launch_scrcpy": False,
            "serial": "",
        }
    return {
        "platform": cfg.platform,
        "show_name": cfg.show.name,
        "keyword": cfg.show.keyword,
        "sale_time": cfg.show.sale_time.strftime("%Y-%m-%d %H:%M:%S"),
        "item_id": getattr(cfg.show, "item_id", ""),
        "sessions": ", ".join(cfg.target.sessions),
        "prices": ", ".join(cfg.target.prices),
        "session_indices": ", ".join(str(i) for i in getattr(cfg.target, "session_indices", [])),
        "price_indices": ", ".join(str(i) for i in getattr(cfg.target, "price_indices", [])),
        "quantity": cfg.target.quantity,
        "viewers": ", ".join(cfg.viewers),
        "fallback": cfg.target.fallback,
        "seat_mode": cfg.seat.mode,
        "preheat_seconds": cfg.strategy.preheat_seconds,
        "early_ms": cfg.strategy.early_ms,
        "retry_interval_ms": cfg.strategy.retry_interval_ms,
        "retry_timeout_s": cfg.strategy.retry_timeout_s,
        "leak_interval_s": cfg.strategy.leak_interval_s,
        "leak_duration_min": cfg.strategy.leak_duration_min,
        "leak_refresh": getattr(cfg.strategy, "leak_refresh", "pull"),
        "beep": cfg.human.beep,
        "launch_scrcpy": cfg.human.launch_scrcpy,
        "serial": cfg.device.serial,
    }


class ShowStore:
    """管理软件内部存储的场次配置。"""

    def __init__(self, directory: Path | None = None) -> None:
        self.directory = Path(directory) if directory is not None else user_shows_dir()
        self.directory.mkdir(parents=True, exist_ok=True)

    def entry_from_path(self, path: Path, *, is_demo: bool = False) -> ShowEntry:
        try:
            cfg = load_config(path)
            name = f"演示场次 · {cfg.show.name}" if is_demo else cfg.show.name
            return ShowEntry(path=path, display_name=name, cfg=cfg, is_demo=is_demo)
        except ConfigError as exc:
            return ShowEntry(path=path, display_name="未命名场次（配置有误）", cfg=None, is_demo=is_demo, error=str(exc))

    def list_shows(self) -> list[ShowEntry]:
        if not self.directory.is_dir():
            return []
        entries: list[ShowEntry] = []
        for path in sorted(self.directory.glob("*.yaml")):
            if path.name.startswith("_demo_"):
                continue
            entries.append(self.entry_from_path(path))
        return entries

    def ensure_demo_entry(self) -> ShowEntry:
        demo_path = self.directory / DEMO_FILENAME
        text = yaml.safe_dump(BUILTIN_DEMO_DATA, allow_unicode=True, sort_keys=False)
        demo_path.write_text(text, encoding="utf-8")
        return self.entry_from_path(demo_path, is_demo=True)

    def save_show(self, raw_data: dict[str, Any], *, existing_path: Path | None = None) -> ShowEntry:
        text = yaml.safe_dump(raw_data, allow_unicode=True, sort_keys=False)
        probe = self.directory / f".tmp_{uuid.uuid4().hex[:8]}.yaml"
        try:
            probe.write_text(text, encoding="utf-8")
            cfg = load_config(probe)
        finally:
            probe.unlink(missing_ok=True)

        target = existing_path if existing_path is not None else (self.directory / f"show_{uuid.uuid4().hex[:8]}.yaml")
        target.write_text(text, encoding="utf-8")
        add_saved_viewers(cfg.viewers, self.directory)
        return ShowEntry(path=target, display_name=cfg.show.name, cfg=cfg, is_demo=False)

    def delete_show(self, path: Path) -> None:
        if path.is_file():
            path.unlink()


def viewers_library_path(directory: Path | None = None) -> Path:
    base = Path(directory) if directory is not None else user_shows_dir()
    base.mkdir(parents=True, exist_ok=True)
    return base.parent / "viewers.json" if base.name == "shows" else base / "viewers.json"


def sanitize_viewer_names(names: list[str]) -> list[str]:
    """过滤历史误存的 UI 词/城市站名，保留真实观演人姓名。"""
    from core.page_extractor import _UI_NOISE, _VIEWER_BAD_SUFFIXES, _VIEWER_NOISE

    seen: set[str] = set()
    out: list[str] = []
    for raw in names:
        name = str(raw).strip()
        if not name or name in seen:
            continue
        if name in _UI_NOISE or name in _VIEWER_NOISE:
            continue
        if any(name.endswith(sfx) for sfx in _VIEWER_BAD_SUFFIXES) and len(name) <= 4:
            continue
        seen.add(name)
        out.append(name)
    return out


def load_saved_viewers(directory: Path | None = None) -> list[str]:
    path = viewers_library_path(directory)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            raw = [str(x).strip() for x in data if str(x).strip()]
            cleaned = sanitize_viewer_names(raw)
            if cleaned != raw:
                save_saved_viewers(cleaned, directory)
            return cleaned
    except Exception:
        pass
    return []


def save_saved_viewers(viewers: list[str], directory: Path | None = None) -> None:
    path = viewers_library_path(directory)
    cleaned = sanitize_viewer_names(viewers)
    path.write_text(json.dumps(cleaned, ensure_ascii=False, indent=2), encoding="utf-8")


def add_saved_viewers(names: list[str], directory: Path | None = None) -> list[str]:
    current = load_saved_viewers(directory)
    merged = list(current)
    for n in names:
        cleaned = str(n).strip()
        if cleaned and cleaned not in merged:
            merged.append(cleaned)
    final = sanitize_viewer_names(merged)
    save_saved_viewers(final, directory)
    return final
