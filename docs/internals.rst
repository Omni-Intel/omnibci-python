内部接口索引
============

内部接口不保证兼容性，应用程序使用 :doc:`api`。

Python 辅助接口
---------------

``python/omnibci/api.py`` 保留 ``Board`` 及原有导入路径。应用代码可继续从 ``omnibci`` 导入公开类型。各模块的职责如下。

* ``config.py`` 校验配置、设备类型和超时参数。``models.py`` 定义设备信息、快照、触发事件和测量结果。
* ``discovery.py`` 处理串口、BLE 和 ESB 枚举。``samples.py`` 负责样本切片、合并及离线解码。
* ``_impedance/esp32.py`` 和 ``_impedance/stm32.py`` 分别管理两种板卡的测量流程。``_impedance/common.py`` 负责停采确认、窗口采集和异常恢复。``impedance.py`` 提供 NumPy 估算算法。

.. list-table::
   :header-rows: 1
   :widths: 55 45

   * - 签名（省略 self / cls）
     - 用途
   * - ``_timeout(value: float) -> float``
     - 校验 timeout 类型、有限性和范围。
   * - ``_combine(batches: list[SampleBatch]) -> SampleBatch | None``
     - 合并同一采集代数和采样率的批次；空列表返回 None。
   * - ``Board.__init__(native_device, device_type="eeg8")``
     - 初始化原生设备引用、待读队列和锁。
   * - ``Board._ensure_open() -> None``
     - 检查 Board 未关闭。
   * - ``FrontendConfig.__post_init__() -> None``
     - 校验字段，规范化 gains。
   * - ``FrontendConfig._wire() -> dict``
     - 转成原生配置格式，不包含 verified。
   * - ``FrontendConfig._from_wire(value: dict) -> FrontendConfig``
     - 类方法，从原生配置构造数据类。
   * - ``SampleBatch._slice(start: int, stop: int | None = None) -> SampleBatch``
     - 切分样本并保留元信息。
   * - ``SampleBatch._from_wire(data: dict) -> SampleBatch``
     - 类方法，将原生 bytes 缓冲区转换为 NumPy 数组。
   * - ``PartialReadError.__init__(partial: SampleBatch | None)``
     - 保存部分结果并生成异常消息。
   * - ``_trigger_events(value: dict) -> tuple[TriggerEvent, ...]``
     - 将原生事件 JSON 转为保留整数时间的不可变事件元组。

原生扩展
--------

公共包中的 ``omnibci._native`` 按请求延迟导入 ``_omnibci_eeg8``、``_omnibci_eeg32`` 或 ``_omnibci_trigger``。类型声明位于 ``python/omnibci/_native/__init__.pyi``，覆盖三个后端的接口。各扩展从 ``backends/<名称>/src/lib.rs`` 调用共享库 ``src/lib.rs`` 中对应的注册函数。

``device.rs`` 持有 SDK 会话，``config.rs`` 转换配置与元数据，``error.rs`` 映射异常。
``discovery.rs`` 提供设备枚举接口，``esb.rs`` 处理 Dongle 探测和选板，``trigger.rs`` 包装触发器。
``decode.rs`` 调用 SDK 离线解析器，和实时采集共用 ``samples.rs`` 封装的缓冲区字典。Python 层将其转换成 SampleBatch，并实现固定长度读取和剩余样本缓存。

.. code-block:: python

   class NativeDevice:
       @staticmethod
       def connect(endpoint: str, timeout: float, device_type: str = "eeg8") -> NativeDevice: ...
       def start(self, timeout: float) -> None: ...
       def stop(self, timeout: float) -> None: ...
       def close(self, timeout: float) -> None: ...
       def configure(self, config_json: str, timeout: float) -> None: ...
       def set_lead_off(self, mask: int, timeout: float) -> None: ...
       def scan_impedance_esp32(self, mask: int, series_kohm: float, timeout: float) -> tuple[list[float | None], int, int, int] | None: ...
       def snapshot_json(self) -> str: ...
       def capabilities_json(self) -> str | None: ...
       def status_json(self) -> str | None: ...
       def enable_triggers(self, enabled: bool) -> None: ...
       def read(self, timeout: float) -> dict[str, Any]: ...
       def read_triggers_json(self) -> str: ...

   def serial_ports(device_type: str = "eeg8") -> list[str]: ...
   def discover_ble_json(timeout: float, device_type: str = "eeg8") -> str: ...
   def discover_dongles_json(timeout: float) -> str: ...
   def decode_frames(data: bytes, gains: tuple[int, ...], device_type: str = "eeg8", is_ble: bool = False) -> dict[str, Any]: ...

   class NativeTriggerController:
       @staticmethod
       def connect(port: str, timeout: float, baud_rate: int = 10000) -> NativeTriggerController: ...
       @staticmethod
       def available_ports() -> list[str]: ...
       def send(self, code: int) -> None: ...
       def close(self) -> None: ...
       def is_open(self) -> bool: ...
       def baud_rate(self) -> int: ...

   def decode_triggers_json(data: bytes, device_type: str = "eeg32", is_ble: bool = False) -> str: ...

公共包通过 ``errors.py`` 定义设备异常，``samples.py`` 定义 ``PartialReadError``。三个后端用 PyO3 导入同一组 Python 异常类。加载扩展时，将其版本、``SDK_VERSION`` 和 ``SDK_REVISION`` 与核心记录的要求比较。

阻抗样本隔离与恢复
------------------

``Board`` 在配置、采样、清理和恢复期间持有同一把锁，防止其他线程从同一设备读取测量窗口。``measure_impedance()`` 的窗口默认 4 秒，可设为 1–60 秒。Python 层负责采集超时、削波判断、无效结果和 NumPy 估算。

ESP32 主机测量时，SDK 将 LOFF 样本和停采尾包送入独立队列，原生绑定通过 ``read_impedance`` 读取。BLE 停采期间可能收到超过 128 批的尾包。SDK 确认 ``set_lead_off(0)`` 成功后清空阻抗队列，Python 无需逐批读取。只有确认 LOFF 已关闭后才恢复原 BIAS 配置。板端扫描由 SDK 负责退出，失败时不会改用主机测量。

STM32 使用共享 EEG 队列，在确认停采后排空测量尾包，再通过配置写入和回读确认 LOFF 已关闭。两种板卡在无法确认恢复时都会隔离会话，保留原始错误，并把清理期间的异常附加到原始错误的注释中。
