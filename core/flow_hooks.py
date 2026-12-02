"""流程变体钩子：把 standard / simple / seat_first 的平台差异收敛成三个可覆盖的方法。

主状态机只有 core/flow.py 一份，按 flow_profile 选择这里的一个子类，不复制 flow.py。
三个扩展点固定为：after_price_selected() / viewer_required() / on_seat_page()。
"""

from __future__ import annotations

from core.errors import ConfigError

VIEWER_SECTION_MARKER = "viewer_section_markers"
SEAT_MARKER = "seat_page_markers"

# on_seat_page() 的两种返回值
SEAT_RAISE = "raise"    # 转人工后结束（standard 平台的意外选座页）
SEAT_RESUME = "resume"  # 转人工选座后继续后续状态（seat_first 平台）


class BaseFlowHooks:
    """standard 流程：与大麦一致，无额外分支。"""

    profile = "standard"

    def after_price_selected(self, driver) -> str | None:
        """票档点中后调用；返回 "seat" 表示检测到选座页标记。"""
        if driver.has_marker(SEAT_MARKER):
            return "seat"
        return None

    def on_seat_page(self, driver) -> str:
        """遇到选座页时怎么办："raise"=转人工后结束，"resume"=转人工后继续。"""
        return SEAT_RAISE

    def viewer_required(self, driver) -> bool:
        """是否需要进入观演人选择步骤。"""
        return True

    def viewer_count_missing(self) -> str:
        """读取不到已勾选人数时的处理："takeover"=转人工，"continue"=仅告警继续。"""
        return "takeover"


class SimpleHooks(BaseFlowHooks):
    """simple 流程（如秀动）：观演人弱校验，检测不到观演人区就直接提交。"""

    profile = "simple"

    def viewer_required(self, driver) -> bool:
        return driver.has_marker(VIEWER_SECTION_MARKER)

    def viewer_count_missing(self) -> str:
        return "continue"


class SeatFirstHooks(BaseFlowHooks):
    """seat_first 流程（如猫眼）：票档选完必然先到选座页，人工选完再继续观演人/提交。"""

    profile = "seat_first"

    def on_seat_page(self, driver) -> str:
        return SEAT_RESUME


def build_hooks(profile: str) -> BaseFlowHooks:
    """按 flow_profile 构造钩子实例。

    异常:
        ConfigError: 未定义的 flow_profile。
    """
    mapping = {
        "standard": BaseFlowHooks,
        "simple": SimpleHooks,
        "seat_first": SeatFirstHooks,
    }
    cls = mapping.get(profile)
    if cls is None:
        raise ConfigError(f"未知 flow_profile: {profile!r}，只支持 {', '.join(sorted(mapping))}")
    return cls()
