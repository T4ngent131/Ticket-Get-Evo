"""内置更新引擎：基于 GitHub Releases 检查更新、流式下载、SHA256 校验与静默覆盖安装。

仅使用 Python 标准库，不新增第三方依赖。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable

from core.version import APP_VERSION, DEFAULT_GITHUB_REPO, DEFAULT_MIRROR_PREFIX

CHUNK_SIZE = 65536


class UpdateError(Exception):
    """更新检查、下载或校验失败。"""


@dataclass
class UpdateSettings:
    """用户更新设置（持久化到 %APPDATA%\\TicketBot\\update_settings.json）。"""

    github_repo: str = DEFAULT_GITHUB_REPO
    mirror_prefix: str = DEFAULT_MIRROR_PREFIX
    auto_check: bool = True
    skipped_version: str = ""


@dataclass(frozen=True)
class ReleaseInfo:
    """远程发布版本信息。"""

    version: str
    tag_name: str
    notes: str
    asset_name: str
    download_url: str
    sha256_url: str = ""
    size_bytes: int = 0
    html_url: str = ""


@dataclass(frozen=True)
class UpdateCheckResult:
    """检查更新结果：status 为 not_configured / update_available / up_to_date / error。"""

    status: str
    current_version: str
    release: ReleaseInfo | None = None
    message: str = ""


def settings_path() -> Path:
    override = os.environ.get("TICKETBOT_UPDATE_SETTINGS", "").strip()
    if override:
        return Path(override)
    if sys.platform.startswith("win"):
        appdata = os.environ.get("APPDATA", "").strip()
        base = (Path(appdata) / "TicketBot") if appdata else (Path.home() / "TicketBot")
    else:
        base = Path.home() / ".ticketbot"
    return base / "update_settings.json"


def load_update_settings() -> UpdateSettings:
    path = settings_path()
    if not path.is_file():
        return UpdateSettings()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return UpdateSettings()
        return UpdateSettings(
            github_repo=str(raw.get("github_repo", DEFAULT_GITHUB_REPO) or "").strip(),
            mirror_prefix=str(raw.get("mirror_prefix", DEFAULT_MIRROR_PREFIX) or "").strip(),
            auto_check=bool(raw.get("auto_check", True)),
            skipped_version=str(raw.get("skipped_version", "") or "").strip(),
        )
    except Exception:
        return UpdateSettings()


def save_update_settings(settings: UpdateSettings) -> Path:
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(settings), ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def parse_version(text: str) -> tuple[int, ...]:
    """把 'v0.3.0' / '0.3.0-rc1' 解析为可比较的整数元组。"""
    cleaned = (text or "").strip().lstrip("vV")
    core = re.split(r"[-+]", cleaned, maxsplit=1)[0]
    nums: list[int] = []
    for part in core.split("."):
        m = re.match(r"(\d+)", part.strip())
        if m:
            nums.append(int(m.group(1)))
    return tuple(nums) if nums else (0,)


def is_newer(remote: str, current: str = APP_VERSION) -> bool:
    r = parse_version(remote)
    c = parse_version(current)
    length = max(len(r), len(c))
    r_pad = r + (0,) * (length - len(r))
    c_pad = c + (0,) * (length - len(c))
    return r_pad > c_pad


def is_version_skipped(version: str, settings: UpdateSettings) -> bool:
    if not version or not settings.skipped_version:
        return False
    return parse_version(version) == parse_version(settings.skipped_version)


def format_bytes(size: int) -> str:
    val = max(0, int(size))
    if val < 1024:
        return f"{val} B"
    if val < 1024 ** 2:
        return f"{val / 1024:.0f} KB"
    if val < 1024 ** 3:
        return f"{val / (1024 ** 2):.1f} MB"
    return f"{val / (1024 ** 3):.2f} GB"


def format_speed(bytes_per_sec: float) -> str:
    if bytes_per_sec <= 0:
        return ""
    if bytes_per_sec < 1024:
        return f"{bytes_per_sec:.0f} B/s"
    if bytes_per_sec < 1024 ** 2:
        return f"{bytes_per_sec / 1024:.0f} KB/s"
    return f"{bytes_per_sec / (1024 ** 2):.1f} MB/s"


def format_eta(seconds: float | None) -> str:
    if seconds is None or seconds < 0:
        return ""
    if seconds < 1:
        return "即将完成"
    total_s = int(round(seconds))
    if total_s < 60:
        return f"剩余约 {total_s} 秒"
    mins, secs = divmod(total_s, 60)
    if secs == 0:
        return f"剩余约 {mins} 分钟"
    return f"剩余约 {mins} 分 {secs} 秒"


def apply_mirror(url: str, mirror_prefix: str) -> str:
    prefix = (mirror_prefix or "").strip()
    if not prefix or not url:
        return url
    if not prefix.endswith("/"):
        prefix += "/"
    return f"{prefix}{url}"


def _default_open(url: str, timeout: float = 10.0, headers: dict[str, str] | None = None):
    req = urllib.request.Request(url, headers=headers or {"User-Agent": f"TicketBot/{APP_VERSION}"})
    return urllib.request.urlopen(req, timeout=timeout)


def _pick_installer_asset(assets: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, str]:
    exe_assets = [a for a in assets if str(a.get("name", "")).lower().endswith(".exe")]
    preferred = [a for a in exe_assets if str(a.get("name", "")).lower().startswith("ticketbot-setup-")]
    chosen = preferred[0] if preferred else (exe_assets[0] if exe_assets else None)
    if chosen is None:
        return None, ""
    chosen_name = str(chosen.get("name", ""))
    sha_url = ""
    for a in assets:
        name = str(a.get("name", ""))
        if name == f"{chosen_name}.sha256" or name.upper() == "SHA256SUMS.TXT":
            sha_url = str(a.get("browser_download_url", "") or "")
            break
    return chosen, sha_url


class _MarkdownBodyExtractor(HTMLParser):
    """提取 GitHub Release 页面中 markdown-body 区域的纯文本更新说明。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._depth = 0
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        if tag_l == "div":
            if self._depth > 0:
                self._depth += 1
            else:
                cls = dict(attrs).get("class") or ""
                if "markdown-body" in cls.split():
                    self._depth = 1
            return
        if self._depth == 0:
            return
        if tag_l == "li":
            self._parts.append("- ")
        elif tag_l == "br":
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self._depth == 0:
            return
        tag_l = tag.lower()
        if tag_l == "div":
            self._depth -= 1
            if self._depth == 0:
                self._parts.append("\n")
            return
        if tag_l in ("p", "li", "h1", "h2", "h3", "h4", "h5", "h6"):
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._depth > 0 and data:
            self._parts.append(data)

    def text(self) -> str:
        raw = "".join(self._parts)
        return re.sub(r"\n{3,}", "\n\n", raw).strip()


def _extract_notes_from_html(page_html: str) -> str:
    parser = _MarkdownBodyExtractor()
    parser.feed(page_html)
    parser.close()
    return parser.text()


def _extract_assets_from_html(cleaned_repo: str, tag: str, page_html: str) -> list[dict[str, Any]]:
    quoted_tag = urllib.parse.quote(tag, safe="")
    tag_pattern = re.escape(tag) if quoted_tag == tag else f"(?:{re.escape(tag)}|{re.escape(quoted_tag)})"
    pattern = re.compile(
        rf"/{re.escape(cleaned_repo)}/releases/download/{tag_pattern}/[^\"'\s<>?#]+",
        re.IGNORECASE,
    )
    seen: set[str] = set()
    assets: list[dict[str, Any]] = []
    for path in pattern.findall(page_html):
        if path in seen:
            continue
        seen.add(path)
        name = urllib.parse.unquote(path.rsplit("/", 1)[-1])
        assets.append({
            "name": name,
            "browser_download_url": f"https://github.com{path}",
            "size": 0,
        })
    return assets


def _check_github_release_web(
    cleaned_repo: str,
    *,
    current_version: str,
    timeout: float,
    open_fn,
) -> dict[str, Any]:
    """当 GitHub API 触发 403/429 限流时，改走网页端 releases/latest + expanded_assets。"""
    headers = {
        "User-Agent": f"TicketBot/{current_version}",
        "Accept": "text/html,application/xhtml+xml",
    }
    latest_url = f"https://github.com/{cleaned_repo}/releases/latest"
    with open_fn(latest_url, timeout=timeout, headers=headers) as resp:
        final_url = resp.geturl() if hasattr(resp, "geturl") else latest_url
        page_html = resp.read().decode("utf-8", errors="replace")

    m = re.search(r"/releases/tag/([^/?#]+)", final_url or "")
    if not m:
        m = re.search(r"/releases/tag/([^\"'\s<>/?#]+)", page_html)
    if not m:
        raise UpdateError("未能从 GitHub 发布页解析最新版本号")
    tag = urllib.parse.unquote(m.group(1)).strip()
    if not tag:
        raise UpdateError("未能从 GitHub 发布页解析最新版本号")

    notes = _extract_notes_from_html(page_html)
    assets: list[dict[str, Any]] = []
    expanded_url = f"https://github.com/{cleaned_repo}/releases/expanded_assets/{urllib.parse.quote(tag, safe='')}"
    try:
        with open_fn(expanded_url, timeout=timeout, headers=headers) as resp2:
            expanded_html = resp2.read().decode("utf-8", errors="replace")
        assets = _extract_assets_from_html(cleaned_repo, tag, expanded_html)
    except Exception:
        assets = []
    if not assets:
        assets = _extract_assets_from_html(cleaned_repo, tag, page_html)

    return {
        "tag_name": tag,
        "name": tag,
        "body": notes,
        "html_url": f"https://github.com/{cleaned_repo}/releases/tag/{tag}",
        "assets": assets,
    }


def check_github_release(
    repo: str,
    *,
    current_version: str = APP_VERSION,
    mirror_prefix: str = "",
    timeout: float = 8.0,
    opener=None,
) -> UpdateCheckResult:
    cleaned_repo = (repo or "").strip().strip("/")
    if not cleaned_repo or "/" not in cleaned_repo:
        return UpdateCheckResult(
            status="not_configured",
            current_version=current_version,
            message="尚未配置 GitHub 仓库（owner/repo），可在下方填写后检查更新，或使用本地安装包升级",
        )

    api_url = f"https://api.github.com/repos/{cleaned_repo}/releases/latest"
    open_fn = opener or _default_open
    headers = {
        "User-Agent": f"TicketBot/{current_version}",
        "Accept": "application/vnd.github+json",
    }
    try:
        with open_fn(api_url, timeout=timeout, headers=headers) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429):
            try:
                payload = _check_github_release_web(
                    cleaned_repo,
                    current_version=current_version,
                    timeout=timeout,
                    open_fn=open_fn,
                )
            except Exception as fallback_exc:
                return UpdateCheckResult(
                    status="error",
                    current_version=current_version,
                    message=f"GitHub API 限流（HTTP {exc.code}），网页降级检查也失败：{fallback_exc}",
                )
        else:
            return UpdateCheckResult(status="error", current_version=current_version, message=f"GitHub API 返回 HTTP {exc.code}")
    except Exception as exc:
        return UpdateCheckResult(status="error", current_version=current_version, message=f"检查更新失败：{exc}")

    tag = str(payload.get("tag_name") or "").strip()
    version = tag.lstrip("vV") or str(payload.get("name") or "").strip()
    assets = payload.get("assets") or []
    asset, sha_raw_url = _pick_installer_asset(assets if isinstance(assets, list) else [])
    if asset is None:
        return UpdateCheckResult(
            status="error",
            current_version=current_version,
            message=f"最新版本 {tag or '(未知)'} 中未找到 .exe 安装包",
        )

    dl_url = apply_mirror(str(asset.get("browser_download_url") or ""), mirror_prefix)
    sha_url = apply_mirror(sha_raw_url, mirror_prefix) if sha_raw_url else ""
    release = ReleaseInfo(
        version=version,
        tag_name=tag or f"v{version}",
        notes=str(payload.get("body") or "").strip() or "暂无更新说明",
        asset_name=str(asset.get("name") or f"TicketBot-Setup-{version}.exe"),
        download_url=dl_url,
        sha256_url=sha_url,
        size_bytes=int(asset.get("size") or 0),
        html_url=str(payload.get("html_url") or ""),
    )
    if is_newer(version, current_version):
        return UpdateCheckResult(
            status="update_available",
            current_version=current_version,
            release=release,
            message=f"发现新版本 v{version}（当前 v{current_version}）",
        )
    return UpdateCheckResult(
        status="up_to_date",
        current_version=current_version,
        release=release,
        message=f"当前已是最新版本 v{current_version}",
    )


def parse_sha256_text(text: str, filename: str) -> str | None:
    """从 .sha256 或 SHA256SUMS.txt 中提取对应文件的 64 位十六进制摘要。"""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    for ln in lines:
        m = re.match(r"^([0-9a-fA-F]{64})(?:\s+\*?(.+))?$", ln)
        if not m:
            continue
        digest, fname = m.group(1).lower(), (m.group(2) or "").strip()
        if not fname or Path(fname).name == filename:
            return digest
    return None


def verify_sha256(file_path: Path, expected_hex: str) -> bool:
    h = hashlib.sha256()
    with file_path.open("rb") as handle:
        while True:
            chunk = handle.read(CHUNK_SIZE)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower() == expected_hex.strip().lower()


def download_installer(
    release: ReleaseInfo,
    dest_dir: Path,
    *,
    on_progress: Callable[[int, int], None] | None = None,
    on_stage: Callable[[str], None] | None = None,
    stop_event: threading.Event | None = None,
    timeout: float = 20.0,
    opener=None,
) -> Path:
    """流式下载安装包并校验 SHA256（若提供），返回最终 .exe 路径。"""
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / release.asset_name
    part = dest_dir / f"{release.asset_name}.part"
    open_fn = opener or _default_open
    headers = {"User-Agent": f"TicketBot/{APP_VERSION}"}

    if on_stage is not None:
        on_stage("downloading")
    downloaded = 0
    try:
        with open_fn(release.download_url, timeout=timeout, headers=headers) as resp:
            total = int(getattr(resp, "headers", {}).get("Content-Length") or release.size_bytes or 0)
            with part.open("wb") as out:
                while True:
                    if stop_event is not None and stop_event.is_set():
                        raise UpdateError("已取消下载")
                    chunk = resp.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    out.write(chunk)
                    downloaded += len(chunk)
                    if on_progress is not None:
                        on_progress(downloaded, total)
    except UpdateError:
        part.unlink(missing_ok=True)
        raise
    except Exception as exc:
        part.unlink(missing_ok=True)
        raise UpdateError(f"下载安装包失败：{exc}") from exc

    if on_stage is not None:
        on_stage("verifying")
    if release.sha256_url:
        try:
            with open_fn(release.sha256_url, timeout=10.0, headers=headers) as resp:
                sha_text = resp.read().decode("utf-8", errors="replace")
            expected = parse_sha256_text(sha_text, release.asset_name)
            if expected and not verify_sha256(part, expected):
                part.unlink(missing_ok=True)
                raise UpdateError("安装包 SHA256 校验失败，文件可能已损坏")
        except UpdateError:
            raise
        except Exception as exc:
            part.unlink(missing_ok=True)
            raise UpdateError(f"获取或校验 SHA256 失败：{exc}") from exc

    if target.exists():
        target.unlink()
    part.replace(target)
    if on_stage is not None:
        on_stage("ready")
    return target


def launch_installer(installer_path: Path) -> None:
    """以 Inno Setup 静默覆盖并自动重启参数启动安装包。"""
    if not installer_path.is_file() or installer_path.suffix.lower() != ".exe":
        raise UpdateError(f"无效的安装包路径：{installer_path}")
    subprocess.Popen(
        [str(installer_path), "/SILENT", "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS"],
        close_fds=True,
    )


@dataclass(frozen=True)
class UpdateSnapshot:
    """更新管理器对外暴露的不可变状态快照。"""

    phase: str = "idle"
    current_version: str = APP_VERSION
    release: ReleaseInfo | None = None
    check_result: UpdateCheckResult | None = None
    message: str = ""
    downloaded_bytes: int = 0
    total_bytes: int = 0
    speed_bps: float = 0.0
    eta_s: float | None = None
    installer_path: Path | None = None
    banner_dismissed: bool = False
    skipped_version: str = ""

    @property
    def progress_ratio(self) -> float:
        if self.phase in ("verifying", "ready"):
            return 1.0
        if self.total_bytes > 0:
            return max(0.0, min(1.0, self.downloaded_bytes / self.total_bytes))
        return 0.0

    @property
    def should_show_banner(self) -> bool:
        if self.phase in ("downloading", "verifying", "ready"):
            return True
        if self.banner_dismissed:
            return False
        if self.phase == "update_available" and self.release is not None:
            return not is_version_skipped(self.release.version, UpdateSettings(skipped_version=self.skipped_version))
        return False


class UpdateManager:
    """线程安全的软件更新状态机：统一驱动顶部横幅、后台下载与更新弹窗。"""

    def __init__(
        self,
        *,
        current_version: str = APP_VERSION,
        check_fn=None,
        download_fn=None,
        settings_loader=None,
        settings_saver=None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._lock = threading.RLock()
        self._current_version = current_version
        self._check_fn = check_fn or check_github_release
        self._download_fn = download_fn or download_installer
        self._settings_loader = settings_loader or load_update_settings
        self._settings_saver = settings_saver or save_update_settings
        self._clock = clock
        self._stop_event = threading.Event()
        self._listeners: list[Callable[[UpdateSnapshot], None]] = []
        settings = self._settings_loader()
        self._snapshot = UpdateSnapshot(
            phase="idle",
            current_version=current_version,
            skipped_version=settings.skipped_version,
        )

    def snapshot(self) -> UpdateSnapshot:
        with self._lock:
            return self._snapshot

    def subscribe(self, cb: Callable[[UpdateSnapshot], None]) -> None:
        with self._lock:
            if cb not in self._listeners:
                self._listeners.append(cb)

    def unsubscribe(self, cb: Callable[[UpdateSnapshot], None]) -> None:
        with self._lock:
            if cb in self._listeners:
                self._listeners.remove(cb)

    def _emit(self, snap: UpdateSnapshot) -> UpdateSnapshot:
        with self._lock:
            self._snapshot = snap
            listeners = list(self._listeners)
        for cb in listeners:
            try:
                cb(snap)
            except Exception:
                pass
        return snap

    def apply_check_result(self, result: UpdateCheckResult) -> UpdateSnapshot:
        settings = self._settings_loader()
        with self._lock:
            cur = self._snapshot
            prev_ver = cur.release.version if cur.release is not None else ""
            new_ver = result.release.version if result.release is not None else ""
            dismissed = False if (new_ver and new_ver != prev_ver) else cur.banner_dismissed
            snap = UpdateSnapshot(
                phase=result.status,
                current_version=result.current_version or self._current_version,
                release=result.release,
                check_result=result,
                message=result.message,
                banner_dismissed=dismissed,
                skipped_version=settings.skipped_version,
            )
        return self._emit(snap)

    def check_async(self, settings: UpdateSettings | None = None, *, silent: bool = False) -> None:
        with self._lock:
            if self._snapshot.phase in ("checking", "downloading", "verifying"):
                return
            cfg = settings or self._settings_loader()
            if not silent:
                self._emit(
                    UpdateSnapshot(
                        phase="checking",
                        current_version=self._current_version,
                        release=self._snapshot.release,
                        check_result=self._snapshot.check_result,
                        message="正在检查最新版本…",
                        banner_dismissed=self._snapshot.banner_dismissed,
                        skipped_version=cfg.skipped_version,
                    )
                )

        def _worker() -> None:
            res = self._check_fn(
                cfg.github_repo,
                current_version=self._current_version,
                mirror_prefix=cfg.mirror_prefix,
            )
            self.apply_check_result(res)

        threading.Thread(target=_worker, name="update-check", daemon=True).start()

    def start_download(self, release: ReleaseInfo | None = None, *, dest_dir: Path | None = None) -> bool:
        with self._lock:
            cur = self._snapshot
            if cur.phase in ("checking", "downloading", "verifying"):
                return False
            target_release = release or cur.release
            if target_release is None:
                return False
            self._stop_event.clear()
            dest = dest_dir or (Path(tempfile.gettempdir()) / "ticketbot_updates")
            self._emit(
                UpdateSnapshot(
                    phase="downloading",
                    current_version=self._current_version,
                    release=target_release,
                    check_result=cur.check_result,
                    message=f"正在下载 v{target_release.version}…",
                    downloaded_bytes=0,
                    total_bytes=target_release.size_bytes,
                    speed_bps=0.0,
                    eta_s=None,
                    installer_path=None,
                    banner_dismissed=False,
                    skipped_version=cur.skipped_version,
                )
            )

        def _worker() -> None:
            last_emit_at = self._clock()
            last_sample_at = last_emit_at
            last_sample_bytes = 0
            ema_speed = 0.0

            def _on_progress(downloaded: int, total: int) -> None:
                nonlocal last_emit_at, last_sample_at, last_sample_bytes, ema_speed
                now = self._clock()
                dt_sample = now - last_sample_at
                if dt_sample >= 0.2 and downloaded > last_sample_bytes:
                    inst_speed = (downloaded - last_sample_bytes) / dt_sample
                    ema_speed = inst_speed if ema_speed <= 0 else (0.35 * inst_speed + 0.65 * ema_speed)
                    last_sample_at = now
                    last_sample_bytes = downloaded
                eta: float | None = None
                if total > 0 and ema_speed > 0 and downloaded < total:
                    eta = (total - downloaded) / ema_speed
                if (now - last_emit_at) >= 0.1 or (total > 0 and downloaded >= total):
                    last_emit_at = now
                    with self._lock:
                        cur_snap = self._snapshot
                        if cur_snap.phase != "downloading":
                            return
                        snap = UpdateSnapshot(
                            phase="downloading",
                            current_version=cur_snap.current_version,
                            release=target_release,
                            check_result=cur_snap.check_result,
                            message=f"正在下载 v{target_release.version}…",
                            downloaded_bytes=downloaded,
                            total_bytes=total,
                            speed_bps=ema_speed,
                            eta_s=eta,
                            banner_dismissed=False,
                            skipped_version=cur_snap.skipped_version,
                        )
                    self._emit(snap)

            def _on_stage(stage: str) -> None:
                if stage != "verifying":
                    return
                with self._lock:
                    cur_snap = self._snapshot
                    snap = UpdateSnapshot(
                        phase="verifying",
                        current_version=cur_snap.current_version,
                        release=target_release,
                        check_result=cur_snap.check_result,
                        message="正在校验安装包完整性 (SHA256)…",
                        downloaded_bytes=cur_snap.total_bytes or cur_snap.downloaded_bytes,
                        total_bytes=cur_snap.total_bytes or cur_snap.downloaded_bytes,
                        speed_bps=0.0,
                        eta_s=None,
                        banner_dismissed=False,
                        skipped_version=cur_snap.skipped_version,
                    )
                self._emit(snap)

            try:
                kwargs: dict[str, Any] = {
                    "on_progress": _on_progress,
                    "on_stage": _on_stage,
                    "stop_event": self._stop_event,
                }
                try:
                    exe_path = self._download_fn(target_release, dest, **kwargs)
                except TypeError:
                    kwargs.pop("on_stage", None)
                    exe_path = self._download_fn(target_release, dest, **kwargs)
                with self._lock:
                    cur_snap = self._snapshot
                    final_bytes = cur_snap.total_bytes or cur_snap.downloaded_bytes
                    snap = UpdateSnapshot(
                        phase="ready",
                        current_version=cur_snap.current_version,
                        release=target_release,
                        check_result=cur_snap.check_result,
                        message=f"v{target_release.version} 已下载并校验完成，可随时重启安装",
                        downloaded_bytes=final_bytes,
                        total_bytes=final_bytes,
                        speed_bps=0.0,
                        eta_s=None,
                        installer_path=exe_path,
                        banner_dismissed=False,
                        skipped_version=cur_snap.skipped_version,
                    )
                self._emit(snap)
            except UpdateError as exc:
                msg = str(exc)
                with self._lock:
                    cur_snap = self._snapshot
                    if "已取消下载" in msg:
                        snap = UpdateSnapshot(
                            phase="update_available",
                            current_version=cur_snap.current_version,
                            release=target_release,
                            check_result=cur_snap.check_result,
                            message="已取消下载",
                            banner_dismissed=False,
                            skipped_version=cur_snap.skipped_version,
                        )
                    else:
                        snap = UpdateSnapshot(
                            phase="error",
                            current_version=cur_snap.current_version,
                            release=target_release,
                            check_result=cur_snap.check_result,
                            message=msg,
                            banner_dismissed=False,
                            skipped_version=cur_snap.skipped_version,
                        )
                self._emit(snap)

        threading.Thread(target=_worker, name="update-download", daemon=True).start()
        return True

    def cancel_download(self) -> None:
        self._stop_event.set()

    def skip_version(self, version: str | None = None) -> UpdateSettings:
        cur_settings = self._settings_loader()
        with self._lock:
            target = version or (self._snapshot.release.version if self._snapshot.release is not None else "")
        updated = UpdateSettings(
            github_repo=cur_settings.github_repo,
            mirror_prefix=cur_settings.mirror_prefix,
            auto_check=cur_settings.auto_check,
            skipped_version=target.strip(),
        )
        self._settings_saver(updated)
        with self._lock:
            cur = self._snapshot
            snap = UpdateSnapshot(
                phase=cur.phase,
                current_version=cur.current_version,
                release=cur.release,
                check_result=cur.check_result,
                message=f"已跳过 v{target}，后续有更高版本时再提醒" if target else cur.message,
                downloaded_bytes=cur.downloaded_bytes,
                total_bytes=cur.total_bytes,
                speed_bps=cur.speed_bps,
                eta_s=cur.eta_s,
                installer_path=cur.installer_path,
                banner_dismissed=True,
                skipped_version=updated.skipped_version,
            )
        self._emit(snap)
        return updated

    def dismiss_banner(self) -> None:
        with self._lock:
            cur = self._snapshot
            if cur.banner_dismissed:
                return
            snap = UpdateSnapshot(
                phase=cur.phase,
                current_version=cur.current_version,
                release=cur.release,
                check_result=cur.check_result,
                message=cur.message,
                downloaded_bytes=cur.downloaded_bytes,
                total_bytes=cur.total_bytes,
                speed_bps=cur.speed_bps,
                eta_s=cur.eta_s,
                installer_path=cur.installer_path,
                banner_dismissed=True,
                skipped_version=cur.skipped_version,
            )
        self._emit(snap)

    def save_settings(self, github_repo: str, mirror_prefix: str, auto_check: bool) -> UpdateSettings:
        cur_settings = self._settings_loader()
        updated = UpdateSettings(
            github_repo=github_repo.strip(),
            mirror_prefix=mirror_prefix.strip(),
            auto_check=bool(auto_check),
            skipped_version=cur_settings.skipped_version,
        )
        self._settings_saver(updated)
        return updated
