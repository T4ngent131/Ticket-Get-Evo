"""手机当前页智能提取：融合 XML 控件树（过滤系统通知）与双引擎离线 OCR，高精度提取演出配置。"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from core.config_loader import sale_timezone
from core.device import Device
from core.ocr import OcrBox, merge_same_line_boxes, recognize_image
from core.selectors import load_platform_registry

_TIME_FULL_RE = re.compile(r"(20\d{2})[-./年](\d{1,2})[-./月](\d{1,2})日?\s*(\d{1,2}):(\d{2})(?::(\d{2}))?")
_TIME_SHORT_RE = re.compile(r"(\d{1,2})[月./-](\d{1,2})日?\s*(\d{1,2}):(\d{2})")
_TIME_REL_RE = re.compile(r"(今天|今日|明天|明日|后天)\s*(\d{1,2}):(\d{2})")
_COUNTDOWN_RE = re.compile(r"(?:距开抢|距开售|倒计时|还有)\s*(?:(\d{1,2})\s*天\s*)?(\d{1,2})[:：时](\d{1,2})[:：分](\d{1,2})")
_SESSION_RE = re.compile(r"(?:20\d{2}[-./]\d{1,2}[-./]\d{1,2}|\d{1,2}[月./-]\d{1,2}日?|周[一二三四五六日天]).{0,10}\d{1,2}:\d{2}")
_PRICE_RANGE_RE = re.compile(r"(?:\d{2,5}\s*[-~—]\s*\d{2,5}|(?:¥|￥)\s*\d{2,5}\s+\d{2,5})")
_PRICE_YUAN_RE = re.compile(r"(?:¥|￥)\s*(\d{2,5})|(\d{2,5})\s*元")
_PRICE_TIER_RE = re.compile(r"^(?:看台|内场|VIP|SVIP|亲子|双人|早鸟|普通|学生|站席|坐席)?\s*[¥￥]?\s*(\d{3,4})\s*元?$", re.IGNORECASE)
_CN_NAME_RE = re.compile(r"^[\u4e00-\u9fa5·]{2,4}$")

_SALE_KEYWORDS = ("开抢", "开售", "开票", "预售")
_SHOW_KEYWORDS = ("演唱会", "巡回", "巡演", "音乐节", "音乐会", "Live", "LIVE", "话剧", "舞台剧", "脱口秀", "专场", "歌剧", "演出", "站")

_UI_NOISE = {
    "立即购票", "立即预订", "立即购买", "开售提醒", "提交订单", "确认订单",
    "确定", "确认", "取消", "返回", "首页", "刷新", "分享", "客服", "想看",
    "观演人", "选择观演人", "实名观演人", "添加观演人", "演出详情", "购票须知",
    "实名制购票", "电子票", "不支持退", "有条件退", "缺货登记", "暂时无票",
    "正在充电", "信号满格", "已选", "未选", "默认", "编辑", "删除", "已预约", "去预约",
}

_NOISE_SUBSTRINGS = (
    "WLAN", "信号满格", "正在充电", "http://", "https://", "通知：",
    "系统通知", "官网通知", "应用商店", "电池电量", "开发模式", "USB 调试",
    "人想看", "购票须知", "实名制", "不支持退", "有条件退", "满减", "优惠券",
    "场次时间", "当地时间", "优惠说明", "抢票攻略", "全部视频", "大麦想看",
    "预选本次", "仅供参考", "实际时长",
)

_VIEWER_NOISE = {
    "抢票攻略", "去设置", "大麦想看", "特惠购票", "帮助想看", "全部视频",
    "演唱会", "音乐节", "总票代", "优惠说明", "重要通知", "条件退",
    "帮助", "全部", "预约", "热卖", "播放", "想看", "分享", "客服", "详情",
}
_VIEWER_BAD_SUFFIXES = ("站", "节", "会", "票", "退", "售", "卖", "约", "频", "助", "部", "放", "折", "起", "馆", "场", "区", "路")


def is_plausible_viewer_name(name: str) -> bool:
    """判断字符串是否像真实中文观演人姓名，过滤 UI 按钮与城市站名。"""
    s = (name or "").strip()
    if not _CN_NAME_RE.match(s):
        return False
    if s in _UI_NOISE or s in _VIEWER_NOISE:
        return False
    if s.endswith(_VIEWER_BAD_SUFFIXES):
        return False
    return True

_PLATFORM_TEXT_HINTS = (
    ("大麦", "damai"),
    ("猫眼", "maoyan"),
    ("淘票票", "taopiaopiao"),
    ("秀动", "showstart"),
    ("票星球", "piaoxingqiu"),
    ("纷玩岛", "binwandao"),
)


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
    sources: tuple[str, ...] = ()
    ocr_engine: str = ""
    elapsed_ms: int = 0
    raw_count: int = 0


_CATEGORY_PREFIX_RE = re.compile(
    r"^(?:演唱会|音乐节|音乐会|话剧歌剧|话剧|舞台剧|脱口秀|体育赛事|展览休闲|Livehouse|戏曲|亲子|总票代)\s*",
    re.IGNORECASE,
)


def _clean_show_title(title: str) -> str:
    """去掉大麦详情页左上角分类角标（如「演唱会」「总票代」）前缀。"""
    text = (title or "").strip()
    while True:
        nxt = _CATEGORY_PREFIX_RE.sub("", text, count=1).strip()
        if nxt == text:
            break
        text = nxt
    return text


def extract_keyword(title: str) -> str:
    """从演出全名中自动提取适合作为详情页校验的关键字（2~8 字）。"""
    text = _clean_show_title(title)
    if not text:
        return ""
    text = re.sub(r"^[^：:]{1,12}通知[：:]\s*", "", text)
    text = re.sub(r"^[【\[][^】\]]{1,10}[】\]]\s*", "", text)
    # 去掉开头的「杭州·」「广州·」「北京丨」等城市前缀
    text = re.sub(r"^[\u4e00-\u9fa5]{2,4}[·•丨|]\s*", "", text)
    parts = [p.strip() for p in re.split(r"[\s\-—–|｜/·(（【「『《：:]+", text) if p.strip()]
    for part in parts:
        # 跳过纯年份/纯数字前缀（如 "2026 陈小春 ..." 不取 "2026"）
        if re.fullmatch(r"\d{2,4}", part):
            continue
        if len(part) >= 2:
            return part[:8]
    if parts:
        return parts[0][:8]
    return text[:8]


def _parse_sale_time(texts: list[str], now: datetime) -> str:
    ordered = sorted(texts, key=lambda t: (0 if any(k in t for k in _SALE_KEYWORDS) else 1))
    for text in ordered:
        m = _TIME_FULL_RE.search(text)
        if m:
            y, mo, d, h, mi, s = (int(x) if x is not None else 0 for x in m.groups())
            try:
                return datetime(y, mo, d, h, mi, s).strftime("%Y-%m-%d %H:%M:%S")
            except ValueError:
                continue

        m2 = _TIME_SHORT_RE.search(text)
        if m2 and any(k in text for k in _SALE_KEYWORDS):
            mo, d, h, mi = (int(x) for x in m2.groups())
            try:
                cand = datetime(now.year, mo, d, h, mi, 0, tzinfo=now.tzinfo)
                if (now - cand).days > 30:
                    cand = cand.replace(year=now.year + 1)
                return cand.strftime("%Y-%m-%d %H:%M:%S")
            except ValueError:
                continue

        m3 = _TIME_REL_RE.search(text)
        if m3 and any(k in text for k in _SALE_KEYWORDS):
            day_word, h_s, mi_s = m3.groups()
            offset = 0 if day_word in ("今天", "今日") else (1 if day_word in ("明天", "明日") else 2)
            base = (now + timedelta(days=offset)).replace(hour=int(h_s), minute=int(mi_s), second=0, microsecond=0)
            return base.strftime("%Y-%m-%d %H:%M:%S")

    for text in texts:
        m4 = _COUNTDOWN_RE.search(text)
        if m4:
            days = int(m4.group(1) or 0)
            hrs, mins, secs = int(m4.group(2)), int(m4.group(3)), int(m4.group(4))
            target = now + timedelta(days=days, hours=hrs, minutes=mins, seconds=secs)
            # 整分对齐，避免毫秒误差
            if target.second >= 30:
                target = target + timedelta(minutes=1)
            return target.replace(second=0, microsecond=0).strftime("%Y-%m-%d %H:%M:%S")
    return ""


def _dedup_keep_order(items: list[str], *, ignore_spaces: bool = False) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        key = re.sub(r"\s+", "", item) if ignore_spaces else item
        if item and key not in seen:
            seen.add(key)
            out.append(item)
    return out


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", (text or "").strip())


def fuse_xml_and_ocr_boxes(xml_boxes: list[OcrBox], ocr_boxes: list[OcrBox]) -> list[OcrBox]:
    """融合 XML 与 OCR 文本框：保留全部 XML 框，补充 XML 未覆盖到的 OCR 文本。"""
    fused = list(xml_boxes)
    xml_norms = [_norm(b.text) for b in xml_boxes if b.text.strip()]
    for ob in ocr_boxes:
        on = _norm(ob.text)
        if not on:
            continue
        if any(on == xn or (len(on) >= 4 and on in xn) for xn in xml_norms):
            continue
        fused.append(ob)
    return fused


def _detect_platform(package_name: str, texts: list[str]) -> str | None:
    if package_name:
        try:
            for info in load_platform_registry():
                if info.package and info.package == package_name:
                    return info.id
        except Exception:
            pass
    joined = "\n".join(texts[:25])
    for hint, pid in _PLATFORM_TEXT_HINTS:
        if hint in joined:
            return pid
    return None


def _score_title(box: OcrBox, screen_height: int) -> int:
    text = box.text.strip()
    score = 0
    if text.startswith(("【", "[")):
        score += 40
    if any(k in text for k in _SHOW_KEYWORDS):
        score += 35
    if screen_height > 0 and box.y1 < screen_height * 0.55:
        score += 25
    if box.height >= 36:
        score += 15
    if 8 <= len(text) <= 36:
        score += 10
    if any(k in text for k in ("体育场", "体育馆", "大剧院", "路", "号")) and not any(k in text for k in _SHOW_KEYWORDS):
        score -= 30
    return score


def parse_page_boxes(
    boxes: list[OcrBox],
    *,
    package_name: str = "",
    screen_height: int = 0,
    now: datetime | None = None,
) -> ExtractedPage:
    """从带坐标的文本框集合解析演出信息。"""
    ref_now = now or datetime.now(tz=sale_timezone())
    valid_boxes = [b for b in boxes if b.text and b.text.strip()]
    merged_boxes = merge_same_line_boxes(valid_boxes)

    # 同时保留合并行与原始框文本（按顺序去重）
    all_boxes: list[OcrBox] = []
    seen_texts: set[str] = set()
    for b in merged_boxes + valid_boxes:
        t = b.text.strip()
        if t and t not in seen_texts:
            seen_texts.add(t)
            all_boxes.append(OcrBox(t, b.x1, b.y1, b.x2, b.y2, b.confidence, b.source))

    all_texts = [b.text for b in all_boxes]
    platform_id = _detect_platform(package_name, all_texts)
    sale_time = _parse_sale_time(all_texts, ref_now)

    # 收集页面中的价格区间上下限（如 ￥399-1699），避免把拆散的 399 / 1699 误当成单档票价
    range_bounds: set[str] = set()
    for t in all_texts:
        for rm in _PRICE_RANGE_RE.finditer(t):
            nums = re.findall(r"\d{2,5}", rm.group(0))
            range_bounds.update(nums)

    sessions: list[str] = []
    prices: list[str] = []
    title_candidates: list[OcrBox] = []
    is_detail_page = any(k in t for t in all_texts for k in ("人想看", "抢票攻略", "特惠购票", "全部视频"))
    viewer_context = (not is_detail_page) and any(
        k in t for t in all_texts for k in ("选择观演人", "实名观演人", "添加观演人")
    )
    viewers: list[str] = []

    for box in all_boxes:
        text = box.text
        if text in _UI_NOISE or len(text) <= 1:
            continue
        if any(noise in text for noise in _NOISE_SUBSTRINGS):
            continue

        m_sess = _SESSION_RE.search(text)
        if m_sess and not any(k in text for k in _SALE_KEYWORDS) and len(text) <= 45:
            clean_sess = re.sub(r"[\s|丨｜,，]+约\s*\d+\s*分钟.*$", "", text[m_sess.start():]).strip()
            if clean_sess:
                sessions.append(clean_sess)
            continue

        if not _PRICE_RANGE_RE.search(text):
            clean_price = re.sub(r"(?:缺货登记|暂时无票|已售罄|无票|预售|热卖)+$", "", text).strip()
            if not clean_price:
                continue
            m_tier = _PRICE_TIER_RE.match(clean_price)
            if m_tier:
                val = int(m_tier.group(1))
                # 纯数字且恰好是详情页价格区间端点的，忽略
                if clean_price.isdigit() and clean_price in range_bounds:
                    continue
                if 50 <= val <= 20000:
                    prices.append(clean_price)
                continue
            m_yuan = _PRICE_YUAN_RE.search(clean_price)
            if m_yuan and len(clean_price) <= 18 and not any(k in clean_price for k in ("起", "优惠", "满减", "立减")):
                val = int(m_yuan.group(1) or m_yuan.group(2))
                if 50 <= val <= 20000:
                    prices.append(clean_price)
                continue

        if viewer_context and is_plausible_viewer_name(text):
            viewers.append(text)
            continue

        if 4 <= len(text) <= 45 and re.search(r"[\u4e00-\u9fa5]", text) and not any(k in text for k in _SALE_KEYWORDS):
            title_candidates.append(box)

    show_name = ""
    if title_candidates:
        best = max(title_candidates, key=lambda b: (_score_title(b, screen_height), len(b.text)))
        show_name = _clean_show_title(best.text) or best.text

    keyword = extract_keyword(show_name) if show_name else ""

    return ExtractedPage(
        platform=platform_id,
        show_name=show_name,
        keyword=keyword,
        sale_time=sale_time,
        sessions=_dedup_keep_order(sessions, ignore_spaces=True)[:8],
        prices=_dedup_keep_order(prices, ignore_spaces=True)[:10],
        viewers=_dedup_keep_order(viewers)[:8],
        raw_count=len(valid_boxes),
    )


def parse_page_texts(
    texts: list[str],
    *,
    package_name: str = "",
    now: datetime | None = None,
) -> ExtractedPage:
    """从页面可见文本列表解析演出信息（兼容旧调用方）。"""
    boxes = [OcrBox(text=t.strip(), x1=0, y1=i * 40, x2=400, y2=i * 40 + 32, source="xml") for i, t in enumerate(texts) if t and t.strip()]
    return parse_page_boxes(boxes, package_name=package_name, now=now)


def capture_from_device(serial: str = "", *, use_ocr: bool = True) -> ExtractedPage:
    """连接当前在线手机/模拟器，融合 XML 控件树与截图 OCR 提取页面信息。"""
    t0 = time.perf_counter()
    dev = Device(serial)
    dev.connect()

    pkg, (_w, h), xml_boxes = dev.dump_ui_boxes(exclude_system_ui=True)
    sources: list[str] = ["XML"] if xml_boxes else []
    ocr_engine = ""
    fused = list(xml_boxes)

    if use_ocr:
        try:
            img = dev.screenshot_image()
            ocr_res = recognize_image(img, crop_top_ratio=0.045, min_confidence=0.45)
            ocr_engine = ocr_res.engine
            if ocr_res.boxes:
                fused = fuse_xml_and_ocr_boxes(xml_boxes, ocr_res.boxes)
                sources.append(ocr_res.engine)
        except Exception:
            pass

    page = parse_page_boxes(fused, package_name=pkg, screen_height=h)
    page.sources = tuple(sources)
    page.ocr_engine = ocr_engine
    page.elapsed_ms = int((time.perf_counter() - t0) * 1000)
    return page
