"""运行历史解析测试：不打开窗口，只测日志文件的识别与摘要。

这些逻辑决定界面上「历史」列表显示什么，解析错会导致徽章颜色和结果标签误导用户。
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from core.history import (
    OUTCOME_LABEL,
    list_runs,
    parse_log,
    read_log_text,
    to_display_lines,
)


def write_log(directory: Path, name: str, body: str) -> Path:
    path = directory / name
    path.write_text(body, encoding="utf-8")
    return path


SAMPLE_SUCCESS = """[18:47:50] [INFO] [precheck] [PASS] 1. 设备已连接
[18:47:52] [INFO] [flow] --> BUYING
[18:47:52] [RESULT] [flow] SUCCESS 已进入待付款页，脚本停止
[18:47:52] [RESULT] [runner] SUCCESS 已到待付款页，请立即手动付款
"""

SAMPLE_RISK = """[19:02:10] [INFO] [flow] --> BUYING
[19:02:10] [WARNING] [flow] 风控标记命中「下单人数过多」，累计 3/3 次
[19:02:10] [RESULT] [flow] RISK_STOP 已触发风控保护停机
"""

SAMPLE_TAKEOVER = """[19:10:00] [RESULT] [takeover] TAKEOVER SLIDER — 脚本已暂停
[19:12:30] [INFO] [takeover] 人工接管确认完成（slider），继续
[19:13:00] [RESULT] [runner] TAKEOVER_DONE 人工接管结束（slider）
"""


class ParseLogTest(unittest.TestCase):
    """单个日志文件的解析。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_parses_show_name_and_time_from_filename(self) -> None:
        path = write_log(self.dir, "示例歌手巡演-广州站_20261201_184750.log", SAMPLE_SUCCESS)
        record = parse_log(path)
        self.assertIsNotNone(record)
        self.assertEqual(record.show, "示例歌手巡演-广州站")
        self.assertEqual(record.started_at, datetime(2026, 12, 1, 18, 47, 50))

    def test_detects_success_outcome(self) -> None:
        path = write_log(self.dir, "场次A_20261201_184750.log", SAMPLE_SUCCESS)
        record = parse_log(path)
        self.assertEqual(record.outcome, "SUCCESS")
        self.assertEqual(record.label, "成功")
        self.assertTrue(record.is_success)

    def test_detects_risk_stop(self) -> None:
        path = write_log(self.dir, "场次A_20261201_190210.log", SAMPLE_RISK)
        record = parse_log(path)
        self.assertEqual(record.outcome, "RISK_STOP")
        self.assertFalse(record.is_success)

    def test_takeover_done_wins_over_takeover(self) -> None:
        """同一次运行里 TAKEOVER 在前、TAKEOVER_DONE 在后，应以最后一条为准。"""
        path = write_log(self.dir, "场次A_20261201_191000.log", SAMPLE_TAKEOVER)
        record = parse_log(path)
        self.assertEqual(record.outcome, "TAKEOVER_DONE")
        self.assertTrue(record.is_success)

    def test_unknown_content_gets_empty_outcome(self) -> None:
        path = write_log(self.dir, "场次A_20261201_200000.log", "[20:00:00] [INFO] [flow] 什么都没有\n")
        record = parse_log(path)
        self.assertEqual(record.outcome, "")
        self.assertEqual(record.label, "未识别")

    def test_bad_filename_falls_back(self) -> None:
        """文件名不合规范时不能崩，用文件名当演出名、用修改时间当开始时间。"""
        path = write_log(self.dir, "随便写的.log", SAMPLE_SUCCESS)
        record = parse_log(path)
        self.assertIsNotNone(record)
        self.assertEqual(record.show, "随便写的")
        self.assertIsNotNone(record.started_at)

    def test_counts_lines(self) -> None:
        path = write_log(self.dir, "场次A_20261201_184750.log", SAMPLE_SUCCESS)
        record = parse_log(path)
        self.assertEqual(record.log_lines, 4)

    def test_large_log_fast_tail_parse(self) -> None:
        """超过 64KB 的大日志走快速尾部解析，行数与结果码必须准确。"""
        filler = "[18:00:00] [INFO] [flow] " + ("x" * 100) + "\n"
        count = 700  # > 70KB
        body = (filler * count) + "[18:47:52] [RESULT] [runner] SUCCESS 已到待付款页\n"
        path = write_log(self.dir, "大日志_20261201_184750.log", body)
        record = parse_log(path)
        self.assertIsNotNone(record)
        self.assertEqual(record.outcome, "SUCCESS")
        self.assertEqual(record.log_lines, count + 1)


class ListRunsTest(unittest.TestCase):
    """目录级：排序、过滤与容错。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "logs").mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_missing_dir_returns_empty(self) -> None:
        self.assertEqual(list_runs(self.root / "不存在的目录"), [])

    def test_sorted_newest_first(self) -> None:
        logs = self.root / "logs"
        write_log(logs, "场次A_20261201_100000.log", SAMPLE_SUCCESS)
        write_log(logs, "场次B_20261201_120000.log", SAMPLE_RISK)
        write_log(logs, "场次C_20261201_110000.log", SAMPLE_TAKEOVER)
        records = list_runs(self.root)
        self.assertEqual([r.show for r in records], ["场次B", "场次C", "场次A"])

    def test_ignores_non_log_files(self) -> None:
        logs = self.root / "logs"
        write_log(logs, "场次A_20261201_100000.log", SAMPLE_SUCCESS)
        write_log(logs, "截图.png", "not a log")
        records = list_runs(self.root)
        self.assertEqual(len(records), 1)

    def test_limit(self) -> None:
        logs = self.root / "logs"
        for index in range(8):
            write_log(logs, f"场次{index}_2026120{index % 9 + 1}_10000{index}.log", SAMPLE_SUCCESS)
        self.assertEqual(len(list_runs(self.root, limit=3)), 3)


class ReadLogTest(unittest.TestCase):
    """回放用的正文读取。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_reads_all_lines(self) -> None:
        path = write_log(self.dir, "a_20261201_100000.log", SAMPLE_SUCCESS)
        self.assertEqual(len(read_log_text(path)), 4)

    def test_truncates_long_log(self) -> None:
        body = "\n".join(f"[10:00:{i % 60:02d}] [INFO] [flow] line {i}" for i in range(100))
        path = write_log(self.dir, "a_20261201_100000.log", body)
        lines = read_log_text(path, max_lines=10)
        self.assertLessEqual(len(lines), 11)  # 10 行 + 1 行提示
        self.assertIn("日志过长", lines[0])

    def test_missing_file_is_reported_not_raised(self) -> None:
        lines = read_log_text(self.dir / "不存在.log")
        self.assertEqual(len(lines), 1)
        self.assertIn("无法读取", lines[0])

    def test_to_display_lines_tags_levels(self) -> None:
        source = [
            "[10:00:00] [ERROR] [flow] 出错了",
            "[10:00:01] [WARNING] [flow] 有风险",
            "[10:00:02] [RESULT] [flow] SUCCESS 成功",
            "[10:00:03] [INFO] [flow] 正常",
            "[10:00:04] [DEBUG] [flow] 调试",
        ]
        entries = to_display_lines(source)
        levels = [level for level, _ in entries]
        self.assertEqual(levels, ["ERROR", "WARNING", "RESULT", "INFO", "DEBUG"])
        # 回放要看原时间线，整行必须原样保留
        self.assertEqual([body for _, body in entries], source)


class OutcomeLabelTest(unittest.TestCase):
    """结果码必须有中文标签，否则界面会显示空。"""

    def test_all_known_codes_have_labels(self) -> None:
        for code in ("SUCCESS", "SOLD_OUT", "RISK_STOP", "TAKEOVER", "PRECHECK_FAIL", "STOPPED"):
            self.assertIn(code, OUTCOME_LABEL)
            self.assertTrue(OUTCOME_LABEL[code])


if __name__ == "__main__":
    unittest.main()
