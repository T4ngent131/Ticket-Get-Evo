"""向后兼容转发层：统一会话编排已下沉至 core/runner.py。"""

from core.runner import (
    EXIT_OTHER,
    EXIT_PRECHECK,
    EXIT_RISK,
    EXIT_SOLD_OUT,
    EXIT_OK,
    TAKEOVER_HINT,
    StopRequested,
    build_device,
    make_sleep,
    make_wait_human,
    result_log,
    run_session,
    try_launch_scrcpy,
)

__all__ = [
    "EXIT_OK",
    "EXIT_OTHER",
    "EXIT_PRECHECK",
    "EXIT_RISK",
    "EXIT_SOLD_OUT",
    "TAKEOVER_HINT",
    "StopRequested",
    "build_device",
    "make_sleep",
    "make_wait_human",
    "result_log",
    "run_session",
    "try_launch_scrcpy",
]
