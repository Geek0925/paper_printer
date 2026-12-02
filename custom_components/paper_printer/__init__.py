"""热敏便签（com.frogtosea.zhiwuya）BLE 热敏打印机集成入口。"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_ADDRESS, CONF_MODEL, CONF_NAME, CONF_PAPER_WIDTH, DOMAIN, PLATFORMS
from .coordinator import PaperPrinterCoordinator
from .device import PaperPrinterDevice
from .profiles import resolve_profile
from .services import async_register_services

_LOGGER = logging.getLogger(__name__)


@dataclass
class RuntimeData:
    device: PaperPrinterDevice
    coordinator: PaperPrinterCoordinator


PaperPrinterConfigEntry = ConfigEntry[RuntimeData]


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    await async_register_services(hass)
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
    coordinator = PaperPrinterCoordinator(hass, device)

    entry.runtime_data = RuntimeData(device=device, coordinator=coordinator)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    coordinator.async_set_updated_data(device.state)

    _LOGGER.debug("已加载 %s (%s)", name, address)
    return True


async def _async_update_listener(hass: HomeAssistant, entry: PaperPrinterConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: PaperPrinterConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.device.async_shutdown()
    return unloaded


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return True
