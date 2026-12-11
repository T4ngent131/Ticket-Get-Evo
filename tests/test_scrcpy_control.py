"""scrcpy 控制通道二进制协议、scid 隔离、回环握手与 Device 回退单测。"""

from __future__ import annotations

import socket
import struct
import threading
import unittest
from unittest.mock import MagicMock, patch

from core.device import Device
from core.screen_stream import (
    ACTION_DOWN,
    ACTION_MOVE,
    ACTION_UP,
    KEYCODE_BACK,
    POINTER_ID_GENERIC_FINGER,
    TYPE_INJECT_KEYCODE,
    TYPE_INJECT_TOUCH_EVENT,
    ScrcpyScreenStream,
    _frame_to_rgb,
    _recv_exact,
    pack_inject_keycode,
    pack_inject_touch,
)


class ScrcpyPacketTest(unittest.TestCase):
    def test_pack_inject_touch_32_bytes(self) -> None:
        down = pack_inject_touch(ACTION_DOWN, 540, 1200, 1080, 2340)
        up = pack_inject_touch(ACTION_UP, 540, 1200, 1080, 2340)
        self.assertEqual(len(down), 32)
        self.assertEqual(len(up), 32)
        fields_down = struct.unpack(">BBQiiHHHII", down)
        fields_up = struct.unpack(">BBQiiHHHII", up)
        self.assertEqual(
            fields_down,
            (TYPE_INJECT_TOUCH_EVENT, ACTION_DOWN, POINTER_ID_GENERIC_FINGER, 540, 1200, 1080, 2340, 0xFFFF, 0, 0),
        )
        self.assertEqual(
            fields_up,
            (TYPE_INJECT_TOUCH_EVENT, ACTION_UP, POINTER_ID_GENERIC_FINGER, 540, 1200, 1080, 2340, 0x0000, 0, 0),
        )

    def test_pack_inject_keycode_14_bytes(self) -> None:
        pkt = pack_inject_keycode(ACTION_DOWN, KEYCODE_BACK)
        self.assertEqual(len(pkt), 14)
        self.assertEqual(struct.unpack(">BBIII", pkt), (TYPE_INJECT_KEYCODE, ACTION_DOWN, KEYCODE_BACK, 0, 0))


class ScrcpyScidAndStartTest(unittest.TestCase):
    def test_unique_scid_and_no_pkill_on_start(self) -> None:
        s1 = ScrcpyScreenStream("dev1", scid=0x1234ABCD)
        s2 = ScrcpyScreenStream("dev1")
        self.assertEqual(s1._abstract_socket, "localabstract:scrcpy_1234abcd")
        self.assertNotEqual(s1._abstract_socket, s2._abstract_socket)

        cmds_run: list[list[str]] = []
        popen_cmds: list[list[str]] = []

        def _fake_run(cmd, **_kwargs):
            cmds_run.append(cmd)
            res = MagicMock()
            res.returncode = 0
            return res

        def _fake_popen(cmd, **_kwargs):
            popen_cmds.append(cmd)
            proc = MagicMock()
            proc.poll.return_value = None
            return proc

        with (
            patch("core.screen_stream.subprocess.run", side_effect=_fake_run),
            patch("core.screen_stream.subprocess.Popen", side_effect=_fake_popen),
            patch.object(ScrcpyScreenStream, "_decode_loop", lambda self, _p: self._connected_event.set()),
        ):
            ok = s1.start(wait_first_frame_s=0.5)
        self.assertTrue(ok)
        self.assertFalse(any("pkill" in " ".join(c) for c in cmds_run))
        self.assertTrue(any("localabstract:scrcpy_1234abcd" in " ".join(c) for c in cmds_run))
        server_cmd = " ".join(popen_cmds[0])
        for expected in (
            "scid=1234abcd",
            "control=true",
            "send_dummy_byte=true",
            "send_device_meta=false",
            "send_stream_meta=false",
            "send_frame_meta=true",
            "repeat-previous-frame-after:long=100000",
        ):
            self.assertIn(expected, server_cmd)
        self.assertNotIn("send_codec_meta", server_cmd)
        s1.stop()


class ScrcpyLoopbackProtocolTest(unittest.TestCase):
    def test_loopback_handshake_and_control_injection(self) -> None:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(4)
        port = srv.getsockname()[1]
        received = bytearray()
        done = threading.Event()

        def _server_worker() -> None:
            v_conn, _ = srv.accept()
            v_conn.sendall(b"\x00")  # dummy byte
            c_conn, _ = srv.accept()
            c_conn.settimeout(1.0)
            try:
                while len(received) < (32 * 2 + 32 * 6 + 14 * 2):
                    chunk = c_conn.recv(4096)
                    if not chunk:
                        break
                    received.extend(chunk)
            finally:
                c_conn.close()
                v_conn.close()
                done.set()

        t = threading.Thread(target=_server_worker, daemon=True)
        t.start()

        stream = ScrcpyScreenStream("serial-1", enable_control=True)
        v_sock = stream._connect_video_socket(port, timeout_s=1.5)
        self.assertIsNotNone(v_sock)
        c_sock = stream._connect_control_socket(port, timeout_s=1.5)
        self.assertIsNotNone(c_sock)
        stream._sock = v_sock
        stream._ctrl_sock = c_sock
        stream._alive = True

        try:
            self.assertTrue(stream.tap(540, 1200, screen_size=(1080, 2340), hold_s=0.0))
            self.assertTrue(stream.swipe(540, 1600, 540, 700, screen_size=(1080, 2340), steps=4, duration_s=0.0))
            self.assertTrue(stream.press_back())
            self.assertTrue(done.wait(timeout=2.0))
        finally:
            stream.stop()
            srv.close()

        # Verify tap (DOWN + UP = 64B)
        tap_down = struct.unpack(">BBQiiHHHII", received[0:32])
        tap_up = struct.unpack(">BBQiiHHHII", received[32:64])
        self.assertEqual(tap_down[1], ACTION_DOWN)
        self.assertEqual((tap_down[3], tap_down[4]), (540, 1200))
        self.assertEqual(tap_up[1], ACTION_UP)

        # Verify swipe (DOWN + 4*MOVE + UP = 6*32 = 192B)
        swipe_start = 64
        self.assertEqual(struct.unpack(">BBQiiHHHII", received[swipe_start : swipe_start + 32])[1], ACTION_DOWN)
        self.assertEqual(struct.unpack(">BBQiiHHHII", received[swipe_start + 32 : swipe_start + 64])[1], ACTION_MOVE)
        self.assertEqual(struct.unpack(">BBQiiHHHII", received[swipe_start + 160 : swipe_start + 192])[1], ACTION_UP)

        # Verify press_back (DOWN + UP = 28B)
        back_start = 64 + 192
        self.assertEqual(struct.unpack(">BBIII", received[back_start : back_start + 14]), (0, ACTION_DOWN, KEYCODE_BACK, 0, 0))
        self.assertEqual(struct.unpack(">BBIII", received[back_start + 14 : back_start + 28]), (0, ACTION_UP, KEYCODE_BACK, 0, 0))


class DeviceScrcpyControlFallbackTest(unittest.TestCase):
    def test_device_uses_scrcpy_control_when_ready_and_falls_back_on_failure(self) -> None:
        dev = Device("32c1a20d")
        dev._d = MagicMock()
        dev._display_size = (1080, 2340)

        stream = MagicMock()
        stream.is_control_ready.return_value = True
        stream.tap.return_value = True
        stream.press_back.return_value = True
        stream.swipe.return_value = True
        dev._screen_stream = stream

        self.assertTrue(dev.click_point(500, 1000))
        dev.press_back()
        self.assertTrue(dev.scroll_down())

        stream.tap.assert_called_once_with(500, 1000, screen_size=(1080, 2340))
        stream.press_back.assert_called_once()
        stream.swipe.assert_called_once()
        dev._d.click.assert_not_called()
        dev._d.press.assert_not_called()
        dev._d.swipe_ext.assert_not_called()

        # Simulate control failure -> transparent fallback to uiautomator2
        stream.tap.side_effect = OSError("broken pipe")
        stream.press_back.return_value = False
        stream.swipe.return_value = False

        self.assertTrue(dev.click_point(300, 400))
        dev.press_back()
        self.assertTrue(dev.scroll_down())
        dev._d.click.assert_called_once_with(300, 400)
        dev._d.press.assert_called_once_with("back")
        dev._d.swipe_ext.assert_called_once_with("up", scale=0.55)


class ScrcpyFrameHelpersTest(unittest.TestCase):
    def test_recv_exact_retries_timeout_and_handles_eof(self) -> None:
        stop = threading.Event()
        sock = MagicMock()
        sock.recv.side_effect = [socket.timeout(), b"ab", b"cd"]
        self.assertEqual(_recv_exact(sock, 4, stop), b"abcd")

        sock_eof = MagicMock()
        sock_eof.recv.side_effect = [b"ab", b""]
        self.assertIsNone(_recv_exact(sock_eof, 4, stop))

    def test_frame_to_rgb_uses_cv2_for_yuv420p(self) -> None:
        import numpy as np

        frame = MagicMock()
        frame.format.name = "yuv420p"
        # I420 layout for 4x4 image has height 4 * 3 // 2 = 6, width 4
        frame.to_ndarray.return_value = np.zeros((6, 4), dtype=np.uint8)
        rgb = _frame_to_rgb(frame)
        self.assertEqual(rgb.shape, (4, 4, 3))
        frame.to_ndarray.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
