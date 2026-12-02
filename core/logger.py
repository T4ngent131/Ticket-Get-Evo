"""日志系统：控制台与文件双写，统一 [时间] [级别] [模块] 内容 格式，并提供本次运行的截图路径。"""

from __future__ import annotations

import logging
import os
import sys
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterator

from core.paths import writable_root

RESULT_LEVEL = 25
logging.addLevelName(RESULT_LEVEL, "RESULT")

LOG_FORMAT = "[%(asctime)s.%(msecs)03d] [%(levelname)s] [%(module)s] %(message)s"
DATE_FORMAT = "%H:%M:%S"

_INVALID_CHARS = '<>:"/\\|?*'


def safe_name(text: str, fallback: str = "run") -> str:
    """把场次名等自由文本转成安全的文件名片段。"""
    cleaned = "".join("_" if ch in _INVALID_CHARS or ch.isspace() else ch for ch in str(text)).strip("._")
    cleaned = cleaned[:60].strip("._")
    return cleaned or fallback


class BotLogger(logging.Logger):
    """带 RESULT 级别、运行前缀和截图路径的 Logger。"""

    log_file: Path | None = None
    run_prefix: str = "run"
    log_dir: Path | None = None

    def result(self, message: str, *args, **kwargs) -> None:
        """输出最终结果日志（SUCCESS / SOLD_OUT / RISK_STOP / TAKEOVER 各一行）。"""
        kwargs.setdefault("stacklevel", 3)  # 让日志里的 [模块] 指向真正调用方
        self.log(RESULT_LEVEL, message, *args, **kwargs)

    def screenshot_path(self, tag: str = "shot") -> Path:
        """生成本次运行日志同前缀的截图路径（不创建文件）。"""
        base = self.log_dir or (writable_root() / "logs")
        return base / f"{self.run_prefix}_{safe_name(tag, 'shot')}.png"


def setup_logger(
    show_name: str,
    log_dir: Path | str | None = None,
    *,
    console: bool = True,
    prefix_hint: str = "",
) -> BotLogger:
    """创建同时写控制台与 logs/<场次名>_<YYYYMMDD_HHMMSS>.log 的日志器。

    参数:
        show_name: 演出名，仅用于日志文件名与可读性。
        log_dir: 日志目录，默认项目根下 logs/。
        console: 是否同时输出到控制台；TUI 模式下传 False（界面自己画）。
        prefix_hint: 追加到文件名末尾的标记，用于区分不同入口（如 gui / tui）。
    返回:
        BotLogger 实例（带 result() 与 screenshot_path()）。
    """
    try:  # Windows 控制台默认可能是 GBK，尽量切 UTF-8，切不了就保持原样
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass

    logging.setLoggerClass(BotLogger)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    suffix = f"_{safe_name(prefix_hint)}" if prefix_hint else ""
    prefix = f"{safe_name(show_name)}_{stamp}{suffix}"

    if log_dir is not None:
        logs = Path(log_dir)
    else:
        # 允许用环境变量把日志目录指到别处（测试/CI 用，避免污染项目的 logs/）
        override = os.environ.get("TICKETBOT_LOG_DIR", "").strip()
        logs = Path(override) if override else (writable_root() / "logs")
    logs.mkdir(parents=True, exist_ok=True)
    log_file = logs / f"{prefix}.log"
    index = 2
    while log_file.exists():  # 同一秒内多次启动时避免互相覆盖
        log_file = logs / f"{prefix}_{index}.log"
        index += 1
    if log_file.stem != prefix:
        prefix = log_file.stem

    logger = logging.getLogger(f"ticketbot.{prefix}")
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)

    formatter = logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT)

    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(formatter)

    console_handler = logging.StreamHandler(stream=sys.stdout)
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(formatter)

    logger.addHandler(file_handler)
    if console:
        logger.addHandler(console_handler)
    logger.log_file = log_file
    logger.log_dir = logs
    logger.run_prefix = prefix
    return logger  # type: ignore[return-value]


def close_logger(logger: logging.Logger | None) -> None:
    """关闭并移除 logger 的所有 handler，同时从 loggerDict 清理引用，防止句柄与内存泄漏。"""
    if logger is None:
        return
    for handler in list(logger.handlers):
        try:
            if isinstance(handler, logging.FileHandler):
                handler.flush()
                handler.close()
        except Exception:
            pass
        try:
            logger.removeHandler(handler)
        except Exception:
            pass
    logging.Logger.manager.loggerDict.pop(logger.name, None)


@contextmanager
def session_logger(
    show_name: str,
    log_dir: Path | str | None = None,
    *,
    console: bool = True,
    prefix_hint: str = "",
) -> Iterator[BotLogger]:
    """上下文管理器：进入时创建 BotLogger，退出时自动关闭文件句柄。"""
    logger = setup_logger(show_name, log_dir=log_dir, console=console, prefix_hint=prefix_hint)
    try:
        yield logger
    finally:
        close_logger(logger)


def log_result(logger: logging.Logger, message: str, *args) -> None:
    """输出 RESULT 级别日志；传入普通 Logger 时退化为带前缀的 info，保证 core 不挑日志器。"""
    fn = getattr(logger, "result", None)
    if callable(fn):
        fn(message, *args)
    else:
        logger.info("[RESULT] " + message, *args)


def elapsed_ms(start: float) -> int:
    """把 perf_counter 起点换算成整数毫秒耗时。"""
    import time

    return int((time.perf_counter() - start) * 1000)


def format_elapsed(ms: int) -> str:
    """统一的耗时展示格式，例如 (+123ms)。"""
    return f"(+{int(ms)}ms)"
