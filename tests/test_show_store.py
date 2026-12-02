"""内置场次存储单元测试：新建、校验拦截、编辑、删除、内置演示场次与表单转换。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core.errors import ConfigError
from core.show_store import (
    ShowStore,
    config_to_form_dict,
    form_to_config_dict,
    split_items,
)


def _valid_form() -> dict:
    return {
        "platform": "damai",
        "show_name": "周杰伦-深圳站",
        "keyword": "周杰伦",
        "sale_time": "2026-12-20 12:00:00",
        "sessions": "2026-12-28 周六 19:30，2026-12-29 周日 19:30",
        "prices": "680\n580",
        "quantity": 2,
        "viewers": "张三、李四",
        "fallback": True,
        "seat_mode": "no_seat",
    }


class ShowStoreTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = ShowStore(Path(self._tmp.name))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_split_items_handles_mixed_separators(self) -> None:
        self.assertEqual(split_items("680, 580，380、280\n180"), ["680", "580", "380", "280", "180"])

    def test_save_list_edit_delete_roundtrip(self) -> None:
        self.assertEqual(self.store.list_shows(), [])

        entry = self.store.save_show(form_to_config_dict(_valid_form()))
        self.assertEqual(entry.display_name, "周杰伦-深圳站")
        self.assertIsNotNone(entry.cfg)

        listed = self.store.list_shows()
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0].display_name, "周杰伦-深圳站")

        form_back = config_to_form_dict(entry.cfg)
        form_back["show_name"] = "周杰伦-深圳站（加场）"
        updated = self.store.save_show(form_to_config_dict(form_back), existing_path=entry.path)
        self.assertEqual(updated.display_name, "周杰伦-深圳站（加场）")
        self.assertEqual(len(self.store.list_shows()), 1)

        self.store.delete_show(updated.path)
        self.assertEqual(self.store.list_shows(), [])

    def test_invalid_form_raises_without_creating_file(self) -> None:
        bad = _valid_form()
        bad["quantity"] = 3  # 与 2 个观演人不符
        with self.assertRaises(ConfigError):
            self.store.save_show(form_to_config_dict(bad))
        self.assertEqual(self.store.list_shows(), [])

    def test_demo_entry_is_hidden_from_user_list(self) -> None:
        demo = self.store.ensure_demo_entry()
        self.assertTrue(demo.is_demo)
        self.assertIn("示例歌手巡演-广州站", demo.display_name)
        self.assertEqual(self.store.list_shows(), [])


if __name__ == "__main__":
    unittest.main()
