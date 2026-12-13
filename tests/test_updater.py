"""内置更新模块单元测试：版本比较、设置持久化、GitHub Release 检查、下载与 SHA256 校验。"""

from __future__ import annotations

import hashlib
import io
import json
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from core.updater import (
    ReleaseInfo,
    UpdateError,
    UpdateSettings,
    apply_mirror,
    check_github_release,
    download_installer,
    is_newer,
    load_update_settings,
    parse_sha256_text,
    parse_version,
    save_update_settings,
)
from tests.test_gui import HAS_TK


class _FakeResponse:
    def __init__(self, data: bytes, headers: dict[str, str] | None = None, url: str = "") -> None:
        self._buf = io.BytesIO(data)
        self.headers = headers or {"Content-Length": str(len(data))}
        self._url = url

    def geturl(self) -> str:
        return self._url

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class UpdaterCoreTest(unittest.TestCase):
    def test_version_parsing_and_comparison(self) -> None:
        self.assertEqual(parse_version("v0.2.0"), (0, 2, 0))
        self.assertEqual(parse_version("0.10.1-rc1"), (0, 10, 1))
        self.assertTrue(is_newer("v0.3.0", "0.2.0"))
        self.assertTrue(is_newer("0.10.0", "0.2.0"))
        self.assertFalse(is_newer("0.2.0", "0.2.0"))
        self.assertFalse(is_newer("0.1.9", "0.2.0"))

    def test_settings_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = Path(tmp) / "update.json"
            with patch.dict(os.environ, {"TICKETBOT_UPDATE_SETTINGS": str(cfg_file)}):
                s = UpdateSettings(github_repo="owner/repo", mirror_prefix="https://gh-proxy.com/", auto_check=False)
                save_update_settings(s)
                loaded = load_update_settings()
                self.assertEqual(loaded, s)

    def test_check_github_release_not_configured(self) -> None:
        res = check_github_release("", current_version="0.2.0")
        self.assertEqual(res.status, "not_configured")

    def test_check_github_release_update_available_and_mirror(self) -> None:
        payload = {
            "tag_name": "v0.3.0",
            "body": "1. 优化抢票速度",
            "html_url": "https://github.com/owner/repo/releases/tag/v0.3.0",
            "assets": [
                {
                    "name": "TicketBot-Setup-0.3.0.exe",
                    "browser_download_url": "https://github.com/owner/repo/releases/download/v0.3.0/TicketBot-Setup-0.3.0.exe",
                    "size": 1024,
                },
                {
                    "name": "TicketBot-Setup-0.3.0.exe.sha256",
                    "browser_download_url": "https://github.com/owner/repo/releases/download/v0.3.0/TicketBot-Setup-0.3.0.exe.sha256",
                    "size": 90,
                },
            ],
        }

        def fake_opener(url, timeout=8.0, headers=None):
            return _FakeResponse(json.dumps(payload).encode("utf-8"))

        res = check_github_release(
            "owner/repo",
            current_version="0.2.0",
            mirror_prefix="https://gh-proxy.com",
            opener=fake_opener,
        )
        self.assertEqual(res.status, "update_available")
        self.assertIsNotNone(res.release)
        self.assertEqual(res.release.version, "0.3.0")
        self.assertTrue(res.release.download_url.startswith("https://gh-proxy.com/https://github.com/"))
        self.assertTrue(res.release.sha256_url.startswith("https://gh-proxy.com/https://github.com/"))

    def test_download_installer_and_sha256_verification(self) -> None:
        content = b"MZ-fake-setup-binary-payload"
        good_sha = hashlib.sha256(content).hexdigest()
        release = ReleaseInfo(
            version="0.3.0",
            tag_name="v0.3.0",
            notes="notes",
            asset_name="TicketBot-Setup-0.3.0.exe",
            download_url="https://example.com/setup.exe",
            sha256_url="https://example.com/setup.exe.sha256",
            size_bytes=len(content),
        )
        progress_calls: list[tuple[int, int]] = []

        def good_opener(url, timeout=20.0, headers=None):
            if url.endswith(".sha256"):
                return _FakeResponse(f"{good_sha}  TicketBot-Setup-0.3.0.exe\n".encode("utf-8"))
            return _FakeResponse(content)

        with tempfile.TemporaryDirectory() as tmp:
            out = download_installer(
                release,
                Path(tmp),
                on_progress=lambda d, t: progress_calls.append((d, t)),
                opener=good_opener,
            )
            self.assertTrue(out.is_file())
            self.assertEqual(out.read_bytes(), content)
            self.assertEqual(progress_calls[-1], (len(content), len(content)))

        def bad_opener(url, timeout=20.0, headers=None):
            if url.endswith(".sha256"):
                return _FakeResponse(("0" * 64 + "  TicketBot-Setup-0.3.0.exe\n").encode("utf-8"))
            return _FakeResponse(content)

        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(UpdateError):
                download_installer(release, Path(tmp), opener=bad_opener)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_parse_sha256_and_mirror(self) -> None:
        digest = "a" * 64
        self.assertEqual(parse_sha256_text(f"{digest}  TicketBot-Setup-0.3.0.exe", "TicketBot-Setup-0.3.0.exe"), digest)
        self.assertEqual(apply_mirror("https://a.com/x", "https://m.com"), "https://m.com/https://a.com/x")

    def test_check_github_release_rate_limit_403_falls_back_to_web(self) -> None:
        def fake_opener(url, timeout=8.0, headers=None):
            if "api.github.com" in url:
                raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)
            if url.endswith("/releases/latest"):
                html = '<div class="markdown-body"><h3>更新</h3><ul><li>修复403</li></ul></div>'
                return _FakeResponse(
                    html.encode("utf-8"),
                    url="https://github.com/owner/repo/releases/tag/v1.2.0",
                )
            if "/releases/expanded_assets/v1.2.0" in url:
                html = (
                    '<a href="/Owner/Repo/releases/download/v1.2.0/TicketBot-Setup-1.2.0.exe">exe</a>'
                    '<a href="/Owner/Repo/releases/download/v1.2.0/TicketBot-Setup-1.2.0.exe.sha256">sha</a>'
                )
                return _FakeResponse(html.encode("utf-8"), url=url)
            raise AssertionError(f"unexpected url: {url}")

        res = check_github_release(
            "owner/repo",
            current_version="1.1.7",
            mirror_prefix="https://gh-proxy.com",
            opener=fake_opener,
        )
        self.assertEqual(res.status, "update_available")
        self.assertIsNotNone(res.release)
        self.assertEqual(res.release.version, "1.2.0")
        self.assertIn("修复403", res.release.notes)
        self.assertTrue(res.release.download_url.startswith("https://gh-proxy.com/https://github.com/"))
        self.assertTrue(res.release.sha256_url.startswith("https://gh-proxy.com/https://github.com/"))

    def test_check_github_release_rate_limit_403_both_fail_reports_rate_limit(self) -> None:
        def fake_opener(url, timeout=8.0, headers=None):
            if "api.github.com" in url:
                raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)
            raise OSError("timeout")

        res = check_github_release("owner/repo", current_version="1.1.7", opener=fake_opener)
        self.assertEqual(res.status, "error")
        self.assertIn("限流", res.message)
        self.assertIn("403", res.message)

    def test_check_github_release_404_does_not_fallback(self) -> None:
        calls: list[str] = []

        def fake_opener(url, timeout=8.0, headers=None):
            calls.append(url)
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)

        res = check_github_release("owner/repo", current_version="1.1.7", opener=fake_opener)
        self.assertEqual(res.status, "error")
        self.assertEqual(res.message, "GitHub API 返回 HTTP 404")
        self.assertEqual(len(calls), 1)


@unittest.skipUnless(HAS_TK, "当前环境没有可用的 Tk 显示")
class UpdateDialogTest(unittest.TestCase):
    def test_dialog_saves_settings(self) -> None:
        import tkinter as tk
        from core.updater import UpdateCheckResult
        from gui.update_dialog import UpdateDialog

        root = tk.Tk()
        root.withdraw()
        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = Path(tmp) / "update.json"
            with patch.dict(os.environ, {"TICKETBOT_UPDATE_SETTINGS": str(cfg_file)}):
                dlg = UpdateDialog(root, initial_result=UpdateCheckResult("up_to_date", "0.2.0"))
                dlg.repo_var.set("myuser/ticket-get")
                dlg.mirror_var.set("https://gh-proxy.com/")
                dlg.auto_var.set(False)
                saved = dlg.save_settings()
                self.assertEqual(saved.github_repo, "myuser/ticket-get")
                self.assertEqual(load_update_settings().github_repo, "myuser/ticket-get")
                dlg.destroy()
        root.destroy()

    def test_dialog_markdown_rendering_and_drawer_toggle(self) -> None:
        import tkinter as tk
        from core.updater import ReleaseInfo, UpdateCheckResult, UpdateManager
        from gui.update_dialog import UpdateDialog

        root = tk.Tk()
        root.withdraw()
        rel = ReleaseInfo(
            version="9.9.9",
            tag_name="v9.9.9",
            notes="### 更新内容\n- **核心优化**：修复 `rpc` 风暴\n  - 子项说明",
            asset_name="TicketBot-Setup-9.9.9.exe",
            download_url="https://example.com/setup.exe",
            size_bytes=120 * 1024 * 1024,
            html_url="https://github.com/owner/repo/releases/tag/v9.9.9",
        )
        mgr = UpdateManager(current_version="1.2.0")
        dlg = UpdateDialog(root, manager=mgr, initial_result=UpdateCheckResult("update_available", "1.2.0", rel, "发现新版本 v9.9.9"))
        root.update()
        rendered = dlg._notes.get("1.0", "end")
        self.assertIn("更新内容", rendered)
        self.assertIn("• 核心优化", rendered)
        self.assertIn("◦ 子项说明", rendered)
        self.assertNotIn("###", rendered)
        self.assertNotIn("**", rendered)
        self.assertNotIn("`", rendered)
        self.assertFalse(dlg._drawer_open)
        dlg.toggle_drawer(True)
        self.assertTrue(dlg._drawer_open)
        dlg.destroy()
        root.destroy()

    def test_banner_visibility_and_dismissal(self) -> None:
        import tkinter as tk
        from core.updater import ReleaseInfo, UpdateSnapshot
        from gui.update_dialog import UpdateBanner

        root = tk.Tk()
        root.withdraw()
        banner = UpdateBanner(
            root,
            on_open=lambda: None,
            on_download=lambda: None,
            on_cancel=lambda: None,
            on_restart=lambda: None,
            on_dismiss=lambda: None,
        )
        rel = ReleaseInfo("9.9.9", "v9.9.9", "notes", "a.exe", "https://x/a.exe", size_bytes=1024 * 1024)
        self.assertTrue(banner.render_snapshot(UpdateSnapshot(phase="update_available", release=rel)))
        self.assertFalse(banner.render_snapshot(UpdateSnapshot(phase="update_available", release=rel, banner_dismissed=True)))
        self.assertTrue(banner.render_snapshot(UpdateSnapshot(phase="downloading", release=rel, downloaded_bytes=512, total_bytes=1024, speed_bps=2048.0, eta_s=12.0)))
        self.assertTrue(banner.render_snapshot(UpdateSnapshot(phase="ready", release=rel)))
        banner.destroy()
        root.destroy()


class UpdaterManagerAndFormatTest(unittest.TestCase):
    def test_formatters_and_skipped_version(self) -> None:
        from core.updater import UpdateSettings, format_bytes, format_eta, format_speed, is_version_skipped

        self.assertEqual(format_bytes(512), "512 B")
        self.assertEqual(format_bytes(2048), "2 KB")
        self.assertEqual(format_bytes(115 * 1024 * 1024), "115.0 MB")
        self.assertEqual(format_speed(0), "")
        self.assertEqual(format_speed(2.5 * 1024 * 1024), "2.5 MB/s")
        self.assertEqual(format_eta(0.4), "即将完成")
        self.assertEqual(format_eta(45), "剩余约 45 秒")
        self.assertEqual(format_eta(125), "剩余约 2 分 5 秒")
        self.assertTrue(is_version_skipped("1.2.0", UpdateSettings(skipped_version="v1.2.0")))
        self.assertFalse(is_version_skipped("1.2.1", UpdateSettings(skipped_version="v1.2.0")))

    def test_download_installer_emits_stages_in_order(self) -> None:
        from core.updater import ReleaseInfo, download_installer

        stages: list[str] = []
        payload = b"installer-bytes"
        digest = hashlib.sha256(payload).hexdigest()
        rel = ReleaseInfo("1.2.1", "v1.2.1", "notes", "TicketBot-Setup-1.2.1.exe", "https://x/s.exe", "https://x/s.sha256")

        def opener(url, timeout=20.0, headers=None):
            if url.endswith(".sha256"):
                return _FakeResponse(f"{digest}  TicketBot-Setup-1.2.1.exe\n".encode("utf-8"))
            return _FakeResponse(payload, headers={"Content-Length": str(len(payload))})

        with tempfile.TemporaryDirectory() as tmp:
            out = download_installer(rel, Path(tmp), on_stage=stages.append, opener=opener)
            self.assertTrue(out.is_file())
        self.assertEqual(stages, ["downloading", "verifying", "ready"])

    def test_update_manager_skip_and_background_download(self) -> None:
        import time
        from core.updater import ReleaseInfo, UpdateCheckResult, UpdateManager, UpdateSettings

        rel = ReleaseInfo("2.0.0", "v2.0.0", "notes", "TicketBot-Setup-2.0.0.exe", "https://x/s.exe", size_bytes=10)
        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = Path(tmp) / "update.json"
            with patch.dict(os.environ, {"TICKETBOT_UPDATE_SETTINGS": str(cfg_file)}):
                def fake_download(release, dest_dir, on_progress=None, on_stage=None, stop_event=None):
                    if on_stage:
                        on_stage("downloading")
                    if on_progress:
                        on_progress(10, 10)
                    if on_stage:
                        on_stage("verifying")
                    p = dest_dir / release.asset_name
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(b"ok")
                    if on_stage:
                        on_stage("ready")
                    return p

                mgr = UpdateManager(current_version="1.2.0", download_fn=fake_download)
                mgr.apply_check_result(UpdateCheckResult("update_available", "1.2.0", rel, "发现新版本 v2.0.0"))
                self.assertTrue(mgr.snapshot().should_show_banner)
                mgr.skip_version("2.0.0")
                self.assertFalse(mgr.snapshot().should_show_banner)
                self.assertTrue(mgr.start_download(rel, dest_dir=Path(tmp) / "dl"))
                for _ in range(50):
                    if mgr.snapshot().phase == "ready":
                        break
                    time.sleep(0.02)
                self.assertEqual(mgr.snapshot().phase, "ready")
                self.assertIsNotNone(mgr.snapshot().installer_path)


if __name__ == "__main__":
    unittest.main()
