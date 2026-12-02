"""配置加载与校验的单元测试：合法配置通过，缺字段/人数不符/时间格式错/平台未注册等必须报错。"""

from __future__ import annotations

import logging
import tempfile
import unittest
from pathlib import Path

import yaml

from core.config_loader import RETRY_MIN_MS, effective_retry_ms, load_config
from core.errors import ConfigError

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "config" / "shows" / "example.yaml"


def _logger() -> logging.Logger:
    logger = logging.getLogger("test.config")
    if not logger.handlers:
        logger.addHandler(logging.NullHandler())
    logger.setLevel(logging.DEBUG)
    return logger


def _write_config(tmpdir: Path, data: dict) -> Path:
    path = tmpdir / "case.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return path


def _base_data() -> dict:
    return {
        "platform": "damai",
        "show": {
            "name": "示例歌手巡演-广州站",
            "keyword": "示例歌手",
            "sale_time": "2026-01-01 12:00:00",
        },
        "target": {
            "sessions": ["2026-01-10 周六 19:30"],
            "prices": ["680"],
            "quantity": 2,
            "fallback": False,
        },
        "viewers": ["张三", "李四"],
    }


class ConfigLoaderTest(unittest.TestCase):
    """覆盖 §15.1 与 §19.2 要求的配置校验点。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmpdir = Path(self._tmp.name)
        self.logger = _logger()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_example_config_is_valid(self) -> None:
        cfg = load_config(EXAMPLE, self.logger)
        self.assertEqual(cfg.platform, "damai")
        self.assertEqual(cfg.target.quantity, 2)
        self.assertEqual(len(cfg.viewers), 2)
        self.assertIsNotNone(cfg.show.sale_time.tzinfo)
        self.assertEqual(cfg.flow_profile, "standard")

    def test_missing_sessions_raises(self) -> None:
        data = _base_data()
        data["target"].pop("sessions")
        with self.assertRaises(ConfigError) as ctx:
            load_config(_write_config(self.tmpdir, data), self.logger)
        self.assertIn("target.sessions", str(ctx.exception))

    def test_empty_sessions_raises(self) -> None:
        data = _base_data()
        data["target"]["sessions"] = []
        with self.assertRaises(ConfigError):
            load_config(_write_config(self.tmpdir, data), self.logger)

    def test_quantity_mismatch_raises(self) -> None:
        data = _base_data()
        data["target"]["quantity"] = 3
        with self.assertRaises(ConfigError) as ctx:
            load_config(_write_config(self.tmpdir, data), self.logger)
        self.assertIn("不一致", str(ctx.exception))

    def test_bad_sale_time_raises(self) -> None:
        data = _base_data()
        data["show"]["sale_time"] = "2026/01/01 12:00"
        with self.assertRaises(ConfigError) as ctx:
            load_config(_write_config(self.tmpdir, data), self.logger)
        self.assertIn("sale_time", str(ctx.exception))

    def test_unregistered_platform_raises(self) -> None:
        data = _base_data()
        data["platform"] = "unknown_platform"
        with self.assertRaises(ConfigError) as ctx:
            load_config(_write_config(self.tmpdir, data), self.logger)
        self.assertIn("damai", str(ctx.exception))

    def test_retry_interval_clamped_to_300(self) -> None:
        data = _base_data()
        data["strategy"] = {"retry_interval_ms": 50}
        cfg = load_config(_write_config(self.tmpdir, data), self.logger)
        self.assertEqual(cfg.strategy.retry_interval_ms, RETRY_MIN_MS)
        self.assertEqual(effective_retry_ms(cfg), 300)

    def test_early_ms_clamped(self) -> None:
        data = _base_data()
        data["strategy"] = {"early_ms": 900}
        cfg = load_config(_write_config(self.tmpdir, data), self.logger)
        self.assertEqual(cfg.strategy.early_ms, 500)

    def test_seat_default_for_seat_first_profile(self) -> None:
        data = _base_data()
        data["platform"] = "maoyan"
        cfg = load_config(_write_config(self.tmpdir, data), self.logger)
        self.assertEqual(cfg.seat.mode, "manual")

    def test_missing_viewers_raises(self) -> None:
        data = _base_data()
        data.pop("viewers")
        with self.assertRaises(ConfigError):
            load_config(_write_config(self.tmpdir, data), self.logger)

    def test_device_package_is_ignored(self) -> None:
        data = _base_data()
        data["device"] = {"package": "cn.damai"}
        cfg = load_config(_write_config(self.tmpdir, data), self.logger)
        self.assertEqual(cfg.device.serial, "")


if __name__ == "__main__":
    unittest.main()
