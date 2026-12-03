"""配置流程：扫描发现 + 手动 MAC。"""

from __future__ import annotations

import logging
import re
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .const import (
    CONF_CHUNK_SIZE,
    CONF_DEFAULT_TEMPLATE,
    CONF_ENERGY,
    CONF_FONT_PATH,
    CONF_LABEL_HEIGHT,
    CONF_MODEL,
    CONF_NAME,
    CONF_PAPER_WIDTH,
    CONF_QUALITY,
    DEFAULT_LABEL_HEIGHT_MM,
    DEFAULT_QUALITY,
    DEFAULT_WIDTH,
    DOMAIN,
)
from .device import PaperPrinterDevice
from .profiles import find_profile, profile_names, resolve_profile
from .templates import list_templates

_LOGGER = logging.getLogger(__name__)

ADDRESS_RE = re.compile(r"^([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$")

MODEL_CHOICES = ["auto"] + profile_names()

SCAN_ALL = "__all__"
SCAN_MATCHED = "__matched__"
SCAN_RESCAN = "__rescan__"
SCAN_MANUAL = "__manual__"


def _normalize_address(address: str) -> str:
    return address.strip().upper().replace("-", ":")


def _default_name(address: str) -> str:
    return f"热敏打印机 {address[-5:].replace(':', '')}"


def _known_model(name: str | None) -> str:
    profile = find_profile(name)
    return profile.model if profile.model != "Unknown" else "auto"


class PaperPrinterConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._address: str | None = None
        self._discovered_name: str = ""
        self._discovered_model: str = "auto"
        self._scan_devices: dict[str, BluetoothServiceInfoBleak] = {}
        self._show_all = False

    # ------------------------------------------------------------------
    # 入口：扫描 / 手动
    # ------------------------------------------------------------------
    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        # 打开集成即扫描周边设备；手动 MAC 作为列表底部的选项
        return await self.async_step_scan()

    # ------------------------------------------------------------------
    # 扫描周边蓝牙设备
    # ------------------------------------------------------------------
    async def async_step_scan(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            selected = str(user_input["device"])
            if selected == SCAN_MANUAL:
                return await self.async_step_manual()
            if selected == SCAN_RESCAN:
                return await self.async_step_scan()
            if selected == SCAN_ALL:
                self._show_all = True
                return await self.async_step_scan()
            if selected == SCAN_MATCHED:
                self._show_all = False
                return await self.async_step_scan()
            info = self._scan_devices.get(selected)
            if info is None:
                errors["base"] = "device_not_found"
            else:
                return await self._async_create_from_device(info)

        infos = self._scan_infos()
        matched: list[BluetoothServiceInfoBleak] = []
        unmatched: list[BluetoothServiceInfoBleak] = []
        for info in infos:
            name = (info.name or "").strip()
            if not name:
                continue
            if _known_model(name) != "auto":
                matched.append(info)
            else:
                unmatched.append(info)

        # 没匹配到已知机型时，自动列出未识别设备，避免“列表永远为空”
        show_unmatched = self._show_all or not matched
        visible = matched + (unmatched if show_unmatched else [])
        visible.sort(key=lambda i: (-(i.rssi or -127), (i.name or "").upper()))

        self._scan_devices = {info.address: info for info in visible}
        options: list[SelectOptionDict] = []
        for info in visible:
            model = _known_model(info.name)
            options.append(
                SelectOptionDict(
                    value=info.address,
                    label=(
                        f"{info.name} · {model if model != 'auto' else '未识别机型'} · "
                        f"{info.address} · {info.rssi} dBm"
                    ),
                )
            )

        options.append(SelectOptionDict(value=SCAN_RESCAN, label="重新扫描"))
        if visible and not show_unmatched and unmatched:
            options.append(
                SelectOptionDict(value=SCAN_ALL, label=f"显示全部蓝牙设备（另有 {len(unmatched)} 台未识别）")
            )
        elif visible and self._show_all and matched:
            options.append(SelectOptionDict(value=SCAN_MATCHED, label="只显示已识别机型"))
        options.append(SelectOptionDict(value=SCAN_MANUAL, label="手动输入 MAC 地址"))

        return self.async_show_form(
            step_id="scan",
            data_schema=vol.Schema(
                {
                    vol.Required("device"): SelectSelector(
                        SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
                    )
                }
            ),
            description_placeholders={"count": str(len(visible))},
            errors=errors,
        )

    def _scan_infos(self) -> list[BluetoothServiceInfoBleak]:
        infos = list(bluetooth.async_discovered_service_info(self.hass, connectable=True))
        seen = {info.address for info in infos}
        for info in bluetooth.async_discovered_service_info(self.hass, connectable=False):
            if info.address not in seen:
                infos.append(info)
        return infos

    def _address_taken(self, address: str) -> bool:
        return any(
            str(entry.data.get(CONF_ADDRESS, "")).upper() == address
            for entry in self.hass.config_entries.async_entries(DOMAIN)
        )

    async def _async_create_from_device(self, info: BluetoothServiceInfoBleak) -> FlowResult:
        address = _normalize_address(info.address)
        if self._address_taken(address):
            return self.async_abort(reason="already_configured")
        await self.async_set_unique_id(address)
        self._abort_if_unique_id_configured()
        model = _known_model(info.name)
        profile = resolve_profile(None if model == "auto" else model, info.name)
        name = (info.name or "").strip() or _default_name(address)
        return self.async_create_entry(
            title=name,
            data={
                CONF_ADDRESS: address,
                CONF_NAME: name,
                CONF_MODEL: model,
                CONF_PAPER_WIDTH: profile.paper_width,
            },
            options={CONF_QUALITY: DEFAULT_QUALITY},
        )

    # ------------------------------------------------------------------
    # 手动输入 MAC
    # ------------------------------------------------------------------
    async def async_step_manual(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            address = _normalize_address(str(user_input[CONF_ADDRESS]))
            if not ADDRESS_RE.match(address):
                errors["base"] = "invalid_address"
            else:
                await self.async_set_unique_id(address)
                self._abort_if_unique_id_configured()
                model = user_input.get(CONF_MODEL) or "auto"
                profile = resolve_profile(
                    None if model == "auto" else model,
                    None,
                    paper_width=user_input.get(CONF_PAPER_WIDTH),
                )
                if user_input.get("test_connection", True):
                    ok = await self._async_test(address, user_input.get(CONF_NAME) or address, profile)
                    if not ok:
                        errors["base"] = "cannot_connect"
                if not errors:
                    name = user_input.get(CONF_NAME) or _default_name(address)
                    return self.async_create_entry(
                        title=name,
                        data={
                            CONF_ADDRESS: address,
                            CONF_NAME: name,
                            CONF_MODEL: model,
                            CONF_PAPER_WIDTH: profile.paper_width,
                        },
                        options={CONF_QUALITY: int(user_input.get(CONF_QUALITY, DEFAULT_QUALITY))},
                    )

        schema = vol.Schema(
            {
                vol.Required(CONF_ADDRESS): str,
                vol.Optional(CONF_NAME, default=""): str,
                vol.Optional(CONF_MODEL, default="auto"): vol.In(MODEL_CHOICES),
                vol.Optional(CONF_PAPER_WIDTH, default=DEFAULT_WIDTH): vol.All(int, vol.Range(min=8, max=4096)),
                vol.Optional(CONF_QUALITY, default=DEFAULT_QUALITY): vol.All(int, vol.Range(min=1, max=5)),
                vol.Optional("test_connection", default=True): bool,
            }
        )
        return self.async_show_form(step_id="manual", data_schema=schema, errors=errors)

    async def _async_test(self, address: str, name: str, profile) -> bool:
        device = PaperPrinterDevice(self.hass, address, name, profile)
        try:
            await device.transport.async_connect()
            return True
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("连接自检失败 %s: %s", address, err)
            return False
        finally:
            try:
                await device.transport.async_disconnect()
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------------
    # 蓝牙自动发现（广播匹配）
    # ------------------------------------------------------------------
    async def async_step_bluetooth(self, discovery_info: BluetoothServiceInfoBleak) -> FlowResult:
        address = _normalize_address(discovery_info.address)
        name = (discovery_info.name or "").strip()
        for entry in self.hass.config_entries.async_entries(DOMAIN):
            if str(entry.data.get(CONF_ADDRESS, "")).upper() == address:
                return self.async_abort(reason="already_configured")
        self._address = address
        self._discovered_name = name
        self._discovered_model = _known_model(self._discovered_name)
        await self.async_set_unique_id(self._address)
        self._abort_if_unique_id_configured()
        self.context["title_placeholders"] = {"name": self._discovered_name or self._address}
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        assert self._address
        profile = resolve_profile(
            None if self._discovered_model == "auto" else self._discovered_model,
            self._discovered_name,
        )
        if user_input is not None:
            return self.async_create_entry(
                title=user_input.get(CONF_NAME) or self._discovered_name or _default_name(self._address),
                data={
                    CONF_ADDRESS: self._address,
                    CONF_NAME: user_input.get(CONF_NAME) or self._discovered_name or _default_name(self._address),
                    CONF_MODEL: self._discovered_model,
                    CONF_PAPER_WIDTH: profile.paper_width,
                },
                options={CONF_QUALITY: DEFAULT_QUALITY},
            )
        return self.async_show_form(
            step_id="bluetooth_confirm",
            description_placeholders={
                "name": self._discovered_name or self._address,
                "address": self._address,
                "model": profile.model,
                "width": str(profile.paper_width),
            },
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_NAME,
                        default=self._discovered_name or _default_name(self._address),
                    ): str
                }
            ),
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry) -> config_entries.OptionsFlow:
        return PaperPrinterOptionsFlow(config_entry)


class PaperPrinterOptionsFlow(config_entries.OptionsFlow):
    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        self._entry = config_entry

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if user_input is not None:
            cleaned = {k: v for k, v in user_input.items() if v not in (None, "")}
            return self.async_create_entry(title="", data=cleaned)

        current = {**self._entry.data, **self._entry.options}
        template_ids = ["none"] + [t["id"] for t in list_templates()]
        schema = vol.Schema(
            {
                vol.Optional(CONF_QUALITY, default=int(current.get(CONF_QUALITY, DEFAULT_QUALITY))): vol.All(
                    int, vol.Range(min=1, max=5)
                ),
                vol.Optional(CONF_ENERGY, default=int(current.get(CONF_ENERGY, 0))): vol.All(
                    int, vol.Range(min=0, max=65535)
                ),
                vol.Optional(CONF_PAPER_WIDTH, default=int(current.get(CONF_PAPER_WIDTH, DEFAULT_WIDTH))): vol.All(
                    int, vol.Range(min=8, max=4096)
                ),
                vol.Optional(
                    CONF_LABEL_HEIGHT,
                    default=float(current.get(CONF_LABEL_HEIGHT, DEFAULT_LABEL_HEIGHT_MM)),
                ): vol.All(vol.Coerce(float), vol.Range(min=10, max=100)),
                vol.Optional(CONF_FONT_PATH, default=current.get(CONF_FONT_PATH, "")): str,
                vol.Optional(CONF_CHUNK_SIZE, default=int(current.get(CONF_CHUNK_SIZE, 0))): vol.All(
                    int, vol.Range(min=0, max=244)
                ),
                vol.Optional(
                    CONF_DEFAULT_TEMPLATE, default=current.get(CONF_DEFAULT_TEMPLATE, "none")
                ): vol.In(template_ids),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
