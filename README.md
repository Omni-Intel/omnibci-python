# OmniBCI Python

通过 Rust SDK（0.6.1）连接 ADS1299 采集设备，配置通道、读取 NumPy 数据、测量阻抗及处理 EEG-8 与 EEG-32 硬件触发事件。

| 设备 | 硬件版本与固件 | 连接方式 | 采样率与触发 |
| --- | --- | --- | --- |
| EEG-8（默认，ESP32） | V0/Legacy、V1、V2；固件 0.x/2.x 及统一 3.x（ODDP/ODCP 2.0） | USB CDC、BLE（支持 V5 及 V6 含可选硬件事件） | 默认 250 Hz；Legacy/V1 0.26.5+ 与 3.x 支持 250/500/1000 Hz，V2 USB 在 3.x 下最高 2000 Hz、BLE 最高 1000 Hz。触发器：V2 用 10000 baud，V1 用 1200 baud，V0 无触发输入。 |
| EEG-32（STM32） | V1、V1.2；H563 Control V1 与 ODDP/ODCP 2.0（32.11.0） | 板端 USB CDC、E73 BLE（0.10.0）、ESB USB Dongle（0.2.1/0.3.x/0.4.0） | USB 与 ESB 支持 250/500/1000 Hz，E73 BLE 直连 250 Hz。触发器：10000 baud。 |
| 独立串口触发器 | 外部触发发送板 | 独立串口（非 Data CDC/DFU） | 默认 10000 baud（EEG-32 与 EEG-8-V2），EEG-8-V1 传 `baud_rate=1200`。 |

## 0.5.0 新增与升级说明

- **从 0.3.x / 0.4.0 升级**：关闭占用原生模块的 Python 进程后运行 `python -m pip install --upgrade "omnibci[all]"`（或按需指定后端 extra）。0.5.0 对齐 SDK `0.6.1`，核心与所有后端须保持同一版本。
- **0.5.0 新增 API**：`Board.capabilities`（查询 `Esp32Capabilities` / `Stm32Capabilities`）、`Board.session_status`（`Esp32SessionStatus`）、`Board.enable_triggers()`、`Board.read_triggers()`（现同时支持 EEG-8 3.x 与 EEG-32）、`DeviceInfo.peripheral_uuid` / `DeviceInfo.display_address`（macOS BLE 占位地址回退）、`FrontendConfig(sample_rate_hz=2000)`、`decode_frames(..., transport="ble")`、`decode_triggers(..., device_type="eeg8", transport="ble")`、`TriggerController(..., baud_rate=1200)`、`ImpedanceScanResult.unmeasured_mask`，以及 `Board.configure()` 默认超时调整为 12 秒以适配 ODCP 协商。
- **未公开/实验性边界**：SDK 中的 `bridge64`、`emg-ch585` 以及在线固件升级（live firmware update）未在 `omnibci-python` 公开暴露。

## 安装

Python 3.11+。从 0.4.0 起，`omnibci` 安装公共 API 和 NumPy。按设备选择后端。**从 0.3.6 或 0.3.7 升级并保留全部功能时，选择 `omnibci[all]`。**

| 需要的功能 | 安装目标 |
| --- | --- |
| 数据模型、配置校验与 NumPy 工具 | `omnibci` |
| EEG-8 采集、阻抗与离线解码 | `omnibci[eeg8]` |
| EEG-32 采集、阻抗、ESB、板载触发事件与离线解码 | `omnibci[eeg32]` |
| 独立串口触发器 | `omnibci[trigger]` |
| EEG-32 采集和独立触发器联用 | `omnibci[eeg32,trigger]` |
| 全部后端 | `omnibci[all]` |

从 [PyPI](https://pypi.org/project/omnibci/) 安装。以下示例安装全部功能，按需替换安装目标。也可从 [GitHub Releases](https://github.com/Omni-Intel/omnibci-python/releases) 下载同版本的核心和匹配平台的后端 wheel。维护者请参阅 [Publishing to TestPyPI and PyPI](docs/publishing.rst)。

```sh
python -m pip install --upgrade "omnibci[all]"
python -c "import omnibci as o; print(o.__version__, o.SDK_REVISION, o.available_backends())"
```

支持增量补装。用 `omnibci.has_backend("eeg32")` 查询本地后端。新代码使用 `device_type="eeg8"`、`"eeg32"` 或 `DeviceType.EEG8`、`DeviceType.EEG32`。旧参数 `"esp32"` 和 `"stm32"` 仍可传入，发现结果统一返回产品系列。详见[安装和迁移说明](docs/installation.rst)。

串口需要系统识别设备及相应驱动/访问权限。BLE 需要蓝牙适配器；Linux 使用 BlueZ/D-Bus，macOS 需要终端或 Python 宿主的蓝牙权限。关闭其他占用板子的 GUI/程序后再连接。

## EEG-32 采集

```python
from omnibci import Board

devices = Board.discover(transport="ble", device_type="eeg32", timeout=10)
if not devices:
    raise RuntimeError("未发现 STM32/E73 BLE 设备")
# 多台设备时，请按设备标识选择目标；这里以第一台为例。
with Board.connect(devices[0], timeout=20) as board:
    print(board.get_config())
    board.start()
    batch = board.read(250, timeout=5)
    print(batch.eeg_uv.shape)  # (250, 32)
    board.stop()
```

32 导阻抗测量使用 `measure_impedance()`。它停止采集，在选中通道开启 31.25 Hz LOFF，采集指定时长（默认 4 秒），然后恢复原配置（LOFF 关闭）；返回后设备保持停止，需要时显式 `start()`。无法确认恢复时保留原异常，并在 note 中说明 LOFF 可能仍在激励，同时关闭 Board。

```python
from omnibci import Board

with Board.connect("serial://COM5", device_type="eeg32", timeout=20) as board:
    result = board.measure_impedance(mask=0x0000FFFF)
    print(result.values_kohm[0], "kΩ", hex(result.clipped_mask))
```

板端 USB CDC 使用 `Board.connect("serial://COM5", device_type="eeg32")`。

通过 ESB USB Dongle 采集时，先用 `Board.list_dongles()` 被动列出接收器，需要探测版本与附近采集板时再显式调用 `Board.discover_dongles()` 或 `Board.discover(transport="esb", device_type="eeg32")`。按完整的 E73 ID 选择目标板。已知端口和 ID 时，可直接调用 `Board.connect("esb://COM28?board=A344B3C4FCB2E83F", device_type="eeg32")`，将示例端口和 ID 换成实际值。

`esb://COM28` 只标识接收器。若发现结果显示 `bound` 或 `legacy`，请先配套升级 Dongle 和板载 E73，再从 `search` 结果中选板。双方确认工作信道后才能采集。详见 [EEG-32 连接说明](docs/stm32.rst)。

E73 BLE 使用独立的服务。请选择实际发现的设备，连接前核对[固件与链路要求](docs/stm32.rst)。通过 `board.info.stm32` 和 `board.info.e73` 查看各组件报告的版本与状态。断线后需要重新连接。

## EEG-8 USB 采集

```python
from omnibci import Board

print(Board.discover())  # 枚举串口候选

with Board.connect("serial://COM5") as board:
    # Linux: serial:///dev/ttyACM0; macOS: serial:///dev/cu.usbmodem...
    print(board.info)
    print(board.get_config())
    board.start()
    batch = board.read(250, timeout=3)
    print(batch.eeg_uv.shape)  # (250, 8)，单位微伏
    print(batch.sample_indices)
    board.stop()
```

`with` 在正常退出和发生异常时均关闭设备。`connect()` 等待 SDK 确认设备就绪；`start()` / `stop()` / `configure()` 等待 SDK 状态或配置确认，失败会抛出异常。不要依赖垃圾回收释放板子。

## EEG-8 BLE 采集

```python
from omnibci import Board

for device in Board.discover(transport="ble", timeout=10):
    print(device.name, device.display_address, device.endpoint, device.rssi_dbm)

# 在返回的候选中选择目标设备
devices = Board.discover(transport="ble", timeout=10)
if not devices:
    raise RuntimeError("未发现 BLE 板子")
with Board.connect(devices[0], timeout=20) as board:
    board.start()
    for _ in range(10):
        batch = board.read(250, timeout=5)
        print(batch.eeg_uv.mean(axis=0))
    board.stop()
```

BLE endpoint 中的 key 是平台相关的 SDK 设备标识，请使用发现的结果，不要把 MAC 地址当作 key。

## EEG-8 配置

```python
from dataclasses import replace
from omnibci import Board

with Board.connect("serial://COM5") as board:
    config = replace(board.get_config(), gains=(12,) * 8)
    board.configure(config)
    assert board.get_config().verified
```

在停止采集时配置。`FrontendConfig` 字段：

| 字段 | 含义 |
| --- | --- |
| `reference` | `srb1` / `srb2` |
| `mode` | `both_bias` / `eeg` / `no_bias` / `shorted` / `test` |
| `enabled_mask` | 通道使能，bit 0 对应第 1 通道 |
| `bias_mask` | BIAS 通道选择，必须是已启用通道的子集 |
| `srb2_mask` | SRB2 通道选择，必须是已启用通道的子集；SRB1 模式下可保留非零选择，实际开关由参考模式控制 |
| `gains` | 8 个增益，允许 1、2、4、6、8、12、24 |
| `sample_rate_hz` | 采样率，支持 250、500、1000 或 2000 Hz（2000 Hz 仅限 EEG-8-V2 USB 固件 3.x），可用档位以 `board.capabilities` 为准 |
| `verified` | SDK 返回的硬件配置确认标记，发送配置时忽略此字段 |

## 数据与读取语义

`read()` 返回当前可用的一批；`read(n)` 返回恰好 n 个**收到的样本**，多出的样本保留供下次读取。`iter_batches(n)` 是连续调用 `read(n)` 的迭代器，使用前需调用 `start()`。读取有界，`n` 范围为 1–1,000,000。

| `SampleBatch` 字段 | 类型 / 含义 |
| --- | --- |
| `eeg_uv` | float32，`(N, C)`，按每通道增益换算的微伏 |
| `raw_counts` | int32，`(N, C)`，ADS1299 有符号 24 位原始值 |
| `sequence` | uint32，`(N,)`，设备序号 |
| `valid` | bool，`(N,)`，固件有效标志；不会自动剔除无效行 |
| `sample_indices` | uint64，`(N,)`，本次采集内的序号时间轴，丢包留下间隔 |
| `status` | uint8，`(N, S)`，ADS 状态字节 |
| `source_timestamp_us` | uint32，`(N,)`，设备微秒时间低 32 位，时间含义取决于设备和固件 |
| `source_timestamp_valid` | bool，`(N,)`，源时间是否可用，不能据此判断是否为 DRDY 时间 |
| `mode` | uint8，`(N,)`，固件模式编号 |
| `generation` | 每次成功开始采集后的会话代数 |
| `sample_rate_hz` | 该批次的采样率（Hz） |
| `sample_time_s` | 由 sample_indices / sample_rate_hz 计算的相对时间 |
| `received_at` | 主机 `time.monotonic()` 时间轴上的近似 SDK 交付时间；合批时取最后一批，非硬件采样时间 |

表中 C 为 8（EEG-8）或 32（EEG-32），S 为 3 或 12。源时间不可用时值为 0、掩码为 false；0 配合 true 是合法回绕值，相邻差值按模 `2^32` 计算。EEG-8（固件 3.x）与 EEG-32 硬件事件均通过 `board.enable_triggers()` / `board.read_triggers()` 独立读取，不能只读 EEG 而忽略事件队列，见[触发指南](docs/trigger.rst)。

`stop()` 保留已接收但尚未读取的尾部样本；新的 `start()` 清空上一次采集缓存。Rust 队列有界（128 批），消费过慢导致溢出时会报告故障，不静默覆盖旧数据。

## 超时与错误

```python
from omnibci import PartialReadError

try:
    batch = board.read(250, timeout=2)
except PartialReadError as error:
    partial = error.partial  # 已消费的部分样本，或 None
    # 将 partial 保存/处理
```

所有设备异常派生自 `OmniBCIError`：`DeviceTimeoutError`、`InvalidStateError`、`ConfigurationError`、`DisconnectedError`、`BufferOverflowError`、`TransportError`。`PartialReadError` 派生自 `DeviceTimeoutError`。缺少所选设备的原生后端时抛出 `BackendNotInstalledError`（派生自 `ImportError`）。读取中途的设备故障同样携带 `.partial`；Python 参数错误使用 `ValueError` / `TypeError`。

timeout 单位秒，范围 `(0, 60]`。一次固定长度读取共用一个超时预算。每个 Board 的操作串行执行；预算不包括等待其他调用释放 Board 锁的时间。原生硬件等待释放 GIL，其他 Python 线程可以运行。当前接口为同步阻塞接口，异步程序可用 `asyncio.to_thread`；取消 Python task 不会中断已开始的原生调用。停止和关闭会等待同一 Board 上正在进行的 read 完成或超时。

## 只读设备核验

刷新 ESB 接收器列表时调用 `Board.list_dongles()`（需安装 `omnibci[eeg32]`）。它只枚举系统提供的 USB 描述符，返回候选端口、名称、VID 和 PID。需要版本、工作模式和采集板列表时，再显式运行 `Board.discover_dongles()`。后者以及 `Board.discover(transport="esb", device_type="eeg32")` 都会打开接收器并执行主动扫描，请先确认接收器空闲。

`Board.inspect_usb(port, device_type="eeg8", controlled_start=True)` 只适用于刚刚受控启动、入口为空且由本进程独占的板端数据口。打开串口、改变 DTR、等待超时均不能证明这一点。C3 在旧信息行明确声明 `discovery=1` 后继续读取。对 EEG-32 使用 `device_type="eeg32"`，只有已验证 AD/1 未知子命令会被安全拒绝的固件才能再传 `ad1_whitelisted=True`。保留 `esp32` 与 `stm32` 作为设备别名。

`legacy_only` 表示只核对到旧协议。成功返回的 `uid` 保留 32 个十六进制字符，只有 `persistent` 为真时才能用于关联整板。`supports(feature_id)` 区分 `True`、`False` 和 `None`，缺失的能力保持未知。快照不能用于重新取得控制权。使用尚无只读检查接口的固定 SDK 构建时，该方法抛出 `NotImplementedError`，不会尝试写入旧控制命令。

`features` 中的 `supported` 表示固件声明，`available`、`enabled` 和 `reason` 记录查询当时的状态。查询 `0x0002` 后，`effective_rates` 给出该目标与传输声明的采样率交集。`None` 表示未知，空元组表示没有共同速率。不能用其他路径的结果授权当前操作。

EEG-32 的无线核验需要明确选择端点。ESB 使用接收器端口和刚核对过的 16 位十六进制 E73 ID。BLE 使用 `Board.discover(transport="ble", device_type="eeg32")` 返回的目标 `DeviceInfo.id`。以下函数接收已经选好的空闲设备，每次只打开一条链路。

```python
from omnibci import Board


def inspect_esb(selected):
    return Board.inspect_radio(selected.port, transport="esb", peer=selected.id)


def inspect_ble(selected):
    return Board.inspect_radio(selected.id, transport="ble")
```

核验会短暂占用无线连接，返回前释放，不启动采集或协同选频。两条路径的 `board_uid` 均有值且相同才可归并。查看 `targets` 可分别核对主控、E73 和接收器。旧固件只回应旧握手时，`peer` 仍可用，`targets` 为空，`board_uid` 和 `supports(2)` 都是 `None`。查询中断、对端变化或已收到部分应答后超时会抛出异常。详见[只读核验 API](docs/api.rst)。

## H563 USB 采样率试点

`Board.set_usb_rate_pilot`（需安装 `omnibci[eeg32]`）只用于已确认双向控制、刚完成受控启动且能独占 Data CDC 的 H563 台架。它要求链接的 SDK 明确提供 `usb-rate-pilot = 1` 接口。旧 SDK 会在接触端口前抛出 `InvalidStateError`。普通应用继续使用现有采集 API。

调用前从独立记录核对 32 位十六进制整板 UID，确认当前采样率和目标采样率不同。仅当固件与输入边界均已确认时，才能显式传入 `controlled_start=True` 和 `qualified_pilot=True`。返回后分别检查[写入结果与会话关闭结果](docs/api.rst)。状态未知时保留原事务号，不重复发送。

## 文档与开发

- [使用指南](docs/index.rst)与 [API 参考](docs/api.rst)
- [安装与迁移](docs/installation.rst)、[构建与测试](docs/development.rst)及[验证记录](docs/validation.rst)

## 串口打标

安装 `omnibci[trigger]` 后，使用 `TriggerController` 控制独立的串口触发器。EEG-32 的板载触发事件由 `omnibci[eeg32]` 处理，无需单独安装此后端。

```python
from omnibci import TriggerController
print(TriggerController.available_ports())  # candidates, not verified generators
with TriggerController.connect("COM23", timeout=1.0) as trigger:
    trigger.send(7)  # integer code 0..255; 10000 baud (EEG-32 / EEG-8-V2), 8N1
# EEG-8-V1 使用 1200 baud：TriggerController.connect("COM23", baud_rate=TriggerController.EEG8_V1_BAUD_RATE)
```

发送成功只表示主机完成写入，设备是否收到事件需单独核对。允许重复发送同一码值或发送 0。写入失败或退出上下文时会关闭串口。

硬件事件读取、设备源时间、双队列示例及验证范围见[触发指南](docs/trigger.rst)。

## EEG-8 阻抗

`Board.scan_impedance_esp32()` 会自动选择扫描方式。

| 固件 | 扫描方式 |
| --- | --- |
| 8CH legacy / EEG-8-V1 的 V0.26.3 及兼容的后续 0.x 版本 | SDK 核验身份并通过只读 `STATUS` 探测后，使用板端扫描。仅支持 SRB1，SRB2 会抛出 `ConfigurationError`。 |
| EEG-8-V2 | 使用 V2 板端扫描，支持 SRB1 和 SRB2。 |
| 旧固件、身份不明或未通过探测 | 主机逐通道执行 `0xA9`。 |

板端扫描由固件决定测量窗口，整轮完成并确认恢复后按通道顺序回调。发送 `ENTER` 后发生错误会抛出异常，不会切换到 A9。主机扫描使用 `window_seconds` 和 `settle_samples`，每完成一个通道就回调。显式调用 `Board.measure_impedance()` 或给示例传入 `--no-auto-scan` 可按原方式同时测量所选通道。

详见 [ESP32 阻抗指南](docs/impedance.rst) 与示例 [`examples/impedance.py`](examples/impedance.py)。
