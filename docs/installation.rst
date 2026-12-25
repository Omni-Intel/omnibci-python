安装
====

选择设备
--------

需要 Python 3.11+ 和 NumPy 1.26+。从 0.4.0 起，``omnibci`` 提供公共 Python API 并自动安装 NumPy。只装核心即可导入配置类、数据模型和异常类型。设备发现、采集和离线解码需要相应的原生后端。

.. list-table::
   :header-rows: 1

   * - 安装目标
     - 核心以外的发行包
     - 功能
   * - ``omnibci[eeg8]``
     - ``omnibci-eeg8``
     - EEG-8 USB、BLE、阻抗与离线解码
   * - ``omnibci[eeg32]``
     - ``omnibci-eeg32``
     - EEG-32 USB、E73 BLE、ESB、阻抗、离线解码与板载事件
   * - ``omnibci[trigger]``
     - ``omnibci-trigger``
     - 独立串口触发器
   * - ``omnibci[all]``
     - 上述三个包
     - 全部功能

USB 串口需要设备驱动和访问权限。BLE 需要蓝牙适配器。Linux 使用 BlueZ/D-Bus，macOS 需要为终端或 Python 宿主授予蓝牙权限。

安装和升级 wheel
-----------------

从 `GitHub Releases <https://github.com/Omni-Intel/omnibci-python/releases>`_ 下载同一版本的 ``omnibci-*-py3-none-any.whl`` 和所需的后端 wheel，放入 ``wheels/``。按操作系统及 Python 进程的 CPU 架构选择后端。软件源已提供对应版本时可省略 ``--find-links ./wheels``。

从 0.3.6 或 0.3.7 单包升级时，用以下命令保留所有功能。升级前关闭使用原生模块的 Python 进程，升级后重新启动解释器或 Notebook 内核。

.. code-block:: console

   python -m pip install -U --find-links ./wheels "omnibci[all]==0.4.0"
   python -m pip check
   python -c "import omnibci as o; print(o.Board, o.__version__, o.available_backends())"

按需安装时，可先安装 EEG-32 和触发器，再补装 EEG-8。卸载独立触发器后仍可接收和解码 EEG-32 的板载事件。

.. code-block:: console

   python -m pip install --find-links ./wheels "omnibci[eeg32,trigger]==0.4.0"
   python -m pip install --find-links ./wheels "omnibci[eeg8]==0.4.0"
   python -m pip uninstall omnibci-trigger

各后端与核心使用同一版本。跨版本升级时在同一条命令中列出需要保留的所有后端。安装组合不会移除之前安装的其他后端。缺少后端时，``BackendNotInstalledError`` 会提示安装目标。用本地 wheel 安装时记得加上 ``--find-links ./wheels``。

设备标识迁移
------------

发现和连接使用 ``DeviceType.EEG8``、``DeviceType.EEG32`` 或相应的字符串 ``"eeg8"``、``"eeg32"``。原有输入 ``"esp32"``、``"stm32"`` 仍然有效。发现结果中的 ``device_type`` 统一使用新标识，比较返回值的代码也要更新。字符串连接和离线解码默认选择 EEG-8。即使只装 EEG-32 也需显式指定产品系列，或传入发现的设备对象。

.. code-block:: python

   from omnibci import Board, DeviceType, has_backend

   if has_backend("eeg32"):
       devices = Board.discover(device_type=DeviceType.EEG32)
       for device in devices:
           print(device.device_type, device.endpoint)

从源码安装
----------

构建原生模块需要 Rust stable、Cargo 和 SDK 子模块。Windows 需要 MSVC C++ Build Tools，Linux 需要 pkg-config、libudev-dev 和 libdbus-1-dev。使用仓库锁文件安装指定后端。

.. code-block:: console

   git clone --recurse-submodules https://github.com/Omni-Intel/omnibci-python.git
   cd omnibci-python
   uv sync --locked --extra eeg8
   uv run --no-sync python -c "import omnibci as o; print(o.available_backends())"

已有检出目录先运行 ``git submodule update --init --recursive``。安装全部设备用 ``uv sync --locked --extra all``。编译与测试见 :doc:`development`。
