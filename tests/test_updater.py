"""内置更新模块单元测试：版本比较、设置持久化、GitHub Release 检查、下载与 SHA256 校验。"""

from __future__ import annotations

import hashlib
import io
import json
import os
import tempfile
import unittest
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
    def __init__(self, data: bytes, headers: dict[str, str] | None = None) -> None:
        self._buf = io.BytesIO(data)
        self.headers = headers or {"Content-Length": str(len(data))}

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


if __name__ == "__main__":
    unittest.main()
