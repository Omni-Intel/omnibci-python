阻抗测量
========

ESP32 + ADS1299 的 8 通道设备提供两种测量接口。

* :py:meth:`omnibci.Board.scan_impedance_esp32` 自动选择板端或主机逐通道扫描，返回 :py:class:`omnibci.ImpedanceScanResult`。
* :py:meth:`omnibci.Board.measure_impedance` 使用主机命令 ``0xA9`` 同时测量选中的通道，返回 :py:class:`omnibci.ImpedanceResult`。

``measure_impedance()`` 会在 Board 锁内保存配置、停采并关闭 BIAS 反馈。
SDK 确认开启 31.25 Hz LOFF 激励后，主机采集一个窗口（默认四秒），再停采、关闭激励并恢复原配置。
测量后设备保持停止状态。调用 ``start()`` 可恢复 EEG 采集。

基本用法
--------

.. code-block:: python

   from omnibci import Board

   with Board.connect("serial://COM5") as board:
       result = board.measure_impedance()  # 默认测量全部已启用通道
       print(f"mask=0x{result.mask:02X} series={result.series_kohm:.2f} kOhm")
       for channel, value in enumerate(result.values_kohm, start=1):
           print(channel, "无效" if value is None else f"{value:.2f} kOhm")
       if result.clipped_mask:
           print(f"削顶通道掩码=0x{result.clipped_mask:02X}")

       # 测量后采集保持停止；不要假定 EEG 会自动恢复。
       board.start()

只测量部分通道时传入位掩码。掩码会与已启用通道求交集：

.. code-block:: python

   result = board.measure_impedance(mask=0x0F, timeout=20)

参数
----

``mask``
   8 位通道掩码，bit 0 对应第 1 通道；默认使用全部已启用通道。
   与 ``enabled_mask`` 求交集后不能为空。

``series_kohm``
   串联电阻补偿值。默认 SRB1 为 9.98 kOhm，SRB2 为 4.40 kOhm。
   显式传值时使用给定值。

``timeout``
   读取指定时长（默认四秒）窗口的总超时，范围 ``(0, 60]`` 秒。LOFF 启停和配置恢复使用
   固定的控制超时。

结果
----

:py:class:`omnibci.ImpedanceResult` 字段：

``mask``
   本次实际测量的通道掩码，已经与已启用通道求交集。

``series_kohm``
   本次使用的串联补偿值。

``values_kohm``
   长度固定为 8 的元组，单位 kOhm。未选中、全量程削顶或有限有效样本
   不足一秒的通道为 ``None``。

``clipped_mask``
   窗口内出现 ADS1299 全量程码的通道掩码，只包含本次 ``mask`` 内的通道。

算法
----

阻抗按 GUI 的 31.25 Hz 正弦/余弦/直流最小二乘拟合计算。ADS1299 交流
LOFF 以 ±6 nA 交替激励，基波峰值为 ``4 * 6 / pi`` nA；拟合幅值除以该
电流后扣除串联电阻。相位使用设备序号，丢帧留下间隔而不会压缩载波。
窗口取最近指定时长（默认四秒）的样本序号区间；任一有效样本达到正负全量程时该通道判为削顶。
每个通道至少需要一秒的有限有效样本。

这些数值是按标称激励电流计算的阻抗估计，与 GUI 一致；电流容差、ADC 响应和
电极特性会影响结果。测量流程通过测试不代表数值已经过已知电阻标定。实测范围见 :doc:`validation`。

失败与恢复
----------

测量前要求配置已确认，且模式为 ``both_bias``、``eeg`` 或 ``no_bias``。
事务失败时 Board 会尽力停止采集、关闭 LOFF 并恢复原配置：

* 清理过程没有其他问题时，原异常保留且不附加 note。
* LOFF 关闭或原配置恢复未确认时，异常附加说明，并关闭该 Board 会话，
  避免在 LOFF 状态不确定时继续 EEG 采集。
* 失败路径不会自动重新开始 EEG 采集。

设备交付的数据超过两秒未送达时会被丢弃并重新累计窗口，避免把过期样本
当作当前阻抗。

可调阻抗窗口
------------

``window_seconds`` 指定采样窗口时长，默认 4 秒，范围为 ``[1, 60]``；
支持小数，按 ``ceil(采样率 * window_seconds)`` 向上取整到采样点。
它不会先等待稳定再采样，缺失样本仍占时间位置；每通道仍须至少一秒有效数据。
``timeout`` 是独立的数据采集超时（最大 60 秒），不会随窗口自动增加；
请为窗口和数据传输预留余量，设置过短可能超时并触发正常清理恢复。

.. code-block:: python

   result = board.measure_impedance(window_seconds=8.0, timeout=15.0)

ESP32 自动阻抗扫描
------------------

建议使用 :py:meth:`omnibci.Board.scan_impedance_esp32`。SDK 根据当前连接选择路径。

* 8CH legacy 和 EEG-8-V1 从 V0.26.3 起支持板端扫描。SDK 核验设备身份后发送只读 ``STATUS`` 查询。USB 还需要设备声明 ``board=legacy`` 或 ``board=v1``。探测成功后仅支持 SRB1，使用 SRB2 会抛出 :py:exc:`omnibci.ConfigurationError`。
* EEG-8-V2 的板端扫描支持 SRB1 和 SRB2（含 V2.02 扩展 B2 幅值解码及固件 3.x ODCP 扫描）。固件扫描所有已启用通道，返回值仅包含请求的通道。
* 旧固件（包括 ``dual-stack_v0.25.4`` 和 V0.26.0 至 V0.26.2）、身份不明或未能确认支持的设备使用主机逐通道扫描。每次只为一个通道开启 ``0xA9`` 激励，避免共用 SRB1 时多路同时激励抬高读数。主机在每个通道测完后关闭激励并恢复 BIAS。

一旦发送 ``ENTER``，扫描失败会抛出异常，不会再尝试 A9。只有确认激励已关闭且原配置已恢复后才会返回结果。
如果无法确认恢复，Board 会关闭当前会话。成功后设备保持停采。

窗口、超时与回调
~~~~~~~~~~~~~~~~

板端的测量窗口由固件决定。``timeout`` 限制整轮板端测量时间，另留最多 6 秒确认退出。
整轮完成并恢复后，``on_channel`` 按通道编号从小到大回调。

主机为每个通道单独计时，采集窗口 ``window_seconds`` 默认为 1.5 秒。
主机丢弃前 ``settle_samples`` 个样本（默认 64 个）后至少保留一秒数据用于拟合，每个通道完成后立即回调。

结果分类
~~~~~~~~

两条路径都返回 :py:class:`omnibci.ImpedanceScanResult`。默认串联电阻补偿为 SRB1 9.98 kΩ、SRB2 4.40 kΩ。
设备报告开路、读数达到开路阈值（默认 300 kΩ）、满量程削顶、固件报告未测（``unmeasured_mask``）或缺少有效载波时，``open_mask`` 对应位置 1，``values_kohm`` 中对应的值为 ``None``。有效零值（``0.0`` kΩ）会正常保留，不会被误判为开路或 ``None``。
``raw_values_kohm`` 只保留实际可用的阈值判断前读数。

.. code-block:: python

   from omnibci import Board

   with Board.connect("serial://COM5") as board:
       result = board.scan_impedance_esp32(
           on_channel=lambda ch, val, is_open, is_clipped: print(
               f"CH{ch}:", "未接" if is_open else f"{val:.1f} kOhm"
           ),
       )
       print(
           f"open_mask=0x{result.open_mask:02X} "
           f"clipped_mask=0x{result.clipped_mask:02X} "
           f"unmeasured_mask=0x{result.unmeasured_mask:02X}"
       )

``examples/impedance.py`` 默认执行自动扫描。传入 ``--rounds 0`` 可持续扫描至按下 Ctrl+C。
传入 ``--no-auto-scan`` 则显式调用 ``measure_impedance()``。
