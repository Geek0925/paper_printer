"""服务：print_text / print_image / print_template / print_qr / feed / refresh。"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import voluptuous as vol

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr

from .const import (
    CONF_ADDRESS,
    DOMAIN,
    MODE_IMAGE,
    MODE_LABEL,
    MODE_TEXT,
    SERVICE_ATTR_CONFIG_ENTRY_ID,
    SERVICE_ATTR_DEVICE_ID,
    SERVICE_FEED,
    SERVICE_PRINT_IMAGE,
    SERVICE_PRINT_QR,
    SERVICE_PRINT_TEMPLATE,
    SERVICE_PRINT_TEXT,
    SERVICE_REFRESH,
    SERVICE_LIST_TEMPLATES,
)
from .device import PaperPrinterDevice
from .templates import template_choices

_LOGGER = logging.getLogger(__name__)

MODE_MAP = {"image": MODE_IMAGE, "text": MODE_TEXT, "label": MODE_LABEL}

DEVICE_TARGET = {
    vol.Optional(SERVICE_ATTR_DEVICE_ID): vol.Any(str, [str]),
    vol.Optional(SERVICE_ATTR_CONFIG_ENTRY_ID): str,
}

PRINT_TEXT_SCHEMA = vol.Schema(
    {
        **DEVICE_TARGET,
        vol.Required("text"): vol.All(str, vol.Length(min=1, max=4000)),
        vol.Optional("font_size", default=24): vol.All(int, vol.Range(min=8, max=200)),
        vol.Optional("align", default="left"): vol.In(["left", "center", "right"]),
        vol.Optional("mode", default="auto"): vol.In(["auto", *MODE_MAP]),
        vol.Optional("timeout", default=90): vol.All(vol.Coerce(float), vol.Range(min=5, max=600)),
    }
)

PRINT_IMAGE_SCHEMA = vol.Schema(
    {
        **DEVICE_TARGET,
        vol.Optional("image_path"): str,
        vol.Optional("image_url"): str,
        vol.Optional("dither", default=False): bool,
        vol.Optional("max_height"): vol.All(int, vol.Range(min=8, max=20000)),
        vol.Optional("timeout", default=120): vol.All(vol.Coerce(float), vol.Range(min=5, max=600)),
    }
)

PRINT_TEMPLATE_SCHEMA = vol.Schema(
    {
        **DEVICE_TARGET,
        vol.Required("template"): str,
        vol.Optional("values", default={}): dict,
        vol.Optional("label_height", default=0): vol.All(vol.Coerce(float), vol.Range(min=0, max=100)),
        vol.Optional("timeout", default=120): vol.All(vol.Coerce(float), vol.Range(min=5, max=600)),
    }
)

PRINT_QR_SCHEMA = vol.Schema(
    {
        **DEVICE_TARGET,
        vol.Required("data"): vol.All(str, vol.Length(min=1, max=1500)),
        vol.Optional("scale", default=8): vol.All(int, vol.Range(min=1, max=20)),
        vol.Optional("timeout", default=60): vol.All(vol.Coerce(float), vol.Range(min=5, max=600)),
    }
)

FEED_SCHEMA = vol.Schema(
    {
        **DEVICE_TARGET,
        vol.Optional("units", default=25): vol.All(int, vol.Range(min=1, max=255)),
    }
)

REFRESH_SCHEMA = vol.Schema({**DEVICE_TARGET})


def _entry_device(hass: HomeAssistant, entry_id: str) -> PaperPrinterDevice:
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN:
        raise HomeAssistantError(f"找不到配置项: {entry_id}")
    runtime = getattr(entry, "runtime_data", None)
    if runtime is None:
        raise HomeAssistantError("该配置项还在等待自动发现打印机，请稍后或重新扫描添加")
    return runtime.device


def async_resolve_device(hass: HomeAssistant, call: ServiceCall) -> PaperPrinterDevice:
    """按 device_id / config_entry_id 找设备。"""
    entry_id = call.data.get(SERVICE_ATTR_CONFIG_ENTRY_ID)
    if entry_id:
        return _entry_device(hass, entry_id)

    device_ids = call.data.get(SERVICE_ATTR_DEVICE_ID)
    if isinstance(device_ids, str):
        device_ids = [device_ids]
    if not device_ids:
        entries = hass.config_entries.async_entries(DOMAIN)
        if len(entries) == 1:
            return _entry_device(hass, entries[0].entry_id)
        raise HomeAssistantError("请指定 device_id（或只配置了一台打印机）")

    registry = dr.async_get(hass)
    for device_id in device_ids:
        device = registry.async_get(device_id)
        if device is None:
            raise HomeAssistantError(f"找不到设备: {device_id}")
        for domain, identifier in device.identifiers:
            if domain != DOMAIN:
                continue
            for entry in hass.config_entries.async_entries(DOMAIN):
                if str(entry.data.get(CONF_ADDRESS)).upper() == identifier.upper():
                    return _entry_device(hass, entry.entry_id)
    raise HomeAssistantError("设备不属于本集成")


def _mode(call: ServiceCall, default: int) -> int:
    mode = call.data.get("mode", "auto")
    if mode == "auto":
        return default
    return MODE_MAP[mode]


async def _notify_update(hass: HomeAssistant, device: PaperPrinterDevice) -> None:
    entries = [
        e for e in hass.config_entries.async_entries(DOMAIN)
        if e.data.get(CONF_ADDRESS) == device.address and getattr(e, "runtime_data", None)
    ]
    for entry in entries:
        entry.runtime_data.coordinator.update_from_device()


async def async_handle_print_text(hass: HomeAssistant, call: ServiceCall) -> None:
    device = async_resolve_device(hass, call)
    try:
        await device.async_print_text(
            call.data["text"],
            font_size=int(call.data["font_size"]),
            align=call.data["align"],
            mode=_mode(call, MODE_TEXT),
            timeout=float(call.data["timeout"]),
        )
    except Exception as err:  # noqa: BLE001
        raise HomeAssistantError(f"打印失败: {err}") from err
    await _notify_update(hass, device)


async def async_handle_print_image(hass: HomeAssistant, call: ServiceCall) -> None:
    device = async_resolve_device(hass, call)
    path = call.data.get("image_path")
    url = call.data.get("image_url")
    if not path and not url:
        raise HomeAssistantError("image_path 与 image_url 至少提供一个")
    try:
        if url:
            from homeassistant.helpers.aiohttp_client import async_get_clientsession

            session = async_get_clientsession(hass)
            async with session.get(url, timeout=30) as response:
                response.raise_for_status()
                payload = await response.read()
            await device.async_print_image(
                payload, dither=call.data["dither"], max_height=call.data.get("max_height"),
                timeout=float(call.data["timeout"]),
            )
        else:
            image_path = Path(path)  # type: ignore[arg-type]
            if not image_path.is_file():
                raise HomeAssistantError(f"文件不存在: {path}")
            await device.async_print_image(
                image_path, dither=call.data["dither"], max_height=call.data.get("max_height"),
                timeout=float(call.data["timeout"]),
            )
    except HomeAssistantError:
        raise
    except Exception as err:  # noqa: BLE001
        raise HomeAssistantError(f"打印失败: {err}") from err
    await _notify_update(hass, device)


async def async_handle_print_template(hass: HomeAssistant, call: ServiceCall) -> None:
    device = async_resolve_device(hass, call)
    values = call.data.get("values") or {}
    label_height = call.data.get("label_height") or None
    try:
        await device.async_print_template(
            call.data["template"],
            values,
            label_height_mm=label_height,
            timeout=float(call.data["timeout"]),
        )
    except Exception as err:  # noqa: BLE001
        raise HomeAssistantError(f"打印模板失败: {err}") from err
    await _notify_update(hass, device)


async def async_handle_print_qr(hass: HomeAssistant, call: ServiceCall) -> None:
    device = async_resolve_device(hass, call)
    try:
        await device.async_print_qr(
            call.data["data"],
            scale=int(call.data["scale"]),
            timeout=float(call.data["timeout"]),
        )
    except Exception as err:  # noqa: BLE001
        raise HomeAssistantError(f"打印二维码失败: {err}") from err
    await _notify_update(hass, device)


async def async_handle_feed(hass: HomeAssistant, call: ServiceCall) -> None:
    device = async_resolve_device(hass, call)
    try:
        await device.async_feed(int(call.data["units"]))
    except Exception as err:  # noqa: BLE001
        raise HomeAssistantError(f"走纸失败: {err}") from err


async def async_handle_refresh(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    device = async_resolve_device(hass, call)
    try:
        state = await device.async_refresh_state()
    except Exception as err:  # noqa: BLE001
        raise HomeAssistantError(f"读取状态失败: {err}") from err
    await _notify_update(hass, device)
    return {"state": state.as_dict(), "address": device.address}


async def async_handle_list_templates(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    return {"templates": template_choices()}


def _service_call_adapter(func):
    """兼容两种服务调用约定。

    HA 2026.x 起 `Service._execute_service()` 只传一个 `ServiceCall`
    （`hass` 从 `call.hass` 取），旧版本则传 `(hass, call)`。
    这里用 *args 同时兼容两者，避免升级 HA 后所有服务报
    `missing 1 required positional argument: 'call'`。
    """

    async def _handler(*args):
        if len(args) >= 2:
            hass, call = args[0], args[1]
        else:
            call = args[0]
            hass = call.hass
        return await func(hass, call)

    _handler.__name__ = getattr(func, "__name__", "_handler")
    _handler.__doc__ = getattr(func, "__doc__", None)
    return _handler


async def async_register_services(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, SERVICE_PRINT_TEXT):
        return
    hass.services.async_register(
        DOMAIN, SERVICE_PRINT_TEXT, _service_call_adapter(async_handle_print_text), schema=PRINT_TEXT_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_PRINT_IMAGE, _service_call_adapter(async_handle_print_image), schema=PRINT_IMAGE_SCHEMA
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_PRINT_TEMPLATE,
        _service_call_adapter(async_handle_print_template),
        schema=PRINT_TEMPLATE_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_PRINT_QR, _service_call_adapter(async_handle_print_qr), schema=PRINT_QR_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_FEED, _service_call_adapter(async_handle_feed), schema=FEED_SCHEMA
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_LIST_TEMPLATES,
        _service_call_adapter(async_handle_list_templates),
        schema=vol.Schema({}),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_REFRESH,
        _service_call_adapter(async_handle_refresh),
        schema=REFRESH_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )


__all__ = ["async_register_services", "async_resolve_device"]
