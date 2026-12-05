"""传感器：电量、状态。"""

from __future__ import annotations

import time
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
    """固件原始电量字节。

    A3 回包第 3 字节在不同机型上语义并不统一：百分比 / 0..6 档位 / 0.1V 电压码，
    X6 的 App 甚至不显示电量。所以这里**不再冒充百分比**，直接给出原始值，
    并在属性里给出可解释的换算，传感器名也改成「电量原始值」。
    """

    _attr_translation_key = "battery"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:battery-unknown"

    def __init__(self, coordinator: PaperPrinterCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "battery")

    @property
    def native_value(self) -> int | None:
        state: PrinterState | None = self.coordinator.data
        if state is None or state.battery <= 0:
            return None
        return state.battery

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        state: PrinterState | None = self.coordinator.data
        if state is None:
            return {}
        raw = state.battery
        attrs: dict[str, Any] = {"raw_battery": raw, "charging": state.charging}
        if raw <= 7:
            attrs["battery_mode"] = "gear"
            attrs["estimated_percent"] = round(raw / 7 * 100)
        elif raw <= 45:
            attrs["battery_mode"] = "voltage_or_gear"
            attrs["voltage_estimate_v"] = round(raw / 10, 1)
        else:
            attrs["battery_mode"] = "percent"
            attrs["estimated_percent"] = min(100, raw)
        return attrs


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
        # 作业/刷新后集成会主动断连释放设备，所以不能再用「未连接」判断离线；
        # 改为「距上次成功通信超过 10 分钟」才算离线。
        device = self.coordinator.device
        if device.last_seen and time.time() - device.last_seen > 600:
            return "offline"
        return "idle"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        device = self.coordinator.device
        return {"last_seen": device.last_seen or None}
