"""双引擎离线 OCR：RapidOCR（PaddleOCR v4 ONNX）为主，Windows 原生 WinRT OCR 兜底。

提供：
- `recognize_image`: 识别截图并返回带屏幕像素坐标的 `OcrResult`
- `merge_same_line_boxes`: 按行高与水平间距智能拼接同行的碎片文本框
- `find_text_center`: 在全屏截图中定位目标文案中心点，供 Driver 兜底点击
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_RAPID_LOCK = threading.Lock()
_RAPID_ENGINE: Any = None
_RAPID_INIT_FAILED = False
_RAPID_WARMED = False
_RAPID_PROVIDER = "cpu"


@dataclass(frozen=True)
class OcrBox:
    """单个识别文本框（屏幕原始像素坐标）。"""

    text: str
    x1: int
    y1: int
    x2: int
    y2: int
    confidence: float = 1.0
    source: str = "ocr"

    @property
    def cx(self) -> int:
        return (self.x1 + self.x2) // 2

    @property
    def cy(self) -> int:
        return (self.y1 + self.y2) // 2

    @property
    def width(self) -> int:
        return max(0, self.x2 - self.x1)

    @property
    def height(self) -> int:
        return max(0, self.y2 - self.y1)


@dataclass
class OcrResult:
    """单次 OCR 识别结果。"""

    boxes: list[OcrBox]
    engine: str
    elapsed_ms: int
    image_size: tuple[int, int] = (0, 0)


def _needs_space(left: str, right: str) -> bool:
    if not left or not right:
        return False
    lc = left[-1]
    rc = right[0]
    if lc in "¥￥【[(（/:-·" or rc in "】])）元/:,-·":
        return False
    if "\u4e00" <= lc <= "\u9fff" or "\u4e00" <= rc <= "\u9fff":
        return False
    return True


def merge_same_line_boxes(boxes: list[OcrBox], *, max_gap_ratio: float = 1.8) -> list[OcrBox]:
    """把同一水平行且间距较近的碎片框拼接成完整语义行。

    例如：`¥` + `680` -> `¥680`；`12月15日` + `13:18` + `开抢` -> `12月15日 13:18 开抢`；
    而左右并排间隔较宽的 `[看台380]` 与 `[看台580]` 会保持独立不被误拼。
    """
    valid = [b for b in boxes if b.text and b.text.strip()]
    if not valid:
        return []

    ordered = sorted(valid, key=lambda b: (b.cy, b.x1))
    rows: list[list[OcrBox]] = []
    for box in ordered:
        placed = False
        for row in rows:
            ref = row[-1]
            h_min = max(1, min(ref.height, box.height))
            v_overlap = min(ref.y2, box.y2) - max(ref.y1, box.y1)
            if v_overlap >= 0.45 * h_min or abs(ref.cy - box.cy) <= 0.55 * h_min:
                row.append(box)
                placed = True
                break
        if not placed:
            rows.append([box])

    merged_out: list[OcrBox] = []
    for row in rows:
        row.sort(key=lambda b: b.x1)
        cur = row[0]
        for nxt in row[1:]:
            avg_h = max(8.0, (cur.height + nxt.height) / 2.0)
            gap = nxt.x1 - cur.x2
            if -0.35 * avg_h <= gap <= max_gap_ratio * avg_h:
                sep = " " if _needs_space(cur.text.strip(), nxt.text.strip()) else ""
                cur = OcrBox(
                    text=f"{cur.text.strip()}{sep}{nxt.text.strip()}",
                    x1=min(cur.x1, nxt.x1),
                    y1=min(cur.y1, nxt.y1),
                    x2=max(cur.x2, nxt.x2),
                    y2=max(cur.y2, nxt.y2),
                    confidence=min(cur.confidence, nxt.confidence),
                    source=cur.source if cur.source == nxt.source else "fused",
                )
            else:
                merged_out.append(cur)
                cur = nxt
        merged_out.append(cur)
    return merged_out


def _has_dml_provider() -> bool:
    try:
        import onnxruntime as ort

        return "DmlExecutionProvider" in ort.get_available_providers()
    except Exception:
        return False


def _get_rapidocr():
    global _RAPID_ENGINE, _RAPID_INIT_FAILED, _RAPID_PROVIDER
    if _RAPID_ENGINE is not None:
        return _RAPID_ENGINE
    if _RAPID_INIT_FAILED:
        return None
    with _RAPID_LOCK:
        if _RAPID_ENGINE is not None:
            return _RAPID_ENGINE
        if _RAPID_INIT_FAILED:
            return None
        try:
            from rapidocr_onnxruntime import RapidOCR

            if _has_dml_provider():
                try:
                    _RAPID_ENGINE = RapidOCR(det_use_dml=True, cls_use_dml=True, rec_use_dml=True)
                    _RAPID_PROVIDER = "dml"
                    return _RAPID_ENGINE
                except Exception:
                    pass
            _RAPID_ENGINE = RapidOCR()
            _RAPID_PROVIDER = "cpu"
            return _RAPID_ENGINE
        except Exception:
            _RAPID_INIT_FAILED = True
            return None


def warmup_ocr() -> str:
    """在 READY 阶段预热 RapidOCR（尤其是 DirectML 首次 shader 编译），返回所用引擎标识。"""
    global _RAPID_WARMED
    engine = _get_rapidocr()
    if engine is None:
        return "none"
    with _RAPID_LOCK:
        if not _RAPID_WARMED:
            try:
                import numpy as np

                dummy = np.zeros((160, 320, 3), dtype=np.uint8)
                engine(dummy)
                _RAPID_WARMED = True
            except Exception:
                pass
    return _RAPID_PROVIDER


def _run_rapidocr(
    image,
    *,
    crop_top_ratio: float,
    min_confidence: float,
    max_side: int = 1280,
) -> list[OcrBox] | None:
    engine = _get_rapidocr()
    if engine is None:
        return None
    try:
        import numpy as np
        from PIL import Image
    except Exception:
        return None

    rgb = image.convert("RGB")
    orig_w, orig_h = rgb.size
    crop_y = int(orig_h * max(0.0, min(0.25, crop_top_ratio)))
    work = rgb.crop((0, crop_y, orig_w, orig_h)) if crop_y > 0 else rgb

    w, h = work.size
    scale = 1.0
    if max(w, h) > max_side:
        scale = float(max_side) / float(max(w, h))
        work = work.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.LANCZOS)

    res, _ = engine(np.array(work))
    boxes: list[OcrBox] = []
    for item in res or []:
        if len(item) < 3:
            continue
        poly, text, conf = item[0], str(item[1] or "").strip(), float(item[2] or 0.0)
        if not text or conf < min_confidence:
            continue
        xs = [float(pt[0]) / scale for pt in poly]
        ys = [float(pt[1]) / scale + crop_y for pt in poly]
        boxes.append(
            OcrBox(
                text=text,
                x1=int(round(min(xs))),
                y1=int(round(min(ys))),
                x2=int(round(max(xs))),
                y2=int(round(max(ys))),
                confidence=conf,
                source="rapidocr",
            )
        )
    return boxes


def _run_winrt_ocr(image, *, crop_top_ratio: float) -> list[OcrBox] | None:
    if not sys.platform.startswith("win"):
        return None
    rgb = image.convert("RGB")
    orig_w, orig_h = rgb.size
    crop_y = int(orig_h * max(0.0, min(0.25, crop_top_ratio)))
    work = rgb.crop((0, crop_y, orig_w, orig_h)) if crop_y > 0 else rgb

    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
            tmp_path = tf.name
        work.save(tmp_path, format="PNG")
        escaped = tmp_path.replace("'", "''")
        ps_script = f"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime] | Out-Null
[Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime] | Out-Null
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {{ $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' }})[0]
function Await($op, $t) {{ $asTaskGeneric.MakeGenericMethod($t).Invoke($null, @($op)).GetAwaiter().GetResult() }}
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync('{escaped}')) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bmp = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$lang = [Windows.Globalization.Language]::new('zh-Hans-CN')
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
if ($null -eq $engine) {{ $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() }}
$res = Await ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
$out = @()
foreach ($line in $res.Lines) {{
    $x1 = 999999; $y1 = 999999; $x2 = 0; $y2 = 0
    foreach ($w in $line.Words) {{
        $r = $w.BoundingRect
        if ($r.X -lt $x1) {{ $x1 = $r.X }}
        if ($r.Y -lt $y1) {{ $y1 = $r.Y }}
        if (($r.X + $r.Width) -gt $x2) {{ $x2 = $r.X + $r.Width }}
        if (($r.Y + $r.Height) -gt $y2) {{ $y2 = $r.Y + $r.Height }}
    }}
    $out += [PSCustomObject]@{{ text = $line.Text; x1 = [int]$x1; y1 = [int]$y1; x2 = [int]$x2; y2 = [int]$y2 }}
}}
$out | ConvertTo-Json -Compress
"""
        res = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=8.0,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        )
        if res.returncode != 0 or not (res.stdout or "").strip():
            return None
        data = json.loads(res.stdout.strip())
        if isinstance(data, dict):
            data = [data]
        boxes: list[OcrBox] = []
        for item in data:
            txt = str(item.get("text") or "").strip()
            if not txt:
                continue
            boxes.append(
                OcrBox(
                    text=txt,
                    x1=int(item.get("x1", 0)),
                    y1=int(item.get("y1", 0)) + crop_y,
                    x2=int(item.get("x2", 0)),
                    y2=int(item.get("y2", 0)) + crop_y,
                    confidence=0.8,
                    source="winrt",
                )
            )
        return boxes
    except Exception:
        return None
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def recognize_image(
    image,
    *,
    crop_top_ratio: float = 0.045,
    min_confidence: float = 0.45,
    max_side: int = 1280,
) -> OcrResult:
    """对 PIL.Image 执行离线 OCR：优先 RapidOCR，失败时回退 Windows WinRT OCR。"""
    t0 = time.perf_counter()
    size = getattr(image, "size", (0, 0))
    boxes = _run_rapidocr(
        image,
        crop_top_ratio=crop_top_ratio,
        min_confidence=min_confidence,
        max_side=max_side,
    )
    if boxes is not None:
        return OcrResult(
            boxes=boxes,
            engine="rapidocr",
            elapsed_ms=int((time.perf_counter() - t0) * 1000),
            image_size=size,
        )
    winrt_boxes = _run_winrt_ocr(image, crop_top_ratio=crop_top_ratio)
    if winrt_boxes is not None:
        return OcrResult(
            boxes=winrt_boxes,
            engine="winrt",
            elapsed_ms=int((time.perf_counter() - t0) * 1000),
            image_size=size,
        )
    return OcrResult(
        boxes=[],
        engine="none",
        elapsed_ms=int((time.perf_counter() - t0) * 1000),
        image_size=size,
    )


def _norm_text(text: str) -> str:
    s = re.sub(r"\s+", "", (text or "").strip())
    # 兼容详情页 2026.12.19 与选票页 2026-12-19 的日期分隔符差异
    return re.sub(r"(\d)[./](\d)", r"\1-\2", s)


_DT_FULL_SIG_RE = re.compile(r"(20\d{2})[-./](\d{1,2})[-./](\d{1,2}).*?(\d{1,2}:\d{2})")
_DT_MD_SIG_RE = re.compile(r"(\d{1,2})[-./月](\d{1,2})日?.*?(\d{1,2}:\d{2})")


def _extract_datetime_sig(text: str) -> tuple[str, str] | None:
    """提取规范日期时间签名 `(YYYY-MM-DD, HH:MM)` 或 `(MM-DD, HH:MM)`，屏蔽脏前缀与格式差异。"""
    s = _norm_text(text)
    m = _DT_FULL_SIG_RE.search(s)
    if m:
        y, mo, d, hm = m.groups()
        return f"{y}-{int(mo):02d}-{int(d):02d}", hm
    m2 = _DT_MD_SIG_RE.search(s)
    if m2:
        mo, d, hm = m2.groups()
        return f"{int(mo):02d}-{int(d):02d}", hm
    return None


def match_boxes_center(boxes: list[OcrBox], targets: list[str], *, exact: bool = False) -> tuple[int, int, str] | None:
    """从已有 OcrBox 列表中匹配目标文案中心坐标（零 OCR 开销，供同页缓存复用）。"""
    cleaned = [t.strip() for t in targets if t and t.strip()]
    if not cleaned or not boxes:
        return None
    candidates = boxes + merge_same_line_boxes(boxes)
    for target in cleaned:
        tn = _norm_text(target)
        tn_no_yuan = tn[:-1] if tn.endswith("元") and tn[:-1].isdigit() else tn
        for box in candidates:
            bn = _norm_text(box.text)
            bn_clean = re.sub(r"(?:预售|热卖)$", "", bn)
            bn_no_yuan = bn_clean[:-1] if bn_clean.endswith("元") and bn_clean[:-1].isdigit() else bn_clean
            if bn == tn or bn_clean == tn or (tn_no_yuan.isdigit() and bn_no_yuan == tn_no_yuan):
                return box.cx, box.cy, box.text
    for target in cleaned:
        t_sig = _extract_datetime_sig(target)
        if t_sig is None:
            continue
        for box in candidates:
            b_sig = _extract_datetime_sig(box.text)
            if b_sig is not None and (
                b_sig == t_sig
                or (b_sig[1] == t_sig[1] and (b_sig[0].endswith(t_sig[0]) or t_sig[0].endswith(b_sig[0])))
            ):
                return box.cx, box.cy, box.text
    if exact:
        return None
    for target in cleaned:
        tn = _norm_text(target)
        if len(tn) < 2:
            continue
        for box in candidates:
            bn = _norm_text(box.text)
            bn_clean = re.sub(r"(?:预售|热卖)$", "", bn)
            if tn in bn or (len(bn_clean) >= 6 and bn_clean in tn):
                return box.cx, box.cy, box.text
    return None


def find_text_center(
    image,
    targets: list[str],
    *,
    exact: bool = False,
    region_bottom_ratio: float | None = None,
    region_band: tuple[float, float] | None = None,
    max_side: int = 860,
) -> tuple[int, int, str] | None:
    """在截图中查找目标文案的中心坐标 `(cx, cy, matched_text)`。

    支持 `region_bottom_ratio`（底部裁剪）或 `region_band=(top_ratio, bottom_ratio)`（中部裁剪），大幅减少像素提速 OCR。
    """
    cleaned = [t.strip() for t in targets if t and t.strip()]
    if not cleaned or image is None:
        return None

    work = image
    offset_y = 0
    w, h = image.size
    if region_bottom_ratio is not None and 0.05 <= region_bottom_ratio < 1.0:
        offset_y = int(h * (1.0 - region_bottom_ratio))
        work = image.crop((0, offset_y, w, h))
    elif region_band is not None:
        top_r, bot_r = region_band
        if 0.0 <= top_r < bot_r <= 1.0:
            offset_y = int(h * top_r)
            work = image.crop((0, offset_y, w, int(h * bot_r)))

    res = recognize_image(work, crop_top_ratio=0.0, min_confidence=0.45, max_side=max_side)
    if not res.boxes:
        return None

    hit = match_boxes_center(res.boxes, cleaned, exact=exact)
    if hit is None:
        return None
    return hit[0], hit[1] + offset_y, hit[2]
