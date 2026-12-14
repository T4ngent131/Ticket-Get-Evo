"""Sidecar 打包入口：PyInstaller 从这里启动本地 API/SSE 服务（无 Tkinter 依赖）。"""

import sys
from pathlib import Path


def _write_crash(exc_type, exc_value, exc_tb) -> None:
    import traceback

    try:
        try:
            from core.paths import writable_root

            base = writable_root()
        except Exception:
            base = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
        with (base / "crash.log").open("a", encoding="utf-8") as handle:
            handle.write("=" * 60 + "\n")
            traceback.print_exception(exc_type, exc_value, exc_tb, file=handle)
    except Exception:
        pass


def main() -> int:
    try:
        from core.paths import ensure_user_data, setup_bundled_adb

        ensure_user_data(verbose=False)
        setup_bundled_adb()
        from core.api_server import main as api_main

        return api_main()
    except SystemExit:
        raise
    except BaseException:
        _write_crash(*sys.exc_info())
        return 1


if __name__ == "__main__":
    sys.excepthook = _write_crash
    sys.exit(main())
