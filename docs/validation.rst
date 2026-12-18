验证记录
========

以下结果仅适用于列出的构建、设备和链路。未列出的组合需要单独验证。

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

`固件验证索引 <https://github.com/Omni-Intel/omnibci-fw-stm32/blob/a20876d6131ecbf51e4eda595f92f866303d99cf/docs/validation/README.md>`_ 记录设备侧的测试范围。

离线验证
--------

* **Python 绑定 0.3.2 / SDK 0.5.3**：固定提交 ``19f767dc0d50887be3b5ee5ef249283b5d22e478``。
  2 项绑定 Rust 测试、严格全目标 Clippy、重建原生扩展及 186 项 Python 离线测试通过
  （1 项实机测试跳过）；未打开实机，更早的历史实机记录不验证该提交。
