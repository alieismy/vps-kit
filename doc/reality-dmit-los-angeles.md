# DMIT Los Angeles：REALITY 候选发现与验证操作手册

适用日期：2026-12-03。本手册固定使用提交 `3b3ef442613d88977e1b5cdcae5b19fc4e8bc673` 导出的源码包，包含 `reality discover` / `reality verify`；既有 a6 发行附件不包含这两个入口。本文是操作步骤，不是该 VPS 已运行成功的验收记录。参数和数据契约以 [CLI 参考](cli.md#reality-候选发现与验证基础版)为准。

## 1. 范围与前提

本流程从 Windows 上传已生成的固定源码包，在 DMIT Los Angeles VPS 的独立目录中发现并验证候选，最后下载报告。不再读取工作区源码进行打包，也不重新生成校验文件。

- 默认使用 root 和 Bash；Windows 使用 PowerShell，已有 `ssh.exe`、`scp.exe`，不需要在 Windows 打包或解压。
- VPS 已有 CPython 3.11+、OpenSSL 3、系统 CA 信任证书，以及 `tar`、`sha256sum`。先检查能力，失败时停止，不自动安装或替换依赖。
- 采用已有 SSH 认证方式。非默认 SSH 端口在第一步填写；若使用专用私钥，在各 `ssh.exe` / `scp.exe` 调用中使用现有的 `-i` 参数，不把私钥放进源码包。
- 源码包由指定提交的 `git archive` 生成，包含该提交的源码、测试和文档，不含 `.git` 或工作区未提交的 `traffic` 源码、测试、调度说明及混合文档改动。包中保留该提交已有的 `traffic` 基线代码，但本流程不执行它的操作命令。
- 不执行 `pip install`、`traffic` 动作、systemd 操作、面板 API 调用或 Target/SNI 切换。
- 不覆盖现役 `/usr/local/lib/vps-kit/current`，不改动 3X-UI、Xray、DNS、SSH、防火墙或订阅配置。
- 原始源码包和校验文件保持不变。新增文件仅为 Windows 临时目录中的本次参数/下载报告，以及 VPS 的 `/root/reality-candidate-runs/<本次唯一编号>/`。

发现阶段访问公开数据源，验证阶段向候选发送 TCP/TLS 和有限 HTTP HEAD 请求。它们会使用 VPS 的现有网络路径；透明代理、TUN 和系统路由仍可能影响结果。工具不验证执行主机确实拥有输入的 VPS IP，因此应确认 SSH 登录的是目标 DMIT Los Angeles 主机。

## 2. Windows：选择现成文件、校验、上传并登录 VPS

使用已经生成的两个文件，保持文件名不变并放在同一目录：

| 项目 | 固定值 |
|---|---|
| 源码提交 | `3b3ef442613d88977e1b5cdcae5b19fc4e8bc673` |
| 本机默认目录（相对仓库根目录） | `.tmp/local/reality-source-package/3b3ef44/` |
| 源码包 | `source.tar.gz`，484,474 字节 |
| 校验文件 | `source.tar.gz.sha256`，ASCII 编码、LF 换行 |
| 源码包 SHA256 | `cd7d54a02630a0d4abf1cb4b19323b367b3eaa5f037761bc95be7508c6f90b03` |

在 **vps-kit 仓库根目录**打开 PowerShell，输入包目录时直接回车即可使用默认目录；如果已将两个文件移到其他位置，可以在任意目录打开 PowerShell并输入包目录的完整路径。不要输入压缩包文件本身的路径。如 SSH 端口不是 22，先修改 `$SshPort`。

脚本先检查固定 SHA256 和原校验文件内容，任何不匹配都停止，不会用现有文件重新计算并覆盖校验清单。文件缺失时应找回这两个既有制品，不执行工作区打包命令。

**本手册在源码包生成后更新；源码包内同名手册保留提交时的旧版本。请以本文件的固定包上传步骤为准，不执行包内旧版手册的重新打包步骤。无需重建源码包。**

保留这个 PowerShell 窗口，最后下载报告时复用变量。脚本不改变 Git 状态，不提交或发布源码。

```powershell
$ErrorActionPreference = 'Stop'
$SshPort = 22
$SourceCommit = '3b3ef442613d88977e1b5cdcae5b19fc4e8bc673'
$ExpectedSha256 = 'cd7d54a02630a0d4abf1cb4b19323b367b3eaa5f037761bc95be7508c6f90b03'

$PackageDir = (Read-Host '请输入源码包所在目录；仓库根目录下直接回车使用默认路径').Trim()
if ([string]::IsNullOrWhiteSpace($PackageDir)) {
    $PackageDir = Join-Path (Get-Location).Path '.tmp/local/reality-source-package/3b3ef44'
}
$PackageDir = (Resolve-Path -LiteralPath $PackageDir -ErrorAction Stop).Path
$Archive = Join-Path $PackageDir 'source.tar.gz'
$Checksum = Join-Path $PackageDir 'source.tar.gz.sha256'
foreach ($PackageFile in @($Archive, $Checksum)) {
    if (-not (Test-Path -LiteralPath $PackageFile -PathType Leaf)) {
        throw "缺少现成文件：$PackageFile；请找回指定制品，不要从工作区重打包"
    }
}
$ArchiveHash = (Get-FileHash -LiteralPath $Archive -Algorithm SHA256).Hash.ToLowerInvariant()
if ($ArchiveHash -ne $ExpectedSha256) { throw '源码包 SHA256 与固定提交制品不符，停止上传' }
$ChecksumText = [System.Text.Encoding]::ASCII.GetString([System.IO.File]::ReadAllBytes($Checksum))
if ($ChecksumText -cne "$ExpectedSha256  source.tar.gz`n") {
    throw '校验文件内容或 LF 换行不符，请使用原始校验文件，停止上传'
}
Write-Host "固定源码包校验通过：$SourceCommit"

$VpsAddress = [System.Net.IPAddress]::Parse(
    (Read-Host '请输入 DMIT Los Angeles VPS 的公网 IPv4').Trim()
)
if ($VpsAddress.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetwork) {
    throw '本流程要求 IPv4 地址'
}
$VpsIPv4 = $VpsAddress.ToString()
$SshTarget = "root@$VpsIPv4"

Get-Command ssh.exe, scp.exe -ErrorAction Stop | Out-Null

$RunId = 'lax-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' +
    [guid]::NewGuid().ToString('N').Substring(0, 8)
$LocalStage = Join-Path ([System.IO.Path]::GetTempPath()) "reality-$RunId"
New-Item -ItemType Directory -Path $LocalStage | Out-Null

$InputFile = Join-Path $LocalStage 'vps-ip.txt'
$RemoteRun = "/root/reality-candidate-runs/$RunId"

$VpsIPv4 | Set-Content -LiteralPath $InputFile -Encoding ascii

# 保存非凭据参数，PowerShell 窗口关闭后仍可恢复下载入口
[pscustomobject]@{
    RunId = $RunId
    VpsIPv4 = $VpsIPv4
    SshPort = $SshPort
    RemoteRun = $RemoteRun
    LocalStage = $LocalStage
    PackageDir = $PackageDir
    SourceCommit = $SourceCommit
    ArchiveSha256 = $ArchiveHash
} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $LocalStage 'run-info.json') -Encoding utf8

Write-Host "本地文件目录（请记录，失败后也可恢复参数）：$LocalStage"
Write-Host "本次远端目录：$RemoteRun"
& ssh.exe -p $SshPort $SshTarget `
    "umask 077; mkdir -p /root/reality-candidate-runs && mkdir '$RemoteRun'"
if ($LASTEXITCODE -ne 0) { throw 'SSH 连接或远端目录创建失败' }

& scp.exe -P $SshPort $Archive $Checksum $InputFile "${SshTarget}:${RemoteRun}/"
if ($LASTEXITCODE -ne 0) { throw '上传失败；不要继续解压' }

Write-Host "本地文件目录：$LocalStage"
Write-Host '登录后，请复制执行下面这条 cd 命令：'
Write-Host "cd '$RemoteRun'"
Write-Host '请记录上述目录，再进入 VPS。'
& ssh.exe -p $SshPort $SshTarget
```

登录后，复制执行刚打印的 `cd '/root/reality-candidate-runs/…'`。不要切到现役 vps-kit 的安装目录。

上传的是现成的 `source.tar.gz`、原始 `source.tar.gz.sha256`，以及本次新建的 `vps-ip.txt`；不会上传本地未提交的源码或配置。上传失败时，原有配置不受影响；本次目录可能只包含部分文件。先排查 SSH/上传问题，保留该目录，不继续解压或运行。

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
- `--domain` 会优先查询 UCLA 域名，但仍须匹配同 ASN 或本轮识别的附近机构才能进入候选组。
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

推荐发送本次运行的完整 `reports` 文件夹压缩包，不只挑选成功结果。每轮运行分别打包，不把多个运行目录的同名文件混在一起。

| 文件 | 用途 | 提供要求 |
|---|---|---|
| `candidates-lax.json` | 核对 VPS ASN、两组候选、机构名称与距离、发现来源、覆盖范围与错误 | 必需 |
| 所有 `verification-001.json`、`verification-002.json` 等 | 比较这台 VPS 的 TLS/HTTP 实测、耗时、DNS/ASN 变化、失败和未完成项 | 必需；包括失败、取消或不完整的批次 |
| 所有 `candidates-batch-001.json`、`candidates-batch-002.json` 等 | 对照每批计划验证的配对，核查漏测或中断 | 建议全部提供，打包时保留 |

没有生成某份报告时，不创建空文件补齐；说明缺失原因，并提供已有文件。损坏或空的报告也保留，它们可能是中断证据。可以提供部分结果进行诊断，但不能把它们当作完整候选比较。

报告中可能包含 VPS 公网 IPv4。若不希望提供，可在下载后的副本中将 JSON 的 `vps_ipv4` 字段值统一替换为 `<VPS_IP>`，再打包；保留 ASN、候选域名/IP、机构信息、时间、错误和测量数据，不全局替换其他 IP。此副本仅供分析，不再用作工具输入。VPS 上的原始报告保持不变。

不需要发送源码包、`run-info.json`、SSH 私钥或密码、3X-UI 数据库、Xray 配置、订阅链接及客户端 UUID。不要把这些文件放进 `reports` 目录或结果压缩包。

### 8.2 下载本轮完整 reports 目录

先确认第 6 节已结束；发生断线或取消时，按第 9.2 节确认本次进程已停止，再下载。运行中不要打包或下载正在写入的报告，以免拿到不同时间的快照。

在 VPS 中记录本次目录并退出：

```bash
printf '本次工作目录：%s\n' "$WorkDir"
printf '报告目录：%s/reports\n' "$WorkDir"
exit
```

回到第一步保留的 PowerShell 窗口：

```powershell
$DownloadId = 'download-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' +
    [guid]::NewGuid().ToString('N').Substring(0, 8)
$DownloadDir = Join-Path $LocalStage $DownloadId
New-Item -ItemType Directory -Path $DownloadDir -ErrorAction Stop | Out-Null

& scp.exe -P $SshPort -r "${SshTarget}:${RemoteRun}/reports" $DownloadDir
if ($LASTEXITCODE -ne 0) {
    throw '报告下载失败；VPS 上的原报告仍保留'
}
Write-Host '报告已下载到：'
Write-Host (Join-Path $DownloadDir 'reports')
```

目录结构：

```text
reports/
  candidates-lax.json          完整发现结果
  candidates-batch-001.json    第一批验证输入
  verification-001.json        第一批验证结果
  ...                         更多批次按编号继续
```

### 8.3 在 Windows 打包下载的报告

继续在同一 PowerShell 窗口执行。若需要隐藏 VPS IP，先按第 8.1 节处理下载副本，再执行本段。使用 Windows 自带的 `Compress-Archive`，无需在 VPS 安装压缩工具，也不重新打包源码。

```powershell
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
是否隐藏了 VPS IP：否 / 是，仅修改分享副本的 vps_ipv4 字段
```

实际使用反馈会与工具检测证据分别记录，不将用户反馈写成工具已独立复现的结果。报告内没有 UCLA 配对时也先发送已有完整报告，不手动添加或改写一个“通过”的基准结果；补测按第 11 节的规则处理。

保留原报告、固定源码包、原始 SHA256 文件及 `run-info.json`，便于确认当时使用的提交和结果。本流程没有修改服务配置，无需恢复或重启现有服务；也不执行目录删除。

## 9. 断线、窗口关闭与再次运行

### 9.1 只恢复会话，不重复上传或解压

如果 PowerShell 窗口已关闭，使用第一步记录的本地临时目录，读取其中的 `run-info.json`。下面只需在提示处输入该 JSON 文件的实际完整路径：

```powershell
$RunInfoPath = Read-Host '请输入本次 run-info.json 的完整路径'
$RunInfo = Get-Content -LiteralPath $RunInfoPath -Raw | ConvertFrom-Json
$LocalStage = $RunInfo.LocalStage
$RemoteRun = $RunInfo.RemoteRun
$SshPort = [int]$RunInfo.SshPort
$SshTarget = 'root@' + $RunInfo.VpsIPv4
Write-Host "登录后执行：cd '$RemoteRun'"
& ssh.exe -p $SshPort $SshTarget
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
| 只需下载已有报告 | 确认进程已结束，恢复 PowerShell 变量后执行第 8.2 节下载代码，再按第 8.3 节打包；无需重复验证 |

每次下载都会新建独立目录；下载失败的部分副本保留，再次执行下载代码也不会混合旧文件。若使用专用 SSH 私钥，恢复连接与下载同样使用第 1 节所述的现有 `-i` 参数。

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
