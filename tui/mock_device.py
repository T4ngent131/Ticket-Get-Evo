"""模拟设备：没有真机时让 TUI 全流程跑通（仅用于演示/自测，不参与实抢）。

它会按真实页面的形状回答 Driver 的询问，并在控制台上走完
详情页 → 选票页 → 观演人 → 待付款页 的完整链路。
"""

from __future__ import annotations

import random
import threading
import time
from dataclasses import dataclass, field
from xml.sax.saxutils import escape

PACKAGE = "cn.damai"

QUANTITY_ID = "cn.damai:id/quantity_plus"
VIEWER_ID = "cn.damai:id/viewer_item"

DEFAULT_SESSIONS = ["2026-01-10 周六 19:30", "2026-01-11 周日 19:30"]
DEFAULT_PRICES = ["680", "580"]


@dataclass
class MockScenario:
    """可配置的模拟剧本。"""

    sessions: list[str] = field(default_factory=lambda: list(DEFAULT_SESSIONS))
    prices: list[str] = field(default_factory=lambda: list(DEFAULT_PRICES))
    available_sessions: set[str] | None = None
    available_prices: set[str] | None = None
    viewers: list[str] = field(default_factory=lambda: ["张三", "李四"])
    quantity: int = 2
    keyword: str = "示例歌手"
    sale_opens_after: float = 0.9      # 模拟开售：前 N 秒详情页显示"开售提醒"，之后出现"立即购票"
    seat_page: bool = False             # 选票后是否进入选座页
    slider_after_submit: bool = False   # 提交后是否弹滑块
    risk_rounds: int = 0                # 前 N 轮出现风控提示
    latencies_ms: tuple[int, int] = (25, 60)

    def __post_init__(self) -> None:
        if self.available_sessions is None:
            self.available_sessions = set(self.sessions)
        if self.available_prices is None:
            self.available_prices = set(self.prices)


class MockDevice:
    """实现 core.Device 需要的最小接口；不碰 uiautomator2。"""

    def __init__(self, scenario: MockScenario | None = None, serial: str = "MOCK-0001") -> None:
        self.scenario = scenario or MockScenario()
        self.serial = serial
        self.page = "detail"
        self.quantity = 1
        self.buy_attempts = 0
        self.clicked_viewers: set[str] = set()
        self.screenshots: list[str] = []
        self.history: list[str] = []
        self._lock = threading.Lock()
        self._buy_button_visible = True
        self._created = time.monotonic()

    # ---------------------------------------------------------- Device 接口
    def connect(self) -> None:
        self.history.append("connect")

    def is_connected(self) -> bool:
        return True

    def is_app_installed(self, package: str) -> bool:
        return package == PACKAGE

    def start_app(self, package: str) -> None:
        self.page = "detail"

    def keep_awake(self) -> bool:
        return True

    def current_texts(self) -> list[str]:
        return self.texts()

    def page_keyword_present(self, keyword: str) -> bool:
        return any(keyword in text for text in self.texts())

    def press_back(self) -> None:
        if self.page == "price":
            self.page = "session"

    def pull_to_refresh(self) -> bool:
        self.history.append("pull_to_refresh")
        return True

    def sleep(self, seconds: float) -> None:
        time.sleep(min(seconds, 0.05))

    def screenshot(self, path) -> None:
        from pathlib import Path

        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"")
        self.screenshots.append(str(target))

    @property
    def raw(self) -> "MockRaw":
        return MockRaw(self)

    # ---------------------------------------------------------- 页面内容
    def _latency(self) -> None:
        low, high = self.scenario.latencies_ms
        time.sleep(random.randint(low, high) / 1000.0)

    def texts(self) -> list[str]:
        scenario = self.scenario
        if self.page == "detail":
            texts = [scenario.keyword]
            if self._on_sale():
                texts.append("立即购票")
            else:
                texts.append("开售提醒")
            if self._risk_active():
                texts.append("下单人数过多")
            return texts
        if self.page == "session":
            return list(scenario.available_sessions or [])
        if self.page == "price":
            texts = ["确定", "选择观演人", "+"] + list(scenario.available_prices or [])
            return texts
        if self.page == "order":
            return ["提交订单", "选择观演人"] + list(scenario.viewers)
        if self.page == "payment":
            return ["立即支付", "支付剩余时间"]
        if self.page == "slider":
            return ["请拖动滑块完成验证"]
        if self.page == "seat":
            return ["请选择座位", "选座"]
        return []

    def markers(self) -> set[str]:
        markers: set[str] = set()
        if self.page == "detail":
            if not self._on_sale():
                markers.add("not_started_markers")
            if self._risk_active():
                markers.add("risk_markers")
        if self.page == "seat":
            markers.add("seat_page_markers")
        if self.page == "slider":
            markers.add("slider_markers")
        if self.page == "payment":
            markers.add("payment_page_markers")
        if self.page == "order":
            markers.add("viewer_section_markers")
        return markers

    def _on_sale(self) -> bool:
        """模拟开售：过了 sale_opens_after 秒才出现「立即购票」。"""
        return (time.monotonic() - self._created) >= self.scenario.sale_opens_after

    def _risk_active(self) -> bool:
        """风控模拟：开售后前 risk_rounds 次点击返回风控提示。"""
        if self.scenario.risk_rounds <= 0:
            return False
        return 0 < self.buy_attempts <= self.scenario.risk_rounds

    def click(self, text: str | None = None, resource_id: str | None = None) -> bool:
        with self._lock:
            self._latency()
            if resource_id == QUANTITY_ID:
                if self.page != "price":
                    return False
                self.quantity += 1
                self.history.append(f"quantity+->{self.quantity}")
                return True
            if not text:
                return False
            if self.page == "detail" and text == "立即购票":
                self.buy_attempts += 1
                if self._risk_active():
                    self.history.append(f"buy attempt {self.buy_attempts}: risk")
                    return True
                self.page = "session"
                self.history.append("buy->session")
                return True
            if self.page == "session" and text in (self.scenario.available_sessions or set()):
                self.page = "price"
                self.history.append(f"session {text}")
                return True
            if self.page == "price":
                if text in (self.scenario.available_prices or set()):
                    self.history.append(f"price {text}")
                    return True
                if text == "确定":
                    if self.scenario.seat_page:
                        self.page = "seat"
                        self.history.append("confirm->seat")
                    else:
                        self.page = "order"
                        self.history.append("confirm->order")
                    return True
            if self.page == "order":
                if text in self.scenario.viewers:
                    if text in self.clicked_viewers:
                        self.clicked_viewers.discard(text)
                    else:
                        self.clicked_viewers.add(text)
                    self.history.append(f"viewer {text}")
                    return True
                if text == "提交订单":
                    if self.scenario.slider_after_submit:
                        self.page = "slider"
                        self.history.append("submit->slider")
                    else:
                        self.page = "payment"
                        self.history.append("submit->payment")
                    return True
                if text == "选择观演人":
                    return True
            if self.page == "seat" and text in ("请选择座位", "选座"):
                self.page = "order"
                return True
            return False

    def hierarchy(self) -> str:
        nodes = []
        for text in self.texts():
            nodes.append(
                f'<node text="{escape(text)}" resource-id="" class="android.widget.TextView" '
                f'clickable="false" bounds="[0,0][100,100]"/>'
            )
        if self.page == "price":
            nodes.append(
                f'<node text="+" resource-id="{QUANTITY_ID}" class="android.widget.ImageView" '
                f'clickable="true" bounds="[0,0][100,100]"/>'
            )
        if self.page == "order":
            for name in self.scenario.viewers:
                checked = "true" if name in self.clicked_viewers else "false"
                nodes.append(
                    f'<node text="{name}" resource-id="{VIEWER_ID}" class="android.widget.CheckBox" '
                    f'clickable="true" checked="{checked}" bounds="[0,0][100,100]"/>'
                )
        return "<hierarchy>" + "".join(nodes) + "</hierarchy>"


class MockRaw:
    """模拟 uiautomator2 Device 对象，供 Driver 使用。"""

    def __init__(self, device: MockDevice) -> None:
        self._device = device

    def __call__(self, **kwargs) -> "MockProxy":
        return MockProxy(self._device, kwargs)

    def dump_hierarchy(self) -> str:
        return self._device.hierarchy()

    def screenshot(self, path: str) -> None:
        self._device.screenshot(path)

    def press(self, key: str) -> None:
        self._device.press_back()

    def screen_on(self) -> None:
        return None

    def shell(self, command: str) -> str:
        return ""

    def app_list(self) -> list[str]:
        return [PACKAGE, "com.android.settings", "com.tencent.mm"]

    def app_start(self, package: str, wait: bool = True) -> None:
        self._device.start_app(package)

    @property
    def info(self) -> dict:
        return {"serial": self._device.serial, "displayWidth": 1080}


class MockProxy:
    """模拟 UiObject：exists / click。"""

    def __init__(self, device: MockDevice, kwargs: dict) -> None:
        self._device = device
        self._kwargs = kwargs

    def _match(self) -> bool:
        device = self._device
        if "text" in self._kwargs:
            return self._kwargs["text"] in device.texts()
        if "textMatches" in self._kwargs:
            pattern = str(self._kwargs["textMatches"]).strip("^$")
            return pattern in device.texts()
        if "resourceId" in self._kwargs:
            target = self._kwargs["resourceId"]
            if target == QUANTITY_ID:
                return device.page == "price"
            if target == VIEWER_ID:
                return device.page == "order"
            return False
        return False

    @property
    def exists(self) -> bool:
        return self._match()

    def click(self) -> bool:
        if not self._match():
            return False
        return self._device.click(self._kwargs.get("text"), self._kwargs.get("resourceId"))
