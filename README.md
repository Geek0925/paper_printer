![Paper Printer](docs/banner.png)

# Paper Printer · 热敏便签打印机（Home Assistant / HACS）

通过**本地蓝牙 BLE** 驱动智物芽（`com.frogtosea.zhiwuya`）系列热敏便签 / 标签打印机的 Home Assistant 自定义集成。

**不联网、不登录、不需要激活码。**

> 协议、机型表、二值化与位图编码均从 App 4.1.7.14 反编译还原并逐字节验证，
> 技术细节见 [docs/protocol.md](docs/protocol.md)。

---

## 功能

- **自动发现**：广播名匹配常见机型 + 配置流程里「扫描周边设备」列表，选中即可添加
- BLE 直连：自动协商 MTU、按 `MTU-3` 分片、遵守设备流控（缓冲满/空）
- 打印**文本**（换行 / 字号 / 对齐）、**图片**（路径或 URL，自动二值化，可选抖动）、**二维码**
- 打印**内置模板**：97 套（待办 31 / 便签 30 / 标签 21 / 课表 15），支持字段填值
- 实体：电量、状态（就绪/打印中/缺纸/开盖/过热/离线）、测试打印按钮
- 每台打印机串行队列 + 全局锁，避免并发写坏数据
- 诊断信息（diagnostics）与结构化调试日志

## 安装

### 方式一：HACS 自定义仓库（推荐）

1. HACS → 集成 → ⋮ → 自定义仓库
2. 地址填 `https://github.com/Geek0925/paper_printer`，类别选 **Integration**
3. 搜索 **Paper Printer / 热敏便签打印机**，安装并重启 Home Assistant

本仓库只包含一个集成，HACS 可正常识别与更新。

### 方式二：手动

把 `custom_components/paper_printer` 复制到 Home Assistant 配置目录的 `custom_components/` 下，重启。

依赖（HA 自动安装）：`bleak-retry-connector`、`segno`；Pillow 随 Home Assistant 自带。

## 设备名称与型号从哪来

很多机型（如 X6）的广播**没有名字**，只有服务 UUID。App 里的 `X6-EA90` 是连上后读
GATT Device Name（0x2A00）得到的。本集成同样处理：

1. 发现阶段：无名字时按 MAC 生成 `Printer-EA90` 这类可读名称（`EA90` = MAC 前两字节反序）
2. 首次连接后：读 GATT `0x2A00`，解析出机型（`X6-EA90` → `X6`）并回填条目名称/型号
3. 回填只做一次，之后不再改名；你手动改过的名称不会被覆盖

## 自动发现（HA 发现页）

集成安装后，HA 的蓝牙扫描器一旦看到匹配的打印机广播，就会在
**设置 → 设备与服务** 顶部生成「发现」卡片，点「配置」即可添加，**无需输入 MAC**。

匹配依据（任一条命中即可；**广播不带名字的机型靠服务 UUID 识别**）：

- 广播包含服务 UUID：`AE00` / `FF00` / `AB00` / `AE80`
- 广播名以已知机型名开头（47 个 ≥3 字符的机型，如 `58P5*`、`XW001*`、`DY33A*`）
- 广播名以通用名开头：`Printer*`、`Label Printer*`、`Mini Printer*`、`Thermal*`、`PT-*`

2 字符机型（`D1`、`X1`、`X5`、`X6`、`X7`、`M2`、`A2`、`A3`、`L1`、`S5`）：
HA 的 matcher 语法不允许 `X6*`（通配符出现在前 3 个字符会直接报错），所以额外支持
`X6-*`、`X6_*`、`X6 *` 和精确名 `X6`。实测 `X6-EA90` 这类“机型-后缀”命名可以自动发现。

另外，集成加载后会注册自己的广播监听（按完整机型表匹配，不受 3 字符限制），
所以只要已经添加过一台打印机，后续任何已知机型都会自动出现在「已发现」列表里。

## 找不到设备时怎么排查

扫描列表来自 HA 蓝牙扫描器的缓存，列表为空或没有你的机器时按顺序检查：

1. **列表里有没有别的蓝牙设备？**
   - 完全没有 → HA 的蓝牙扫描器没工作：确认有蓝牙适配器（或 ESPHome/蓝牙代理），Bluetooth 集成正常
   - 有别的设备 → 扫描器正常，问题在这台机器
2. **这台机器是蓝牙还是 Wi-Fi？** 厂商 App 里如果是 Wi-Fi 连接（配网、同一局域网打印），它不会出现在 BLE 扫描里，本集成只支持 BLE
3. **手机 App 是否正连着它？** 手机蓝牙会独占连接，连上后设备通常停止广播；先在 App 里断开/关闭蓝牙
4. **用手机 nRF Connect 扫一下**（关闭厂商 App）：能看到 `X6-EA90` 才说明它是 BLE 设备
5. 广播没有名字的设备也会被列出：点「显示无名设备（N 台）」，用地址核对

## 添加打印机

**设置 → 设备与服务 → 添加集成 → 搜索 “Paper Printer / 热敏便签打印机”**，然后二选一：

- **扫描周边设备**：列出附近广播名能匹配机型表的 BLE 设备，选中即添加；列表为空时点「重新扫描」
- **手动输入 MAC**（`AA:BB:CC:DD:EE:FF`）：最可靠，广播包通常不含服务 UUID
- 机型默认 `auto`（按广播名最长前缀匹配），也可手动指定
- 打印宽度默认 384 dots（58mm / 200dpi），宽幅机型改为 864 / 1600 / 2400
- 「添加前测试连接」可取消，便于离线先建档

> 手机 App 正在连接时请先断开，手机蓝牙会独占设备。

## 服务

### 打印文本

```yaml
service: paper_printer.print_text
data:
  text: "买牛奶\n写作业\n19:00 跑步"
  font_size: 28
  align: left
```

### 打印图片

```yaml
service: paper_printer.print_image
data:
  image_path: /config/www/receipt.png
  dither: true
```

### 打印模板

```yaml
service: paper_printer.print_template
data:
  template: "待办清单 · 样式1"
  values:
    lines: [买牛奶, 写作业, "19:00 跑步"]
```

标签模板（15 / 30 / 50mm）：

```yaml
service: paper_printer.print_template
data:
  template: "标签 · 样式3"
  label_height: 30
  values:
    text: 厨房收纳
```

### 打印二维码 / 走纸 / 刷新状态

```yaml
service: paper_printer.print_qr
data:
  data: "https://www.home-assistant.io"
```

```yaml
service: paper_printer.feed
data:
  units: 40
```

```yaml
service: paper_printer.refresh
data:
  device_id: YOUR_DEVICE_ID
```

仪表盘与自动化示例见 [examples/](examples/)。

## 模板

| family | 数量 | 说明 | 主要字段 |
|---|---|---|---|
| `backlog` | 31 | 待办清单 | `lines: []` |
| `shortnote` | 30 | 便签 | `note: ""` |
| `label` | 21 | 标签（外框 + 图标 + 文本） | `text`, `icon` |
| `timetable` | 15 | 课表网格 | `cells: []` |

模板可用**中文名**（推荐）或 ID：`待办清单 · 样式1`、`便签 · 样式1`、`标签 · 样式3`、`课程表 · 样式1`，
字段定义见 `templates_index.json` 与各模板 JSON 的 `fields`。

调用 `paper_printer.list_templates` 可返回全部模板的中文名与 ID。

## 支持的机型

以下 41 个机型为 BLE 可驱动（走 `51 78` 光栅协议）：

```
S5A S9A DY33A YMS-BT01 WJ-HOT-PRT RS9000 wts07 SeznikNeo CP01 JRX01 QDX01
IprintIt XW001 XW003 JX001 M01 AN01 LY01 LY02 LY03 LY05 AI01 PR07 PR02 P10
58P5 WL01 P5AI X5 X7 S101 S102 X1 X6 LP6 S01 PR30 PR35 LT01 M2 ZHHC
```

未识别机型回退 `384 dots / 200dpi / MTU 180 / 4ms`。

**不支持**：经典蓝牙（RFCOMM/SPP）机型，如 LY10 / LY11 / JXM800 —— HA 蓝牙栈只做 BLE GATT。

## 中文字体

文本渲染使用系统字体。中文印成方块时：安装 `fonts-noto-cjk`，或在集成选项里把
`font_path` 指向 TTF/TTC（如 `/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc`）。

## 已知限制

| 项 | 现状 | 影响 |
|---|---|---|
| 打印完成判定 | 无专用完成回包，用 `A3` 状态位 bit7 清零推断 | 返回成功可能早于出纸 |
| 标签定位模式（AC/A6） | 已实现，默认不走 | 标签模板按图像模式打印 |
| `BF` 行程压缩 | 已实现，默认关闭 | 仅影响速度 |
| 300dpi / 宽幅 | 仅做宽度缩放 | 字号比例可能偏小 |
| 真机验证 | **未验证**（无设备） | 上线前请先打印测试页 |
| 2 字符机型名（D1/X1/M2 等） | 无法用广播前缀匹配（HA 要求至少 3 字符） | 用「扫描周边设备」或手动 MAC |

## 测试

```bash
python tests/run_tests.py            # CRC / 帧 / 位序 / 二值化 / 97 套模板
python tests/mock_transport_test.py  # 分片与流控（假 BLE client）
python tests/stub_import_check.py    # 模块导入自检
```

## 目录结构

```
custom_components/paper_printer/
├── protocol.py      # 帧格式 / CRC / 位图行编码 / 回包解析
├── profiles.py      # 机型参数表（最长前缀匹配）
├── imaging.py       # 图片 → 1bpp、文本渲染、mean-13 二值化
├── templates.py     # 模板 JSON 渲染器
├── transport.py     # BLE 连接 / MTU / 分片 / 流控 / 握手
├── device.py        # 串行队列：文本/图片/模板/二维码
├── coordinator.py   # 状态轮询
├── config_flow.py   # 配置与选项流程
├── services.py      # 服务实现
├── sensor.py        # 电量 / 状态
├── button.py        # 测试打印
├── templates/       # 97 套模板 JSON
└── images/          # 646 张素材
docs/protocol.md     # 逐字节协议文档
examples/            # 仪表盘与自动化示例
tests/               # 离线自检
```

## 隐私

除你主动使用 `image_url` 下载图片外，集成不发起任何网络请求；不上传打印内容、不需要账号。

## 许可

MIT，见 [LICENSE](LICENSE)。

## 免责

个人设备互操作实现，与厂商无关联；仅支持 BLE 机型。打印属于物理动作，请先在真机验证后再用于生产场景。
