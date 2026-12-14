"""把 GUI 打包成 Windows 可执行文件（PyInstaller）。

用法：
    python tools/build_exe.py            # 产出 dist/抢票框架/抢票框架.exe（单目录，启动快）
    python tools/build_exe.py --onefile  # 产出 dist/抢票框架.exe（单文件，启动稍慢）

为什么默认用「单目录」：
    · 启动快（单文件每次都要解压到临时目录）
    · 误报毒概率更低
    · 用户配置能直接放在 exe 旁边，改起来方便
单文件版仍然提供：适合只想要一个文件发出去。
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.version import APP_VERSION

ROOT = Path(__file__).resolve().parents[1]
# exe 文件名必须用 ASCII：PyInstaller 的 bootloader 在中文路径下会报
# "Failed to start embedded python interpreter!"。界面标题仍是中文。
APP_NAME = "TicketBot"
ENTRY = ROOT / "app_launcher.py"
ICON = ROOT / "assets" / "app.ico"

# 必须随包一起带的只读资源
DATAS = [
    ("config", "config"),
    ("selectors", "selectors"),
    ("assets", "assets"),
    ("ui/dist", "ui_dist"),
]

HIDDEN_IMPORTS = [
    "yaml",
    "ntplib",
    "uiautomator2",
    "adbutils",
    "lxml",
    "lxml.etree",
    "tzdata",
    "tkinter",
    "tkinter.ttk",
    "tkinter.font",
    "tkinter.filedialog",
    "tkinter.messagebox",
    "rapidocr_onnxruntime",
    "onnxruntime",
    "cv2",
    "numpy",
    "pyclipper",
    "shapely",
    "av",
    "webview",
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
    "clr_loader",
    "pythonnet",
    "bottle",
    "proxy_tools",
]

COLLECT_DATA = [
    "uiautomator2",
    "adbutils",
    "tzdata",
    "rapidocr_onnxruntime",
    "webview",
    "clr_loader",
    "pythonnet",
]

COLLECT_BINARIES = [
    "onnxruntime",
    "av",
    "webview",
    "clr_loader",
    "pythonnet",
]

# 明确排除的重型/无关模块，减小体积。
# 注意：不要排除 email / http / html / xmlrpc —— urllib.parse、urllib.request
# 这些标准库会间接 import 它们，排除后运行期会 ModuleNotFoundError。
# 也不要排除 PIL / numpy / cv2 —— uiautomator2 依赖 PIL，rapidocr-onnxruntime 依赖 numpy/cv2。
EXCLUDES = [
    "pandas", "matplotlib", "scipy",
    "unittest", "pydoc", "doctest", "test", "tests",
    "pdb", "setuptools", "pip", "wheel",
]


def check_env() -> None:
    """检查打包依赖是否就绪。"""
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print("缺少 PyInstaller：python -m pip install pyinstaller", file=sys.stderr)
        raise SystemExit(2)
    if not ICON.is_file():
        print(f"图标不存在：{ICON}（先运行 python tools/make_logo.py）", file=sys.stderr)
        raise SystemExit(2)
    if not ENTRY.is_file():
        print(f"入口不存在：{ENTRY}", file=sys.stderr)
        raise SystemExit(2)


def _find_adb_source() -> Path | None:
    """查找本机 adb.exe 所在目录（优先 adbutils/binaries，其次 PATH）。"""
    try:
        import adbutils

        candidate = Path(adbutils.__file__).resolve().parent / "binaries" / "adb.exe"
        if candidate.is_file():
            return candidate.parent
    except Exception:
        pass
    which_adb = shutil.which("adb")
    if which_adb:
        p = Path(which_adb).resolve()
        if p.is_file():
            return p.parent
    return None


def bundle_adb(target_dir: Path) -> bool:
    """把 adb.exe 及依赖 DLL 复制到 dist/TicketBot/adb/。"""
    src_dir = _find_adb_source()
    if src_dir is None:
        print("警告：未找到 adb.exe，跳过内置 adb", file=sys.stderr)
        return False
    adb_out = target_dir / "adb"
    adb_out.mkdir(parents=True, exist_ok=True)
    copied = 0
    for name in ("adb.exe", "AdbWinApi.dll", "AdbWinUsbApi.dll"):
        src = src_dir / name
        if src.is_file():
            shutil.copy2(src, adb_out / name)
            copied += 1
    if not (adb_out / "adb.exe").is_file():
        print("警告：adb.exe 复制失败", file=sys.stderr)
        return False
    print(f"已内置 adb（{copied} 个文件）→ {adb_out}")
    return True


def find_iscc() -> Path | None:
    """查找 Inno Setup 6 编译器 ISCC.exe。"""
    which = shutil.which("iscc")
    if which:
        return Path(which)
    candidates = [
        Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
        Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
    ]
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        candidates.append(Path(local_app) / "Programs" / "Inno Setup 6" / "ISCC.exe")
    for path in candidates:
        if path.is_file():
            return path
    return None


def build(onefile: bool, clean: bool, *, console: bool = False, with_adb: bool = True) -> int:
    """调用 PyInstaller 完成打包。"""
    dist = ROOT / "dist"
    work = ROOT / "build"
    if clean:
        for path in (dist, work):
            if path.exists():
                shutil.rmtree(path, ignore_errors=True)

    args = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--console" if console else "--windowed",
        "--name", APP_NAME,
        "--icon", str(ICON),
        "--distpath", str(dist),
        "--workpath", str(work),
        "--specpath", str(work),
    ]
    if onefile:
        args.append("--onefile")
    for source, target in DATAS:
        sep = ";" if sys.platform.startswith("win") else ":"
        args += ["--add-data", f"{ROOT / source}{sep}{target}"]
    for pkg in COLLECT_DATA:
        args += ["--collect-data", pkg]
    for pkg in COLLECT_BINARIES:
        args += ["--collect-binaries", pkg]
    for module in HIDDEN_IMPORTS:
        args += ["--hidden-import", module]
    for module in EXCLUDES:
        args += ["--exclude-module", module]
    args.append(str(ENTRY))

    print("执行：", " ".join(args))
    result = subprocess.run(args, cwd=str(ROOT))
    if result.returncode != 0:
        print(f"打包失败，退出码 {result.returncode}", file=sys.stderr)
        return result.returncode

    if onefile:
        exe = dist / f"{APP_NAME}.exe"
    else:
        exe = dist / APP_NAME / f"{APP_NAME}.exe"
        if with_adb and exe.is_file():
            bundle_adb(exe.parent)
    if exe.is_file():
        size_mb = exe.stat().st_size / (1024 * 1024)
        print(f"\n完成：{exe}")
        print(f"体积：{size_mb:.1f} MB")
        print("首次运行会在 exe 旁边生成 config/ selectors/ logs/ 三个目录。")
        return 0
    print("打包进程成功但没找到 exe，请检查 dist 目录", file=sys.stderr)
    return 1


def build_sidecar(clean: bool, *, with_adb: bool = True, tauri_exe: Path | None = None) -> int:
    """把 api_launcher.py 打成 ticketbot-api.exe sidecar，并与 Tauri 主程序合并到 dist/TicketBot/。"""
    dist = ROOT / "dist"
    work = ROOT / "build"
    if clean:
        for path in (dist, work):
            if path.exists():
                shutil.rmtree(path, ignore_errors=True)

    api_entry = ROOT / "api_launcher.py"
    if not api_entry.is_file():
        print(f"Sidecar 入口不存在：{api_entry}", file=sys.stderr)
        return 2

    sidecar_name = "ticketbot-api"
    args = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--console",
        "--name", sidecar_name,
        "--distpath", str(dist),
        "--workpath", str(work),
        "--specpath", str(work),
    ]
    for source, target in DATAS:
        sep = ";" if sys.platform.startswith("win") else ":"
        args += ["--add-data", f"{ROOT / source}{sep}{target}"]
    for pkg in COLLECT_DATA:
        args += ["--collect-data", pkg]
    for pkg in COLLECT_BINARIES:
        args += ["--collect-binaries", pkg]
    for module in HIDDEN_IMPORTS:
        args += ["--hidden-import", module]
    for module in EXCLUDES:
        args += ["--exclude-module", module]
    args.append(str(api_entry))

    print("执行 Sidecar 打包：", " ".join(args))
    result = subprocess.run(args, cwd=str(ROOT))
    if result.returncode != 0:
        print(f"Sidecar 打包失败，退出码 {result.returncode}", file=sys.stderr)
        return result.returncode

    raw_dir = dist / sidecar_name
    target_dir = dist / APP_NAME
    if target_dir.exists():
        shutil.rmtree(target_dir, ignore_errors=True)
    raw_dir.rename(target_dir)

    sidecar_exe = target_dir / f"{sidecar_name}.exe"
    if not sidecar_exe.is_file():
        print(f"未找到 Sidecar 可执行文件：{sidecar_exe}", file=sys.stderr)
        return 1
    if with_adb:
        bundle_adb(target_dir)
    if tauri_exe is not None:
        if not tauri_exe.is_file():
            print(f"未找到 Tauri 主程序：{tauri_exe}", file=sys.stderr)
            return 2
        shutil.copy2(tauri_exe, target_dir / f"{APP_NAME}.exe")
        print(f"已合入 Tauri 主程序 → {target_dir / f'{APP_NAME}.exe'}")
    return 0


def build_installer(version: str) -> int:
    """调用 Inno Setup 把 dist/TicketBot 打包成 Setup 安装程序。"""
    iscc = find_iscc()
    if iscc is None:
        print("未找到 Inno Setup 6 (ISCC.exe)，请先执行: winget install JRSoftware.InnoSetup", file=sys.stderr)
        return 2
    iss = ROOT / "tools" / "installer.iss"
    if not iss.is_file():
        print(f"安装脚本不存在：{iss}", file=sys.stderr)
        return 2
    cmd = [
        str(iscc),
        f"/DMyAppVersion={version}",
        f"/DSourceDistDir={ROOT / 'dist' / APP_NAME}",
        f"/DOutputDistDir={ROOT / 'dist'}",
    ]
    if (iscc.parent / "Languages" / "ChineseSimplified.isl").is_file():
        cmd.append("/DUseChinese=1")
    cmd.append(str(iss))
    print("执行：", " ".join(cmd))
    res = subprocess.run(cmd, cwd=str(ROOT))
    if res.returncode != 0:
        print(f"安装包编译失败，退出码 {res.returncode}", file=sys.stderr)
        return res.returncode
    setup_exe = ROOT / "dist" / f"{APP_NAME}-Setup-{version}.exe"
    if setup_exe.is_file():
        h = hashlib.sha256()
        with setup_exe.open("rb") as handle:
            while True:
                chunk = handle.read(65536)
                if not chunk:
                    break
                h.update(chunk)
        sha_file = ROOT / "dist" / f"{APP_NAME}-Setup-{version}.exe.sha256"
        sha_file.write_text(f"{h.hexdigest()}  {setup_exe.name}\n", encoding="utf-8")
        size_mb = setup_exe.stat().st_size / (1024 * 1024)
        print(f"\n安装包完成：{setup_exe} ({size_mb:.1f} MB)")
        print(f"SHA256 文件：{sha_file}")
        return 0
    print("ISCC 成功但未找到安装包文件", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="打包抢票框架 GUI 为 exe / Setup 安装包")
    parser.add_argument("--onefile", action="store_true", help="打成单个 exe（启动稍慢）")
    parser.add_argument("--no-clean", action="store_true", help="保留上次的 build/dist")
    parser.add_argument("--console", action="store_true", help="带控制台窗口（排查启动闪退用）")
    parser.add_argument("--no-adb", action="store_true", help="不内置 adb.exe")
    parser.add_argument("--installer", action="store_true", help="继续用 Inno Setup 生成 Setup.exe 安装包")
    parser.add_argument("--sidecar", action="store_true", help="打包 Python API Sidecar (ticketbot-api.exe)")
    parser.add_argument("--tauri-exe", default="", help="将编译好的 Tauri 主程序复制为 dist/TicketBot/TicketBot.exe")
    parser.add_argument("--version", default=APP_VERSION, help=f"安装包版本号（默认 {APP_VERSION}）")
    args = parser.parse_args(argv)
    check_env()
    if args.sidecar:
        tauri_path = Path(args.tauri_exe) if args.tauri_exe else None
        rc = build_sidecar(
            clean=not args.no_clean,
            with_adb=not args.no_adb,
            tauri_exe=tauri_path,
        )
    else:
        rc = build(
            onefile=args.onefile and not args.installer,
            clean=not args.no_clean,
            console=args.console,
            with_adb=not args.no_adb,
        )
    if rc != 0:
        return rc
    if args.installer:
        return build_installer(args.version)
    return 0


if __name__ == "__main__":
    sys.exit(main())
