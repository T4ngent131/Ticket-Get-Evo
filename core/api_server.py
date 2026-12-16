"""本地 HTTP + SSE Sidecar 服务：为 Tauri/React 前端提供与 Tkinter GUI 对等的控制与状态接口。

仅使用 Python 标准库（ThreadingHTTPServer），绑定 127.0.0.1，支持可选 Token 鉴权。
"""

from __future__ import annotations

import argparse
import base64
import hmac
import io
import json
import mimetypes
import signal
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from core.config_loader import ConfigError, load_config
from core.device import Device, list_adb_devices
from core.logger import setup_logger
from core.page_extractor import capture_from_device
from core.paths import ensure_user_data, setup_bundled_adb
from core.pixel_probe import is_sku_card_available
from core.selectors import load_selectors
from core.show_store import (
    ShowStore,
    add_saved_viewers,
    config_to_form_dict,
    form_to_config_dict,
    load_saved_viewers,
)
from core.updater import (
    UpdateError,
    UpdateManager,
    UpdateSettings,
    UpdateSnapshot,
    launch_installer,
    load_update_settings,
)
from core.version import APP_VERSION
from core.web_lookup import (
    fetch_damai_detail_html,
    open_damai_item_on_device,
    parse_damai_detail_html,
    resolve_damai_item_id,
    wait_damai_detail_ready,
)
from core.history import list_runs, log_dir, read_log_text, to_display_lines
from core.app_state import AppState
from core.scheduler import get_cached_ntp_offset


def _serialize_update_snapshot(snap: UpdateSnapshot) -> dict[str, Any]:
    rel = snap.release
    return {
        "phase": snap.phase,
        "current_version": snap.current_version,
        "message": snap.message,
        "downloaded_bytes": snap.downloaded_bytes,
        "total_bytes": snap.total_bytes,
        "speed_bps": snap.speed_bps,
        "eta_s": snap.eta_s,
        "progress_ratio": snap.progress_ratio,
        "should_show_banner": snap.should_show_banner,
        "banner_dismissed": snap.banner_dismissed,
        "skipped_version": snap.skipped_version,
        "installer_path": str(snap.installer_path) if snap.installer_path else "",
        "release": (
            {
                "version": rel.version,
                "tag_name": rel.tag_name,
                "notes": rel.notes,
                "asset_name": rel.asset_name,
                "download_url": rel.download_url,
                "sha256_url": rel.sha256_url,
                "size_bytes": rel.size_bytes,
                "html_url": rel.html_url,
            }
            if rel is not None
            else None
        ),
    }


def _is_allowed_origin(origin: str) -> bool:
    if not origin:
        return False
    return (
        origin.startswith("http://localhost:")
        or origin == "http://localhost"
        or origin.startswith("http://127.0.0.1:")
        or origin == "http://127.0.0.1"
        or origin.startswith("http://tauri.localhost")
        or origin.startswith("https://tauri.localhost")
        or origin.startswith("tauri://localhost")
    )


class ApiRuntime:
    """线程安全的 API 运行时容器，持有 ShowStore、AppState 与 UpdateManager。"""

    def __init__(
        self,
        *,
        shows_dir: Path | None = None,
        mock_default: bool = False,
        update_manager: UpdateManager | None = None,
    ) -> None:
        self.store = ShowStore(shows_dir) if shows_dir is not None else ShowStore()
        self.app_state = AppState()
        self.update_manager = update_manager or UpdateManager()
        self.mock_default = mock_default
        self.selected_serial = ""
        self.current_config_path = ""
        self.auto_leak = False
        self._lock = threading.RLock()
        self._event_cond = threading.Condition()
        self._update_seq = 0
        self.update_manager.subscribe(self._on_update_event)

    def _on_update_event(self, _snap: UpdateSnapshot) -> None:
        with self._event_cond:
            self._update_seq += 1
            self._event_cond.notify_all()

    def notify_changed(self) -> None:
        with self._event_cond:
            self._update_seq += 1
            self._event_cond.notify_all()

    def snapshot_dict(self) -> dict[str, Any]:
        snap = self.app_state.snapshot_copy()
        logs, log_ver = self.app_state.logs.snapshot()
        upd = self.update_manager.snapshot()
        with self._lock:
            selected_serial = self.selected_serial
            current_config_path = self.current_config_path
            auto_leak = self.auto_leak
        return {
            "version": APP_VERSION,
            "selected_serial": selected_serial,
            "current_config_path": current_config_path,
            "auto_leak": auto_leak,
            "run": {
                "phase": snap.phase,
                "state": snap.state,
                "running": snap.running,
                "finished": snap.finished,
                "exit_code": snap.exit_code,
                "message": snap.message,
                "elapsed_s": round(self.app_state.elapsed(), 2) if (snap.running or snap.finished) else 0.0,
                "state_elapsed_ms": snap.state_elapsed_ms,
                "steps": [{"state": s, "ms": ms, "detail": d} for s, ms, d in snap.steps],
                "risk_count": snap.risk_count,
                "attempts": snap.attempts,
                "chain_ms": snap.chain_ms,
                "takeover_reason": snap.takeover_reason,
                "waiting_for_human": snap.waiting_for_human,
                "ntp_offset_s": snap.ntp_offset_s if snap.ntp_offset_s is not None else get_cached_ntp_offset(),
                "scrcpy_ready": snap.scrcpy_ready,
                "takeover_screenshot": snap.takeover_screenshot,
            },
            "logs": {
                "version": log_ver,
                "items": [
                    {
                        "seq": line.seq,
                        "ts": line.ts,
                        "level": line.level,
                        "module": line.module,
                        "message": line.message,
                    }
                    for line in logs
                ],
            },
            "update": _serialize_update_snapshot(upd),
        }

    def signature(self) -> tuple[int, int, str, str, int, bool, bool]:
        snap = self.app_state.snapshot_copy()
        _, log_ver = self.app_state.logs.snapshot()
        with self._event_cond:
            useq = self._update_seq
        return (
            useq,
            log_ver,
            snap.phase,
            snap.state,
            len(snap.steps),
            snap.running,
            snap.waiting_for_human,
            snap.ntp_offset_s,
            snap.scrcpy_ready,
            snap.takeover_screenshot,
        )


def _make_handler(runtime: ApiRuntime, token: str, static_dir: Path | None = None):
    static_root = static_dir.resolve() if static_dir is not None else None

    class _Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_cors_headers(self) -> None:
            origin = self.headers.get("Origin", "")
            if _is_allowed_origin(origin):
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type, X-TicketBot-Token")

        def _send_json(self, code: int, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self._send_cors_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}

        def _authorized(self, query: dict[str, list[str]]) -> bool:
            if not token:
                return True
            hdr = self.headers.get("X-TicketBot-Token", "")
            qtok = (query.get("token") or [""])[0]
            return hmac.compare_digest(hdr, token) or hmac.compare_digest(qtok, token)

        def do_OPTIONS(self) -> None:  # noqa: N802
            self.send_response(204)
            self._send_cors_headers()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _serve_static(self, raw_path: str) -> None:
            if static_root is None:
                self._send_json(404, {"error": "not_found"})
                return
            rel = urllib.parse.unquote(raw_path).lstrip("/")
            candidate = (static_root / rel).resolve() if rel else (static_root / "index.html")
            if candidate != static_root and static_root not in candidate.parents:
                self._send_json(403, {"error": "forbidden"})
                return
            if not candidate.is_file():
                candidate = static_root / "index.html"
                if not candidate.is_file():
                    self._send_json(404, {"error": "not_found"})
                    return
            data = candidate.read_bytes()
            ctype, _ = mimetypes.guess_type(str(candidate))
            if candidate.name == "index.html":
                ctype = "text/html; charset=utf-8"
                if token:
                    html = data.decode("utf-8", errors="replace")
                    inject = f"<script>window.__TICKETBOT_TOKEN__={json.dumps(token)};</script></head>"
                    html = html.replace("</head>", inject, 1)
                    data = html.encode("utf-8")
            elif ctype and ctype.startswith("text/"):
                ctype = f"{ctype}; charset=utf-8"
            self.send_response(200)
            self.send_header("Content-Type", ctype or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store" if candidate.name == "index.html" else "public, max-age=3600")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            query = urllib.parse.parse_qs(parsed.query)
            path = parsed.path
            if not path.startswith("/api/"):
                self._serve_static(path)
                return
            if not self._authorized(query):
                self._send_json(401, {"error": "unauthorized"})
                return
            try:
                if path == "/api/health":
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "version": APP_VERSION,
                            "current_version": APP_VERSION,
                            "mock_default": runtime.mock_default,
                        },
                    )
                elif path == "/api/state":
                    self._send_json(200, runtime.snapshot_dict())
                elif path == "/api/events":
                    self._handle_sse()
                elif path == "/api/devices":
                    devs = list_adb_devices()
                    self._send_json(
                        200,
                        {
                            "devices": [
                                {
                                    "serial": d.serial,
                                    "state": d.state,
                                    "model": d.model,
                                    "display_name": d.display_name,
                                    "short_label": d.short_label,
                                    "online": d.is_online,
                                }
                                for d in devs
                            ]
                        },
                    )
                elif path == "/api/shows":
                    mock_q = (query.get("mock") or ["0"])[0] == "1"
                    entries = [runtime.store.ensure_demo_entry()] if mock_q else runtime.store.list_shows()
                    items = []
                    for e in entries:
                        form = {}
                        try:
                            cfg = e.cfg if e.cfg is not None else load_config(e.path)
                            form = config_to_form_dict(cfg)
                        except Exception:
                            pass
                        items.append(
                            {
                                "path": str(e.path),
                                "name": e.cfg.show.name if e.cfg else e.display_name,
                                "display_name": e.display_name,
                                "platform": e.cfg.platform if e.cfg else "damai",
                                "sale_time": e.cfg.show.sale_time.strftime("%Y-%m-%d %H:%M:%S") if e.cfg else "",
                                "item_id": getattr(e.cfg.show, "item_id", "") if e.cfg else "",
                                "sessions": list(e.cfg.target.sessions) if e.cfg else [],
                                "prices": list(e.cfg.target.prices) if e.cfg else [],
                                "session_indices": list(e.cfg.target.session_indices) if e.cfg else [],
                                "price_indices": list(e.cfg.target.price_indices) if e.cfg else [],
                                "viewers": list(e.cfg.viewers) if e.cfg else [],
                                "quantity": e.cfg.target.quantity if e.cfg else 1,
                                "fallback": e.cfg.target.fallback if e.cfg else False,
                                "form": form,
                            }
                        )
                    self._send_json(200, {"shows": items})
                elif path == "/api/viewers":
                    self._send_json(200, {"viewers": load_saved_viewers()})
                elif path == "/api/history":
                    runs = list_runs()
                    self._send_json(
                        200,
                        {
                            "runs": [
                                {
                                    "path": str(r.path),
                                    "show": r.show,
                                    "stamp_text": r.stamp_text,
                                    "label": r.label,
                                    "outcome": r.outcome,
                                    "line_count": r.log_lines,
                                    "is_success": r.is_success,
                                    "steps": [{"state": st, "ms": ms} for st, ms in r.steps],
                                    "chain_ms": r.chain_ms,
                                }
                                for r in runs
                            ]
                        },
                    )
                elif path == "/api/history/log":
                    raw_p = (query.get("path") or [""])[0]
                    if not raw_p:
                        self._send_json(400, {"error": "missing path"})
                        return
                    target = Path(raw_p).resolve()
                    base = log_dir().resolve()
                    if target != base and base not in target.parents:
                        self._send_json(403, {"error": "forbidden path"})
                        return
                    if not target.is_file():
                        self._send_json(404, {"error": "not found"})
                        return
                    text = read_log_text(target)
                    lines = [{"level": lv, "text": txt} for lv, txt in to_display_lines(text)]
                    self._send_json(200, {"lines": lines})
                elif path == "/api/screenshot":
                    raw_p = (query.get("path") or [""])[0]
                    if not raw_p:
                        self._send_json(400, {"error": "missing path"})
                        return
                    target = Path(raw_p).resolve()
                    base = log_dir().resolve()
                    if target != base and base not in target.parents:
                        self._send_json(403, {"error": "forbidden path"})
                        return
                    if not target.is_file():
                        self._send_json(404, {"error": "not found"})
                        return
                    data = target.read_bytes()
                    self.send_response(200)
                    self._send_cors_headers()
                    self.send_header("Content-Type", "image/png")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(data)
                elif path == "/api/update/settings":
                    s = load_update_settings()
                    self._send_json(
                        200,
                        {
                            "github_repo": s.github_repo,
                            "mirror_prefix": s.mirror_prefix,
                            "auto_check": s.auto_check,
                            "skipped_version": s.skipped_version,
                        },
                    )
                else:
                    self._send_json(404, {"error": "not_found"})
            except Exception as exc:
                self._send_json(500, {"error": str(exc)})

        def _handle_sse(self) -> None:
            self.close_connection = True
            self.send_response(200)
            self._send_cors_headers()
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()

            last_sig = None
            last_ping = time.monotonic()
            while True:
                try:
                    sig = runtime.signature()
                    if sig != last_sig:
                        last_sig = sig
                        data = json.dumps(runtime.snapshot_dict(), ensure_ascii=False)
                        chunk = f"event: state\ndata: {data}\n\n".encode("utf-8")
                        self.wfile.write(chunk)
                        self.wfile.flush()
                        last_ping = time.monotonic()
                    elif (time.monotonic() - last_ping) >= 10.0:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                        last_ping = time.monotonic()
                    with runtime._event_cond:
                        runtime._event_cond.wait(timeout=0.12)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    break

        def do_POST(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            query = urllib.parse.parse_qs(parsed.query)
            if not self._authorized(query):
                self._send_json(401, {"error": "unauthorized"})
                return
            path = parsed.path
            try:
                body = self._read_json()
                if path == "/api/shows":
                    existing = Path(body["existing_path"]) if body.get("existing_path") else None
                    form = body.get("form") if isinstance(body.get("form"), dict) else body
                    cfg_dict = form_to_config_dict(form) if "show" not in form or not isinstance(form.get("show"), dict) else form
                    saved_entry = runtime.store.save_show(cfg_dict, existing_path=existing)
                    viewers_raw = str(form.get("viewers") or "")
                    if viewers_raw.strip():
                        names = [x.strip() for x in viewers_raw.replace("，", ",").split(",") if x.strip()]
                        if names:
                            add_saved_viewers(names)
                    runtime.notify_changed()
                    self._send_json(200, {"ok": True, "path": str(saved_entry.path)})
                elif path == "/api/viewers":
                    names = body.get("viewers") or []
                    if isinstance(names, str):
                        names = [x.strip() for x in names.replace("，", ",").split(",") if x.strip()]
                    updated = add_saved_viewers([str(x) for x in names])
                    self._send_json(200, {"viewers": updated})
                elif path == "/api/shows/capture-page":
                    serial = str(body.get("serial") or "")
                    platform = str(body.get("platform") or "damai")
                    extracted = capture_from_device(serial, platform)
                    self._send_json(
                        200,
                        {
                            "platform": extracted.platform,
                            "show_name": extracted.show_name,
                            "keyword": extracted.keyword,
                            "sale_time": extracted.sale_time,
                            "sessions": list(extracted.sessions),
                            "prices": list(extracted.prices),
                            "viewers": list(extracted.viewers),
                        },
                    )
                elif path == "/api/shows/fetch-web":
                    url = str(body.get("url") or "").strip()
                    item_id = resolve_damai_item_id(url)
                    if not item_id:
                        self._send_json(400, {"error": "未能从链接中解析出大麦演出 ID"})
                        return
                    html = fetch_damai_detail_html(item_id)
                    info = parse_damai_detail_html(html, item_id=item_id)
                    self._send_json(
                        200,
                        {
                            "item_id": info.item_id,
                            "show_name": info.show_name,
                            "keyword": info.keyword,
                            "sale_time": info.sale_time,
                            "sessions": list(info.sessions),
                            "prices": list(info.prices),
                            "url": info.url,
                        },
                    )
                elif path == "/api/shows/open-phone":
                    url = str(body.get("url") or "").strip()
                    serial = str(body.get("serial") or "")
                    item_id = resolve_damai_item_id(url)
                    if not item_id:
                        self._send_json(400, {"error": "未能从链接中解析出大麦演出 ID"})
                        return
                    dev = Device(serial)
                    dev.connect()
                    open_damai_item_on_device(item_id, serial)
                    wait_damai_detail_ready(serial, timeout_s=6.0)
                    extracted = capture_from_device(serial, "damai")
                    self._send_json(
                        200,
                        {
                            "platform": extracted.platform,
                            "item_id": item_id,
                            "show_name": extracted.show_name,
                            "keyword": extracted.keyword,
                            "sale_time": extracted.sale_time,
                            "sessions": list(extracted.sessions),
                            "prices": list(extracted.prices),
                            "viewers": list(extracted.viewers),
                        },
                    )
                elif path == "/api/shows/capture-sku":
                    serial = str(body.get("serial") or "")
                    platform = str(body.get("platform") or "damai")
                    dev = Device(serial)
                    dev.connect()
                    selectors = load_selectors(platform or "damai")
                    from core.driver import Driver
                    import logging

                    drv = Driver(dev, selectors, logging.getLogger("ticketbot.sku_picker"), enable_ocr_fallback=False)
                    img = dev.screenshot_image()
                    disp = dev.display_size()
                    with drv.frame():
                        sessions = drv.list_option_boxes("session")
                        prices = drv.list_option_boxes("price")
                    buf = io.BytesIO()
                    img.save(buf, format="PNG")
                    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
                    iw, ih = img.size
                    self._send_json(
                        200,
                        {
                            "image": f"data:image/png;base64,{b64}",
                            "width": iw,
                            "height": ih,
                            "sessions": [
                                {
                                    "index": b.index,
                                    "x1": b.x1,
                                    "y1": b.y1,
                                    "x2": b.x2,
                                    "y2": b.y2,
                                    "text": b.text,
                                    "enabled": b.enabled,
                                    "available": True,
                                }
                                for b in sessions
                            ],
                            "prices": [
                                {
                                    "index": b.index,
                                    "x1": b.x1,
                                    "y1": b.y1,
                                    "x2": b.x2,
                                    "y2": b.y2,
                                    "text": b.text,
                                    "enabled": b.enabled,
                                    "available": is_sku_card_available(img, b.bounds_tuple, screen_size=disp),
                                }
                                for b in prices
                            ],
                        },
                    )
                elif path == "/api/run/start":
                    if runtime.app_state.running:
                        self._send_json(409, {"error": "已有任务在运行，请先停止"})
                        return
                    cfg_path = Path(str(body.get("config_path") or ""))
                    if not cfg_path.is_file():
                        self._send_json(400, {"error": "场次配置文件不存在"})
                        return
                    mode = str(body.get("mode") or "run")
                    serial = str(body.get("serial") or "")
                    mock = bool(body.get("mock", runtime.mock_default))
                    auto_leak = bool(body.get("auto_leak", False))
                    label_map = {"run": "完整流程", "precheck": "自检", "leak": "捡漏"}
                    label = label_map.get(mode, mode)
                    try:
                        cfg = load_config(cfg_path)
                    except ConfigError as exc:
                        self._send_json(400, {"error": f"配置错误：{exc}"})
                        return
                    logger = setup_logger(f"{cfg.show.name}-{label}", console=False, prefix_hint="gui")
                    runtime.app_state.attach_logger(logger)
                    logger.info("UI 启动「%s」模式，场次「%s」", label, cfg.show.name)
                    if mock:
                        logger.info("演示模式：使用内置模拟设备，不会操作真手机")
                    elif serial:
                        logger.info("已指定目标设备：%s", serial)
                    with runtime._lock:
                        runtime.selected_serial = serial
                        runtime.current_config_path = str(cfg_path)
                        runtime.auto_leak = auto_leak

                    def _target(stop_event, human_event):
                        from core.runner import run_session

                        return run_session(
                            cfg_path,
                            logger,
                            mock=mock,
                            mode=mode,
                            stop_event=stop_event,
                            human_event=human_event,
                            auto_leak=auto_leak,
                            serial=serial,
                        )

                    runtime.app_state.logs.clear()
                    runtime.app_state.start(_target)
                    runtime.notify_changed()
                    self._send_json(200, {"ok": True})
                elif path == "/api/run/stop":
                    if runtime.app_state.running:
                        runtime.app_state.stop()
                    runtime.notify_changed()
                    self._send_json(200, {"ok": True})
                elif path == "/api/run/confirm-human":
                    runtime.app_state.confirm_human()
                    runtime.notify_changed()
                    self._send_json(200, {"ok": True})
                elif path == "/api/logs/clear":
                    runtime.app_state.logs.clear()
                    runtime.notify_changed()
                    self._send_json(200, {"ok": True})
                elif path == "/api/update/settings":
                    saved = runtime.update_manager.save_settings(
                        str(body.get("github_repo") or ""),
                        str(body.get("mirror_prefix") or ""),
                        bool(body.get("auto_check", True)),
                    )
                    runtime.notify_changed()
                    self._send_json(
                        200,
                        {
                            "github_repo": saved.github_repo,
                            "mirror_prefix": saved.mirror_prefix,
                            "auto_check": saved.auto_check,
                            "skipped_version": saved.skipped_version,
                        },
                    )
                elif path == "/api/update/check":
                    silent = bool(body.get("silent", False))
                    runtime.update_manager.check_async(silent=silent)
                    self._send_json(200, {"ok": True})
                elif path == "/api/update/download":
                    started = runtime.update_manager.start_download()
                    self._send_json(200, {"ok": started})
                elif path == "/api/update/cancel":
                    runtime.update_manager.cancel_download()
                    self._send_json(200, {"ok": True})
                elif path == "/api/update/skip":
                    ver = str(body.get("version") or "") or None
                    runtime.update_manager.skip_version(ver)
                    self._send_json(200, {"ok": True})
                elif path == "/api/update/dismiss":
                    runtime.update_manager.dismiss_banner()
                    self._send_json(200, {"ok": True})
                elif path == "/api/update/install-ready":
                    snap = runtime.update_manager.snapshot()
                    if snap.installer_path is None:
                        self._send_json(400, {"error": "尚未下载完成的安装包"})
                        return
                    force = bool(body.get("force", False))
                    if runtime.app_state.running and not force:
                        self._send_json(409, {"error": "当前有任务正在运行，请确认后再重启升级"})
                        return
                    if runtime.app_state.running:
                        runtime.app_state.stop()
                    launch_installer(snap.installer_path)
                    self._send_json(200, {"ok": True})
                elif path == "/api/update/install-local":
                    p = Path(str(body.get("path") or ""))
                    launch_installer(p)
                    self._send_json(200, {"ok": True})
                else:
                    self._send_json(404, {"error": "not_found"})
            except UpdateError as exc:
                self._send_json(400, {"error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"error": str(exc)})

        def do_DELETE(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            query = urllib.parse.parse_qs(parsed.query)
            if not self._authorized(query):
                self._send_json(401, {"error": "unauthorized"})
                return
            if parsed.path == "/api/shows":
                try:
                    body = self._read_json()
                    raw_p = str(body.get("path") or (query.get("path") or [""])[0])
                    if not raw_p:
                        self._send_json(400, {"error": "missing path"})
                        return
                    runtime.store.delete_show(Path(raw_p))
                    runtime.notify_changed()
                    self._send_json(200, {"ok": True})
                except Exception as exc:
                    self._send_json(500, {"error": str(exc)})
                return
            self._send_json(404, {"error": "not_found"})

    return _Handler


class TicketBotApiServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        runtime: ApiRuntime,
        *,
        token: str = "",
        static_dir: Path | None = None,
    ) -> None:
        self.runtime = runtime
        self.token = token
        self.static_dir = static_dir
        super().__init__(server_address, _make_handler(runtime, token, static_dir=static_dir))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ticket-Get 本地 API / SSE Sidecar 服务")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18765)
    parser.add_argument("--token", default="")
    parser.add_argument("--mock", action="store_true")
    args = parser.parse_args(argv)

    ensure_user_data()
    setup_bundled_adb()
    runtime = ApiRuntime(mock_default=args.mock)
    server = TicketBotApiServer((args.host, args.port), runtime, token=args.token)
    actual_port = server.server_address[1]
    ready_payload = json.dumps(
        {"port": actual_port, "url": f"http://{args.host}:{actual_port}"},
        ensure_ascii=False,
    )
    print(f"TICKETBOT_API_READY {ready_payload}", flush=True)

    def _stop(_sig, _frame):
        threading.Thread(target=server.shutdown, daemon=True).start()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _stop)
        except Exception:
            pass

    try:
        server.serve_forever()
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
