# DMIT Los Angeles：REALITY 候选发现与验证操作手册

适用日期：2026-12-03。本手册固定使用提交 `3b3ef442613d88977e1b5cdcae5b19fc4e8bc673` 导出的源码包，包含 `reality discover` / `reality verify`；既有 a6 发行附件不包含这两个入口。第 1—11 节为操作步骤与评估标准；第 12 节记录用户于 2026-12-03 提供的 DMIT Los Angeles VPS 实测及 UCLA 补测，仅达到其中明确列出的验证层级。参数和数据契约以 [CLI 参考](cli.md#reality-候选发现与验证基础版)为准。

已完成本轮运行的读者，可直接查看第 12 节的结果、主备建议和补测清单；无需重新上传或全量验证。

## 1. 范围与前提

本流程从 Windows 上传已生成的固定源码包，在 DMIT Los Angeles VPS 的独立目录中发现并验证候选，最后下载报告。不再读取工作区源码进行打包，也不重新生成校验文件。

- 默认使用 root 和 Bash；连接与文件传输使用已经配置好私钥的现有客户端。Windows PowerShell 仅用于本地校验和结果压缩，不要求 Windows OpenSSH 可用。
- VPS 已有 CPython 3.11+、OpenSSL 3、系统 CA 信任证书，以及 `tar`、`sha256sum`。先检查能力，失败时停止，不自动安装或替换依赖。
- 沿用现有客户端中的服务器地址、端口、用户名和私钥设置；不要求导出或发送私钥，不修改服务器认证配置。
- 源码包由指定提交的 `git archive` 生成，包含该提交的源码、测试和文档，不含 `.git` 或工作区未提交的 `traffic` 源码、测试、调度说明及混合文档改动。包中保留该提交已有的 `traffic` 基线代码，但本流程不执行它的操作命令。
- 不执行 `pip install`、`traffic` 动作、systemd 操作、面板 API 调用或 Target/SNI 切换。
- 不覆盖现役 `/usr/local/lib/vps-kit/current`，不改动 3X-UI、Xray、DNS、SSH、防火墙或订阅配置。
- 原始源码包和校验文件保持不变。新增文件仅为选定的 Windows 下载目录中的报告/结果 ZIP，以及 VPS 的 `/root/reality-candidate-runs/<本次唯一编号>/`。

发现阶段访问公开数据源，验证阶段向候选发送 TCP/TLS 和有限 HTTP HEAD 请求。它们会使用 VPS 的现有网络路径；透明代理、TUN 和系统路由仍可能影响结果。工具不验证执行主机确实拥有输入的 VPS IP，因此应确认 SSH 登录的是目标 DMIT Los Angeles 主机。

## 2. 校验固定包，通过现有私钥客户端上传

本流程使用你已经能够成功登录 VPS 的客户端及其 SFTP/文件传输功能。客户端名称和界面可能不同，以下按目录和文件说明，不假定具体菜单。Windows OpenSSH 与现有客户端不一定共享私钥，本流程不调用 `ssh.exe` 或 `scp.exe`，也不要求修改服务器认证方式。

### 2.1 Windows：只校验现成文件

| 项目 | 固定值 |
|---|---|
| 源码提交 | `3b3ef442613d88977e1b5cdcae5b19fc4e8bc673` |
| 默认包目录（相对仓库根目录） | `.tmp/local/reality-source-package/3b3ef44/` |
| 源码包 | `source.tar.gz`，484,474 字节 |
| 校验文件 | `source.tar.gz.sha256`，ASCII 编码、LF 换行 |
| 源码包 SHA256 | `cd7d54a02630a0d4abf1cb4b19323b367b3eaa5f037761bc95be7508c6f90b03` |

**先只复制下面的函数定义。** 定义本身不运行校验、不请求输入。不要复制终端的 `PS ...>` 提示符。等提示符返回后，再单独执行下一代码块中的调用。这样错误会终止整个函数，不会在某条命令报错后继续打印成功。

```powershell
function Test-RealitySourcePackage {
    param([string]$PackageDir = (Join-Path (Get-Location).Path '.tmp/local/reality-source-package/3b3ef44'))
    $ErrorActionPreference = 'Stop'
    $ExpectedSha256 = 'cd7d54a02630a0d4abf1cb4b19323b367b3eaa5f037761bc95be7508c6f90b03'
    $PackageDir = (Resolve-Path -LiteralPath $PackageDir -ErrorAction Stop).Path
    $Archive = Join-Path $PackageDir 'source.tar.gz'
    $Checksum = Join-Path $PackageDir 'source.tar.gz.sha256'
    foreach ($File in @($Archive, $Checksum)) {
        if (-not (Test-Path -LiteralPath $File -PathType Leaf)) {
            throw "缺少固定制品：$File"
        }
    }
    $Actual = (Get-FileHash -LiteralPath $Archive -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($Actual -ne $ExpectedSha256) { throw '源码包 SHA256 不符，停止' }
    $CheckText = [System.Text.Encoding]::ASCII.GetString([System.IO.File]::ReadAllBytes($Checksum))
    if ($CheckText -cne "$ExpectedSha256  source.tar.gz`n") {
        throw '原始校验文件内容或 LF 换行不符，停止'
    }
    Write-Host '固定源码包与原始校验文件检查通过。'
    Write-Host "待上传：$Archive"
    Write-Host "待上传：$Checksum"
}
```

在仓库根目录打开的 PowerShell 中，单独执行：

```powershell
Test-RealitySourcePackage
```

如果文件已移动到其他目录，改用 `Test-RealitySourcePackage -PackageDir '实际目录完整路径'`，不要输入压缩包本身的路径。只有看到“固定源码包与原始校验文件检查通过”才继续；路径或摘要错误时先停止，不重新打包或重新生成校验文件。

**本手册在源码包生成后更新；包内同名手册仍是旧版本。以本文件为准，不执行包内重新打包或 Windows OpenSSH 上传的旧步骤。**

### 2.2 VPS：通过现有客户端创建独立目录

用已经配置好私钥的客户端登录 DMIT Los Angeles。在 VPS 的 Bash 中先定义函数，再单独调用；失败时返回终端，不主动退出 SSH。

```bash
prepare_reality_directory() {
    mkdir -p /root/reality-candidate-runs || return 1
    WorkDir="$(mktemp -d /root/reality-candidate-runs/lax-client-XXXXXXXX)" || return 1
    cd -- "$WorkDir" || return 1
    printf '本次独立目录（请记录完整路径）：%s\n' "$WorkDir"
}
```

```bash
prepare_reality_directory
```

只调用一次，记下打印出的 `/root/reality-candidate-runs/lax-client-…` 完整路径。文件传输窗口切换目录不会自动改变 SSH 终端的当前目录；本函数已经在终端执行了 `cd`。

### 2.3 上传到新目录并填写 VPS IPv4

在现有客户端的远端文件传输窗口中，进入刚打印的**完整独立目录**，将 `source.tar.gz` 和 `source.tar.gz.sha256` 原样上传到该目录。不要停留在父目录 `/root/reality-candidate-runs`。本步骤不上传本地工作区源码、配置或私钥。

上传结束后，在 VPS 终端检查：

```bash
pwd -P
ls -l -- "$WorkDir/source.tar.gz" "$WorkDir/source.tar.gz.sha256"
```

`pwd` 应为本次 `lax-client-…` 目录，两个文件均存在。任一文件缺失时停止，核对上传路径。

下面命令中的 `填写本机公网IPv4` 必须先替换为这台 DMIT Los Angeles VPS 的实际公网 IPv4。它不交互读取输入，不需要粘贴密码；通过检查后才创建 `vps-ip.txt`，已有相同值时保持原样，已有不同值则停止。

```bash
python3 -B - "$WorkDir" '填写本机公网IPv4' <<'PY'
import ipaddress
import sys
from pathlib import Path

try:
    address = ipaddress.IPv4Address(sys.argv[2])
except ValueError:
    raise SystemExit("STOP: 请将占位符替换为本机公网 IPv4，不附带端口")
if not address.is_global or address.is_multicast or address.is_reserved or address.is_loopback:
    raise SystemExit("STOP: 必须填写本机公网 IPv4")
work = Path(sys.argv[1]).resolve()
if work.parent != Path('/root/reality-candidate-runs'):
    raise SystemExit("STOP: 请先进入本次独立目录并恢复 WorkDir")
path = work / 'vps-ip.txt'
value = str(address)
if path.exists():
    if path.read_text(encoding='ascii').strip() != value:
        raise SystemExit("STOP: 已有 vps-ip.txt 与输入不同，不覆盖")
else:
    with path.open('x', encoding='ascii') as f:
        f.write(value + '\n')
print('VPS_IP_FILE=READY')
PY
```

只有看到 `VPS_IP_FILE=READY` 后才继续第 3 节。不依赖先前失败的 PowerShell 变量，也不需要 `run-info.json`。

### 2.4 已经把两个文件上传到父目录时

若文件实际在 `/root/reality-candidate-runs/source.tar.gz` 和同目录的校验文件中，不需要再次上传。先执行第 2.2 节创建独立目录，再执行下面的复制命令，保留父目录中的原文件：

```bash
copy_reality_uploaded_files() {
    if [ -z "${WorkDir:-}" ] || [ "$(dirname "$WorkDir")" != /root/reality-candidate-runs ]; then
        printf 'STOP: 请先完成第 2.2 节。\n'
        return 1
    fi
    if [ -e "$WorkDir/source.tar.gz" ] || [ -e "$WorkDir/source.tar.gz.sha256" ]; then
        printf 'STOP: 新目录已有文件，请核对，不覆盖。\n'
        return 1
    fi
    cp -- /root/reality-candidate-runs/source.tar.gz /root/reality-candidate-runs/source.tar.gz.sha256 "$WorkDir/" || return 1
    cd -- "$WorkDir" || return 1
    ls -l -- source.tar.gz source.tar.gz.sha256
}
```

```bash
copy_reality_uploaded_files
```

复制成功后跳过第 2.3 节的上传动作，只执行其中的目录检查和 IPv4 文件准备，再进入第 3 节。若你已按之前的接续命令建立了有效的 `lax-manual-…` 目录，应直接复用它，不再次创建；断线后的变量恢复见第 9.1 节。


## 3. VPS：校验、解压和能力检查

以下命令均在目标 VPS 的 Bash 中执行。每个代码块成功后再进入下一个；`exit 1` 会结束当前 SSH shell，以阻止失败后继续运行。

```bash
WorkDir="$(pwd -P)"
if [ "$(dirname "$WorkDir")" != /root/reality-candidate-runs ]; then
    printf 'STOP: 请先进入本次唯一编号目录。\n'
    exit 1
fi
umask 077

sha256sum -c source.tar.gz.sha256 || exit 1
mkdir "$WorkDir/source" "$WorkDir/reports" || exit 1
tar -xzf "$WorkDir/source.tar.gz" -C "$WorkDir/source" || exit 1
cd "$WorkDir/source" || exit 1
```

必须看到 `source.tar.gz: OK`，且没有解压错误。校验失败就停止，不修改校验文件来匹配错误的包。若目录已存在，先确认是否已执行过本步，不重复解压或覆盖文件。包内 `bin/`、`src/`、`doc/` 等目录直接解压到本次 `source/` 下，没有额外的顶层目录。

```bash
cat /etc/os-release

python3 -B - <<'PY'
import sys
import ssl

if sys.implementation.name != "cpython" or sys.version_info < (3, 11):
    raise SystemExit("STOP: 需要 CPython 3.11 或更新版本")

sys.path.insert(0, "src")
from vps_kit.reality.probe import create_context

context = create_context()
stats = context.cert_store_stats()
if stats.get("x509_ca", 0) == 0:
    raise SystemExit("STOP: 当前 Python 未加载到 CA 信任证书")

print("Python:", sys.version.split()[0])
print("OpenSSL:", ssl.OPENSSL_VERSION)
print("CA certificates:", stats["x509_ca"])
print("TLS_CONTEXT_CHECK=PASS")
PY
if [ "$?" -ne 0 ]; then exit 1; fi

python3 -B bin/vps-kit reality || exit 1
```

预期看到 `TLS_CONTEXT_CHECK=PASS`，以及含 `probe`、`discover`、`verify` 的 `actions` 数组。此检查只创建 TLS 上下文，不连接候选，也不证明目标可用。能力不满足时停止，记录错误，不在本流程中升级运行环境。

## 4. VPS：发现 Los Angeles 候选

搜索中心采用洛杉矶市区近似坐标，半径 100 km，并优先查询此前使用的 `www.ipam.ucla.edu`。该坐标不是实际机房位置；显式指定坐标会跳过 IPinfo 定位。

正常域名不需要 `\.` 转义。命令只发现候选，不证明 TLS 通过。

```bash
VPS_IP="$(tr -d '\r\n' < "$WorkDir/vps-ip.txt")"

if [ -e "$WorkDir/reports/candidates-lax.json" ]; then
    printf 'STOP: 发现报告已存在，请保留旧结果，勿直接覆盖。\n'
else
    python3 -B "$WorkDir/source/bin/vps-kit" reality discover \
      --vps-ip "$VPS_IP" \
      --latitude 34.05 \
      --longitude -118.24 \
      --radius-km 100 \
      --institution-pages 3 \
      --max-domains 40 \
      --domain www.ipam.ucla.edu \
      --timeout 5 \
      > "$WorkDir/reports/candidates-lax.json"
    DISCOVER_RC=$?
    printf 'DISCOVER_EXIT_CODE=%s\n' "$DISCOVER_RC"
fi
```

| 退出码 | 处理 |
|---|---|
| `0` | 本次有限发现流程完成，查看结果 |
| `1` | 存在部分失败；有效报告中的候选仍可进入验证 |
| `2` 或其他错误码 | 查看错误，不进入验证 |
| `130` | 已取消，先检查报告是否完整，不直接进入验证 |

输入的 VPS IPv4 会交给 RIPEstat，候选域名交给 Google Public DNS，坐标范围交给 ROR。使用的公开接口不需要本工具持有凭据，可能限流或不可用。数据源和覆盖限制详见 [CLI 参考](cli.md#reality-候选发现与验证基础版)。

## 5. VPS：查看两组发现结果

以下命令只读取报告，不联网：

```bash
python3 -B - "$WorkDir/reports/candidates-lax.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8-sig") as f:
    data = json.load(f)
if data.get("schema") != "vps-kit.reality-candidates/v1":
    print(json.dumps(data, ensure_ascii=False, indent=2))
    raise SystemExit("STOP: 不是有效的候选发现报告")

print("发现状态:", data["result"])
print("VPS ASN:", data.get("vps_network", {}).get("asns"))
print("候选配对总数:", len(data["candidates"]))
by_id = {row["id"]: row for row in data["candidates"]}

for group, title in (
    ("same_asn", "同 ASN 候选"),
    ("nearby_institutions", "附近大学/研究机构候选"),
):
    ids = data["groups"].get(group, [])
    print(f"\n=== {title}：{len(ids)} 个配对 ===")
    for candidate_id in ids:
        row = by_id[candidate_id]
        institutions = "; ".join(
            f'{x["name"]} ({x["distance_km"]} km)'
            for x in row.get("institutions", [])
        )
        asns = (row.get("network") or {}).get("asns", [])
        print(f'{row["sni"]}\t{row["address"]}\tASN={asns}\t{institutions}')

for key, title in (
    ("coverage", "覆盖范围"),
    ("issues", "数据源/发现问题"),
    ("not_matched", "未匹配分组的已解析配对"),
):
    print(f"\n=== {title} ===")
    print(json.dumps(data.get(key), ensure_ascii=False, indent=2))
PY
```

判断规则：

- 不预设该 VPS 一定属于 AS906，以当前 `vps_network.asns` 为准。
- 两组可以重叠，不能把两组数量直接相加作为配对总数。
- “附近”指机构所在地，而非服务器位置；大学网站也可能托管于外地或 CDN。
- `--domain` 会优先查询 UCLA 域名，但仍须匹配同 ASN 或本轮识别的附近机构才能进入候选组。2026-12-03 本轮 UCLA 因 `NO_GROUP_MATCH` 未进入批次，不能将“已指定域名”当成“已验证”；补测结果与限制见第 12.3 节。
- 空组是有效结果，不代表该 ASN 没有网站；本工具不提供 ASN 完整主机清单。
- 若候选总数为 0，停止验证，先检查 `issues`、`coverage` 和 `not_matched`。

## 6. VPS：分批验证全部已发现配对

一个域名可能解析到多个 IPv4，因此 40 个域名可能产生超过 40 个配对。以下脚本每批最多 40 个配对，每个配对计划采样 3 次，再由工具按条件执行 HTTP HEAD。

保持 SSH 会话连接。超时较多时运行时间会增加；`--timeout 5` 不是整个任务的总时限，也不覆盖操作系统 DNS 等待。批次脚本是本文的人工执行辅助步骤，不新增常驻服务。

```bash
python3 -B - "$WorkDir" <<'PY'
import json
import subprocess
import sys
from pathlib import Path

work = Path(sys.argv[1])
reports = work / "reports"
entry = work / "source" / "bin" / "vps-kit"
# 先使用工具自身的只读校验器检查完整输入，再拆批；无网络请求
sys.path.insert(0, str(work / "source" / "src"))
from vps_kit.reality.verification import read_candidates
read_candidates(reports / "candidates-lax.json")
with (reports / "candidates-lax.json").open(encoding="utf-8-sig") as f:
    discovery = json.load(f)

if (
    discovery.get("schema") != "vps-kit.reality-candidates/v1"
    or discovery.get("result") not in ("DISCOVERY_COMPLETE", "DISCOVERY_PARTIAL")
):
    raise SystemExit("STOP: 发现报告无效，不能进入验证")
rows = discovery.get("candidates", [])
if not rows:
    raise SystemExit("STOP: 没有可验证候选")

batch_count = (len(rows) + 39) // 40
for number in range(1, batch_count + 1):
    for prefix in ("candidates-batch", "verification"):
        path = reports / f"{prefix}-{number:03d}.json"
        if path.exists():
            raise SystemExit(f"STOP: 文件已存在，保留已有结果：{path}")

exit_codes = []
for number, start in enumerate(range(0, len(rows), 40), 1):
    batch_rows = rows[start:start + 40]
    batch = dict(discovery)
    batch["candidates"] = batch_rows
    batch["groups"] = {
        group: [row["id"] for row in batch_rows if group in row["groups"]]
        for group in ("same_asn", "nearby_institutions")
    }
    batch["batch"] = {
        "number": number,
        "total": batch_count,
        "original_candidate_count": len(rows),
    }
    batch_path = reports / f"candidates-batch-{number:03d}.json"
    output_path = reports / f"verification-{number:03d}.json"
    with batch_path.open("x", encoding="utf-8") as f:
        json.dump(batch, f, ensure_ascii=False, indent=2)

    print(f"正在验证第 {number}/{batch_count} 批，{len(batch_rows)} 个配对……", flush=True)
    with output_path.open("x", encoding="utf-8") as output:
        completed = subprocess.run(
            [
                sys.executable, "-B", str(entry), "reality", "verify",
                "--from-discovery", str(batch_path),
                "--samples", "3", "--max-candidates", "40", "--timeout", "5",
            ],
            stdout=output,
            check=False,
        )
    rc = completed.returncode
    exit_codes.append(rc)
    print(f"第 {number} 批退出码：{rc}；报告：{output_path}", flush=True)
    if rc not in (0, 1):
        raise SystemExit(f"STOP: 第 {number} 批未正常完成，保留报告，不继续下一批")

print("全部批次已执行。退出码：", exit_codes)
print("退出码 1 表示存在失败、复核项或证据缺口，请查看报告。")
PY
```

脚本在拆批前使用工具自身的只读校验器检查完整报告，各批工具再校验自己的输入；非法地址、端口、分组或自身目标会在发起候选验证前被拒绝。每批输入中的 `coverage` 沿用原发现报告，表示原始发现覆盖范围，不是本批验证范围。

验证退出码 `0` 表示该批满足当前检查条件且没有报告级缺口；`1` 表示有失败、复核或不完整项，脚本继续下一批；其他退出码停止后续批次。辅助脚本自身结束不等于所有候选通过，应以每批报告为准。

每批最多 160 次候选连接（40 ×〔3 次 TLS + 1 次 HEAD〕），多个批次的总量累加，公开 ASN 查询另计。没有失败后自动追加的采样，也不扫描网段。

## 7. VPS：查看验证排名与失败原因

下面汇总已生成报告，并把 DNS 阶段失败等尚未确认当前分组的记录单独列出。存在无法读取的文件、未完成批次或待完成候选时，不能宣称全部验证完成。

```bash
python3 -B - "$WorkDir/reports" <<'PY'
import json
import sys
from pathlib import Path

reports = Path(sys.argv[1])
files = sorted(reports.glob("verification-[0-9][0-9][0-9].json"))
if not files:
    raise SystemExit("没有找到验证报告")

all_rows = []
report_problems = []
for path in files:
    try:
        with path.open(encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError) as error:
        print(f"\n报告无法读取：{path.name}；{type(error).__name__}")
        report_problems.append(f"{path.name}: UNREADABLE")
        continue
    print(f"\n=== {path.name} ===")
    print(
        "状态:", data.get("result"),
        "已尝试连接:", data.get("connections_attempted"),
        "待完成候选:", data.get("pending_candidates"),
    )
    if data.get("schema") != "vps-kit.reality-verification/v1":
        print(json.dumps(data, ensure_ascii=False, indent=2))
        report_problems.append(f"{path.name}: INVALID_SCHEMA")
        continue
    if data.get("result") != "VERIFICATION_COMPLETE" or data.get("pending_candidates") != 0:
        report_problems.append(f"{path.name}: NOT_FINISHED")
    if data.get("issues"):
        print("报告级问题:")
        print(json.dumps(data["issues"], ensure_ascii=False, indent=2))
    for row in data.get("results", []):
        row["planned_samples"] = data.get("samples_per_address", "?")
        all_rows.append(row)

with (reports / "candidates-lax.json").open(encoding="utf-8-sig") as f:
    expected = {row["id"] for row in json.load(f)["candidates"]}
observed = {row["id"] for row in all_rows}
print("\n发现配对数:", len(expected), "已有结果配对数:", len(observed))
missing = sorted(expected - observed)
if missing:
    print("缺少验证结果的配对:", json.dumps(missing, ensure_ascii=False))
unfinished = sorted({row["id"] for row in all_rows if row.get("completed") is not True})
unexpected = sorted(observed - expected)
duplicates = len(all_rows) != len(observed)
if unfinished:
    print("已有记录但尚未完成本轮处理的配对:", json.dumps(unfinished, ensure_ascii=False))
if unexpected or duplicates:
    print("报告集合不一致：额外配对:", unexpected, "重复记录:", duplicates)
if report_problems:
    print("未完成或不可读的报告:", report_problems)
finished = not (missing or unfinished or unexpected or duplicates or report_problems)
print("批次处理完整性:", "COMPLETE" if finished else "INCOMPLETE")
print("注意：COMPLETE 仅指本轮处理完成，不表示 TLS 全部通过。")

priority = {
    "CANDIDATE_PASS": 0, "REVIEW_REQUIRED": 1,
    "INCOMPLETE": 2, "BASELINE_FAIL": 3,
}
all_rows.sort(key=lambda row: (
    priority.get(row.get("status"), 9),
    -row.get("baseline_passes", 0),
    row.get("median_connect_tls_ms", float("inf")),
    row["id"],
))

for group, title in (
    ("same_asn", "当前确认的同 ASN 候选"),
    ("nearby_institutions", "附近机构候选"),
    (None, "未完成当前分组确认的候选"),
):
    if group is None:
        selected = [row for row in all_rows if not row.get("groups")]
    else:
        selected = [row for row in all_rows if group in row.get("groups", [])]
    print(f"\n=== {title}：{len(selected)} 个配对 ===")
    print("状态\tSNI\tIPv4\tTLS通过/计划\t中位耗时ms\tHTTP")
    for row in selected:
        http = row.get("http", {})
        # 取消时可能已有通过采样，但工具尚未写入 baseline_passes 汇总
        passes = sum(sample.get("status") == "BASELINE_PASS" for sample in row.get("samples", []))
        print(
            f'{row["status"]}\t{row["sni"]}\t{row["address"]}\t'
            f'{passes}/{row["planned_samples"]}\t'
            f'{row.get("median_connect_tls_ms", "-")}\t'
            f'{http.get("status_code", http.get("status", "-"))}'
        )
        if row["status"] != "CANDIDATE_PASS":
            details = {
                "code": row.get("code"),
                "issues": row.get("issues", []),
                "http_code": http.get("code"),
                "http_hints": http.get("hints", []),
                "redirect_host": http.get("redirect_host"),
                "failed_samples": [
                    sample.get("code") for sample in row.get("samples", [])
                    if sample.get("status") != "BASELINE_PASS"
                ],
            }
            print("  原因:", json.dumps(details, ensure_ascii=False))
        if not row.get("groups"):
            print("  发现阶段分组:", row.get("discovery_groups", []))
PY
```

| 结果或提示 | 含义与处理 |
|---|---|
| `CANDIDATE_PASS` | 当前配对本轮 TLS 与 HEAD 检查通过，可进入人工比较 |
| `REVIEW_REQUIRED` | 核对 HTTP 状态、跳转、CDN/代理头线索或 ASN 问题，不直接判为可用或不可用 |
| `BASELINE_FAIL` | 明确的 TLS 基线失败；查看具体采样错误 |
| `INCOMPLETE` | 证据不完整，不能判为可用 |
| `DNS_CHANGED_REDISCOVER` | 原 IP 不在当前 DNS 中，重新发现再验证，不手改旧报告冒充同一次结果 |
| `DNS_NONPUBLIC_OR_RESERVED_ADDRESS` | 系统 DNS 返回非公网/保留地址；本流程不自动修改 DNS |
| `CURRENT_ADDRESSES_UNTESTED` | 域名还有未覆盖地址，已测 IP 结论不能泛化到整个域名；分批时也可能表示其他地址在别批，应结合完整报告判断 |
| `ASN_CHANGED` | 当前 ASN 与发现阶段的同 ASN 判断不一致，需要复核 |

中位耗时为 TCP 建连和 TLS 握手耗时之和的中位数，不是网页访问时间或代理吞吐量。可按具体 IP 配对比较 `www.ipam.ucla.edu` 与其他候选的成功次数、HTTP 结果和耗时。

同 ASN、大学身份、短时低延迟都不单独证明长期更适合。`reality=NOT_TESTED` 和 `stability=SHORT_RUN_ONLY` 是预期标记，分别表示尚未进行实际 REALITY 客户端验收，以及仅为短时采样。附近机构身份沿用发现报告，验证时不再次查询 ROR。

## 8. 整理、下载并打包报告供分析

### 8.1 需要提供哪些文件

每次运行独立保留整套 `reports`，包括失败与部分完成结果。需隐藏 VPS 地址时，逐份生成并复核分享副本，在独立目录下按原文件名打包。不要混入原件或其他轮次的同名文件。

| 文件 | 用途 | 提供要求 |
|---|---|---|
| `candidates-lax.json` | 核对 VPS ASN、两组候选、机构名称与距离、发现来源、覆盖范围与错误 | 必需 |
| 所有 `verification-001.json`、`verification-002.json` 等 | 比较这台 VPS 的 TLS/HTTP 实测、耗时、DNS/ASN 变化、失败和未完成项 | 必需；包括失败、取消或不完整的批次 |
| 所有 `candidates-batch-001.json`、`candidates-batch-002.json` 等 | 对照每批计划验证的配对，核查漏测或中断 | 建议全部提供，打包时保留 |

单独使用 `reality probe` 补测的 JSON 不支持自动脱敏，先人工检查，再决定是否作为独立附件提供，并注明必要的批次、位置和时间。不要改名为 `verification-NNN.json`，也不要放进下方打包函数的 `reports` 白名单目录；两种报告的 schema 与采样方式不同。2026-12-03 的 UCLA 补测来自用户粘贴，摘录见第 12.3 节。

没有生成某份报告时，不创建空文件补齐；说明缺失原因，并提供已有文件。损坏或空的报告也保留，它们可能是中断证据。可以提供部分结果进行诊断，但不能把它们当作完整候选比较。

本机地址还可能出现在定位查询 URL、自身目标排除和 DNS 地址列表，只改 `vps_ipv4` 会漏掉这些信息。下载后保留原件，使用本地 a8 的[离线导出命令](cli.md#离线导出分享副本)，逐份处理 `candidates-lax.json`、`candidates-batch-NNN.json` 和 `verification-NNN.json`。输出放入一个全新父目录下的 `reports` 子目录，保持原文件名。当前手册使用的历史固定包没有导出命令。分享副本移除了位置和距离，保留候选、ASN、测量及失败原因，仅供分析。遇到空文件、损坏文件或导出失败时，注明缺失原因，不把未处理的原件补进分享目录。

不需要发送源码包、`run-info.json`、SSH 私钥或密码、3X-UI 数据库、Xray 配置、订阅链接及客户端 UUID。不要把这些文件放进 `reports` 目录或结果压缩包。

### 8.2 下载本轮完整 reports 目录

先确认第 6 节已结束；发生断线或取消时，按第 9.2 节确认本次进程已停止，再下载。运行中不要打包或下载正在写入的报告，以免拿到不同时间的快照。

在 VPS 终端打印本次报告路径：

```bash
printf '本次工作目录：%s\n' "$WorkDir"
printf '需要下载的目录：%s/reports\n' "$WorkDir"
```

使用同一个已配置私钥的客户端，在文件传输窗口进入打印的本次目录，将其中的整个 `reports` 文件夹下载到 Windows 的一个**新建空目录**，例如自行选择 `reality-results-本次编号`。下载后应形成“本地父目录 / reports / JSON 文件”的结构。不要混合不同轮次的同名报告，也不要使用之前失败的 Windows `scp.exe` 命令。

下载失败时保留远端原件和本地部分副本，排查客户端错误后另选新建空目录重新下载。无需退出 SSH 会话；目录和客户端登录状态各自独立。

目录结构：

```text
reports/
  candidates-lax.json          完整发现结果
  candidates-batch-001.json    第一批验证输入
  verification-001.json        第一批验证结果
  ...                         更多批次按编号继续
```

### 8.3 在 Windows 打包下载的报告

在 PowerShell 窗口先定义下面的压缩函数，再单独调用。需隐藏 VPS IP 时，先完成第 8.1 节的逐份导出和人工复核。下面的 `-DownloadDir` 应传入**分享副本的父目录**，避免打包原始下载目录。使用 Windows 自带的 `Compress-Archive`，不依赖原上传窗口、旧变量或 Windows SSH，也不重新打包源码。

```powershell
function New-RealityReportZip {
    param([Parameter(Mandatory)][string]$DownloadDir)
    $ErrorActionPreference = 'Stop'
    $DownloadDir = (Resolve-Path -LiteralPath $DownloadDir -ErrorAction Stop).Path
    $ReportDir = Join-Path $DownloadDir 'reports'
    if (-not (Test-Path -LiteralPath $ReportDir -PathType Container)) {
        throw '未找到下载的 reports 目录，请先完成第 8.2 节'
    }

    # 列出将分享的文件；只允许本工具生成的报告文件名，拒绝混入其他文件
    $ReportFiles = @(Get-ChildItem -LiteralPath $ReportDir -Force)
    if ($ReportFiles.Count -eq 0) { throw 'reports 目录为空，没有可打包的报告' }
    foreach ($ReportFile in $ReportFiles) {
        if ($ReportFile.PSIsContainer -or
            ($ReportFile.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -or
            $ReportFile.Name -notmatch '^(candidates-lax|candidates-batch-[0-9]{3}|verification-[0-9]{3})\.json$') {
            throw "发现非预期文件或目录：$($ReportFile.Name)；请先核对，不自动删除"
        }
    }
    $ReportFiles | Select-Object Name, Length

    $ReportZip = Join-Path $DownloadDir 'reality-results.zip'
    if (Test-Path -LiteralPath $ReportZip) {
        throw '结果压缩包已存在；请保留旧包，勿直接覆盖'
    }
    Compress-Archive -LiteralPath $ReportDir -DestinationPath $ReportZip `
        -CompressionLevel Optimal -ErrorAction Stop
    Write-Host '请在当前对话中上传这个结果压缩包：'
    Write-Host $ReportZip
}
```

定义完成后，**先把下面路径替换为包含已复核 `reports` 文件夹的父目录完整路径**，再单独执行。不要填写 `reports` 文件夹自身或 VPS 路径：

```powershell
New-RealityReportZip -DownloadDir '替换为包含已复核 reports 子目录的父目录完整路径'
```

这是结果压缩包，名称为 `reality-results.zip`，与固定源码包 `source.tar.gz` 无关。命令不会自动向对话、邮箱或其他服务发送文件；请手动附加 ZIP。文件名检查只能防止误放其他文件，不能证明 JSON 内不含个人信息。

### 8.4 发送结果时附上运行说明

上传 ZIP 时，可复制填写下面的模板。测试时间已有报告记录，无需额外截图或抄录整份终端输出。

```text
运行位置：DMIT Los Angeles VPS / 其他（请说明）
出口路径：普通系统路由 / WARP / 透明代理或特殊路由 / 不确定
运行过程：正常完成 / SSH 断线 / 手动取消 / 异常退出（简述）
报告范围：同一轮完整 reports / 部分结果（说明缺少哪些文件）
是否有多轮测试：无 / 有（分别打包，说明顺序）
当前实际 REALITY 目标：仍为 www.ipam.ucla.edu / 已更换 / 尚未使用
近期实际使用反馈：是否出现连接失败、超时；如有，说明大致时段和频率
是否使用已核对的分享副本：是 / 否（原报告可能含本机地址和定位信息）
```

实际使用反馈会与工具检测证据分别记录，不将用户反馈写成工具已独立复现的结果。报告内没有 UCLA 配对时也先发送已有完整报告，不手动添加或改写一个“通过”的基准结果；补测按第 11 节的规则处理。

保留原报告、固定源码包、原始 SHA256 文件及本次目录记录，便于确认当时使用的提交和结果。本流程没有修改服务配置，无需恢复或重启现有服务；也不执行目录删除。

## 9. 断线、窗口关闭与再次运行

### 9.1 只恢复会话，不重复上传或解压

重新使用现有客户端连接 VPS，不需要恢复 PowerShell 上传变量，也不依赖此前未成功生成的 `run-info.json`。在 VPS 终端执行 `cd '本次独立目录完整路径'`，将路径替换为之前记录的 `lax-client-…` 或 `lax-manual-…` 目录；不能停在父目录。

忘记目录时可只读列出报告位置，再根据自己的运行记录选择对应目录，不自动选择“最新”目录：

```bash
find /root/reality-candidate-runs -maxdepth 3 -type f -name candidates-lax.json -print
```

进入已记录的本次目录后，恢复 Bash 变量和源码工作目录：

```bash
WorkDir="$(pwd -P)"
if [ "$(dirname "$WorkDir")" != /root/reality-candidate-runs ]; then
    printf 'STOP: 请先进入已记录的本次目录。\n'
    exit 1
fi
cd "$WorkDir/source" || exit 1
```

本段恢复目录的命令适用于第 3 节已经成功解压的会话；恢复后先按第 9.2 节检查是否仍有本次进程，再按下表接续，不一律跳到第 7 节。

| 中断位置 | 接续方式 |
|---|---|
| 上传失败或解压未确认成功 | 保留目录；排查失败原因后从第 2 节使用同一固定包创建新编号，不复用部分源码 |
| 第 3 节完成，但尚未发现候选 | 恢复目录后执行第 3 节能力检查代码块，再执行第 4 节 |
| 发现已结束，尚未开始验证 | 第 5 节确认报告有效且有候选，再执行第 6 节；无效/不完整报告按新编号重跑 |
| 已开始分批验证 | 先执行第 9.2 节，再查看第 7 节；不直接重跑第 6 节 |
| 只需下载已有报告 | 确认进程已结束，使用现有客户端按第 8.2 节下载，再按第 8.3 节打包；无需重复验证 |

每次下载都手动选用新建空目录；保留下载失败的部分副本，不混合新旧文件。连接和下载均沿用现有客户端的私钥设置。

### 9.2 验证被中断或报告不完整

SSH 断开不证明后台进程已停止。恢复 `$WorkDir` 后，先检查完整命令行是否仍包含本次独立目录，不启动重叠验证：

```bash
ps -ww -eo pid,etime,args | grep -F -- "$WorkDir" | grep -v '[g]rep'
```

该命令同时匹配 `python3 -B - <本次目录>` 批次父进程、使用绝对入口路径的发现进程和验证子进程；不会只在子进程存在时才显示。无匹配时通常退出码为 1，不是配置故障。若显示 `ps` 自身报错，则本次检查失败，不能按“无进程”处理。

若仍有本次 Python 进程，先等待并检查报告；不要因看不到终端输出就再次启动。中断可能留下空或不完整 JSON，第 7 节会提示无法读取；取消也可能留下一个含部分采样的记录。汇总中的 `INCOMPLETE` 会保留这些情况，不能仅凭“已有结果配对数”等于发现数判定结束。

确需完整重跑时，先确认前一次进程已结束，再从第 2 节使用同一固定源码包生成新的唯一目录，不从工作区重新打包。保留前一次证据，不删除旧结果、不覆盖现役源码。该基础流程不提供断点续跑，也不自动修改已有发现报告。

## 10. 完成标准与后续边界

- Windows 固定摘要和原校验文件检查通过，VPS 上传包 SHA256 校验通过，运行环境检查通过。
- 发现报告可读，两组候选、来源问题和覆盖限制均已查看。
- 所有计划批次均有完整报告；缺少结果和待完成项已单独识别。
- 结果已下载保存；需要分析时按第 8 节提供完整结果包及运行说明，按第 11 节比较主备候选。不能把“辅助脚本结束”当成“所有候选通过”。
- 当前配置保持不变；本流程到候选比较为止，不切换 Target/SNI。

候选最终采用仍需单独进行实际 REALITY 客户端与业务验收。本文不把短时 TLS/HEAD 检查写成长期稳定性、后量子兼容或抗封锁效果证明。

## 11. 主用与备用目标的评估标准

评估以本次 DMIT Los Angeles VPS 的实测为基础，分别列出同 ASN 与附近大学、研究机构候选，并与 `www.ipam.ucla.edu` 对照。比较单位是具体的“域名 + IPv4”配对；两组有重叠时不重复计为独立候选。

### 11.1 先确认比较证据足够

- 检查所有批次、完整性标记和待完成项，保留失败结果。报告来源、出口路径或测试时段不同的结果分别标注，不直接混排成同一次测试。
- `www.ipam.ucla.edu` 必须有来自同一 VPS、出口条件可比且时间接近的有效验证记录。若未进入候选组、没有被验证，或出现 `DNS_CHANGED_REDISCOVER`，先报告基准缺口，再安排最小范围的补测；不凭历史印象宣布新候选更好。
- 发现报告与验证阶段的 DNS/ASN 不一致时，以当前已验证的具体地址为证据，说明未覆盖地址。若实际 Target 使用域名，任何一个 IP 通过都不能替代该域名其他可能连接地址的验证。
- 只有单轮默认 3 次采样时，结论限定为“本轮候选优先级”，不写成长期稳定性排名。已满足当前阶段需要时不无故重复全量测试；仅对影响主备选择的不确定项定向补测。

### 11.2 逐项比较，避免用身份替代实测

| 维度 | 评估内容 | 结论边界 |
|---|---|---|
| TLS 基线 | 计划采样是否全部通过，TLS 1.3、X25519、H2 协商、可信证书和名称校验是否满足条件 | 明确失败或证据不足的配对不能列为已通过的主用候选；完整 HTTP/2 请求和实际 REALITY 仍未验收 |
| HTTP 表现 | HEAD 状态、跳转目标、错误响应及代理/CDN 响应头线索 | 跳转、405 或单个响应头需要解释，不自动等于不兼容；没有提示头也不证明没有 CDN |
| 成功率与异常 | 本轮通过次数、连接失败、超时、取消和数据源失败分别统计 | 网络超时不能直接归因为目标不支持协议，取消不能计为目标自身失败；3/3 不是长期可用率 |
| VPS 到目标耗时 | TCP＋TLS 中位数和最大值，是否存在明显超时或波动 | 不把几毫秒的单轮差异当成稳定优势，不等同于代理吞吐量或网页加载时间 |
| DNS 与 ASN | 当前 A 记录、未覆盖地址、ASN 变化及同 ASN 关系是否仍成立 | 同 ASN 只是网络归属线索，不单独证明伪装性、稳定性或更短路径 |
| 机构背景 | ROR 机构身份、官网来源、机构距离与目标运营情况 | 大学、研究机构身份是维护背景参考；机构位置不等于服务器位置，也不保证可用率 |
| 备用独立性 | 与主用是否属于不同机构、ASN、托管或 CDN 路径，是否可能共同故障 | 不同域名不代表独立后端；报告无法确认的托管关系标为未知，不编造独立性 |
| 证据持续性 | 不同时段的定向复测和用户实际 REALITY 使用反馈 | 用户反馈与工具证据分列；切换、实际客户端验收和长期观察均不由本报告自动完成 |

### 11.3 如何形成主用和备用建议

1. **先判断是否值得换主用。** 若 UCLA 本轮通过，且近期实际使用没有明显问题，而其他候选只有同 ASN、学校身份或微小延迟优势，应保留 UCLA，避免把证据不足的差异当成更优方案。若其他候选在可比测试中减少了失败/超时、解决了已确认的问题，或呈现足以影响使用的重复优势，再提出有边界的替换建议。
2. **备用兼顾可用性和独立性。** 先满足同样的可用性要求，再优先考虑与主用不同的机构或网络路径。仅换一个域名但仍指向同一后端，不能当作已证明的独立备用。没有合格备用时明确说明，不为了凑数量推荐。
3. **不伪造综合安全分数。** 分别展示协议、HTTP、耗时、网络归属和证据缺口，让推荐理由可以核对；不以未经验证的“同 ASN 更隐蔽”作为决定性依据。

结果分析应交付：按两组展示的配对对比表、UCLA 基准结论、推荐主用与备用及理由、暂不采用的候选与原因，以及必要的定向补测项。依据不足时允许结论为“保持现状”或“暂不能判断”。

本流程只产生候选评估建议。任何修改 3X-UI Target、Server Names、客户端 SNI 或执行配置切换，都不属于发送报告或评估结果的默认动作。

## 12. 2026-12-03 DMIT Los Angeles 实测记录与推荐

后续策略修订：机构类型不再获得默认优先权，合格候选以同 ASN 优先。第 12 节保留原始实测与当时建议；最新策略和跨 VPS 新命令见 [REALITY Target 选择策略](reality-target-strategy.md)。旧固定包不包含新命令，原包与 SHA256 保持不变。

**本轮结论：保留 `www.ipam.ucla.edu` 作为现有主用；将 `marklib.com` 列为第一备用候选，`www.alu.edu` 列为进一步备用储备。** 这是基于短时 TLS/HTTP 证据形成的建议，不代表已切换配置或新备用已经通过实际 REALITY 验收。其他候选暂未呈现足以支持替换 UCLA 主用的证据。

### 12.1 证据来源、运行环境与完整性

结果来自用户确认在 DMIT Los Angeles VPS 上执行后提供的三份 JSON，及随后粘贴的 UCLA `reality probe` 输出。分析时已重新读取三份文件、核对批次配对集合与采样统计；没有把 Windows 本机或其他 VPS 的历史测量计入本轮。

| 证据 | 时间（UTC+8，2026-12-03） | 用途 |
|---|---|---|
| `candidates-lax.json` | 创建于 14:50:30.822 | 有限发现、AS906 归属与机构来源 |
| `candidates-batch-001.json` | 同一发现输入，唯一批次 | 34 个计划配对，与完整发现列表一致 |
| `verification-001.json` | 14:53:57.709—14:54:26.308 | 34 个配对，每个 3 次 TLS 采样，满足条件后 HEAD |
| 对话中粘贴的 UCLA `reality probe` JSON | 15:15:03.302—15:15:03.318 | 单个 IPv4 的一次 TLS 基线补测；没有独立原始附件 |

运行报告环境为 Linux、CPython 3.13.5、OpenSSL 3.5.9（29 Sep 2026）；未提供本轮 `/etc/os-release`，不据此推定具体发行版。输入 VPS 的网络查询结果为 AS906。`CURRENT_OS_ROUTE` 表示使用当时系统路由；工具的 `EXECUTING_HOST_NOT_ATTESTED_AS_VPS` 不自动证明执行主机身份，DMIT Los Angeles 运行位置来自用户确认，也未独立证明无 WARP、透明代理或特殊路由。

三份文件的配对 ID 无重复、无漏项，34 个验证结果均为 `completed=true`，`pending_candidates=0`、`candidates_omitted=0`，验证报告 `issues=[]`。发现阶段为 `DISCOVERY_PARTIAL`，验证阶段为 `VERIFICATION_COMPLETE`；前者的来源限制不等于后者执行中断。

| 分组 | 域名数 | 配对数 | `CANDIDATE_PASS` | `REVIEW_REQUIRED` | `BASELINE_FAIL` |
|---|---:|---:|---:|---:|---:|
| 同 ASN | 4 | 4 | 3 | 1 | 0 |
| 附近机构 | 18 | 30 | 9 | 17 | 4 |
| 本轮合计（两组无重叠） | 22 | 34 | 12 | 18 | 4 |

30 个配对各通过 3 次 TLS 基线，共 90 次通过；4 个配对各失败 3 次，共 12 次失败。共尝试 132 次目标连接：102 次 TLS 采样和 30 次 HEAD。完整性通过只表示计划执行完毕，不表示全部候选可用。

本轮发现覆盖有限：448 个可选域名中选择 40 个、其余 408 个未查询；公共镜像目录提供 345 个域名线索。ROR 在查询矩形内的 education 记录读取 60/190、facility 读取 60/90，均存在分页截断；这些数不是半径内全部合格候选数。最终机构组全部来自 education，没有 facility 候选进入验证，因此不能声称已经全面比较当地研究设施。`piedmontuniversity.ac` 和 `www.northropuniv.org` 记录为 `DNS_NO_A_RECORDS`。机构距离不是网站服务器距离，本轮也不是洛杉矶或 AS906 网站的完整排名。

原始附件内容校验值如下，用于识别本次证据；它们与第 2 节源码包 SHA256 无关。原始文件在用户本地保留，本仓库不复制完整报告或 VPS 地址。

| 报告 | SHA256 |
|---|---|
| `candidates-lax.json` | `22193e353bed53d8737a131422111d1ed4419c22e78ca685e207afb22bd66c05` |
| `candidates-batch-001.json` | `9307c61e4a242b7ce245f77a5e85322c6c979b47cd8fd68106d75d374171b2ef` |
| `verification-001.json` | `175f2b48bbc757b526b9e80b171d41c2c7c78f95e8f487e6cf934e2b59609672` |

### 12.2 同 ASN 与附近机构的完整配对结果

下表耗时单位为 ms，数值为每个配对 3 次 TCP＋TLS 的中位数和最大值，保留三位小数。`通过`、`复核`、`失败` 分别对应上述三种结果状态。CF、代理分别表示 `CLOUDFLARE_HEADER_HINT`、`PROXY_HEADER_HINT`；只是响应头线索，不是完整网络拓扑证明。“无提示头”也不证明没有 CDN。所有跳转均未跟随。

**同 ASN（AS906）**

| SNI | 已测 IPv4 | TLS 通过 | 中位 / 最大耗时 | HEAD 与线索 | 结果 |
|---|---|---:|---:|---|---|
| `marklib.com` | `179.253.234.110` | 3/3 | 2.516 / 3.235 | 200；无提示头 | 通过 |
| `un-bug.com` | `64.186.234.150` | 3/3 | 3.150 / 3.683 | 200；CF、代理头 | 复核 |
| `aicloudcloud.com` | `64.186.228.13` | 3/3 | 3.444 / 3.939 | 200；无提示头 | 通过 |
| `isaacsourcing.com` | `154.26.183.21` | 3/3 | 4.151 / 4.175 | 200；无提示头 | 通过 |

`marklib.com` 在本轮同 ASN 候选中通过且中位耗时最低；`aicloudcloud.com`、`isaacsourcing.com` 也通过，可作后续同 ASN 储备。`un-bug.com` 虽然 TLS 3/3、HEAD 200 且耗时低，但同时存在 CF 与代理头线索，故暂不优先。AS906 关系不能单独证明“无代理”或“伪装更好”。

**附近机构（按具体配对列出）**

| SNI | 已测 IPv4 | ASN | TLS 通过 | 中位 / 最大耗时 | HEAD 与线索 | 结果 |
|---|---|---|---:|---:|---|---|
| `achieve.lausd.net` | `204.108.65.12` | AS30193 | 0/3 | — | 未测 | 失败 |
| `centerforcommunitycolleges.org` | `185.230.63.107` | AS58182 | 3/3 | 59.231 / 60.752 | 301 → `www.centerforcommunitycolleges.org`；无提示头 | 复核 |
| `centerforcommunitycolleges.org` | `185.230.63.171` | AS58182 | 3/3 | 63.892 / 67.163 | 301 → `www.centerforcommunitycolleges.org`；无提示头 | 复核 |
| `centerforcommunitycolleges.org` | `185.230.63.186` | AS58182 | 3/3 | 60.084 / 68.899 | 301 → `www.centerforcommunitycolleges.org`；无提示头 | 复核 |
| `pasadena.edu` | `32.184.119.172` | AS16509 | 3/3 | 61.696 / 63.310 | 200；无提示头 | 通过 |
| `pasadena.edu` | `35.167.148.111` | AS16509 | 3/3 | 62.210 / 65.116 | 200；无提示头 | 通过 |
| `uwla.edu` | `35.245.59.22` | AS396982 | 0/3 | — | 未测 | 失败 |
| `westcoastuniversity.edu` | `104.18.28.128` | AS13335 | 3/3 | 12.615 / 13.230 | 200；CF、代理头 | 复核 |
| `westcoastuniversity.edu` | `104.18.29.128` | AS13335 | 3/3 | 10.497 / 16.454 | 200；CF、代理头 | 复核 |
| `woodbury.edu` | `141.193.213.20` | AS209242 | 3/3 | 7.444 / 10.310 | 200；CF头 | 复核 |
| `woodbury.edu` | `141.193.213.21` | AS209242 | 3/3 | 7.027 / 7.778 | 200；CF头 | 复核 |
| `www.aju.edu` | `162.159.134.42` | AS13335 | 3/3 | 8.737 / 13.988 | 301 → `aju.edu`；CF头 | 复核 |
| `www.alu.edu` | `63.250.43.128` | AS22612 | 3/3 | 47.743 / 48.830 | 200；无提示头 | 通过 |
| `www.alu.edu` | `63.250.43.129` | AS22612 | 3/3 | 48.685 / 50.881 | 200；无提示头 | 通过 |
| `www.antioch.edu` | `141.193.213.20` | AS209242 | 3/3 | 8.929 / 10.379 | 200；CF头 | 复核 |
| `www.antioch.edu` | `141.193.213.21` | AS209242 | 3/3 | 9.781 / 22.786 | 200；CF头 | 复核 |
| `www.awuedu.org` | `104.21.22.116` | AS13335 | 3/3 | 9.037 / 9.679 | 301 → `ahci.org`；CF头 | 复核 |
| `www.awuedu.org` | `172.67.204.145` | AS13335 | 3/3 | 12.159 / 12.729 | 301 → `ahci.org`；CF头 | 复核 |
| `www.dula.edu` | `160.153.0.140` | AS209242 | 3/3 | 8.794 / 9.513 | 301 → `dula.edu`；CF头 | 复核 |
| `www.educationcoordinatingcouncil.org` | `213.109.149.17` | AS7393 | 3/3 | 105.545 / 105.742 | 301 → `educationcoordinatingcouncil.org`；无提示头 | 复核 |
| `www.elac.edu` | `150.171.109.148` | AS8075 | 0/3 | — | 未测 | 失败 |
| `www.glendale.edu` | `3.209.26.193` | AS14618 | 3/3 | 119.588 / 119.822 | 200；无提示头 | 通过 |
| `www.glendale.edu` | `34.236.193.193` | AS14618 | 3/3 | 120.386 / 122.640 | 200；无提示头 | 通过 |
| `www.glendale.edu` | `52.73.2.219` | AS14618 | 3/3 | 124.481 / 124.725 | 200；无提示头 | 通过 |
| `www.lasc.edu` | `150.171.109.148` | AS8075 | 0/3 | — | 未测 | 失败 |
| `www.msmu.edu` | `52.10.235.105` | AS16509 | 3/3 | 61.715 / 61.985 | 200；无提示头 | 通过 |
| `www.msmu.edu` | `54.185.178.53` | AS16509 | 3/3 | 63.760 / 64.175 | 200；无提示头 | 通过 |
| `www.pacificoaks.edu` | `104.18.147.58` | AS13335 | 3/3 | 8.938 / 10.489 | 200；CF头 | 复核 |
| `www.pacificoaks.edu` | `104.18.148.58` | AS13335 | 3/3 | 8.543 / 16.507 | 200；CF头 | 复核 |
| `www.prs.org` | `199.34.228.159` | AS27647 | 3/3 | 7.810 / 8.513 | 200；CF头 | 复核 |

- `www.alu.edu`（Abraham Lincoln University）的两个已测地址均通过，约 48 ms；是本轮无 HTTP 复核项的机构候选中耗时较低的一组。`pasadena.edu`（Pasadena City College）、`www.msmu.edu`（Mount Saint Mary's University）约 62 ms，`www.glendale.edu` 约 120 ms，没有显示比 UCLA 更值得优先采用的耗时优势。
- CF 或代理头、301 跳转需要人工解释，不能一律判为不兼容。当前已有通过且无这些复核项的候选，故先不把复核组作为优先备用。
- `www.antioch.edu` 与 `woodbury.edu` 共用本轮已测的 `141.193.213.20`、`141.193.213.21`，不能仅因域名不同就当作独立主备。`www.lasc.edu` 与 `www.elac.edu` 也共用已测地址。
- `www.lasc.edu`、`www.elac.edu`、`achieve.lausd.net`、`uwla.edu` 各 3 次均为 `TLS_HANDSHAKE_FAILED`，HTTP 未测，暂不采用。该错误不能单独确定是目标完全不支持 TLS 1.3，还是密码套件、密钥交换或路径问题；没有选用需求时不必继续扩大诊断。

### 12.3 UCLA 基准遗漏原因与补测结果

原始发现报告已解析 `www.ipam.ucla.edu` → `128.97.46.8`，但将其放入 `not_matched`，原因是 `NO_GROUP_MATCH`。固定包中 `--domain` 只提高发现优先级，不绕过“同 ASN / 已识别附近机构”的分组条件；因此它没有进入 34 个配对的批次。这是当前工具的发现覆盖限制，不是用户漏执行，也不是该域名 TLS 不兼容。没有为补齐基准而修改原始发现/验证报告或伪造分组。

用户随后在同一 DMIT Los Angeles VPS 执行了单目标 `reality probe`，返回如下证据：

| 字段 | UCLA 补测结果 |
|---|---|
| Schema / 完成状态 | `vps-kit.reality-probe/v1` / `PROBE_COMPLETE` |
| SNI / Target 域名 | `www.ipam.ucla.edu` |
| 实际连接 | `128.97.46.8:443` |
| TLS 基线 | `BASELINE_PASS` / `BASELINE_MATCH` |
| TLS / ALPN | `TLSv1.3` / `h2` |
| 密钥交换检查 | `X25519_ONLY_FULL_HANDSHAKE` |
| 证书 | `certificate_verified=true`，包括可信链与名称校验 |
| 证书到期时间 | `2027-04-06 23:59:59 GMT`；是本次证书快照，不代表固定不变 |
| TCP / TLS | `1.130 ms` / `5.407 ms` |
| TCP＋TLS | **`6.537 ms`** |
| 采样与完整性 | 1 个输入、1 个完成结果、1 次连接，待完成 0，无自动重试 |
| HTTP / REALITY | 均为 `NOT_TESTED` |
| 写入声明 | `script_writes=0` |

这次补测支持“UCLA 从该 VPS 当时可达，并通过本工具 TLS 基线”。它没有 HTTP 状态、跳转或响应头证据，没有证明完整 HTTP/2 请求成功、长期稳定、后量子握手兼容或实际 REALITY 业务成功。

补测比候选批次晚约 21 分钟，且只有 1 次采样；不能与其他候选的 3 次中位数作严格稳定性排名。`6.537 - 2.516 = 4.021 ms` 只是该单次 UCLA 值与 marklib 批次中位数的差，不能推断更换目标会改善代理吞吐或网页访问速度。

当时使用的补测命令如下，留作复现入口；已经收到有效结果，不需要仅为重复确认再次执行。它只做 TLS 探测，不执行 HEAD，也不会生成 `verification` 格式的三次采样报告。在独立运行目录的 `source` 下执行：

```bash
python3 -B bin/vps-kit reality probe --target 'www.ipam.ucla.edu:443' --sni 'www.ipam.ucla.edu' --timeout 5
```

该入口根据当时系统 DNS 探测地址，不是永久锁定 `128.97.46.8`；本次输出只覆盖一个 IPv4，不构成未来全部 A/AAAA 地址的通过证明。域名应写作 `www.ipam.ucla.edu`，不要在命令中加入反斜杠。用户聊天中的 `www\.ipam.ucla.edu` 按文本转义理解，不据此否定已成功的实测或要求重测。

### 12.4 更新后的主用、备用建议与理由

| 优先级 | 目标 | 已有支持证据 | 建议与限制 |
|---|---|---|---|
| 保留现有主用 | `www.ipam.ucla.edu` | 同 VPS 单次 TLS 基线通过，6.537 ms；UCLA IPAM 机构背景 | 目前没有充分收益证据支持替换；仍欠本轮 HTTP、多时段与实际业务验收，不能称长期最优 |
| 第一备用候选 | `marklib.com` | AS906；TLS 3/3；HEAD 200 无提示头；中位 2.516 ms、最大 3.235 ms | 优先进入定向复测与后续 REALITY 验收；不是已部署或已验收的备用 |
| 进一步备用储备 | `www.alu.edu` | AS22612；两个地址各 TLS 3/3、HEAD 200 无提示头；有大学背景 | 约 48 ms，高于 UCLA 本次值；可作为不同于 marklib 网络归属的储备，故障独立性仍未充分证明 |
| 其他同 ASN 储备 | `aicloudcloud.com`、`isaacsourcing.com` | TLS 3/3、HEAD 200，无提示头；中位分别 3.444 / 4.151 ms | 本轮没有比 marklib 更明确的优势；同 AS906 不代表互相独立 |

[UCLA IPAM 官网](https://www.ipam.ucla.edu/)提供研究机构背景，[ALU 官网](https://www.alu.edu/)提供大学身份信息；[marklib 官网](https://marklib.com/)介绍的是阅读、书签与检索服务，不是大学或研究机构。机构背景可作为运营持续性的参考，但上述官网不能证明从该 VPS 的可用率；marklib 的长期维护与稳定性也尚未由本次短测建立。

[REALITY 上游说明](https://github.com/XTLS/REALITY/blob/main/README.en.md)给出的 TLS 1.3、H2、跳转行为及网络距离等筛选线索，不能转换成“同 ASN 必然更安全”的保证。本工具的 `TLS1.3_X25519_H2_TRUSTED_SAN` 是候选基线，不等于满足所有版本的 REALITY/客户端要求；实际内核与客户端组合仍要另行验收。

**推荐强度为候选阶段、中等置信度。** UCLA 保留主用的理由是现有证据不足以支持替换，而非已经证明其长期最优；marklib 的低耗时是支持安排小范围备用试验的理由，还不足以抵消机构背景、长期运行证据与实际兼容性方面的缺口。初轮在 UCLA 未补测时提出的“marklib 可优先进入主用候选比较”仅为待比较顺序，以本节更新后的建议为准。

### 12.5 必要补测、结果交付与停止边界

已完成的 34 配对批次与 UCLA 单次 TLS 结果继续保留，不需要重新上传源码、重新发现全量候选或重跑全部批次。下一步按影响推荐的证据缺口推进：

| 顺序 | 补测对象 | 需要补齐的证据 | 当前状态 |
|---|---|---|---|
| 1 | UCLA 当前 DNS 对应地址 | 在该 VPS 固定目标 IP、保留正确 SNI/Host，检查 HEAD 状态、Location 与代理/CDN 头；初次不自动跟跳转；若 HEAD 405，再按需以有限 GET 区分方法限制 | 尚未执行；现有 `probe` 输出不能替代 HTTP 检查 |
| 2 | UCLA 与 marklib | 另选时段，每个当时有效地址各 3 次，保留失败；比较 TCP＋TLS 中位数、最大值及 DNS/ASN 变化，使用相同 VPS 与可比路由条件 | 尚未执行；先做一轮定向复测，异常或结论仍不清楚时再增加时段，不扩成全量测试 |
| 3 | ALU（准备实际保留第二备用时） | 复核当前两个已测地址及新增地址、TLS/HTTP 与短时波动 | 按需，非当前主用保留的前置条件 |
| 4 | 准备采用的备用 | 核对实际 Xray/客户端版本与握手能力，另行安排新的 REALITY 连接、真实业务访问、断开重连及必要的持续使用观察 | 未验收；先取得相应试验/切换授权，不能通过本手册自动修改现有入站 |

后续原始输出应注明域名、实际 IP、端口、SNI、测试时间、运行主机和路由条件，保留失败与 HTTP 跳转/提示头。三份批次报告仍按第 8 节交付；单目标补测按第 8.1 节作为独立附件或对话粘贴提交，不能混进批次报告冒充同一次执行。若尚未进行 HTTP 或实际 REALITY 检查，继续明确标为未测，不用预计结果补齐。

只有复测发现 UCLA 持续失败/超时、确认业务问题，或新候选显示可重复且具有实际意义的优势时，才重新讨论主用替换。若没有这些证据，保持现状是本轮结论。本文记录与评估没有修改现有 vps-kit、3X-UI、Xray、Target、Server Names、客户端 SNI 或订阅配置，也没有完成任何实际切换。
