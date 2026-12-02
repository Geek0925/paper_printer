"""用最小 Home Assistant 桩做导入自检（不启动 HA，只验证模块可导入）。

运行: python tests/stub_import_check.py
"""

from __future__ import annotations

import importlib
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class _DummyMeta(type):
    def __getattr__(cls, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return type(name, (_Dummy,), {})


class _Dummy(metaclass=_DummyMeta):
    def __init__(self, *args, **kwargs) -> None:
        pass

    @classmethod
    def __class_getitem__(cls, item):
        return cls

    def __init_subclass__(cls, **kwargs) -> None:
        super().__init_subclass__()

    def __getattr__(self, name):
        return _Dummy()

    def __call__(self, *args, **kwargs):
        return _Dummy()

    def __getitem__(self, item):
        return _Dummy()

    def __iter__(self):
        return iter(())


class _DummyModule(types.ModuleType):
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        submodule = sys.modules.get(f"{self.__name__}.{name}")
        if submodule is not None:
            return submodule
        value = type(name, (_Dummy,), {})
        setattr(self, name, value)
        return value


def _module(name: str) -> types.ModuleType:
    mod = sys.modules.get(name)
    if mod is None:
        mod = _DummyModule(name)
        mod.__path__ = []  # type: ignore[attr-defined]
        sys.modules[name] = mod
    return mod


STUB_ROOTS = (
    "homeassistant",
    "homeassistant.core",
    "homeassistant.config_entries",
    "homeassistant.const",
    "homeassistant.exceptions",
    "homeassistant.data_entry_flow",
    "homeassistant.components",
    "homeassistant.components.bluetooth",
    "homeassistant.components.sensor",
    "homeassistant.components.button",
    "homeassistant.helpers",
    "homeassistant.helpers.device_registry",
    "homeassistant.helpers.entity_platform",
    "homeassistant.helpers.update_coordinator",
    "homeassistant.helpers.aiohttp_client",
    "homeassistant.helpers.selector",
    "voluptuous",
    "bleak",
    "bleak.exc",
    "bleak_retry_connector",
    "segno",
)


def main() -> int:
    for name in STUB_ROOTS:
        _module(name)

    package = types.ModuleType("paper_printer")
    package.__path__ = [str(ROOT / "custom_components" / "paper_printer")]
    sys.modules["paper_printer"] = package

    modules = [
        "const",
        "protocol",
        "profiles",
        "imaging",
        "templates",
        "transport",
        "device",
        "coordinator",
        "config_flow",
        "services",
        "sensor",
        "button",
        "diagnostics",
        "__init__",
    ]
    failed = 0
    for name in modules:
        try:
            importlib.import_module(f"paper_printer.{name}")
            print(f"PASS import {name}")
        except Exception as err:  # noqa: BLE001
            failed += 1
            print(f"FAIL import {name}: {type(err).__name__}: {err}")
    print()
    print("导入自检通过" if not failed else f"{failed} 个模块导入失败")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
