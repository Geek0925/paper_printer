"""状态协调器：定时/按需读取 A3 状态，供传感器与诊断使用。"""

from __future__ import annotations

import logging
from datetime import timedelta
from collections.abc import Awaitable, Callable

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .device import PaperPrinterDevice
from .protocol import PrinterState

_LOGGER = logging.getLogger(__name__)


class PaperPrinterCoordinator(DataUpdateCoordinator[PrinterState]):
    def __init__(
        self,
        hass: HomeAssistant,
        device: PaperPrinterDevice,
        on_refreshed: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"paper_printer {device.address}",
            update_interval=timedelta(minutes=30),
        )
        self.device = device
        self._on_refreshed = on_refreshed

    async def _async_update_data(self) -> PrinterState:
        try:
            state = await self.device.async_refresh_state()
        except Exception as err:  # noqa: BLE001 - 统一转成 UpdateFailed
            raise UpdateFailed(str(err)) from err
        if self._on_refreshed is not None:
            try:
                await self._on_refreshed()
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("读取设备名后处理失败: %s", err)
        return state

    def update_from_device(self) -> None:
        self.async_set_updated_data(self.device.state)


__all__ = ["PaperPrinterCoordinator"]
