OmniBCI Python SDK
==================

OmniBCI Python SDK（包名 ``omnibci``）通过 Rust SDK 连接 ESP32-C3 + ADS1299
八导及 STM32/E73 32 导设备，支持 USB 串口和 BLE，STM32 还可通过 ESB USB Dongle 连接，提供 250、500、1000 Hz EEG 采集（取决于固件）、前端配置和 NumPy 数据转换。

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
   validation

索引
----

* :ref:`genindex`
* :ref:`modindex`
* :ref:`search`
