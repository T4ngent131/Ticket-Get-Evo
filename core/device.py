"""设备层：唯一允许直接接触 uiautomator2 连接对象的地方之一（另一个是 Driver）。

职责：连接真机、检查 App 是否安装、保持唤醒、读取当前页文本、截图。
不包含任何业务判断，也不认识 selectors。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from core.errors import DeviceError


@dataclass(frozen=True)
class AdbDeviceInfo:
    """`adb devices -l` 解析出的单台设备信息。"""

    serial: str
    state: str
    model: str = ""
    product: str = ""

    @property
    def is_online(self) -> bool:
        return self.state == "device"

    @property
    def clean_model(self) -> str:
        return self.model.replace("_", " ").strip()

    @property
    def display_name(self) -> str:
        return f"{self.clean_model} ({self.serial})" if self.clean_model else self.serial

    @property
    def short_label(self) -> str:
        if self.clean_model:
            return self.clean_model[:14] + "…" if len(self.clean_model) > 14 else self.clean_model
        return self.serial if len(self.serial) <= 14 else self.serial[:12] + "…"


def parse_adb_devices_output(stdout: str) -> list[AdbDeviceInfo]:
    """解析 `adb devices -l` 输出为设备列表。"""
    devices: list[AdbDeviceInfo] = []
    lines = [ln.strip() for ln in (stdout or "").splitlines()[1:] if ln.strip()]
    for ln in lines:
        parts = ln.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        model = ""
        product = ""
        for token in parts[2:]:
            if token.startswith("model:"):
                model = token.split(":", 1)[1]
            elif token.startswith("product:"):
                product = token.split(":", 1)[1]
        devices.append(AdbDeviceInfo(serial=serial, state=state, model=model, product=product))
    return devices


def resolve_adb_exe() -> str:
    """优先使用打包内置 ADB（ADBUTILS_ADB_PATH），其次系统 PATH。"""
    return os.environ.get("ADBUTILS_ADB_PATH", "").strip() or shutil.which("adb") or "adb"


def list_adb_devices(timeout: float = 2.0) -> list[AdbDeviceInfo]:
    """调用 `adb devices -l` 获取当前连接设备列表（失败返回空列表）。"""
    adb_exe = resolve_adb_exe()
    kwargs: dict = {
        "capture_output": True,
        "text": True,
        "timeout": timeout,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if sys.platform.startswith("win"):
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    try:
        res = subprocess.run([adb_exe, "devices", "-l"], **kwargs)
    except Exception:
        return []
    if res.returncode != 0:
        return []
    return parse_adb_devices_output(res.stdout or "")


def _pick_serial_from_list(serials: list[str]) -> str:
    """在未指定 serial 时，从在线设备列表里挑选唯一默认设备。

    MuMu 等模拟器会同时暴露 `127.0.0.1:16384` 与 `emulator-5554`，
    属于同一台模拟器的双入口，此时自动优先选用 `127.0.0.1:*`；
    只有存在多台物理真机时才报错要求用户指定 `device.serial`。
    """
    if not serials:
        return ""
    if len(serials) == 1:
        return serials[0]
    physical = [s for s in serials if not s.startswith(("127.0.0.1:", "emulator-"))]
    if len(physical) <= 1:
        for s in serials:
            if s.startswith("127.0.0.1:"):
                return s
        return serials[0]
    raise DeviceError(
        f"检测到多台在线设备（{', '.join(serials)}），"
        "请在场次配置的「高级策略设置 → 指定设备序列号」中填写目标设备"
    )


class Device:
    """一台通过 USB 连接的安卓真机。"""

    def __init__(self, serial: str = "") -> None:
        self.serial = (serial or "").strip()
        self._d = None
        self._screen_stream = None
        self._display_size: tuple[int, int] | None = None

    def display_size(self) -> tuple[int, int] | None:
        """返回设备屏幕物理宽高 `(width, height)`（缓存结果，失败返回 None）。"""
        if self._display_size is not None:
            return self._display_size
        if self._d is None:
            return None
        try:
            info = self._d.info or {}
            w = int(info.get("displayWidth") or 0)
            h = int(info.get("displayHeight") or 0)
            if w > 0 and h > 0:
                self._display_size = (w, h)
                return self._display_size
        except Exception:
            pass
        return None

    def start_screen_stream(self, logger=None) -> bool:
        """尝试启动 scrcpy 实时帧流（失败静默返回 False，不影响回退截图）。"""
        if self._screen_stream is not None and self._screen_stream.is_alive():
            return True
        try:
            from core.screen_stream import ScrcpyScreenStream

            stream = ScrcpyScreenStream(self.serial, logger=logger)
            if stream.start(wait_first_frame_s=1.8):
                self._screen_stream = stream
                self.display_size()
                return True
            stream.stop()
        except Exception:
            pass
        return False

    def stop_screen_stream(self) -> None:
        if self._screen_stream is not None:
            try:
                self._screen_stream.stop()
            except Exception:
                pass
            self._screen_stream = None

    def latest_rgb_frame(self, max_age_s: float = 0.6):
        """若 scrcpy 实时帧流活跃，直接返回最新 RGB numpy 数组（< 2ms），否则 None。"""
        if self._screen_stream is None:
            return None
        return self._screen_stream.latest_rgb(max_age_s=max_age_s)

    # ------------------------------------------------------------------ 连接
    def connect(self) -> None:
        """连接设备。

        异常:
            DeviceError: uiautomator2 导入失败或连接失败，信息里带排查提示。
        """
        try:
            import uiautomator2 as u2  # 延迟导入：无真机环境也能跑单测/配置检查
        except Exception as exc:  # pragma: no cover - 依赖缺失时才会走到
            raise DeviceError(
                f"无法导入 uiautomator2（{exc}）；请先 python -m pip install -r requirements.txt"
            ) from exc
        try:
            target_serial = self.serial
            if not target_serial:
                try:
                    import adbutils

                    serials = [d.serial for d in adbutils.adb.device_list()]
                except Exception:
                    serials = []
                target_serial = _pick_serial_from_list(serials)
                if target_serial:
                    self.serial = target_serial
            self._d = u2.connect(target_serial) if target_serial else u2.connect()
        except DeviceError:
            raise
        except Exception as exc:
            raise DeviceError(
                "连接安卓设备失败：请检查 USB 线是否插好、手机是否开启开发者选项与 USB 调试、"
                "是否在手机上点了「允许 USB 调试」，然后运行 adb devices 确认能看到设备"
                f"（原始错误：{exc}）"
            ) from exc
        if self._d is None:
            raise DeviceError("连接安卓设备失败：uiautomator2 返回空设备对象，请运行 adb devices 排查")
        try:  # 收紧默认等待，避免任何调用默认等 20 秒
            self._d.wait_timeout = 0.5
        except Exception:
            pass

    def is_connected(self) -> bool:
        """快速判断设备是否仍然在线，不抛异常。"""
        if self._d is None:
            return False
        try:
            info = self._d.info
            return bool(info)
        except Exception:
            return False

    @property
    def raw(self):
        """返回 uiautomator2 的 Device 对象，仅供 Driver 内部使用。"""
        if self._d is None:
            raise DeviceError("设备尚未连接，请先调用 connect()")
        return self._d

    # ------------------------------------------------------------------ App
    def is_app_installed(self, package: str) -> bool:
        """判断包是否已安装；包名为空时返回 False（注册表未确认的骨架平台）。"""
        if not package:
            return False
        try:
            packages = self.raw.app_list()
        except Exception as exc:
            raise DeviceError(f"读取已安装应用列表失败（{exc}）；请运行 adb devices 确认连接") from exc
        return package in set(packages or [])

    def start_app(self, package: str) -> None:
        """启动 App（只在 precheck 阶段使用，首开链路中禁止重启 App）。"""
        if not package:
            raise DeviceError("平台包名为空（注册表尚未真机确认），无法启动 App")
        try:
            self.raw.app_start(package, wait=True)
        except Exception as exc:
            raise DeviceError(f"启动 App 失败（{package}）：{exc}") from exc

    def keep_awake(self) -> bool:
        """尽量让手机保持常亮；做不到返回 False，由调用方降级为 WARN。"""
        ok = True
        try:
            self.raw.screen_on()
        except Exception:
            ok = False
        try:
            self.raw.shell("svc power stayon true")
        except Exception:
            ok = False
        return ok

    # ------------------------------------------------------------------ 读取
    def current_texts(self) -> list[str]:
        """返回当前页所有可见文本（text 与 content-desc 属性）。"""
        try:
            hierarchy = self.raw.dump_hierarchy()
        except Exception as exc:
            raise DeviceError(f"读取当前页控件树失败（{exc}）；设备可能已断开") from exc
        try:
            root = ET.fromstring(hierarchy)
        except ET.ParseError as exc:
            raise DeviceError(f"当前页控件树不是合法 XML：{exc}") from exc
        texts: list[str] = []
        for node in root.iter():
            for attr in ("text", "content-desc"):
                value = (node.get(attr) or "").strip()
                if value:
                    texts.append(value)
        return texts

    def page_keyword_present(self, keyword: str) -> bool:
        """当前页是否出现指定关键字（精确包含，大小写敏感由调用方决定）。"""
        if not keyword:
            return False
        return any(keyword in text for text in self.current_texts())

    def screenshot(self, path: Path | str) -> Path:
        """截图保存到指定路径，返回实际路径。"""
        target = Path(path)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            self.raw.screenshot(str(target))
        except Exception as exc:
            raise DeviceError(f"截图失败（{target}）：{exc}") from exc
        if not target.exists():
            raise DeviceError(f"截图失败：文件未生成 {target}")
        return target

    def press_back(self) -> None:
        """按一次返回键（优先走 scrcpy 控制通道，失败回退 uiautomator2）。"""
        if self._screen_stream is not None and self._screen_stream.is_control_ready():
            try:
                if self._screen_stream.press_back():
                    return
            except Exception:
                pass
        try:
            self.raw.press("back")
        except Exception as exc:
            raise DeviceError(f"按返回键失败（{exc}）") from exc

    def pull_to_refresh(self) -> bool:
        """在当前页下拉刷新，优先走 scrcpy 极速滑动，失败降级 raw.swipe_ext。"""
        if self._screen_stream is not None and self._screen_stream.is_control_ready():
            try:
                disp = self.display_size()
                if disp is not None:
                    cx = disp[0] // 2
                    y1 = int(disp[1] * 0.28)
                    y2 = int(disp[1] * 0.72)
                    if self._screen_stream.swipe(
                        cx,
                        y1,
                        cx,
                        y2,
                        screen_size=disp,
                        steps=10,
                        duration_s=0.16,
                    ):
                        return True
            except Exception:
                pass
        try:
            self.raw.swipe_ext("down", scale=0.6)
            return True
        except Exception:
            try:
                self.raw.swipe(0.5, 0.3, 0.5, 0.75)
                return True
            except Exception:
                return False

    def scroll_down(self, scale: float = 0.55) -> bool:
        """在当前页向上滑动手指以向下浏览列表内容，失败返回 False。"""
        if self._screen_stream is not None and self._screen_stream.is_control_ready():
            try:
                disp = self.display_size()
                if disp is not None:
                    cx = disp[0] // 2
                    y1 = int(disp[1] * 0.72)
                    y2 = int(disp[1] * max(0.18, 0.72 - scale * 0.75))
                    if self._screen_stream.swipe(cx, y1, cx, y2, screen_size=disp):
                        return True
            except Exception:
                pass
        try:
            self.raw.swipe_ext("up", scale=scale)
            return True
        except Exception:
            try:
                self.raw.swipe(0.5, 0.72, 0.5, 0.30)
                return True
            except Exception:
                return False

    def sleep(self, seconds: float) -> None:
        """在设备对象上睡一小会儿（便于测试替换）。"""
        time.sleep(seconds)

    # ------------------------------------------------------------------ OCR 辅助
    def screenshot_image(self):
        """截取当前屏幕并返回 PIL.Image 对象（优先从 scrcpy 内存帧流秒取）。"""
        from PIL import Image

        if self._screen_stream is not None:
            try:
                stream_img = self._screen_stream.latest_image(max_age_s=0.6)
                if isinstance(stream_img, Image.Image):
                    disp = self.display_size()
                    if disp is not None and stream_img.size != disp:
                        stream_img = stream_img.resize(disp, Image.Resampling.BILINEAR)
                    return stream_img
            except Exception:
                pass
        try:
            img = self.raw.screenshot()
            if isinstance(img, Image.Image):
                return img
        except Exception:
            pass
        import tempfile

        tmp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
                tmp_path = tf.name
            self.screenshot(tmp_path)
            with Image.open(tmp_path) as opened:
                return opened.copy()
        finally:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    def click_point(self, x: int, y: int) -> bool:
        """按屏幕像素坐标点击一次（优先走 scrcpy 毫秒级控制通道，失败无感回退 u2）。"""
        if self._screen_stream is not None and self._screen_stream.is_control_ready():
            try:
                if self._screen_stream.tap(int(x), int(y), screen_size=self.display_size()):
                    return True
            except Exception:
                pass
        try:
            self.raw.click(int(x), int(y))
            return True
        except Exception:
            return False

    def dump_ui_boxes(self, *, exclude_system_ui: bool = True) -> tuple[str, tuple[int, int], list]:
        """读取当前页 XML 节点坐标框，并过滤系统状态栏与通知栏干扰。"""
        import re
        from core.ocr import OcrBox

        pkg = ""
        try:
            pkg = str(self.raw.info.get("currentPackageName") or "").strip()
        except Exception:
            pass

        screen_w, screen_h = 0, 0
        try:
            size = self.raw.window_size()
            if isinstance(size, (tuple, list)) and len(size) >= 2:
                screen_w, screen_h = int(size[0]), int(size[1])
        except Exception:
            pass

        try:
            hierarchy = self.raw.dump_hierarchy(compressed=True)
        except TypeError:
            hierarchy = self.raw.dump_hierarchy()
        except Exception as exc:
            raise DeviceError(f"读取当前页控件树失败（{exc}）；设备可能已断开") from exc

        try:
            root = ET.fromstring(hierarchy)
        except ET.ParseError as exc:
            raise DeviceError(f"当前页控件树不是合法 XML：{exc}") from exc

        bounds_re = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")
        raw_items: list[tuple[str, OcrBox]] = []
        max_x, max_y = screen_w, screen_h

        for elem in root.iter():
            node_pkg = (elem.get("package") or "").strip()
            if exclude_system_ui and node_pkg == "com.android.systemui":
                continue
            m = bounds_re.match((elem.get("bounds") or "").strip())
            if not m:
                continue
            x1, y1, x2, y2 = (int(v) for v in m.groups())
            max_x = max(max_x, x2)
            max_y = max(max_y, y2)
            for attr in ("text", "content-desc"):
                val = (elem.get(attr) or "").strip()
                if val:
                    raw_items.append(
                        (
                            node_pkg,
                            OcrBox(text=val, x1=x1, y1=y1, x2=x2, y2=y2, confidence=1.0, source="xml"),
                        )
                    )

        if screen_h <= 0:
            screen_w, screen_h = max_x, max_y

        has_pkg_nodes = bool(pkg) and any(npkg == pkg for npkg, _ in raw_items)
        filtered: list[OcrBox] = []
        status_y = int(screen_h * 0.045) if screen_h > 0 else 0
        for npkg, box in raw_items:
            if exclude_system_ui and status_y > 0 and box.y2 <= status_y:
                continue
            if exclude_system_ui and has_pkg_nodes and npkg and npkg != pkg:
                continue
            filtered.append(box)
        return pkg, (screen_w, screen_h), filtered
