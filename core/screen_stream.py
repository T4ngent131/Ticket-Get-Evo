"""scrcpy 实时 H.264 帧流：把单次截屏耗时从 300–500ms 压到 < 5ms。

工作原理：
1. 将内置 `assets/scrcpy-server` 推送到手机 `/data/local/tmp/scrcpy-server.jar`。
2. 通过 `adb forward` 建立本地 TCP 隧道，以 `raw_stream=true control=false audio=false` 启动无窗口视频流。
3. 后台线程用 PyAV (`av`) 持续解码 H.264 帧，只保留最新一帧在内存中供像素检测与 OCR 秒取。
4. 任意环节不可用时静默返回 False，上层 `Device.screenshot_image()` 自动回退 `u2.screenshot()`。
"""

from __future__ import annotations

import logging
import random
import shutil
import socket
import struct
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from core.paths import resource_root

SCRCPY_SERVER_VERSION = "5.0.1"
REMOTE_SERVER_PATH = "/data/local/tmp/scrcpy-server.jar"

TYPE_INJECT_KEYCODE = 0
TYPE_INJECT_TOUCH_EVENT = 2
ACTION_DOWN = 0
ACTION_UP = 1
ACTION_MOVE = 2
POINTER_ID_GENERIC_FINGER = 0xFFFFFFFFFFFFFFFE
KEYCODE_BACK = 4
PACKET_FLAG_CONFIG_MASK = (1 << 62) | (1 << 63)


def _recv_exact(sock: socket.socket, size: int, stop_event: threading.Event) -> bytes | None:
    """从阻塞/带超时的 TCP Socket 精确读取 size 字节；遇超时重试，遇 EOF/错误返回 None。"""
    buf = bytearray()
    while len(buf) < size and not stop_event.is_set():
        try:
            chunk = sock.recv(size - len(buf))
        except socket.timeout:
            continue
        except OSError:
            return None
        if not chunk:
            return None
        buf.extend(chunk)
    return bytes(buf) if len(buf) == size else None


def _frame_to_rgb(frame: Any):
    """把 PyAV VideoFrame 转成 RGB24 ndarray（yuv420p 走纯 NumPy 转换避开 Windows sws_scale 死锁）。"""
    fmt = getattr(getattr(frame, "format", None), "name", "")
    if fmt in ("yuv420p", "yuvj420p"):
        import numpy as np

        plane = frame.to_ndarray()
        total_h, w = plane.shape[:2]
        h = (total_h * 2) // 3
        y = plane[:h, :w].astype(np.float32)
        uv_h = h // 2
        uv_w = w // 2
        uv_bytes = uv_h * uv_w
        uv_flat = plane[h:, :w].reshape(-1)
        u = uv_flat[:uv_bytes].reshape(uv_h, uv_w).repeat(2, axis=0).repeat(2, axis=1).astype(np.float32)
        v = uv_flat[uv_bytes : 2 * uv_bytes].reshape(uv_h, uv_w).repeat(2, axis=0).repeat(2, axis=1).astype(np.float32)
        if fmt == "yuv420p":
            c = y - 16.0
            d = u - 128.0
            e = v - 128.0
            r = 1.164383 * c + 1.596027 * e
            g = 1.164383 * c - 0.391762 * d - 0.812968 * e
            b = 1.164383 * c + 2.017232 * d
        else:
            d = u - 128.0
            e = v - 128.0
            r = y + 1.402 * e
            g = y - 0.344136 * d - 0.714136 * e
            b = y + 1.772 * d
        rgb = np.stack((r, g, b), axis=-1)
        return np.clip(rgb, 0, 255).astype(np.uint8)
    return frame.to_ndarray(format="rgb24")


def pack_inject_touch(
    action: int,
    x: int,
    y: int,
    screen_w: int,
    screen_h: int,
    *,
    pointer_id: int = POINTER_ID_GENERIC_FINGER,
    pressure: int | None = None,
) -> bytes:
    """构造 scrcpy 32 字节大端 INJECT_TOUCH_EVENT 控制报文。"""
    p_val = (0x0000 if action == ACTION_UP else 0xFFFF) if pressure is None else (int(pressure) & 0xFFFF)
    return struct.pack(
        ">BBQiiHHHII",
        TYPE_INJECT_TOUCH_EVENT,
        int(action) & 0xFF,
        int(pointer_id) & 0xFFFFFFFFFFFFFFFF,
        int(x),
        int(y),
        max(1, int(screen_w)),
        max(1, int(screen_h)),
        p_val,
        0,
        0,
    )


def pack_inject_keycode(
    action: int,
    keycode: int,
    *,
    repeat: int = 0,
    metastate: int = 0,
) -> bytes:
    """构造 scrcpy 14 字节大端 INJECT_KEYCODE 控制报文。"""
    return struct.pack(
        ">BBIII",
        TYPE_INJECT_KEYCODE,
        int(action) & 0xFF,
        int(keycode),
        int(repeat),
        int(metastate),
    )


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
        enable_control: bool = True,
        scid: int | None = None,
        repeat_frame_us: int = 100_000,
    ) -> None:
        self.serial = serial
        self.logger = logger
        self.max_size = max_size
        self.max_fps = max_fps
        self.bit_rate = bit_rate
        self.enable_control = bool(enable_control)
        self.repeat_frame_us = int(repeat_frame_us)
        self._scid = int(scid) if scid is not None else random.randint(0x01000000, 0x7FFFFFFF)
        self._scid_hex = f"{self._scid:08x}"
        self._abstract_socket = f"localabstract:scrcpy_{self._scid_hex}"

        self._lock = threading.Lock()
        self._ctrl_lock = threading.Lock()
        self._latest_rgb: Any = None
        self._latest_at: float = 0.0
        self._screen_size: tuple[int, int] | None = None
        self._stop_event = threading.Event()
        self._connected_event = threading.Event()
        self._ready_event = threading.Event()
        self._proc: subprocess.Popen[bytes] | None = None
        self._sock: socket.socket | None = None
        self._ctrl_sock: socket.socket | None = None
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
            import numpy  # noqa: F401
        except Exception:
            pass
        try:
            import av  # noqa: F401
        except Exception:
            return False

        adb = _adb_exe()
        prefix = [adb, "-s", self.serial] if self.serial else [adb]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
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
                [*prefix, "forward", f"tcp:{port}", self._abstract_socket],
                capture_output=True,
                timeout=5,
                creationflags=flags,
            )
            if fwd.returncode != 0:
                return False
            self._port = port

            ctrl_flag = "true" if self.enable_control else "false"
            codec_opts = (
                f" video_codec_options=repeat-previous-frame-after:long={self.repeat_frame_us}"
                if self.repeat_frame_us > 0
                else ""
            )
            server_cmd = (
                f"CLASSPATH={REMOTE_SERVER_PATH} app_process / com.genymobile.scrcpy.Server "
                f"{SCRCPY_SERVER_VERSION} "
                f"scid={self._scid_hex} tunnel_forward=true video=true audio=false control={ctrl_flag} "
                f"raw_stream=false send_dummy_byte=true send_device_meta=false "
                f"send_stream_meta=false send_frame_meta=true "
                f"video_codec=h264 max_size={self.max_size} max_fps={self.max_fps} "
                f"video_bit_rate={self.bit_rate}{codec_opts} cleanup=false log_level=warn"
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
        self._ready_event.wait(timeout=min(0.6, max(0.2, wait_first_frame_s)))
        return True

    def _connect_video_socket(self, port: int, timeout_s: float = 2.5) -> socket.socket | None:
        deadline = time.monotonic() + timeout_s
        while not self._stop_event.is_set() and time.monotonic() < deadline:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(1.0)
            try:
                sock.connect(("127.0.0.1", port))
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                dummy = sock.recv(1)
                if len(dummy) == 1:
                    return sock
                sock.close()
            except OSError:
                sock.close()
            time.sleep(0.05)
        return None

    def _connect_control_socket(self, port: int, timeout_s: float = 1.0) -> socket.socket | None:
        deadline = time.monotonic() + timeout_s
        while not self._stop_event.is_set() and time.monotonic() < deadline:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(1.0)
            try:
                sock.connect(("127.0.0.1", port))
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                return sock
            except OSError:
                sock.close()
                time.sleep(0.03)
        return None

    def _decode_loop(self, port: int) -> None:
        import av

        sock = self._connect_video_socket(port)
        if sock is None:
            return
        self._sock = sock
        if self.enable_control:
            ctrl = self._connect_control_socket(port)
            if ctrl is not None:
                with self._ctrl_lock:
                    self._ctrl_sock = ctrl
            elif self.logger is not None:
                self.logger.debug("scrcpy 控制通道未连上，保持纯视频帧流模式")
        self._alive = True
        self._connected_event.set()
        try:
            codec = av.CodecContext.create("h264", "r")
            codec.thread_count = 1
            cfg_buf = b""
            while not self._stop_event.is_set():
                hdr = _recv_exact(sock, 12, self._stop_event)
                if not hdr:
                    break
                pts_flags, pkt_size = struct.unpack(">QI", hdr)
                if pkt_size <= 0 or pkt_size > 16 * 1024 * 1024:
                    break
                payload = _recv_exact(sock, pkt_size, self._stop_event)
                if not payload:
                    break
                if pts_flags & PACKET_FLAG_CONFIG_MASK:
                    cfg_buf = payload
                    continue
                pkt_bytes = (cfg_buf + payload) if cfg_buf else payload
                cfg_buf = b""
                try:
                    frames = codec.decode(av.Packet(pkt_bytes))
                except Exception:
                    continue
                if not frames:
                    continue
                rgb = _frame_to_rgb(frames[-1])
                with self._lock:
                    self._latest_rgb = rgb
                    self._latest_at = time.monotonic()
                    if self.max_size == 0:
                        self._screen_size = (int(rgb.shape[1]), int(rgb.shape[0]))
                self._ready_event.set()
        except Exception as exc:
            if self.logger is not None:
                self.logger.debug("scrcpy 帧流结束：%s", exc)
        finally:
            self._alive = False
            with self._ctrl_lock:
                if self._ctrl_sock is not None:
                    try:
                        self._ctrl_sock.close()
                    except OSError:
                        pass
                    self._ctrl_sock = None
            try:
                sock.close()
            except OSError:
                pass
            self._sock = None

    def is_control_ready(self) -> bool:
        with self._ctrl_lock:
            return self._alive and not self._stop_event.is_set() and self._ctrl_sock is not None

    def _send_control(self, payload: bytes) -> bool:
        with self._ctrl_lock:
            sock = self._ctrl_sock
            if sock is None:
                return False
            try:
                sock.sendall(payload)
                return True
            except OSError:
                try:
                    sock.close()
                except OSError:
                    pass
                self._ctrl_sock = None
                return False

    def _resolve_screen_size(self, screen_size: tuple[int, int] | None) -> tuple[int, int] | None:
        if screen_size and screen_size[0] > 0 and screen_size[1] > 0:
            return int(screen_size[0]), int(screen_size[1])
        with self._lock:
            return self._screen_size

    def tap(
        self,
        x: int,
        y: int,
        *,
        screen_size: tuple[int, int] | None = None,
        hold_s: float = 0.015,
    ) -> bool:
        """通过 scrcpy 控制通道注入一次毫秒级点击。"""
        size = self._resolve_screen_size(screen_size)
        if size is None:
            return False
        sw, sh = size
        if not self._send_control(pack_inject_touch(ACTION_DOWN, x, y, sw, sh)):
            return False
        if hold_s > 0:
            time.sleep(hold_s)
        return self._send_control(pack_inject_touch(ACTION_UP, x, y, sw, sh))

    def swipe(
        self,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        *,
        screen_size: tuple[int, int] | None = None,
        steps: int = 8,
        duration_s: float = 0.12,
    ) -> bool:
        """通过 scrcpy 控制通道注入一次平滑滑动。"""
        size = self._resolve_screen_size(screen_size)
        if size is None:
            return False
        sw, sh = size
        n_steps = max(1, int(steps))
        if not self._send_control(pack_inject_touch(ACTION_DOWN, x1, y1, sw, sh)):
            return False
        step_sleep = max(0.0, float(duration_s)) / n_steps
        for idx in range(1, n_steps + 1):
            if step_sleep > 0:
                time.sleep(step_sleep)
            nx = int(round(x1 + (x2 - x1) * idx / n_steps))
            ny = int(round(y1 + (y2 - y1) * idx / n_steps))
            if not self._send_control(pack_inject_touch(ACTION_MOVE, nx, ny, sw, sh)):
                return False
        return self._send_control(pack_inject_touch(ACTION_UP, x2, y2, sw, sh))

    def press_back(self) -> bool:
        """通过 scrcpy 控制通道注入系统返回键。"""
        if not self._send_control(pack_inject_keycode(ACTION_DOWN, KEYCODE_BACK)):
            return False
        return self._send_control(pack_inject_keycode(ACTION_UP, KEYCODE_BACK))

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
        with self._ctrl_lock:
            if self._ctrl_sock is not None:
                try:
                    self._ctrl_sock.close()
                except OSError:
                    pass
                self._ctrl_sock = None
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._proc is not None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=0.5)
            except Exception:
                try:
                    self._proc.kill()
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


__all__ = [
    "ACTION_DOWN",
    "ACTION_MOVE",
    "ACTION_UP",
    "KEYCODE_BACK",
    "ScrcpyScreenStream",
    "find_scrcpy_server",
    "pack_inject_keycode",
    "pack_inject_touch",
]
