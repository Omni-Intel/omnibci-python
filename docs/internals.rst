内部接口索引
============

内部接口不保证兼容性，应用程序使用 :doc:`api`。

Python 辅助接口
---------------

``python/omnibci/api.py`` 保留 ``Board`` 及原有导入路径。应用代码可继续从 ``omnibci`` 导入公开类型。各模块的职责如下。

* ``config.py`` 校验配置、设备类型和超时参数。``models.py`` 定义设备信息、快照、触发事件和测量结果。
* ``discovery.py`` 处理串口、BLE 和 ESB 枚举。``samples.py`` 负责样本切片、合并及离线解码。
* ``_impedance_esp32.py`` 和 ``_impedance_stm32.py`` 分别管理两种板卡的测量及故障恢复。``_impedance.py`` 负责停采确认、窗口采集和尾包清理。``impedance.py`` 提供 NumPy 估算算法。

.. list-table::
   :header-rows: 1
   :widths: 55 45

   * - 签名（省略 self / cls）
     - 用途
   * - ``_timeout(value: float) -> float``
     - 校验 timeout 类型、有限性和范围。
   * - ``_combine(batches: list[SampleBatch]) -> SampleBatch | None``
     - 合并同一采集代数和采样率的批次；空列表返回 None。
   * - ``Board.__init__(native_device, device_type="esp32")``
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

``src/lib.rs`` 注册 ``omnibci._native``，类型声明位于 ``python/omnibci/_native.pyi``。
``device.rs`` 持有 SDK 会话，``config.rs`` 转换配置与元数据，``error.rs`` 映射异常。
``discovery.rs`` 提供设备枚举接口，``esb.rs`` 处理 Dongle 探测和选板，``trigger.rs`` 包装触发器。
``decode.rs`` 调用 SDK 离线解析器，和实时采集共用 ``samples.rs`` 封装的缓冲区字典。Python 层将其转换成 SampleBatch，并实现固定长度读取和剩余样本缓存。

.. code-block:: python

   class NativeDevice:
       @staticmethod
       def connect(endpoint: str, timeout: float, device_type: str = "esp32") -> NativeDevice: ...
       def start(self, timeout: float) -> None: ...
       def stop(self, timeout: float) -> None: ...
       def close(self, timeout: float) -> None: ...
       def configure(self, config_json: str, timeout: float) -> None: ...
       def set_lead_off(self, mask: int, timeout: float) -> None: ...
       def scan_impedance_esp32(self, mask: int, series_kohm: float, timeout: float) -> tuple[list[float | None], int, int] | None: ...
       def snapshot_json(self) -> str: ...
       def read(self, timeout: float) -> dict[str, Any]: ...
       def read_triggers_json(self) -> str: ...

   def serial_ports() -> list[str]: ...
   def discover_ble_json(timeout: float, device_type: str = "esp32") -> str: ...
   def discover_dongles_json(timeout: float) -> str: ...
   def decode_frames(data: bytes, gains: tuple[int, ...], device_type: str = "esp32") -> dict[str, Any]: ...

   class NativeTriggerController:
       @staticmethod
       def connect(port: str, timeout: float) -> NativeTriggerController: ...
       @staticmethod
       def available_ports() -> list[str]: ...
       def send(self, code: int) -> None: ...
       def close(self) -> None: ...
       def is_open(self) -> bool: ...

   def decode_triggers_json(data: bytes) -> str: ...

除 ``PartialReadError`` 在 Python 层定义外，公开异常均由原生扩展定义并重新导出。
原生扩展同时提供 ``SDK_VERSION`` 和 ``SDK_REVISION``。

Impedance sample isolation
------------------------------

The ESP32 SDK session now routes confirmed LOFF samples and stop-tail frames
into a separate bounded queue. The native adapter selects ``read_impedance``
while excitation is active; ``Board`` still holds its transaction lock through
configuration, collection, cleanup and restoration. Public ``Board.read`` and
``Board.measure_impedance`` signatures are unchanged. Other threads cannot
consume a measurement window through the same Board.

Python retains the NumPy estimator and its default 4-second, configurable
1–60-second window. The SDK also provides reusable Rust estimation and bounded
window components for Rust consumers; it does not impose a fixed duration or
replace Python's timeout, clipping, all-invalid result or cleanup semantics.
STM32 continues to use its existing Python-side session transaction.
