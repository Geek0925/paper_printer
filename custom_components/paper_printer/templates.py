"""内置模板：加载 index、渲染成 1bpp 位图。

模板 JSON 由 APK（res/layout + drawable）逆向导出，坐标单位为 dp，
画布宽 360dp；渲染时按 `print_width_px / 360` 缩放。
"""

from __future__ import annotations

import json
import logging
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from .imaging import get_font, wrap_text
from .protocol import Bitmap

_LOGGER = logging.getLogger(__name__)

PACKAGE_DIR = Path(__file__).parent
TEMPLATE_DIR = PACKAGE_DIR / "templates"
IMAGE_DIR = PACKAGE_DIR / "images"
INDEX_FILE = PACKAGE_DIR / "templates_index.json"

SUPERSAMPLE = 3


@lru_cache(maxsize=1)
def index() -> dict[str, Any]:
    with open(INDEX_FILE, encoding="utf-8") as handle:
        return json.load(handle)


@lru_cache(maxsize=256)
def load(template_id: str) -> dict[str, Any] | None:
    safe = template_id.replace("..", "").strip("/")
    family, _, number = safe.partition(".")
    candidates = []
    if family and number:
        candidates.append(TEMPLATE_DIR / family / f"{family}_{number}.json")
    candidates.append(TEMPLATE_DIR / f"{safe}.json")
    for item in index().get("templates", []):
        if item.get("id") == safe:
            candidates.append(PACKAGE_DIR / item["path"])
    for path in candidates:
        if path.is_file():
            with open(path, encoding="utf-8") as handle:
                return json.load(handle)
    return None


def list_templates() -> list[dict[str, Any]]:
    result = []
    for item in index().get("templates", []):
        tpl = load(item["id"])
        result.append(
            {
                "id": item["id"],
                "name": item.get("name", item["id"]),
                "family": item.get("family"),
                "fields": (tpl or {}).get("fields", []),
            }
        )
    return result


FAMILY_ALIASES = {"待办": "backlog", "便签": "shortnote", "标签": "label", "课表": "timetable"}
_FAMILY_WORDS = (
    ("待办", "backlog"),
    ("便签", "shortnote"),
    ("便条", "shortnote"),
    ("标签", "label"),
    ("课表", "timetable"),
    ("课程表", "timetable"),
)


def _norm_name(text: object) -> str:
    return re.sub(r"[\s·•\-_/（）()]+", "", str(text)).lower()


def _family_from_text(text: str) -> str | None:
    for word, family in _FAMILY_WORDS:
        if word in text:
            return family
    return None


@lru_cache(maxsize=1)
def _ref_index() -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    ids: dict[str, str] = {}
    names: dict[str, str] = {}
    norms: dict[str, str] = {}
    for item in index().get("templates", []):
        tid = item["id"]
        name = item.get("name") or tid
        ids[tid] = tid
        names[name] = tid
        norms.setdefault(_norm_name(name), tid)
        norms.setdefault(_norm_name(name.split("·")[0]), tid)
    return ids, names, norms


def resolve_ref(ref: object) -> str | None:
    """把「模板 ID / 中文名 / 待办3」解析成模板 ID。"""
    if not ref:
        return None
    text = str(ref).strip()
    ids, names, norms = _ref_index()
    if text in ids:
        return text
    if text in names:
        return names[text]
    norm = _norm_name(text)
    if norm in norms:
        return norms[norm]
    match = re.match(r"^(.+?)\s*(\d+)$", text)
    if match:
        family = _family_from_text(match.group(1)) or FAMILY_ALIASES.get(match.group(1).strip())
        if family:
            candidate = f"{family}.{int(match.group(2))}"
            if candidate in ids:
                return candidate
    return None


def template_choices() -> list[dict[str, str]]:
    """供下拉框使用的中文模板清单。"""
    return [
        {"id": item["id"], "name": item.get("name") or item["id"], "family": item.get("family", "")}
        for item in index().get("templates", [])
    ]


def default_values(template: dict[str, Any]) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for field in template.get("fields", []):
        if "sample" in field:
            values[field["key"]] = field["sample"]
    return values


def _asset(rel: str | None) -> Image.Image | None:
    if not rel:
        return None
    rel = rel.replace("\\", "/")
    if rel.startswith("images/"):
        rel = rel[len("images/") :]
    path = IMAGE_DIR / rel
    if not path.is_file():
        _LOGGER.debug("模板素材缺失: %s", path)
        return None
    return Image.open(path).convert("RGBA")


def _draw_text_aligned(
    draw: ImageDraw.ImageDraw,
    text: str,
    font,
    x: float,
    y: float,
    max_width: float,
    align: str,
) -> None:
    if not text:
        return
    text_width = draw.textlength(text, font=font)
    if align == "center":
        x += (max_width - text_width) / 2
    elif align == "right":
        x += max_width - text_width
    draw.text((x, y), text, font=font, fill=0)


def _canvas_height(template: dict[str, Any], values: dict[str, Any], label_h_mm: float) -> float:
    canvas = template.get("canvas", {})
    cw_dp = float(canvas.get("width", 360))
    height = canvas.get("height")
    if height == "fill_label":
        return (label_h_mm - 4) * float(canvas.get("dp_per_mm", 7.5))
    if height == "aspect":
        for block in template.get("blocks", []):
            if block.get("type") == "image" and block.get("natural"):
                nh, nw = block["natural"][1], block["natural"][0]
                return cw_dp * nh / nw
        return 200.0
    if height == "auto":
        total = 0.0
        for block in template.get("blocks", []):
            if block.get("type") == "image" and block.get("h") == "aspect" and block.get("natural"):
                nh, nw = block["natural"][1], block["natural"][0]
                total += cw_dp * nh / nw + block.get("margin_top", 0) + block.get("margin_bottom", 0)
            elif block.get("type") == "text_list":
                lines = values.get(block.get("key")) or [""]
                style = block.get("style", {})
                row = block.get("row", {})
                row_h = int(1.25 * style.get("size", 18)) + 5
                total += block.get("margin_top", 0) + len(lines) * (row_h + row.get("margin_top", 0))
        return max(total, 40.0)
    if isinstance(height, (int, float)):
        return float(height)
    return 200.0


def render(
    template: dict[str, Any] | str,
    values: dict[str, Any] | None = None,
    *,
    width: int = 384,
    label_height_mm: float = 30.0,
    font_path: str | None = None,
) -> Bitmap:
    """模板 + 字段值 → 1bpp 位图。"""
    if isinstance(template, str):
        loaded = load(template)
        if loaded is None:
            raise ValueError(f"模板不存在: {template}")
        template = loaded
    values = values or default_values(template)
    canvas = template.get("canvas", {})
    cw_dp = float(canvas.get("width", 360))
    target_w = int(width)
    if target_w % 8:
        target_w += 8 - target_w % 8
    scale = (target_w * SUPERSAMPLE) / cw_dp

    ch_dp = _canvas_height(template, values, label_height_mm)
    page_w = target_w * SUPERSAMPLE
    page_h = max(1, int(ch_dp * scale))
    page = Image.new("RGBA", (page_w, page_h), (255, 255, 255, 255))
    draw = ImageDraw.Draw(page)

    cursor_y = 0.0
    for block in sorted(template.get("blocks", []), key=lambda b: b.get("z", 0)):
        btype = block.get("type")
        if btype == "image":
            image = _asset(block.get("src"))
            if image is None:
                continue
            if block.get("h") == "fill":
                image = image.resize((page_w, page_h), Image.LANCZOS)
                page.alpha_composite(image, (0, 0))
                continue
            if block.get("box"):
                box = block["box"]
                w_px = int(box.get("w", 0) * scale) or page_w
                h_px = int(box.get("h", 0) * scale) or w_px
                if box.get("y") == "center":
                    y_px = int((page_h - h_px) / 2)
                else:
                    y_px = int(box.get("top", 0) * scale)
                x_px = int(box.get("left", 0) * scale)
                if box.get("right") and not box.get("w"):
                    w_px = page_w - x_px - int(box["right"] * scale)
                if block.get("role") == "icon":
                    for field in template.get("fields", []):
                        if field.get("key") == block.get("key") or field.get("key") == "icon":
                            override = values.get(field["key"])
                            if isinstance(override, str) and override.startswith("images/"):
                                image = _asset(override) or image
                image = image.resize((max(1, w_px), max(1, h_px)), Image.LANCZOS)
                page.alpha_composite(image, (max(0, x_px), max(0, y_px)))
                continue
            # 竖向堆叠
            natural = block.get("natural") or [image.width, image.height]
            nh, nw = natural[1], natural[0]
            h_px = int(page_w * nh / max(1, nw))
            cursor_y += block.get("margin_top", 0) * scale
            image = image.resize((page_w, max(1, h_px)), Image.LANCZOS)
            page.alpha_composite(image, (0, int(cursor_y)))
            cursor_y += h_px + block.get("margin_bottom", 0) * scale

        elif btype == "text":
            box = block.get("box", {})
            style = block.get("style", {})
            text = values.get(block.get("key"), block.get("text", ""))
            text = "" if text is None else str(text)
            font = get_font(int(style.get("size", 20) * scale), font_path)
            left = box.get("left", 0) * scale
            right = box.get("right", 0) * scale
            max_w = page_w - left - right
            rows = wrap_text(text, font, max_w, draw) if text else [""]
            line_h = int(style.get("size", 20) * 1.2 * scale)
            total_h = len(rows) * line_h
            if box.get("valign") == "center":
                y = (page_h - total_h) / 2
            elif box.get("valign") == "bottom":
                y = page_h - total_h - box.get("bottom", 0) * scale
            else:
                y = box.get("top", 0) * scale
            align = style.get("align", "left")
            for row in rows:
                _draw_text_aligned(draw, row, font, left, y, max_w, align)
                y += line_h

        elif btype == "text_list":
            style = block.get("style", {})
            row = block.get("row", {})
            lines = values.get(block.get("key")) or [""]
            size_px = int(style.get("size", 20) * scale)
            font = get_font(size_px, font_path)
            row_h = int(1.25 * style.get("size", 20)) + 5
            underline = _asset(row.get("underline")) if row.get("underline") else None
            cursor_y += block.get("margin_top", 0) * scale
            pad_left = row.get("pad_left", 0) * scale
            pad_right = row.get("pad_right", 0) * scale
            text_pad = row.get("text_pad_left", 0) * scale
            for line in lines:
                cursor_y += row.get("margin_top", 0) * scale
                if underline is not None and row.get("underline_natural"):
                    uw = int(page_w - pad_left - pad_right)
                    uh = int(uw * row["underline_natural"][1] / max(1, row["underline_natural"][0]))
                    ul = underline.resize((max(1, uw), max(1, uh)), Image.LANCZOS)
                    page.alpha_composite(ul, (int(pad_left), int(cursor_y + row_h * scale - uh)))
                ty = cursor_y + (row_h * scale - size_px * 1.15) / 2.0
                draw.text((pad_left + text_pad, ty), str(line), font=font, fill=0)
                cursor_y += row_h * scale

        elif btype == "text_grid":
            box = block.get("box", {})
            cell = block.get("cell", {})
            style = block.get("style", {})
            cells = values.get(block.get("key")) or []
            cols = 7
            for field in template.get("fields", []):
                if field.get("key") == block.get("key"):
                    cols = int(field.get("cols", 7))
            font = get_font(int(style.get("size", 14) * scale), font_path)
            x0 = box.get("left", 0) * scale
            y0 = box.get("top", 0) * scale
            cw_px = cell.get("w", 40) * scale
            ch_px = cell.get("h", 24) * scale
            for idx, cell_text in enumerate(cells):
                gx = x0 + (idx % cols) * cw_px * 1.2
                gy = y0 + (idx // cols) * ch_px * 1.6
                _draw_text_aligned(draw, str(cell_text), font, gx, gy, cw_px, "center")
        else:
            _LOGGER.debug("未支持的模板块类型: %s", btype)

    page = page.convert("L").resize((target_w, max(1, page_h // SUPERSAMPLE)), Image.LANCZOS)
    from .imaging import binarize

    return binarize(page.tobytes(), target_w, page.height)


__all__ = ["index", "load", "list_templates", "default_values", "render"]
