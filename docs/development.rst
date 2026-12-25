构建与维护文档
==============

本仓库环境
----------

使用本仓库提交的 uv.lock，不借用其他工程环境。需要 Rust stable 与平台构建工具。

.. code-block:: console

   git submodule update --init --recursive
   uv sync --locked --all-extras
   uv run --no-sync python -m pytest -q
   uv run --no-sync python .github/scripts/check_features.py
   cargo test --workspace --locked
   cargo fmt --all --check
   cargo clippy --workspace --locked --all-targets -- -D warnings
   uv run --no-sync python .github/scripts/check_ruff.py
   uv run --no-sync python -m sphinx -n -W --keep-going -b html docs docs/_build/html
   uv build --no-sources --package omnibci --out-dir dist
   uv run --no-sync maturin build --manifest-path backends/eeg8/Cargo.toml --release --locked --out dist
   uv run --no-sync maturin build --manifest-path backends/eeg32/Cargo.toml --release --locked --out dist
   uv run --no-sync maturin build --manifest-path backends/trigger/Cargo.toml --release --locked --out dist
   uv run --no-sync python tests/check_artifacts.py

使用空的输出目录。三个后端分别调用 Cargo，避免工作区构建合并 SDK 功能。用 ``uv run --no-sync maturin sdist --manifest-path backends/eeg8/Cargo.toml --out dist`` 生成 EEG-8 源码包，分别替换为 ``eeg32``、``trigger`` 后再运行 ``uv run --no-sync python tests/check_artifacts.py --source``。构建每个后端的源码包时会包含 Rust 绑定、SDK 和锁文件。

``uv run --no-sync python tests/check_install.py --previous path/to/previous.whl`` 在临时环境中用 pip 验证单独安装、组合补装、独立卸载及从 0.3.6 升级。将路径替换为与当前平台匹配的旧版 wheel。验证包含实际导入和离线解码，避免仅检查依赖元数据而漏掉包文件。

在仓库根目录运行 ``check_ruff.py``，检查 Git 跟踪的全部 ``.py`` 和 ``.pyi`` 文件，包括文档配置和 CI 脚本。新增文件需先加入 Git 索引。子模块由各自仓库检查。

阻抗测试按功能放在 ``tests/impedance/``。两种板卡共用的用例通过该目录的 ``rig`` 夹具参数化。模拟设备、协议帧和信号生成器放在 ``tests/helpers/``，避免从其他测试文件导入。CI 用 Python 3.11 的默认导入模式和 Python 3.14 的 ``importlib`` 模式测试同一个 wheel。在本地可运行以下命令复查。

.. code-block:: console

   uv run --no-sync python -m pytest -q --import-mode=importlib -m "not hardware"
   uv run --no-sync python -m pytest -q tests/impedance
   uv run --no-sync python -m pytest -q tests/test_radio_inspection.py

无线核验的离线测试覆盖 E73 候选、缺失的接收器、跨链路 UID 以及旧接口兼容性。实板复测须明确选定空闲的 E73，
分别记录接收器端口、固件版本和检查前后占用状态。旧握手成功而首个发现请求静默时，应只保留候选。
若核验中途断连或已收到部分回复，须保留错误，不重发写指令。

更改依赖后用 uv lock 更新锁文件，提交后重新执行 locked 同步。Python 版本可通过
``uv sync --locked --all-extras --python 3.12`` 等显式选择，仍使用本仓库自己的环境。
文档入口为 ``docs/_build/html/index.html``；缺失引用和警告视为失败。

首次慢速下载若触发 maturin 构建隔离的缓存锁超时，可先执行
``uv sync --locked --extra test --extra docs --no-install-workspace``，待工具依赖安装完成后再执行
完整的 ``uv sync --locked --all-extras``。两步使用同一锁文件和项目环境。

实机复测
--------

实机测试需要用户显式设置 ``OMNIBCI_TEST_ENDPOINT``；STM32 还需设置
``OMNIBCI_TEST_DEVICE_TYPE=eeg32``。该测试会开始并停止采集，不是只读检查。

仅在独立触发器已接入 EEG-32 测试板时，额外设置 ``OMNIBCI_TEST_TRIGGER_PORT`` 指向发送板串口。运行 ``python -m pytest tests/test_hardware.py -k standalone_trigger`` 会开始采集，发送一次码值 7，检查采集板是否收到事件，然后停止采集。

要在实板上复测，单独将 ``OMNIBCI_TEST_ESB_IMPEDANCE_ENDPOINT`` 设为目标板的 ``esb://`` 地址，执行 ``python -m pytest tests/test_hardware.py -k esb_impedance``。该测试先采集普通 EEG，正常停止并关闭连接，再重连并立即测量 32 导阻抗。测试会开启 LOFF 激励，请在空闲的测试板上运行。

各次测试的版本组合、测试结果和限制见 :doc:`validation`。

源码与发布
----------

用 ``git submodule status sdk`` 查看源码依赖，用 ``omnibci.SDK_REVISION`` 核对核心要求的 SDK 提交标识。加载后端时会校验该标识。SDK 子模块必须固定到可从远端获取的提交；只在本机存在的提交不能作为公开构建依赖。
四个包同步发布。更新根目录和各后端的 pyproject.toml、Cargo.toml、核心版本常量、Extras 精确依赖和锁文件。更新 SDK 时同步两个 SDK 提交常量。发布前核对 1 个通用核心 wheel、三个后端各 6 个平台的 ABI3 wheel、源提交、校验值和 CI。
推送到 ``master``、``dev/*`` 和提交 PR 时会触发 CI。版本标签的发布流程和故障恢复步骤见 :doc:`publishing`。
软件测试不会自动连接或刷写硬件。

维护约定
--------

``conf.py`` 从 ``pyproject.toml`` 读取版本。API 文档与类型声明需同步公开接口；
Sphinx 只验证文档语法和交叉引用，不替代采集测试。

新增公共方法、数据类字段或导出项时，同步 ``api.rst``、专题页与示例；尤其核对
``python/omnibci/__init__.py`` 的导出、实际 Python 签名和 ``_native/__init__.pyi``。
本项目使用原生 RST；新增页面必须加入 ``index.rst`` 的 toctree。
``trigger.md`` 仅保留旧链接入口，正文在 :doc:`trigger`，不应在两处维护副本。

故障后的激励清理
----------------

STM32/E73 会话在可能开启 LOFF 时发生故障，会先尝试确认停止，再提交 LOFF=0 配置并等待匹配确认，之后释放连接。后台清理上限为 10 秒，显式关闭还受调用者超时限制。原始故障始终保留，清理不能恢复采集；若连接已断或确认缺失，仍报告激励关闭未确认。回归测试覆盖队列溢出、丢失确认、清理前及清理期间到达的旧 ACK，以及关闭期限。

托管会话
--------

STM32/E73 会话由 ``omnibci_sdk::session::Stm32Device`` 管理。Python 绑定负责快照转换和语言接口，复用 SDK 的协议解析和设备状态管理，避免重复实现无线链路逻辑。详见 :doc:`internals`。
