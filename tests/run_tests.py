"""纯离线自检：协议字节、位图编码、二值化、模板渲染。

不依赖 Home Assistant，可直接运行:
    python tests/run_tests.py
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG_DIR = ROOT / "custom_components" / "paper_printer"

package = types.ModuleType("paper_printer")
package.__path__ = [str(PKG_DIR)]
sys.modules["paper_printer"] = package

from paper_printer import imaging, profiles, protocol, templates  # noqa: E402

FAILED = 0


def check(name: str, actual, expected) -> None:
    global FAILED
    ok = actual == expected
    if not ok:
        FAILED += 1
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"\n  actual={actual!r}\n  expect={expected!r}"))


def hexb(value: str) -> bytes:
    return bytes.fromhex(value.replace(" ", ""))


def main() -> int:
    # --- CRC ---
    check("crc8 empty", protocol.crc8(b""), 0x00)
    check("crc8 0100", protocol.crc8(b"\x01\x00"), 0x15)
    check("crc8 31", protocol.crc8(b"1"), 0x97)

    # --- 常量帧（与 APK 字面量一致）---
    check("getDevState", protocol.dev_state_frame(), hexb("51 78 A3 00 01 00 00 00 FF"))
    check("getDevInfo", protocol.dev_info_frame(), hexb("51 78 A8 00 01 00 00 00 FF"))
    check("print_img", protocol.mode_frame(0x00), hexb("51 78 BE 00 01 00 00 00 FF"))
    check("print_text", protocol.mode_frame(0x01), hexb("51 78 BE 00 01 00 01 07 FF"))
    check("print_Label", protocol.mode_frame(0x03), hexb("51 78 BE 00 01 00 03 09 FF"))
    check("quality3", protocol.quality_frame(3), hexb("51 78 A4 00 01 00 33 99 FF"))
    check("paper48", protocol.paper_frame(48), hexb("51 78 A1 00 02 00 30 00 F9 FF"))
    check("paper72", protocol.paper_frame(72), hexb("51 78 A1 00 02 00 48 00 F3 FF"))
    check("feed25", protocol.feed_frame(25), hexb("51 78 BD 00 01 00 19 4F FF"))
    check("energy1500", protocol.energy_frame(1500), hexb("51 78 AF 00 02 00 05 DC 5B FF"))
    check("label_check", protocol.label_check_frame(), hexb("51 78 AC 00 02 00 64 00 A1 FF 51 78 A6 00 02 00 10 02 59 FF"))

    # --- 新格式前缀 ---
    new_state = protocol.dev_state_frame(new_format=True)
    check("new_format prefix", new_state, b"\x12" + hexb("51 78 A3 00 01 00 00 00 FF"))

    # --- 位打包（LSB = 最左）---
    line = bytearray(384)
    line[0] = 1
    check("pack first pixel", protocol.pack_line(line, 384)[0], 0x01)
    line = bytearray(384)
    line[7] = 1
    check("pack 8th pixel", protocol.pack_line(line, 384)[0], 0x80)
    check("pack all black", protocol.pack_line(bytearray([1] * 384), 384)[:2], b"\xff\xff")

    # --- RLE ---
    check("rle white 384", protocol.rle_line(bytearray(384)), hexb("7F 7F 7F 03"))
    check("rle black 384", protocol.rle_line(bytearray([1] * 384)), hexb("FF FF FF 83"))
    check("rle white 128", protocol.rle_line(bytearray(128)), hexb("7F 01"))
    mixed = bytearray([0] * 10 + [1] * 4 + [0] * 370)
    check("rle mixed", protocol.rle_line(mixed), hexb("0A 84 7F 7F 74"))

    # --- 二值化 mean-13 ---
    gray = bytearray([255] * 100 + [0] * 100)
    bitmap = imaging.binarize(gray, 20, 10)
    check("binarize dims", (bitmap.width, bitmap.height, len(bitmap.data)), (20, 10, 200))
    check("binarize black count", sum(bitmap.data), 100)

    # --- 一行一帧 ---
    bm = protocol.Bitmap(width=384, height=2, data=bytearray(384 * 2))
    frames = protocol.raster_frames(bm)
    check("raster frame size", len(frames), 2 * (48 + 8))
    check("raster cmd", frames[2], protocol.CMD_RASTER)

    # --- 整单 ---
    job = protocol.build_job([bm], mode=protocol.MODE_IMAGE, quality=3, paper_units=48)
    check("job starts with quality", job[:9], hexb("51 78 A4 00 01 00 33 99 FF"))
    check("job ends with state frame", job[-9:], hexb("51 78 A3 00 01 00 00 00 FF"))

    # --- 回包切帧（跨包 + 拼接）---
    parser = protocol.FrameParser()
    raw = hexb("51 78 AE 01 01 00 10 70 FF") + hexb("51 78 A3 01 03 00 A1 07 64 8A FF")
    got = []
    for i in range(0, len(raw), 3):
        got.extend(parser.feed(raw[i : i + 3]))
    check("frame parser count", len(got), 2)
    check("flow full -> False", protocol.parse_flow_frame(got[0]), False)
    state = protocol.parse_state_frame(got[1])
    check("state decode", (state.status, state.label_pos, state.battery), (0xA1, 7, 100))
    check("state printing", state.printing, True)

    # --- 机型名匹配（含带后缀的设备名）---
    check("profile X6-EA90", profiles.find_profile("X6-EA90").model, "X6")
    check("profile X6", profiles.find_profile("X6").model, "X6")
    check("profile D1", profiles.find_profile("D1").model, "D1")
    check("profile 58P5-1234", profiles.find_profile("58P5-1234").model, "58P5")
    check("profile unknown", profiles.find_profile("Kitchen Speaker").model, "Unknown")

    # --- 模板中文名解析 ---
    check("resolve 中文名", templates.resolve_ref("待办清单 · 样式1"), "backlog.1")
    check("resolve 简写", templates.resolve_ref("待办3"), "backlog.3")
    check("resolve 带样式数字", templates.resolve_ref("标签5"), "label.5")
    check("resolve ID", templates.resolve_ref("backlog.1"), "backlog.1")
    check("resolve 不存在", templates.resolve_ref("不存在的模板"), None)
    check("choices 中文名", templates.template_choices()[0]["name"], "待办清单 · 样式1")

    # --- 模板 ---
    listing = templates.list_templates()
    check("template count", len(listing), 97)
    rendered = 0
    for item in listing:
        tpl = templates.load(item["id"])
        values = templates.default_values(tpl)
        bitmap = templates.render(tpl, values, width=384, label_height_mm=30)
        assert bitmap.width % 8 == 0, item["id"]
        assert len(bitmap.data) == bitmap.width * bitmap.height, item["id"]
        rendered += 1
    check("template rendered", rendered, 97)

    # 渲染一张样例保存，便于目视
    sample_tpl = templates.load("backlog.1")
    out = templates.render(sample_tpl, templates.default_values(sample_tpl), width=384)
    preview = imaging.__dict__  # noqa: F841
    from PIL import Image

    img = Image.frombytes("L", (out.width, out.height), bytes(255 if b == 0 else 0 for b in out.data))
    (ROOT / "tests" / "preview_backlog1.png").parent.mkdir(exist_ok=True)
    img.save(ROOT / "tests" / "preview_backlog1.png")

    print()
    if FAILED:
        print(f"{FAILED} 项失败")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
