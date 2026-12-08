"""scrcpy 实时 H.264 帧流：把单次截屏耗时从 300–500ms 压到 < 5ms。

工作原理：
1. 将内置 `assets/scrcpy-server` 推送到手机 `/data/local/tmp/scrcpy-server.jar`。
2. 通过 `adb forward` 建立本地 TCP 隧道，以 `raw_stream=true control=false audio=false` 启动无窗口视频流。
3. 后台线程用 PyAV (`av`) 持续解码 H.264 帧，只保留最新一帧在内存中供像素检测与 OCR 秒取。
4. 任意环节不可用时静默返回 False，上层 `Device.screenshot_image()` 自动回退 `u2.screenshot()`。
"""

from __future__ import annotations

import logging
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from core.paths import resource_root

SCRCPY_SERVER_VERSION = "5.0.1"
REMOTE_SERVER_PATH = "/data/local/tmp/scrcpy-server.jar"


def find_scrcpy_server() -> Path | None:
    """查找随包内置或本机已安装的 scrcpy-server 文件。"""
    bundled = resource_root() / "assets" / "scrcpy-server"
    if bundled.is_file():
        return bundled
    scrcpy_exe = shutil.which("scrcpy")
    if scrcpy_exe:
        candidate = Path(scrcpy_exe).resolve().parent / "scrcpy-server"
        if candidate.is_file():
            return candidate
    return None


def _adb_exe() -> str:
    from core.device import resolve_adb_exe

    return resolve_adb_exe()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class ScrcpyScreenStream:
    """后台维持一台安卓设备的 scrcpy 实时画面缓冲。"""

    def __init__(
        self,
        serial: str,
        logger: logging.Logger | None = None,
        *,
        max_size: int = 0,
        max_fps: int = 30,
        bit_rate: int = 4_000_000,
    ) -> None:
        self.serial = serial
        self.logger = logger
        self.max_size = max_size
        self.max_fps = max_fps
        self.bit_rate = bit_rate

        self._lock = threading.Lock()
        self._latest_rgb: Any = None
        self._latest_at: float = 0.0
        self._stop_event = threading.Event()
        self._connected_event = threading.Event()
        self._ready_event = threading.Event()
        self._proc: subprocess.Popen[bytes] | None = None
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._port: int | None = None
        self._alive = False

    def is_alive(self) -> bool:
        return self._alive and not self._stop_event.is_set()

    def start(self, wait_first_frame_s: float = 2.0) -> bool:
        """启动帧流并在最多 wait_first_frame_s 内等待首帧就绪。"""
        if self._alive:
            return True
        server_path = find_scrcpy_server()
        if server_path is None:
            return False
        try:
            import av  # noqa: F401
        except Exception:
            return False

        adb = _adb_exe()
        prefix = [adb, "-s", self.serial] if self.serial else [adb]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            # 清理可能残留的旧 scrcpy.Server，避免 localabstract:scrcpy 冲突
            subprocess.run(
                [*prefix, "shell", "pkill -f scrcpy.Server"],
                capture_output=True,
                timeout=3,
                creationflags=flags,
            )
            push = subprocess.run(
                [*prefix, "push", str(server_path), REMOTE_SERVER_PATH],
                capture_output=True,
                timeout=8,
                creationflags=flags,
            )
            if push.returncode != 0:
                return False

            port = _free_port()
            fwd = subprocess.run(
                [*prefix, "forward", f"tcp:{port}", "localabstract:scrcpy"],
                capture_output=True,
                timeout=5,
                creationflags=flags,
            )
            if fwd.returncode != 0:
                return False
            self._port = port

            server_cmd = (
                f"CLASSPATH={REMOTE_SERVER_PATH} app_process / com.genymobile.scrcpy.Server "
                f"{SCRCPY_SERVER_VERSION} "
                f"tunnel_forward=true audio=false control=false raw_stream=true "
                f"video_codec=h264 max_size={self.max_size} max_fps={self.max_fps} "
                f"video_bit_rate={self.bit_rate} cleanup=false log_level=warn"
            )
            self._proc = subprocess.Popen(
                [*prefix, "shell", server_cmd],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                creationflags=flags,
            )
        except Exception as exc:
            if self.logger is not None:
                self.logger.warning("scrcpy 帧流启动异常：%s", exc)
            self.stop()
            return False

        self._stop_event.clear()
        self._connected_event.clear()
        self._ready_event.clear()
        self._thread = threading.Thread(
            target=self._decode_loop,
            args=(self._port,),
            name=f"scrcpy-stream-{self.serial or 'default'}",
            daemon=True,
        )
        self._thread.start()
        # 只要 TCP 通道连上且服务端未退出即视为就绪；静止画面下首帧会在 UI 一动时立即到达
        connected = self._connected_event.wait(timeout=max(0.4, wait_first_frame_s))
        if not connected and not self._alive:
            detail = ""
            if self._proc is not None and self._proc.poll() is not None and self._proc.stdout is not None:
                try:
                    detail = self._proc.stdout.read().decode("utf-8", "ignore").strip()[:240]
                except Exception:
                    detail = ""
            if self.logger is not None:
                self.logger.warning("scrcpy 帧流未就绪：%s", detail or "连接超时")
            self.stop()
            return False
        return True

    def _connect_socket(self, port: int, timeout_s: float = 2.5) -> socket.socket | None:
        deadline = time.monotonic() + timeout_s
        while not self._stop_event.is_set() and time.monotonic() < deadline:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(1.0)
            try:
                sock.connect(("127.0.0.1", port))
                return sock
            except OSError:
                sock.close()
                time.sleep(0.05)
        return None

    def _decode_loop(self, port: int) -> None:
        import av

        sock = self._connect_socket(port)
        if sock is None:
            return
        self._sock = sock
        self._alive = True
        self._connected_event.set()
        try:
            codec = av.CodecContext.create("h264", "r")
            while not self._stop_event.is_set():
                try:
                    chunk = sock.recv(65536)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not chunk:
                    break
                for packet in codec.parse(chunk):
                    try:
                        frames = codec.decode(packet)
                    except Exception:
                        continue
                    if not frames:
                        continue
                    rgb = frames[-1].to_ndarray(format="rgb24")
                    with self._lock:
                        self._latest_rgb = rgb
                        self._latest_at = time.monotonic()
                    self._ready_event.set()
        except Exception as exc:
            if self.logger is not None:
                self.logger.debug("scrcpy 帧流结束：%s", exc)
        finally:
            self._alive = False
            try:
                sock.close()
            except OSError:
                pass
            self._sock = None

    def latest_rgb(self, max_age_s: float | None = 0.6, *, allow_static: bool = True):
        """返回最新 RGB numpy 数组（无数据时返回 None）。

        当隧道存活且 allow_static=True 时，静止画面（无新 H.264 帧推送）仍可复用最后一帧。
        """
        with self._lock:
            if self._latest_rgb is None:
                return None
            if not (allow_static and self.is_alive()) and max_age_s is not None:
                if (time.monotonic() - self._latest_at) > max_age_s:
                    return None
            return self._latest_rgb.copy()

    def latest_image(self, max_age_s: float | None = 0.6, *, allow_static: bool = True):
        """返回最新 PIL.Image.Image（耗时 < 2ms；无有效帧返回 None）。"""
        rgb = self.latest_rgb(max_age_s=max_age_s, allow_static=allow_static)
        if rgb is None:
            return None
        from PIL import Image

        return Image.fromarray(rgb, mode="RGB")

    def stop(self) -> None:
        self._stop_event.set()
        self._alive = False
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._proc is not None:
            try:
                self._proc.terminate()
            except Exception:
                pass
            self._proc = None
        if self._port is not None:
            try:
                adb = _adb_exe()
                prefix = [adb, "-s", self.serial] if self.serial else [adb]
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                subprocess.run(
                    [*prefix, "forward", "--remove", f"tcp:{self._port}"],
                    capture_output=True,
                    timeout=2,
                    creationflags=flags,
                )
            except Exception:
                pass
            self._port = None


__all__ = ["ScrcpyScreenStream", "find_scrcpy_server"]
