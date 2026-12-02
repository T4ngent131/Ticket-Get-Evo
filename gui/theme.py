"""GUI 设计令牌：中性灰底 + 白卡片 + 单强调色的克制风格。

配色与间距参考 recent.design 的视觉语言：大量留白、1px 细描边、小圆角、
字号小但层级清晰，强调色只在一个地方出现，不用阴影堆叠。
"""

from __future__ import annotations

# ---------------------------------------------------------------- 颜色
BG = "#F5F5F4"          # 页面底色，接近纯白但有一点点暖灰
BG_ALT = "#EDEDEB"      # 次级区块
CARD = "#FFFFFF"        # 卡片
CARD_MUTED = "#FAFAF9"  # 卡片内的次级块
BORDER = "#E4E4E2"      # 1px 细描边
BORDER_STRONG = "#D2D2CF"

TEXT = "#16160F"        # 主文字，接近纯黑
TEXT_MUTED = "#6B6B66"  # 次要文字
TEXT_FAINT = "#9A9A94"  # 极弱文字（时间戳等）

ACCENT = "#0A0A0A"      # 强调：黑底白字（参考图的选中态）
ACCENT_FG = "#FFFFFF"
ACCENT_HOVER = "#2A2A24"
SURFACE_HOVER = "#F1F1EF"
ACCENT_PRESSED = "#3A3A34"
SURFACE_PRESSED = "#E6E6E3"
DANGER_PRESSED = "#F6D5D5"

TOGGLE_OFF = "#D6D6D1"
TOGGLE_OFF_HOVER = "#C2C2BC"
TOGGLE_ON = ACCENT
TOGGLE_ON_HOVER = ACCENT_HOVER

SCROLL_THUMB = "#D4D4D0"
SCROLL_THUMB_HOVER = "#A8A8A2"
SCROLL_THUMB_ACTIVE = "#7A7A74"

# 语义色：只在必要时出现，饱和度参考图中的色块
OK = "#1D9A5B"
WARN = "#C4801A"
ERROR = "#C93B3B"
INFO = "#2C6FD1"
DANGER = "#C93B3B"

OK_BG = "#E8F5EE"
WARN_BG = "#FBF3E3"
ERROR_BG = "#FBEAEA"
INFO_BG = "#EAF1FB"
DANGER_BG = "#FBEAEA"
DANGER_BORDER = "#E8B4B4"

# 日志级别 → 文字色
LEVEL_COLORS = {
    "DEBUG": TEXT_FAINT,
    "INFO": TEXT,
    "WARNING": WARN,
    "ERROR": ERROR,
    "RESULT": ACCENT,
}

# ---------------------------------------------------------------- 字体
FONT_FAMILY = "Microsoft YaHei UI"
FONT_FALLBACK = "Microsoft YaHei"
FONT_MONO = "Consolas"

SIZE_HERO = 24
SIZE_H1 = 15
SIZE_H2 = 12
SIZE_BODY = 11
SIZE_SMALL = 10
SIZE_TINY = 9

# ---------------------------------------------------------------- 间距
PAD = 16
PAD_S = 8
PAD_XS = 4
RADIUS = 8
RADIUS_S = 6
RADIUS_PILL = 11

# ---------------------------------------------------------------- 尺寸
WINDOW_MIN_W = 1080
WINDOW_MIN_H = 720
SIDEBAR_W = 296
LOG_LINE_H = 18

# ---------------------------------------------------------------- 状态语义
STATE_LABEL = {
    "IDLE": "待机",
    "READY": "确认详情页",
    "WAITING": "等待开票",
    "BUYING": "点击购票",
    "SELECT_SESSION": "选场次",
    "SELECT_PRICE": "选票档",
    "CONFIRM": "选数量",
    "SELECT_VIEWER": "勾观演人",
    "SUBMIT": "提交订单",
    "SUCCESS": "已到付款页",
    "LEAK": "捡漏中",
}

STATE_ORDER = [
    "READY",
    "WAITING",
    "BUYING",
    "SELECT_SESSION",
    "SELECT_PRICE",
    "CONFIRM",
    "SELECT_VIEWER",
    "SUBMIT",
    "SUCCESS",
]

# 分步耗时里的紧凑标签（两列布局用，避免标签过长挤压数值）
STEP_SHORT = {
    "READY": "就绪",
    "WAITING": "等待",
    "BUYING": "购票",
    "SELECT_SESSION": "场次",
    "SELECT_PRICE": "票档",
    "CONFIRM": "数量",
    "SELECT_VIEWER": "观演人",
    "SUBMIT": "提交",
    "SUCCESS": "付款页",
}

# 每个状态在时间轴上的短标签（两字，节省横向空间）
STATE_SHORT = {
    "READY": "就绪",
    "WAITING": "等待",
    "BUYING": "购票",
    "SELECT_SESSION": "场次",
    "SELECT_PRICE": "票档",
    "CONFIRM": "数量",
    "SELECT_VIEWER": "观演",
    "SUBMIT": "提交",
    "SUCCESS": "付款",
}

TAKEOVER_TEXT = {
    "slider": ("需要你手动拖动滑块", "完成后点「我已处理，继续」"),
    "seat": ("需要你手动选座并点到订单页", "完成后点「我已处理，继续」"),
    "payment": ("已到付款页，请立刻在手机上付款", "付完点「我已处理，继续」"),
    "viewer_confirm": ("请核对观演人和数量", "处理完点「我已处理，继续」"),
}
