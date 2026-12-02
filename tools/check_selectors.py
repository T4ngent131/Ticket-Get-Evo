"""selectors 健康检查：扫描全部平台，告诉你哪些控件能真正用上、哪些只是占位。

为什么要这个工具：
    damai.yaml 里 resourceId 全是空字符串（按规范不许编造），所以现在完全靠 text 精确匹配撑着。
    text 一旦跟 App 实际文案差一个字，点击就直接 not_found。
    这个工具把「已回填 / 仅 text 兜底 / 完全空白」三种状态摊开，让你一眼看出风险。

用法：
    python tools/check_selectors.py              # 全部平台
    python tools/check_selectors.py --platform damai
    python tools/check_selectors.py --strict     # 有 TODO 或空白时返回非 0（适合 CI）
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.errors import ConfigError
from core.paths import safe_print
from core.selectors import PlatformInfo, load_platform_registry, load_selectors

# 必须存在的逻辑名（与 §7 结构一致），缺一个就会在真实流程里 KeyError
REQUIRED = [
    "buy_button",
    "session_option",
    "price_option",
    "quantity_plus",
    "confirm_button",
    "viewer_checkbox",
    "submit_order_button",
    "payment_page_markers",
    "slider_markers",
    "seat_page_markers",
    "risk_markers",
    "sold_out_markers",
    "not_started_markers",
]

STATUS_FULL = "已回填"       # 有 resourceId
STATUS_TEXT = "仅 text"      # 无 resourceId 但有 text
STATUS_XPATH = "仅 xpath"
STATUS_EMPTY = "空白"        # 什么定位都没有


@dataclass
class ItemReport:
    """单个逻辑控件的健康状态。"""

    name: str
    status: str
    detail: str = ""


@dataclass
class PlatformReport:
    """一个平台的健康报告。"""

    info: PlatformInfo
    items: list[ItemReport] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    load_error: str = ""

    def count(self, status: str) -> int:
        return sum(1 for item in self.items if item.status == status)

    @property
    def total(self) -> int:
        return len(self.items)

    @property
    def usable(self) -> int:
        """至少有一种定位方式的控件数（空白的不算）。"""
        return self.total - self.count(STATUS_EMPTY)

    @property
    def has_problem(self) -> bool:
        return bool(self.missing) or bool(self.load_error) or self.count(STATUS_EMPTY) > 0


def classify(item) -> ItemReport:
    """判定单个控件的定位来源。"""
    if item.resource_id:
        return ItemReport(item.name, STATUS_FULL, item.resource_id)
    if item.texts:
        preview = " / ".join(item.texts[:3])
        if len(item.texts) > 3:
            preview += f" …共 {len(item.texts)} 条"
        return ItemReport(item.name, STATUS_TEXT, preview)
    if item.xpath:
        return ItemReport(item.name, STATUS_XPATH, item.xpath[:60])
    return ItemReport(item.name, STATUS_EMPTY, "")


def inspect_platform(info: PlatformInfo, selectors_dir: Path) -> PlatformReport:
    """检查一个平台。"""
    report = PlatformReport(info=info)
    try:
        selectors = load_selectors(info.id, selectors_dir)
    except ConfigError as exc:
        report.load_error = str(exc)
        return report

    loaded = set(selectors.names())
    for name in REQUIRED:
        if name not in loaded:
            report.missing.append(name)
    for name in selectors.names():
        report.items.append(classify(selectors.get(name)))
    return report


def render(reports: list[PlatformReport]) -> list[str]:
    """把报告渲染成可直接打印的文本。"""
    lines: list[str] = []
    lines.append("=" * 78)
    lines.append("selectors 健康检查")
    lines.append("=" * 78)

    for report in reports:
        info = report.info
        flag = "!" if report.has_problem else "OK"
        lines.append("")
        lines.append(f"[{flag}] {info.display_name} ({info.id})  状态={info.status}  流程={info.flow_profile}")
        if report.load_error:
            lines.append(f"    加载失败：{report.load_error}")
            continue
        lines.append(
            f"    控件 {report.total} 个："
            f"已回填 {report.count(STATUS_FULL)} / "
            f"仅 text {report.count(STATUS_TEXT)} / "
            f"仅 xpath {report.count(STATUS_XPATH)} / "
            f"空白 {report.count(STATUS_EMPTY)}"
        )
        if report.total:
            ratio = report.usable / report.total * 100
            lines.append(f"    可用率 {ratio:.0f}%（空白项在真实流程里必然 not_found）")
        if report.missing:
            lines.append(f"    缺少逻辑名：{', '.join(report.missing)}")

        for item in report.items:
            if item.status == STATUS_EMPTY:
                lines.append(f"      - {item.name:<24} {STATUS_EMPTY}  ← 该控件永远点不到")
        fragile = [i for i in report.items if i.status == STATUS_TEXT]
        if fragile and info.status == "skeleton":
            lines.append(f"      （骨架平台，{len(fragile)} 项靠 text 占位，回填前不可实抢）")

    lines.append("")
    lines.append("=" * 78)
    total = sum(r.total for r in reports)
    empty = sum(r.count(STATUS_EMPTY) for r in reports)
    full = sum(r.count(STATUS_FULL) for r in reports)
    missing = sum(len(r.missing) for r in reports)
    lines.append(
        f"合计 {len(reports)} 个平台 / {total} 个控件："
        f"已回填 {full}，空白 {empty}，缺失 {missing}"
    )
    if full == 0:
        lines.append("提示：没有任何 resourceId 被回填，说明全部控件都在靠 text 精确匹配。")
        lines.append("      真机到位后请按 README「抓控件并回填 selectors」跑一次 dump_ui.py。")
    lines.append("=" * 78)
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="selectors 健康检查")
    parser.add_argument("--platform", default="", help="只检查指定平台 id")
    parser.add_argument("--strict", action="store_true", help="有问题时返回退出码 1")
    args = parser.parse_args(argv)

    try:
        registry = load_platform_registry()
    except ConfigError as exc:
        safe_print(f"读取平台注册表失败：{exc}", error=True)
        return 2

    selectors_dir = ROOT / "selectors"
    infos = [registry.get(args.platform)] if args.platform else list(registry)
    if args.platform and not infos:
        safe_print(f"平台 {args.platform} 未注册", error=True)
        return 2

    reports = [inspect_platform(info, selectors_dir) for info in infos]
    for line in render(reports):
        safe_print(line)

    if args.strict:
        bad = [r for r in reports if r.has_problem]
        return 1 if bad else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
