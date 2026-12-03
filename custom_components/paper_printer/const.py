"""常量定义。

协议来源：com.frogtosea.paper_printer 4.1.7.14（base.apk）反编译结果，
逐字节规格见仓库 docs/protocol.md；本文件只放常量，逻辑在 protocol.py。
"""

from __future__ import annotations

DOMAIN = "paper_printer"
NAME = "热敏便签打印机"
MANUFACTURER = "frogtosea"
MODEL_PREFIX = "paper_printer"

CONF_ADDRESS = "address"
CONF_MODEL = "model"
CONF_NAME = "name"
CONF_PAPER_WIDTH = "paper_width"
CONF_QUALITY = "quality"
CONF_ENERGY = "energy"
CONF_FONT_PATH = "font_path"
CONF_LABEL_HEIGHT = "label_height"
CONF_CHUNK_SIZE = "chunk_size"
CONF_DEFAULT_TEMPLATE = "default_template"

# ---------------------------------------------------------------------------
# GATT UUID（BluetoothOrder.java:66-67）
# ---------------------------------------------------------------------------
BASE_UUID_SUFFIX = "-0000-1000-8000-00805f9b34fb"

SERVICE_UUIDS = [
    "0000ae00" + BASE_UUID_SUFFIX,
    "0000ff00" + BASE_UUID_SUFFIX,
    "0000ab00" + BASE_UUID_SUFFIX,
    "0000ae80" + BASE_UUID_SUFFIX,
    "0000ae30" + BASE_UUID_SUFFIX,
    "0000af30" + BASE_UUID_SUFFIX,
    "49535343-fe7d-4ae5-8fa9-9fafd205e455",  # ISSC/Microchip 串口透传
]

WRITE_UUIDS = [
    "0000ae01" + BASE_UUID_SUFFIX,
    "0000ff02" + BASE_UUID_SUFFIX,
    "0000ab01" + BASE_UUID_SUFFIX,
    "0000ae81" + BASE_UUID_SUFFIX,
    "49535343-8841-43f4-a8d4-ecbe34729bb3",
]

NOTIFY_UUIDS = [
    "0000ae04" + BASE_UUID_SUFFIX,
    "0000ab03" + BASE_UUID_SUFFIX,
    "0000ae03" + BASE_UUID_SUFFIX,
    "0000ae02" + BASE_UUID_SUFFIX,
    "49535343-8841-43f4-a8d4-ecbe34729bb3",
    "49535343-aca3-481c-91ec-d85e28a60318",
]

# ---------------------------------------------------------------------------
# 协议命令帧头
# ---------------------------------------------------------------------------
FRAME_MAGIC = b"\x51\x78"          # 'Qx'
FRAME_NEW_PREFIX = 0x12            # 新格式机型整帧前缀
FRAME_END = 0xFF

CMD_DEV_INFO = 0xA8
CMD_DEV_STATE = 0xA3
CMD_DEV_ID = 0xBB
CMD_BATTERY = 0xBA
CMD_QUALITY = 0xA4
CMD_ENERGY = 0xAF
CMD_MODE = 0xBE
CMD_PAPER = 0xA1
CMD_FEED = 0xBD
CMD_LABEL_CHECK = 0xAC
CMD_LATTICE = 0xA6
CMD_RASTER = 0xA2
CMD_RASTER_RLE = 0xBF
CMD_FLOW = 0xAE

MODE_IMAGE = 0x00
MODE_TEXT = 0x01
MODE_TATTOO = 0x02
MODE_LABEL = 0x03

PAPER_UNITS_200DPI = 48
PAPER_UNITS_300DPI = 72
PAPER_UNITS_DOUBLE = 96

# 状态位
STATE_NO_PAPER = 0x01
STATE_COVER_OPEN = 0x02
STATE_TOO_HOT = 0x04
STATE_LOW_BATTERY = 0x08
STATE_CHARGING = 0x10
STATE_PRINTING = 0x80

# ---------------------------------------------------------------------------
# 默认值
# ---------------------------------------------------------------------------
DEFAULT_WIDTH = 384          # dots（58mm / 200dpi 机型）
DEFAULT_DPI = 200
DEFAULT_EMPTY_MTU = 23
DEFAULT_CHUNK_DELAY_MS = 4
DEFAULT_QUALITY = 3          # 1..5
DEFAULT_ENERGY = 0           # 0 = 不下发 AF 帧
DEFAULT_PAPER_NUM = 2
DEFAULT_LABEL_HEIGHT_MM = 30.0
DEFAULT_TIMEOUT = 120.0

# 超时（秒）
CONNECT_TIMEOUT = 20.0
HANDSHAKE_TIMEOUT = 6.0
FLOW_TIMEOUT = 15.0
WRITE_TIMEOUT = 30.0

PLATFORMS = ["sensor", "button"]

SERVICE_PRINT_TEXT = "print_text"
SERVICE_PRINT_IMAGE = "print_image"
SERVICE_PRINT_TEMPLATE = "print_template"
SERVICE_PRINT_QR = "print_qr"
SERVICE_FEED = "feed"
SERVICE_REFRESH = "refresh"
SERVICE_LIST_TEMPLATES = "list_templates"

SERVICE_ATTR_DEVICE_ID = "device_id"
SERVICE_ATTR_CONFIG_ENTRY_ID = "config_entry_id"
