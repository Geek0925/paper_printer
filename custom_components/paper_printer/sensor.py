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


# 0.1V 电压码 → 电量百分比（单节锂电典型放电曲线，段内线性插值）
_VOLTAGE_CURVE: tuple[tuple[float, int], ...] = (
    (4.20, 100),
    (4.15, 100),
    (4.10, 95),
    (4.05, 88),
    (4.00, 80),
    (3.95, 70),
    (3.90, 60),
    (3.85, 50),
    (3.80, 40),
    (3.75, 30),
    (3.70, 22),
    (3.65, 15),
    (3.60, 9),
    (3.55, 4),
    (3.50, 0),
)


def voltage_to_percent(raw: int) -> int:
    """把 0.1V 电压码换算成百分比（段内线性插值）。"""
    volts = raw / 10
    curve = _VOLTAGE_CURVE
    if volts >= curve[0][0]:
        return 100
    if volts <= curve[-1][0]:
        return 0
    for (v_hi, p_hi), (v_lo, p_lo) in zip(curve, curve[1:]):
        if v_lo <= volts <= v_hi:
            span = v_hi - v_lo
            if span <= 0:
                return p_hi
            return round(p_lo + (volts - v_lo) / span * (p_hi - p_lo))
    return 0


class BatterySensor(_BaseSensor):
    """电量百分比。

    A3 回包第 3 字节的语义随机型不同，这里分三种处理：

    * **电压码**（X6 实测：充满 `0x29`=41 → 4.1V，放电 `0x26`=38 → 3.8V）：
      按 0.1V 锂电放电曲线换算百分比，并用 `battery_voltage` 机型标记或数值
      范围（未知机型 30..45）判定；
    * **档位**：0..6 档，按 n/6 换算；
    * **百分比**：直接使用。
    """

    _attr_translation_key = "battery"
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "%"

    def __init__(self, coordinator: PaperPrinterCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "battery")

    def _mode(self, raw: int) -> str:
        device = self.coordinator.device
        if device.profile.battery_voltage:
            return "voltage"
        if device.profile.model == "Unknown" and 30 <= raw <= 45:
            return "voltage"
        if 0 < raw <= 7:
            return "gear"
        return "percent"

    @property
    def native_value(self) -> int | None:
        state: PrinterState | None = self.coordinator.data
        if state is None or state.battery <= 0:
            return None
        raw = state.battery
        mode = self._mode(raw)
        if mode == "voltage":
            return voltage_to_percent(raw)
        if mode == "gear":
            return round(raw / 7 * 100)
        return min(100, raw)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        state: PrinterState | None = self.coordinator.data
        if state is None:
            return {}
        raw = state.battery
        attrs: dict[str, Any] = {"raw_battery": raw, "charging": state.charging}
        if raw <= 0:
            attrs["battery_mode"] = "unknown"
            return attrs
        mode = self._mode(raw)
        attrs["battery_mode"] = mode
        if mode == "voltage":
            attrs["voltage_v"] = round(raw / 10, 2)
        elif mode == "gear":
            attrs["battery_level"] = raw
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
