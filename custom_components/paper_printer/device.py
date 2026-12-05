"""设备编排层：串行队列 + 文本/图片/模板/二维码。"""

from __future__ import annotations

import asyncio
import io
import logging
import time
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant

from .const import (
    DEFAULT_ENERGY,
    DEFAULT_LABEL_HEIGHT_MM,
    DEFAULT_QUALITY,
    DEFAULT_TIMEOUT,
    MODE_IMAGE,
    MODE_LABEL,
    MODE_TEXT,
)
from .imaging import image_to_bitmap, open_image, render_text
from .profiles import PrinterProfile
from .protocol import Bitmap, PrinterState
from .templates import (
    default_values,
    load as load_template,
    render as render_template,
    resolve_ref,
)
from .transport import PrinterError, PrinterTransport

_LOGGER = logging.getLogger(__name__)


class PaperPrinterDevice:
    """一台打印机 = 一个串行作业队列。"""

    def __init__(
        self,
        hass: HomeAssistant,
        address: str,
        name: str,
        profile: PrinterProfile,
        options: dict[str, Any] | None = None,
    ) -> None:
        options = options or {}
        self.hass = hass
        self.address = address
        self.name = name
        self.profile = profile
        self.quality = int(options.get("quality", DEFAULT_QUALITY))
        self.energy = int(options.get("energy", DEFAULT_ENERGY))
        self.font_path = options.get("font_path") or None
        self.label_height_mm = float(options.get("label_height", DEFAULT_LABEL_HEIGHT_MM))
        self.transport = PrinterTransport(
            hass,
            address,
            name,
            profile,
            chunk_size=options.get("chunk_size"),
            interval_ms=options.get("interval_ms"),
        )
        self._lock = asyncio.Lock()
        self._state = PrinterState()
        self._last_used = 0.0
        # 最后一次成功与设备通信的墙钟时间（用于判断「离线」，因为作业后会自动断连）
        self.last_seen: float = 0.0

    @property
    def state(self) -> PrinterState:
        return self._state

    @property
    def width(self) -> int:
        return self.profile.paper_width

    async def _run(self, bitmaps: list[Bitmap], *, mode: int, timeout: float, label: bool = False) -> PrinterState:
        async with self._lock:
            started = time.monotonic()
            state = await self.transport.async_print(
                bitmaps,
                mode=mode,
                quality=self.quality,
                energy=self.energy,
                paper_units=self.profile.paper_units,
                paper_num=self.profile.paper_num,
                timeout=timeout,
                label=label,
            )
            self._state = state
            self._last_used = time.monotonic()
            self.last_seen = time.time()
            _LOGGER.debug(
                "%s 打印结束 %.1fs, 状态=%s 电量=%s",
                self.address,
                self._last_used - started,
                state.status,
                state.battery,
            )
            if state.has_error:
                problems = []
                if state.no_paper:
                    problems.append("缺纸")
                if state.cover_open:
                    problems.append("纸仓打开")
                if state.too_hot:
                    problems.append("过热")
                raise PrinterError("打印异常: " + "/".join(problems) + f" (status=0x{state.status:02x})")
            return state

    async def async_print_text(
        self,
        text: str,
        *,
        font_size: int = 24,
        align: str = "left",
        mode: int = MODE_TEXT,
        timeout: float = 90.0,
    ) -> PrinterState:
        bitmap = render_text(
            text,
            self.width,
            font_size=font_size,
            align=align,
            font_path=self.font_path,
        )
        return await self._run([bitmap], mode=mode, timeout=timeout)

    async def async_print_image(
        self,
        source: bytes | str | Path,
        *,
        dither: bool = False,
        max_height: int | None = None,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> PrinterState:
        image = open_image(source)
        bitmap = image_to_bitmap(
            image, self.width, dither=dither, max_height=max_height
        )
        return await self._run([bitmap], mode=MODE_IMAGE, timeout=timeout)

    async def async_print_template(
        self,
        template_id: str,
        values: dict[str, Any] | None = None,
        *,
        label_height_mm: float | None = None,
        mode: int | None = None,
        timeout: float = 120.0,
    ) -> PrinterState:
        resolved = resolve_ref(template_id)
        template = load_template(resolved) if resolved else None
        if template is None:
            raise ValueError(f"模板不存在: {template_id}（可填模板 ID 或中文名，如「待办清单 · 样式1」）")
        if not values:
            values = default_values(template)
        bitmap = render_template(
            template,
            values,
            width=self.width,
            label_height_mm=label_height_mm or self.label_height_mm,
            font_path=self.font_path,
        )
        if mode is None:
            # 标签族 v1 仍走图像模式：标签分支（AC/A6 定位）未经真机验证
            mode = MODE_IMAGE
        label = mode == MODE_LABEL
        return await self._run([bitmap], mode=mode, timeout=timeout, label=label)

    async def async_print_qr(
        self,
        data: str,
        *,
        scale: int = 8,
        border: int = 2,
        timeout: float = 60.0,
    ) -> PrinterState:
        import segno

        buffer = io.BytesIO()
        segno.make(data, error="m").save(buffer, kind="png", scale=scale, border=border)
        buffer.seek(0)
        image = open_image(buffer.getvalue())
        if image.width < 64:
            image = image.resize((64, 64))
        bitmap = image_to_bitmap(image, self.width, dither=False)
        return await self._run([bitmap], mode=MODE_IMAGE, timeout=timeout)

    async def async_feed(self, units: int = 25) -> None:
        async with self._lock:
            await self.transport.async_feed(units)

    async def async_refresh_state(self) -> PrinterState:
        async with self._lock:
            self._state = await self.transport.async_refresh_state()
            self.last_seen = time.time()
            return self._state

    async def async_shutdown(self) -> None:
        async with self._lock:
            await self.transport.async_disconnect()


__all__ = ["PaperPrinterDevice"]
