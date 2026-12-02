"""诊断信息。"""

from __future__ import annotations

from dataclasses import asdict

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_ADDRESS, CONF_MODEL, CONF_PAPER_WIDTH


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict:
    runtime = getattr(entry, "runtime_data", None)
    if runtime is None:
        return {"status": "not_loaded"}
    device = runtime.device
    profile = device.profile
    return {
        "entry": {
            "address": entry.data.get(CONF_ADDRESS),
            "model": entry.data.get(CONF_MODEL),
            "paper_width": entry.data.get(CONF_PAPER_WIDTH),
            "options": dict(entry.options),
        },
        "profile": asdict(profile),
        "state": device.state.as_dict(),
        "transport": {
            "connected": device.transport.connected,
            "chunk": getattr(device.transport, "_chunk", None),
        },
        "templates": "bundled (97)",
    }
