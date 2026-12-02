"""图像 → 1bpp 位图（复刻 APK 的 format_K_threshold）。"""

from __future__ import annotations

import io
import logging
import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .protocol import Bitmap

_LOGGER = logging.getLogger(__name__)

# 常见中文字体路径（HA OS / Debian / Windows）
FONT_CANDIDATES = (
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "/System/Library/Fonts/PingFang.ttc",
)

_font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}


def resolve_font_path(font_path: str | None = None) -> str | None:
    if font_path and os.path.isfile(font_path):
        return font_path
    for candidate in FONT_CANDIDATES:
        if os.path.isfile(candidate):
            return candidate
    return None


def get_font(size: int, font_path: str | None = None) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    size = max(6, int(size))
    key = (font_path or "", size)
    if key in _font_cache:
        return _font_cache[key]
    path = resolve_font_path(font_path)
    if path:
        try:
            font = ImageFont.truetype(path, size)
            _font_cache[key] = font
            return font
        except OSError:  # pragma: no cover - 字体损坏
            _LOGGER.warning("字体加载失败: %s", path)
    return ImageFont.load_default()


def binarize(gray: bytes | bytearray, width: int, height: int) -> Bitmap:
    """复刻 format_K_threshold（PrintDataUtils.java:455）:

    t = mean - 13; v == 0 -> 黑; v <= t -> 黑; 否则白
    """
    if len(gray) < width * height:
        raise ValueError("灰度数据长度不足")
    total = sum(gray[: width * height])
    threshold = (total // height // width) - 13
    data = bytearray(width * height)
    for i in range(width * height):
        value = gray[i]
        data[i] = 1 if (value == 0 or value <= threshold) else 0
    return Bitmap(width=width, height=height, data=data)


def image_to_bitmap(
    image: Image.Image,
    width: int,
    *,
    dither: bool = False,
    max_height: int | None = None,
) -> Bitmap:
    """把任意图片缩放到给定打印宽度并转成 1bpp。"""
    width = int(width)
    if width % 8:
        width += 8 - width % 8
    image = image.convert("RGBA")
    ratio = width / image.width
    height = max(1, int(image.height * ratio))
    if max_height and height > max_height:
        height = int(max_height)
        width2 = int(image.width * (height / image.height))
        width2 = max(8, width2 + (8 - width2 % 8) % 8)
        image = image.resize((width2, height), Image.LANCZOS)
        width = width2
    else:
        image = image.resize((width, height), Image.LANCZOS)

    # 透明底合成到白底
    background = Image.new("RGBA", image.size, (255, 255, 255, 255))
    background.alpha_composite(image)
    gray_img = background.convert("L")

    if dither:
        one_bit = gray_img.convert("1", dither=Image.Dither.FLOYDSTEINBERG)
        pixels = one_bit.tobytes()
        data = bytearray(1 if b == 0 else 0 for b in pixels)
        return Bitmap(width=width, height=height, data=data)

    return binarize(gray_img.tobytes(), width, height)


def open_image(data: bytes | str | Path | io.BytesIO) -> Image.Image:
    if isinstance(data, (str, Path)):
        with open(data, "rb") as handle:
            return Image.open(handle).convert("RGBA")
    if isinstance(data, io.BytesIO):
        return Image.open(data).convert("RGBA")
    return Image.open(io.BytesIO(data)).convert("RGBA")


def wrap_text(
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: float,
    draw: ImageDraw.ImageDraw,
) -> list[str]:
    lines: list[str] = []
    for paragraph in str(text).split("\n"):
        if not paragraph:
            lines.append("")
            continue
        current = ""
        for char in paragraph:
            if draw.textlength(current + char, font=font) <= max_width:
                current += char
            else:
                if current:
                    lines.append(current)
                current = char
        if current:
            lines.append(current)
    return lines or [""]


def render_text(
    text: str,
    width: int,
    *,
    font_size: int = 24,
    align: str = "left",
    line_spacing: float = 1.25,
    margin: int = 8,
    font_path: str | None = None,
    supersample: int = 2,
) -> Bitmap:
    """把文本渲染成 1bpp 位图。"""
    width = int(width)
    if width % 8:
        width += 8 - width % 8
    scale = supersample
    canvas_w = width * scale
    font = get_font(int(font_size * scale), font_path)
    probe = Image.new("L", (canvas_w, 10), 255)
    probe_draw = ImageDraw.Draw(probe)
    usable = canvas_w - margin * 2 * scale
    lines = wrap_text(text, font, usable, probe_draw)

    ascent, descent = font.getmetrics() if hasattr(font, "getmetrics") else (int(font_size * scale), 0)
    line_height = int((ascent + descent) * line_spacing)
    height = max(1, len(lines) * line_height + margin * 2 * scale)

    page = Image.new("L", (canvas_w, height), 255)
    draw = ImageDraw.Draw(page)
    y = margin * scale
    for line in lines:
        text_w = draw.textlength(line, font=font)
        if align == "center":
            x = (canvas_w - text_w) / 2
        elif align == "right":
            x = canvas_w - margin * scale - text_w
        else:
            x = margin * scale
        draw.text((x, y), line, font=font, fill=0)
        y += line_height

    page = page.resize((width, max(1, height // scale)), Image.LANCZOS)
    return binarize(page.tobytes(), width, page.height)


def blank_bitmap(width: int, height: int, fill_white: bool = True) -> Bitmap:
    width = width + (8 - width % 8) % 8
    value = 0 if fill_white else 1
    return Bitmap(width=width, height=max(1, height), data=bytearray([value]) * (width * height))


def concat_vertical(bitmaps: list[Bitmap], width: int) -> Bitmap:
    width = width + (8 - width % 8) % 8
    total = sum(b.height for b in bitmaps) or 1
    data = bytearray(width * total)
    offset = 0
    for bitmap in bitmaps:
        for y in range(bitmap.height):
            src = bitmap.data[y * bitmap.width : (y + 1) * bitmap.width]
            row = bytearray(width)
            row[: min(width, bitmap.width)] = src[:width]
            data[(offset + y) * width : (offset + y + 1) * width] = row
        offset += bitmap.height
    return Bitmap(width=width, height=total, data=data)


__all__ = [
    "binarize",
    "image_to_bitmap",
    "open_image",
    "render_text",
    "wrap_text",
    "get_font",
    "resolve_font_path",
    "blank_bitmap",
    "concat_vertical",
    "ImageOps",
]
