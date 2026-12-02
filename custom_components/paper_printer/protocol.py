"""BLE 打印协议（纯函数，不依赖 Home Assistant）。

帧格式::

    51 78 <cmd> <flag> <len_lo> <len_hi> <payload...> <crc8(payload)> FF

* len 为 payload 字节数（小端 16 位）
* crc8 = CRC-8/ATM（poly 0x07, init 0, MSB-first）
* 新格式机型在整帧前额外加 0x12

位图行：每组 8 像素打包成 1 字节，**第一个像素是 bit0（LSB）**，黑=1。
"""

from __future__ import annotations

from dataclasses import dataclass

from .const import (
    CMD_DEV_INFO,
    CMD_DEV_STATE,
    CMD_ENERGY,
    CMD_FEED,
    CMD_FLOW,
    CMD_LABEL_CHECK,
    CMD_LATTICE,
    CMD_MODE,
    CMD_PAPER,
    CMD_QUALITY,
    CMD_RASTER,
    CMD_RASTER_RLE,
    FRAME_END,
    FRAME_MAGIC,
    FRAME_NEW_PREFIX,
    MODE_IMAGE,
    PAPER_UNITS_200DPI,
    STATE_CHARGING,
    STATE_COVER_OPEN,
    STATE_LOW_BATTERY,
    STATE_NO_PAPER,
    STATE_PRINTING,
    STATE_TOO_HOT,
)


def crc8(data: bytes | bytearray) -> int:
    """CRC-8/ATM：poly 0x07、init 0、无反射。

    等价于 APK 的 CHECKSUM_TABLE 查表实现（BluetoothOrder.java:359-364）。
    """
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 0x80:
                crc = ((crc << 1) ^ 0x07) & 0xFF
            else:
                crc = (crc << 1) & 0xFF
    return crc


def build_frame(
    cmd: int,
    payload: bytes | bytearray = b"",
    *,
    flag: int = 0,
    new_format: bool = False,
) -> bytes:
    """组一帧。"""
    payload = bytes(payload)
    length = len(payload)
    body = bytes((0x51, 0x78, cmd, flag, length & 0xFF, (length >> 8) & 0xFF))
    frame = body + payload + bytes((crc8(payload), FRAME_END))
    return bytes((FRAME_NEW_PREFIX,)) + frame if new_format else frame


# ---------------------------------------------------------------------------
# 常用帧
# ---------------------------------------------------------------------------
def dev_info_frame(new_format: bool = False) -> bytes:
    return build_frame(CMD_DEV_INFO, b"\x00", new_format=new_format)


def dev_state_frame(new_format: bool = False) -> bytes:
    return build_frame(CMD_DEV_STATE, b"\x00", new_format=new_format)


def quality_frame(level: int = 3, new_format: bool = False) -> bytes:
    """浓度 1..5，payload 为 ASCII '1'..'5'。"""
    level = max(1, min(5, int(level)))
    return build_frame(CMD_QUALITY, bytes((0x30 + level,)), new_format=new_format)


def energy_frame(value: int, new_format: bool = False) -> bytes:
    """能量帧，payload 大端写入（hi, lo）。"""
    value = max(0, min(0xFFFF, int(value)))
    return build_frame(
        CMD_ENERGY, bytes(((value >> 8) & 0xFF, value & 0xFF)), new_format=new_format
    )


def mode_frame(mode: int, new_format: bool = False) -> bytes:
    return build_frame(CMD_MODE, bytes((mode & 0xFF,)), new_format=new_format)


def feed_frame(units: int = 25, new_format: bool = False) -> bytes:
    return build_frame(CMD_FEED, bytes((units & 0xFF,)), new_format=new_format)


def paper_frame(units: int, new_format: bool = False) -> bytes:
    return build_frame(
        CMD_PAPER, bytes((units & 0xFF, (units >> 8) & 0xFF)), new_format=new_format
    )


def label_check_frame(new_format: bool = False) -> bytes:
    """标签定位：AC 64 00 + A6 10 02 两帧连发。"""
    return build_frame(CMD_LABEL_CHECK, b"\x64\x00", new_format=new_format) + build_frame(
        CMD_LATTICE, b"\x10\x02", new_format=new_format
    )


# ---------------------------------------------------------------------------
# 位图行编码
# ---------------------------------------------------------------------------
def pack_line(bits: bytes | bytearray, width: int) -> bytes:
    """把一行 0/1 像素打包成 width/8 字节，第一像素为 bit0。"""
    if width % 8:
        raise ValueError("width must be a multiple of 8")
    out = bytearray(width // 8)
    for i in range(width // 8):
        value = 0
        base = i * 8
        for k in range(8):
            if bits[base + k]:
                value |= 1 << k
        out[i] = value
    return bytes(out)


def _trim(count: int, value: int) -> bytes:
    """行程段编码：bit7 = 颜色，bit0-6 = 长度（<=127）。"""
    out = bytearray()
    while count > 127:
        out.append((value << 7) | 127)
        count -= 127
    if count:
        out.append((value << 7) | count)
    return bytes(out)


def rle_line(bits: bytes | bytearray) -> bytes:
    """行程压缩一行；384 全白 -> 7F 7F 7F 03。"""
    out = bytearray()
    i = 0
    n = len(bits)
    while i < n:
        value = 1 if bits[i] else 0
        j = i
        while j < n and (1 if bits[j] else 0) == value:
            j += 1
        out += _trim(j - i, value)
        i = j
    return bytes(out)


@dataclass
class Bitmap:
    """1 字节/像素的黑白位图，1 = 黑。"""

    width: int
    height: int
    data: bytearray


def raster_frames(
    bitmap: Bitmap,
    *,
    compress: bool = False,
    new_format: bool = False,
) -> bytes:
    """一行一帧：优先 A2（原样），可选 BF（行程压缩）。

    压缩分支默认关闭：BF 的设备侧解码未经真机验证。
    """
    width = bitmap.width
    if width % 8:
        raise ValueError("bitmap width must be a multiple of 8")
    out = bytearray()
    line_bytes = width // 8
    for y in range(bitmap.height):
        start = y * width
        line = bitmap.data[start : start + width]
        if compress:
            packed = rle_line(line)
            if len(packed) <= line_bytes:
                out += build_frame(CMD_RASTER_RLE, packed, new_format=new_format)
                continue
        out += build_frame(CMD_RASTER, pack_line(line, width), new_format=new_format)
    return bytes(out)


def build_job(
    bitmaps: list[Bitmap],
    *,
    mode: int = MODE_IMAGE,
    quality: int = 3,
    energy: int = 0,
    paper_units: int = PAPER_UNITS_200DPI,
    paper_num: int = 2,
    speed: int = 25,
    compress: bool = False,
    new_format: bool = False,
    label: bool = False,
    tail_state: bool = True,
) -> bytes:
    """拼一次完整打印作业。"""
    out = bytearray()
    out += quality_frame(quality, new_format)
    if label:
        out += label_check_frame(new_format)
    for bitmap in bitmaps:
        if energy:
            out += energy_frame(energy, new_format)
        out += mode_frame(mode, new_format)
        out += feed_frame(speed, new_format)
        out += raster_frames(bitmap, compress=compress, new_format=new_format)
    if label:
        # 标签模式：结束点阵块，不再走长走纸
        out += build_frame(CMD_LATTICE, b"\xaa\x55\x17" + b"\x00" * 7 + b"\x17", new_format=new_format)
    else:
        out += feed_frame(25, new_format)
        out += paper_frame(paper_units, new_format)
        out += paper_frame(paper_units, new_format)
        for _ in range(max(0, paper_num - 2)):
            out += paper_frame(paper_units, new_format)
    if tail_state:
        out += dev_state_frame(new_format)
    return bytes(out)


# ---------------------------------------------------------------------------
# 回包解析
# ---------------------------------------------------------------------------
@dataclass
class PrinterState:
    """A3 状态回包。"""

    status: int = 0
    label_pos: int = 0
    battery: int = 0

    @property
    def printing(self) -> bool:
        return bool(self.status & STATE_PRINTING)

    @property
    def no_paper(self) -> bool:
        return bool(self.status & STATE_NO_PAPER)

    @property
    def cover_open(self) -> bool:
        return bool(self.status & STATE_COVER_OPEN)

    @property
    def too_hot(self) -> bool:
        return bool(self.status & STATE_TOO_HOT)

    @property
    def low_battery(self) -> bool:
        return bool(self.status & STATE_LOW_BATTERY)

    @property
    def charging(self) -> bool:
        return bool(self.status & STATE_CHARGING)

    @property
    def has_error(self) -> bool:
        return bool(self.status & (STATE_NO_PAPER | STATE_COVER_OPEN | STATE_TOO_HOT))

    def as_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "printing": self.printing,
            "no_paper": self.no_paper,
            "cover_open": self.cover_open,
            "too_hot": self.too_hot,
            "low_battery": self.low_battery,
            "charging": self.charging,
            "label_pos": self.label_pos,
            "battery": self.battery,
        }


class FrameParser:
    """把 BLE 通知流按 51 78 ... len+8 切帧（支持跨包与 0x12 前缀）。"""

    def __init__(self) -> None:
        self._buf = bytearray()

    def feed(self, data: bytes) -> list[bytes]:
        self._buf.extend(data)
        frames: list[bytes] = []
        buf = self._buf
        i = 0
        while i < len(buf):
            if buf[i] == FRAME_NEW_PREFIX and i + 2 < len(buf) and buf[i + 1] == 0x51 and buf[i + 2] == 0x78:
                base = i + 1
                prefix_len = 1
            elif buf[i] == 0x51 and i + 1 < len(buf) and buf[i + 1] == 0x78:
                base = i
                prefix_len = 0
            else:
                i += 1
                continue
            if base + 5 >= len(buf):
                break
            total = buf[base + 4] + 8 + prefix_len
            if base + total > len(buf):
                break
            frames.append(bytes(buf[base : base + total]))
            i = base + total
        del buf[:i]
        return frames

    def reset(self) -> None:
        self._buf.clear()


def frame_cmd(frame: bytes) -> int | None:
    """取帧的 cmd 字节。"""
    if len(frame) >= 4 and frame[:2] == FRAME_MAGIC:
        return frame[2]
    if len(frame) >= 5 and frame[0] == FRAME_NEW_PREFIX and frame[1:3] == FRAME_MAGIC:
        return frame[3]
    return None


def _payload(frame: bytes) -> bytes:
    offset = 6 if frame[:2] == FRAME_MAGIC else 7
    return frame[offset:-2]


def parse_state_frame(frame: bytes) -> PrinterState | None:
    if frame_cmd(frame) != CMD_DEV_STATE:
        return None
    payload = _payload(frame)
    if len(payload) < 3:
        return None
    return PrinterState(status=payload[0], label_pos=payload[1], battery=payload[2])


def parse_flow_frame(frame: bytes) -> bool | None:
    """返回 True=缓冲已空可继续，False=缓冲满需暂停，None=非流控帧。"""
    if frame_cmd(frame) != CMD_FLOW:
        return None
    payload = _payload(frame)
    if not payload:
        return None
    return payload[0] != 0x10


def parse_dev_info(frame: bytes) -> int | None:
    """A8 回包 payload[0] = 机型索引（devType = 'XW00' + n）。"""
    if frame_cmd(frame) != CMD_DEV_INFO:
        return None
    payload = _payload(frame)
    if not payload:
        return None
    return payload[0]
