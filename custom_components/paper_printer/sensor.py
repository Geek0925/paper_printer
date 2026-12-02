"""传感器：电量、状态。"""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .coordinator import PaperPrinterCoordinator
from .protocol import PrinterState

STATUS_TEXT = {
    "no_paper": "缺纸",
    "cover_open": "纸仓打开",
    "too_hot": "过热",
    "low_battery": "电量低",
    "printing": "打印中",
    "idle": "就绪",
    "offline": "离线",
}


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    runtime = entry.runtime_data
    async_add_entities(
        [
            BatterySensor(runtime.coordinator, entry),
            StatusSensor(runtime.coordinator, entry),
        ]
    )


class _BaseSensor(CoordinatorEntity[PaperPrinterCoordinator], SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator: PaperPrinterCoordinator, entry: ConfigEntry, key: str) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        device = coordinator.device
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.address)},
            name=device.name,
            manufacturer=MANUFACTURER,
            model=device.profile.model,
            connections={("bluetooth", device.address.lower())},
            sw_version=None,
        )


class BatterySensor(_BaseSensor):
    _attr_translation_key = "battery"
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "%"

    def __init__(self, coordinator: PaperPrinterCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "battery")

    @property
    def native_value(self) -> int | None:
        state: PrinterState | None = self.coordinator.data
        if state is None or state.battery == 0:
            return None
        # 部分机型上报 0..6 档位而非百分比
        if state.battery <= 7:
            return round(state.battery / 7 * 100)
        return min(100, state.battery)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        state: PrinterState | None = self.coordinator.data
        if state is None:
            return {}
        return {"raw_battery": state.battery, "charging": state.charging}


class StatusSensor(_BaseSensor):
    _attr_translation_key = "status"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(STATUS_TEXT)

    def __init__(self, coordinator: PaperPrinterCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "status")

    @property
    def native_value(self) -> str | None:
        state: PrinterState | None = self.coordinator.data
        if state is None:
            return None
        if state.no_paper:
            return "no_paper"
        if state.cover_open:
            return "cover_open"
        if state.too_hot:
            return "too_hot"
        if state.printing:
            return "printing"
        if state.low_battery:
            return "low_battery"
        if not self.coordinator.device.transport.connected:
            return "offline"
        return "idle"
