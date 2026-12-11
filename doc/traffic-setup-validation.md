# D1.1 三阶段入口与 N 天实现验证记录

首次实现日期：2026-11-06；最终源码全量复验及本地提交准备日期：2026-11-07（Asia/Singapore）。源码版本：`0.5.0a7` 本地开发候选，未发布、未部署到 VPS；以下测试记录保留各执行阶段的提交状态。

控制输入为 [D1.1详细设计](traffic-preflight-apply-verify-design.md)。起始HEAD为 `1fa144dda203bfdbb779d72c4ef5bc88399a31fc`；工作树中的实现未提交，因此下面记录本地工作树验证，不表示远端CI、Release或生产验收通过。

## 实现范围

- `setup_commands.py`：交互/批处理输入、受管区之外的草稿与隐藏凭据、实际源码身份绑定、preflight/apply/verify CLI组合。
- `setup_inputs.py`、`setup_discovery.py`：严格输入、Decimal/整数预算、明确的回环与HTTP许可、固定GET发现及完整客户端身份绑定；最终仍由原适配器observe/admissible核对。
- `setup_workflow.py`：外层计划摘要及原生计划绑定，P3 install/P2 prepare/apply编排，prepared续接与失败/未决/后续修订优先级；没有第二份事务账本。
- `setup_verify.py`：无写锁、无写入的分维度只读检查；部分部署、坏历史、时钟失败及读取竞争保持可见。
- 配置/日历/包/控制历史：v3非30天整天间隔、UTC锚点、有限能力升级图、真实旧包拒绝边界、符合条件的文件退出。旧VMRack来源继续显式限制30天。
- 三阶段零面板POST；默认额度折半且不自动改额；没有跨预检计数快照；保留原自然执行内计数下降检测。

## 验收追踪

| 设计项 | 本地证据入口 | 证据范围 |
|---|---|---|
| T01 输入、TTY/批处理、凭据及路径 | `test_setup_inputs.py`、`test_setup_cli.py`、既有隐藏凭据/文件守卫用例 | 实际解析和CLI分派；主机/权限及交互用显式替身；不声称Windows验证Linux权限 |
| T02 预算、单位、舍入与较低上限 | `test_setup_inputs.py`、既有config测试 | GB/GiB和预留的整数/Decimal结果、隐式float拒绝、无限额/超额拒绝 |
| T03 月度及DST | 既有config/calendar用例、`test_fixed_days.py` | 月度规则保留、DST不存在/重叠拒绝；与厂商控制台对齐未验收 |
| T04 固定N天 | `test_fixed_days.py` | 1/7/30/31/365天、版本隔离、UTC网格、闰年/DST、范围、远期首期、普通日和自然边界 |
| T05 安装可用性 | `test_setup_inputs.py`、既有P2/P3 | 额度不一致及非hold耗尽拒绝，无安装清零 |
| T06 恢复策略与hold | `test_setup_inputs.py`、既有P2/VMRack执行用例 | 混合hold可安装、全部hold拒绝、hold无POST、原恢复策略不推断停用原因 |
| T07 三阶段 | `test_setup_cli.py`、`test_setup_workflow.py` | 实际原生事务和临时文件；预检不写控制历史，应用不写面板，计数下降不冒称跨阶段可检测 |
| T08 旧接口兼容 | `test_setup_cli.py`、既有CLI用例 | 旧apply仍要求plan/expect-sha256，新旧分支互斥，旧动作输出保留 |
| T09 并发、中断与重复 | `test_setup_workflow.py`、`test_setup_verify.py`、既有锁/故障用例 | stale、prepared、激活失败/中断、后续暂停/修订/升级、锁内守卫、读取竞争及跨账期窗口 |
| T10 漏期与未决 | `test_setup_verify.py`、既有P2/VMRack故障用例 | MISSED/UNRESOLVED不被paused掩盖，提示skip/resolve，不补跑或重发 |
| T11 综合verify | `test_setup_verify.py` | 未执行、完成历史、忙服务、部分部署、坏历史、时钟失败与读取竞争；不修复现场 |
| T12 支持边界 | `test_setup_inputs.py`、既有host/origin/legacy用例 | 精确版本、本机GUID、共享客户端、远程来源、原冲突检查 |
| T13 包/历史/回退 | `test_fixed_days.py`、`test_vmrack_upgrade.py`、`tests/release_rollback.py` | 新解析器模型及真实a2/a6独立旧进程；文件退出不等于旧程序可运行 |
| T14 真实Linux/systemd/3X-UI集成 | **NOT_RUN** | 本轮没有使用VPS或真实面板；Windows模型和HTTP/TLS回环不能替代本项 |

## 执行记录

日志保留在本地忽略目录 `.tmp/local/d11/`，未写入发布包。

| 检查 | 结果 |
|---|---|
| 首轮既有完整回归 | 232项，1项因源码树4个pyc缓存失败；清理明确的缓存文件后复验，不修改该测试标准 |
| 完整回归 `python -B tests/run.py` | 280项全部通过，1470.883秒；见 `full-regression.log`；最后修改另见下列专项复验 |
| 最新verify模块定向回归 | 11项通过；见 `verify-final.log` |
| 新增输入解析专项 | 10项通过，包含精确单位显示与TTY/批处理等价 |
| 最新CLI与原生P2/P3计划集成 | 8项通过；含安装→无变化→改7天周期，以及坏部署日志聚合、resume失败阶段报告；主机/传输/权限显式建模 |
| 最新workflow模块定向回归 | 15项通过；见 `workflow-final.log`；覆盖候选输入延迟读取与阶段报告 |
| 异常报告最后复验 | 1项通过，覆盖契约错误及I/O错误：只读阻断保持原诊断，成功分支不吞错误；见 `report-failure-final.log` |
| 后续边界反例 | 跨账期读取、无效before_system类型两项通过；部分部署不得显示未来可执行的定向复验通过 |
| 真实a2/a6原包 | `RELEASE_ROLLBACK_PASS`；见 `real-old-packages.log` |
| 本地HTTP传输 | `LOOPBACK_TRANSPORT_PASS`；18次本机GET，0 VPS请求，未跟随重定向，凭据不进入argv |
| 本地TLS探针回归 | 15项中14项通过、1项跳过：本机IPv6回环TCP不可用；0公网连接、0 HTTP |
| 固定a6配套归档回归 | 10项中9项通过、1项Linux root真实解包/权限用例在Windows跳过；原配套字节未改写 |
| 静态交付检查 | 22个变更Python文件通过Python 3.11语法解析；7个变更Markdown文件的本地链接存在；源码无pyc；`git diff --check`通过 |
| 最终本地候选包 | `PACKAGE_VALID`，0.5.0a7，121个文件；未安装、未发布 |

真实旧程序检查使用已保存且摘要固定的原a2/a6 ZIP，不下载、不改写原包。独立进程先证明能读取自己的包和升级前含完成账本的历史，再证明拒绝新manifest、v3和新format历史；原PACKAGE_PATH反例仍实际到达。文件退出的系统行为使用模型，确认`active_release=null`、timer暂停、全部历史保留、零额外POST；证据层级为真实旧代码加本地模型。

首次实现阶段候选包保存在 `.tmp/local/d11/final-reviewed/vps-kit-0.5.0a7.zip`，SHA-256为 `a96eeacf4e98825b3fd985ce1c92c605d2a720654e4be01d24914dee09c27d3d`；后续自检候选见下节。较早候选保留作本地检查点。完整回归启动后仍有集成修正，最终输入、CLI、verify及workflow模块分别复验，收尾补齐异常类型导入后补测报告失败分支；因此完整回归和最新模块复验共同构成本次证据，不能将较早测试进程描述为最终源码的一次全量快照。

## 2026-11-06 实现全面自检与限定修正

控制依据为D1.1、现有P2/P3及固定周期契约；评审对象为上述首次实现候选与当前工作树。权限仅限本地自检、修复确有证据的问题和复验，不提交、不发布、不部署。以下问题均由本轮负责修复并复核完成，既有用户修改保留。

| 编号/级别 | 位置及契约依据 | 已证实问题及影响 | 限定修正与复验 |
|---|---|---|---|
| R1 / Major | `setup_verify.py:verify_setup/_finish`；D1.1 §9.1、T09/T11；对齐及证据状态两轴 | 面板I/O失败或读后head/窗口变化时，整体INCOMPLETE仍保留BEFORE_FIRST/授权PASS，部分情况恢复动作NONE；timer I/O失败又被转为授权FAIL，混淆未知与已知失败 | 不完整读取不再声称授权可用，授权BLOCKED/NOT_ASSESSED；保留历史日期以及独立证明的MISSED、UNRESOLVED、时钟不同步。先红后绿覆盖三类路径及组合反例 |
| R2 / Minor | `setup_commands.py:preflight/_preflight`；D1.1 §3.3、§7、§9.3，T01/T02/T07 | 已完成5次GET后因额度不匹配失败，CLI却报告read_calls=0；无变化结果遗漏各阶段计数；批处理失败缺少实际/建议额度及新装/维护分流 | 统一收集已尝试GET，失败请求也计数；只报告数字，不保存读取快照。额度差异输出已知bytes及后续入口。新装、已受管、无变化及发现/严格/原生计划GET失败均复验 |
| R3 / Minor | `setup_commands.py:_preflight`的credential-input调用；D1.1 §6.2、T01 | 原生候选保存先创建/写入再flush/fsync，失败可能留下文件；外层仅成功返回后登记保留提示，无法提醒检查残留。不会直接覆盖文件，但诊断不足 | 调用前标NOT_CONFIRMED及REVIEW_CANDIDATE_IF_PRESENT，完整返回后才标COMPLETE；不推断保存成功或不存在，不删除、不重试。注入创建后I/O失败，确认候选保留、无计划/GET/控制写入 |
| R4 / Minor | `setup_commands.py:interactive_request`、`setup_verify.py:verify_setup`；D1.1 §3.4、T06/T11 | 文档已解释quota-recovery的边界，但首次策略选择和verify输出缺少设计要求的停用原因/人工停用提示 | 补交互提示及固定recovery_policy_notice，明确原因未证明、人工停用使用hold或暂停；策略、可用性门槛及POST行为不变 |

R2—R4为诊断与规定提示缺口，不把它们升级为已发生的重置、泄密或生产损害。R1影响使用者对检查结果的判断，不能以总result已经INCOMPLETE掩盖内部授权成功的矛盾。

本轮日志在 `.tmp/local/d11-review/`。实际执行结果：

| 检查 | 结果/证据 |
|---|---|
| verify原误判反例 | `verify-incomplete-red.log`两项失败；`verify-timer-red.log`未知timer证据失败，均到达对应分支 |
| verify模块回归及最终分支复验 | `verify-final.log`13项通过；随后timer处理修正的`verify-affected-green.log`4项通过；提示基本用例`verify-policy-notice-green.log`通过。后两组与模块测试有重叠，不累加成独立用例总数 |
| preflight原计数反例 | `preflight-red.log`确认失败后0≠5、无变化缺get_calls；修后包含在CLI回归 |
| CLI回归 | `cli-final-source.log`11项通过，含发现、严格复核、原生计划不同阶段GET失败；新增额度差异字段后，`quota-diagnostic.log`及`existing-quota-diagnostic.log`分别复验新装与已受管分支通过 |
| 候选保存失败 | `credential-red.log`确认提示缺失；`credential-green.log`及CLI回归通过。文件写失败为本地故障注入，不冒称真实Linux fsync验收 |
| 输入与交互 | `inputs.log`10项通过，含业务输入等价及恢复策略限制提示 |
| 固定N天 | `FixedDaysCalendarTests`6项通过；覆盖版本隔离、UTC网格、DST/闰年、范围及已知30天来源 |
| 差异与包 | 对比首次实现候选，运行源码仅改setup_commands/setup_verify；三个对应测试文件及CLI说明同步。候选包PACKAGE_VALID，121文件；最终语法/链接/空白及包内源码一致性检查通过 |

本轮未重跑25分钟完整回归或旧包回退全链；相关核心实现未改，保留上一节原证据，并针对本轮改动复验。新候选为 `.tmp/local/d11-review/final/vps-kit-0.5.0a7.zip`，SHA-256 `b2e33d875a3fdbab7e6d9e055ca1ccf6a8d0b6776ae2b92470295a063693d678`。先前候选和失败证据保留，不覆盖原包。

完整性复核还覆盖：输入/输出路径及隐藏Token、完整身份/hold集合、Decimal预算与旧manual声明、月度/N天及首期、P2/P3锁内重验、prepared续接、失败/未决优先、激活证明与后续暂停、旧CLI、有限能力升级图和仅文件退出。未发现需要进一步修改的可证明契约冲突或过度设计；不新增跨预检快照、第二账本、跨日志证明框架或恢复自动化。format记录的operation/config/backup来自受控升级写入，控制解析器的结构校验不被描述成独立证明全部跨日志关联。

结论：上述四类问题已限定修复并复验，本地实现自检通过；T14及生产验收边界保持下一节所述状态。此结论不授予发布或部署许可。

## 2026-11-07 最终源码完整回归与真实旧包复验

本节是自检修正后的最终源码验证，补齐上一节仅有完整回归加专项复验的证据限制。执行环境为Windows、CPython 3.13.12；所有操作均为本地测试和包核对，没有调用VPS或真实面板。

执行前记录133个仓库文件的SHA-256；两项测试结束后、更新本文之前，文件集合及全部摘要均保持不变。因此下述完整回归、真实旧包检查和候选包对应同一份最终源码，不再依赖不同源码阶段的专项结果拼接。本轮没有失败需要修复，源码和测试未修改，仅更新本验收记录并保留本地验证产物。

| 检查 | 本轮结果 |
|---|---|
| `python -B tests/run.py` | **294项全部通过，0失败、0错误、0跳过；1447.226秒**；退出码0 |
| 真实原版a2/a6独立读取器 | **RELEASE_ROLLBACK_PASS**；两版均实际执行，退出码0 |
| 旧程序正向检查 | 能读取各自原包、旧配置及升级前含完成账本的历史 |
| 旧程序拒绝边界 | 新包/manifest返回PACKAGE_CONTRACTS；v3返回CONFIG_SCHEMA；新控制及磁盘历史返回FORMAT_TRANSITION；原PACKAGE_PATH反例仍到达并拒绝 |
| 文件退出模型 | 两版场景均保持timer暂停、active_release=null；旧账本、控制和部署历史保留，0额外POST；旧程序只读核对前后文件不变 |
| 候选重建与校验 | PACKAGE_VALID，0.5.0a7、121个文件；重建ZIP与上一轮修正候选逐字节一致，亦与旧包测试临时构建包摘要一致 |
| 源码与候选对应 | 121个payload逐项对应当前源码/构建输入；examples两项按package.build规则对应原fixture配置，不假设仓库存在同名examples文件 |
| 最终静态检查 | `git diff --check`、本地文档引用及源码无pyc检查通过；记录更新不属于包清单，不改变包或程序摘要 |

本轮复现命令（均已在本地执行，未下载旧包）：

```powershell
python -B tests/run.py
python -B tests/release_rollback.py --previous-package .tmp/local/release-0.5.0a2-20261101/vps-kit-0.5.0a2.zip --previous-a6-package .tmp/local/release-0.5.0a6-20261105/vps-kit-0.5.0a6.zip
```

旧原包固定SHA-256：a2为 `b091d9f1ef7db47142efcbd37a81e42865682d5fd1e39e049f5b97e588c6445f`；a6为 `f426ecf4cc605947f48989d0185ae1985223b53eb8a64757cf3b28f285209bcf`。

最终候选保存在 `.tmp/local/d11-final-regression-20261107/vps-kit-0.5.0a7.zip`，包SHA-256为 `b2e33d875a3fdbab7e6d9e055ca1ccf6a8d0b6776ae2b92470295a063693d678`，程序摘要为 `c65bc5df7a5b6f1371044c2c87cae25d435dc11352472d12d302e5bfc19b1cf4`。上一轮 `.tmp/local/d11-review/final/` 中的同版本包保留且字节相同，无需替换或重发。

证据目录为 `.tmp/local/d11-final-regression-20261107/`：`before.json`记录执行前文件摘要；`full-regression.log/.exit`、`real-old-packages.log/.exit`记录完整输出及退出码；`verification.json`汇总源码不变、测试及包对应结果。历史失败日志及先前候选均保留。

结论：自检修正后的同一份最终源码通过完整本地回归与真实旧代码兼容性检查，最终候选与其一致。真实旧代码加本地文件/系统模型不等同于真实Linux/systemd/3X-UI运行；T14仍为NOT_RUN。本轮未提交、发布或部署。

## 2026-11-07 本地提交前核对

用户授权将D1.1实现、自检修正、测试与验收记录提交到本地Git，不推送、发布或部署。提交范围为30个源码、测试及文档文件，`.tmp/`内的包、日志和快照均排除；原工作树无已暂存内容，未发现无关修改。

所有新增文件进入暂存区后，`git diff --cached --check`发现`tests/traffic/test_fixed_days.py`末尾多一个空行。此前普通`git diff --check`未覆盖该未跟踪文件，不能将其结果扩大为所有新文件的空白检查。此次只删除末尾一个换行字节，删除前后Python AST完全相同；生产源码、测试逻辑和程序摘要均未改变，不重复运行完整回归。

因为包包含测试文件，重建提交候选为 `.tmp/local/d11-commit-20261107/vps-kit-0.5.0a7.zip`，PACKAGE_VALID、121文件；SHA-256为 `b9c58a4625b624f1c03444182bdcb4ea77cc0ba9ecd64788befc4c3e43e4e127`。程序摘要仍为 `c65bc5df7a5b6f1371044c2c87cae25d435dc11352472d12d302e5bfc19b1cf4`。与上节已测包比较，payload仅该测试文件末尾空行变化，manifest随之更新；全部payload与待提交构建输入一致。上节全量测试及旧包检查结果保留为实际执行证据，不改写其原包摘要。

最终暂存文件集合、暂存字节与工作树一致性、暂存空白检查均通过；敏感信息模式检查未发现凭据或本机路径。文档中的历史未提交/未部署描述仍指当时验证阶段，本地提交不表示发布或生产验收。

## 剩余边界

T01—T13的本地证据不授予部署或真实面板写入授权。每台主机的套餐单位、严格N×86400秒规则、真实锚点、Token权限和安装来源仍需按设计核对；GET成功不证明全部写权限。新能力记录产生后，不支持该能力的旧程序不得普通运行。发布、远端CI、Linux/systemd与实际3X-UI集成均未在本轮执行。
