"""界面渲染：把 AppState 快照画成一屏终端画面（纯函数，便于测试）。

设计取向：深色终端上的「仪表盘」布局 —— 顶部品牌条 + 状态时间轴 + 左日志右遥测 + 底部快捷键，
全部用 ANSI 与制表符绘制，不依赖任何 UI 库。
"""

from __future__ import annotations

import time

from core.config_loader import ShowConfig
from tui import ansi
from tui.ansi import BG, RESET, paint
from tui.state import STATE_CN, STATE_ORDER, LogLine, RunSnapshot

LEVEL_COLOR = {
    "DEBUG": "gray",
    "INFO": "white",
    "WARNING": "yellow",
    "ERROR": "red",
    "RESULT": "cyan",
}

LEVEL_TAG = {
    "DEBUG": "DBG",
    "INFO": "INF",
    "WARNING": "WRN",
    "ERROR": "ERR",
    "RESULT": "OUT",
}

ACCENT = "cyan"

STATE_COLOR = {
    "READY": "cyan",
    "WAITING": "blue",
    "BUYING": "yellow",
    "SELECT_SESSION": "yellow",
    "SELECT_PRICE": "yellow",
    "CONFIRM": "yellow",
    "SELECT_VIEWER": "yellow",
    "SUBMIT": "magenta",
    "SUCCESS": "green",
    "LEAK": "blue",
}


def clock(seconds: float) -> str:
    """把秒数渲染成 mm:ss。"""
    seconds = max(0, int(seconds))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def _cn(state: str) -> str:
    return STATE_CN.get(state, state)


# --------------------------------------------------------------------------- 圆角面板
def panel_top(width: int, title: str = "", color: str = ACCENT) -> str:
    if ansi.UNICODE_OK:
        if title:
            label = f" {title} "
            rest = max(0, width - 2 - ansi.wlen(label))
            return paint("╭" + label + "─" * rest + "╮", color)
        return paint("╭" + "─" * max(0, width - 2) + "╮", color)
    return paint(ansi.box_top(width, title), color)


def panel_bottom(width: int, color: str = ACCENT) -> str:
    if ansi.UNICODE_OK:
        return paint("╰" + "─" * max(0, width - 2) + "╯", color)
    return paint(ansi.box_bottom(width), color)


PANEL_PAD = 1


def panel_line(width: int, content: str = "", color: str = ACCENT) -> str:
    """画一行面板内容：左右各留 PANEL_PAD 个空格，内容按可见宽度对齐。"""
    vertical = "│" if ansi.UNICODE_OK else "|"
    inner = max(0, width - 2 - PANEL_PAD * 2)
    body = ansi.fit(ansi.clip_painted(content, inner), inner)
    return paint(vertical, color) + " " * PANEL_PAD + body + " " * PANEL_PAD + paint(vertical, color)


def panel_sep(width: int, title: str = "") -> str:
    if not ansi.UNICODE_OK:
        return paint("+" + "-" * max(0, width - 2) + "+", "gray")
    if title:
        label = f" {title} "
        rest = max(0, width - 2 - ansi.wlen(label))
        return paint("├" + label + "─" * rest + "┤", "gray")
    return paint("├" + "─" * max(0, width - 2) + "┤", "gray")


# --------------------------------------------------------------------------- 顶栏
def render_header(width: int, snap: RunSnapshot, cfg: ShowConfig | None, mock: bool, config_name: str) -> list[str]:
    brand = " 个人抢票框架 "
    version = "第二档 · 真机半自动 "
    title_left = paint(brand, "black", bold=True)
    title_left = f"{BG['cyan']}{title_left}{RESET}{paint(version, 'gray')}"

    tags: list[str] = []
    if mock:
        tags.append(f"{BG['yellow']}{paint(' 演示模式 ', 'black', bold=True)}{RESET}")
    if snap.running:
        dots = "." * (int(time.time() * 2) % 4)
        tags.append(f"{paint('● ', 'green')}{paint('运行中' + dots.ljust(3, ' '), 'green')}")
    elif snap.finished:
        color = "green" if snap.exit_code in (0, None) else "red"
        tags.append(f"{paint('● ', color)}{paint(f'已结束 exit={snap.exit_code}', color)}")
    else:
        tags.append(f"{paint('● ', 'gray')}{paint('待机', 'gray')}")
    right = "  ".join(tags) + " "

    head = ansi.fit(title_left, max(0, width - ansi.visible_width(right))) + right

    if cfg is not None:
        platform = f"{cfg.platform_info.display_name} · {cfg.platform}"
        bits = [
            f"{paint('平台', 'gray')} {paint(platform, 'white')}",
            f"{paint('流程', 'gray')} {paint(cfg.platform_info.flow_profile, 'white')}",
            f"{paint('演出', 'gray')} {paint(cfg.show.name, 'white')}",
        ]
    else:
        bits = [f"{paint('配置', 'gray')} {paint(config_name, 'white')}"]
    left_info = "  " + "   ".join(bits)
    right_info = paint(config_name, "gray") + " "
    info = ansi.fit(left_info, max(0, width - ansi.visible_width(right_info))) + right_info
    return [head, info]


# --------------------------------------------------------------------------- 状态
def render_status(width: int, snap: RunSnapshot, cfg: ShowConfig | None) -> list[str]:
    color = STATE_COLOR.get(snap.state, "gray")
    label = _cn(snap.state) if snap.state != "IDLE" else "待机"
    badge = f"{BG.get(color, '')}{paint(f' {label} ', 'black', bold=True)}{RESET}"

    timeline: list[str] = []
    current_index = STATE_ORDER.index(snap.state) if snap.state in STATE_ORDER else -1
    for index, name in enumerate(STATE_ORDER):
        if index < current_index:
            timeline.append(paint(ansi.sym("done"), "green"))
        elif index == current_index:
            timeline.append(paint(ansi.sym("current"), color, bold=True))
        else:
            timeline.append(paint(ansi.sym("pending"), "gray"))
    progress = " ".join(timeline)

    metrics = [
        f"{paint('链路', 'gray')} {paint(f'{snap.chain_ms}ms', 'white')}",
        f"{paint('风控', 'gray')} {paint(f'{snap.risk_count}/3', 'red' if snap.risk_count else 'white')}",
        f"{paint('尝试', 'gray')} {paint(str(snap.attempts), 'white')}",
    ]

    countdown = ""
    if snap.state == "WAITING" and cfg is not None:
        remaining = cfg.show.sale_time.timestamp() - time.time()
        if 0 < remaining < 24 * 3600:
            width_bar = 18
            filled = int(max(0.0, min(1.0, 1 - remaining / max(1.0, cfg.strategy.preheat_seconds))) * width_bar)
            bar = paint(ansi.sym("bar_full") * filled, "green") + paint(ansi.sym("bar_empty") * (width_bar - filled), "gray")
            countdown = f" {paint('倒计时', 'gray')} {paint(clock(remaining), 'cyan', bold=True)} {bar}"

    right = "  ".join(metrics)
    left = f" {badge}  {progress}{countdown}"
    return [ansi.fit(left, max(0, width - ansi.visible_width(right) - 1)) + right + " "]


# --------------------------------------------------------------------------- 日志
def render_logs(width: int, height: int, logs: list[LogLine], scroll: int, show_all_levels: bool) -> list[str]:
    title = "运行日志"
    if scroll:
        title += f"  ↑{scroll}"
    if not show_all_levels:
        title += "  · 已隐藏 DBG"
    out = [panel_top(width, title)]
    inner = width - 2
    visible = max(0, height - 2)

    filtered = logs if show_all_levels else [line for line in logs if line.level != "DEBUG"]
    total = len(filtered)
    end = max(0, total - scroll)
    start = max(0, end - visible)
    chunk = filtered[start:end]

    for line in chunk:
        color = LEVEL_COLOR.get(line.level, "white")
        tag = LEVEL_TAG.get(line.level, line.level[:3])
        module_name = ansi.truncate(line.module, 8, "")
        body = f"{line.ts} {tag} {ansi.pad(module_name, 8)} {line.message}"
        if line.level == "RESULT":
            body = paint(body, "cyan", bold=True)
        elif line.level == "ERROR":
            body = paint(body, "red", bold=True)
        out.append(panel_line(width, body))

    for _ in range(visible - len(chunk)):
        out.append(panel_line(width, ""))
    out.append(panel_bottom(width))
    return out


# --------------------------------------------------------------------------- 右侧
def render_side(width: int, height: int, snap: RunSnapshot, cfg: ShowConfig | None) -> list[str]:
    out = [panel_top(width, "任务面板")]
    rows: list[str] = []

    def add(text: str = "", color: str | None = None) -> None:
        rows.append(paint(text, color) if color else text)

    def add_kv(key: str, value: str, value_color: str = "white") -> None:
        rows.append(f"{paint(key, 'gray')} {paint(value, value_color)}")

    add_kv("阶段", snap.phase or "-")
    if cfg is not None:
        add_kv("开票", cfg.show.sale_time.strftime("%m-%d %H:%M:%S"))
        add_kv("票数", f"{cfg.target.quantity} 张")
        add_kv("观演人", "、".join(cfg.viewers))
        add_kv("重试间隔", f"{cfg.strategy.retry_interval_ms}ms")
        add_kv("捡漏", f"{cfg.strategy.leak_interval_s:g}s × {cfg.strategy.leak_duration_min}min")
        add("")
        add(paint("候选场次", "cyan", bold=True))
        for session in cfg.target.sessions:
            add(f"  {ansi.sym('bullet')} {session}", "gray")
        add(f"{paint('票档', 'gray')} {' / '.join(cfg.target.prices)}")
    add("")
    add(paint("分步耗时", "cyan", bold=True))
    if not snap.steps:
        add("等待开始…", "gray")
    for state, elapsed, detail in snap.steps[-8:]:
        failed = detail.startswith("FAIL")
        color = "red" if failed else ("green" if elapsed < 300 else "yellow")
        add(f"{ansi.pad(_cn(state), 11)}{paint(f'{elapsed:>6}ms', color)}")
    if snap.chain_ms:
        add_kv("点击链路合计", f"{snap.chain_ms}ms", "cyan")

    body_lines = height - 2
    for row in rows[:body_lines]:
        out.append(panel_line(width, row))

    # 快捷键区：空间够才画，避免出现「只有标题没有内容」的半截区块
    hints = [
        ("s", "启动完整流程"),
        ("p", "只跑自检"),
        ("l", "捡漏模式"),
        ("x", "停止任务"),
        ("n", "切换配置"),
        ("h", "帮助"),
    ]
    needed = 2 + len(hints) + 1
    if len(out) + needed <= height - 1:
        out.append(panel_sep(width))
        out.append(panel_line(width, paint("快捷键", "cyan", bold=True)))
        for key, desc in hints:
            badge = f"{BG['gray']}{paint(f' {key} ', 'black', bold=True)}{RESET}"
            out.append(panel_line(width, f"{badge}{paint(' ' + desc, 'gray')}"))
    for _ in range(max(0, height - 1 - len(out))):
        out.append(panel_line(width, ""))
    if len(out) < height:
        out.append(panel_bottom(width))
    return out[:height]


# --------------------------------------------------------------------------- 底部
def render_footer(width: int, snap: RunSnapshot, message: str) -> list[str]:
    if snap.waiting_for_human:
        reason = snap.takeover_reason or "人工"
        hint = {
            "slider": "请手动拖动滑块，完成后按 Enter 继续",
            "seat": "请手动选座并点到订单页，完成后按 Enter 继续",
            "payment": "已到付款页：请立刻在手机上付款，付完按 Enter",
            "viewer_confirm": "请核对观演人与数量，处理完按 Enter 继续",
        }.get(reason, "请人工处理当前页面，完成后按 Enter")
        warn = ansi.sym("warn")
        banner = BG["yellow"] + paint(f" {warn} 需要人工接管（{reason}）— {hint} ", "black", bold=True) + RESET
        return [ansi.fit(banner, width)]

    if message:
        color = "green" if "SUCCESS" in message else ("red" if ("STOP" in message or "FAIL" in message or "错误" in message) else "yellow")
        return [ansi.fit(paint(f" {ansi.sym('arrow')} {message}", color), width)]

    def key(k: str, desc: str, color: str = "green") -> str:
        badge = f"{BG['gray']}{paint(f' {k} ', 'black', bold=True)}{RESET}"
        return f"{badge}{paint(' ' + desc, 'gray')}"

    hints = "  ".join(
        [
            key("s", "启动"),
            key("p", "自检"),
            key("l", "捡漏"),
            key("x", "停止", "red"),
            key("↑↓", "滚动", "cyan"),
            key("f", "过滤", "cyan"),
            key("n", "换配置", "cyan"),
            key("h", "帮助", "cyan"),
            key("q", "退出", "red"),
        ]
    )
    return [ansi.fit(" " + hints, width)]


# --------------------------------------------------------------------------- 帮助浮层
HELP_LINES = [
    ("s", "启动完整流程：自检 → 等开票 → 首开抢票"),
    ("p", "只跑自检（不抢票），检查设备/App/页面/时间"),
    ("l", "捡漏模式：停在详情页轮询，出现余票就抢"),
    ("x", "停止当前任务（安全中断，不影响手机）"),
    ("↑ / ↓", "滚动日志"),
    ("f", "显示/隐藏调试日志"),
    ("c", "清空日志面板"),
    ("n / Tab", "切换 config/shows 下的场次配置"),
    ("Enter", "人工接管时：确认已处理完，脚本继续"),
    ("h", "打开/关闭本帮助"),
    ("q", "退出（运行中会先停止任务）"),
]


def render_help_overlay(width: int, height: int, base: list[str]) -> list[str]:
    # 按最长一行的实际显示宽度定盒子宽度，避免中文说明被截断
    content_width = max(ansi.wlen(f" {key} ".ljust(10)) + 1 + ansi.wlen(desc) for key, desc in HELP_LINES)
    title_width = ansi.wlen(" 帮助 · 快捷键 ") + 4
    box_width = min(width - 4, max(44, content_width + 4, title_width))
    box_height = len(HELP_LINES) + 4
    top = max(2, (height - box_height) // 2)
    left = max(1, (width - box_width) // 2)

    overlay = [panel_top(box_width, "帮助 · 快捷键")]
    overlay.append(panel_line(box_width, paint(" 个人抢票框架 TUI · 第二档", "cyan", bold=True)))
    overlay.append(panel_sep(box_width))
    for key, desc in HELP_LINES:
        line = f" {paint(f' {key} '.ljust(10), 'yellow', bold=True)} {paint(desc, 'white')}"
        overlay.append(panel_line(box_width, line))
    overlay.append(panel_bottom(box_width))

    out = list(base)
    for offset, line in enumerate(overlay):
        row = top + offset
        if 0 <= row < len(out):
            prefix = " " * left
            suffix = " " * max(0, width - left - box_width)
            out[row] = prefix + line + suffix
    return out


# --------------------------------------------------------------------------- 合成
def render_frame(
    width: int,
    height: int,
    snap: RunSnapshot,
    cfg: ShowConfig | None,
    logs: list[LogLine],
    scroll: int,
    show_all_levels: bool,
    mock: bool,
    config_name: str,
    message: str = "",
    help_visible: bool = False,
) -> list[str]:
    """合成一屏终端画面。"""
    header = render_header(width, snap, cfg, mock, config_name)
    status = render_status(width, snap, cfg)
    footer = render_footer(width, snap, message)

    side_width = max(36, min(48, width // 3))
    gap = 1
    log_width = width - side_width - gap
    body_height = max(6, height - len(header) - len(status) - len(footer) - 1)

    log_panel = render_logs(log_width, body_height, logs, scroll, show_all_levels)
    side_panel = render_side(side_width, body_height, snap, cfg)

    body: list[str] = []
    for index in range(body_height):
        left = log_panel[index] if index < len(log_panel) else ""
        right = side_panel[index] if index < len(side_panel) else ""
        body.append(ansi.fit(left, log_width) + " " * gap + right)

    lines = header + status + body + footer
    while len(lines) < height:
        lines.append("")
    # 兜底裁剪：任何一行都不得超出终端宽度（窄窗口下尤其重要）
    lines = [ansi.clip_painted(line, width) for line in lines[:height]]
    if help_visible:
        lines = render_help_overlay(width, height, lines)
    return lines
