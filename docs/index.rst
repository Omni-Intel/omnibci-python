OmniBCI Python SDK
==================

安装 ``omnibci[eeg8]`` 或 ``omnibci[eeg32]`` 使用相应的 EEG 采集后端，安装 ``omnibci[trigger]`` 控制独立串口触发器。完整组合为 ``omnibci[all]``。支持 USB 和 BLE，EEG-32 还支持 ESB USB Dongle。采样率取决于设备、固件与传输方式。

版本：|release|。

.. toctree::
   :maxdepth: 2
   :caption: 使用指南

   installation
   quickstart
   stm32
   impedance
   trigger
   configuration
   data-and-errors

.. toctree::
   :maxdepth: 2
   :caption: 接口与开发

   api
   internals
   development
   publishing
   validation

索引
----

* :ref:`genindex`
* :ref:`modindex`
* :ref:`search`
