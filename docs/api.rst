公开 API 参考
=============

.. py:module:: omnibci
   :synopsis: OmniBCI 设备发现、配置与 EEG 采集。

公开接口均从 ``omnibci`` 导入。安装组合和旧版迁移见 :doc:`installation`。

设备系列与后端
--------------

.. py:class:: DeviceType

   采集产品系列的字符串枚举。``DeviceType.EEG8`` 和 ``DeviceType.EEG32`` 分别对应 ``"eeg8"`` 和 ``"eeg32"``。发现、连接及解码也接受原有参数 ``"esp32"`` 和 ``"stm32"``。

.. py:function:: available_backends() -> list[str]

   按 ``eeg8``、``eeg32``、``trigger`` 的顺序列出可发现的后端模块。仅安装核心时返回空列表。该操作不会导入扩展或打开硬件。

.. py:function:: has_backend(name: str) -> bool

   检查指定模块是否可发现。接受设备系列、旧参数别名和 ``"trigger"``。未知名称返回 False。首次实际调用时才加载扩展并检查版本。

Board
-----

.. py:class:: Board(native_device, device_type="eeg8")

   持有单个设备，用 :py:meth:`connect` 创建。支持 ``with``，退出时关闭设备。

   .. py:classmethod:: connect(device: str | DeviceInfo | DongleInfo | DongleBoardInfo, *, timeout: float = 15.0, device_type: str | None = None) -> Board

      连接设备并等待 SDK 确认就绪。

      :param device: ``serial://PORT``、``ble://KEY``、``esb://PORT[?board=ID]`` 或设备/Dongle 发现返回的对象。
      :param timeout: 连接超时秒数，范围 ``(0, 60]``。ESB 连接的端口枚举、Dongle 探测、选板及会话建立共用这一时限。
      :param device_type: 接受 :py:class:`DeviceType` 或字符串。省略时使用发现对象中的系列，Dongle 固定为 ``"eeg32"``，字符串入口默认为 ``"eeg8"``。

   .. py:staticmethod:: discover(*, transport: str = "serial", timeout: float = 10.0, device_type: str = "eeg8") -> list[DeviceInfo]

      枚举串口候选、扫描 BLE，或探测 ESB Dongle（``transport="esb"``，仅支持 ``device_type="eeg32"``）。
      串口枚举不会连接并验证候选设备；timeout 仍会校验，但不用于串口枚举等待。

   .. py:staticmethod:: list_dongles() -> list[DongleCandidate]

      仅读系统 USB 描述符。候选包含串口名、名称、VID 和 PID，不打开端口或搜索采集板。

   .. py:staticmethod:: inspect_usb(port, *, device_type, controlled_start, ad1_whitelisted=False, features=(2, 0x12, 0x13, 0x20, 0x30, 0x34, 0x40), timeout=3.0) -> UsbInspection

      只读核验板端数据口。调用者必须确认刚完成受控启动、无半条指令且可独占端口，才可传入
      ``controlled_start=True``。八导可用 ``"eeg8"`` 或 ``"esp32"``，三十二导可用 ``"eeg32"`` 或
      ``"stm32"``。仅在已确认 H563 能安全丢弃未知 AD/1 子命令时传入 ``ad1_whitelisted=True``。
      仅核对到旧协议时，``legacy_only`` 为真。

   .. py:staticmethod:: set_usb_rate_pilot(port, *, expected_uid, expected_sps, new_sps, controlled_start=False, qualified_pilot=False) -> UsbRateReport

      仅限 H563 USB 台架。先从独立证据确认试点固件、双向 64 B 请求及 38 B 回执、空闲入口与独占访问。
      只有受控启动且已核实这些条件时才可将两个声明均设为 True。打开串口、切换 DTR、等待静默都不能替代核验。
      指定 Data CDC、完整 32 位十六进制整板 UID，以及 250、500、1000 中不同的预期和目标 SPS。
      仅打开指定的唯一本地 USB 端点。SDK 在该连接核对 UID、能力、基准值和配置修订，最多发出一次 SET。
      链接的 SDK 缺少试点接口时抛出 InvalidStateError。验证失败时不会尝试旧指令或无线链路。

   .. py:staticmethod:: inspect_radio(key, *, transport, peer=None, features=(2, 0x12, 0x13, 0x22, 0x23, 0x24, 0x30, 0x41, 0x42), timeout=15.0) -> RadioInspection

      只核验所选 EEG-32 无线端点。ESB 传 ``transport="esb"``，``key`` 为接收器串口，
      ``peer`` 为所选采集板的 16 位十六进制 E73 ID。BLE 传 ``transport="ble"``，
      ``key`` 为 BLE 搜索结果的 ``DeviceInfo.id``，可传 ``peer`` 追加核对。两者都直接传标识，不加 URI 前缀。

      枚举、核验与释放共用超时时间。核验会短暂使用无线连接，结束后释放。已确认旧握手但首个发现请求无应答时，
      返回只有无线候选的记录。对端不符、断连、回复损坏或收到部分回复后超时均报错。调用不会获取整板写权或启动采集。

   .. py:staticmethod:: discover_dongles(*, timeout: float = 10.0) -> list[DongleInfo]

      探测已连接的 ESB USB Dongle，返回每个接收器的串口、工作模式（``"search"`` / ``"bound"`` / ``"legacy"``）、可选固件版本以及在 ``"search"`` 模式下扫描到的采集板列表。

      所有接收器共用一次调用的超时时间。超时后 SDK 在下一次检查取消信号时停止探测，抛出 ``DeviceTimeoutError``。正在执行的系统端口枚举或串口读写可能稍后才返回。

   .. py:property:: snapshot
      :type: Snapshot

      当前设备状态和采集统计快照。

   .. py:property:: info
      :type: DeviceMetadata | None

      快照中的设备元信息，尚不可用时为 ``None``。

   .. py:property:: capabilities
      :type: Esp32Capabilities | Stm32Capabilities | None

      当前托管会话报告的设备能力摘要。EEG-8 返回 :py:class:`Esp32Capabilities`，
      EEG-32 返回 :py:class:`Stm32Capabilities` 或 ``None`` （旧固件未报告能力表时）。

   .. py:property:: session_status
      :type: Esp32SessionStatus | None

      当前托管会话的状态摘要。EEG-8 返回 :py:class:`Esp32SessionStatus`，EEG-32 返回 ``None``。

   .. py:method:: get_config() -> FrontendConfig | Stm32Config

      返回 SDK 最后确认的硬件配置；没有已确认配置时抛出
      :py:exc:`InvalidStateError`。

   .. py:method:: configure(config: FrontendConfig | Stm32Config, *, timeout: float = 12.0) -> None

      发送配置并等待确认。应在停止采集时调用。默认超时为 12 秒以适配 ODCP 配置协商。
      ``config.verified`` 不参与下发。

   .. py:method:: start(*, timeout: float = 5.0) -> None

      等待 SDK 确认开始采集；成功后清除上次采集的 Python 待读缓存。

   .. py:method:: stop(*, timeout: float = 5.0) -> None

      等待 SDK 确认停止采集，保留未读尾部样本。

   .. py:method:: read(samples: int | None = None, *, timeout: float = 2.0) -> SampleBatch

      ``samples=None`` 时返回一批可用样本，否则返回恰好指定数量的已接收样本。
      指定数量必须为 1–1,000,000 的整数，多余样本留待下次读取。

      :raises PartialReadError: 读取超时，``partial`` 提供已消费的样本或 None。
      :raises OmniBCIError: 设备故障；原生读取抛出的设备异常携带部分结果。
      :raises ValueError: 样本数或 timeout 无效。

   .. py:method:: measure_impedance(*, mask: int | None = None, series_kohm: float | None = None, window_seconds: float = 4.0, timeout: float = 15.0) -> ImpedanceResult

      在 ESP32 或 STM32 上完成一次显式主机侧 8/32 导同时阻抗测量：确认配置、停止采集、关闭 BIAS 回授、
      在选中通道开启 31.25 Hz LOFF（ESP32 上仍为显式主机 ``0xA9`` 控制，不自动选择板端扫描）、采集指定时长（默认 4 秒）、停止并恢复原配置（LOFF 关闭）。
      整个事务持有 Board 锁；返回后设备处于 ready，不自动恢复 EEG。

      :param mask: 8 或 32 位通道掩码，与 ``enabled_mask`` 取交集；省略时使用全部已启用通道。
      :param series_kohm: 串联电阻补偿，ESP32 SRB2 默认 4.40 kΩ，其他默认 9.98 kΩ，有效范围 ``[0, 1000]``。
      :param window_seconds: 窗口时长，范围 ``[1, 60]`` 秒，默认 4；按采样点数向上取整。不是稳定等待时间。
      :param timeout: 采集指定时长（默认 4 秒）窗口的最长时间，范围 ``(0, 60]``。
      :raises ValueError: 参数无效，或 mask 未选中任何已启用通道。
      :raises ConfigurationError: 模式不允许 LOFF 激励。
      :raises InvalidStateError: 配置未确认，或设备状态不允许测量。
      :raises OmniBCIError: 停止、采集或恢复失败。无法确认 LOFF 关闭时，原异常
         附带说明该硬件状态未确认的 note，并关闭 Board。

      估计方法、样本要求和限制见 :doc:`stm32` 的“阻抗测量”一节与 :doc:`impedance`。

   .. py:method:: scan_impedance_esp32(*, mask: int | None = None, series_kohm: float | None = None, window_seconds: float = 1.5, settle_samples: int = 64, open_threshold_kohm: float = 300.0, timeout: float = 15.0, on_channel=None) -> ImpedanceScanResult

      根据固件能力自动选择板端或主机逐通道扫描。8CH legacy 和 EEG-8-V1 从 V0.26.3 起经身份核验及只读
      ``STATUS`` 探测成功后使用板端扫描，仅支持 SRB1。EEG-8-V2 支持 SRB1 和 SRB2。
      旧版或未确认支持的设备使用主机 ``0xA9``。发送 ``ENTER`` 后失败会直接抛出异常，
      不会转为主机测量。成功返回时已恢复原配置，采集保持停止。

      :param mask: 8 位通道掩码，与 ``enabled_mask`` 取交集。省略时使用全部已启用通道。
      :param series_kohm: 串联电阻补偿，范围 0–1000 kΩ。SRB1 默认 9.98 kΩ，SRB2 默认 4.40 kΩ。
      :param window_seconds: 仅作用于主机 ``0xA9`` 路径的单通道采集时长，范围 1–60 秒，默认 1.5 秒（丢弃起稳帧后至少保留 1 秒拟合窗口）。板端窗口由固件决定。
      :param settle_samples: 仅作用于主机 ``0xA9`` 路径的每通道起稳丢弃样本数，非负整数，默认 64 个样本。板端窗口由固件决定。
      :param open_threshold_kohm: 开路阈值，须为有限正数，默认 300 kΩ。达到或超过该值时计入 ``open_mask``。
      :param timeout: 超时秒数，须大于 0 且不超过 60 秒，默认 15 秒。板端路径为整轮扫描预算（另留最多 6 秒用于退出）；主机 ``0xA9`` 路径按每通道计，LOFF 启停与配置恢复使用独立超时。
      :param on_channel: 回调函数，签名 ``(channel, value_kohm, is_open, is_clipped)``，通道编号为 1–8，开路时 ``value_kohm`` 为 ``None``。板端路径在整轮完成并确认恢复后按所选通道编号顺序回调；旧固件主机 ``0xA9`` 路径仍逐通道完成时回调。
      :raises ValueError: 参数无效，或未选中任何已启用通道。
      :raises ConfigurationError: 设备类型、工作模式、测量配置读回不符合要求，或确认支持板端扫描的 8CH legacy/V1 设备在 ``srb2`` 下调用。
      :raises InvalidStateError: 前端配置未确认，或设备状态不允许测量。
      :raises OmniBCIError: 停止、板端扫描执行/退出、采集、LOFF 控制或恢复失败。无法确认退出、LOFF 关闭或配置恢复时，异常附带说明，Board 会关闭。

      路径选择、参数差异、开路判定与示例见 :doc:`impedance`。

   .. py:method:: iter_batches(samples: int | None = None, *, timeout: float = 2.0) -> Iterator[SampleBatch]

      持续调用 :py:meth:`read` 的迭代器，每次读取有独立的 timeout 预算。
      使用前需调用 :py:meth:`start`。迭代器不会自动停止采集或捕获异常。

   .. py:method:: close(*, timeout: float = 6.0) -> None

      显式关闭设备并清除 Python 待读缓存。成功关闭后重复调用直接返回。

   .. py:method:: enable_triggers(enabled: bool = True) -> None

      控制硬件触发事件上报。在 EEG-8 固件 3.x 上可启用或禁用硬件触发事件；
      在 EEG-32 上须处于 ``ready`` 状态且仅接受 ``enabled=True``（传入 ``False`` 抛出
      :py:exc:`ConfigurationError`）。

   .. py:method:: available_montages() -> tuple[MontageSummary, ...]

      返回与当前设备拓扑兼容的电极导联（Montage）列表，首项固定为 ``raw``。

   .. py:method:: set_montage(selection: str | MontageSpec) -> ResolvedMontage

      切换当前会话的电极导联（接受 ``"raw"``、``"auto"``、内置/自定义 ID 或 :py:class:`MontageSpec`）。
      须在停止采集时调用；采集中调用抛出 :py:exc:`InvalidStateError`。

   .. py:property:: montage
      :type: ResolvedMontage

      当前会话生效的解析后电极导联快照。

   .. py:property:: channels
      :type: tuple[ChannelInfo, ...]

      按物理采样列顺序排列的解析后通道元数据。

   .. py:property:: channel_names
      :type: tuple[str, ...]

      按物理采样列顺序排列的有效通道名称（映射后的电极名或原始通道名）。

   .. py:property:: physical_channel_names
      :type: tuple[str, ...]

      按物理采样列顺序排列的物理通道名称（如 ``CH1`` 至 ``CH32``）。

   .. py:method:: channel_index(name: str) -> int

      按电极名或物理通道名（不区分 ASCII 大小写）查找 0 基采样列索引。
      未找到抛出 :py:exc:`ChannelNotFoundError`，存在歧义抛出 :py:exc:`AmbiguousChannelError`。

   .. py:method:: channel_index_by_physical(physical_channel: int) -> int

      按 1 基物理通道号查找 0 基采样列索引。未找到抛出 :py:exc:`ChannelNotFoundError`。

   .. py:method:: indices_by_kind(kind: str) -> tuple[int, ...]

      返回所有信号类型匹配 ``kind``（如 ``"EEG"``、``"EOG"``）的 0 基采样列索引。

   .. py:method:: read_triggers() -> tuple[TriggerEvent, ...]

      取走当前已排队的 EEG-8（固件 3.x）或 EEG-32 硬件事件，不等待新事件；没有事件时返回空元组。
      与 EEG 队列独立，应在采集中定期轮询。事件可能晚于锚点样本到达，需按
      generation 和 sequence 关联，见 :doc:`trigger`。

      事件队列容量为 16,384；溢出使采集故障，已保留事件仍可排空，之后的空事件
      读取报告 :py:exc:`BufferOverflowError`。STOP 保留尾事件，成功 START
      清空上一代事件。
      本方法仍需等待同一 Board 的操作锁，“不等待”不代表可抢占正在进行的 read。

   .. py:method:: __enter__() -> Board

      检查设备未关闭并返回自身。

   .. py:method:: __exit__(exc_type, exc, tb) -> bool

      调用 ``close()``，返回 False，不吞掉上下文中的异常。
      若已有异常且清理也失败，清理错误作为 note 附加到原异常。

只读核验结果
------------

.. py:class:: DongleCandidate

   被动枚举的接收器，字段为 ``port``、``name``、``vid``、``pid``。模式和附近的板需另行探测。

.. py:class:: TargetInspection

   一次核验中的一个目标。``target`` 标识主控 (00)、E73 (02) 或接收器 (03)。
   ``vendor_id``、``product_id``、``board_id``、``revision`` 和对应的来源字段来自该目标的应答。
   缺失字段保留 ``None``。``generation`` 为主机连接代次，``boot_id`` 和 ``path_id`` 为目标报告的启动和路径代次。
   ``uid`` 以 32 位十六进制字符串保存，``board_uid`` 只返回主控声明的持久 UID。

   .. py:method:: supports(feature_id: int) -> bool | None

      已声明支持返回 ``True``，明确不支持返回 ``False``，未查询或证据不足返回 ``None``。
      可通过 ``features`` 读取参数与链路限制。两种核验的 ``features`` 入参最多 128 项，编号范围为 0 到 65534。

      每个 ``FeatureInfo`` 的 ``available``、``enabled`` 和 ``reason`` 分别表示核验当时是否可用、
      是否已启用和原始原因码。未提供的字段为 ``None``。设备支持某项功能时，它仍可能因占用而暂时不可用。

   .. py:attribute:: effective_rates

      查询功能 ``0x0002`` 时，本目标的采样率参数与当前传输声明的交集，单位为 SPS。
      ``None`` 表示证据不足或没有查询，空元组表示两份声明没有共同采样率。
      不合并其他目标或历史链路的采样率，此字段也不表示设备当前的设置值。

.. py:class:: UsbInspection

   继承 :py:class:`TargetInspection`，描述板端 USB 主控。旧固件的握手结果不补造板型和能力。

.. py:class:: UsbRateReport

   ``state`` 为 ``not_sent``、``rejected``、``unknown`` 或 ``verified``。
   前两项分别表示未发 SET 和设备明确拒绝。仅 ``verified`` 携带 ``applied_sps`` 与
   ``applied_revision``。此时设备已完成硬件读回，SDK 已核对原事务、新值与修订。
   ``unknown`` 时保留整数 ``pending_txid``，未尝试关闭，禁止根据新连接读出的同值推断成功。
   其他状态中 ``closed`` 单独表示会话关闭是否已确认。关闭失败时保留 ``close_error``，
   之前已核验的写入仍然有效。遇到错误或未知结果时不要重试写入。

.. py:class:: RadioInspection

   ``key`` 和 ``peer`` 分别记录端点与 E73 无线标识。``targets`` 为逐跳记录，
   ``board``、``board_uid``、``supports(feature_id)`` 只取主控信息。仅在两次 ``board_uid`` 均非空且相等时按同板关联。
   ``complete`` 表示当时的路径证据完整，BLE 要求 00 和 02，ESB 还要求 03。历史记录不能用于恢复控制会话。

DeviceInfo
----------

.. py:class:: DeviceInfo(id: str, name: str, transport: str, address: str, rssi_dbm: int | None = None, device_type: str = "eeg8", peripheral_uuid: str | None = None)

   设备发现结果，不可变数据类。

   .. py:attribute:: device_type
      :type: DeviceType

      规范化后的产品系列。可直接将发现对象传给 :py:meth:`Board.connect`。

   .. py:attribute:: id
      :type: str

      连接使用的设备标识。

   .. py:attribute:: name
      :type: str

      显示名称。

   .. py:attribute:: transport
      :type: str

      ``"serial"``、``"ble"`` 或 ``"esb"``。

   .. py:attribute:: address
      :type: str

      设备地址信息，不应假设 BLE 地址就是连接 key。在 macOS CoreBluetooth 上可能为占位地址 ``00:00:00:00:00:00``。

   .. py:attribute:: rssi_dbm
      :type: int | None

      BLE 或 ESB Dongle 扫描到的信号强度，缺失或串口设备为 None。

   .. py:attribute:: peripheral_uuid
      :type: str | None

      BLE 外设 UUID（当可用或可从 ``id`` 推导时）；串口或 ESB 设备为 None。

   .. py:property:: ble_peripheral_uuid
      :type: str | None

      规范化后的 BLE 外设 UUID，不可用或为全零 nil UUID 时返回 None。

   .. py:property:: display_address
      :type: str | None

      适合界面展示的地址：非 BLE 返回 ``address``；BLE 在 ``address`` 非占位地址时返回 ``address``，否则回退至 :py:attr:`ble_peripheral_uuid`。

   .. py:property:: endpoint
      :type: str

      根据 transport 和 id 生成的连接字符串。

会话能力与状态
--------------

.. py:class:: Esp32ImpedanceCapability(odcp_scan, odcp_continuous, srb1, srb2, dynamic_bias, legacy_b0, legacy_a9)

   EEG-8 阻抗测量能力标志，不可变数据类，作为 :py:class:`Esp32Capabilities` 中 ``impedance`` 字段的值。

.. py:class:: Esp32Capabilities(board, board_id, uid, protocol_mode, writable, channels, sample_rates, gains, per_channel_gain, srb2_supported, input_modes, bias_modes, live_loff, impedance, trigger_input, trigger_usb, trigger_ble, ble_codecs, ble_format_eeg, ble_format_triggers)

   EEG-8 托管会话能力摘要，不可变数据类，由 :py:attr:`Board.capabilities` 返回。
   包含板型（``"legacy"`` / ``"v1"`` / ``"v2"`` / ``"unspecified"`` / ``"other"``）、
   ``sample_rates``、``gains``、``impedance``、``trigger_input`` / ``trigger_usb`` / ``trigger_ble``
   以及 BLE 编码格式等信息。
   ``input_modes``、``bias_modes`` 和 ``ble_codecs`` 均为协议编号组成的整数元组。

   .. py:method:: ble_format(*, events: bool = False) -> str | None

      返回该设备在 BLE 链路下对应的 EEG 或含硬件事件数据帧格式名称（如 ``"V5"`` / ``"V6"``），不支持时返回 ``None``。

.. py:class:: Esp32SessionStatus(owned, lease_seconds, device_state, config_revision, active_epoch, active_task)

   EEG-8 托管会话状态摘要，不可变数据类，由 :py:attr:`Board.session_status` 返回。
   ``owned`` 为布尔值，其余字段均为整数。``device_state`` 和 ``active_task`` 保留 SDK 返回的数值，包括 0。

.. py:class:: Stm32Capabilities(route, table_revisions, sample_rates, impedance_scan, impedance_continuous, live_loff, battery_voltage, sd_status, sd_control)

   EEG-32 托管会话能力摘要，不可变数据类，由 :py:attr:`Board.capabilities` 返回。
   ``route`` 为 ``"usb"``、``"ble"``、``"esb"`` 或 ``"other"``，``sample_rates`` 为当前链路声明的可用采样率元组。
   ``table_revisions`` 按目标编号升序保存不可变的整数对，例如 ``((0, 257), (2, 258))``。
   可用 ``dict(caps.table_revisions)[2]`` 查询目标 2 的版本号。

DongleInfo 与 DongleBoardInfo
-----------------------------

.. py:class:: DongleBoardInfo(id: str, port: str, rssi_dbm: int | None = None, owner: str | None = None)

   在 ``"search"`` 模式 ESB Dongle 上扫描到的单块 STM32/E73 采集板，不可变数据类。

   .. py:attribute:: id
      :type: str

      16 位十六进制硬件 ID（例如 ``"A344B3C4FCB2E83F"``）。

   .. py:attribute:: port
      :type: str

      对应 ESB Dongle 的串口名。

   .. py:attribute:: rssi_dbm
      :type: int | None

      接收器测得的广播信号强度；旧版接收器不支持时为 None。

   .. py:attribute:: owner
      :type: str | None

      双模 E73 固件广播的无线会话占用状态（``"idle"``、``"ble"``、``"esb"`` 或 ``"draining"``）；旧版固件未上报时为 None。

   .. py:property:: is_occupied
      :type: bool

      当 ``owner`` 非 ``None`` 且非 ``"idle"`` 时返回 ``True``。

   .. py:property:: endpoint
      :type: str

      连接字符串 ``esb://{port}?board={id}``。

.. py:class:: DongleInfo(port: str, mode: str, firmware_version: str | None = None, boards: tuple[DongleBoardInfo, ...] = ())

   单个 ESB USB Dongle 的探测结果，不可变数据类。

   .. py:attribute:: port
      :type: str

      ESB Dongle 串口名。

   .. py:attribute:: mode
      :type: str

      ``"search"``、``"bound"`` 或 ``"legacy"``。

   .. py:attribute:: firmware_version
      :type: str | None

      Dongle 报告的固件版本；旧版接收器返回 None。

   .. py:attribute:: boards
      :type: tuple[DongleBoardInfo, ...]

      ``"search"`` 模式下扫描到的采集板元组。

   .. py:property:: endpoint
      :type: str

      接收器地址 ``esb://{port}``。采集时请使用所选板子的 ``DongleBoardInfo.endpoint`` 或含板子 ID 的地址。

ComponentFirmware
-----------------

.. py:class:: ComponentFirmware(version: str | None = None, revision: str | None = None, dirty: bool | None = None, state: str = "", protocol: str = "")

   单个组件独立报告的固件来源信息，不可变数据类。
   由 :py:attr:`DeviceMetadata.stm32` 或 :py:attr:`DeviceMetadata.e73` 提供。

   .. py:attribute:: version
      :type: str | None

      组件固件版本；不可用时为 None。

   .. py:attribute:: revision
      :type: str | None

      组件报告的 Git revision；未知或不可用时为 None。

   .. py:attribute:: dirty
      :type: bool | None

      工作区是否有未提交修改；未知或不可用时为 None。

   .. py:attribute:: state
      :type: str

      ``available``、``unsupported``、``timeout`` 或 ``read_failed``。

   .. py:attribute:: protocol
      :type: str

      该组件报告的协议信息。

DeviceMetadata
--------------

.. py:class:: DeviceMetadata(firmware: str, hardware: str, protocol: str, stm32: ComponentFirmware | None = None, e73: ComponentFirmware | None = None, device_type: DeviceType | None = None, model: str | None = None, mcu: str | None = None)

   设备报告的版本信息，不可变数据类。顶层字段保留原有 ESP32 含义；
   ``stm32`` 和 ``e73`` 分别提供各组件独立报告的信息。

   .. py:attribute:: device_type
      :type: DeviceType | None

      当前连接的产品系列。旧版元数据可能没有此字段。

   .. py:attribute:: model
      :type: str | None

      可从设备报告中确认的具体板型。SDK 会话快照可能缺少板型，此时为 None。固件版本和 MCU 均不能唯一确定硬件修订版。

   .. py:attribute:: mcu
      :type: str | None

      硬件信息中可识别的采集芯片，例如 ESP32-C3 或 STM32H563。未知时为 None。

   .. py:property:: firmware_version
      :type: str | None

      优先使用采集 MCU 独立报告的版本，缺失时返回原始固件文本，空值返回 None。

   .. py:attribute:: firmware
      :type: str

      固件版本信息。

   .. py:attribute:: hardware
      :type: str

      硬件信息。

   .. py:attribute:: protocol
      :type: str

      协议信息。

   .. py:attribute:: stm32
      :type: ComponentFirmware | None

      STM32 组件信息；非 STM32 设备或尚未报告时为 None。

   .. py:attribute:: e73
      :type: ComponentFirmware | None

      E73 组件信息；USB 或非 E73 连接为 None。

FrontendConfig
--------------

.. py:class:: FrontendConfig(reference="srb1", mode="eeg", enabled_mask=255, bias_mask=255, srb2_mask=0, gains=(24, 24, 24, 24, 24, 24, 24, 24), verified=False, sample_rate_hz=250)

   不可变配置数据类。构造时校验参数，无效值抛出 ValueError。
   具体约束和示例见 :doc:`configuration`。

   .. py:attribute:: sample_rate_hz
      :type: int

      允许 ``250``、``500``、``1000`` 或 ``2000`` Hz（默认 ``250``）。
      Legacy/V1 固件 0.26.5 起及 3.x 支持 250/500/1000 Hz；EEG-8-V2 USB 在固件 3.x 下支持最高 2000 Hz，BLE 最高 1000 Hz。
      实际可用档位以 :py:attr:`Board.capabilities` 为准。
      速率和通道配置分两步确认。若后一步失败，重新读取配置以核对实际速率。

   .. py:attribute:: reference
      :type: str

      ``srb1`` 或 ``srb2``。

   .. py:attribute:: mode
      :type: str

      ``both_bias``、``eeg``、``no_bias``、``shorted`` 或 ``test``。

   .. py:attribute:: enabled_mask
      :type: int

      通道使能掩码。

   .. py:attribute:: bias_mask
      :type: int

      BIAS 通道掩码。

   .. py:attribute:: srb2_mask
      :type: int

      SRB2 通道掩码。

   .. py:attribute:: gains
      :type: tuple[int, ...]

      8 个通道增益。

   .. py:attribute:: verified
      :type: bool

      SDK 返回的配置确认标记。

Stm32Config
-----------

.. py:class:: Stm32Config(mode="both_bias", enabled_mask=4294967295, bias_mask=4294967295, loff_mask=0, gains=(24,) * 32, verified=False, sample_rate_hz=250)

   STM32 32 导不可变配置。mode 使用 ``both_bias``、``eeg``、``no_bias``、
   ``shorted`` 或 ``test`` 字符串，掩码为 32 位整数；BIAS/LOFF 必须是 enabled
   的子集，LOFF 只用于前三种模式。
   gains 为 32 个允许的 PGA 增益，``sample_rate_hz`` 允许 ``250``、``500`` 或
   ``1000``（默认 ``250``），verified 表示实际硬件确认，不参与下发。
   用法与固件限制见 :doc:`stm32`。

ImpedanceResult
---------------

.. py:class:: ImpedanceResult(mask, series_kohm, values_kohm, clipped_mask)

   :py:meth:`Board.measure_impedance` 返回的不可变结果。

   .. py:attribute:: mask
      :type: int

      实际使用的 32 位 LOFF 通道掩码，已与 ``enabled_mask`` 取交集。

   .. py:attribute:: series_kohm
      :type: float

      本次补偿使用的串联电阻，单位 kΩ。

   .. py:attribute:: values_kohm
      :type: tuple[float | None, ...]

      8 或 32 个通道的阻抗，长度与设备一致，单位 kΩ。
      未选中、削顶或有效样本不足 1 秒的通道为 None。

   .. py:attribute:: clipped_mask
      :type: int

      窗口内出现 ADS1299 满量程码的已选通道掩码。

ImpedanceScanResult
-------------------

.. py:class:: ImpedanceScanResult(mask, series_kohm, values_kohm, raw_values_kohm, open_mask, clipped_mask, open_threshold_kohm=300.0, unmeasured_mask=0)

   :py:meth:`Board.scan_impedance_esp32` 返回的不可变结果数据类。

   .. py:attribute:: mask
      :type: int

      本次实际扫描的 8 位通道掩码，已与 ``enabled_mask`` 取交集。

   .. py:attribute:: series_kohm
      :type: float

      本次补偿使用的串联电阻，单位 kΩ。

   .. py:attribute:: values_kohm
      :type: tuple[float | None, ...]

      长度固定为 8 的元组，单位 kΩ。低于 ``open_threshold_kohm`` 的已接通道报告估计阻抗（保留有效 ``0.0`` kΩ 读数）；
      未选中、开路、削顶或无有效载波的通道为 None。

   .. py:attribute:: raw_values_kohm
      :type: tuple[float | None, ...]

      长度固定为 8 的元组，保留开路阈值判定前的原始拟合阻抗估计（单位 kΩ）；
      未选中、削顶或有效样本不足 1 秒的通道为 None。

   .. py:attribute:: open_mask
      :type: int

      本次扫描判为开路的已选通道掩码（拟合阻抗 ``>= open_threshold_kohm``、
      满量程削顶、未测或无有效载波）。

   .. py:attribute:: clipped_mask
      :type: int

      窗口内出现 ADS1299 满量程码的已选通道掩码。

   .. py:attribute:: open_threshold_kohm
      :type: float

      本次开路判定使用的阻抗阈值，单位 kΩ，默认 ``300.0``。

   .. py:attribute:: unmeasured_mask
      :type: int

      固件报告未测量的通道掩码（默认 ``0``）。未测通道同时计入 ``open_mask``，对应 ``values_kohm`` 为 ``None``。

SampleBatch
-----------

.. py:class:: SampleBatch(eeg_uv, raw_counts, sequence, valid, sample_indices, status, mode, generation, sample_rate_hz, received_at, source_timestamp_us=None, source_timestamp_valid=None)

   批次数据类，通常由 :py:meth:`Board.read` 或 :py:func:`decode_frames` 返回。
   字段不可重新赋值；SDK 返回的数组只读。手工构造不会冻结或校验其他数组的类型
   和形状；两个源时间数组校验长度，省略时生成等长零值和全 False 掩码。

   .. py:attribute:: eeg_uv
      :type: NDArray

      float32，形状 ``(N, 8)`` 或 STM32 的 ``(N, 32)``，按各通道增益换算的微伏值。

   .. py:attribute:: raw_counts
      :type: NDArray

      int32，形状 ``(N, 8)`` 或 STM32 的 ``(N, 32)``，ADS1299 有符号 24 位原始计数。

   .. py:attribute:: sequence
      :type: NDArray

      uint32，形状 ``(N,)``，设备序号。

   .. py:attribute:: valid
      :type: NDArray

      bool，形状 ``(N,)``，固件有效标志；不会自动剔除无效样本。

   .. py:attribute:: sample_indices
      :type: NDArray

      uint64，形状 ``(N,)``，采集内样本索引，保留丢包间隔。

   .. py:attribute:: status
      :type: NDArray

      uint8，形状 ``(N, 3)`` 或 STM32 的 ``(N, 12)``，ADS 状态字节。

   .. py:attribute:: mode
      :type: NDArray

      uint8，形状 ``(N,)``，固件模式编号。

   .. py:attribute:: generation
      :type: int

      采集会话代数。

   .. py:attribute:: sample_rate_hz
      :type: int

      采样率（EEG-8 支持 250、500、1000 或 2000 Hz；EEG-32 支持 250、500 或 1000 Hz）。

   .. py:attribute:: received_at
      :type: float

      主机单调时钟上的近似 SDK 交付时间，合批取最后一批。

   .. py:property:: sample_time_s
      :type: NDArray

      float64，形状 ``(N,)``，由样本索引除以采样率计算的相对时间。

   .. py:attribute:: source_timestamp_us
      :type: NDArray

      uint32，形状 ``(N,)``，设备微秒时间的低 32 位；不可用时为 0。
      必须结合 source_timestamp_valid 判断，0 可以是有效回绕值。
      相邻差值按模 ``2^32`` 计算；不是主机时钟或 UTC。STM32 和 ESP32 0.26.1 报告 DRDY 时间；更早的 ESP32 serial-v1 固件报告组帧时间，不能仅凭字段存在推断采样时刻。

   .. py:attribute:: source_timestamp_valid
      :type: NDArray

      bool，形状 ``(N,)``，标记对应源时间字段是否可用，不保证其为 DRDY 时间；STM32 和 ESP32 帧均可为 True。
      由 SDK 返回时，两个源时间数组与其他样本数组一样只读，并随合批、切片保留。

   .. py:attribute:: montage
      :type: ResolvedMontage | None

      该批次冻结的解析后电极导联快照。实时采集随 ``start()`` 冻结，离线 :py:func:`decode_frames` 默认为对应通道数的 Raw 导联；
      切片与合批均保留此快照。``eeg_uv`` 的形状 ``(N, C)`` 和物理列顺序永远不会因切换导联而改变。

   .. py:method:: __len__() -> int

      支持 ``len(batch)``，返回样本数。

TriggerTiming
-------------

.. py:class:: TriggerTiming(trigger_timestamp_us, anchor_timestamp_us)

   不可变数据类。Python 整数保留设备时间的全部位数，字段单位均为微秒。

   .. py:attribute:: trigger_timestamp_us
      :type: int

      触发包起始位 ISR 的 uint64 设备时间，不是主机发送、到达或刺激呈现时间。

   .. py:attribute:: anchor_timestamp_us
      :type: int

      首个不早于触发起始时刻的实际 EEG DRDY 时间低 32 位（uint32）。
      与触发时间低 32 位做回绕运算，不能直接把 64 位触发值减去截断锚点。

TriggerEvent
------------

.. py:class:: TriggerEvent(generation, code, sequence, source_timestamp_ms, timing)

   STM32 硬件事件，不可变数据类，由 :py:meth:`Board.read_triggers` 或
   :py:func:`decode_triggers` 返回。构造参数均必填，可选字段显式传 None。

   .. py:attribute:: generation
      :type: int

      uint64 采集代数；离线解码为 0，不代表现场实时会话。

   .. py:attribute:: code
      :type: int

      保留协议的 uint16 事件码；当前外部串口发送协议使用 0～255，含 0 和重复码。

   .. py:attribute:: sequence
      :type: int

      锚点 EEG 样本的 uint32 序号；一个锚点可关联多个事件。

   .. py:attribute:: source_timestamp_ms
      :type: int | None

      兼容旧接口的毫秒设备时间低 32 位；不可用时为 None。

   .. py:attribute:: timing
      :type: TriggerTiming | None

      微秒触发时间及 DRDY 锚点；不可用时为 None。不要从主机收包时间伪造。

Snapshot
--------

.. py:class:: Snapshot(state, metadata, config, generation, samples, missing_samples, crc_errors, ble, error)

   不可变快照数据类；``ble`` 字典的内容仍可修改。

   .. py:attribute:: state
      :type: str

      SDK 状态名称的小写字符串。

   .. py:attribute:: metadata
      :type: DeviceMetadata | None

      设备信息。

   .. py:attribute:: config
      :type: FrontendConfig | Stm32Config | None

      已确认的前端配置。

   .. py:attribute:: generation
      :type: int

      采集会话代数。

   .. py:attribute:: samples
      :type: int

      SDK 样本计数。

   .. py:attribute:: missing_samples
      :type: int

      缺失样本计数。

   .. py:attribute:: crc_errors
      :type: int

      CRC 错误计数。

   .. py:attribute:: ble
      :type: dict[str, int]

      SDK BLE 统计字典。

   .. py:attribute:: error
      :type: str | None

      错误描述，没有错误时为 None。

离线函数
--------

.. py:function:: decode_frames(data: bytes, *, gains: tuple[int, ...] | None = None, device_type: str = "eeg8", sample_rate_hz: int | None = None, transport: str = "serial") -> SampleBatch

   解码完整原始协议缓冲区，不访问硬件。

   :param data: 原始协议字节流（串口或 ESB 原始帧、EEG-8 BLE 数据块、EEG-32 E73 BLE V3 封包）。
   :param gains: 采集时的 8 或 32 个通道增益；省略时按设备类型使用每通道 24。
   :param device_type: 选择 ``"eeg8"`` 或 ``"eeg32"`` 对应的原始协议。
   :param sample_rate_hz: EEG-8 串口帧不含采样率，按录制时的速率传入（250/500/1000/2000 Hz，默认 250 Hz）。EEG-32 自动从帧中读取。
   :param transport: 传输类型，允许 ``"serial"``（默认）、``"ble"`` 或 ``"esb"``（``"esb"`` 仅限 ``"eeg32"``）。对 ``"eeg8"`` 传入 ``transport="ble"`` 可解码 BLE V5/V6 数据块。

   跳过 CRC 错误帧，丢弃末尾不完整帧。
   EEG-32 的 ``transport="ble"`` 接收同一会话的连续 E73 V3 封包，检查内外两层 CRC，
   按块编号排序并去除重传副本。已解封并排好序的 STM32 帧请用 ``transport="serial"``。
   混合会话、同一块编号对应不同有效载荷或块编号跨度达到半个 32 位编号空间时抛出 ``ValueError``。
   EEG-32 缓冲区含多种采样率时抛出 ``ValueError``，请按采样率分段解码。
   参数类型错误或配置无效会抛出 TypeError / ValueError。

.. py:function:: decode_triggers(data: bytes, *, device_type: str = "eeg32", transport: str = "serial") -> tuple[TriggerEvent, ...]

   离线解码完整原始协议缓冲区中的硬件事件，不访问设备。
   支持 EEG-32 串口/ESB 帧、E73 BLE V3 封包（输入要求与 :py:func:`decode_frames` 相同）
   以及 EEG-8 固件 3.x 串口（48 字节触发帧）和 BLE V6 含硬件事件后缀的数据块
   （传 ``device_type="eeg8", transport="ble"``）。
   每次创建独立解析器；CRC 错误包与末尾不完整包不返回，半包不跨调用保留。
   返回 generation 为 0 的事件，源时间保持整数精度。

触发发送
--------

.. py:class:: TriggerController(port: str, *, timeout: float = 1.0, baud_rate: int = 10000)

   持有外部发送板的串口，使用 8N1、无流控和三字节二进制协议。默认 10000 baud（适用于 EEG-32 与 EEG-8-V2），
   EEG-8-V1 需传 ``baud_rate=1200``（即 ``TriggerController.EEG8_V1_BAUD_RATE``）；EEG-8-V0 无触发输入。
   可直接构造或用 :py:meth:`TriggerController.connect` 创建，支持 with。
   端口、timeout 或 baud_rate 参数无效（包括类型非法）时报告 ValueError；底层 I/O
   失败报告 :py:exc:`TransportError`。不提供设备接收确认或实时调度保证。

   .. py:attribute:: DEFAULT_BAUD_RATE
      :type: int
      :value: 10000

      默认触发波特率（10000 baud），适用于 EEG-32 与 EEG-8-V2。

   .. py:attribute:: EEG8_V1_BAUD_RATE
      :type: int
      :value: 1200

      EEG-8-V1 使用的触发波特率（1200 baud）。

   .. py:attribute:: ESP32_8CH_BAUD_RATE
      :type: int
      :value: 1200

      ``EEG8_V1_BAUD_RATE`` 的兼容别名（1200 baud）。

   .. py:classmethod:: connect(port: str, *, timeout: float = 1.0, baud_rate: int = 10000) -> TriggerController

      打开实际发送板串口，如 COM23；它与采集板 Data CDC/DFU 端口不同。
      timeout 是有限秒数，范围 ``(0, 60]``，不接受 bool；``baud_rate`` 须为正整数，不接受 bool。

   .. py:staticmethod:: available_ports() -> list[str]

      枚举串口候选，不验证哪个属于发送板。枚举失败报告 TransportError。

   .. py:property:: baud_rate
      :type: int

      当前串口连接使用的波特率。

   .. py:property:: is_open
      :type: bool

      是否仍持有打开的串口，不表示设备在线或收到事件。

   .. py:method:: send(code: int) -> None

      code 必须是 Python int 且在 0～255 内；拒绝 bool 等类型及越界值，报告
      ValueError。发送成功只确认主机写入/flush。关闭后发送、写入或 flush
      失败报告 TransportError；I/O 失败后底层串口关闭，重试需重新连接。

   .. py:method:: close() -> None

      释放串口，可重复调用。正常 I/O 清理由 SDK 执行，内部锁故障仍可报告
      TransportError。

   .. py:method:: __enter__() -> TriggerController

      返回自身，不重新打开已关闭的控制器。

   .. py:method:: __exit__(exc_type, exc_value, traceback) -> None

      调用 close，不抑制实验异常；与 Board 的退出实现不同，未附加清理错误 note。

异常
----

.. py:exception:: OmniBCIError

   继承 Exception。SDK 设备异常的共同基类。

.. py:exception:: BackendNotInstalledError

   继承 :py:exc:`OmniBCIError`。缺少后端时提示安装命令。扩展版本冲突或加载失败会保留相应的导入错误。

.. py:exception:: DeviceTimeoutError

   继承 :py:exc:`OmniBCIError`，设备操作超时。

.. py:exception:: PartialReadError(partial: SampleBatch | None)

   继承 :py:exc:`DeviceTimeoutError`，读取超时。

   .. py:attribute:: partial
      :type: SampleBatch | None

      本次调用已消费的部分样本，没有时为 None。

.. py:exception:: InvalidStateError

   继承 :py:exc:`OmniBCIError`，设备状态不允许当前操作。

.. py:exception:: ConfigurationError

   继承 :py:exc:`OmniBCIError`，设备配置错误。

.. py:exception:: ChannelLookupError

   继承 :py:exc:`ConfigurationError`，导联通道查找失败基类。

.. py:exception:: ChannelNotFoundError

   继承 :py:exc:`ChannelLookupError`，未找到匹配的电极名或物理通道号。

.. py:exception:: AmbiguousChannelError

   继承 :py:exc:`ChannelLookupError`，名称匹配到多个通道存在歧义。

电极导联（Montage）
-------------------

.. py:class:: ScalpPos(x: float, y: float)

   归一化二维头皮坐标（``[-1.0, 1.0]``），不可变数据类。

.. py:class:: WiringInfo(designator: str | None = None, plug: str | None = None, pin: int | None = None, ain: str | None = None)

   可选板级/接插件走线元数据，不可变数据类。

.. py:class:: MarkerSpec(role: str, electrode: str, pos: ScalpPos | None = None, note: str | None = None)

   非采样电极标记（如 ``REF``、``BIAS``、``GND``），不可变数据类。

.. py:class:: ChannelInfo(index: int, physical_channel: int, physical_name: str, name: str, electrode: str | None, mapped: bool, kind: str, position: ScalpPos | None, ref_electrode: str | None, wiring: WiringInfo | None, bdf_label: str)

   单个采样列的解析后通道元数据，不可变数据类。

.. py:class:: MontageSummary(id: str, name: str, channel_count: int, origin: str, revision: str | None = None, description: str | None = None, has_positions: bool = False)

   可选导联的轻量摘要，不可变数据类。

.. py:class:: DeviceTopology(target: str, channel_count: int, physical_channels: tuple[int, ...] = (), base_labels: tuple[str, ...] = (), base_kinds: tuple[str, ...] = (), is_offset_slot: bool = False, is_external_stream: bool = False)

   用于离线导联解析的硬件或流拓扑描述，不可变数据类。提供 ``stm32()``、``e73_ble_32()``、``esp32()`` 与 ``emg_8ch()`` 工厂方法。

.. py:class:: MontageSpec(schema, id, name, channel_count, targets, mapping_policy, markers, display_order, channels, revision=None, description=None)

   经 SDK 校验的导联规范（``omni_montage_v1``），不可变数据类。

   .. py:classmethod:: from_toml(text: str) -> MontageSpec

      解析并校验 TOML 导联配置文本。

   .. py:method:: resolve(topology: DeviceTopology) -> ResolvedMontage

      针对指定 :py:class:`DeviceTopology` 解析导联。

.. py:class:: ResolvedMontage(id, name, origin, selection_origin, channels, markers, display_order, revision=None, description=None)

   绑定到会话与样本批次的不可变解析后导联快照。提供 ``channel_names``、``physical_channel_names`` 属性，
   以及 ``channel_index(name)``、``channel_index_by_physical(physical_channel)`` 与 ``indices_by_kind(kind)`` 方法。

.. py:function:: list_montages() -> tuple[MontageSummary, ...]

   列出所有内置导联摘要。

.. py:function:: get_montage(montage_id: str) -> MontageSpec

   按 ID 获取内置导联规范；未知 ID 抛出 :py:exc:`ConfigurationError`。

.. py:exception:: DisconnectedError

   继承 :py:exc:`OmniBCIError`，设备断开或已关闭。

.. py:exception:: BufferOverflowError

   继承 :py:exc:`OmniBCIError`，接收队列溢出。

.. py:exception:: TransportError

   继承 :py:exc:`OmniBCIError`，传输或底层工作线程错误。

版本常量
--------

.. py:data:: __version__
   :type: str

   Python 包版本。

.. py:data:: SDK_VERSION
   :type: str

   核心要求的 Rust SDK 版本。后端加载时核对包版本、SDK 版本和提交标识。

.. py:data:: SDK_REVISION
   :type: str

   绑定记录的 Rust SDK Git 提交标识。
