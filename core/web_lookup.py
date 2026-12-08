"""联网辅助获取演出信息：解析大麦分享链接/ID、浏览器搜演出、公开详情页解析与手机联动直达。

原则：
- 仅请求公开详情页并尊重网页风控拦截（遇到滑块/punish 直接提示用户，不绕过任何验证）。
- 提供默认浏览器搜索入口与 ADB 手机直达大麦详情页联动，确保信息 100% 干净准确。
"""

from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime

from core.config_loader import sale_timezone
from core.page_extractor import extract_keyword

_PARAM_ID_RE = re.compile(r"(?:[?&#](?:id|itemId|projectId)=)(\d{6,16})", re.IGNORECASE)
_PATH_ID_RE = re.compile(r"m\.damai\.cn/shows/(\d{6,16})\.html", re.IGNORECASE)
_PURE_ID_RE = re.compile(r"^\s*(\d{7,16})\s*$")
_URL_IN_TEXT_RE = re.compile(r"https?://[^\s<>\"'\]】）)]+", re.IGNORECASE)
_DATA_DEFAULT_RE = re.compile(r'<input[^>]+id=["\']dataDefault["\'][^>]+value=["\']([^"\']+)["\']', re.IGNORECASE)
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_SALE_TIME_TEXT_RE = re.compile(r"(20\d{2}[-./年]\d{1,2}[-./月]\d{1,2}日?\s*\d{1,2}:\d{2}(?::\d{2})?)")


@dataclass
class WebShowInfo:
    item_id: str = ""
    show_name: str = ""
    keyword: str = ""
    sale_time: str = ""
    sessions: list[str] = field(default_factory=list)
    prices: list[str] = field(default_factory=list)
    blocked: bool = False
    detail: str = ""


def extract_damai_item_id(text: str) -> str | None:
    """从大麦分享文案、PC/H5 链接或纯数字 ID 中提取演出 itemId。"""
    raw = (text or "").strip()
    if not raw:
        return None
    for pat in (_PARAM_ID_RE, _PATH_ID_RE, _PURE_ID_RE):
        m = pat.search(raw)
        if m:
            return m.group(1)
    return None


def is_clipboard_damai_hint(text: str) -> bool:
    """判断剪贴板文本是否像大麦分享链接/口令（避免把普通数字误当演出 ID）。"""
    raw = (text or "").strip()
    if not raw or len(raw) > 500:
        return False
    if "damai" in raw.lower() or "大麦" in raw:
        return bool(_URL_IN_TEXT_RE.search(raw) or extract_damai_item_id(raw))
    return False


def resolve_damai_item_id(text: str, timeout: float = 5.0) -> str | None:
    """先本地提取 itemId；若为分享短链则追踪 HTTP 重定向展开提取。"""
    direct = extract_damai_item_id(text)
    if direct:
        return direct
    m_url = _URL_IN_TEXT_RE.search((text or "").strip())
    if not m_url:
        return None
    url = m_url.group(0)
    try:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
                )
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            final_url = resp.geturl() or ""
            hit = extract_damai_item_id(final_url)
            if hit:
                return hit
            body = resp.read(32768).decode("utf-8", "ignore")
            if "_____tmd_____" in body or "/punish?" in body:
                return None
            return extract_damai_item_id(body)
    except Exception:
        return None


def build_damai_search_url(keyword: str) -> str:
    """构造大麦官网搜索页 URL（供系统默认浏览器打开）。"""
    q = urllib.parse.urlencode({"keyword": (keyword or "").strip()})
    return f"https://search.damai.cn/search.htm?{q}"


def build_damai_detail_url(item_id: str) -> str:
    return f"https://detail.damai.cn/item.htm?id={item_id}"


def build_damai_mobile_url(item_id: str) -> str:
    return f"https://m.damai.cn/damai/detail/item.html?itemId={item_id}"


def _ms_to_sale_str(ms_val: object) -> str:
    try:
        ms = int(str(ms_val).strip())
        if ms <= 0:
            return ""
        if ms < 10_000_000_000:
            ms *= 1000
        dt = datetime.fromtimestamp(ms / 1000.0, tz=sale_timezone())
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return ""


def parse_damai_detail_html(raw_html: str, *, item_id: str = "") -> WebShowInfo:
    """解析大麦公开详情页 HTML，识别风控页并提取可见基础信息。"""
    if not raw_html:
        return WebShowInfo(item_id=item_id, detail="页面返回为空")
    if "_____tmd_____" in raw_html or "/punish?" in raw_html:
        return WebShowInfo(
            item_id=item_id,
            blocked=True,
            detail="网页触发安全验证（请点「手机打开」在 App 内读取，或用浏览器手动打开）",
        )

    show_name = ""
    sale_time = ""
    sessions: list[str] = []
    prices: list[str] = []

    m_data = _DATA_DEFAULT_RE.search(raw_html)
    if m_data:
        try:
            payload = json.loads(html.unescape(m_data.group(1)))
            if isinstance(payload, dict):
                show_name = str(payload.get("itemName") or payload.get("name") or "").strip()
                sale_time = _ms_to_sale_str(payload.get("sellStartTime") or payload.get("upTime") or 0)
                performs = payload.get("performBases") or payload.get("performs") or []
                if isinstance(performs, list):
                    for perf in performs:
                        if not isinstance(perf, dict):
                            continue
                        p_name = str(perf.get("name") or perf.get("performName") or "").strip()
                        if p_name and p_name not in sessions:
                            sessions.append(p_name)
                        skus = perf.get("performs") or perf.get("skuList") or []
                        if isinstance(skus, list):
                            for sku in skus:
                                if not isinstance(sku, dict):
                                    continue
                                s_name = str(sku.get("skuName") or sku.get("priceName") or "").strip()
                                if s_name and s_name not in prices:
                                    prices.append(s_name)
        except Exception:
            pass

    if not show_name:
        m_title = _TITLE_RE.search(raw_html)
        if m_title:
            title_txt = html.unescape(m_title.group(1)).strip()
            title_txt = re.sub(r"[-–—|｜]\s*大麦网.*$", "", title_txt).strip()
            if title_txt and "网上订票" not in title_txt:
                show_name = title_txt

    if not sale_time:
        m_sale = _SALE_TIME_TEXT_RE.search(raw_html)
        if m_sale:
            raw_t = re.sub(r"[年./]", "-", m_sale.group(1)).replace("月", "-").replace("日", " ")
            raw_t = re.sub(r"\s+", " ", raw_t).strip()
            if len(raw_t) == 16:
                raw_t += ":00"
            sale_time = raw_t

    keyword = extract_keyword(show_name) if show_name else ""
    return WebShowInfo(
        item_id=item_id,
        show_name=show_name,
        keyword=keyword,
        sale_time=sale_time,
        sessions=sessions[:8],
        prices=prices[:10],
        blocked=False,
    )


def fetch_damai_detail_html(item_id: str, timeout: float = 8.0) -> WebShowInfo:
    """请求大麦公开详情页并解析基础演出信息。"""
    url = build_damai_detail_url(item_id)
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "zh-CN,zh;q=0.9",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8", "ignore")
    return parse_damai_detail_html(body, item_id=item_id)


def open_damai_item_on_device(item_id: str, serial: str = "") -> bool:
    """通过 ADB 唤起手机端大麦 App 直接打开指定 itemId 演出详情页。"""
    from core.device import resolve_adb_exe

    adb = resolve_adb_exe()
    prefix = [adb, "-s", serial.strip()] if serial.strip() else [adb]
    uri = build_damai_mobile_url(item_id)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    res = subprocess.run(
        [*prefix, "shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", uri, "cn.damai"],
        capture_output=True,
        timeout=8,
        creationflags=flags,
    )
    return res.returncode == 0


def wait_damai_detail_ready(serial: str = "", timeout_s: float = 4.0) -> bool:
    """轮询检测手机大麦详情页是否已渲染完成（替代固定 sleep），最多等 timeout_s。"""
    import time
    from core.device import Device

    markers = ("立即购票", "立即预订", "特惠购票", "开售提醒", "想看", "场次", "票档")
    try:
        dev = Device(serial)
        dev.connect()
    except Exception:
        time.sleep(min(1.5, timeout_s))
        return False

    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            cur = dev.raw.app_current() or {}
            if cur.get("package") == "cn.damai":
                texts = dev.current_texts()
                if any(m in t for t in texts for m in markers):
                    return True
        except Exception:
            pass
        time.sleep(0.15)
    return False


__all__ = [
    "WebShowInfo",
    "build_damai_detail_url",
    "build_damai_mobile_url",
    "build_damai_search_url",
    "extract_damai_item_id",
    "fetch_damai_detail_html",
    "is_clipboard_damai_hint",
    "open_damai_item_on_device",
    "parse_damai_detail_html",
    "resolve_damai_item_id",
    "wait_damai_detail_ready",
]
