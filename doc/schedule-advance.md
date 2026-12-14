# a8 受管升级、受控月账期提前与 VMISS 历史记录

适用于已受管安装 0.5.0a5、0.5.0a6 或 0.5.0a7 的 Linux VPS。下列命令绑定 0.5.0a8 Alpha 预发布包，需事先取得目标主机的操作授权。**仅升级程序时，到第 2 节末核验并按原调度状态决定是否恢复即可。** 已提前的任务不重复提前。第 3 节及之后的变更只适用于另有授权的月账期调整。

## 行为与授权边界

`advance-plan → prepare → apply` 复用 P2 维护事务。`advance-plan` 从控制日志的活动配置生成 revision+1，只改 `schedule.time` 和 `schedule.first_boundary_utc`。任务/主机/面板绑定、入口与完整 Client 集合、配额、策略、商家预算、时区、月日及短月规则保持原值。全部管理步骤零面板 POST，不改计数、不立即清零、不新建 Token，不重新安装任务。plan 不暂停；prepare 暂停并备份；apply 保持暂停；恢复必须单独 `resume`。

本功能仅允许在**原时区的同一本地账期日期**内提前重置时刻。新边界须早于旧授权边界，并距操作时刻**严格大于 900 秒**。普通 `plan` 与三阶段 `preflight` 继续拒绝提前。VMRack 接管任务始终沿用[固定 30 天周期和原锚点](vmrack-contract.md)。商家对新时刻的确认由操作者提供。

旧授权已到期、存在未决账本或未完成的维护、服务正在运行或排队、NTP 异常时均拒绝操作。目标还须避开已占用的周期和运行或导入历史中的边界，并满足人工跳期或处置留下的最早边界。

apply 继续沿用原 P2 安装可用性门槛：入口和非 hold Client 必须启用且用量低于各自有限额度（不限额 stop Client 例外）。仅 check 通过不保证该门槛也通过；如果已经耗尽或禁用，应停止并审计具体状态，不为使修改通过而清零、增加额度或擅自启用。

新 `plan/v2` 和 `schedule-advance` transition 保存授权证据、旧/新配置摘要、确认时间、操作身份、周期及旧/新边界；语义摘要绑定整个计划。prepare 锁内重算，apply 再核对，历史重放独立验证。旧记录不被覆盖，当前 period 不变，下一次自然边界成功后才递增；旧下午时刻不会产生第二次重置机会。

a8 沿用历史 VMISS a7 的 `schedule-advance/v1`。a5/a6 配置 v1/v2 和历史仍可读取，升级不把配置改成 v3。**升级必须使用原活动配置。** a5/a6 原程序拒绝新能力历史，文件回退不能恢复其自动化。其他 a7 构建须按实际能力和摘要判断兼容性。相同版本替换会被 `DEPLOY_RELEASE_ALREADY_ACTIVE` 或已有发行目录校验阻止，不能覆盖目录绕过。若接管历史已偏离 VMRack 原固定周期或锚点，先停止升级并按[接管契约](vmrack-contract.md)核查，禁止伪造历史或放宽校验。

## 1. 上传并核验独立候选

下载 [v0.5.0a8 发布页](https://github.com/alieismy/vps-kit/releases/tag/v0.5.0a8)的 `vps-kit-0.5.0a8.zip` 和对应校验文件。从发布页正文或独立可信交付记录取得 ZIP 的预期 SHA256 并核对。GitHub 自动生成的 `Source code` 归档不能代替程序包。上传文件名统一为 `candidate.zip`。不要把服务器上现算的摘要当成预期值。2026-11-07 的历史 ZIP 有独立摘要，见文末。旧工作目录和旧计划只服务原操作。

首次开始时，在 root 下创建一个**新**工作目录并上传 ZIP。每次重新登录后，重新定义下面的 `advance_work` 和 `advance`。首次创建及保存摘要只做一次，接续时复用原目录和记录。

```bash
advance_work=/root/vps-kit-a8-advance
advance() { python3 -I -B "$advance_work/guide.py" "$advance_work" "$@"; }
```

```bash
(
  set -eu
  mkdir -m 700 "$advance_work"
)
```

将 ZIP 作为 root 上传到 `"$advance_work/candidate.zip"`（root:root、0600 或 0644），再逐字输入从包外取得的 64 位 SHA256。

```bash
(
  set -eu
  umask 077
  set -o noclobber
  read -r -p '从可信包外交付记录输入 SHA256: ' expected
  [[ "$expected" =~ ^[a-f0-9]{64}$ ]]
  printf '%s\n' "$expected" > "$advance_work/package.sha256"
)
```

下面的入口保存在本机工作目录，由 Python 标准库核验 ZIP 和解包目录，再运行其中的程序。目录里出现额外文件、符号链接或任何缺失、差异都会停止。激活后的命令也会先比对指针及发行目录，再运行该发行目录的入口。已有工作目录必须是 root 持有的普通 0700 目录，保留作一笔变更的证据，勿与其他候选共用。

```bash
(
  set -eu
  umask 077
  set -o noclobber
  cat > "$advance_work/guide.py" <<'PY_GUIDE'
from datetime import datetime, time, timedelta, timezone
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
from zipfile import ZipFile
from zoneinfo import ZoneInfo

INSTALL = Path('/usr/local/lib/vps-kit')
VERSION = '0.5.0a8'


def require(condition, message):
    if not condition:
        raise SystemExit('STOP: ' + message)


def file_bytes(path):
    require(stat.S_ISREG(path.lstat().st_mode), '需要普通文件')
    return path.read_bytes()


def read_digest(path):
    value = file_bytes(path).decode('ascii').strip()
    require(re.fullmatch('[a-f0-9]{64}', value), '摘要格式错误')
    return value


def save_new(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(data)


def candidate_zip(work):
    raw = file_bytes(work / 'candidate.zip')
    require(sha256(raw).hexdigest() == read_digest(work / 'package.sha256'), 'ZIP 摘要不符')
    return ZipFile(BytesIO(raw))


def verify_tree(directory, archive, *, extract=False):
    names = archive.namelist()
    manifest = json.loads(archive.read('manifest.json'))
    require(manifest['version'] == VERSION and 'schedule-advance/v1' in manifest['contracts'],
            'ZIP 版本或能力不符')
    require(len(names) == len(set(names)) and set(names) == set(manifest['files']) | {'manifest.json'}
            and 'bin/vps-kit' in names, 'ZIP 成员不符')
    for name in names:
        path = PurePosixPath(name)
        require(not path.is_absolute() and '..' not in path.parts and '\\' not in name
                and name == path.as_posix(), 'ZIP 路径不符')
    if extract:
        directory.mkdir(mode=0o700)
        for name in names:
            path = directory / name
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            save_new(path, archive.read(name))
    require(directory.is_dir() and directory.resolve() == directory, '目录缺失或存在链接')
    paths = {
        path.relative_to(directory).as_posix(): path
        for path in directory.rglob('*')
        if path.is_symlink() or not path.is_dir()
    }
    require(paths.keys() == set(names), '解包文件集合不符')
    for name, path in paths.items():
        require(file_bytes(path) == archive.read(name), '解包文件与 ZIP 不符')
    return directory / 'bin/vps-kit'


def active_directory():
    require(os.readlink(INSTALL / 'current') == 'releases/' + VERSION, '活动版本不符')
    return INSTALL / 'releases' / VERSION


def approved_plan(work, kind, expected):
    path = work / (kind + '-plan.json')
    require(json.loads(file_bytes(path)).get('sha256') == expected, '计划已替换或确认摘要不符')
    return path


def save_evidence(work, target_time):
    audit = json.loads(file_bytes(work / 'before-advance-audit.json'))
    cfg = json.loads(file_bytes(work / 'before-advance-config.json'))
    require(audit['result'] == 'CONTROL_CONTRACT_VALID' and audit['maintenance'] == 'complete'
            and not audit['unresolved_periods'] and audit['eligibility'] == 'FUTURE'
            and audit['schedule_kind'] == 'monthly-calendar'
            and (audit['task_id'], audit['revision']) == (cfg['task_id'], cfg['revision']),
            '活动配置或账期状态不符')
    require(re.fullmatch(r'\d{2}:\d{2}:\d{2}', target_time), '时间格式应为 HH:MM:SS')
    before = datetime.fromisoformat(audit['authorized_boundary_utc'])
    zone = ZoneInfo(cfg['schedule']['timezone'])
    local = datetime.combine(before.astimezone(zone).date(), time.fromisoformat(target_time))
    choices = {local.replace(tzinfo=zone, fold=fold).astimezone(timezone.utc) for fold in (0, 1)}
    choices = {value for value in choices if value.astimezone(zone).replace(tzinfo=None) == local}
    require(len(choices) == 1, '目标本地时间不存在或有歧义')
    target = choices.pop()
    require(datetime.now(timezone.utc) + timedelta(seconds=900) < target < before,
            '目标须在同一本地日期提前且距当前超过 900 秒')
    evidence = {'schema': 'vps-kit.traffic.advance-evidence/v1', 'task_id': cfg['task_id'],
                'expected_revision': cfg['revision'], 'old_boundary_utc': audit['authorized_boundary_utc'],
                'new_boundary_utc': target.isoformat().replace('+00:00', 'Z'),
                'provider_schedule_confirmed': True, 'reason': '操作者已核对服务商新账期时间'}
    save_new(work / 'advance-evidence.json', (json.dumps(evidence, ensure_ascii=False) + '\n').encode())
    print(evidence['new_boundary_utc'])


def run(work, action, *args):
    if action == 'approve':
        kind, expected = args
        require(kind in ('upgrade', 'advance') and re.fullmatch('[a-f0-9]{64}', expected), '确认参数不符')
        approved_plan(work, kind, expected)
        save_new(work / (kind + '.approved.sha256'), (expected + '\n').encode())
        return 0
    if action == 'evidence':
        save_evidence(work, *args)
        return 0
    if action in ('deployment-apply', 'prepare', 'apply', 'cancel'):
        kind = 'upgrade' if action == 'deployment-apply' else 'advance'
        expected = read_digest(work / (kind + '.approved.sha256'))
        plan = approved_plan(work, kind, expected)
        args = ['traffic', action, '--local', '--plan', str(plan), '--expect-sha256', expected]
        if kind == 'upgrade':
            args += ['--package', str(work / 'candidate.zip')]
    active = action in ('active', 'prepare', 'apply', 'cancel')
    with candidate_zip(work) as archive:
        entry = verify_tree(active_directory() if active else work / 'kit', archive,
                            extract=action == 'extract')
    if action in ('extract', 'verify'):
        print('CANDIDATE_ENTRY_READY', VERSION)
        return 0
    require(action in ('kit', 'active', 'deployment-apply', 'prepare', 'apply', 'cancel'), '未知操作')
    return subprocess.run([sys.executable, '-I', '-B', str(entry), *args]).returncode


if __name__ == '__main__':
    work, action, *arguments = sys.argv[1:]
    path = Path(work)
    require(path.is_dir() and path.resolve() == path, '工作目录缺失或存在链接')
    if os.name == 'posix':
        info = path.stat()
        require(info.st_uid == 0 and stat.S_IMODE(info.st_mode) == 0o700, '工作目录须由 root 持有且为 0700')
    raise SystemExit(run(path, action, *arguments))
PY_GUIDE
)
```

先确认目标目录和 ZIP 的来源。首次用 `advance extract`，已有 `kit` 或重新登录用 `advance verify`。两者输出 `CANDIDATE_ENTRY_READY 0.5.0a8` 才继续。已有目录校验失败时保留现场。切勿为了通过校验补写或移走其中的文件。后续命令会再次核对实际使用的发行目录。

按下列步骤先取任务 ID，再从版本链接判断走升级或接续路径。下面的 `task_id` 在同一终端后续步骤会复用，重连后重新取值。一个工作目录只服务一台主机的一次操作。

```bash
set -- /etc/systemd/system/vps-kit-traffic-*.timer
if [ "$#" -eq 1 ] && [ -f "$1" ]; then
  task_id=${1##*/}
  task_id=${task_id#vps-kit-traffic-}
  task_id=${task_id%.timer}
else
  unset task_id
  printf '%s\n' 'STOP: 必须恰有一个本机受管 timer。' >&2
fi
```

```bash
(
  set -eu
  installed=$(readlink /usr/local/lib/vps-kit/current)
  case "$installed" in
    releases/0.5.0a5|releases/0.5.0a6|releases/0.5.0a7)
      /usr/local/bin/vps-kit traffic deployment-audit --local
      /usr/local/bin/vps-kit traffic audit --local --task "$task_id"
      /usr/local/bin/vps-kit traffic check --local --task "$task_id"
      ;;
    releases/0.5.0a8)
      advance active traffic deployment-audit --local
      advance active traffic audit --local --task "$task_id"
      ;;
    *)
      printf '%s\n' 'STOP: 现役版本不在指南适用范围。' >&2
      exit 1
      ;;
  esac
)
```

现役应为 a5、a6 或 a7，部署和维护均为 `complete`，`CONTROL_CONTRACT_VALID` 和 `READONLY_CHECK_PASS` 均通过，`unresolved_periods=[]`，`eligibility=FUTURE`。记录原版本、任务、修订、下一授权周期和边界、最近完成记录及 timer 状态。`deployment-audit` 检查活动发行目录并返回 `version`，原 ZIP 摘要须从原交付记录独立核对。缺失时标为未知，不按版本号推断某一历史构建。已为 a8 则先走接续审计，禁止重复升级。

## 2. 导出活动配置并生成升级计划

仅当操作者确实核对了管理权限、本机计量和没有其他清零任务时，才创建下面的确认文件。若指定候选已激活且审计通过，需要在新工作目录生成新计划时，可完成本段确认后直接转第 3 节。

```bash
(
  set -eu
  umask 077
  set -o noclobber
  printf '%s\n' '{"admin_scope":true,"local_accounting":true,"other_reset_jobs_absent":true}' \
    > "$advance_work/attestations.json"
)
```

仍为 a5/a6/a7 时，用独立候选只读导出现役配置，保存为新的受保护文件。不要修改导出内容。

```bash
advance kit traffic export-config --local --task "$task_id" --save "$advance_work/current-config.json"
```

```bash
(
  set -eu
  package_sha=$(cat "$advance_work/package.sha256")
  advance kit traffic deployment-plan --local --kind upgrade \
    --config "$advance_work/current-config.json" --package "$advance_work/candidate.zip" \
    --package-sha256 "$package_sha" --activation paused \
    --attestations "$advance_work/attestations.json" --save "$advance_work/upgrade-plan.json"
)
```

检查 `DEPLOYMENT_PLAN_SAVED`、目标版本、`activation=paused`，确认任务和升级前边界不变。把**刚审过的输出**中的语义 `sha256` 独立保存。以下命令中的占位符须替换成该值。不要从准备应用的计划文件即时取摘要。摘要记录已存在时先比对原记录和现有计划，不覆盖原记录。

```bash
advance approve upgrade '<已核对的升级计划语义 SHA256>'
```

```bash
advance deployment-apply
```

升级不传 `--credential-file`。成功后分别核对已激活的是指定 ZIP、部署为 `complete`、timer 暂停，旧授权边界和修订仍不变。

```bash
(
  set -eu
  advance active traffic deployment-audit --local
  advance active traffic audit --local --task "$task_id"
  advance active traffic check --local --task "$task_id"
  advance active traffic verify --local --task "$task_id"
)
```

**只升级程序时在此分流。** 核对 `VERIFY_PASS`、`timer_state=paused`、任务和修订、下一授权周期和边界、完成记录均符合预期。原来暂停的任务保持暂停。原来运行且已获恢复授权的任务，单独执行第 4 节的 `advance active traffic resume --local --task "$task_id"` 和第 4.1 节只读复核，预期边界仍为升级前的授权值。跳过提前计划、prepare 和 apply。任一核验失败时先审计，不自动恢复或重试。

## 3. 保存本机提前证据并生成计划

先向服务商核实同一本地账期日期的新时刻与生效期。只有此次活动配置的下一授权边界适用，才继续。下面保存此次操作的审计和活动配置，供证据生成。已有文件时先核对，勿覆盖。

```bash
(
  set -eu
  umask 077
  set -o noclobber
  audit_json=$(advance active traffic audit --local --task "$task_id")
  printf '%s\n' "$audit_json" > "$advance_work/before-advance-audit.json"
)
```

```bash
advance active traffic export-config --local --task "$task_id" --save "$advance_work/before-advance-config.json"
```

把 `00:00:00` 换成**操作者确认的服务商新时刻**（活动配置时区，`HH:MM:SS`）。命令以当前授权边界在该时区的本地日期生成 UTC 目标。输出的 UTC 值须与服务商生效期相符，并且时区必须与活动配置一致。不要使用过往个案的日期。

```bash
advance evidence '00:00:00'
```

```bash
advance active traffic advance-plan --local --task "$task_id" \
  --evidence "$advance_work/advance-evidence.json" --attestations "$advance_work/attestations.json" \
  --save "$advance_work/advance-plan.json"
```

核对 `ADVANCE_PLAN_SAVED`、`activation=paused`、旧边界和周期号、新的 `effective_boundary_utc` 与日历表达式。记录任务、周期和此次新边界，再把刚审过的计划输出中的语义 `sha256` 单独保存。

```bash
advance approve advance '<已核对的提前计划语义 SHA256>'
```

## 4. 暂停准备、应用并核验

逐条执行。prepare 应为 `PREPARED`、`next_action=APPLY_WITHOUT_PANEL_CHANGES`，apply 应为 `INSTALLED_PAUSED`、`post_requests=0`。保持面板状态，勿为通过检查而清零或改额。prepare、apply 和 cancel 都使用同一份已保存的确认摘要。

```bash
advance prepare
```

```bash
advance apply
```

```bash
(
  set -eu
  advance active traffic audit --local --task "$task_id"
  advance active traffic check --local --task "$task_id"
  advance active traffic verify --local --task "$task_id"
)
```

核对任务身份不变、修订加 1、`next_period_id` 不变、维护 `complete`、无未决账期、timer 暂停。授权边界与已核对的新边界一致，`last_schedule_advance` 保留旧、新边界。预期 `READONLY_CHECK_PASS` 和 `VERIFY_PASS`。通过后方可单独恢复。

```bash
advance active traffic resume --local --task "$task_id"
```

### 4.1 恢复后的只读复核

```bash
advance active traffic verify --local --task "$task_id"
```

预期 `VERIFY_PASS`、`timer_state=waiting`、`recovery_action=NONE`，下一授权、业务边界和唤醒均与此次新边界一致。当前修订及任务需与 apply 后相同。已有完成历史的任务保留原完成记录和状态，空历史则仍为 `NOT_OBSERVED`。发生任务 ID 不匹配时，重新从本机唯一 timer 取任务 ID，不执行第二次 apply 或 resume。

## 5. 首次自然执行后只读验收

在此次新边界后、下一边界前，且本次自然执行已结束时，复用第 4 节的 audit、check、verify 命令。用此次操作记录的周期和边界核对 `last_completed_period`、`last_completed_boundary_utc`。相应 `periods` 记录应有 `completed_at`，已要求步骤为 `confirmed`，按策略跳过的可为 `not_required`。核对 verify 输出中的 `result=VERIFY_PASS`、`execution_evidence=RECORDED_COMPLETE` 和 `timer_state=waiting`，以及按新时刻计算的下一授权、业务边界与唤醒。

需要查服务日志时，把下列两个值换成本次新边界前后窄窗口的 UTC 时间，例如边界前 5 分钟至执行结束后。

```bash
journalctl --unit="vps-kit-traffic-${task_id:?请先读取本机任务 ID}.service" \
  --since='<起始时间 UTC>' --until='<结束时间 UTC>' --utc --no-pager --output=short-iso
```

日志应记有此次 `COMPLETED`、正确周期与边界且正常结束。自然执行本身可以产生面板 POST，前述三条只读命令才要求零写入。若日志缺失记录证据缺口。账本完成不等于服务商实际计费周期已对齐，商家账期如需验收应另查服务商后台。发生执行中、读竞争或其他异常时先等待或保留审计证据，勿手动补跑、启动服务、清零或删除历史。

## 重新登录或中断后的接续

重设 `advance_work`、`advance`，重取本机任务 ID，执行 `advance verify`。根据现役版本及事务阶段，只接续尚未完成的步骤。仅文件存在不能证明已执行。重连后复用独立的 `upgrade.approved.sha256` 或 `advance.approved.sha256`。如保存的摘要与计划不符，停止并保留文件，勿用替换后的计划重新生成确认。新业务计划应另行审查和确认。

| 观察到的状态 | 接续 |
|---|---|
| 现役 a5/a6/a7、部署及维护均 complete | 不重复创建现有候选。确认原活动配置及已核对的升级计划后，续接第 2 节 |
| 已激活指定 a8，部署和维护均 complete，仍为旧授权边界 | 仅升级时按第 2 节末核验。另有提前授权才进入第 3 节，核对现有证据与计划，仅补未完成步骤 |
| 维护为 prepared | 使用已确认的提前计划 `advance apply`，或 `advance cancel` |
| 新边界正确、维护 complete、timer 暂停 | 从第 4 节只读验证开始，确认后单独 resume |
| 新边界正确、timer waiting | 只读复核，若边界已过则按第 5 节验收 |
| 已激活其他构建、部署未完成、维护 installing/failed、未决账本、材料与审计不一致 | 停止并保留现场，先诊断，勿覆盖版本目录或盲目重试 |

## 停止与恢复

- 计划尚未 prepare，原任务保持原状。计划过期或现场变化时，保留原工作目录和证据。另建工作目录，重新绑定已核验候选、审计现场并独立确认新计划。
- 已 prepared 且尚未安装时，`advance cancel` 保留配置与流量历史，timer 持续暂停。apply 的只读预检失败后先审计，只有仍为 prepared 才按原因处理或取消。
- 回退需要单独授权并满足最近操作、配置、文件和历史守卫。成功应返回 `FILES_RESTORED_AUTOMATION_PAUSED`、`history_preserved=true`。用独立候选执行 `advance kit traffic deployment-audit --local` 核对恢复结果，并单独确认 timer 仍暂停。回退后不能再用绑定 a8 的 `advance active` 启动旧版本。
  - 若原包能读取全部现有历史，例如本页带 `schedule-advance/v1` 的历史 a7，预期 `incompatible_format_file_exit=false`，审计的 `version` 恢复为原值。用恢复后的受管入口复核原任务、修订、下一授权边界和历史。自动调度不会自行恢复。
  - 若原包无法读取新格式历史，例如 a5、a6 或仅支持到 `fixed-days/v1` 的早期 a7，且没有新程序执行账本，可能只允许文件退出。此时 `incompatible_format_file_exit=true`、审计的 `version=null`。旧程序不得恢复调度。有不兼容的新程序执行账本时回退会被拒绝。
- 提前配置提交后，原升级操作的回退在改动文件前报 `ROLLBACK_CONFIG_CHANGED`。保留日志与新修订。若需恢复较晚时刻，重新评审下一普通修订。
- 导出、证据、计划、审计及部署备份保留在 root 受保护目录。对外提供核验结果时隐藏主机或任务标识及配置原文。

## 2026-11-07 VMISS Basic / Core 历史记录

历史交付为 125 个载荷文件的 a7 ZIP，固定 SHA256 为 `43289a5fa0cabf3bf2812f4f6df7bf82430edc925a78e7329456e1897be6b318`。ZIP 原字节及包内旧版指南保留。包外 r2 补充了 Core a5 起点及只读验收。若要复核历史安装，使用原 a7 对应的指南、专用工作目录和上述历史摘要绑定原 ZIP，仅执行只读检查。本页第 1 节的入口严格绑定 a8，不能用于启动历史 a7。

### 两台的目标

| 项目 | Basic | Core |
|---|---|---|
| 本次已报告的升级前版本 | 0.5.0a6 | 0.5.0a5 |
| 原方案时刻，仅供核对，不能代替现场审计 | 每月 22 日 15:44:25 Toronto | 每月 22 日 17:41:14 Toronto |
| 新时刻 | 每月 22 日 00:00:00 Toronto | 每月 22 日 00:00:00 Toronto |
| 首次新边界 | `2026-11-22T05:00:00Z` | `2026-11-22T05:00:00Z` |
| 北京／新加坡时间 | 2026-11-22 13:00:00 | 2026-11-22 13:00:00 |

保持 `America/Toronto`：2026-12-22 零点仍为 UTC 05:00，2027-03-22 零点为 UTC 04:00。不能改成全年固定 UTC 05:00。两台**独立逐步执行**，不复制对方任务 UUID、导出的配置、Token、计划或证据文件。额度仍取各自活动配置，本文不重设额度。

### 当时现场完成状态（依据操作者回传，2026-11-07）

| 项目 | Basic | Core |
|---|---|---|
| 升级路径 | a6 → a7 | a5 → a7 |
| 升级与时间变更 | 已完成，已有审计和最终复核输出 | 已完成，已有恢复结果及正确任务 ID 下的最终复核输出 |
| 恢复调度 | `RESUME_COMPLETE`、`timer=waiting`、`post_requests=0` | 已回传相同恢复结果 |
| 恢复后的最终复核 | `VERIFY_PASS`、`timer_state=waiting`，授权及唤醒均为 `2026-11-22T05:00:00Z` | `VERIFY_PASS`、`timer_state=waiting`，授权及唤醒均为 `2026-11-22T05:00:00Z` |
| 首次自然重置验收 | 尚未进行，等待 2026-11-22 边界 | 尚未进行，等待 2026-11-22 边界 |

Core 曾回传 `TASK_CONFIRMATION_MISMATCH`，该次检查未完成。随后操作者使用历史 r2 中自动读取本机任务 ID 的命令，回传完整 `VERIFY_PASS`。任务身份与此前 Core 审计一致，六项检查全部 `PASS`，`deployment_stage=complete`、`revision=2`、`authorization_state=BEFORE_FIRST`、`recovery_action=NONE`。授权、业务边界和唤醒时间均为 `2026-11-22T05:00:00Z`，Toronto 展示为 `2026-11-22T00:00:00-05:00`，三项只读副作用均为 0。

两台的升级、时间变更、恢复调度和恢复后的最终只读复核均已完成，无需重复升级、apply 或 resume。在 2026-11-07 复核时，两台仍为首次自然边界之前：`execution_evidence=NOT_OBSERVED`、`last_completed_boundary_utc=null`、`current_cycle_alignment=UNVERIFIED`，不能据此宣称实际自然重置或商家账期对齐已经验收。首次自然执行和商家对齐需要后续独立证据。

历史基线两台均无已完成账期。若按当时首期验收窗口复核，预期第 1 期完成于 `2026-11-22T05:00:00Z`，下一周期为 2，下一授权及唤醒为 `2026-12-22T05:00:00Z`。操作日志及商家账期仍须以实际证据核实。
