# VMRack Los Angeles：REALITY recommend v2 独立测试

日期：2026-12-03。此说明对应已单独交付的 recommend v2 固定测试包，不使用旧 `3b3ef44/source.tar.gz`。新包基于已提交的 `5ca3bf774d611c6cb8602f06732fb5f359e25ef6`，仅叠加本次 REALITY 代码、测试和策略文档；这是本地测试快照，不是新的正式 Git 发行版本。源码仓库不包含该压缩包附件；本流程适用于已经取得下述包和校验文件的使用者。

默认目标：VMRack Los Angeles；现有 SNI：`www.ipam.ucla.edu`。若测试另一城市，必须在第 4 节函数定义中修改 `--location`；若当前 SNI 不同，修改 `--domain`，不要继承其他 VPS 的结论。

保持现有 vps-kit、3X-UI、Xray、SSH、防火墙、DNS 和客户端配置不变。无需安装依赖，不执行流量命令、不连接面板 API。使用现有私钥客户端登录和上传下载；不要求 Windows OpenSSH，不使用 Read-Host，不复制 `PS ...>` 或 `root@...#` 提示符。

## 1. VPS：创建唯一目录

登录要测试的 VMRack VPS，在 Bash 中先定义函数：

```bash
prepare_vmr_recommend_run() {
    umask 077
    mkdir -p /root/reality-candidate-runs || return 1
    WorkDir="$(mktemp -d /root/reality-candidate-runs/vmr-recommend-XXXXXXXX)" || return 1
    cd -- "$WorkDir" || return 1
    printf '本次独立目录：%s\n' "$WorkDir"
}
```

等提示符返回，再单独执行：

```bash
prepare_vmr_recommend_run
```

记录打印出的完整目录。失败时停止；不要停在父目录 `/root/reality-candidate-runs`。重新执行会创建另一个目录，所以正常情况下只调用一次。

## 2. 通过现有客户端上传两个文件

从已交付的固定包目录（原工作区相对路径为 `.tmp/local/reality-recommend-v2/00b57fa7332f/`）上传下列两个文件；若已移动，以实际保存目录为准，不从工作区重新打包：

- `vps-kit-reality-recommend-v2.tar.gz`
- `vps-kit-reality-recommend-v2.tar.gz.sha256`

上传到第 1 节打印的完整目录。不要上传 `verified-source`、工作区源码、凭据、数据库或现役配置。SFTP 窗口目录与 SSH 终端目录互相独立。

本包大小：501,488 字节。SHA256：

```text
62683c4ca5f66a9837ecf4beddbdb83e59f6353fd0a64bbdcc36537b92c2cd81
```

## 3. VPS：校验、解压、能力检查

先定义下面函数。任何失败都会返回终端，不主动注销 SSH。每次只在看到本节最终 `VMR_RECOMMEND_READY` 后才进入下一节。

```bash
check_vmr_recommend_source() {
    if [ -z "${WorkDir:-}" ] || [ "$(dirname "$WorkDir")" != /root/reality-candidate-runs ]; then
        printf 'STOP: 请先创建或恢复本次独立目录。\n'
        return 1
    fi
    cd -- "$WorkDir" || return 1
    umask 077
    sha256sum -c vps-kit-reality-recommend-v2.tar.gz.sha256 || return 1
    printf '%s  vps-kit-reality-recommend-v2.tar.gz\n' \
      '62683c4ca5f66a9837ecf4beddbdb83e59f6353fd0a64bbdcc36537b92c2cd81' \
      | sha256sum -c - || return 1
    if [ -e source ] || [ -e reports ]; then
        printf 'STOP: source 或 reports 已存在，请核对进度，不覆盖或重复解压。\n'
        return 1
    fi
    mkdir source reports || return 1
    tar -xzf vps-kit-reality-recommend-v2.tar.gz -C source || return 1
    cat /etc/os-release || return 1
    python3 -B - "$WorkDir/source" <<'PY'
import sys
import ssl
from pathlib import Path
if sys.implementation.name != 'cpython' or sys.version_info < (3, 11):
    raise SystemExit('STOP: 需要 CPython 3.11 或更新版本')
sys.path.insert(0, str(Path(sys.argv[1]) / 'src'))
from vps_kit.reality.probe import create_context
from vps_kit.reality.recommendation import SCHEMA
ctx = create_context()
if ctx.cert_store_stats().get('x509_ca', 0) == 0:
    raise SystemExit('STOP: 未加载 CA 信任证书')
if SCHEMA != 'vps-kit.reality-recommendation/v2':
    raise SystemExit('STOP: 不是本次 recommend v2 源码')
print('Python:', sys.version.split()[0])
print('OpenSSL:', ssl.OPENSSL_VERSION)
print('TLS_CONTEXT_CHECK=PASS')
print('REPORT_SCHEMA=' + SCHEMA)
PY
    if [ "$?" -ne 0 ]; then return 1; fi
    python3 -B "$WorkDir/source/bin/vps-kit" reality recommend --help || return 1
    printf 'VMR_RECOMMEND_READY\n'
}
```

定义完成后单独调用：

```bash
check_vmr_recommend_source
```

预期两次压缩包 `OK`、`TLS_CONTEXT_CHECK=PASS`、正确 v2 schema，以及 `VMR_RECOMMEND_READY`。失败时保留目录和输出，不升级系统或修改校验文件。环境不符合要求时先反馈错误。

## 4. VPS：一次命令完成发现、验证与排序

以下函数先验证 IP 格式和目录，再运行推荐，避免占位符错误留下误导报告。公开 IPv4 的归属仍须你与 VMRack 控制台核对：不能填 DMIT 的 IP，也不附 SSH 端口。

先定义函数：

```bash
run_vmr_recommend() {
    local VmrIPv4="${1:-}"
    if [ -z "${WorkDir:-}" ] || [ "$(dirname "$WorkDir")" != /root/reality-candidate-runs ] ||
       [ ! -f "$WorkDir/source/bin/vps-kit" ] || [ ! -d "$WorkDir/reports" ]; then
        printf 'STOP: 请先完成第 3 节，或恢复正确 WorkDir。\n'
        return 1
    fi
    python3 -B - "$VmrIPv4" <<'PY'
import ipaddress
import sys
try:
    address = ipaddress.IPv4Address(sys.argv[1])
except ValueError:
    raise SystemExit('STOP: 请把参数替换为 VMRack 本机公网 IPv4')
if not address.is_global or address.is_multicast or address.is_reserved:
    raise SystemExit('STOP: 必须使用本机公网 IPv4')
print('VPS_IPV4_FORMAT=PASS')
PY
    if [ "$?" -ne 0 ]; then return 1; fi
    if [ -e "$WorkDir/reports/recommendation.json" ]; then
        printf 'STOP: 本轮报告已存在，不覆盖；先按第 5、7 节检查。\n'
        return 1
    fi
    printf '正在发现与验证，请保持连接，完成前报告可能为空。\n'
    python3 -B "$WorkDir/source/bin/vps-kit" reality recommend \
      --vps-ip "$VmrIPv4" \
      --location 'Los Angeles, California, US' \
      --domain www.ipam.ucla.edu \
      --max-domains 40 --max-candidates 80 \
      --samples 3 --top 10 --max-connect-ms 150 --timeout 5 \
      > "$WorkDir/reports/recommendation.json"
    local RecommendRC=$?
    printf 'RECOMMEND_EXIT_CODE=%s\n' "$RecommendRC"
    printf '报告：%s/reports/recommendation.json\n' "$WorkDir"
    if [ "$RecommendRC" -eq 0 ] || [ "$RecommendRC" -eq 1 ]; then
        printf '请进入第 5 节查看具体结果，不根据退出码认定所有目标合格。\n'
    else
        printf 'STOP: 请保留报告并查看错误或位置选项，不直接重跑。\n'
    fi
    return "$RecommendRC"
}
```

把下面占位符换成当前 VMRack 公网 IPv4，再单独执行：

```bash
run_vmr_recommend '填写VMRack本机公网IPv4'
```

这会主动访问公开数据源及候选目标。默认最多发现 40 个域名、验证 80 个配对，每配对三次 TLS 和条件满足时的一次 HEAD，总目标连接不超过 320 次。公开来源共享 256 次请求预算。`--timeout 5` 是单阶段超时，不是整个任务时限，操作系统 DNS 等待也不完全受它约束。

当前 `www.ipam.ucla.edu` 作为显式基准优先参与，与其他目标使用相同采样与 HTTP 流程。无需再执行旧 discover/分批脚本/UCLA 单次 probe。程序在结束时才向 JSON 输出完整结果，运行中出现空文件正常，不据此重复启动。

| 退出码 | 含义 |
|---|---|
| 0 | 执行结束且有技术候选；不是生产验收，也不是所有候选通过 |
| 1 | 部分来源失败、预算省略或无合格短名单等；有效报告仍可分析 |
| 2 | 参数/环境/来源错误，或位置需选择；查看报告 code / location_choices |
| 130 | 取消；保留报告和现场 |

## 5. 查看报告

本段只读本地 JSON，不发起网络连接：

```bash
python3 -B - "$WorkDir/reports/recommendation.json" <<'PY'
import json
import sys
try:
    with open(sys.argv[1], encoding='utf-8-sig') as f:
        data = json.load(f)
except (OSError, ValueError) as error:
    raise SystemExit('报告不可读或不完整，请保留并按第 7 节检查：' + str(error))
print('执行状态:', data.get('result'))
if data.get('schema') != 'vps-kit.reality-recommendation/v2' or 'ranking' not in data:
    print(json.dumps(data, ensure_ascii=False, indent=2))
    raise SystemExit('未得到完整 v2 推荐结果，请查看上方错误或位置选项')
r = data['ranking']
print('本机查询 ASN:', data['discovery'].get('vps_network', {}).get('asns'))
print('优先验收配对:', r['primary_candidate'])
print('备用配对:', r['backup_candidate'])
print('适用范围:', r['recommendation_scope'])
print('目标位于中国防火墙以外:', r['target_outside_gfw'])
print('采用状态:', r['adoption_status'])
print('\n=== 固定 IPv4 + SNI 候选 ===')
for row in r['shortlist']:
    print(row['tier'], row['sni'], row['address'], 'ASN=', row['asns'],
          '中位/最大ms=', row['median_connect_tls_ms'], row['max_connect_tls_ms'])
    domain = row['domain_ipv4']
    print('  域名地址覆盖:', domain['ipv4_domain_coverage'],
          '域名技术资格:', domain['ipv4_domain_qualification'])
    print('  未覆盖:', domain['uncovered_addresses'], '未合格:', domain['unqualified_addresses'])
print('\n=== 当前 UCLA 基准 ===')
for row in r['evaluations']:
    if row['sni'] == 'www.ipam.ucla.edu':
        print(json.dumps(row, ensure_ascii=False, indent=2))
print('\n发现问题:', data['discovery']['issues'])
print('验证问题:', data['verification']['issues'])
print('未完成配对:', data['verification']['pending_candidates'])
PY
```

必须区分：

- `PREFERRED_SAME_ASN`：这个固定配对通过当前技术策略，且同 ASN。
- `ALTERNATIVE_OTHER_ASN`：这个固定配对通过当前技术策略，但不是同 ASN。
- `domain_ipv4` 单独表示整个域名的地址覆盖和技术资格；另一个地址失败，不自动否定已通过的固定 IP，也不能把整个域名说成通过。
- `target_outside_gfw=NOT_VERIFIED`、`adoption_status=PENDING_REQUIRED_CHECKS` 是明确的未验状态，不是命令报错。
- IPv6、后量子、实际 REALITY 与长期稳定性仍未验；排名不自动授权替换当前 UCLA。

## 6. 下载并发回结果

确认进程已经结束后，通过原有私钥客户端的文件传输窗口，下载：

```text
/root/reality-candidate-runs/本次vmr-recommend编号/reports/recommendation.json
```

保存到一个新的本地目录并保留原件。分析只需要本轮推荐报告，不需要重新发送源码包、SHA256 文件或旧的三份批次报告。不要使用旧 DMIT/VMRack 手册的 ZIP 白名单函数，它不包含此新文件名。

附上：

```text
运行主机：VMRack Los Angeles
当前 Target/SNI：www.ipam.ucla.edu
出口路径：普通系统路由 / WARP / 其他 / 不确定
运行情况：正常完成 / 断线 / 取消 / 异常
RECOMMEND_EXIT_CODE：填写实际值
```

报告中的 VPS IPv4、位置及查询地址可能多次出现。以上固定包只负责生成原始报告。下载后可在本地 a8 目录运行 `python -B bin/vps-kit reality redact --from-report recommendation.json --output share.json`，原件在其他目录时填写完整路径。按[离线导出说明](cli.md#离线导出分享副本)复核分享副本和运行说明中的候选、时间、网络归属和主机标识。不要发送私钥、密码、UUID、数据库、订阅或完整 Xray 配置。

## 7. 断线或中断后接续

重新登录同一 VMRack 主机，将以下路径替换为第 1 节实际记录的完整路径：

```bash
WorkDir='/root/reality-candidate-runs/替换为本次vmr-recommend目录名'
printf '%s\n' "$WorkDir"
ls -ld -- "$WorkDir" "$WorkDir/source" "$WorkDir/reports"
```

路径错误时停止。确认目录正确后，先查看进程：

```bash
ps -ww -eo pid,etime,args | grep -F -- "$WorkDir/source/bin/vps-kit" | grep -v '[g]rep'
```

若存在本次 recommend 进程，等待它结束，不重复启动。无匹配时 grep 通常返回 1；若 ps 命令自身报错，不能当作没有进程。

- 报告完整：直接执行第 5、6 节，下载分析。
- 报告为空、损坏或取消：保留文件和退出信息；可以先反馈，不把它认定为目标不兼容。
- 确需完整重跑：确认旧进程结束后，从第 1 节创建新目录，上传同一新测试包；不覆盖原报告、不重新打包、不重新执行旧包流程。
- 仅函数定义因断线丢失：可重新定义函数；不要因此再次调用创建目录或解压函数。运行已经开始时不调用第 4 节函数重跑。

## 8. 本包验证与边界

本地以提交基线和明确的 8 个 REALITY 覆盖文件构建，逐文件验证归档内容；141 个文件，未提交 traffic 文件未混入，原有已提交 traffic 基线保留。独立源码副本中 62 项 REALITY 离线测试通过，recommend --help 可用。包校验文件为 ASCII/LF。

这些本地检查不是某台 VPS 的运行证明。包生成时未提交或推送；后续源码和文档提交不会改变此固定包及 SHA256，也不构成正式发行或生产部署。旧固定源码包原样保留。测试输出和下载动作由你按本说明执行。包内旧 DMIT 操作手册是历史材料，本次以本说明为准；最新策略及用户回传结果摘要见 [REALITY Target 选择策略](reality-target-strategy.md)。
