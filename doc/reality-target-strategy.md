# REALITY Target 选择策略与跨 VPS 推荐命令

研究与实现日期：2026-12-03。状态：源码已实现，经过离线与回环验证；用户已回传两台 VMRack Los Angeles 的新推荐入口报告，已核对报告和离线重算，尚未完成实际 REALITY 验收。本文件是本项目选择策略的权威说明；DMIT 手册第 12 节及聊天中的大学优先建议属于此前评估，机构类型优先级以本文件为准。

## 1. 决策结论

**不默认优先大学、科研机构或大公司。先排除技术不合格或证据不足的目标，在合格目标中优先同 ASN，再比较从目标 VPS 出发的实测耗时、波动和备用网络分离程度。**

同 ASN 是目标地址与 VPS 地址的 BGP 起源自治系统有交集，不是证书颁发者的 ASN，也不意味着站点与 VPS 位于同机房。这里“借用证书”是上游对 REALITY 借用目标 TLS 外观的说法，不涉及获取第三方证书私钥。不能只挑一个 SNI：Target IP、SNI、可信证书名称、握手能力及响应行为必须一起验证。

官方明确建议同 ASN；此前只把它当作很弱的背景信息、转而给大学默认优先权，权重不合适。但“官方最佳实践”与“已证明任何同 ASN 目标都更难识别”是两种主张。本项目落实前者，不给后者编造成功率或安全分数。

| 选择因素 | 策略 | 不据此推断 |
|---|---|---|
| 目标位于中国防火墙以外 | 上游通用代理场景的必要条件；当前工具未核实，必须单独确认 | 公网 IP、VPS 城市、ASN、机构地址或 IP 地理库不能单独证明实际服务位置 |
| TLS 1.3、X25519 基线、ALPN h2、可信链/SAN | 已有探针的必需门槛 | 不等于完整 HTTP/2 请求、后量子或实际 REALITY 通过 |
| HTTP | HEAD 成功且无待解释的跳转/代理线索后进入自动短名单 | 405、301、Via 不一概等于不兼容；进入人工复核 |
| 同 ASN | 上述门槛通过后优先 | 不保证同城、同路径、同运营者，更不保证不被识别 |
| 公共 CDN/代理 | Cloudflare ASN 或头、代理头等触发复核 | 无头不证明无 CDN；企业站与学校站都可能托管于 CDN |
| 机构类别与品牌 | 保留来源与身份，排序权重为 0 | 大学不自动稳定，大公司不自动适合，ROR 分类不等于机构真实性验收 |
| 物理位置 | 用于发现附近机构与相关国家的镜像站 | 不拿机构坐标代替服务器位置，不用 IP 数值距离冒充网络距离 |
| VPS 实测 | 同档按 TCP+TLS 中位数、最大值排序 | 不等于吞吐或端到端访问速度，短时 3/3 不等于长期可用率 |
| 备用 | 不同域名、实际地址、ASN，且已知前缀不共同覆盖两地址 | 只是观测网络分离，不证明公司、机房、上游故障域完全独立 |

## 2. 主张与来源

检索方式：先直接读取用户指定的 XTLS 页面，再核对 REALITY 仓库 README；数据源接口使用各自官方文档和少量只读实测。所有网页按 2026-12-03 的正文检查，动态页面可能变化；实现版本独立于上游版本，不自动更新生产内核。

| 关键主张 | 已检查来源 | 证据层级与限制 |
|---|---|---|
| 同 ASN 是官方推荐最佳实践 | [XTLS REALITY 配置：回落限速说明](https://xtls.github.io/config/transports/reality.html) | 官方文档，置信度高；没有提供不同 ASN 的可识别率对照实验 |
| 非法 REALITY 请求会转发到 Target；免费 CDN 目标可能被借作转发节点 | [同一官方页的 target 警告](https://xtls.github.io/config/transports/reality.html) | 官方机制与风险说明；不是所有 CDN 必然不可用，也不授权本工具改变回落限速 |
| 境外目标、TLS 1.3/H2、跳转行为、网络距离是筛选因素 | [REALITY README](https://github.com/XTLS/REALITY/blob/main/README.en.md) | 上游建议；允许主域到 www 的例外，但当前自动排序将跳转留给人工复核 |
| 后量子密钥交换与额外签名有单独要求 | [XTLS REALITY 配置](https://xtls.github.io/config/transports/reality.html) | `xray tls ping` 可辅助检查；启用额外签名还涉及证书长度条件，当前 Python 探针未覆盖 |
| 地理接近并不总是网络接近 | [Debian 镜像说明](https://www.debian.org/mirror/list) | 独立项目经验支持用测量代替地图推断；并非 REALITY 安全实验 |
| ROR 有多种机构类别及地理字段 | [ROR 字段说明](https://ror.readme.io/docs/fields) | 发现元数据，不是网站可用性认证，也不是全行业企业目录 |
| 城市名可以带行政区，国家代码可过滤 | [Open-Meteo Geocoding](https://open-meteo.com/en/docs/geocoding-api) | 已实测洛杉矶同名歧义；非商业免费接口，无密钥，本项目不接付费接口 |

前两条 XTLS 来源属于同一项目，不能当成两份独立抗识别效果实验。关于“同 ASN 使网络归属看起来更合理”的解释属于与官方建议一致的工程推断；没有证据把它升级成普遍安全保证。大学优先或大公司优先未找到足够依据，不纳入自动权重。OCSP stapling、ServerHello 后握手记录组织、目标是否被大量 REALITY 用户采用等因素没有被当前工具测量，不能输出“全部最佳实践均通过”。

## 3. 新命令做什么

`reality recommend` 合并发现、验证与排序，运行期仅使用 Python 标准库，不调用面板、不执行外部程序、不安装依赖、不扫描地址段、不改变配置。需要与原探针相同的 CPython/OpenSSL 3、TLS 1.3/X25519/ALPN/CA 能力。

发现来源包括用户显式域名、既有种子、少量企业站点、ROR 六类机构（education、facility、company、nonprofit、government、healthcare），以及 [Debian 镜像主目录](https://mirror-master.debian.org/status/Mirrors.masterlist)。镜像先列物理位置所属国家；机构候选按距离排列而不按类型加分，两类来源交替分配域名预算。企业种子只是线索，不预标为通过。

没有免费公开接口能在本实现中提供完整的“ASN → 可用 HTTPS 域名”清单。工具逐个解析有限域名、查 ASN 再分类；不是查询 ASN 后扫描全部前缀。同 ASN 组为空时，明确表示覆盖不足，不伪造同 ASN 候选。已有可靠域名可用重复的 `--domain` 加入；它们必须重新验证。

验证优先级为显式基准、已发现同 ASN、其他候选。固定 IP、保留 SNI，每地址默认三次独立 TLS 握手，全部通过后读取有限 HTTP/1.1 HEAD；TLS 阶段单独检查 ALPN h2。发现用公开 DNS，验证刷新执行主机 DNS，发生漂移的旧 IP 不再推荐，未覆盖地址单独记入域名状态；同域名其他地址不合格不会抹掉一个已验证的固定 IP 配对。所有原始样本、来源错误、未验证项保留在 JSON 中。

### 排序档位

| 档位 | 含义 |
|---|---|
| `PREFERRED_SAME_ASN` | 这个固定 IPv4＋SNI 配对技术检查通过、无技术复核项、在耗时预算内、同 ASN；地域及实际 REALITY 仍待验 |
| `ALTERNATIVE_OTHER_ASN` | 这个固定配对满足相同技术门槛，但不属于同 ASN；不是整个域名已通过 |
| `REVIEW` | 这个配对的 HTTP/CDN/ASN 或耗时存在需要复核的证据，不进入自动短名单 |
| `INSUFFICIENT_EVIDENCE` | 未测、连接失败、取消、DNS 变化等导致证据不足 |
| `EXCLUDED` | 本轮明确 TLS 基线失败 |

Cloudflare AS13335、Cloudflare 响应头和已有代理头线索不因同 ASN 而免检。多起源 ASN 标为复核。默认最大 TCP+TLS 耗时预算为 150 ms，可用 `--max-connect-ms` 修改；这是本项目可配置的操作门槛，不是 XTLS 官方安全阈值。门槛内同 ASN 排在异 ASN 之前，代价是可能选择更慢但归属更合理的目标，报告保留原始耗时供人工取舍。

短名单明确标记 `recommendation_scope=FIXED_IPV4_WITH_SNI`，每域名只取一个表现较好的已测 IP，其他 IP 的验证证据仍保留。它只适用于连接这个具体 IPv4 并发送指定 SNI 的情况，不能把 IP 换成域名后沿用结论。`primary_candidate` 是本轮优先验收的候选，不是自动替换现有主用的指令；`backup_candidate` 在全部合格配对中寻找已观测 ASN/地址分离的目标，可能不在 `--top` 截取的展示名单里。找不到时返回空，不凑数。

### 配对、域名与必要待验项分别表达

推荐报告升级为 `vps-kit.reality-recommendation/v2`，策略版本为 `same-asn-after-technical-gates/v2`。这是尚未发布的新入口的报告契约修订；旧 probe/discover/verify 契约不变。不要继续把此前推荐报告 v1 中的 `ipv4_domain_coverage=PASS` 当作完整域名合格证明。

先对每个 IP 配对完成包括耗时、Cloudflare ASN、多起源 ASN 等在内的完整技术策略判定，再聚合至 `ranking.domain_assessments[域名]`。短名单及每个已执行配对也携带相同的 `domain_ipv4` 摘要。

| 字段 | 含义 |
|---|---|
| `ipv4_domain_coverage` | `COMPLETE` 表示当前及发现地址均完成计划采样；失败采样也算已执行。`INCOMPLETE` 表示有未采样/中断地址或无有效当前 DNS 证据 |
| `ipv4_domain_qualification` | `TECHNICALLY_QUALIFIED`：全部地址通过当前技术策略；`HAS_FAILED_ADDRESSES`：含基线失败；`REVIEW_REQUIRED`：含策略复核；`INSUFFICIENT_EVIDENCE`：缺少足够证据 |
| `uncovered_addresses` | 尚未完成采样的地址，包括预算省略或取消；不是所有失败地址 |
| `unqualified_addresses` | 未满足完整技术策略的地址，包含失败、复核和未测 |
| `failed_addresses` / `review_addresses` / `insufficient_evidence_addresses` | 保留各类已执行地址，失败与缺项并存时不会因域名汇总状态优先级而隐藏其他问题 |
| `target_outside_gfw` | 当前恒为 `NOT_VERIFIED`；固定配对、域名和排序总览均明确显示，不根据 VPS 地点、同 ASN、学校身份或输入国家推断 |
| `adoption_status` | 当前为 `PENDING_REQUIRED_CHECKS`；即使技术合格，也未完成地域、实际 REALITY 等采用前必要核验 |

例如：A 配对正常、B 配对 300 ms 时，A 可以列入固定 IP 候选；域名可以是 `coverage=COMPLETE`，但其资格为 `REVIEW_REQUIRED`。B 为 Cloudflare ASN 时同理。B 握手失败时，域名为 `HAS_FAILED_ADDRESSES`；B 尚未测试时为 `INSUFFICIENT_EVIDENCE`。这些情况都不会因 A 正常就把整个域名写成技术合格，也不会仅因 B 有问题就删除 A 的有效实测。

`TECHNICALLY_QUALIFIED` 只包括当前工具实现的 IPv4 技术检查，不包含地域、IPv6、后量子或实际 REALITY 验收。`primary_candidate` 和 `backup_candidate` 的适用范围同样是固定 IPv4＋SNI。当前不增加地域 API、地域自动断言或一键跳过待验的参数；用户须在采用前提供相应证据。

IPv6、后量子、完整 HTTP/2 业务、实际 REALITY 和长期稳定性明确标为未测。推荐仅适用于这些已测 IPv4 配对；使用域名 Target 前仍需核对可能连接的 AAAA 和实际 Xray 解析策略。

## 4. 在其他 VPS 使用

**新命令只存在于本次更新后的源码。旧 a6 发行附件及 `3b3ef44/source.tar.gz` 固定源码包都不包含 `recommend`，不得拿旧包执行以下步骤。** 本次不覆盖或重打包旧制品。将包含新命令的源码独立放到目标 VPS 后，在其根目录确认：

```bash
python3 -B bin/vps-kit reality recommend --help
```

应出现 `--location`、`--max-candidates` 等参数；`invalid choice` 表示仍在使用旧源码。不要执行 `pip install` 或替换现役 `/usr/local/lib/vps-kit/current` 来解决。

### 一条命令：IP＋物理城市

将占位符换成当前登录 VPS 的公网 IPv4。地名推荐使用英文城市、州全名及两位国家代码；无需发送机架或街道地址。命令必须在目标 VPS 执行，输入 IP 不会让本地电脑的请求自动从 VPS 发出。

```bash
python3 -B bin/vps-kit reality recommend \
  --vps-ip '填写本机公网IPv4' \
  --location 'Los Angeles, California, US' \
  --domain www.ipam.ucla.edu
```

`--domain` 可省略或多次使用；推荐加上当前 Target 作为基准。新入口不会因基准不属于机构/同 ASN 而将其过滤掉，也会对其执行三次 TLS 与 HEAD，解决旧流程 UCLA 漏测及无 HTTP 的缺口。

其他物理城市例如 `Tokyo, JP`、`Singapore, SG`；实际能否唯一匹配以 API 响应为准。洛杉矶只填 `Los Angeles, US` 实测会返回多个同名地点，工具返回 `LOCATION_SELECTION_REQUIRED` 和选项，**不会擅自选择第一条**。使用州全名或改用明确坐标。

### 精确坐标模式与保存报告

下面的洛杉矶坐标为城市中心近似值，不代表机房。替换 IP 后，在新源码根目录执行；使用新目录避免覆盖旧报告：

```bash
umask 077
ReportDir="$(mktemp -d ./reality-recommend-XXXXXXXX)"
```

确认成功创建并打印目录后，运行：

```bash
python3 -B bin/vps-kit reality recommend \
  --vps-ip '填写本机公网IPv4' \
  --latitude 34.05 --longitude -118.24 --country US \
  --domain www.ipam.ucla.edu \
  --max-domains 40 --max-candidates 80 \
  --samples 3 --top 10 --max-connect-ms 150 --timeout 5 \
  > "$ReportDir/recommendation.json"
printf 'RECOMMEND_EXIT_CODE=%s\n' "$?"
printf '报告目录：%s\n' "$ReportDir"
```

`--location` 与经纬度互斥。坐标模式的 `--country` 仅影响镜像国家排序，须与实际位置一致；不提供时不优先某一国家。无需同时调用旧 `discover`、拆批或单独 `probe`。

| 退出码 | 处理 |
|---|---|
| 0 | 有通过已实现技术检查的固定配对短名单，执行结束；地域等必要检查仍未完成，不表示可直接采用 |
| 1 | 来源/预算等导致部分执行，或没有合格短名单；读取证据，不自动重试 |
| 2 | 参数、环境、来源致命错误或位置需要选择；查看 `code` / `location_choices` |
| 130 | 取消；验证阶段尽量保留已收集样本。发现阶段取消可能只有取消标记 |

默认 40 个域名、最多每域 4 个发现 IPv4、总验证 80 个配对、每配对 3 次 TLS＋条件满足时 1 次 HEAD，即最多 320 次目标连接。公开数据请求共享 256 次预算、单响应 2 MiB 上限；不是每阶段重新获得预算。上限可调到 100 域名、160 配对、5 次样本，扩大范围仍可能撞到数据源预算，省略项始终报告。工具不自动重试，OS DNS 等待不受单阶段 `--timeout` 完全约束。

### 查看与交付

```bash
python3 -B - "$ReportDir/recommendation.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding='utf-8-sig') as f:
    data = json.load(f)
print('执行状态:', data.get('result'))
if 'ranking' not in data:
    print(json.dumps(data, ensure_ascii=False, indent=2))
    raise SystemExit('未生成排序，请先查看错误或地名选项')
r = data['ranking']
print('优先验收候选:', r['primary_candidate'])
print('分离网络的备用候选:', r['backup_candidate'])
print('适用范围:', r['recommendation_scope'])
print('目标位于中国防火墙以外:', r['target_outside_gfw'])
print('采用状态:', r['adoption_status'])
for row in r['shortlist']:
    print(row['tier'], row['sni'], row['address'], row['asns'],
          row['median_connect_tls_ms'], row['max_connect_tls_ms'])
    print('  域名IPv4:', row['domain_ipv4']['ipv4_domain_coverage'],
          row['domain_ipv4']['ipv4_domain_qualification'])
    print('  未覆盖:', row['domain_ipv4']['uncovered_addresses'],
          '未合格:', row['domain_ipv4']['unqualified_addresses'])
print('发现问题:', data['discovery']['issues'])
print('验证问题:', data['verification']['issues'])
print('未完成配对:', data['verification']['pending_candidates'])
PY
```

最终 JSON 包含 `discovery`、`verification`、`ranking.shortlist` 及所有已执行配对的 `ranking.evaluations`。原始报告含 VPS IPv4、定位及查询地址。下载后保留原件，按[离线导出说明](cli.md#离线导出分享副本)在本地 a8 目录生成新文件，复核后再决定分享范围。分享副本保留候选和测量信息，运行主机、城市、出口路径等补充说明也可能识别主机。请将副本作为独立文件，勿加入旧手册的 ZIP 白名单。

断线后先用 `ps -ww -eo pid,etime,args` 查找本次 `reality recommend` 进程，再检查报告；不要在旧进程仍运行时重跑。恢复时手动将 `ReportDir` 设为先前记录的目录。基础实现不提供断点恢复，空/损坏报告保留，确需重跑时另建新目录。

## 5. 后续验证与既有结果的解释

自动短名单只用于缩小验收范围。采用前先核实目标是否位于中国防火墙以外；明确不满足时不采用，无法确认时保留待验。地理数据库至多是线索，不能把注册国家或机构地址当作 CDN/Anycast 实际服务节点的证明。对当前 Target 和前 2—3 个候选换一个时段定向复测；实际采用前用当前 Xray 的 `tls ping` 核对版本相关能力，再进行 REALITY 新连接、业务、重连验收。额外后量子签名若启用，另核对上游的证书长度条件。本工具既不读取私钥，也不自动调用 Xray 或改入站。

已有 DMIT、VMRack 报告证明 UCLA 的单次 TLS 基线可用，但不包含它的 HEAD 与三次可比采样；因此不能将其直接塞入新排序冒充完整通过。DMIT 同 ASN 候选应得到比此前“大学优先”更明确的候选优先级；VMRack 同 ASN 为空时，非大学机构同样有资格进入替代名单，不能仅因 ALU 是大学就压过技术检查通过、耗时更低的其他机构。是否替换现有主用仍需收益证据，不由排名自动执行。

## 6. 本次验证记录

- 定向离线回归覆盖旧 probe/discover/verify、新入口、同 ASN 门槛、大学不加分、DNS 多地址漏测、CDN/慢目标复核、不同 ASN 备用、基准保留、预算与地名歧义。
- 对用户已有报告进行离线策略回放（没有发起新的 VPS 请求）：DMIT 的首个新候选为 marklib.com，分离 ASN 的备用为 ALU；VMRack 的首个新候选为 lacada.com，备用为 ALU。UCLA 独立单次 TLS 报告未混入三次 TLS/HEAD 排序，以上不是替换 UCLA 的指令。
- TLS 回环：16 项，15 通过、1 项 IPv6 回环不可用而跳过；为合成服务测试，不是真实 REALITY 验收。
- 只读公开数据源检查：Open-Meteo 返回多个美国 Los Angeles；加 California 后唯一命中；Debian 主目录解析 337 个镜像域名；ROR 公司查询第一页读取 20 条并明确报告截断。这些是 Windows 执行环境的数据源契约检查，不是 VPS 网络测试。
- 新推荐入口的 VPS 执行证据来自用户回传，见下节；实际 REALITY、IPv6、后量子及长期观察仍未验证。源码提交不代表生产部署，不改变此前固定源码包。

### 自检整改验证

本次修正只针对配对/域名混判和地域条件遗漏。新增反例覆盖同域名其他地址超时预算、Cloudflare/多起源 ASN、代理头、TLS 失败、未测、取消和连接证据不足；明确保留合格固定配对，分别报告域名覆盖与资格。即使全部 IPv4 技术合格且 VPS 国家为 US，地域与采用状态仍保持未验证/待核验。

### 用户回传的两台 VMRack 运行结果

2026-12-03 用户分别回传两台 VMRack Los Angeles 的 `recommendation.json`。以下是用户实测反馈与报告复核，不是维护者登录 VPS 独立运行；报告本身不认证执行主机拥有输入地址。两台均查询到 AS46783，使用当时系统路由，未发现同 ASN 候选；有限发现不证明该 ASN 没有合适站点。完整报告及 VPS 地址保留在用户本地，不入库。

| 项目 | 主机 A | 主机 B |
|---|---|---|
| 时间（UTC+8） | 16:39:41—16:41:09 | 16:52:42—16:54:08 |
| 报告 SHA256 | `1ffee2785959cd8034713c9e2baaebe578ea4f618b1812525c3a6cf52ebffd4b` | `f770933d3bc66f08f945d04d9c433977ec5386bb72f9958d9fef54265689d781` |
| 处理 / 实际 TLS 采样配对 | 53 / 48 | 55 / 49 |
| 自动合格配对 / 域名 | 14 / 9 | 15 / 10 |
| UCLA TCP＋TLS 中位 / 最大 ms | 5.958 / 6.335 | 6.288 / 7.192 |
| marklib TCP＋TLS 中位 / 最大 ms | 3.655 / 4.265 | 3.866 / 4.721 |
| DMH 两个地址的中位 ms | 3.731 / 89.294 | 3.624 / 89.818 |
| Berkeley 镜像站中位 / 最大 ms | 35.006 / 35.391 | 30.989 / 35.464 |
| 自动主用 / 备用候选 | marklib / DMH 快地址 | DMH 快地址 / marklib |

两份均为 `RECOMMENDATION_PARTIAL`、`VERIFICATION_COMPLETE`，无待继续执行的配对。部分状态来自无 A 记录和发现/验证之间的 DNS 变化；跳过旧地址不等于目标不兼容。排序及耗时重算与报告一致。上述 UCLA、marklib、DMH、Berkeley 配对均为三次 TLS 基线通过、HEAD 200；ALPN h2 与独立 HTTP/1.1 HEAD 不等于完整 HTTP/2 请求验收。

人工建议：如果已正常使用 UCLA，保留现有主用，优先验收 marklib 作为备用，Berkeley 作为次选；新机可对 UCLA 与 marklib 进行实际 REALITY 对照验收，marklib 是性能优先候选。两台观测到的约 2.3—2.4 ms 差异不能直接换算成业务提速或安全提升，也不能证明长期稳定性。AS906 的 marklib 对这两台 AS46783 主机没有同 ASN 优势。

DMH 两个地址均技术通过，但存在约 3.6—3.7 ms 与 89—90 ms 的明显差异，固定快地址的排名不能泛化到域名 Target。查询时 [AS19551 的 ARIN 记录](https://rdap.arin.net/registry/autnum/19551)为 INCAPSULA，[AS16625](https://rdap.arin.net/registry/autnum/16625)为 AKAMAI-AS；对应 DMH 和 Apple 候选仍需服务网络复核。当前实现只根据 Cloudflare ASN/响应头和 Via 头提示共享 CDN/代理，不能完整识别其他平台；`http_hints=[]` 不表示无 CDN，也不据此一律排除 CDN。报告中的自动排名只缩小验收范围，不直接产生配置建议。

后续集中补测 UCLA、marklib、Berkeley 的不同时段表现、当前 Xray TLS 能力和实际 REALITY 新连接/业务/重连。目标地域、IPv6、后量子及长期稳定性继续保留待验状态。两台报告需按主机和时间独立留存；操作步骤见 [VMRack 固定包测试手册](reality-vmrack-los-angeles.md)。
