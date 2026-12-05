"""机型参数表（按广播名最长前缀匹配）。

数据来源：PrintModelUtils.java（187 条机型）经脚本解码，节选见 docs/protocol.md §12。
未识别的机型回退到 384 dots / 200dpi / MTU 180 / 4ms。
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from .const import DEFAULT_DPI, DEFAULT_EMPTY_MTU, DEFAULT_WIDTH


@dataclass(frozen=True)
class PrinterProfile:
    model: str
    paper_width: int = DEFAULT_WIDTH
    dpi: int = DEFAULT_DPI
    img_mtu: int = 180
    interval_ms: int = 4
    paper_num: int = 2
    new_format: bool = False
    spp_only: bool = False
    can_print_label: bool = True
    # A3 回包第 3 字节是 0.1V 电池电压（X6 实测：充满 0x29=4.1V，放电 0x26=3.8V）
    battery_voltage: bool = False

    @property
    def paper_units(self) -> int:
        return 48 if self.dpi <= 200 else 72

    def with_overrides(self, **kwargs: object) -> "PrinterProfile":
        clean = {k: v for k, v in kwargs.items() if v is not None}
        return replace(self, **clean) if clean else self


def _p(model: str, width: int = 384, dpi: int = 200, mtu: int = 180, interval: int = 4, paper_num: int = 2, **kw: object) -> PrinterProfile:
    return PrinterProfile(
        model=model,
        paper_width=width,
        dpi=dpi,
        img_mtu=mtu,
        interval_ms=interval,
        paper_num=paper_num,
        **kw,  # type: ignore[arg-type]
    )


# 可被 BLE(bleak) 驱动、且走 51 78 光栅路径的机型（architecture.md §2.3）
PROFILES: tuple[PrinterProfile, ...] = (
    _p("S5A"),
    _p("S9A"),
    _p("DY33A", mtu=183),
    _p("YMS-BT01"),
    _p("WJ-HOT-PRT"),
    _p("RS9000"),
    _p("wts07"),
    _p("SeznikNeo"),
    _p("CP01"),
    _p("JRX01"),
    _p("QDX01"),
    _p("IprintIt"),
    _p("XW001"),
    _p("XW003"),
    _p("JX001"),
    _p("M01"),
    _p("AN01"),
    _p("LY01"),
    _p("LY02"),
    _p("LY03"),
    _p("LY05"),
    _p("AI01"),
    _p("PR07"),
    _p("PR02"),
    _p("P10"),
    _p("58P5", mtu=123, interval=6),
    _p("WL01"),
    _p("P5AI"),
    _p("X5"),
    _p("X7"),
    _p("S101"),
    _p("S102"),
    _p("X1"),
    _p("X6", battery_voltage=True),
    _p("LP6"),
    _p("S01"),
    _p("PR30"),
    _p("PR35"),
    _p("LT01"),
    _p("M2"),
    _p("ZHHC"),
    # 常见 384 宽机型
    _p("DT1-R"),
    _p("D1"),
    _p("GB01", mtu=63, interval=6, paper_num=4),
    _p("A2"),
    _p("A3", paper_num=3),
    _p("0019B-C"),
    _p("0019B-D"),
    _p("M02"),
    _p("S5"),
    # 宽幅机型
    _p("D100", width=864),
    _p("DL_X7", width=864, mtu=512),
    _p("A43", width=1600, mtu=300),
    _p("A41II", width=1648, mtu=183),
    _p("A41III", width=1648, dpi=300, mtu=183),
    _p("A4300", width=2400, dpi=300, mtu=512, interval=2),
    # 90 dots 窄机型
    _p("L1", width=90),
    # 经典蓝牙 SPP 专有（BLE 不可驱动，配置时拒绝）
    _p("LY10", spp_only=True, new_format=True),
    _p("LY11", spp_only=True, new_format=True),
    _p("JXM800", spp_only=True, new_format=True),
)

# 最长前缀优先
_SORTED = tuple(sorted(PROFILES, key=lambda p: len(p.model), reverse=True))

FALLBACK_PROFILE = PrinterProfile(model="Unknown")


def normalize_name(name: str | None) -> str:
    return (name or "").strip().upper()


def find_profile(name: str | None) -> PrinterProfile:
    """按广播名做最长前缀匹配（App 用 startsWith）。"""
    haystack = normalize_name(name)
    if not haystack:
        return FALLBACK_PROFILE
    for profile in _SORTED:
        if haystack.startswith(profile.model.upper()):
            return profile
    return FALLBACK_PROFILE


def profile_names() -> list[str]:
    return [p.model for p in PROFILES]


def resolve_profile(
    model: str | None,
    advertised_name: str | None = None,
    *,
    paper_width: int | None = None,
    quality: int | None = None,
) -> PrinterProfile:
    profile = find_profile(model or advertised_name)
    if profile is FALLBACK_PROFILE and model:
        profile = PrinterProfile(model=model)
    return profile.with_overrides(paper_width=paper_width)


__all__ = [
    "PrinterProfile",
    "PROFILES",
    "FALLBACK_PROFILE",
    "find_profile",
    "resolve_profile",
    "profile_names",
    "DEFAULT_EMPTY_MTU",
]
