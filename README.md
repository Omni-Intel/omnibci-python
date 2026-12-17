# OmniBCI Python

当前开发分支为 OmniBCI Python 0.3.5，使用含 STM32 停采修复的 omnibci-sdk 0.5.6（`70719fe`）。通过 ESB Dongle 重连后可直接调用 `measure_impedance()`。已发布的 0.3.4 wheel 使用较早的 SDK 提交（`a48540c`），可通过 `omnibci.SDK_REVISION` 区分。

独立 Rust SDK 的 Python 接口。支持 ESP32 + ADS1299 八导（Legacy/V1 固件 0.26.5 起支持 250 / 500 / 1000 Hz，BLE 自动协商 V5 无损压缩），以及 STM32 + ADS1299 32 导的板端 USB CDC 与 E73 BLE 直连（支持 250 / 500 / 1000 Hz 采样率配置，默认 250 Hz）。STM32 路径使用 Rust SDK 的 STM32 驱动。

## STM32 32 导 BLE

```python
from omnibci import Board

devices = Board.discover(transport="ble", device_type="stm32", timeout=10)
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
with Board.connect("serial://COM5", device_type="stm32", timeout=20) as board:
    result = board.measure_impedance(mask=0x0000FFFF)
    print(result.values_kohm[0], "kΩ", hex(result.clipped_mask))
```

板端 USB CDC 使用 `Board.connect("serial://COM5", device_type="stm32")`；ESB USB Dongle 可通过 `Board.discover_dongles()` / `Board.discover(transport="esb", device_type="stm32")` 探测接收器版本与采集板，并以 `Board.connect("esb://COM28?board=A344B3C4FCB2E83F", device_type="stm32")`（Search 模式）或 `esb://COM28`（Bound/Legacy 模式）连接。
原有 ESP32 调用默认不变。E73 使用独立的 BLE 服务，当前广播名为 `OmniBCI-32CH`，SDK 也兼容旧名称 `OmniBCI32-BLE`；以实际发现结果为准。要求实际 TX/RX 2M、MTU ≥153、E73 SPI 桥接固件，以及支持 AE/BE 完整配置的 STM32 32.0.5 系列固件。32.0.4 和链路自检镜像不适用。

配套开发固件仍有 BLE ATT ACK 超时排查记录，本包的软件测试和 wheel 构建不代表长时实机稳定性验收。配置、数据布局和清理边界见 [32 导指南](docs/stm32.rst)。以下原有八导示例仍适用于 ESP32。

历史 USB 8/32 导短时实机采集记录对应旧版 0.2.0 / SDK 0.3.1（提交 `54fbad405c05bfef813f7acb323e5f0c73153092`），验证范围见 [`docs/development.rst`](docs/development.rst)。设备快照通过 `board.info.stm32` / `board.info.e73` 暴露各组件独立报告的版本、Git revision、dirty、状态和协议，同时保留原有 `firmware` / `hardware` / `protocol` 字段。Python 接口不自动重连；运行时可用 `omnibci.SDK_REVISION` 核对实际安装的 SDK 基线。

## 安装

**Python 3.11+**

从 [GitHub Releases](https://github.com/Omni-Intel/omnibci-python/releases) 下载与系统及 CPU 架构匹配的 wheel。以下以 Windows x86-64 为例。

```sh
python -m pip install path/to/omnibci-0.3.4-cp311-abi3-win_amd64.whl
```

串口需要系统识别设备及相应驱动/访问权限。BLE 需要蓝牙适配器；Linux 使用 BlueZ/D-Bus，macOS 需要终端或 Python 宿主的蓝牙权限。关闭其他占用板子的 GUI/程序后再连接。

## USB 采集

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

## BLE 采集

```python
from omnibci import Board

for device in Board.discover(transport="ble", timeout=10):
    print(device.name, device.endpoint, device.rssi_dbm)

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

## 配置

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
| `source_timestamp_us` | uint32，`(N,)`，STM32 DRDY 设备微秒时间低 32 位 |
| `source_timestamp_valid` | bool，`(N,)`，源时间是否可用；ESP32 当前全为 false |
| `mode` | uint8，`(N,)`，固件模式编号 |
| `generation` | 每次成功开始采集后的会话代数 |
| `sample_rate_hz` | 采样率（ESP32 Legacy/V1 0.26.5 起及 STM32 支持 250 / 500 / 1000） |
| `sample_time_s` | 由 sample_indices / sample_rate_hz 计算的相对时间 |
| `received_at` | 主机 `time.monotonic()` 时间轴上的近似 SDK 交付时间；合批时取最后一批，非硬件采样时间 |

表中 C 为 8（ESP32）或 32（STM32），S 为 3 或 12。源时间不可用时值为 0、掩码为 false；0 配合 true 是合法回绕值，相邻差值按模 `2^32` 计算。STM32 硬件事件通过 `board.read_triggers()` 独立读取，不能只读 EEG 而忽略事件队列，见[触发指南](docs/trigger.rst)。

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

所有设备异常派生自 `OmniBCIError`：`DeviceTimeoutError`、`InvalidStateError`、`ConfigurationError`、`DisconnectedError`、`BufferOverflowError`、`TransportError`。`PartialReadError` 派生自 `DeviceTimeoutError`。读取中途的设备故障同样携带 `.partial`；Python 参数错误使用 `ValueError` / `TypeError`。

timeout 单位秒，范围 `(0, 60]`。一次固定长度读取共用一个超时预算。每个 Board 的操作串行执行；预算不包括等待其他调用释放 Board 锁的时间。原生硬件等待释放 GIL，其他 Python 线程可以运行。当前接口为同步阻塞接口，异步程序可用 `asyncio.to_thread`；取消 Python task 不会中断已开始的原生调用。停止和关闭会等待同一 Board 上正在进行的 read 完成或超时。

## 文档

中文文档：[`docs/index.rst`](docs/index.rst)。

```sh
uv sync --locked --all-extras
uv run --no-sync python -m sphinx -n -W --keep-going -b html docs docs/_build/html
```

生成入口：`docs/_build/html/index.html`。构建与维护说明见 [`docs/development.rst`](docs/development.rst)。

## 开发

使用本仓库提交的 `uv.lock` 创建独立环境；包支持 CPython 3.11 及以上版本。

```sh
git clone --branch master --recurse-submodules https://github.com/Omni-Intel/omnibci-python.git
cd omnibci-python
uv sync --locked --all-extras
uv run --no-sync maturin develop
uv run --no-sync python -m pytest -q
uv run --no-sync python .github/scripts/check_ruff.py
cargo test --locked
cargo fmt --check
cargo clippy --locked -- -D warnings
uv run --no-sync maturin build --release --locked --out dist
uv run --no-sync maturin sdist --out dist
```

源码构建需要 Rust/Cargo（建议最新 stable），Windows 需要 MSVC C++ Build Tools；Linux 需要 pkg-config、libudev-dev、libdbus-1-dev。

## Serial trigger dispatch

`TriggerController` uses the shared Rust SDK (`trigger` feature):

```python
from omnibci import TriggerController
print(TriggerController.available_ports())  # candidates, not verified generators
with TriggerController.connect("COM23", timeout=1.0) as trigger:
    trigger.send(7)  # integer code 0..255; 10000 baud, 8N1
```

A successful send confirms host dispatch only, not device reception. Write failures
close the underlying port. Repeated codes and code zero are valid. Context exit closes
the port, including when the experiment raises an exception. Device trigger timestamp
reception is a separate API; this sending interface does not synthesize event times.

硬件事件读取、设备源时间、双队列示例及验证范围见[触发指南](docs/trigger.rst)。

## ESP32 八导阻抗

`Board.scan_impedance_esp32()` 会自动选择扫描方式。

| 固件 | 扫描方式 |
| --- | --- |
| 8CH legacy / EEG-8-V1 的 V0.26.3 及兼容的后续 0.x 版本 | SDK 核验身份并通过只读 `STATUS` 探测后，使用板端扫描。仅支持 SRB1，SRB2 会抛出 `ConfigurationError`。 |
| EEG-8-V2 | 使用 V2 板端扫描，支持 SRB1 和 SRB2。 |
| 旧固件、身份不明或未通过探测 | 主机逐通道执行 `0xA9`。 |

板端扫描由固件决定测量窗口，整轮完成并确认恢复后按通道顺序回调。发送 `ENTER` 后发生错误会抛出异常，不会切换到 A9。主机扫描使用 `window_seconds` 和 `settle_samples`，每完成一个通道就回调。显式调用 `Board.measure_impedance()` 或给示例传入 `--no-auto-scan` 可按原方式同时测量所选通道。

详见 [ESP32 阻抗指南](docs/impedance.rst) 与示例 [`examples/impedance.py`](examples/impedance.py)。
