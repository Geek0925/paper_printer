"""按钮：测试打印。"""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER, MODE_TEXT
from .coordinator import PaperPrinterCoordinator


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([TestPrintButton(entry.runtime_data.coordinator, entry)])


class TestPrintButton(CoordinatorEntity[PaperPrinterCoordinator], ButtonEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "test_print"
    _attr_icon = "mdi:printer"

    def __init__(self, coordinator: PaperPrinterCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        device = coordinator.device
        self._attr_unique_id = f"{entry.entry_id}_test_print"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.address)},
            name=device.name,
            manufacturer=MANUFACTURER,
            model=device.profile.model,
            connections={("bluetooth", device.address.lower())},
        )

    async def async_press(self) -> None:
        device = self.coordinator.device
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        text = f"热敏便签打印机\n测试页\n{now}\n{dialog_line(device.width)}"
        try:
            await device.async_print_text(text, font_size=28, align="center", mode=MODE_TEXT)
        except Exception as err:  # noqa: BLE001
            raise HomeAssistantError(f"测试打印失败: {err}") from err
        self.coordinator.update_from_device()


def dialog_line(width: int) -> str:
    return "·" * max(8, width // 16)
