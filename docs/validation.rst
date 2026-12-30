验证记录
========

以下结果仅适用于列出的构建、设备和链路。未列出的组合需要单独验证。

0.5.0 / SDK 0.6.1 兼容性与验证状态
----------------------------------

0.5.0 将底层 Rust SDK 子模块升级至 ``0.6.1``（``2d815deee8029e26843a583b4406c66606439e8f``），同步支持 EEG-8 统一固件 3.x（ODDP/ODCP 2.0、EEG-8-V2 USB 2000 Hz、BLE V6 及硬件触发事件）、EEG-32-V1.2 与 H563 ODDP/ODCP 2.0（32.11.0）/ E73 0.10.0 / ESB Dongle 0.4.0、``Board.capabilities`` / ``Board.session_status`` / ``Board.enable_triggers()``、BLE ``display_address`` / ``peripheral_uuid``、``ImpedanceScanResult.unmeasured_mask`` 与 ``TriggerController(..., baud_rate=...)``。

* **自动化验证**：以 Rust 工作区测试、严格 Clippy、Ruff、Sphinx ``-n -W`` 及非硬件 Python 回归测试（含真实 EEG-8 BLE V6 与 USB 48 字节触发帧解码测试）为准。
* **实机验证状态**：历史记录（见下方各节）仅对应各自列出的旧版本，不自动覆盖 0.5.0 / SDK 0.6.1 的实机台架验收；0.5.0 的实机验证结果将在完成硬件台架测试后另行记录。

0.4.0 分包验证
--------------

2026-12-25 主线对齐与六平台验证：``dev/python-modular-backends``（``5c568b0``）对齐 ``origin/master``（``8527f8e``）并固定 SDK 0.5.7（``63b1ea4``），在 Windows（``win_amd64``、``win_arm64``）、Linux（``manylinux_2_28_x86_64``、``manylinux_2_28_aarch64``）与 macOS（``macosx_*_x86_64``、``macosx_*_arm64``）六个平台完成 CI 全量回归（`GitHub Actions #51709995690 <https://github.com/Omni-Intel/omnibci-python/actions/runs/51709995690>`_），并产出 1 个通用核心 wheel、18 个 ABI3 后端 wheel 及 4 个含 ``build.rs`` 的源码包。

* **自动化测试**：Windows x64（CPython 3.11、3.14）各通过 509 项非硬件测试（7 项跳过，3 项硬件测试排除），并额外通过 2/2 项 RK3506 M5/M6 回环测试；Linux ``manylinux_2_28_x86_64``（CPython 3.11、3.14）各通过 514 项非硬件测试（5 项跳过），并强制通过 2/2 项 RK3506 M5/M6 回环测试（对端固定 ``87fd49ec``）。Rust 绑定工作区 12 项测试、单特性（``eeg8`` / ``eeg32`` / ``trigger``）与空特性严格 Clippy、依赖树检查（``check_features.py``）以及固定 SDK 0.5.7 的 600 项全特性测试均通过；4 个源码包在 Windows 与 Linux 脱离 Git 检出重建后均通过全量非硬件测试。
* **安装、卸载与跨版本升级**：``tests/check_install.py`` 在六个平台验证了纯核心、单后端、组合补装、独立卸载、``pip check``、旧版 Pickle 兼容、跨产品 M5/M6 任一采集后端可用性（缺后端报 ``BackendNotInstalledError``）及从 0.3.6 升级；Windows 与 Linux 四个平台额外验证了从 0.3.7 发布包升级至 ``omnibci[all]==0.4.0``。
* **未覆盖范围**：本轮未执行 0.4.0 分包在真实 EEG-8、EEG-32 或独立触发器硬件上的台架验收。后续独立发布的记录见 :doc:`publishing`。

下表比较 Windows x64 上 0.3.6 / 0.3.7 发布包与 2026-12-25 对齐 SDK 0.5.7（``63b1ea4``）后的 0.4.0 本地构建体积。下载量为所需 wheel 总大小，安装量为 wheel 解压载荷字节数之和，不计 NumPy 和 Python 字节码缓存。每个组合均包含公共核心。

.. list-table::
   :header-rows: 1

   * - 安装目标
     - 下载量（MiB）
     - 安装量（MiB）
   * - 0.3.6 单包
     - 1.502
     - 4.068
   * - 0.3.7 单包
     - 1.511
     - 4.095
   * - 0.4.0 仅核心
     - 0.050
     - 0.145
   * - ``eeg8``
     - 1.275
     - 3.326
   * - ``eeg32``
     - 1.804
     - 4.959
   * - ``trigger``
     - 0.217
     - 0.614
   * - ``all``
     - 3.196
     - 8.608

历史初版分包记录（2026-12-18，提交 ``044c126``，SDK 0.5.6 ``70719fe``）：在 Windows x64 的 CPython 3.11 和 3.14、Linux x86_64 的 CPython 3.13 上验证本地构建。Windows 两个版本各通过 264 项非硬件测试，Linux 通过 269 项，含 EEG-8 和独立触发器的伪串口测试。Linux 使用 WSL 的本地 ``linux_x86_64`` wheel。此处未验证 manylinux 兼容性、macOS、ARM64 或真实设备。

在隔离环境中，分别验证仅装核心、单个后端、组合补装、独立卸载，以及从 0.3.6 发布版 wheel 直接升级到 ``omnibci[all]``。每次切换都运行 ``pip check`` 并在新进程中加载 API。三个后端分别独立枚举串口，无需连接设备。另验证了两种采集后端的离线解码、EEG-32 板载事件和旧版配置、设备信息的 Pickle 读取。

Windows 上，Rust 绑定的 8 项测试和固定 SDK 的 444 项测试通过。四个源码包均可脱离 Git 检出重建，重建后通过 264 项非硬件测试。两个平台的本地 wheel 和四个源码包均通过文件归属检查与 ``twine check --strict``。

下表比较 Windows x64 的 0.3.6 发布包和 0.4.0 本地构建。下载量为所需 wheel 总大小，安装量为 pip 安装后各文件字节数之和，不计 NumPy 和 Python 字节码缓存。每个组合均包含公共核心。

.. list-table::
   :header-rows: 1

   * - 安装目标
     - 下载量（MiB）
     - 安装量（MiB）
   * - 0.3.6 单包
     - 1.502
     - 4.069
   * - 0.4.0 仅核心
     - 0.032
     - 0.084
   * - ``eeg8``
     - 1.002
     - 2.671
   * - ``eeg32``
     - 1.161
     - 3.062
   * - ``trigger``
     - 0.198
     - 0.545
   * - ``all``
     - 2.297
     - 6.110

使用 Rust 1.100.1、maturin 1.15.0 和 CPython 3.11，分别用空的 Cargo 目标目录执行一次 Release 构建。0.3.6 原生单包用时 20.6 秒，EEG-8、EEG-32、独立触发器依次为 18.4、17.0、9.9 秒。另用同一空目录依次构建三个原生 wheel，共 34.4 秒。时间不含单独打包纯 Python 核心，且受缓存和主机负载影响。单设备安装减少下载量，全装则因三个独立扩展分别链接依赖而增大。

发布包验证
----------

`Python 0.3.6 发布说明 <https://github.com/Omni-Intel/omnibci-python/releases/tag/v0.3.6>`_ 记录了六个平台目标的 wheel 测试（Python 3.11 和 3.14）及源码包测试。该发布包使用 SDK 0.5.6，未完成实板验证及已知电阻标定。

ESB 重连与阻抗测量
------------------

2026-12-17 在 Windows、CPython 3.11.15 上用 SDK 0.5.5（``cc0d970``）测试 32 导 STM32 32.10.5、E73 0.8.3 和 ESB Dongle 0.2.1（搜索模式，250 Hz）。保留上轮无线采集计数重连，立即测阻抗和等待 3 秒后测阻抗各 5 次，全部成功。每次测量窗口 4 秒，结束后均已停采、关闭 LOFF 并恢复 BIAS。另测同一连接重复停采、连续测量两次阻抗和重新启动 EEG，均通过。本次未验证阻抗值标定。

USB 与 BLE 短时采集
-------------------

2026-10-29，Windows，Python 绑定 0.2.0，SDK 0.3.1（``54fbad405c05bfef813f7acb323e5f0c73153092``）。

Windows 上 ``cargo test --locked`` 的 28 个原生测试及重新构建扩展后的 173 个 Python 离线测试通过；``cargo fmt --check``、严格 Clippy、Ruff 检查和格式检查通过。release abi3 wheel 与 sdist 构建及内容审计通过；wheel 在独立 Python 3.11 环境安装后，SDK 版本和 revision 与源码一致。固定 SDK 的 176 个单元测试和 10 个集成测试通过。

该历史构建连接 STM32 32.3.0 USB 32 导和 ESP32 dual-stack_v0.25.4 USB 8 导，分别完成配置确认、250 样本读取、数据形状检查、停止和关闭。另通过 ESP32 0.26.1 和 STM32 32.3.0 / E73 0.6.0 的 BLE 发现、配置确认、250 样本读取、停止和关闭。该历史短时检查仅对应 0.2.0 / SDK 0.3.1，不覆盖阻抗激励、触发器、后续版本或长时稳定性，也不代表 Linux/macOS 验收。

STM32 触发接收
--------------

2026-10-21 的历史 Windows 实机验收使用 STM32 32.2.3、E73 0.5.1 和 SDK
``aa9ab512ecf6243646fbbb23e9432e3c79eac1ec``。USB、BLE 各接收 1,000/1,000
事件，EEG 缺口、CRC 和源时间/锚点不匹配均为零。Linux/macOS 未实测；
ESB Dongle 未参与测试。该结果不覆盖其他 SDK 版本。

`固件验证索引 <https://github.com/Omni-Intel/omnibci-fw-eeg32/blob/a20876d6131ecbf51e4eda595f92f866303d99cf/docs/validation/README.md>`_ 记录设备侧的测试范围。

离线验证
--------

* **Python 绑定 0.3.2 / SDK 0.5.3**：固定提交 ``19f767dc0d50887be3b5ee5ef249283b5d22e478``。
  2 项绑定 Rust 测试、严格全目标 Clippy、重建原生扩展及 186 项 Python 离线测试通过
  （1 项实机测试跳过）；未打开实机，更早的历史实机记录不验证该提交。
