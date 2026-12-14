"""PyWebView 桌面壳：使用 Windows 原生 Edge WebView2 渲染 React/TS 新 UI，内嵌本地 API/SSE 服务。"""

from __future__ import annotations

import secrets
import sys
import threading
from pathlib import Path

from core.api_server import ApiRuntime, TicketBotApiServer
from core.paths import resolve_resource


def resolve_ui_dist() -> Path | None:
    """定位前端构建产物目录（支持打包后 ui_dist 与源码 ui/dist）。"""
    bundled = resolve_resource("ui_dist")
    if (bundled / "index.html").is_file():
        return bundled
    dev = Path(__file__).resolve().parents[1] / "ui" / "dist"
    if (dev / "index.html").is_file():
        return dev
    return None


class _JsBridge:
    def __init__(self, runtime: ApiRuntime, server: TicketBotApiServer) -> None:
        self._runtime = runtime
        self._server = server
        self._window = None

    def _set_window(self, window) -> None:
        self._window = window

    def exit_app(self) -> None:
        if self._runtime.app_state.running:
            self._runtime.app_state.stop()
        self._runtime.update_manager.cancel_download()
        threading.Thread(target=self._server.shutdown, daemon=True).start()
        if self._window is not None:
            try:
                self._window.destroy()
            except Exception:
                pass

    def pick_installer_file(self) -> str:
        if self._window is None:
            return ""
        try:
            import webview

            picked = self._window.create_file_dialog(
                webview.OPEN_DIALOG,
                file_types=("安装包 (*.exe)",),
            )
            if picked and len(picked) > 0:
                return str(picked[0])
        except Exception:
            pass
        return ""


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    mock = "--mock" in args

    ui_dist = resolve_ui_dist()
    if ui_dist is None:
        raise RuntimeError("未找到前端构建产物 ui_dist/index.html")

    import webview

    token = secrets.token_urlsafe(24)
    runtime = ApiRuntime(mock_default=mock)
    server = TicketBotApiServer(("127.0.0.1", 0), runtime, token=token, static_dir=ui_dist)
    port = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, name="ticketbot-api", daemon=True)
    srv_thread.start()

    bridge = _JsBridge(runtime, server)
    url = f"http://127.0.0.1:{port}/"
    window = webview.create_window(
        "Ticket-Get · 真机抢票助手",
        url,
        width=1180,
        height=760,
        min_size=(980, 660),
        js_api=bridge,
        background_color="#F7F7F5",
    )
    bridge._set_window(window)

    try:
        webview.start(gui="edgechromium")
    finally:
        if runtime.app_state.running:
            runtime.app_state.stop()
        runtime.update_manager.cancel_download()
        try:
            server.shutdown()
            server.server_close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
