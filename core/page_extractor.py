"""手机当前页智能提取：从 uiautomator2 控件文本中识别平台、演出名、关键字、开票时间、场次、票档与观演人。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

from core.config_loader import sale_timezone
from core.device import Device
from core.selectors import load_platform_registry

_TIME_FULL_RE = re.compile(r"(20\d{2})[-./年](\d{1,2})[-./月](\d{1,2})日?\s*(\d{1,2}):(\d{2})(?::(\d{2}))?")
_TIME_SHORT_RE = re.compile(r"(\d{1,2})[月.-](\d{1,2})日?\s*(\d{1,2}):(\d{2})")
_SESSION_RE = re.compile(r"(?:20\d{2}[-./]\d{1,2}[-./]\d{1,2}|\d{1,2}[月.-]\d{1,2}日?|周[一二三四五六日天]).{0,10}\d{1,2}:\d{2}")
_PRICE_YUAN_RE = re.compile(r"(?:¥|￥)\s*(\d{2,5})|(\d{2,5})\s*元")
_PRICE_TIER_RE = re.compile(r"^(?:看台|内场|VIP|SVIP|亲子|双人|早鸟|普通|学生|站席|坐席)?\s*[¥￥]?\s*(\d{3,4})\s*元?$", re.IGNORECASE)
_CN_NAME_RE = re.compile(r"^[\u4e00-\u9fa5·]{2,4}$")

_UI_NOISE = {
    "立即购票", "立即预订", "立即购买", "开售提醒", "提交订单", "确认订单",
    "确定", "确认", "取消", "返回", "首页", "刷新", "分享", "客服", "想看",
    "观演人", "选择观演人", "实名观演人", "添加观演人", "演出详情", "购票须知",
    "实名制购票", "电子票", "不支持退", "有条件退", "缺货登记", "暂时无票",
    "正在充电", "信号满格", "已选", "未选", "默认", "编辑", "删除",
}


@dataclass
class ExtractedPage:
    """从手机当前页提取出的结构化候选信息。"""

    platform: str | None = None
    show_name: str = ""
    keyword: str = ""
    sale_time: str = ""
    sessions: list[str] = field(default_factory=list)
    prices: list[str] = field(default_factory=list)
    viewers: list[str] = field(default_factory=list)


def extract_keyword(title: str) -> str:
    """从演出全名中自动提取适合作为详情页校验的关键字（2~8 字）。"""
    text = (title or "").strip()
    if not text:
        return ""
    # 去掉开头的【城市】或 [城市] 标签
    text = re.sub(r"^[【\[][^】\]]{1,10}[】\]]\s*", "", text)
    # 按常见分隔符截断，取第一段核心词
    part = re.split(r"[\s\-—–|｜/·(（【]+", text)[0].strip()
    if len(part) >= 2:
        return part[:8]
    return text[:8]


def _parse_sale_time(texts: list[str], now: datetime) -> str:
    # 优先匹配带「开抢/开售」提示的文本
    ordered = sorted(texts, key=lambda t: (0 if any(k in t for k in ("开抢", "开售", "开票")) else 1))
    for text in ordered:
        m = _TIME_FULL_RE.search(text)
        if m:
            y, mo, d, h, mi, s = (int(x) if x is not None else 0 for x in m.groups())
            try:
                return datetime(y, mo, d, h, mi, s).strftime("%Y-%m-%d %H:%M:%S")
            except ValueError:
                continue
        m2 = _TIME_SHORT_RE.search(text)
        if m2 and any(k in text for k in ("开抢", "开售", "开票", "预售")):
            mo, d, h, mi = (int(x) for x in m2.groups())
            try:
                return datetime(now.year, mo, d, h, mi, 0).strftime("%Y-%m-%d %H:%M:%S")
            except ValueError:
                continue
    return ""


def _dedup_keep_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def parse_page_texts(
    texts: list[str],
    *,
    package_name: str = "",
    now: datetime | None = None,
) -> ExtractedPage:
    """从页面可见文本列表解析演出信息（纯函数）。"""
    ref_now = now or datetime.now(tz=sale_timezone())
    cleaned = [t.strip() for t in texts if t and t.strip()]

    platform_id: str | None = None
    if package_name:
        try:
            for info in load_platform_registry():
                if info.package and info.package == package_name:
                    platform_id = info.id
                    break
        except Exception:
            pass

    sale_time = _parse_sale_time(cleaned, ref_now)

    sessions: list[str] = []
    prices: list[str] = []
    title_candidates: list[str] = []
    viewer_context = any("观演人" in t or "身份证" in t for t in cleaned)
    viewers: list[str] = []

    for text in cleaned:
        if text in _UI_NOISE or len(text) <= 1:
            continue
        if any(noise in text for noise in ("WLAN", "信号满格", "正在充电", "上午", "下午", "http://", "https://")):
            continue

        # 场次候选
        if _SESSION_RE.search(text) and not any(k in text for k in ("开抢", "开售", "开票")) and len(text) <= 40:
            sessions.append(text)
            continue

        # 票档候选
        m_tier = _PRICE_TIER_RE.match(text)
        if m_tier:
            prices.append(text)
            continue
        m_yuan = _PRICE_YUAN_RE.search(text)
        if m_yuan and len(text) <= 18 and not any(k in text for k in ("起", "优惠", "满减")):
            prices.append(text)
            continue

        # 观演人候选（仅在观演人上下文中提取 2~4 字中文姓名）
        if viewer_context and _CN_NAME_RE.match(text) and text not in _UI_NOISE:
            viewers.append(text)
            continue

        # 演出标题候选：长度适中、含中文、非纯数字/时间
        if 4 <= len(text) <= 45 and re.search(r"[\u4e00-\u9fa5]", text) and not any(
            k in text for k in ("开抢", "开售", "开票", "市", "区", "体育场", "体育馆", "大剧院")
        ):
            title_candidates.append(text)

    show_name = ""
    if title_candidates:
        # 优先选带【城市】或最长且合理的标题
        bracketed = [t for t in title_candidates if t.startswith(("【", "["))]
        show_name = bracketed[0] if bracketed else max(title_candidates, key=len)

    keyword = extract_keyword(show_name) if show_name else ""

    return ExtractedPage(
        platform=platform_id,
        show_name=show_name,
        keyword=keyword,
        sale_time=sale_time,
        sessions=_dedup_keep_order(sessions)[:8],
        prices=_dedup_keep_order(prices)[:10],
        viewers=_dedup_keep_order(viewers)[:8],
    )


def capture_from_device(serial: str = "") -> ExtractedPage:
    """连接当前在线手机/模拟器并提取页面信息。"""
    dev = Device(serial)
    dev.connect()
    pkg = ""
    try:
        pkg = str(dev.raw.info.get("currentPackageName") or "")
    except Exception:
        pass
    texts = dev.current_texts()
    return parse_page_texts(texts, package_name=pkg)
