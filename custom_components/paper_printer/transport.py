"""BLE 传输层：连接、MTU 分片、流控、握手、状态查询。"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from homeassistant.components.bluetooth import async_ble_device_from_address
from homeassistant.core import HomeAssistant

from .const import (
    CONNECT_TIMEOUT,
    DEFAULT_CHUNK_DELAY_MS,
    DEFAULT_EMPTY_MTU,
    FLOW_TIMEOUT,
    HANDSHAKE_TIMEOUT,
    NOTIFY_UUIDS,
    WRITE_UUIDS,
)
from .profiles import PrinterProfile
from .protocol import (
    CMD_DEV_INFO,
    CMD_DEV_STATE,
    Bitmap,
    FrameParser,
    PrinterState,
    build_job,
    dev_info_frame,
    dev_state_frame,
    feed_frame,
    frame_cmd,
    mode_frame,
    paper_frame,
    parse_flow_frame,
    parse_state_frame,
)

_LOGGER = logging.getLogger(__name__)


class PrinterError(Exception):
    """打印机异常基类。"""


class CannotConnect(PrinterError):
    """无法建立 BLE 连接。"""


class NotReady(PrinterError):
    """已连接但握手失败。"""


class FlowTimeout(PrinterError):
    """设备缓冲长时间为满。"""


class PrintTimeout(PrinterError):
    """打印超时。"""


class PrinterTransport:
    """一次只服务一个打印作业的 BLE 会话。"""

    def __init__(
        self,
        hass: HomeAssistant,
        address: str,
        name: str,
        profile: PrinterProfile,
        *,
        chunk_size: int | None = None,
        interval_ms: int | None = None,
    ) -> None:
        self.hass = hass
        self.address = address
        self.name = name
        self.profile = profile
        self._chunk_override = chunk_size
        self._interval_ms = interval_ms if interval_ms is not None else profile.interval_ms

        self._client: BleakClientWithServiceCache | None = None
        self._write_char: Any = None
        self._write_response = True
        self._parser = FrameParser()
        self._flow = asyncio.Event()
        self._flow.set()
        self._state = PrinterState()
        self._waiters: dict[int, asyncio.Future[bytes]] = {}
        self._chunk = 20
        self._last_used = 0.0
        self.device_name: str | None = None

    # ------------------------------------------------------------------
    # 连接
    # ------------------------------------------------------------------
    @property
    def connected(self) -> bool:
        return bool(self._client and self._client.is_connected)

    @property
    def state(self) -> PrinterState:
        return self._state

    async def async_connect(self) -> None:
        if self.connected:
            self._last_used = time.monotonic()
            return
        ble_device = async_ble_device_from_address(self.hass, self.address, connectable=True)
        for _ in range(10):
            if ble_device is not None:
                break
            await asyncio.sleep(1)
            ble_device = async_ble_device_from_address(self.hass, self.address, connectable=True)
        if ble_device is None:
            raise CannotConnect(f"找不到设备 {self.address}（请确认在蓝牙范围内且已开机）")
        try:
            client = await asyncio.wait_for(
                establish_connection(
                    BleakClientWithServiceCache,
                    ble_device,
                    self.name or self.address,
                    max_attempts=2,
                ),
                timeout=CONNECT_TIMEOUT,
            )
        except (BleakError, asyncio.TimeoutError, OSError) as err:
            raise CannotConnect(f"连接失败: {err}") from err

        self._client = client
        try:
            await self._async_setup(client)
        except Exception:
            await self.async_disconnect()
            raise

        await self._async_negotiate_mtu()
        self.device_name = await self._async_read_device_name(client)
        self._chunk = self._resolve_chunk()
        _LOGGER.debug("%s 已连接，分片 %s 字节", self.address, self._chunk)
        await self._async_handshake()
        self._last_used = time.monotonic()

    async def _async_negotiate_mtu(self) -> None:
        """让 bleak 读取一次真实 ATT MTU。

        bleak 的 BlueZ 后端只有在调用过 `_acquire_mtu()`（或连接时）之后
        `mtu_size` 才有效，否则 `mtu_size` 恒为 23 并抛 UserWarning，
        导致分片被压到 20 字节，打印大图非常慢。
        """
        client = self._client
        backend = getattr(client, "_backend", None) if client is not None else None
        acquire = getattr(backend, "_acquire_mtu", None)
        if acquire is None:
            return
        try:
            await asyncio.wait_for(acquire(), timeout=5.0)
        except (asyncio.TimeoutError, BleakError, OSError) as err:
            _LOGGER.debug("%s 读取 MTU 失败: %s", self.address, err)

    async def _async_read_device_name(self, client: BleakClientWithServiceCache) -> str | None:
        """读 GATT Device Name (0x2A00)。

        很多机型广播里不带名字，App 是连上后读这个特征拿到 "X6-EA90"。
        """
        for service in client.services:
            for char in service.characteristics:
                if str(char.uuid).lower() != "00002a00-0000-1000-8000-00805f9b34fb":
                    continue
                try:
                    raw = await client.read_gatt_char(char)
                except Exception as err:  # noqa: BLE001 - 读不到不影响打印
                    _LOGGER.debug("%s 读取设备名失败: %s", self.address, err)
                    return None
                name = raw.decode("utf-8", "ignore").strip("\x00 \t\r\n")
                return name or None
        return None

    def _resolve_chunk(self) -> int:
        if self._chunk_override:
            return max(20, int(self._chunk_override))
        mtu = DEFAULT_EMPTY_MTU
        client = self._client
        if client is not None:
            try:
                mtu = int(getattr(client, "mtu_size"))
            except (AttributeError, TypeError, ValueError, NotImplementedError):
                backend = getattr(client, "_backend", None)
                mtu = int(getattr(backend, "_mtu_size", DEFAULT_EMPTY_MTU) or DEFAULT_EMPTY_MTU)
        target = min(self.profile.img_mtu or mtu, mtu)
        return max(20, target - 3)

    async def _async_setup(self, client: BleakClientWithServiceCache) -> None:
        """挑选写/通知特征。

        注意：不能只按「特征有 write 属性」挑第一个，否则会选中 GAP 服务的
        0x2A00（Device Name，属性里同样带 write），写进去会被设备以
        INSUFFICIENT_AUTHORIZATION 拒绝。实测机型（X6，服务 AE30）的回包走
        0xAE02，而不是 App 常量里的 0xAE04，因此这里按白名单优先 + 同服务
        兜底，并且把所有可通知特征都订阅上。
        """
        write_candidates = [u.lower() for u in WRITE_UUIDS]
        notify_candidates = [u.lower() for u in NOTIFY_UUIDS]

        entries: list[tuple[str, Any]] = []
        for service in client.services:
            service_uuid = str(service.uuid).lower()
            for char in service.characteristics:
                entries.append((service_uuid, char))

        def _is_generic(service_uuid: str) -> bool:
            # 1800 GAP / 1801 GATT / 180A DIS / 180F 电池 等标准服务
            return service_uuid.startswith("000018")

        # 1) 白名单顺序优先
        write_char: Any = None
        write_service = ""
        for candidate in write_candidates:
            for service_uuid, char in entries:
                if str(char.uuid).lower() == candidate:
                    write_char = char
                    write_service = service_uuid
                    break
            if write_char is not None:
                break

        # 2) 退化为「厂商服务里的第一个可写特征」
        if write_char is None:
            for service_uuid, char in entries:
                props = char.properties or []
                if _is_generic(service_uuid):
                    continue
                if "write" in props or "write-without-response" in props:
                    write_char = char
                    write_service = service_uuid
                    break

        if write_char is None:
            raise NotReady("未找到可写特征（非 BLE 打印机型？）")
        self._write_char = write_char
        self._write_response = "write" in (write_char.properties or [])

        # 通知：白名单里真正支持 notify/indicate 的特征 + 写特征同服务的其它通知特征
        notify_chars: list[Any] = []
        for candidate in notify_candidates:
            for _service_uuid, char in entries:
                props = char.properties or []
                if str(char.uuid).lower() != candidate or char in notify_chars:
                    continue
                if "notify" not in props and "indicate" not in props:
                    continue
                notify_chars.append(char)
                break
        for service_uuid, char in entries:
            props = char.properties or []
            if service_uuid != write_service or char in notify_chars:
                continue
            if "notify" in props or "indicate" in props:
                notify_chars.append(char)

        for char in notify_chars:
            try:
                await client.start_notify(char, self._on_notify)
                _LOGGER.debug("%s 订阅通知 %s", self.address, char.uuid)
            except (BleakError, ValueError) as err:
                _LOGGER.debug("%s 订阅通知失败 %s: %s", self.address, char.uuid, err)

        _LOGGER.debug(
            "%s 使用写特征 %s（response=%s），通知特征 %s",
            self.address,
            getattr(write_char, "uuid", "?"),
            self._write_response,
            [str(c.uuid) for c in notify_chars],
        )

    async def _async_handshake(self) -> None:
        """连接后必须握手：先 A8 取设备信息，再 A3 取状态。

        设备（尤其 X6 这类 AE30 服务机型）在 GATT 连上后约 1s 内会丢弃过早的
        写入，因此这里保留首帧前的等待；握手失败不阻断连接，但要留下 DEBUG。
        """
        await asyncio.sleep(0.6)
        info_ok = False
        try:
            await self._async_query(CMD_DEV_INFO, dev_info_frame(self.profile.new_format), timeout=HANDSHAKE_TIMEOUT / 2)
            info_ok = True
        except (asyncio.TimeoutError, PrinterError) as err:
            _LOGGER.debug("%s A8 设备信息无回包: %s", self.address, err)
        await asyncio.sleep(0.4)
        try:
            await self._async_query(CMD_DEV_STATE, dev_state_frame(self.profile.new_format), timeout=HANDSHAKE_TIMEOUT)
        except (asyncio.TimeoutError, PrinterError) as err:
            _LOGGER.debug("%s A3 状态无回包: %s", self.address, err)
            if not info_ok:
                _LOGGER.warning(
                    "%s 握手无任何回包：写特征 %s 可能不是设备的命令通道",
                    self.address,
                    getattr(self._write_char, "uuid", "?"),
                )

    # ------------------------------------------------------------------
    # 收发
    # ------------------------------------------------------------------
    def _on_notify(self, _char: Any, data: bytearray) -> None:
        for frame in self._parser.feed(bytes(data)):
            cmd = frame_cmd(frame)
            if cmd is None:
                continue
            flow = parse_flow_frame(frame)
            if flow is not None:
                if flow:
                    self._flow.set()
                else:
                    self._flow.clear()
            state = parse_state_frame(frame)
            if state is not None:
                self._state = state
            waiter = self._waiters.pop(cmd, None)
            if waiter is not None and not waiter.done():
                waiter.set_result(frame)

    async def _async_query(self, cmd: int, frame: bytes, timeout: float) -> bytes:
        loop = asyncio.get_running_loop()
        future: asyncio.Future[bytes] = loop.create_future()
        self._waiters[cmd] = future
        try:
            await self._async_write(frame, bypass_flow=True)
            return await asyncio.wait_for(future, timeout)
        except asyncio.TimeoutError:
            raise
        finally:
            self._waiters.pop(cmd, None)

    async def _async_write(self, data: bytes, *, bypass_flow: bool = False) -> None:
        client = self._client
        if client is None or not client.is_connected:
            raise CannotConnect("连接已断开")
        if not bypass_flow and not self._flow.is_set():
            try:
                await asyncio.wait_for(self._flow.wait(), FLOW_TIMEOUT)
            except asyncio.TimeoutError as err:
                raise FlowTimeout("设备缓冲长时间为满") from err
        chunk = self._chunk
        delay = self._interval_ms / 1000 if self._interval_ms else 0
        for offset in range(0, len(data), chunk):
            if not self._flow.is_set() and not bypass_flow:
                try:
                    await asyncio.wait_for(self._flow.wait(), FLOW_TIMEOUT)
                except asyncio.TimeoutError as err:
                    raise FlowTimeout("设备缓冲长时间为满") from err
            piece = data[offset : offset + chunk]
            try:
                await client.write_gatt_char(self._write_char, piece, response=self._write_response)
            except BleakError as err:
                raise CannotConnect(f"写入失败: {err}") from err
            if delay:
                await asyncio.sleep(delay)

    # ------------------------------------------------------------------
    # 打印
    # ------------------------------------------------------------------
    async def async_print(
        self,
        bitmaps: list[Bitmap],
        *,
        mode: int,
        quality: int,
        energy: int,
        paper_units: int,
        paper_num: int,
        timeout: float,
        label: bool = False,
        compress: bool = False,
    ) -> PrinterState:
        await self.async_connect()
        stream = build_job(
            bitmaps,
            mode=mode,
            quality=quality,
            energy=energy,
            paper_units=paper_units,
            paper_num=paper_num,
            compress=compress,
            new_format=self.profile.new_format,
            label=label,
        )
        _LOGGER.debug("%s 打印作业 %s 字节，%s 行", self.address, len(stream), sum(b.height for b in bitmaps))
        await self._async_write(stream)
        self._last_used = time.monotonic()
        return await self._async_wait_done(timeout)

    async def _async_wait_done(self, timeout: float) -> PrinterState:
        """发送完成 ≠ 出纸；轮询 A3，bit7 清零且无错误位视为完成（推断）。"""
        started = time.monotonic()
        stable = 0
        timeouts = 0
        last = self._state
        while time.monotonic() - started < timeout:
            try:
                frame = await self._async_query(
                    CMD_DEV_STATE, dev_state_frame(self.profile.new_format), timeout=1.5
                )
                state = parse_state_frame(frame)
                if state is None:
                    continue
                last = state
                if state.has_error:
                    return state
                elapsed = time.monotonic() - started
                if not state.printing and elapsed > 1.0:
                    stable += 1
                    if stable >= 2:
                        return state
                else:
                    stable = 0
            except (asyncio.TimeoutError, PrinterError):
                timeouts += 1
                if timeouts >= 4 and time.monotonic() - started > 8:
                    _LOGGER.debug("%s 状态查询连续超时，按完成处理", self.address)
                    return last
            await asyncio.sleep(0.5)
        raise PrintTimeout(f"打印超时（{timeout:.0f}s）")

    async def async_feed(self, units: int) -> None:
        await self.async_connect()
        data = feed_frame(min(255, max(1, units)), self.profile.new_format) + paper_frame(
            self.profile.paper_units, self.profile.new_format
        )
        await self._async_write(data)

    async def async_refresh_state(self) -> PrinterState:
        await self.async_connect()
        frame = await self._async_query(
            CMD_DEV_STATE, dev_state_frame(self.profile.new_format), timeout=3.0
        )
        state = parse_state_frame(frame)
        if state is not None:
            self._state = state
        return self._state

    async def async_disconnect(self) -> None:
        client = self._client
        self._client = None
        self._write_char = None
        self._write_response = True
        self._parser.reset()
        self._flow.set()
        if client is not None:
            try:
                if client.is_connected:
                    await client.disconnect()
            except (BleakError, asyncio.TimeoutError, OSError):
                pass

    async def async_keepalive(self) -> None:
        """空闲超过 5 分钟断开，避免占用适配器。"""
        if self._client is not None and self._client.is_connected:
            if time.monotonic() - self._last_used > 300:
                await self.async_disconnect()


__all__ = [
    "PrinterTransport",
    "PrinterError",
    "CannotConnect",
    "NotReady",
    "FlowTimeout",
    "PrintTimeout",
    "mode_frame",
]
