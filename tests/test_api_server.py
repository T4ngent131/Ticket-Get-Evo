"""本地 API / SSE Sidecar 服务单元测试。"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest.mock import patch

from core.api_server import ApiRuntime, TicketBotApiServer
from core.updater import ReleaseInfo, UpdateCheckResult, UpdateManager


class ApiServerTest(unittest.TestCase):
    def _request(self, base_url: str, path: str, *, method: str = "GET", body: dict | None = None, token: str = ""):
        headers: dict[str, str] = {}
        data = None
        if token:
            headers["X-TicketBot-Token"] = token
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(f"{base_url}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_health_and_token_auth(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = ApiRuntime(shows_dir=Path(tmp) / "shows")
            srv = TicketBotApiServer(("127.0.0.1", 0), rt, token="secret123")
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{srv.server_address[1]}"
                code, _ = self._request(base, "/api/health")
                self.assertEqual(code, 401)
                code, data = self._request(base, "/api/health", token="secret123")
                self.assertEqual(code, 200)
                self.assertTrue(data["ok"])
            finally:
                srv.shutdown()
                srv.server_close()

    def test_static_dir_serves_index_with_token_while_api_requires_auth(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            dist = tmp_path / "dist"
            dist.mkdir()
            (dist / "index.html").write_text("<html><head><title>TG</title></head><body>ok</body></html>", encoding="utf-8")
            (dist / "app.js").write_text("console.log(1);", encoding="utf-8")
            rt = ApiRuntime(shows_dir=tmp_path / "shows")
            srv = TicketBotApiServer(("127.0.0.1", 0), rt, token="tok99", static_dir=dist)
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{srv.server_address[1]}"
                with urllib.request.urlopen(f"{base}/", timeout=5.0) as r:
                    html = r.read().decode("utf-8")
                self.assertIn('window.__TICKETBOT_TOKEN__="tok99"', html)
                with urllib.request.urlopen(f"{base}/app.js", timeout=5.0) as r:
                    self.assertIn("console.log(1);", r.read().decode("utf-8"))
                code, _ = self._request(base, "/api/health")
                self.assertEqual(code, 401)
            finally:
                srv.shutdown()
                srv.server_close()

    def test_webview_js_bridge_exposes_only_safe_methods(self) -> None:
        from gui.webview_app import _JsBridge

        with tempfile.TemporaryDirectory() as tmp:
            rt = ApiRuntime(shows_dir=Path(tmp) / "shows")
            srv = TicketBotApiServer(("127.0.0.1", 0), rt)
            try:
                bridge = _JsBridge(rt, srv)
                bridge._set_window(object())
                public_attrs = sorted(n for n in dir(bridge) if not n.startswith("_"))
                self.assertEqual(public_attrs, ["exit_app", "pick_installer_file"])
            finally:
                srv.server_close()

    def test_shows_crud_mock_run_and_history_security(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg_file = tmp_path / "update.json"
            with patch.dict(os.environ, {"TICKETBOT_UPDATE_SETTINGS": str(cfg_file)}):
                mgr = UpdateManager(current_version="1.2.1")
                rt = ApiRuntime(shows_dir=tmp_path / "shows", mock_default=True, update_manager=mgr)
                srv = TicketBotApiServer(("127.0.0.1", 0), rt)
                t = threading.Thread(target=srv.serve_forever, daemon=True)
                t.start()
                try:
                    base = f"http://127.0.0.1:{srv.server_address[1]}"
                    code, saved = self._request(
                        base,
                        "/api/shows",
                        method="POST",
                        body={
                            "form": {
                                "show_name": "API测试演唱会",
                                "platform": "damai",
                                "keyword": "测试",
                                "sale_time": "2026-01-01 12:00:00",
                                "sessions": "2026-01-02",
                                "prices": "680",
                                "quantity": "1",
                                "viewers": "张三",
                            }
                        },
                    )
                    self.assertEqual(code, 200, saved)
                    show_path = saved["path"]

                    code, shows_res = self._request(base, "/api/shows")
                    self.assertEqual(code, 200, saved)
                    self.assertEqual(len(shows_res["shows"]), 1)

                    code, demo_res = self._request(base, "/api/shows?mock=1")
                    self.assertEqual(code, 200, saved)
                    demo_path = demo_res["shows"][0]["path"]

                    code, run_res = self._request(
                        base,
                        "/api/run/start",
                        method="POST",
                        body={"config_path": demo_path, "mode": "run", "mock": True},
                    )
                    self.assertEqual(code, 200, run_res)
                    for _ in range(80):
                        _, st = self._request(base, "/api/state")
                        if st["run"]["finished"]:
                            break
                        time.sleep(0.05)
                    self.assertTrue(st["run"]["finished"])
                    self.assertGreater(len(st["logs"]["items"]), 0)

                    code, _ = self._request(base, "/api/logs/clear", method="POST", body={})
                    self.assertEqual(code, 200, saved)

                    # 路径穿越防护
                    bad = urllib.parse.quote(str(tmp_path / "update.json"))
                    code, _ = self._request(base, f"/api/history/log?path={bad}")
                    self.assertEqual(code, 403)

                    # 更新管理器接口
                    rel = ReleaseInfo("9.9.9", "v9.9.9", "notes", "s.exe", "https://x/s.exe")
                    mgr.apply_check_result(UpdateCheckResult("update_available", "1.2.1", rel, "new"))
                    code, _ = self._request(base, "/api/update/skip", method="POST", body={"version": "9.9.9"})
                    self.assertEqual(code, 200, saved)
                    _, st2 = self._request(base, "/api/state")
                    self.assertFalse(st2["update"]["should_show_banner"])

                    code, _ = self._request(base, "/api/shows", method="DELETE", body={"path": show_path})
                    self.assertEqual(code, 200, saved)

                    # /api/devices 与 /api/history 回归测试
                    from core.device import AdbDeviceInfo

                    with patch(
                        "core.api_server.list_adb_devices",
                        return_value=[AdbDeviceInfo(serial="abc123", state="device", model="V1914A")],
                    ):
                        code, dev_res = self._request(base, "/api/devices")
                        self.assertEqual(code, 200, dev_res)
                        self.assertEqual(dev_res["devices"][0]["online"], True)
                        self.assertIn("V1914A", dev_res["devices"][0]["display_name"])

                    log_dir_tmp = tmp_path / "logs"
                    log_dir_tmp.mkdir(parents=True, exist_ok=True)
                    sample_log = log_dir_tmp / "测试演出_20261214_150000_gui.log"
                    sample_log.write_text("[15:00:00] [INFO] [runner] 启动\n[15:00:01] [RESULT] [runner] SUCCESS 完成\n", encoding="utf-8")
                    with patch.dict(os.environ, {"TICKETBOT_LOG_DIR": str(log_dir_tmp)}):
                        code, hist_res = self._request(base, "/api/history")
                        self.assertEqual(code, 200, hist_res)
                        self.assertEqual(len(hist_res["runs"]), 1)
                        self.assertEqual(hist_res["runs"][0]["line_count"], 2)
                        code, log_res = self._request(
                            base, f"/api/history/log?path={urllib.parse.quote(str(sample_log))}"
                        )
                        self.assertEqual(code, 200, log_res)
                        self.assertEqual(len(log_res["lines"]), 2)
                finally:
                    srv.shutdown()
                    srv.server_close()


if __name__ == "__main__":
    unittest.main()
