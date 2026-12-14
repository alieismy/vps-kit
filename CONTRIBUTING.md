# 开发与贡献

欢迎提交可复现的问题、文档修正和有界的实现改进。`vps-kit` 目前为 Alpha；修改应保留版本适配、对象绑定、历史连续性与写请求边界。项目功能和限制见 [README](README.md)，接口见 [CLI 参考](doc/cli.md)。

## 本地开发环境

需要 Python 3.11+。源码位于 `src/`，测试使用标准库 `unittest`，无需安装项目或测试框架。运行期 Python 代码仅使用标准库；日期计算另需 IANA 时区数据。

Linux 通常通过系统 `tzdata` 提供时区数据。Windows 开发环境需要预先提供可供 `zoneinfo` 读取的 IANA 数据，例如开发环境中的 `tzdata` 包。依赖准备由开发者明确执行，工具与测试不会自动安装。不要以 UTC 样例替代有意覆盖 Toronto/DST 的用例来绕开缺失数据。

在仓库根目录运行完整离线回归：

```powershell
python -B tests/run.py
```

也可使用同一入口执行某个测试模块：

```powershell
python -B tests/run.py test_config.py
```

`tests/run.py` 拒绝测试进程的真实网络连接和监听，仅允许受控 Python 子进程。面板 POST、systemd 和目标系统操作使用替身；文件持久化测试使用临时文件。部分平台行为采用模型，不能据此声称真实 Linux 集成通过。完整回归可能需要十余分钟，请保留失败输出并先定位原因。

REALITY 的输入、CSV、结果及 CLI 测试也由该入口发现。真实 TLS 握手使用独立的合成回环入口：

```powershell
python -B tests/reality_loopback.py
```

该入口使用测试自带的合成证书和测试私钥，临时监听本机回环地址，验证证书名称、信任、TLS/ALPN、X25519 限制及握手提前关闭等成功与失败路径；证书文件仅写入临时目录并在结束时清理，不下载证书、不访问公网或 VPS。合成私钥是公开测试材料，不用于任何真实服务。此结果不表示 HTTP/2 内容、真实目标网站、实际 REALITY 或 Xray/客户端连接已验收。探针的能力要求、官方 CPython 3.11.4+ 建议及发行版回移植说明集中见 [CLI 参考](doc/cli.md#reality-候选探针)；项目和 `traffic` 的 Python 最低版本仍为 3.11。

需要验证 curl 传输时，单独运行：

```powershell
python -B tests/loopback_transport.py
```

该测试要求已有 curl，临时监听 `127.0.0.1` 随机端口，发出 18 次本机合成 HTTP GET（3.7.0/3.10.2 各 5 次，3.11.0 含身份核验共 6 次，加 2 次传输边界检查），结束后关闭监听。缺少 curl 返回 `NOT_RUN`。通过标识为 `LOOPBACK_TRANSPORT_PASS`，不表示真实 TLS、IPv6、面板或 systemd 集成已经验收。

Linux 可将上述 `python` 换成 `python3`。源码入口及测试入口会关闭 pyc 写入；任意绕过这些入口的导入方式不享有该保证。

修改发行包成员或部署兼容边界时，还须执行真实旧版本回退回归。事先独立取得 [v0.5.0a2 发布包](https://github.com/alieismy/vps-kit/releases/tag/v0.5.0a2)，将下面路径替换为该 ZIP 的本地位置：

```powershell
python -B tests/release_rollback.py --previous-package path/to/vps-kit-0.5.0a2.zip
```

该入口按固定 SHA256 校验原包。它先在临时目录模拟安装、完成一期、升级与文件回退，再用独立 Python 进程加载原版代码，验证旧程序能读升级前的历史，且会拒绝含新能力的包与日志。回退检查覆盖账本保留、零额外面板 POST 和调度暂停。通过标识为 `RELEASE_ROLLBACK_PASS`。

验证月历账期提前时，在同一条命令追加 `--previous-a6-package path/to/vps-kit-0.5.0a6.zip` 和 `--previous-a5-package path/to/vps-kit-0.5.0a5.zip`。它们分别覆盖 a6 的 VMISS Basic/Core，以及原始 a5 本地候选的 Core 首期前和已有一期账本两种起点。旧包由操作者独立提供，脚本逐一核对摘要。临时文件和旧版读取器为实物，时钟、systemd 和面板使用本地替身。此入口与无需旧包的 `tests/run.py` 分别报告结果。

验证 a7 升级时，同一次回归还可追加下列选项。两份原包的版本号相同，按脚本固定的独立摘要区分，不允许重打包替代。

| 追加参数 | 原包及回退预期 |
|---|---|
| `--previous-initial-a7-package path/to/d11/vps-kit-0.5.0a7.zip` | D1.1 提交候选支持 `config/v3` 和 `fixed-days/v1`，拒绝新的提前能力和格式历史。符合条件时只退出程序文件 |
| `--previous-a7-package path/to/vmiss/vps-kit-0.5.0a7.zip` | [VMISS 历史原包](doc/schedule-advance.md)具备 `schedule-advance/v1`。验证同版本拒绝、跨版本升级与兼容回退。回退后恢复 a7 并保持暂停 |

检查输出的 `new_package_sha256` 与待交付 ZIP 一致。用 `previous_releases` 和 `a7_upgrade_rollback` 确认实际提供的原包及各自结果。当前模型生成历史，旧包内的真实读取器独立核对，不执行旧安装脚本。

## 提交问题或改动

普通问题请给出版本、环境、错误代码、预期行为及最小脱敏复现。安全问题按 [SECURITY.md](SECURITY.md) 处理。

改动前阅读相关契约与现有测试。配置/API/状态格式变化需要同步其契约及有实质价值的回归检查；文档修正使用与风险相称的验证。完整命令记录集中在 `doc/cli.md`，历史工作记录保持其版本与证据范围。

[JSON fixture](tests/traffic/fixtures/README.md) 及其 SHA256 是固定输入，常规测试不会重新生成。兼容测试中的旧脚本材料是获授权的脱敏来源，不执行 Bash；修改这些字节可能改变来源识别契约，需要一并评估摘要与旧包兼容性。

保留用户或其他贡献者的未提交工作。公共提交与发行包只包含明确的公开材料；本机报告、原始凭据、恢复副本和私人证据应留在忽略目录。不要用宽泛暂存混入这些内容，也不要覆盖固定版本的旧包来制造新的验证结果。

## 验证与许可

仓库 CI 配置位于 `.github/workflows/ci.yml`，使用 Ubuntu 24.04 / Python 3.11 与 Windows 2025 / Python 3.13 两个 hosted runner 组合，复用上述完整回归、curl 回环及合成 TLS 回环测试入口。Windows CI 显式准备 `tzdata`；仓库权限为只读，不需要 VPS 凭据。该工作流文件不随离线 ZIP 分发。

CI 结果只证明对应测试环境，不代替 Debian 12/13、Ubuntu 24.04 与真实三版本面板验收。以实际 workflow 运行结果为准，添加配置不表示已经在 GitHub 运行。

提交贡献表示你有权按本项目 [MIT License](LICENSE) 提供相应内容。保留必要的第三方来源与许可证信息；独立 API 适配依据见 [源码证据](doc/p1-source-evidence.json)。
