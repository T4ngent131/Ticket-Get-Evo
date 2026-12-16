"""校时与倒计时：NTP 校准一次/两次，按开票时间提前 early_ms 精确返回。"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Callable

from core.config_loader import ShowConfig, sale_timezone
from core.errors import DeviceError

NTP_SERVERS = ("ntp.aliyun.com", "ntp.tencent.com", "cn.pool.ntp.org")
NTP_SERVER = NTP_SERVERS[0]
NTP_TIMEOUT = 2.0
NTP_CACHE_TTL_S = 120.0
COUNTDOWN_LOG_S = 10.0
DEVICE_CHECK_S = 30.0
SPIN_WAIT_S = 0.030

_LAST_NTP_CACHE: tuple[float, float] | None = None


def get_cached_ntp_offset(*, max_age_s: float = NTP_CACHE_TTL_S) -> float | None:
    """返回最近一次 NTP 校时缓存的偏差（秒），过期或未校时返回 None。"""
    if _LAST_NTP_CACHE is None:
        return None
    ts, offset = _LAST_NTP_CACHE
    if (time.monotonic() - ts) > max_age_s:
        return None
    return offset


class Scheduler:
    """负责等待开票时刻。

    sleep_fn / now_fn 可注入，单元测试里用假时钟，不真睡。
    """

    def __init__(
        self,
        cfg: ShowConfig,
        logger: logging.Logger,
        *,
        sleep_fn: Callable[[float], None] = time.sleep,
        now_fn: Callable[[], float] = time.time,
        sync_ntp: bool = True,
        ntp_server: str = NTP_SERVER,
        ntp_timeout: float = NTP_TIMEOUT,
        ntp_servers: tuple[str, ...] | list[str] | None = None,
        ntp_samples: int = 3,
        monotonic_fn: Callable[[], float] | None = None,
    ) -> None:
        self.cfg = cfg
        self.logger = logger
        self._sleep = sleep_fn
        self._now_fn = now_fn
        self._offset = 0.0
        self._synced = False
        self._sync_enabled = sync_ntp
        self._ntp_server = ntp_server
        self._ntp_timeout = ntp_timeout
        servers = [ntp_server, *(ntp_servers if ntp_servers is not None else NTP_SERVERS)]
        self._ntp_servers = tuple(dict.fromkeys(s for s in servers if s))
        self._ntp_samples = max(1, int(ntp_samples))
        self._use_monotonic = (now_fn is time.time and monotonic_fn is None) or (monotonic_fn is not None)
        self._mono_fn = monotonic_fn if monotonic_fn is not None else time.perf_counter
        self._anchor_wall = self._now_fn()
        self._anchor_mono = self._mono_fn() if self._use_monotonic else 0.0

    # ------------------------------------------------------------ 校时
    def sync_ntp(self, *, force: bool = False) -> float | None:
        """向 NTP 服务器查询偏差并记录，失败返回 None（用本地时间并 WARN）。"""
        global _LAST_NTP_CACHE
        if not self._sync_enabled:
            return None
        if not force and self._now_fn is time.time:
            cached = get_cached_ntp_offset()
            if cached is not None:
                self._offset = cached
                self._synced = True
                if self._use_monotonic:
                    self._anchor_wall = self._now_fn()
                    self._anchor_mono = self._mono_fn()
                self.logger.info("复用近期 NTP 校时偏差 %.3f 秒", self._offset)
                return self._offset
        try:
            import ntplib
        except Exception as exc:
            self.logger.warning("无法导入 ntplib（%s）；改用本地时间", exc)
            return None

        client = ntplib.NTPClient()
        last_exc: Exception | None = None
        for server in self._ntp_servers:
            best_offset: float | None = None
            best_delay = float("inf")
            for _ in range(self._ntp_samples):
                try:
                    response = client.request(server, version=3, timeout=self._ntp_timeout)
                    delay = float(getattr(response, "delay", 0.0) or 0.0)
                    if delay < best_delay:
                        best_delay = delay
                        best_offset = float(response.offset)
                except Exception as exc:
                    last_exc = exc
            if best_offset is not None:
                self._offset = best_offset
                self._synced = True
                if self._now_fn is time.time:
                    _LAST_NTP_CACHE = (time.monotonic(), best_offset)
                if self._use_monotonic:
                    self._anchor_wall = self._now_fn()
                    self._anchor_mono = self._mono_fn()
                self.logger.info(
                    "NTP 校时完成（%s，RTT %.1f ms），本机偏差 %.3f 秒",
                    server,
                    best_delay * 1000.0,
                    self._offset,
                )
                return self._offset

        self.logger.warning(
            "NTP 校时失败（%s）：%s；改用本地时间，请自行确认手机/电脑时间准确",
            ", ".join(self._ntp_servers),
            last_exc,
        )
        return None

    def _current_ts(self) -> float:
        if self._use_monotonic:
            return self._anchor_wall + (self._mono_fn() - self._anchor_mono) + self._offset
        return self._now_fn() + self._offset

    def now_synced(self) -> datetime:
        """返回校准后的当前时间（带 Asia/Shanghai 时区）。"""
        return datetime.fromtimestamp(self._current_ts(), tz=sale_timezone())

    # ------------------------------------------------------------ 等待
    def wait_until_sale(
        self,
        on_preheat: Callable[[], None] | None = None,
        connect_check: Callable[[], bool] | None = None,
        stop_check: Callable[[], bool] | None = None,
    ) -> None:
        """阻塞到「开票时间 - early_ms」。

        参数:
            on_preheat: 进入预热窗口时回调一次（Flow 在里面确认停在详情页）。
            connect_check: 每 30 秒调用一次；返回 False 视为设备断连，抛 DeviceError。
        异常:
            DeviceError: 等待期间检测到设备断连。
        """
        sale_ts = self.cfg.show.sale_time.timestamp()
        target_ts = sale_ts - self.cfg.strategy.early_ms / 1000.0
        preheat_ts = sale_ts - self.cfg.strategy.preheat_seconds

        now = self.now_synced().timestamp()
        if now >= sale_ts:
            self.logger.info(
                "开票时间 %s 已过，跳过倒计时直接开始（补跑/捡漏场景）",
                self.cfg.show.sale_time.strftime("%Y-%m-%d %H:%M:%S"),
            )
            return

        self.logger.info(
            "距开票还有 %.1f 秒（开票 %s，提前 %d ms 触发）",
            sale_ts - now,
            self.cfg.show.sale_time.strftime("%Y-%m-%d %H:%M:%S"),
            self.cfg.strategy.early_ms,
        )

        preheated = False
        resynced = False
        last_device_check = now
        last_countdown = 0.0
        while True:
            now = self.now_synced().timestamp()
            if now >= target_ts:
                self.logger.info("已到触发时刻（开票前 %d ms），立即进入抢票", self.cfg.strategy.early_ms)
                return

            if not preheated and now >= preheat_ts:
                if on_preheat is not None:
                    self.logger.info("进入预热窗口（开票前 %d 秒），执行预热检查", self.cfg.strategy.preheat_seconds)
                    on_preheat()
                preheated = True

            if not resynced and sale_ts - now <= 60.0:
                self.sync_ntp(force=True)
                resynced = True

            if connect_check is not None and now - last_device_check >= DEVICE_CHECK_S:
                last_device_check = now
                try:
                    ok = connect_check()
                except Exception:
                    ok = False
                if not ok:
                    raise DeviceError("等待开票期间设备断连，请重新连接 USB 后重跑")

            if not preheated:
                remaining = preheat_ts - now
                if remaining >= 1.0:
                    step = min(COUNTDOWN_LOG_S, remaining)
                    if now - last_countdown >= COUNTDOWN_LOG_S - 0.001:
                        self.logger.info("距开票还有 %.0f 秒，保持待命", sale_ts - now)
                        last_countdown = now
                    self._sleep(step)
                else:
                    self._sleep(0.05)
            else:
                remaining = target_ts - now
                if self._use_monotonic and remaining <= SPIN_WAIT_S:
                    while self._current_ts() < target_ts:
                        if stop_check is not None and stop_check():
                            self._sleep(0.0)
                            break
                    self.logger.info("已到触发时刻（开票前 %d ms），立即进入抢票", self.cfg.strategy.early_ms)
                    return
                if self._use_monotonic and remaining > SPIN_WAIT_S:
                    self._sleep(min(0.05, remaining - SPIN_WAIT_S))
                else:
                    self._sleep(min(0.05, max(0.001, remaining)))
