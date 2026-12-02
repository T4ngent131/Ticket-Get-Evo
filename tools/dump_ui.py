"""导出当前页控件树到 logs/dump_时间戳.xml 与易读的 .txt，供回填 selectors 使用。

用法：
    python tools/dump_ui.py            # 用默认 USB 设备
    python tools/dump_ui.py --serial <序列号>
"""

from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.device import Device
from core.errors import DeviceError
from core.logger import setup_logger


def readable_lines(xml_text: str) -> list[str]:
    """把控件树拍平成「text=... resourceId=... class=... clickable=... bounds=...」行。"""
    root = ET.fromstring(xml_text)
    lines: list[str] = []
    for node in root.iter():
        text = (node.get("text") or "").strip()
        resource_id = (node.get("resource-id") or "").strip()
        clickable = (node.get("clickable") or "").strip()
        cls = (node.get("class") or "").strip()
        bounds = (node.get("bounds") or "").strip()
        if not text and not resource_id and clickable != "true":
            continue
        lines.append(
            f"text={text} resourceId={resource_id} class={cls} clickable={clickable} bounds={bounds}"
        )
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="导出当前页控件树，用于回填 selectors")
    parser.add_argument("--serial", default="", help="设备序列号，留空用默认设备")
    args = parser.parse_args(argv)

    logger = setup_logger("dump_ui")
    device = Device(args.serial)
    try:
        device.connect()
    except DeviceError as exc:
        logger.error("连接设备失败：%s", exc)
        print("提示：请确认 USB 连接、开发者选项与 USB 调试已开启，并运行 adb devices 检查设备是否可见。", file=sys.stderr)
        return 2

    try:
        xml_text = device.raw.dump_hierarchy()
    except Exception as exc:
        logger.error("导出控件树失败：%s", exc)
        print("提示：设备可能已断开，或当前页面无法访问。", file=sys.stderr)
        return 2

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_dir = Path(__file__).resolve().parents[1] / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    xml_path = log_dir / f"dump_{stamp}.xml"
    txt_path = log_dir / f"dump_{stamp}.txt"
    xml_path.write_text(xml_text, encoding="utf-8")
    try:
        lines = readable_lines(xml_text)
    except ET.ParseError as exc:
        logger.warning("控件树不是合法 XML（%s），只保存原始 XML", exc)
        lines = []
    txt_path.write_text("\n".join(lines), encoding="utf-8")

    logger.info("已导出 XML：%s", xml_path)
    logger.info("已导出可读清单：%s（%d 行，只列有 text/resourceId 或 clickable 的节点）", txt_path, len(lines))
    print(f"下一步：在 {txt_path.name} 里找到目标控件，把 resourceId 回填 selectors/<平台>.yaml，并删掉 TODO 注释。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
