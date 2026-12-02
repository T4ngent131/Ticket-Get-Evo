"""路径解析：同时支持源码运行与 PyInstaller 打包后的 exe。

打包后的关键差异：
  · 资源（内置 config/selectors 模板）在 sys._MEIPASS 里，是临时解压目录
  · 用户可编辑的 config/selectors 和 logs 必须放在 exe 同目录，不能放临时目录
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

BUNDLED = ("config", "selectors")


def safe_print(message: str, *, error: bool = False) -> None:
    """在打包成无控制台的 exe 后 sys.stdout/stderr 是 None，这里安全输出。"""
    import sys as _sys

    stream = _sys.stderr if error else _sys.stdout
    if stream is None:
        return
    try:
        stream.write(message + "\n")
        stream.flush()
    except Exception:
        pass


def is_frozen() -> bool:
    """当前是否运行在打包后的可执行文件里。"""
    return bool(getattr(sys, "frozen", False))


def resource_root() -> Path:
    """只读资源根目录（源码模式=项目根；exe 模式=解压目录）。"""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parents[1]


def _is_dir_writable(path: Path) -> bool:
    """探测目录是否可写（Program Files 等只读目录返回 False）。"""
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".write_test_{os.getpid()}"
        probe.write_bytes(b"")
        probe.unlink(missing_ok=True)
        return True
    except Exception:
        return False


def writable_root() -> Path:
    """可写根目录：日志、用户配置放这里（exe 旁不可写时自动回退到 %APPDATA%\\TicketBot）。"""
    if is_frozen():
        exe_dir = Path(sys.executable).resolve().parent
        if _is_dir_writable(exe_dir):
            return exe_dir
        appdata = os.environ.get("APPDATA", "").strip()
        fallback = (Path(appdata) / "TicketBot") if appdata else (Path.home() / "TicketBot")
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback
    return Path(__file__).resolve().parents[1]


def setup_bundled_adb() -> Path | None:
    """若随包内置了 adb/adb.exe，将其目录前置加入 PATH 并设置 ADBUTILS_ADB_PATH。"""
    candidates = [
        writable_root() / "adb" / "adb.exe",
        resource_root() / "adb" / "adb.exe",
    ]
    if is_frozen():
        candidates.append(Path(sys.executable).resolve().parent / "adb" / "adb.exe")

    for adb_exe in candidates:
        if adb_exe.is_file():
            adb_dir = str(adb_exe.parent)
            current_path = os.environ.get("PATH", "")
            parts = [p for p in current_path.split(os.pathsep) if p]
            if adb_dir not in parts:
                os.environ["PATH"] = os.pathsep.join([adb_dir, *parts])
            os.environ.setdefault("ADBUTILS_ADB_PATH", str(adb_exe))
            return adb_exe
    return None


def ensure_user_data(*, verbose: bool = False) -> None:
    """首次运行时把内置模板复制到 exe 旁边，让用户可以直接编辑。

    已存在则不覆盖（用户改过的配置不能被冲掉）。
    """
    if not is_frozen():
        return
    root = writable_root()
    bundled = resource_root()
    for name in BUNDLED:
        target = root / name
        if target.exists():
            continue
        source = bundled / name
        if not source.is_dir():
            continue
        try:
            shutil.copytree(source, target)
            if verbose:
                safe_print(f"已初始化 {name}/ → {target}")
        except Exception as exc:  # 权限问题不该阻断启动
            if verbose:
                safe_print(f"初始化 {name}/ 失败：{exc}", error=True)


def data_dir(*parts: str) -> Path:
    """取可写目录下的子路径，并确保父目录存在。"""
    path = writable_root().joinpath(*parts)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def resolve_resource(*parts: str) -> Path:
    """优先用用户目录下的文件，找不到时退回内置资源。"""
    user = writable_root().joinpath(*parts)
    if user.exists():
        return user
    return resource_root().joinpath(*parts)
