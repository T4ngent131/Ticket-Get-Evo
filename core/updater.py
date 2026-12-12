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
import threading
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
    return target


def launch_installer(installer_path: Path) -> None:
    """以 Inno Setup 静默覆盖并自动重启参数启动安装包。"""
    if not installer_path.is_file() or installer_path.suffix.lower() != ".exe":
        raise UpdateError(f"无效的安装包路径：{installer_path}")
    subprocess.Popen(
        [str(installer_path), "/SILENT", "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS"],
        close_fds=True,
    )
