"""TUI 的运行状态：日志环形缓冲、流程进度、后台抢票线程与事件队列。

界面只读这里的快照，所有耗时/状态都由 core 层真实产生，不做假数据。
"""

from __future__ import annotations

import logging
import queue
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

MAX_LOG_LINES = 2000

LEVEL_STYLE = {
    "DEBUG": ("gray", False),
    "INFO": ("white", False),
    "WARNING": ("yellow", False),
    "ERROR": ("red", True),
    "RESULT": ("cyan", True),
    "SUCCESS": ("green", True),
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
    "LEAK",
]

STATE_CN = {
    "IDLE": "空闲",
    "READY": "确认详情页",
    "WAITING": "等待开票",
    "BUYING": "点击购票",
    "SELECT_SESSION": "选场次",
    "SELECT_PRICE": "选票档",
    "CONFIRM": "选数量/确认",
    "SELECT_VIEWER": "勾观演人",
    "SUBMIT": "提交订单",
    "SUCCESS": "已到付款页",
    "LEAK": "捡漏中",
    "DONE": "已结束",
    "FAILED": "失败",
}


@dataclass
class LogLine:
    """一行日志。"""

    ts: str
    level: str
    module: str
    message: str
    raw: str = ""
    seq: int = 0


class LogBuffer(logging.Handler):
    """把日志同步进环形缓冲，供界面实时显示。"""

    def __init__(self, max_lines: int = MAX_LOG_LINES) -> None:
        super().__init__()
        self.max_lines = max_lines
        self.lines: list[LogLine] = []
        self._lock = threading.Lock()
        self._version = 0
        self._seq = 0

    @property
    def version(self) -> int:
        return self._version

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = record.getMessage()
            if record.exc_info:
                message += "\n" + self.format(record)
        except Exception:
            message = str(record.msg)
        # 优先用 record.module（真正写日志的文件），退回 logger 名最后一段
        module = record.module or (record.name.split(".")[-1] if record.name else "")
        with self._lock:
            self._seq += 1
            line = LogLine(
                ts=datetime.now().strftime("%H:%M:%S"),
                level=record.levelname,
                module=module or "-",
                message=message,
                seq=self._seq,
            )
            self.lines.append(line)
            if len(self.lines) > self.max_lines:
                del self.lines[: len(self.lines) - self.max_lines]
            self._version += 1

    def snapshot(self) -> tuple[list[LogLine], int]:
        with self._lock:
            return list(self.lines), self._version

    def clear(self) -> None:
        with self._lock:
            self.lines.clear()
            self._version += 1


@dataclass
class RunSnapshot:
    """抢票线程对外暴露的运行快照。"""

    phase: str = "IDLE"
    state: str = "IDLE"
    running: bool = False
    finished: bool = False
    exit_code: int | None = None
    message: str = ""
    started_at: float = 0.0
    state_elapsed_ms: int = 0
    steps: list[tuple[str, int, str]] = field(default_factory=list)
    risk_count: int = 0
    attempts: int = 0
    chain_ms: int = 0
    takeover_reason: str | None = None
    waiting_for_human: bool = False
    ntp_offset_s: float | None = None
    scrcpy_ready: bool = False
    takeover_screenshot: str = ""


class EngineBridge(logging.Handler):
    """监听 Flow 的日志，把状态迁移转成界面快照（不动 core 逻辑）。"""

    def __init__(self, app: "AppState") -> None:
        super().__init__()
        self.app = app

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = record.getMessage()
        except Exception:
            return
        if record.levelname == "RESULT" or message.startswith("[RESULT] "):
            self.app.on_result(message.replace("[RESULT] ", "").strip())
            return
        if message.startswith("--> "):
            self.app.on_state(message[4:].strip())
            return
        if "完成 ok=" in message:
            self.app.on_step_done(message)
            return

        if "需要人工接管" in message:
            self.app.on_takeover(message)
            return
        if "人工接管确认完成" in message or "检测到已离开滑块验证页" in message:
            with self.app._lock:
                self.app.snapshot.waiting_for_human = False
            return
        if "scrcpy 实时帧流已就绪" in message:
            with self.app._lock:
                self.app.snapshot.scrcpy_ready = True
            return
        if "接管现场截图：" in message:
            shot = message.split("接管现场截图：", 1)[1].strip()
            with self.app._lock:
                self.app.snapshot.takeover_screenshot = shot
            return
        m_ntp = re.search(r"本机偏差\s*([+-]?\d+\.\d+)\s*秒", message)
        if m_ntp:
            try:
                val = float(m_ntp.group(1))
                with self.app._lock:
                    self.app.snapshot.ntp_offset_s = val
            except ValueError:
                pass


class AppState:
    """界面持有的全部可变状态。"""

    def __init__(self) -> None:
        self.logs = LogBuffer()
        self.bridge = EngineBridge(self)
        self.snapshot = RunSnapshot()
        self.thread: threading.Thread | None = None
        self.stop_event = threading.Event()
        self.human_event = threading.Event()
        self.events: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.logger: logging.Logger | None = None
        self.config_path: Path | None = None
        self.started_at = 0.0
        self._lock = threading.Lock()

    # ---------------------------------------------------------- 日志接入
    def attach_logger(self, logger: logging.Logger) -> None:
        """把界面缓冲和状态桥接挂到 core 的日志器上，并释放上一次的旧日志器。"""
        if self.logger is not None and self.logger is not logger:
            from core.logger import close_logger

            close_logger(self.logger)
        self.logger = logger
        for handler in (self.logs, self.bridge):
            if handler not in logger.handlers:
                logger.addHandler(handler)

    # ---------------------------------------------------------- 状态回调
    def reset_run(self) -> None:
        with self._lock:
            self.snapshot = RunSnapshot(started_at=time.time())
        self.stop_event.clear()
        self.human_event.clear()

    def on_state(self, state: str) -> None:
        with self._lock:
            self.snapshot.state = state
            self.snapshot.phase = STATE_CN.get(state, state)
            self.snapshot.state_started = time.time()

    def on_step_done(self, message: str) -> None:
        state, _, rest = message.partition(" 完成 ok=")
        ok = rest.startswith("True")
        elapsed = 0
        if "(+" in message:
            try:
                elapsed = int(message.split("(+")[1].split("ms)")[0])
            except (ValueError, IndexError):
                elapsed = 0
        detail = ""
        if ")" in message:
            tail = message.rsplit(")", 1)[-1].strip()
            detail = tail
        attempts = 0
        if "attempt=" in message:
            try:
                attempts = int(message.split("attempt=")[1].split()[0])
            except (IndexError, ValueError):
                attempts = 0
        with self._lock:
            snap = self.snapshot
            snap.state = state
            snap.phase = STATE_CN.get(state, state)
            snap.steps.append((state, elapsed, detail if ok else f"FAIL {detail}"))
            snap.state_elapsed_ms = elapsed
            if attempts:
                snap.attempts = attempts
            if state in ("BUYING", "SELECT_SESSION", "SELECT_PRICE", "CONFIRM", "SELECT_VIEWER", "SUBMIT"):
                snap.chain_ms += elapsed

    def on_takeover(self, message: str) -> None:
        with self._lock:
            snap = self.snapshot
            snap.waiting_for_human = True
            for reason in ("slider", "seat", "payment", "viewer_confirm"):
                if reason in message:
                    snap.takeover_reason = reason
                    break

    def on_result(self, message: str) -> None:
        with self._lock:
            snap = self.snapshot
            snap.message = message
            if "SUCCESS" in message:
                snap.phase = "成功：请立刻手动付款"
            elif "SOLD_OUT" in message:
                snap.phase = "售罄"
            elif "RISK_STOP" in message:
                snap.phase = "风控停机"
            elif "TAKEOVER" in message and "DONE" not in message:
                snap.waiting_for_human = True
            elif "PRECHECK_FAIL" in message:
                snap.phase = "自检未通过"

    # ---------------------------------------------------------- 运行控制
    def start(self, target, *, name: str = "ticketbot-run") -> None:
        """在后台线程里跑 target(stop_event, human_event)。"""
        self.reset_run()
        with self._lock:
            self.snapshot.running = True
        self.started_at = time.time()

        def _runner() -> None:
            try:
                code = target(self.stop_event, self.human_event)
            except BaseException as exc:  # noqa: BLE001 - 线程里兜底，转成界面提示
                self.events.put(("error", str(exc)))
                code = 1
            finally:
                with self._lock:
                    self.snapshot.running = False
                    self.snapshot.finished = True
                    self.snapshot.exit_code = code
                self.events.put(("done", code))
                if self.logger is not None:
                    for handler in list(self.logger.handlers):
                        if isinstance(handler, logging.FileHandler):
                            try:
                                handler.flush()
                                handler.close()
                            except Exception:
                                pass
                            self.logger.removeHandler(handler)

        self.thread = threading.Thread(target=_runner, name=name, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()

    def confirm_human(self) -> None:
        with self._lock:
            self.snapshot.waiting_for_human = False
        self.human_event.set()

    @property
    def running(self) -> bool:
        return self.snapshot.running

    def elapsed(self) -> float:
        if not self.started_at:
            return 0.0
        return time.time() - self.started_at

    def snapshot_copy(self) -> RunSnapshot:
        with self._lock:
            snap = self.snapshot
            return RunSnapshot(
                phase=snap.phase,
                state=snap.state,
                running=snap.running,
                finished=snap.finished,
                exit_code=snap.exit_code,
                message=snap.message,
                started_at=snap.started_at,
                state_elapsed_ms=snap.state_elapsed_ms,
                steps=list(snap.steps),
                risk_count=snap.risk_count,
                attempts=snap.attempts,
                chain_ms=snap.chain_ms,
                takeover_reason=snap.takeover_reason,
                waiting_for_human=snap.waiting_for_human,
                ntp_offset_s=snap.ntp_offset_s,
                scrcpy_ready=snap.scrcpy_ready,
                takeover_screenshot=snap.takeover_screenshot,
            )
