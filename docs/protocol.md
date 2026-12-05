# BluetoothOrder / BLE 打印协议逐字节还原（backend-architect 交付）

> 角色：engineering-backend-architect · 目标文件：`analysis/protocol.md`
> 对象：`com.frogtosea.zhiwuya` 4.1.7.14，`E:\1_work\work\paper\base.apk`
> 证据全部来自反编译源码 `_recon/jadx_out/sources`，行号格式 `file:line`。
> **本文所有字节值均经脚本验证**，脚本在 `analysis/_work/`（可重跑，见 §13）。

---

## 0. 结论摘要（可直接采信）

| # | 结论 | 置信度 |
|---|---|---|
| C1 | 帧格式 = `51 78 <cmd> <flag> <lenLo> <lenHi> <payload…> <crc8> FF`，`crc8` 仅覆盖 payload，`len` 为 payload 字节数（小端） | **确定**（34/36 个内置常量逐字节命中） |
| C2 | 校验算法 = 标准 **CRC-8，多项式 0x07，初值 0，MSB-first**，等价查表 `CHECKSUM_TABLE`（256 项已完整还原） | **确定**（GF(2) 线性性独立推导 + 34 帧自证） |
| C3 | 位图发送 = **每一条光栅行一帧**：cmd `A2`（原样，payload=width/8 字节）或 `BF`（行程压缩） | **确定**（`PrintDataUtils.eachLinePixToCmdB` 反编译还原） |
| C4 | 位序 = 每组 8 像素中**第一个像素是 bit0（LSB）**，黑色=1 | **确定**（权重表 `p0..p6={0,128},{0,64}…`） |
| C5 | 分片 = `packLength = defMTU - 3`；`defMTU` 初值 23（即 **20 字节/包**），协商后取 `min(机型imgMTU, 实际MTU)` | **确定**（`BluetoothUtils.java:167,1010,1059`） |
| C6 | 机型差异只有 4 个数：纸宽 `paperSize`(dots)、`devdpi`、`imgMTU`、`interval`(ms) + 3 个布尔（`newFormat`/`newCompress`/`size==8`） | **确定**（187 个机型已解码，§12） |
| C7 | 打印完成**没有专用回包**，靠 `A3` 状态位 bit7 与标签位置计数推断 | **推断**（§11 单列） |
| C8 | 存在两条**互不兼容**的输出路径：通用 `51 78` 光栅路径 与 ESC/POS 混合路径（`size==8` 机型 / LZO 机型） | **确定**（§9、§10） |

**给集成的建议**：先只实现「通用 `51 78` + `A2` 原样行帧 + `format_K_threshold` 二值化」这一条最保守路径；`BF` 压缩、ESC/POS(`size==8`)、LZO 作为后续优化。理由见 §14 R1/R2。

---

## 1. 方法与证据等级

三个独立验证手段，全部通过：

1. **常量求值**：把 `BluetoothOrder.java` 里的混淆常量（`TarConstants.*`、`PaletteRecord.*`、`RefPtg.sid` 等）按真实库值代入，得到 36 个字节数组。
2. **CRC 自证**：用 `CHECKSUM_TABLE` 重算每个常量帧的校验字节，与 APK 里写死的字节比对 → **34/36 命中**，剩 2 个经分析是 APK 自身缺陷（§3.4）。
3. **GF(2) 线性性反推**：CRC 表是 GF(2) 上的线性映射，`table[a^b]=table[a]^table[b]`。用 242 个纯数字项推出 14 个符号项的**必要取值**，结果与 Apache POI 的 `Ptg.sid` 官方值 **14/14 完全一致**，且补全后的表 **逐项等于**标准 CRC-8/0x07 表。这一步排除了「jadx 把 214 渲染成 `RefNPtg.sid` 属于误标」的可能。

> 这一步很重要：`printLattice` 的校验字节只有取 `RefNPtg.sid = 0x2C` 时才自洽（解方程唯一解 = 0x2C），与 POI 真值吻合。若误信「数组下标即值」会得出 0xD6 并误判该帧有缺陷。

---

## 2. 通用帧格式

```
偏移  0     1     2     3      4       5      6..6+len-1   6+len  7+len
    0x51  0x78  cmd  flag  lenLo   lenHi   payload...    crc8    0xFF
```

* `0x51 0x78`（十进制 81,120）为帧头，**永远不变**。
* `flag`：请求帧恒 `0x00`；部分回包为 `0x01`（如 `AE`流控、`D1`密钥）。
* `len`：payload 字节数，**小端 16 位**。证据：`PrintDataUtils.java:566-577`（`bArr[4]=1,bArr[5]=0`）、`BluetoothOrder.java:88-103`。
* `crc8`：`calcCrc8(payload)`，**不含帧头/cmd/len**。证据：`BluetoothOrder.java:351-364`、`PrintDataUtils.java:575`（`calcCrc8(bArr,6,1)` 从 payload 起始偏移 6 算 1 字节）。
* 帧总长 = `payload + 8`。回包切帧用的正是这个关系：`BluetoothUtils.java:1196`（`hexString2Int(byte2Hex(bArr[i+4])) + 8`，**只读低字节**）。
* **新格式**机型在整帧前多一个 `0x12` 字节：`12 51 78 …`（`BluetoothOrder.java:56-61`）。

---

## 3. 校验算法

### 3.1 算法（`BluetoothOrder.java:359-364`）

```java
byte calcCrc8(byte[] d, int off, int len, byte init) {
    for (int i = off; i < off + len; i++) b = CHECKSUM_TABLE[(b ^ d[i]) & 255];
    return b;
}
```
`calcCrc8(bArr)` = 从 0 开始、全长度。初值恒 0（`BluetoothOrder.java:351-357`）。

### 3.2 等价的最简公式（已证明表 == 标准表）

```c
uint8_t crc8(const uint8_t *p, size_t n) {
    uint8_t c = 0;
    while (n--) { c ^= *p++; for (int i=0;i<8;i++) c = (c & 0x80) ? (uint8_t)((c<<1)^0x07) : (uint8_t)(c<<1); }
    return c;
}
```
**不需要 256 字节表**，但下表列出以证明等价（实测 `table == pure_crc8_poly07()`，`analysis/_work/final.py`）：

```
   0,   7,  14,   9,  28,  27,  18,  21,  56,  63,  54,  49,  36,  35,  42,  45,
 112, 119, 126, 121, 108, 107,  98, 101,  72,  79,  70,  65,  84,  83,  90,  93,
 224, 231, 238, 233, 252, 251, 242, 245, 216, 223, 214, 209, 196, 195, 202, 205,
 144, 151, 158, 153, 140, 139, 130, 133, 168, 175, 166, 161, 180, 179, 186, 189,
 199, 192, 201, 206, 219, 220, 213, 210, 255, 248, 241, 246, 227, 228, 237, 234,
 183, 176, 185, 190, 171, 172, 165, 162, 143, 136, 129, 134, 147, 148, 157, 154,
  39,  32,  41,  46,  59,  60,  53,  50,  31,  24,  17,  22,   3,   4,  13,  10,
  87,  80,  89,  94,  75,  76,  69,  66, 111, 104,  97, 102, 115, 116, 125, 122,
 137, 142, 135, 128, 149, 146, 155, 156, 177, 182, 191, 184, 173, 170, 163, 164,
 249, 254, 247, 240, 229, 226, 235, 236, 193, 198, 207, 200, 221, 218, 211, 212,
 105, 110, 103,  96, 117, 114, 123, 124,  81,  86,  95,  88,  77,  74,  67,  68,
  25,  30,  23,  16,   5,   2,  11,  12,  33,  38,  47,  40,  61,  58,  51,  52,
  78,  73,  64,  71,  82,  85,  92,  91, 118, 113, 120, 127, 106, 109, 100,  99,
  62,  57,  48,  55,  34,  37,  44,  43,   6,   1,   8,  15,  26,  29,  20,  19,
 174, 169, 160, 167, 178, 181, 188, 187, 150, 145, 152, 159, 138, 141, 132, 131,
 222, 217, 208, 215, 194, 197, 204, 203, 230, 225, 232, 239, 250, 253, 244, 243,
```

### 3.3 混淆常量真值表（还原结果，供交叉核对）

`TarConstants.*` 是 tar 头 typeflag 字符；`RefPtg.sid` 等是 Apache POI 的 formula token id（APK 确实打包了 POI，用于 `assets/pdfModel/*.docx`）：

| 符号 | 值 | 符号 | 值 |
|---|---|---|---|
| `LF_PAX_EXTENDED_HEADER_LC` | 0x78 = 120 | `LF_PAX_EXTENDED_HEADER_UC` | 0x58 = 88 |
| `LF_PAX_GLOBAL_EXTENDED_HEADER` | 0x67 = 103 | `LF_FIFO` | 0x36 = 54 |
| `LF_LINK` / `LF_SYMLINK` | 0x31 / 0x32 | `LF_CHR` / `LF_BLK` / `LF_DIR` | 0x33 / 0x34 / 0x35 |
| `LF_CONTIG` | 0x37 = 55 | `LF_GNUTYPE_SPARSE` | 0x53 = 83 |
| `LF_GNUTYPE_LONGLINK` / `LONGNAME` | 0x4B / 0x4C | `VERSION_POSIX` | `"00"`(字符串前缀) |
| `PaletteRecord.STANDARD_PALETTE_SIZE` | 56 | `Utf8.REPLACEMENT_BYTE` | 63 (`?`) |
| `PPFont.FF_DECORATIVE` | 80 | `OEPlaceholderAtom.MediaClip` | 0x18 = 24 |
| `RefPtg.sid` | 0x24=36 | `RefErrorPtg.sid` | 0x2A=42 |
| `MemFuncPtg.sid` | 0x29=41 | `Area3DPtg.sid` | 0x3B=59 |
| `DeletedRef3DPtg.sid` | 0x3C=60 | `NumberPtg.sid` | 0x1F=31 |
| `AttrPtg.sid` | 0x19=25 | `IntPtg.sid` | 0x1E=30 |
| `DeletedArea3DPtg.sid` | 0x3D=61 | `Ref3DPtg.sid` | 0x3A=58 |
| `RefNPtg.sid` | 0x2C=44 | `AreaErrPtg.sid` | 0x2B=43 |
| `BoolPtg.sid` | 0x1D=29 | `Byte.MIN/MAX_VALUE` | -128 / 127 |

### 3.4 APK 自身的 2 处校验错误（**不要照抄**）

| 常量 | 位置 | 存储 | 正确 | 结论 |
|---|---|---|---|---|
| `print_img_gray_16` | `BluetoothOrder.java:39` | `…02 00 00 01 00 FF` | crc 应为 **0x07** | 真缺陷：疑似复制 `print_img_gray_8` 后忘记改校验 |
| `wifiData` 首帧 | `BluetoothOrder.java:50` | `…"360sunpeng" 01 FF` | crc 应为 **0x1E** | 硬编码 WiFi 明文凭据残留，实际路径用 `sendWifi()` 动态生成，不参与打印 |

> 附带发现：`wifiData` 里以明文写死了 SSID `360sunpeng` / PASS `35887351`（第二帧 crc 正确）。属安全隐患，非本次目标，建议转交安全评审。

---

## 4. 命令常量全表（真实字节）

统一 `calcCrc8(payload)` 已验证。`12` 开头的为「新格式」变体。

### 4.1 查询 / 控制

| 名称 | 帧 | cmd | payload | 用途 |
|---|---|---|---|---|
| `getDevInfo` | `51 78 A8 00 01 00 00 00 FF` | A8 | `00` | 取机型/版本/WiFi 状态 |
| `new_getDevInfo` | `12 51 78 A8 00 01 00 00 00 FF` | A8 | `00` | 同上（新格式） |
| `getDevState` | `51 78 A3 00 01 00 00 00 FF` | A3 | `00` | 状态位+电量（**核心**） |
| `getElectricQuantity` | `51 78 BA 00 01 00 00 00 FF` | BA | `00` | 单独查电量 |
| `getDevId` | `51 78 BB 00 01 00 01 07 FF` | BB | `01` | 取激活码 |
| `updateDev` | `51 78 A9 00 01 00 00 00 FF` | A9 | `00` | 固件升级 |
| `new_flag` | `12 51 78 BC 00 01 00 01 07 FF` | BC | `01` | 新格式标志 |

### 4.2 打印模式 / 参数

| 名称 | 帧 | cmd | payload | 语义 |
|---|---|---|---|---|
| `print_img` | `51 78 BE 00 01 00 00 00 FF` | BE | `00` | **图片类开始** |
| `print_text` | `51 78 BE 00 01 00 01 07 FF` | BE | `01` | **文本类开始** |
| `print_tattoo` | `51 78 BE 00 01 00 02 0E FF` | BE | `02` | 纹身纸 |
| `print_Label` | `51 78 BE 00 01 00 03 09 FF` | BE | `03` | 标签模式 |
| `print_img_gray_8` | `51 78 BE 00 02 00 00 00 00 FF` | BE | `00 00` | 灰度8位（图片） |
| `print_text_gray_8` | `51 78 BE 00 02 00 01 00 15 FF` | BE | `01 00` | 灰度8位（文本） |
| `print_img_gray_16` | `51 78 BE 00 02 00 00 01 00 FF` | BE | `00 01` | 灰度16位（**CRC 错，见 §3.4**） |
| `print_text_gray_16` | `51 78 BE 00 02 00 01 01 12 FF` | BE | `01 01` | 灰度16位（文本） |

**浓度/浓度档（`quality*`，cmd A4）**：`quality1…5` = payload `31`/`32`/`33`/`34`/`35`，即 ASCII `'1'..'5'`；对应 `51 78 A4 00 01 00 3x <crc> FF`，crc 依次 `97 9E 99 8C 8B`。`getBlackening()`（`BluetoothOrder.java:147-168`）按机型选档，非 A4XII 且 CorePrint 时默认 `quality3`。

**能量/浓度（cmd AF，打印块头部）**：`51 78 AF 00 02 00 <hi><lo> <crc> FF`，例：能量 1500(0x5DC) → `51 78 AF 00 02 00 05 DC 5B FF`。证据 `PrintDataUtils.eachLinePixToCmdB`（`bArr6[2]=-81`，payload = `hexString2Bytes(eneragy)` 的 `[1],[0]`，即**小端**）。

### 4.3 走纸 / 标签 / 结束

| 名称 | 帧 | cmd | payload | 语义 |
|---|---|---|---|---|
| `paper` | `51 78 A1 00 02 00 30 00 F9 FF` | A1 | `30 00` = 48 | 走纸 48 单位（200dpi 机型） |
| `paper_300dpi` | `51 78 A1 00 02 00 48 00 F3 FF` | A1 | `48 00` = 72 | 300dpi 机型 |
| `paper2` | `51 78 A1 00 02 00 60 00 F5 FF` | A1 | `60 00` = 96 | 双倍走纸 |
| `paper_1m` | `51 78 A1 00 02 00 01 00 15 FF` | A1 | `01 00` = 1 | 长标签检测单位 |
| `paperLeCheckBlack(100)` | `51 78 A1 00 03 00 64 00 11 19 FF` | A1 | `64 00 11` | 走纸 + 检查黑标（第3字节 0x11=17） |
| `feedPaper(25)` | `51 78 BD 00 01 00 19 4F FF` | BD | `19` | 走纸/速度（见 §9.4 歧义） |
| `checkLabelLocation` | `51 78 AC 00 02 00 64 00 A1 FF` + `51 78 A6 00 02 00 10 02 59 FF` | AC + A6 | `64 00` / `10 02` | 标签定位（两帧连发） |
| `printLattice` | `51 78 A6 00 0B 00 AA 55 17 38 44 5F 5F 5F 44 38 2C A1 FF` | A6 | `AA 55 17 38 44 5F5F5F 44 38 2C` | 点阵/标签参数块 |
| `finishLattice` | `51 78 A6 00 0B 00 AA 55 17 00 00 00 00 00 00 00 17 11 FF` | A6 | `AA 55 17` + 7×`00` + `17` | 点阵结束 |
| `stopPrintByte` | `51 78 A6 00 01 00 05 1B FF` | A6 | `05` | 停止打印 |

> `paper_1m` 字面量名与值 1 冲突，单位未确认（§14 Q2）。走纸单位在 200dpi 下 `48` 约合 6mm。

### 4.4 流控 / 数据帧（下行，非常量而是运行时构造）

| 命令 | 形态 | 语义 | 证据 |
|---|---|---|---|
| `A2` | `51 78 A2 00 <w/8> 00 <w/8 字节> <crc> FF` | **一行原始位图**（未压缩） | bad-code 还原 |
| `BF` | `51 78 BF 00 <len> 00 <RLE…> <crc> FF` | **一行压缩位图** | 同上 |
| `A2` 触发条件 | `arrayList[0]==0xFF && size==i11+1` | 走非压缩分支时，payload 丢掉前导 `FF` | 同上 |

---

## 5. 扫描 / 连接 / 特征选择

### 5.1 UUID（`BluetoothOrder.java:66-67`，`BluetoothUtils.java:320`）

```
Service : 0000AE00-, 0000FF00-, 0000AB00-  (+ AE80-, AE30-, 49535343-FE7D-4AE5-8FA9-9FAFD205E455)
Write   : 0000AE01-, 0000FF02-, 0000AB01-  (+ 49535343-8841-43F4-A8D4-ECBE34729BB3, AE81-)
Notify  : 0000AE04-, 0000AB03-
```
基础 UUID：`0000xxxx-0000-1000-8000-00805F9B34FB`。`49535343-*` 是 ISSC/Microchip 透明串口（SPP-over-BLE），说明部分机型走串口透传。

### 5.2 顺序（`BluetoothUtils.java`）

1. `initBlue()` 用 service UUID 白名单过滤扫描（`:320` `setFilterScan(true)`,`setScanPeriod(10000L)`）。
2. 连接：`setConnectTimeout(15000L)`、`setConnectFailedRetryCount(3)`、`setAutoConnect(false)`（`:320`）。
3. `onNotifySuccess` → sleep 100ms → `defMTU=23` → `reChangeMTU()`（`:825-839`）。
4. `reChangeMTU()`（`:600-616`）：机型 `canChangeMTU` 则请求 `imgMTU`，取 `defMTU = min(请求值, 实际值)`，1s 重试，最多 3 次（`:673-676`）；否则 `defMTU=23` 并直接 `writeConnectInfo()`。
5. `writeConnectInfo()`（`:690-796`）**握手序列（含固定延时，务必照抄）**：
   - sleep **1000ms**
   - 若是 `0019B-D`：`getDevId` → sleep 300ms
   - 若 `model()==1`：`sendDateToWifi(mac, userId)` → sleep 500ms
   - 若机型有 `d1key`：`getXWDevInfo(rc)` 挑战应答 → sleep 500ms
   - `getDevInfo` → sleep 500ms
   - `getDevState` → sleep 500ms
   - 进入重试循环：每轮 ~1s 重发，最多 2 轮后 `onConnectFail`/`onNoAddress`（`:746-782`）
6. 就绪后可打印。

> 结论：**连接后不可立即写打印数据**，必须先走完 4+5（≥2.5s）。HA 集成里必须把「连接就绪」定义为「收到 A8 回包或超时兜底」，而不是 GATT 连上就算。

---

## 6. MTU 与分片

| 项 | 值 | 证据 |
|---|---|---|
| 分片大小 | `defMTU - 3` | `BluetoothUtils.java:1010,1059` |
| 默认 `defMTU` | 23 → **20 字节/包** | `:167` |
| 协商后 | `min(机型 imgMTU, 实际 MTU)` | `:643-647` |
| 机型 `imgMTU` 分布 | 63, 83, 103, 123, 180, 183, 280, 300, 512 … | §12 |
| 包间延时 | 机型 `interval`，2/4/5/6/10 ms | `:1010` `setDelay(printerModel.getInterval())` |

**重要**：`A2` 行帧长度 = `width/8`。384 dots → 48 字节 payload；若 MTU 只有 23（20 字节/包），**单帧需跨 3 个 BLE 写**。BLE 层会按 `packLength` 切分连续字节流，接收端按 `len` 字段重组 —— 所以**帧可以跨包，但字节流必须严格有序、不可丢包**（用 write-with-response）。

`checkBleSpeed()`（`PrintDataUtils.java:397-404`）返回 `(imgMTU-3)*80` 个 `0x00`，是连接后的**测速填充**，可选。

---

## 7. 状态回包解析（cmd A3 / A8 / BA / BB / AE / D1）

### 7.1 A3 = 状态 + 电量（核心，`BluetoothUtils.java:1333-1436`）

```
payload[0] = bArr[6]  状态位（8bit）
payload[1] = bArr[7]  标签位置计数（label printer 用）
payload[2] = bArr[8]  电量
```
状态位解析（`BluetoothOrder.java:125-145`）：把 `bArr[6]&0xFF` 转 8 位二进制**字符串**再 `endsWith`：

| 二进制串后缀 | 含义 | 位 |
|---|---|---|
| `…1` | 缺纸 | bit0 |
| `…10` | 纸仓打开 | bit1 |
| `…100` | 过热 | bit2 |
| `…1000` | 电量不足需充电 | bit3 |
| `…10000` | 充电中 | bit4 |
| `10000000` | **正在打印** | bit7 |

> 注意 `endsWith` 的语义是「最低 k 位恰好是 1 其余为 0」，不是「任意包含」。bit7 判定要求**仅**最高位为 1。这是原实现的隐含约束，移植时建议改成显式位测试，但要保持判定结果一致（先用位测试，再与 APK 行为做差分测试）。

电量语义按机型 `showElectricityModel` 分三支（`:1339-1362`）：A4XII / `2` → `bArr[8]&255` 为百分比；`1` → 分档 `≥28→"6", ≥27→"5", ≥26→4, ≥25→3, ≥24→2, ≥23→1, else 0`。

### 7.2 A8 = 设备信息（`:1265-1332`）

```
payload[0] = 机型索引 → devType = "XW00" + n     (payload[0] 用于字符串拼接, 不是数值相加)
payload[1] = 数字, 原样上报
payload[2] = WiFi 状态 (0..3，见 BluetoothOrder.getDevWifiState:112-123)
payload[3..9] = 7 字节版本号，GBK 解码后 URLDecode
```
证据：`bArr3[i] = bArr[i+9]`，i=0..6；`new String(bArr3,"GBK")`。

### 7.3 流控 AED（`BluetoothUtils.java:1215-1232`）

| 回包 | 含义 | 动作 |
|---|---|---|
| `51 78 AE 01 01 00 10 70 FF` | **设备缓冲满** | `stopWrite()` — 暂停发送 |
| `51 78 AE 01 01 00 00 00 FF` | **缓冲已空** | `startWrite()` — 继续发送 |

这是 BLE 流控的核心：**大批量图片必须实现「遇满则停、遇空则续」**，否则丢数据。两帧的 cmd=A E、flag=01、payload 分别 `10`/`00`，crc `70`/`00`（均已验证）。

### 7.4 其它

* `BB`（`bArr[2]==-69`）：payload[0..5] 共 6 字节激活码 hex；`000000000000` 表示未激活（`:1438-1448`）。
* `D1 01` 开头：密钥挑战应答（`:1242-1263`），`bArr[6..13]` 8 字节，与本地 `PrintEncoder.encode(d1key, rc)` 比对。
* `A1`（`bArr[2]==-91`）：WiFi 设置结果，`bArr[7]==1` 成功（`:1233-1241`）。

---

## 8. 图像 → 位图（`bitmapToBWPix` / `format_K_threshold`）

### 8.1 二值化（`PrintDataUtils.java:455-513`）

```java
int t = ((sum / h) / w) - 13;      // 全局均值 - 13，整数除法，注意先除高再加权
for each v:
    if (v == 0)      bit = 1;      // 纯黑强制黑
    else if (v > t)  bit = 0;      // 白
    else             bit = 1;      // 黑
```
* **黑色 = 1，白色 = 0**。输出是 `byte[width*height]`，**每像素 1 字节**（不是位图）。
* `v==0` 特判：文本路径传的是 ARGB int，`& 255` 取**蓝通道**（`:471,497`）。纯黑 `0xFF000000` 蓝=0 → 强制黑；这是让纯黑文字稳定的关键。
* 左侧补白：`size==8 && addMorPix` 时每行前置 `getLeftPixelNum()` 个 0（`:461-465,489-494`），默认 64（`X8-W`/`X8-L` 为 40，`:444-453`）。

### 8.2 两条输入路径（`bitmapToBWPix:433-442`）

| printType | 输入 | 处理 |
|---|---|---|
| `TEXT_PRINT_TYPE` | `bitmap.getPixels()` 原始 ARGB | `format_K_threshold(..., true)`（按 `&255` 蓝通道） |
| 其它（图片） | `ImageDisposeUtil.convertGreyImgByFloydPixels()` | Floyd-Steinberg 抖动 → 灰度数组 → `format_K_threshold(..., false)` |

Floyd 参数默认值（`ImageDisposeUtil.java:1656-1658`）：`highThreshold=0.2, lowThreshold=0.2, thresholdScale=0.46, sharpness=1.1, lowValue=70, highValue=185`，之后再走 `ditherPixels()`。

> **给集成的建议**：文本用 `PIL` 直接渲染成 1bpp（阈值 128 即可，文字是纯黑白），图片用 Floyd-Steinberg + `t = mean - 13` 复刻。若要像素级一致，必须复刻 §8.1 的 `mean-13`，而不是教科书 Otsu。

### 8.3 位打包（`eachLinePixToCmdB`，bad-code 还原）

```java
int len = bArr.length / width;    // 行数
int i11 = width / 8;              // 每行字节数
// 非 A4XII：p0[bArr[k+7]]+p1[bArr[k+6]]+…+p6[bArr[k+1]] + bArr[k+0]
```
权重 `p0..p6 = {0,128},{0,64},{0,32},{0,16},{0,8},{0,4},{0,2}`（`PrintDataUtils.java:26-32`），最后一项权重 1。

**结论：第一个像素 → bit0（LSB），第 8 个像素 → bit7（MSB）。** 已验证：`[1,0,0,0,0,0,0,0] → 0x01`，`[0,…,0,1] → 0x80`，全黑 `0xFF`。
`A4XII` 机型位序**相反**（`bArr[k+0]*128 … bArr[k+7]*1`）。

### 8.4 行帧生成

```
for each raster line y:
    if compressed && rle_size <= width/8:
         payload = RLE(该行像素行程)          → cmd 0xBF
    else:
         payload = pack_bits(该行, width/8)   → cmd 0xA2
    emit frame(cmd, payload)
```
RLE（`dataTrim:549-564`）：**每字节 = `(像素值 << 7) | 计数`**，计数 ≤ 127。`str = ((int)b)+""` 把像素值 0/1 拼到 7 位计数前面，再 `Long.valueOf(str,2)` 解析 —— 所以 bit7 是颜色，bit0-6 是行程长度。

| 行程 | 编码 |
|---|---|
| 384 个白（b=0） | `7F 7F 7F 03`（127+127+127+3） |
| 384 个黑（b=1） | `FF FF FF 83` |
| 1 段 127 黑 | `FF` |
| 128 白 | `7F 01` |

判定是否压缩：`压缩字节数 > width/8` 时放弃压缩、改用 `A2` 原样（`eachLinePixToCmdB` 中 `arrayList2.size() > i11`）。例：384 宽「10白+4黑+370白」→ 压缩 `0A 84 7F 7F 74` 共 5 字节 < 48 字节 → 走 `BF`。
每 200 行插入一次 `feedPaper`（`i15 = length/200`，`eachLinePixToCmdB` 尾部）。

---

## 9. 完整打印流程（一次作业的字节流）

`PrintDataUtils.BitmapToData`（`:110-247`）+ `eachLinePixToCmdB` 组合后，**单次作业 = 以下顺序拼接**：

```
① 浓度帧   quality1..5                  (A4, 9B)            BluetoothOrder.getBlackening()
② 图像/文本块 (可能多个, 每个 = ③④⑤…⑥)
    ③ 能量帧   AF <hi><lo>              (可选, 10B)         仅当 eneragy != 0
    ④ 模式帧   BE 00|01|02|03           (9B)                print_img/print_text/…
    ⑤ 走纸/速度 BD <speed>              (9B)                feedPaper(speed)
    ⑥ 行帧 ×H  A2/BF                    (每行 1 帧)          每 200 行插一个 feedPaper
⑦ 走纸帧   BD 19 (=25)                 (9B)                feedPaper(25)
⑧ 走纸帧   paper / paper_300dpi ×2      (18B)
⑨ 走纸帧   paper × (paperNum-2)        (可变)
⑩ 状态帧   A3 00                       (9B)                getDevState —— 触发状态回包
```

标签机型（`isCanPrintLabel()`）分支（`:147-240`）：① 之后改为 ②`checkLabelLocation`(20B, 两帧) 或 `paperLe(4)`，结尾改为 `LongDetectionLabel(8)` 或 `paperLeCheckBlack(...)`，且不发 ⑧⑨。

**字节量估算**（240×320 图，200dpi，38 字节/行帧）：`320 行 × 38B ≈ 12.2KB`；MTU 23 时 = `12.2K/20 ≈ 610 次写`，每次 4ms ≈ 2.4s+BLE 开销。**这是性能基线**。

### 9.1 新格式机型

`newFormat=true` 时所有帧前置 `0x12`（§2）。默认 `newFormat=false`（§12 全表除少数外均为 False）。

### 9.2 `size==8` 机型（ESC/POS 混合，`EightPrintData:733-828`）

完全不同的字节流：
```
1B 40 (ESC @) 复位
12 23 <energy>            ← 0x12 0x23 浓度
12 51 78 BE … (new_print_img/text)
循环每 24 线一条带:
  1B 2A 21 <nL> <nH> <24×width/8 字节>   ← ESC * m=0x21(=33, 24-dot double density)
  1B 33 00 0A                            ← ESC 3 0 , LF
1B 64 <n>                 ← ESC d n 走纸
12 51 78 A3 00 01 00 00 00 FF (new_getDevState)
```
`width` 字节数按**行跨距**取：`i13 = (y*24*width) + (row*8*width) + col`，即按列跨 8 行取位（**列优先打包**，与 §8.3 的行优先不同）。
`LZO` 机型（`isCorePrint()` 或版本达标，`BluetoothUtils.java:1300-1311`）再走 `ImageDisposeUtil.eightLZOData()`。

> **建议**：`size==8` 与 LZO 路径不建议在 v1 实现（见 §14 R1）。

### 9.3 `LYPrintData` 另一变体

`:614-732` 还有一套「24 线一条带、ESC * 33」的写法，与 `EightPrintData` 基本同构，差异在能量字节来源。属厂商历史分支。

### 9.4 BD 命令语义歧义

`feedPaper(i)` 在头部被传入**打印速度**（`eachLinePixToCmdB`：`i5 = getImgSpeed()/getTextSpeed()`），在作业尾部被传入 **25**，`BitmapToData` 中出现 `feedPaper(25)` 两次。命名为 `feedPaper` 但头部传速度 → **语义未确认**（§14 Q4）。保守做法：头部照抄传入速度值（或机型默认 `imgPrintSpeed`），尾部固定 25。

---

## 10. 可直接移植的 Python 实现

```python
# ---------- 1. 校验 ----------
def crc8(data: bytes) -> int:
    c = 0
    for b in data:
        c ^= b
        for _ in range(8):
            c = ((c << 1) ^ 0x07) & 0xFF if (c & 0x80) else ((c << 1) & 0xFF)
    return c

# ---------- 2. 组帧 ----------
def frame(cmd: int, payload: bytes = b"", new_format: bool = False, flag: int = 0) -> bytes:
    n = len(payload)
    body = bytes([0x51, 0x78, cmd, flag, n & 0xFF, (n >> 8) & 0xFF]) + payload
    out = body + bytes([crc8(payload), 0xFF])
    return (b"\x12" + out) if new_format else out

# ---------- 3. 常量 ----------
CMD = dict(
    dev_state=0xA3, dev_info=0xA8, dev_id=0xBB, battery=0xBA,
    quality=0xA4, energy=0xAF, mode=0xBE, paper=0xA1,
    feed=0xBD, label_chk=0xAC, lattice=0xA6, raster=0xA2, raster_rle=0xBF,
)
MODE_IMG, MODE_TEXT, MODE_LABEL, MODE_TATTOO = 0x00, 0x01, 0x03, 0x02

def get_dev_state(nf=False):  return frame(CMD["dev_state"], b"\x00", nf)
def get_dev_info(nf=False):   return frame(CMD["dev_info"],  b"\x00", nf)
def set_quality(level=3):     return frame(CMD["quality"], bytes([0x30 + level]))
def set_energy(e: int):       return frame(CMD["energy"], bytes([(e >> 8) & 0xFF, e & 0xFF]))
def set_mode(mode: int, nf=False): return frame(CMD["mode"], bytes([mode]), nf)

def feed(n: int = 25):        return frame(CMD["feed"], bytes([n & 0xFF]))
def paper(units: int):        return frame(CMD["paper"], bytes([units & 0xFF, (units >> 8) & 0xFF]))

PAPER_200DPI, PAPER_300DPI, PAPER_DOUBLE = 48, 72, 96

# ---------- 4. 二值化 + 位打包 ----------
def binarize(gray: list[int], w: int, h: int) -> list[int]:
    """返回 1 字节/像素，1=黑。复刻 format_K_threshold (PrintDataUtils.java:455)"""
    total = sum(gray)
    t = (total // h // w) - 13
    return [1 if (v == 0 or v <= t) else 0 for v in gray]

def pack_line(bits: list[int], w: int) -> bytes:
    """LSB-first: 每 8 像素 -> 1 字节，第 1 个像素是 bit0"""
    out = bytearray(w // 8)
    for i in range(w // 8):
        v = 0
        for k in range(8):
            if bits[i * 8 + k]:
                v |= 1 << k          # k=0 -> bit0  ← 关键
        out[i] = v
    return bytes(out)

def _trim(count: int, val: int) -> bytes:
    """dataTrim: 每字节 = (val<<7)|count, count<=127"""
    out = bytearray()
    while count > 127:
        out.append((val << 7) | 127); count -= 127
    if count:
        out.append((val << 7) | count)
    return bytes(out)

def rle_line(bits: list[int]) -> bytes:
    """行程压缩；bit7=颜色, bit0-6=长度。384 全白 -> 7F 7F 7F 03"""
    out = bytearray()
    i, n = 0, len(bits)
    while i < n:
        v, j = bits[i], i
        while j < n and bits[j] == v:
            j += 1
        out += _trim(j - i, v)
        i = j
    return bytes(out)

def image_block(gray_run, w: int, h: int, mode=MODE_IMG, energy=0, speed=25,
                compress=True, nf=False) -> bytes:
    bits = binarize(gray_run, w, h)
    out = bytearray()
    if energy:
        out += set_energy(energy)
    out += set_mode(mode, nf)
    out += feed(speed)
    for y in range(h):
        line = bits[y * w:(y + 1) * w]
        r = rle_line(line) if compress else None
        if compress and r is not None and len(r) <= w // 8:
            out += frame(CMD["raster_rle"], r, nf)
        else:
            out += frame(CMD["raster"], pack_line(line, w), nf)
        if y and y % 200 == 0:
            out += feed(speed)
    return bytes(out)

def build_job(pages, w, h, paper_units=PAPER_200DPI, paper_num=2,
              quality=3, energy=0, nf=False) -> bytes:
    out = bytearray(set_quality(quality))
    for g in pages:
        out += image_block(g, w, h, energy=energy, nf=nf)
    out += feed(25)
    out += paper(paper_units) * 2
    out += paper(paper_units) * max(0, paper_num - 2)
    out += get_dev_state(nf)
    return bytes(out)
```

### 10.1 传输层（分片 + 流控）

```python
async def send(stream: bytes, client, write_uuid, mtu=23, delay_ms=4):
    """chunk = mtu-3；必须 write-with-response，且遵守 AE 流控"""
    chunk = max(20, mtu - 3)
    for i in range(0, len(stream), chunk):
        while flow.stopped:                 # 收到 51 78 AE 01 01 00 10 70 FF
            await asyncio.sleep(0.02)
        await client.write_gatt_char(write_uuid, stream[i:i + chunk], response=True)
        if delay_ms:
            await asyncio.sleep(delay_ms / 1000)

def parse_notify(buf: bytes):
    """按 51 78 + len(低字节)+8 切帧 (BluetoothUtils.java:1191-1210)"""
    i, out = 0, []
    while i + 1 < len(buf):
        if buf[i] == 0x51 and buf[i + 1] == 0x78:
            total = buf[i + 4] + 8
            if i + total <= len(buf):
                out.append(buf[i:i + total]); i += total; continue
            break
        i += 1
    return out

def decode_state(f: bytes):
    st, label, bat = f[6], f[7], f[8]
    return dict(no_paper=bool(st & 0x01), cover_open=bool(st & 0x02),
                too_hot=bool(st & 0x04), low_battery=bool(st & 0x08),
                charging=bool(st & 0x10), printing=bool(st & 0x80),
                label_pos=label, battery=bat)
```

---

## 11. 「打印完成」判定

**没有专用完成回包。** APK 的做法：

1. 作业尾部发 `A3`（`getDevState`）→ 收到状态回包，`:1333`。
2. `bit7`（`printing`）为 1 表示在打，**清零 + 无错误位** ≈ 完成；`DEVSTATE` 事件上报（`:1435`）。
3. 标签机型另用 `payload[1]`（`bArr[7]`）的**标签位置计数**：连续 100 次同值锁定基准（`:1385-1389`），跨越基准则 `LABEL` 成功 / `LABEL_FAIL`（`:1415-1429`）。

**集成侧建议**（保守、可验收）：
* 发送完成后进入 `printing` 态；
* 轮询 `A3`（建议 500ms 一次，最多 120s）；
* 完成判据 = `printing==False` **且** 无 `no_paper/cover_open/too_hot/low_battery`；
* 若 3 次连续轮询均 `printing==False` 且出现在首包后 <2s，视为「假完成」，改用固定延时 + 状态确认兜底。
* **必须**明确把此判定标为「推断」，验收时以真机为准（§14 Q1）。

---

## 12. 机型参数表（节选，共 187 个，脚本已全量解码）

字段含义：`size`=2 为 58mm/384dots 常规机（走 `A2/BF` 光栅路径），`size==8` 为 ESC/POS 机型；`paperSize`=每行 dots；`imgMTU`=目标 MTU；`interval`=包间延时 ms。来源 `PrintModelUtils.java:179+`，构造器参数顺序见 `PrinterModel.java:79`。

| modelNo | size | paperSize | dpi | imgMTU | interval | paperNum | newCompress | newFormat |
|---|---|---|---|---|---|---|---|---|
| L1 | 1 | 90 | 200 | 180 | 4 | 2 | True | False |
| DT1-R | 2 | 384 | 200 | 180 | 4 | 2 | True | False |
| D1 | 2 | 384 | 200 | 180 | 4 | 2 | True | False |
| DY33A | 2 | 384 | 200 | 183 | 4 | 2 | False | False |
| A2 / A3 | 2 | 384 | 200 | 180 | 4 | 3 | True | False |
| 0019B-C/D | 2 | 384 | 200 | 180 | 4 | 2 | True | False |
| 58P5 | 2 | 384 | 200 | 123 | 6 | 2 | True | False |
| GB01 | 2 | 384 | 200 | 63 | 6 | 4 | False | False |
| D100 | 4 | 864 | 200 | 180 | 4 | 2 | True | False |
| DL_X7 | 4 | 864 | 200 | 512 | 4 | 2 | True | False |
| A41II | 8 | 1648 | 200 | 183 | 4 | 2 | False | False |
| A41III | 8 | 1648 | 300 | 183 | 4 | 2 | False | False |
| A4300 | 8 | 2400 | 300 | 512 | 2 | 2 | True | False |
| A43 | 8 | 1600 | 200 | 300 | 4 | 2 | True | False |

**取值集合**：`imgMTU ∈ {0,63,83,103,123,180,183,280,300,512…}`，`interval ∈ {2,4,5,6,10}`，`devdpi ∈ {200,300}`，`size ∈ {1,2,4,8}`。

> 对 HA 集成的含义：**不能硬编码 384 dots**。须按「发现到的机型名 → paperSize/dpi/imgMTU/interval」，未识别机型回退 `384 / 200 / 180 / 4`。

---

## 13. 复现方式

```bash
cd E:/1_work/work/paper
python analysis/_work/resolve.py          # 常量求值 + 首轮 CRC 校验（34/36）
python analysis/_work/linear.py           # GF(2) 线性性反推符号项真值
python analysis/_work/final.py            # 完整 256 表 + 36 帧终检（34 OK / 2 缺陷）
python analysis/_work/verify_builders.py  # 重构 builder vs APK 字面量（8/8 MATCH）
python analysis/_work/models.py           # 187 机型参数解码
py -3 analysis/_work/test_ref.py          # ★ 直接执行本文 §10 的 Python 参考实现并对照 APK
```

`test_ref.py` 的结论（**已实跑通过**，Python 3.14）：

| 检查 | 结果 |
|---|---|
| §10 的 `crc8` | `crc8(b"")=0x00`，`crc8(b"\x01\x00")=0x15` |
| §10 生成的 8 个常量帧 vs APK 字面量 | **8/8 MATCH**（A3/BE×2/A4/A1×2/BD/AF） |
| RLE 编码 | 384白→`7F 7F 7F 03`；384黑→`FF FF FF 83`；128白→`7F 01` |
| 位序 | 首像素→`0x01`，末像素→`0x80` |
| `mean-13` 二值化 | 通过 |
| 完整作业帧序列 | `A4 → BE → BD → BF×4 → BD → A1 → A1 → A3`，**全部 CRC 与 `FF` 结尾校验通过** |
| 分片 | MTU23→20B/包（384 点行帧需 3 次写）；MTU180→1 次写 |

即：**本文 §10 的代码是可直接运行的实现，不是示意伪代码。**
bad-code 重编译（`eachLinePixToCmdB` 唯一可靠来源）：
```bash
java -cp "_recon/tools/lib/*" jadx.cli.JadxCLI \
     --single-class com.lib.blueUtils.PrintDataUtils --show-bad-code --no-res \
     -d analysis/_work/jb base.apk
```

---

## 14. 未确认点与风险（**必须由真机验证**）

| ID | 事项 | 现状 | 影响 | 如何消除 |
|---|---|---|---|---|
| **Q1** | 打印**完成**判定 | **推断**：无专用回包，靠 A3 的 bit7 + 标签计数 | 服务返回「成功」可能早于实际出纸 | 真机打印 20 张，记录 A3 序列，确认 bit7 时序 |
| **Q2** | `A1` 走纸单位 | 48(200dpi)/72(300dpi) 数值确定，**物理单位未定**（疑 1/8mm） | 边距不准 | 真机打标尺，量 48 单位 = ? mm |
| **Q3** | `BF` 压缩帧的**设备侧**解码 | 编码规则已确定（bit7=颜色, bit0-6=像素行程，见 §8.4），但设备固件是否严格按此解码**未经真机验证** | 压缩帧若被误读则整行错乱 | 用 `A2` 非压缩路径做 v1 基线；真机对比 `A2` 与 `BF` 同一图片输出是否一致 |
| **Q4** | `BD` 命令语义 | 头部传速度、尾部传 25，**命名与用法矛盾** | 速度/走纸可能设错 | 抓真机 BLE 日志比对 |
| **Q5** | `A2` 帧跨包 | 帧可跨 BLE 包（384dots→48B > 20B），依赖流式重组 | 分片边界处理错则整行错位 | mock 测试逐字节回放 |
| **Q6** | 新旧格式判定 | `newFormat` 在机型表里几乎全 False；`0x12` 前缀用途未验证 | 发错前缀则整机无响应 | 真机试两种 |
| **Q7** | LZO / `size==8` 路径 | 依赖 `ImageDisposeUtil.eightLZOData()`，**未逆向压缩格式** | 该类机型 v1 不可用 | 明确声明 v1 不支持 |
| **Q8** | 密钥机型（`d1key`） | 需 `PrintEncoder.getRC()/encode()` 挑战应答 | 部分机型拒绝打印 | 确认目标机型是否在列 |
| **Q9** | `paperLe(4)` 奇数长度 hex | `Integer.toHexString(4)="4"`，`hexString2Bytes("4")` 可能越界 | 小数值走纸可能崩 | 用 `paper(n)` 双字节替代 |

**范围外**：`BLESPPUtils`（经典蓝牙 SPP，794 行）未纳入本协议 —— 若目标机型 `isUseSPP()==true`，需另一套 RFCOMM 规格。本文只覆盖 BLE GATT 路径。

---

## 15. 交接给其他角色

* **software-architect**：`getDevState` 无「完成」语义 → DataUpdateCoordinator 不能靠一次轮询收尾，需 `printing→idle` 状态机（见 §11）。MTU 必须在配置流里协商到 `mtu-3`，不要用 bleak 默认。
* **frontend**：模板渲染出的位图**宽度必须等于机型 `paperSize`**（384 最常见），且纯黑白（阈值 128 即可走文本路径）。
* **ui-designer**：203dpi 下 1mm ≈ 8 dots；40×30mm = 320×240 dots，正好是 §12 中 384 宽机型的安全区。
* **reliability**：§5.2 的握手序列含 1000ms + 5×500ms 固定延时，是**协议要求**而非随意 sleep，状态机必须容纳「连接成功但未就绪」的中间态。
* **reality-checker**：§3.4 两处 APK 缺陷 + §14 Q1–Q9 是验收必须显式覆盖的项；`A2` 路径可用 mock 逐字节验证，`BF`/LZO 不可。

---

## 16. 真机实测补充：X6（服务 `AE30`，v1.7.1）

真机：`90:EA:E0:38:88:9F`，广播名 **`X6`**，广播里带 `0000AF30`（注意与 GATT 里的
`0000AE30` 不完全一致，匹配时两个都放行）。固件 `1.3.4.24`。

GATT 实测：

```
0000AE30  AE03 write-without-response   AE01 write-without-response
          AE04 notify                   AE02 notify        AE05 indicate
          AE10 read/write               (读写同一特征，非命令通道)
0000AE3A  AE3B write-without-response   AE3C notify
00001800  2A00 read/write   ← GAP Device Name，写进去返回 INSUFFICIENT_AUTHORIZATION
```

关键差异（与 §5.1 APK 常量不一致）：

| 项 | APK 常量 | X6 实测 |
|---|---|---|
| 写特征 | `AE01` | `AE01`（`AE03` 也可，二者 `write-without-response`） |
| **回包通知特征** | `AE04` | **`AE02`**（`AE04` 上收不到 A3/A8 回包） |
| 服务 | `AE00/FF00/AB00` | `AE30`（广播 `AF30`） |

因此特征选择**不能**用「第一个带 write 属性的特征」：遍历顺序里 GAP 的 `2A00` 排在最前，
会被误选，导致所有帧写到 Device Name 上、设备直接返回鉴权错误，表现为「连上了但发命令
没反应 / 定时刷新报空错误」。

实测握手回包（帧内 `len`=payload 字节数，整帧 = len + 8）：

```
发 AE01: 51 78 A8 00 01 00 00 00 FF
收 AE02: 51 78 A8 01 0A 00 4E 00 03 31 2E 33 2E 34 2E 32 34 FF   ← devType 0x4E, 固件 1.3.4.2
收 AE02: 51 78 A3 01 03 00 00 12 27 88 FF                        ← status 0x00 / label 0x12 / 电量 0x27=39%
```

MTU：BlueZ 下必须先 `_acquire_mtu()`，否则 bleak `mtu_size` 恒为 23（警告
`Using default MTU value`），分片被压到 20 字节，384 宽 56 行作业约 5.7s；
协商后分片 177 字节，同一作业 3.5s。

---

## 17. 真机实测补充：必须「一帧一次 BLE 写」（X6 固件 1.3.4.x，v1.7.6）

**现象**：连接正常、`A8`/`A3` 都能收到回包、写入也不报错，但打印作业发完
打印机毫无反应（不出纸、无流控通知、`A3` 状态位始终为 0）。按 MTU 切流
（177 字节一刀切）或按 20 字节分片都会失败。

**根因**：该固件**不做跨 ATT 写的协议帧重组**——它把每一次 GATT write 当作
一个完整的 `51 78` 帧来解析。按 MTU 切流会把 56 字节的行帧切在中间，设备直接
丢弃；表现为「写成功但不出纸」，且没有任何错误回包。

**修复**：写之前按 `51 78 <len>` 帧头把字节流切成独立帧，**每帧一次
`write_gatt_char`**（帧长必须 ≤ `MTU-3`）。实测 384 宽行帧 = 56 字节，
MTU 180 下单帧一次写成功；4~12ms 帧间隔均可稳定出纸。

**验证**：同样 55 帧的作业，按 20/177 字节切流 → 0 张；帧对齐写 → 每帧都打。
另外 `A6 00 01 00 05`（停止打印）等控制帧会立即影响设备状态位，说明设备确实
在处理帧内容，只是要求帧边界与 BLE 写边界对齐。

**附带**：打印机同一时刻只接受一个中心设备，集成打印后若一直占着连接，手机
App 会「连不上」。v1.7.6 起作业完成后空闲 8s 主动断开，与 App 行为一致。
