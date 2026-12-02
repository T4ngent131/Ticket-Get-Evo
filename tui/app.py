"""TUI 主程序：键盘事件循环 + 渲染循环 + 后台抢票任务调度。

用法：
    python -m tui              # 正常启动（真机）
    python -m tui --mock       # 演示模式（内置模拟设备，不需要真机）
    python -m tui --config config/shows/example.yaml
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.config_loader import load_config
from core.errors import ConfigError
from core.logger import setup_logger
from core.paths import resolve_resource
from tui import ansi, keys as keymod, views
from tui.screen import Screen
from tui.state import AppState

FRAME_INTERVAL = 0.12
CONFIG_DIR = resolve_resource("config", "shows")


def discover_configs(config_dir: Path | None = None) -> list[Path]:
    """列出 config/shows 下的全部场次配置。"""
    directory = config_dir if config_dir is not None else resolve_resource("config", "shows")
    if not directory.is_dir():
        return []
    return sorted(path for path in directory.glob("*.yaml") if path.is_file())


def error_banner(message: str) -> str:
    return f"{ansi.BG['red']}{ansi.paint(f' {message} ', 'black', bold=True)}{ansi.RESET}"


class TuiApp:
    """终端控制台。"""

    def __init__(self, config_paths: list[Path], *, mock: bool = False, initial: int = 0) -> None:
        self.config_paths = config_paths
        self.mock = mock
        self.index = initial
        self.state = AppState()
        self.scroll = 0
        self.show_all_levels = False
        self.help_visible = False
        self.message = ""
        self.message_until = 0.0
        self.cfg = None
        self.running = True
        self._last_frame_key = None
        self._last_render = 0.0
        self._log_version = -1
        self._reload_config()

    # ---------------------------------------------------------- 配置
    @property
    def config_path(self) -> Path | None:
        if not self.config_paths:
            return None
        self.index = min(self.index, len(self.config_paths) - 1)
        return self.config_paths[self.index]

    @property
    def config_name(self) -> str:
        path = self.config_path
        return path.name if path else "(未找到 config/shows/*.yaml)"

    def _reload_config(self) -> None:
        path = self.config_path
        if path is None:
            self.cfg = None
            return
        try:
            self.cfg = load_config(path)
        except ConfigError as exc:
            self.cfg = None
            self.flash(f"配置读取失败：{exc}", error=True)

    def flash(self, message: str, *, error: bool = False) -> None:
        self.message = message
        self.message_until = time.time() + (6.0 if error else 3.5)

    # ---------------------------------------------------------- 动作
    def start_precheck(self) -> None:
        self._start("precheck", "自检")

    def start_run(self) -> None:
        self._start("run", "完整流程")

    def start_leak(self) -> None:
        self._start("leak", "捡漏")

    def _start(self, mode: str, label: str) -> None:
        if self.state.running:
            self.flash("已经有任务在跑，先按 x 停止", error=True)
            return
        path = self.config_path
        if path is None:
            self.flash("没有可用的场次配置，请在 config/shows/ 下放一个 yaml", error=True)
            return
        try:
            cfg = load_config(path)
        except ConfigError as exc:
            self.flash(f"配置错误：{exc}", error=True)
            return
        self.cfg = cfg
        self.state.logs.clear()
        self.scroll = 0
        logger = setup_logger(f"{cfg.show.name}-{label}", console=False, prefix_hint="tui")
        self.state.attach_logger(logger)
        logger.info("TUI 启动「%s」模式，配置 %s", label, path.name)
        if self.mock:
            logger.info("演示模式：使用内置模拟设备，不会操作真手机")

        def target(stop_event, human_event):
            from tui.runner import run_session

            return run_session(
                path,
                logger,
                mock=self.mock,
                mode=mode,
                stop_event=stop_event,
                human_event=human_event,
                on_takeover=lambda reason: None,
                on_phase=lambda name: self.flash(f"阶段：{name}"),
            )

        self.state.start(target)
        self.flash(f"已启动：{label}")

    def stop_run(self) -> None:
        if self.state.running:
            self.state.stop()
            self.flash("已请求停止…")
        else:
            self.flash("当前没有在跑的任务")

    # ---------------------------------------------------------- 输入
    def handle_key(self, key: str | None) -> bool:
        """处理一个按键；返回 False 表示退出。"""
        if key is None:
            return True
        if key in ("q", "Q", keymod.KEY_CTRL_C):
            if self.state.running:
                self.state.stop()
                self.flash("正在停止任务并退出…")
                for _ in range(40):
                    if not self.state.running:
                        break
                    time.sleep(0.05)
            return False
        if key in ("s", "S"):
            self.start_run()
        elif key in ("p", "P"):
            self.start_precheck()
        elif key in ("l", "L"):
            self.start_leak()
        elif key in ("x", "X"):
            self.stop_run()
        elif key == keymod.KEY_UP:
            self.scroll = min(self.scroll + 1, max(0, self._log_count() - 1))
        elif key == keymod.KEY_DOWN:
            self.scroll = max(0, self.scroll - 1)
        elif key in ("f", "F"):
            self.show_all_levels = not self.show_all_levels
            self.flash("显示调试日志" if self.show_all_levels else "隐藏调试日志")
        elif key in ("c", "C"):
            self.state.logs.clear()
            self.scroll = 0
        elif key in ("h", "H", "?"):
            self.help_visible = not self.help_visible
        elif key in ("n", "N", keymod.KEY_TAB):
            if self.state.running:
                self.flash("任务运行中不能切换配置", error=True)
            else:
                self.index = (self.index + 1) % max(1, len(self.config_paths))
                self._reload_config()
                self.flash(f"已切换配置：{self.config_name}")
        elif key == keymod.KEY_ENTER:
            if self.state.snapshot_copy().waiting_for_human:
                self.state.confirm_human()
                self.flash("已确认人工处理完成，脚本继续")
        return True

    def _log_count(self) -> int:
        lines, _ = self.state.logs.snapshot()
        return len(lines)

    # ---------------------------------------------------------- 主循环
    def run(self) -> int:
        with Screen() as screen, keymod.KeyReader() as reader:
            last_render = 0.0
            while self.running:
                # 键盘
                while True:
                    key = reader.poll()
                    if key is None:
                        break
                    if not self.handle_key(key):
                        self.running = False
                        break
                if not self.running:
                    break

                # 任务结束提示
                try:
                    event, payload = self.state.events.get_nowait()
                except Exception:
                    event = None
                    payload = None
                if event == "done":
                    snap = self.state.snapshot_copy()
                    if snap.exit_code == 0:
                        self.flash("任务完成（退出码 0）")
                    else:
                        self.flash(f"任务结束，退出码 {snap.exit_code}", error=True)
                elif event == "error":
                    self.flash(f"任务异常：{payload}", error=True)

                # 渲染（限帧）
                now = time.time()
                if now - last_render >= FRAME_INTERVAL:
                    last_render = now
                    self.render(screen)
                time.sleep(0.02)
        return 0

    def render(self, screen: Screen) -> None:
        width, height = screen.refresh_size()
        snap = self.state.snapshot_copy()
        logs, _version = self.state.logs.snapshot()
        message = self.message if time.time() < self.message_until else ""
        lines = views.render_frame(
            width,
            height,
            snap,
            self.cfg,
            logs,
            self.scroll,
            self.show_all_levels,
            self.mock,
            self.config_name,
            message,
            self.help_visible,
        )
        screen.draw(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="抢票框架 TUI 控制台")
    parser.add_argument("--config", default="", help="指定场次配置；不给则列出 config/shows/*.yaml 供切换")
    parser.add_argument("--mock", action="store_true", help="演示模式：用内置模拟设备，不需要真机")
    parser.add_argument("--list", action="store_true", help="只打印可用配置后退出")
    args = parser.parse_args(argv)

    if args.config:
        path = Path(args.config)
        if not path.is_absolute():
            path = Path.cwd() / path
        if not path.is_file():
            print(f"配置文件不存在：{path}", file=sys.stderr)
            return 1
        configs = [path]
    else:
        configs = discover_configs()

    if args.list:
        if not configs:
            print("config/shows/ 下没有 yaml 配置")
            return 1
        for path in configs:
            print(path)
        return 0

    if not configs:
        print("没有找到场次配置：请先在 config/shows/ 下放一个 yaml（可复制 example.yaml）", file=sys.stderr)
        return 1

    try:
        app = TuiApp(configs, mock=args.mock)
    except Exception as exc:  # noqa: BLE001
        print(f"启动 TUI 失败：{exc}", file=sys.stderr)
        return 1

    if not sys.stdout.isatty():
        # 非交互环境（管道/CI）下不进全屏，直接给出可读摘要，避免刷屏
        print("当前不是交互式终端，无法进入 TUI 全屏界面。")
        print(f"配置：{app.config_name}（共 {len(configs)} 份）")
        print("请在真实终端里运行： python -m tui" + (" --mock" if args.mock else ""))
        return 0

    return app.run()


if __name__ == "__main__":
    sys.exit(main())
