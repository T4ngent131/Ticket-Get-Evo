"""控件定位表：读取 selectors/platforms.yaml 平台注册表，并按平台加载 selectors/*.yaml。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

import yaml

from core.errors import ConfigError
from core.paths import resolve_resource


def default_selectors_dir() -> Path:
    """返回 selectors 目录（优先 exe 旁可写目录，回退内置资源）。"""
    return resolve_resource("selectors")


@dataclass(frozen=True)
class PlatformInfo:
    """平台注册表里的一条记录。"""

    id: str
    display_name: str
    package: str
    selectors_file: str
    flow_profile: str
    status: str


@dataclass(frozen=True)
class PlatformRegistry:
    """全部已注册平台。"""

    platforms: dict[str, PlatformInfo]

    def get(self, platform_id: str) -> PlatformInfo:
        """按平台 id 取注册信息，未注册时抛出带可选列表的 ConfigError。"""
        info = self.platforms.get(platform_id)
        if info is None:
            raise ConfigError(
                f"平台 {platform_id!r} 未注册，可用平台: {', '.join(self.ids()) or '(空)'}；"
                "请在 selectors/platforms.yaml 中新增或修正 config 的 platform 字段"
            )
        return info

    def ids(self) -> list[str]:
        return sorted(self.platforms)

    def __contains__(self, platform_id: object) -> bool:
        return isinstance(platform_id, str) and platform_id in self.platforms

    def __iter__(self) -> Iterator[PlatformInfo]:
        return iter(self.platforms.values())


def load_platform_registry(directory: Path | str | None = None) -> PlatformRegistry:
    """加载 selectors/platforms.yaml。

    参数:
        directory: selectors 目录，默认项目根/selectors。
    异常:
        ConfigError: 文件缺失、YAML 语法错误、字段缺失或为空注册表。
    """
    base = Path(directory) if directory else default_selectors_dir()
    path = base / "platforms.yaml"
    if not path.is_file():
        raise ConfigError(f"平台注册表不存在: {path}")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"平台注册表 YAML 语法错误 {path}: {exc}") from exc
    except OSError as exc:
        raise ConfigError(f"平台注册表读取失败 {path}: {exc}") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("platforms"), dict):
        raise ConfigError(f"平台注册表 {path} 顶层必须是 platforms 映射")
    platforms: dict[str, PlatformInfo] = {}
    for platform_id, item in raw["platforms"].items():
        if not isinstance(item, dict):
            raise ConfigError(f"平台 {platform_id!r} 的配置必须是映射")
        for key in ("display_name", "selectors_file", "flow_profile", "status"):
            if not str(item.get(key) or "").strip():
                raise ConfigError(f"平台 {platform_id!r} 缺少必填字段 {key}")
        platforms[str(platform_id)] = PlatformInfo(
            id=str(platform_id),
            display_name=str(item.get("display_name")),
            package=str(item.get("package") or ""),
            selectors_file=str(item.get("selectors_file")),
            flow_profile=str(item.get("flow_profile")),
            status=str(item.get("status")),
        )
    if not platforms:
        raise ConfigError(f"平台注册表 {path} 里没有任何平台")
    return PlatformRegistry(platforms=platforms)


@dataclass(frozen=True)
class Selector:
    """一个逻辑控件的定位策略：resource_id / text 精确 / xpath 三选多。"""

    name: str
    resource_id: str = ""
    texts: tuple[str, ...] = ()
    xpath: str = ""
    raw: dict[str, Any] = field(default_factory=dict)

    def describe(self) -> str:
        parts = []
        if self.resource_id:
            parts.append(f"resourceId={self.resource_id}")
        if self.texts:
            parts.append("texts=" + "|".join(self.texts))
        if self.xpath:
            parts.append(f"xpath={self.xpath}")
        return f"{self.name}({', '.join(parts) or '空定位'})"


class Selectors:
    """某个平台的全部控件定位。"""

    def __init__(self, platform_id: str, source: Path, items: dict[str, Selector]) -> None:
        self.platform_id = platform_id
        self.source = source
        self._items = items

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and name in self._items

    def names(self) -> list[str]:
        return sorted(self._items)

    def get(self, name: str) -> Selector:
        """按逻辑名取定位，不存在时抛出说明清楚的 ConfigError。"""
        selector = self._items.get(name)
        if selector is None:
            raise ConfigError(
                f"selectors/{self.source.name} 缺少逻辑控件名 {name!r}；"
                f"已有: {', '.join(self.names()) or '(空)'}"
            )
        return selector

    def texts(self, name: str) -> list[str]:
        """取某个逻辑名的全部候选文字（标记类控件使用）。"""
        return list(self.get(name).texts)

    def resource_id(self, name: str) -> str:
        return self.get(name).resource_id

    def describe(self) -> str:
        return f"platform={self.platform_id} file={self.source.name} items={len(self._items)}"


def _build_selector(name: str, raw: Any) -> Selector:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ConfigError(f"selectors 条目 {name!r} 必须是映射，当前为 {type(raw).__name__}")
    texts_raw = raw.get("texts")
    if texts_raw is None:
        texts = ()
    elif isinstance(texts_raw, str):
        texts = (texts_raw,)
    elif isinstance(texts_raw, (list, tuple)):
        texts = tuple(str(t) for t in texts_raw if str(t).strip())
    else:
        raise ConfigError(f"selectors 条目 {name!r} 的 texts 必须是列表或字符串")
    single = raw.get("text")
    if single and single not in texts:
        texts = texts + (str(single),)
    return Selector(
        name=name,
        resource_id=str(raw.get("resource_id") or "").strip(),
        texts=texts,
        xpath=str(raw.get("xpath") or "").strip(),
        raw=dict(raw),
    )


def load_selectors(platform_id: str, directory: Path | str | None = None) -> Selectors:
    """按平台 id 加载对应的 selectors 文件。

    参数:
        platform_id: platforms.yaml 里的 key。
        directory: selectors 目录，默认项目根/selectors。
    异常:
        ConfigError: 平台未注册、文件缺失或结构非法。
    """
    base = Path(directory) if directory else default_selectors_dir()
    registry = load_platform_registry(base)
    info = registry.get(platform_id)
    path = base / info.selectors_file
    if not path.is_file():
        raise ConfigError(f"平台 {platform_id!r} 的 selectors 文件不存在: {path}")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"selectors 文件 YAML 语法错误 {path}: {exc}") from exc
    except OSError as exc:
        raise ConfigError(f"selectors 文件读取失败 {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"selectors 文件 {path} 顶层必须是映射")
    items: dict[str, Selector] = {}
    for name, item in raw.items():
        if str(name).startswith("#"):
            continue
        items[str(name)] = _build_selector(str(name), item)
    if not items:
        raise ConfigError(f"selectors 文件 {path} 里没有任何控件定义")
    return Selectors(platform_id=platform_id, source=path, items=items)
