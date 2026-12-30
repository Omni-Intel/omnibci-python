前端配置
========

本页为 ESP32 八导配置。STM32 使用独立的 :py:class:`omnibci.Stm32Config`，
32 位掩码与 LOFF 约束见 :doc:`stm32`。

:py:class:`omnibci.FrontendConfig` 是不可变数据类，用 ``dataclasses.replace()``
创建修改后的配置。在停止采集时调用 ``configure()``，等待 SDK 确认。

.. code-block:: python

   from dataclasses import replace
   from omnibci import Board

   with Board.connect("serial://COM5") as board:
       print(board.capabilities)
       print(board.session_status)
       config = replace(board.get_config(), gains=(12,) * 8)
       board.configure(config)  # 默认 timeout=12.0 秒以适配 ODCP 协商
       confirmed = board.get_config()
       print(confirmed)
       assert confirmed.verified

字段与默认值
------------

.. list-table::
   :header-rows: 1
   :widths: 20 20 60

   * - 字段
     - 默认值
     - 含义
   * - ``reference``
     - ``"srb1"``
     - 参考模式：``srb1`` 或 ``srb2``。
   * - ``mode``
     - ``"eeg"``
     - 支持 ``both_bias``、``eeg``、``no_bias``、``shorted``、``test``。
   * - ``enabled_mask``
     - ``255``
     - 通道使能位掩码，bit 0 对应第 1 通道。
   * - ``bias_mask``
     - ``255``
     - BIAS 通道选择，必须是已启用通道的子集。
   * - ``srb2_mask``
     - ``0``
     - SRB2 通道选择，必须是已启用通道的子集。
   * - ``gains``
     - ``(24,) * 8``
     - 8 个通道增益，各自允许 1、2、4、6、8、12、24。
   * - ``verified``
     - ``False``
     - SDK 返回的硬件配置确认标志；发送配置时忽略。

三个掩码必须是 0–255 的整数，不能使用布尔值代替。
SRB1 模式下可以保留非零 ``srb2_mask``，实际 SRB2 开关由参考模式控制。
构造时将 ``gains`` 转为元组并校验。

只启用前四个通道：

.. code-block:: python

   from omnibci import FrontendConfig

   config = FrontendConfig(
       enabled_mask=0x0F,
       bias_mask=0x0F,
       srb2_mask=0,
       gains=(24,) * 8,
   )

读取数据仍使用 8 通道数组布局。Legacy/V1 固件 0.26.5 起及 3.x 支持 250、500、1000 Hz（默认 250 Hz）；EEG-8-V2 USB 在固件 3.x（ODDP/ODCP 2.0）下最高支持 **2000 Hz**，BLE 最高 1000 Hz。可通过 ``board.capabilities`` 查看当前设备与链路声明的 ``sample_rates``。先停止采集，再保留现有通道设置并修改采样率。

.. code-block:: python

   from dataclasses import replace

   board.configure(replace(board.get_config(), sample_rate_hz=2000))
   assert board.get_config().sample_rate_hz == 2000

BLE 自动协商 V5 无损帧间压缩，固件 3.x 支持 BLE V6（含可选硬件事件后缀）。离线解码 EEG-8 串口或 BLE 数据时，按录制时的采样率与链路传入 ``decode_frames(..., sample_rate_hz=500, transport="serial")`` 或 ``transport="ble"``。
