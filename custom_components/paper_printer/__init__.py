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
from homeassistant.config_entries import SOURCE_IGNORE, ConfigEntry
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
KEY_TASK = "discovery_task"
KEY_SEEN = "discovery_seen"

DISCOVERY_REPEAT_SECONDS = 300
DISCOVERY_POLL_SECONDS = 20
STALE_RSSI = -120
SEEN_TTL_SECONDS = 1800
SEEN_MAX_ENTRIES = 2000

KNOWN_UUIDS = {uuid.lower() for uuid in SERVICE_UUIDS}


@dataclass
class RuntimeData:
    device: PaperPrinterDevice
    coordinator: PaperPrinterCoordinator


PaperPrinterConfigEntry = ConfigEntry[RuntimeData]


# ---------------------------------------------------------------------------
# 发现（广播回调 + 主动轮询，双通道）
# ---------------------------------------------------------------------------
def _is_candidate(service_info: BluetoothServiceInfoBleak) -> bool:
    """名字命中机型表，或广播带已知服务 UUID（很多机型广播无名字）。"""
    name = (service_info.name or "").strip()
    uuid_hit = any(str(u).lower() in KNOWN_UUIDS for u in (service_info.service_uuids or []))
    if not name:
        return uuid_hit
    return find_profile(name).model != "Unknown" or uuid_hit


def _should_skip(
    hass: HomeAssistant, address: str, seen: dict[str, float], now: float
) -> bool:
    if (last := seen.get(address)) and now - last < DISCOVERY_REPEAT_SECONDS:
        return True
    for entry in hass.config_entries.async_entries(DOMAIN, include_ignore=True):
        if entry.source == SOURCE_IGNORE:
            # 用户点过「忽略」，不要反复弹卡片
            if str(entry.unique_id or "").upper() == address:
                return True
            continue
        if str(entry.data.get(CONF_ADDRESS, "")).upper() == address:
            return True
    for flow in hass.config_entries.flow.async_progress():
        context = flow.get("context") or {}
        if flow.get("handler") == DOMAIN and str(context.get("unique_id", "")).upper() == address:
            return True
    return False


async def _async_start_flow(hass: HomeAssistant, service_info: BluetoothServiceInfoBleak) -> None:
    try:
        await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": "bluetooth"},
            data=service_info,
        )
    except Exception as err:  # noqa: BLE001 - 发现失败不应影响主流程
        _LOGGER.debug("发起发现流程失败 %s: %s", service_info.address, err)


@callback
def _try_create_flow(
    hass: HomeAssistant,
    service_info: BluetoothServiceInfoBleak,
    seen: dict[str, float],
    source: str,
) -> None:
    if not _is_candidate(service_info):
        return
    address = str(service_info.address).upper()
    now = time.monotonic()
    if _should_skip(hass, address, seen, now):
        return
    seen[address] = now
    _LOGGER.debug(
        "发现候选[%s] %s (%s, uuid=%s)",
        source,
        (service_info.name or "(无名)"),
        address,
        service_info.service_uuids,
    )
    hass.async_create_task(
        _async_start_flow(hass, service_info),
        f"paper_printer_discover_{address}",
    )


def _prune_seen(seen: dict[str, float], now: float) -> None:
    """定期清理去重表，避免随机 MAC 设备让字典无限增长。"""
    if len(seen) <= 256:
        return
    cutoff = now - SEEN_TTL_SECONDS
    for address, stamp in list(seen.items()):
        if stamp < cutoff:
            del seen[address]
    if len(seen) > SEEN_MAX_ENTRIES:
        for address in sorted(seen, key=seen.get)[: len(seen) - SEEN_MAX_ENTRIES]:
            del seen[address]


async def _async_discovery_poll(hass: HomeAssistant, seen: dict[str, float]) -> None:
    """每 20 秒扫一次 HA 的发现缓存。

    HA 2026.12 起广播回调在部分场景不再触发，单靠 callback 会漏发现；
    轮询蓝牙集成自己的发现缓存更可靠，也不受「名字是否存在」影响。
    """
    while True:
        try:
            for service_info in bluetooth.async_discovered_service_info(hass, connectable=True):
                if (service_info.rssi or -127) <= STALE_RSSI:
                    continue  # 过期缓存（-127），不要弹出幽灵设备
                _try_create_flow(hass, service_info, seen, "poll")
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("发现轮询异常: %s", err)
        _prune_seen(seen, time.monotonic())
        await asyncio.sleep(DISCOVERY_POLL_SECONDS)


@callback
def _async_setup_discovery(hass: HomeAssistant) -> None:
    store = hass.data.setdefault(DOMAIN, {})
    seen: dict[str, float] = store.setdefault(KEY_SEEN, {})

    if not store.get(KEY_DISCOVERY):

        @callback
        def _on_advert(
            service_info: BluetoothServiceInfoBleak, change: BluetoothChange
        ) -> None:
            _try_create_flow(hass, service_info, seen, "callback")

        try:
            store[KEY_DISCOVERY] = bluetooth.async_register_callback(
                hass,
                _on_advert,
                {"connectable": True},
                BluetoothScanningMode.ACTIVE,
            )
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("注册广播回调失败: %s", err)

    if not store.get(KEY_TASK):
        store[KEY_TASK] = hass.async_create_background_task(
            _async_discovery_poll(hass, seen),
            "paper_printer_discovery",
        )
        _LOGGER.debug("已启动发现轮询")


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    await async_register_services(hass)
    _async_setup_discovery(hass)
    return True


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

    async def _apply_identity() -> None:
        await _async_apply_identity(hass, entry, device)

    coordinator = PaperPrinterCoordinator(hass, device, on_refreshed=_apply_identity)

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


async def _async_apply_identity(
    hass: HomeAssistant, entry: PaperPrinterConfigEntry, device: PaperPrinterDevice
) -> None:
    """连上后拿 GATT 设备名（如 X6-EA90），回填机型与条目名称。"""
    gatt_name = (device.transport.device_name or "").strip()
    if not gatt_name:
        return
    data = dict(entry.data)
    profile = find_profile(gatt_name)
    changed = False

    model = str(data.get(CONF_MODEL) or "auto")
    if model in ("auto", "") and profile.model != "Unknown":
        data[CONF_MODEL] = profile.model
        changed = True

    current = str(data.get(CONF_NAME) or "")
    if (not current or current.startswith("Printer-") or current.startswith("热敏打印机")) and current != gatt_name:
        data[CONF_NAME] = gatt_name
        changed = True

    if not changed:
        return
    _LOGGER.info("从 GATT 读取到设备名 %s，更新条目 %s", gatt_name, entry.entry_id)
    hass.config_entries.async_update_entry(entry, data=data, title=data.get(CONF_NAME) or gatt_name)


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

    # 最后一个条目卸载后停止发现任务
    if not hass.config_entries.async_entries(DOMAIN):
        store = hass.data.get(DOMAIN, {})
        task = store.pop(KEY_TASK, None)
        if task is not None:
            task.cancel()
        unsub = store.pop(KEY_DISCOVERY, None)
        if unsub is not None:
            unsub()
    return unloaded


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return True
