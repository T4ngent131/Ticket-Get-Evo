"""打包入口：PyInstaller 从这里启动图形界面。

源码运行时等价于 python -m gui，打包后作为 exe 的主入口。
窗口模式下 sys.stdout/stderr 为空，所以这里把所有未捕获异常写进 exe 旁边的 crash.log。
"""

import sys
from pathlib import Path


def _write_crash(exc_type, exc_value, exc_tb) -> None:
    """把未捕获异常写到 exe 同目录的 crash.log，方便排查打包后的问题。"""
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
    try:
        import tkinter.messagebox as mb

        mb.showerror("启动失败", f"{exc_type.__name__}: {exc_value}\n\n详情见 crash.log")
    except Exception:
        pass


def main() -> int:
    import traceback

    try:
        from core.paths import ensure_user_data, setup_bundled_adb

        ensure_user_data(verbose=True)
        setup_bundled_adb()
        if "--tk" not in sys.argv:
            try:
                from gui.webview_app import main as webview_main

                return webview_main()
            except BaseException:
                _write_crash(*sys.exc_info())
        from gui.app import main as gui_main

        return gui_main()
    except SystemExit:
        raise
    except BaseException:
        _write_crash(*sys.exc_info())
        return 1


if __name__ == "__main__":
    sys.excepthook = _write_crash
    sys.exit(main())
