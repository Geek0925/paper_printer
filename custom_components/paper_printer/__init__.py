"""热敏便签（com.frogtosea.zhiwuya）BLE 热敏打印机集成入口。"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import (
    BluetoothChange,
    BluetoothScanningMode,
    BluetoothServiceInfoBleak,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback

from .const import (
    CONF_ADDRESS,
    CONF_MODEL,
    CONF_NAME,
    CONF_PAPER_WIDTH,
    DOMAIN,
    PLATFORMS,
    SERVICE_UUIDS,
)
from .coordinator import PaperPrinterCoordinator
from .device import PaperPrinterDevice
from .profiles import find_profile, resolve_profile
from .services import async_register_services

_LOGGER = logging.getLogger(__name__)

KEY_DISCOVERY = "discovery_unsub"
DISCOVERY_REPEAT_SECONDS = 300


@dataclass
class RuntimeData:
    device: PaperPrinterDevice
    coordinator: PaperPrinterCoordinator


PaperPrinterConfigEntry = ConfigEntry[RuntimeData]


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    await async_register_services(hass)
    _async_setup_discovery(hass)
    return True


@callback
def _async_setup_discovery(hass: HomeAssistant) -> None:
    """监听所有可连接广播，命中机型表就发起 HA 发现流程（进入「已发现」列表）。

    manifest 里的 matcher 受 HA「local_name 前缀至少 3 字符」限制，
    D1 / X1 / M2 这类 2 字符机型名无法表达；这里用 Python 侧完整机型表匹配，
    所以任何已知机型都能出现在发现列表里。
    """
    store = hass.data.setdefault(DOMAIN, {})
    if store.get(KEY_DISCOVERY):
        return

    seen: dict[str, float] = {}

    known_uuids = {uuid.lower() for uuid in SERVICE_UUIDS}

    @callback
    def _on_advert(service_info: BluetoothServiceInfoBleak, change: BluetoothChange) -> None:
        name = (service_info.name or "").strip()
        uuid_hit = any(str(u).lower() in known_uuids for u in (service_info.service_uuids or []))
        if not name:
            # 很多机型广播里不带名字（例如 AF30 的 X6），靠服务 UUID 识别
            if not uuid_hit:
                return
        elif find_profile(name).model == "Unknown" and not uuid_hit:
            return
        address = str(service_info.address).upper()

        now = time.monotonic()
        if (last := seen.get(address)) and now - last < DISCOVERY_REPEAT_SECONDS:
            return

        for entry in hass.config_entries.async_entries(DOMAIN):
            if str(entry.data.get(CONF_ADDRESS, "")).upper() == address:
                return

        for flow in hass.config_entries.flow.async_progress():
            context = flow.get("context") or {}
            if flow.get("handler") == DOMAIN and str(context.get("unique_id", "")).upper() == address:
                return

        seen[address] = now
        _LOGGER.debug("发现打印机候选 %s (%s, uuid_hit=%s)，发起发现流程", name or "(无名)", address, uuid_hit)
        hass.async_create_task(
            hass.config_entries.flow.async_init(
                DOMAIN,
                context={"source": "bluetooth"},
                data=service_info,
            ),
            f"paper_printer_discover_{address}",
        )

    store[KEY_DISCOVERY] = bluetooth.async_register_callback(
        hass,
        _on_advert,
        {"connectable": True},
        BluetoothScanningMode.ACTIVE,
    )
    _LOGGER.debug("已注册广播发现监听")


async def async_setup_entry(hass: HomeAssistant, entry: PaperPrinterConfigEntry) -> bool:
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    data = entry.data
    address = str(data.get(CONF_ADDRESS) or "")
    name = data.get(CONF_NAME) or address
    model = data.get(CONF_MODEL) or "auto"
    profile = resolve_profile(
        None if model == "auto" else model,
        name,
        paper_width=data.get(CONF_PAPER_WIDTH),
    )
    options = dict(entry.options)
    device = PaperPrinterDevice(hass, address, name, profile, options)
    coordinator = PaperPrinterCoordinator(hass, device)

    entry.runtime_data = RuntimeData(device=device, coordinator=coordinator)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    coordinator.async_set_updated_data(device.state)

    # 启动后补一次状态读取：否则实体要等 30 分钟的轮询窗口（或用户打印）
    # 才会从「离线」变成真实状态，重启 HA 后看起来像又连不上了。
    entry.async_create_background_task(
        hass, _async_initial_refresh(coordinator), f"paper_printer_initial_{address}"
    )

    _LOGGER.debug("已加载 %s (%s)", name, address)
    return True


async def _async_initial_refresh(coordinator: PaperPrinterCoordinator) -> None:
    """延迟几秒后读一次状态，失败只记 DEBUG（打印机可能还没开机）。"""
    await asyncio.sleep(8)
    try:
        await coordinator.async_refresh()
    except Exception as err:  # noqa: BLE001
        _LOGGER.debug("启动后首次状态读取失败: %s", err)


async def _async_update_listener(hass: HomeAssistant, entry: PaperPrinterConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: PaperPrinterConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.device.async_shutdown()
    return unloaded


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return True
