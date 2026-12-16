"""运行历史：扫描 logs/*.log，解析出可展示的回合记录。

只读日志，不改任何东西。解析失败的文件跳过而不是报错——
日志是辅助信息，不该因为它让界面打不开。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from core.paths import writable_root

# 形如：示例歌手巡演-广州站_20261201_152703.log
# 或带入口标记：示例歌手巡演-广州站_20261201_152703_gui.log
NAME_RE = re.compile(r"^(?P<show>.+)_(?P<stamp>\d{8}_\d{6})(?:_\d+)?(?:_[A-Za-z]+)?$")
# 形如：[18:47:50] [RESULT] [runner] SUCCESS 已到待付款页
RESULT_RE = re.compile(r"\[(?:RESULT|INFO|ERROR)\]\s+\[[^\]]+\]\s+(?P<code>[A-Z_]+)")
TS_RE = re.compile(r"^\[(?P<ts>\d{2}:\d{2}:\d{2})")

# 结果码 → (徽章文字, 语义)
OUTCOME_LABEL = {
    "SUCCESS": "成功",
    "SOLD_OUT": "售罄",
    "RISK_STOP": "风控停机",
    "TAKEOVER": "人工接管",
    "TAKEOVER_DONE": "接管完成",
    "PRECHECK_FAIL": "自检未通过",
    "PRECHECK_OK": "自检通过",
    "STOPPED": "已停止",
    "INTERRUPTED": "被中断",
    "DEVICE_ERROR": "设备异常",
}


@dataclass
class RunRecord:
    """一次运行（一个日志文件）的摘要。"""

    path: Path
    show: str
    started_at: datetime | None
    outcome: str          # 结果码，未识别时为空串
    label: str            # 中文标签
    log_lines: int
    size_bytes: int
    steps: list[tuple[str, int]] = field(default_factory=list)
    chain_ms: int = 0

    @property
    def stamp_text(self) -> str:
        if self.started_at is None:
            return self.path.stem
        return self.started_at.strftime("%m-%d %H:%M:%S")

    @property
    def is_success(self) -> bool:
        return self.outcome in ("SUCCESS", "TAKEOVER_DONE")


def log_dir(root: Path | None = None) -> Path:
    """日志目录：默认可写目录下的 logs/（支持 TICKETBOT_LOG_DIR 覆盖）。"""
    if root is not None:
        return root / "logs"
    override = os.environ.get("TICKETBOT_LOG_DIR", "").strip()
    if override:
        return Path(override)
    return writable_root() / "logs"


FAST_PARSE_THRESHOLD = 65536
TAIL_READ_BYTES = 32768


_STEP_DONE_RE = re.compile(
    r"(BUYING|SELECT_SESSION|SELECT_PRICE|CONFIRM|SELECT_VIEWER|SUBMIT)\s+完成\s+ok=(?:True|False)\s+\(\+(\d+)ms\)"
)


def _extract_steps(text: str) -> tuple[list[tuple[str, int]], int]:
    steps: list[tuple[str, int]] = []
    chain_ms = 0
    for line in text.splitlines():
        m = _STEP_DONE_RE.search(line)
        if not m:
            continue
        state = m.group(1)
        ms = int(m.group(2))
        steps.append((state, ms))
        chain_ms += ms
    return steps, chain_ms


def _extract_outcome(text: str) -> str:
    outcome = ""
    for line in text.splitlines():
        found = RESULT_RE.search(line)
        if not found:
            continue
        code = found.group("code")
        if code in OUTCOME_LABEL:
            outcome = code
    return outcome


def _count_lines_fast(path: Path) -> int:
    total = 0
    last_byte = b""
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            total += chunk.count(b"\n")
            last_byte = chunk[-1:]
    if last_byte and last_byte != b"\n":
        total += 1
    return total


def parse_log(path: Path) -> RunRecord | None:
    """解析单个日志文件；读不了就返回 None。大文件优先只读尾部 32KB。"""
    try:
        size = path.stat().st_size
    except OSError:
        return None

    match = NAME_RE.match(path.stem)
    show = match.group("show") if match else path.stem
    started: datetime | None = None
    if match:
        try:
            started = datetime.strptime(match.group("stamp"), "%Y%m%d_%H%M%S")
        except ValueError:
            started = None
    if started is None:
        try:
            started = datetime.fromtimestamp(path.stat().st_mtime)
        except OSError:
            started = None

    if size > FAST_PARSE_THRESHOLD:
        try:
            line_count = _count_lines_fast(path)
            with path.open("rb") as handle:
                handle.seek(max(0, size - TAIL_READ_BYTES))
                tail_text = handle.read().decode("utf-8", errors="replace")
            outcome = _extract_outcome(tail_text)
            if not outcome:
                raw = path.read_text(encoding="utf-8", errors="replace")
                outcome = _extract_outcome(raw)
                steps, chain_ms = _extract_steps(raw)
            else:
                steps, chain_ms = _extract_steps(tail_text)
        except OSError:
            return None
    else:
        try:
            raw = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        line_count = len(raw.splitlines())
        outcome = _extract_outcome(raw)
        steps, chain_ms = _extract_steps(raw)

    return RunRecord(
        path=path,
        show=show,
        started_at=started,
        outcome=outcome,
        label=OUTCOME_LABEL.get(outcome, "未识别"),
        log_lines=line_count,
        size_bytes=size,
        steps=steps,
        chain_ms=chain_ms,
    )


def list_runs(root: Path | None = None, limit: int = 50) -> list[RunRecord]:
    """按时间倒序列出历史运行记录。"""
    directory = log_dir(root)
    if not directory.is_dir():
        return []
    records: list[RunRecord] = []
    for path in directory.glob("*.log"):
        record = parse_log(path)
        if record is not None:
            records.append(record)
    records.sort(key=lambda r: (r.started_at or datetime.min), reverse=True)
    return records[:limit]


def read_log_text(path: Path, max_lines: int = 5000) -> list[str]:
    """读取日志正文（用于回放），超长只取最后 max_lines 行。"""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return [f"（无法读取 {path}）"]
    if len(lines) > max_lines:
        return [f"（日志过长，只显示最后 {max_lines} 行，共 {len(lines)} 行）"] + lines[-max_lines:]
    return lines


def to_display_lines(raw_lines: list[str]) -> list[tuple[str, str]]:
    """把日志原文转成 (级别, 整行内容) 供界面着色。

    刻意保留完整原始行（含时间戳）：回放历史时，时间线本身就是信息，
    剥掉会让「这次跑了多久、卡在哪一分钟」看不出来。
    """
    out: list[tuple[str, str]] = []
    for line in raw_lines:
        level = "INFO"
        if "[ERROR]" in line:
            level = "ERROR"
        elif "[WARNING]" in line or "[WARN]" in line:
            level = "WARNING"
        elif "[RESULT]" in line:
            level = "RESULT"
        elif "[DEBUG]" in line:
            level = "DEBUG"
        out.append((level, line))
    return out
