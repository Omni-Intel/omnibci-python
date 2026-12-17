构建与维护文档
==============

本仓库环境
----------

使用本仓库提交的 uv.lock，不借用其他工程环境。需要 Rust stable 与平台构建工具。

.. code-block:: console

   git submodule update --init --recursive
   uv sync --locked --all-extras
   uv run --no-sync maturin develop
   uv run --no-sync python -m pytest -q
   cargo test --locked
   cargo fmt --check
   cargo clippy --locked -- -D warnings
   uv run --no-sync python .github/scripts/check_ruff.py
   uv run --no-sync python -m sphinx -n -W --keep-going -b html docs docs/_build/html
   uv run --no-sync maturin build --release --locked --out dist
   uv run --no-sync maturin sdist --out dist
   uv run --no-sync python tests/check_artifacts.py

在仓库根目录运行 ``check_ruff.py``，检查 Git 跟踪的全部 ``.py`` 和 ``.pyi`` 文件，包括文档配置和 CI 脚本。新增文件需先加入 Git 索引。子模块由各自仓库检查。

阻抗测试按功能放在 ``tests/impedance/``。两种板卡共用的用例通过该目录的 ``rig`` 夹具参数化。模拟设备、协议帧和信号生成器放在 ``tests/helpers/``，避免从其他测试文件导入。CI 用 Python 3.11 的默认导入模式和 Python 3.14 的 ``importlib`` 模式测试同一个 wheel。在本地可运行以下命令复查。

.. code-block:: console

   uv run --no-sync python -m pytest -q --import-mode=importlib -m "not hardware"
   uv run --no-sync python -m pytest -q tests/impedance

更改依赖后用 uv lock 更新锁文件，提交后重新执行 locked 同步。Python 版本可通过
``uv sync --locked --all-extras --python 3.12`` 等显式选择，仍使用本仓库自己的环境。
文档入口为 ``docs/_build/html/index.html``；缺失引用和警告视为失败。

首次慢速下载若触发 maturin 构建隔离的缓存锁超时，可先执行
``uv sync --locked --all-extras --no-install-project``，待工具依赖安装完成后再执行
完整的 ``uv sync --locked --all-extras``。两步使用同一锁文件和项目环境。

SDK 升级与历史实机记录
----------------------

当前开发分支固定 ``omnibci-sdk`` 0.5.6（提交 ``70719fe17e42dbe3171bb5acb82ff28a0ff34f85``），修复了 STM32 经 ESB Dongle 重连后首次测阻抗时把历史样本误报为丢失的问题。可通过 ``omnibci.SDK_REVISION`` 核对已安装扩展。

2026-12-17 在 Windows、CPython 3.11.15 上用 SDK 0.5.5（``cc0d970``）测试 32 导 STM32 32.10.5、E73 0.8.3 和 ESB Dongle 0.2.1（搜索模式，250 Hz）。保留上轮无线采集计数重连，立即测阻抗和等待 3 秒后测阻抗各 5 次，全部成功。每次测量窗口 4 秒，结束后均已停采、关闭 LOFF 并恢复 BIAS。另测同一连接重复停采、连续测量两次阻抗和重新启动 EEG，均通过。本次未验证阻抗值标定。

要在实板上复测，单独将 ``OMNIBCI_TEST_ESB_IMPEDANCE_ENDPOINT`` 设为目标板的 ``esb://`` 地址，执行 ``python -m pytest tests/test_hardware.py -k esb_impedance``。该测试先采集普通 EEG，正常停止并关闭连接，再重连并立即测量 32 导阻抗。测试会开启 LOFF 激励，请在空闲的测试板上运行。

已发布的 ``0.3.4`` 固定 ``omnibci-sdk`` 0.5.5（提交 ``a48540c2e326f9494538a92b6280f167de65eb75``），
为 :py:meth:`omnibci.Board.scan_impedance_esp32` 接入 ESP32 板端自动阻抗扫描与主机 ``0xA9`` 自动选择（详见 :doc:`impedance`）。
以下为 Python 0.2.0 与 SDK 0.3.1 的历史记录。

2026-10-29 升级到 SDK 0.3.1，固定提交 ``54fbad405c05bfef813f7acb323e5f0c73153092``。公开 Python API 与包版本 0.2.0 保持不变。阻抗测量继续使用停采、配置、采集及恢复流程；此次升级不新增自动型号识别或 live-LOFF 的 Python 参数。

Windows 上 ``cargo test --locked`` 的 28 个原生测试及重新构建扩展后的 173 个 Python 离线测试通过；``cargo fmt --check``、严格 Clippy、Ruff 检查和格式检查通过。release abi3 wheel 与 sdist 构建及内容审计通过；wheel 在独立 Python 3.11 环境安装后，SDK 版本和 revision 与源码一致。固定 SDK 的 176 个单元测试和 10 个集成测试通过。

该历史构建连接 COM25 STM32 32.3.0 USB 32 导和 COM8 ESP32 dual-stack_v0.25.4 USB 8 导，分别完成配置确认、250 样本读取、数据形状检查、停止和关闭。另通过 ESP32 0.26.1（44:B1:76:47:32:7A）和 STM32 32.3.0 / E73 0.6.0（CD:FB:E9:DC:82:6E）的 BLE 发现、配置确认、250 样本读取、停止和关闭。该历史短时检查仅对应 0.2.0 / SDK 0.3.1，不覆盖阻抗激励、触发器、后续版本或长时稳定性，也不代表 Linux/macOS 验收。历史触发测试见 :doc:`trigger`。

源码与发布
----------

SDK 子模块必须固定到可从远端获取的提交；只在本机存在的提交不能作为公开构建依赖。
发布前核对 Python/Cargo/runtime 版本、SDK_REVISION、源提交、wheel SHA256 和 CI。
推送到 ``master``、``dev/*`` 和提交 PR 时会触发 CI。仅版本标签（如 ``v0.3.4``）在所有平台验证通过后发布 GitHub Release。
软件测试不会自动连接或刷写硬件。

实机测试需要用户显式设置 ``OMNIBCI_TEST_ENDPOINT``；STM32 还需设置
``OMNIBCI_TEST_DEVICE_TYPE=stm32``。该测试会开始并停止采集，不是只读检查。
开发固件的 BLE 稳定性边界见 :doc:`stm32`。

维护约定
--------

``conf.py`` 从 ``pyproject.toml`` 读取版本。API 文档与类型声明需同步公开接口；
Sphinx 只验证文档语法和交叉引用，不替代采集测试。

新增公共方法、数据类字段或导出项时，同步 ``api.rst``、专题页与示例；尤其核对
``python/omnibci/__init__.py`` 的导出、实际 Python 签名和 ``_native.pyi``。
本项目使用原生 RST；新增页面必须加入 ``index.rst`` 的 toctree。
``trigger.md`` 仅保留旧链接入口，正文在 :doc:`trigger`，不应在两处维护副本。

故障后的激励清理
----------------

STM32/E73 会话在可能开启 LOFF 时发生故障，会先尝试确认停止，再提交 LOFF=0 配置并等待匹配确认，之后释放连接。后台清理上限为 10 秒，显式关闭还受调用者超时限制。原始故障始终保留，清理不能恢复采集；若连接已断或确认缺失，仍报告激励关闭未确认。回归测试覆盖队列溢出、丢失确认、清理前及清理期间到达的旧 ACK，以及关闭期限。CC 使用 DeepSeek deepseek-flash[1m] 参与审查和实现，Codex 复核并修复 ACK 顺序边界。

托管会话迁移与 SDK 基线记录
---------------------------

STM32/E73 会话所有权由 ``omnibci_sdk::session::Stm32Device`` 统一提供，原绑定中的
26 项设备状态回归保留在 SDK 单元测试中；Python 绑定保留快照 JSON 转换与语言接口，
``Stm32Config.sample_rate_hz`` 支持 250 / 500 / 1000 Hz。

* **历史记录（0.3.2 / SDK 0.5.3）**：固定提交 ``19f767dc0d50887be3b5ee5ef249283b5d22e478``。
  2 项绑定 Rust 测试、严格全目标 Clippy、重建原生扩展及 186 项 Python 离线测试通过
  （1 项实机测试跳过）；未打开实机，更早的历史实机记录不验证该提交。
