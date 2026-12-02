# HACS 集成仓库

两个 Home Assistant 自定义集成放在同一个仓库里维护：

| 集成 | 目录 | 连接方式 | 版本 |
|---|---|---|---|
| **paper_printer**（热敏便签打印机） | `custom_components/paper_printer` | 本地蓝牙 BLE，不联网 | 1.0.0 |
| **boke_doorlock**（博克门锁） | `custom_components/boke_doorlock` | 厂商私有云 | 0.9.4 |

> `paper_printer` 的协议、机型表与模板从「智物芽」App（`com.frogtosea.zhiwuya` 4.1.7.14）逆向提取，
> 逐字节说明见 [docs/protocol.md](docs/protocol.md)。

---

## 安装

### 方式一：手动（两个集成都能装，推荐）

把需要的目录复制到 Home Assistant 配置目录的 `custom_components/` 下，然后重启：

```
custom_components/paper_printer/     ->  <config>/custom_components/paper_printer/
custom_components/boke_doorlock/     ->  <config>/custom_components/boke_doorlock/
```

### 方式二：HACS 自定义仓库（有限制）

1. HACS → 集成 → ⋮ → 自定义仓库
2. 填 `https://github.com/Geek0925/geek-hacs`，类别选 **Integration**

**注意**：HACS 官方规定「一个仓库只管理 `custom_components/` 下的第一个集成」
（原文：*There must only be one integration per repository… If there are more than one, only the first one will be managed*）。
所以通过 HACS 添加本仓库时，**只会管理 `boke_doorlock`**，`paper_printer` 需要手动复制。

如果两个都想用 HACS 自动更新，建议把 `paper_printer` 拆成独立仓库；拆分后本仓库只保留一个集成即可。

---

## paper_printer：热敏便签打印机

纯本地 BLE 打印，不登录、不联网、不需要激活码。

- 打印文本 / 图片 / 二维码
- 内置 **97 套模板**（待办 31 / 便签 30 / 标签 21 / 课表 15）+ 646 张素材
- 电量、状态传感器 + 测试打印按钮
- 机型参数表（41 个 BLE 机型，未识别自动回退）

快速开始：

1. 重启后在「设备与服务 → 添加集成」搜索 **Paper Printer / 热敏便签打印机**
2. 输入打印机蓝牙 MAC（`AA:BB:CC:DD:EE:FF`），可先取消「测试连接」强制添加
3. 调用服务打印：

```yaml
service: paper_printer.print_template
data:
  template: backlog.1
  values:
    lines: [买牛奶, 写作业, "19:00 跑步"]
```

详细功能、模板字段、机型与限制见
[custom_components/paper_printer/README.md](custom_components/paper_printer/README.md)，
仪表盘示例见 [examples/](examples/)。

---

## boke_doorlock：博克门锁

手机号登录，支持门锁状态、电量、开锁记录、远程开锁等，详见
[custom_components/boke_doorlock/README.md](custom_components/boke_doorlock/README.md)。

---

## 目录结构

```
custom_components/
├── boke_doorlock/        # 博克门锁（云端）
└── paper_printer/        # 热敏便签打印机（本地 BLE）
    ├── protocol.py       # 帧格式 / CRC / 位图编码
    ├── transport.py      # BLE 连接 / 分片 / 流控
    ├── templates.py      # 模板渲染
    ├── templates/        # 97 套模板 JSON
    ├── images/           # 646 张素材
    └── README.md
docs/protocol.md          # 打印机协议逐字节文档
examples/                 # 仪表盘与自动化示例
tests/                    # paper_printer 离线自检
```

## 测试

```bash
python tests/run_tests.py          # 协议字节 / 位图 / 97 套模板
python tests/mock_transport_test.py # 分片与流控（假 BLE client）
python tests/stub_import_check.py   # 模块导入自检
```

## 许可

MIT，见 [LICENSE](LICENSE)。

## 免责

- `paper_printer` 为个人设备互操作实现，未与厂商关联；仅支持 BLE 机型，不支持经典蓝牙（SPP）机型。
- `boke_doorlock` 走厂商私有云，接口可能随厂商更新失效。
- 打印与开锁都属于物理动作，请在真实环境中自行验证后再用于生产场景。
