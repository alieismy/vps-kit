"""三阶段本机入口：交互只采集输入，安装和维护交给P2/P3。"""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
from types import SimpleNamespace
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .calendar import anchor_from_local, next_boundary, preview, rule, stamp
from .config import panel_url
from .contracts import ContractError, canonical, integer, json_load, read_file, require, utc
from .control import Control
from .deploy_commands import package_bytes
from .deploy_native import context
from .execution import observe
from .host import command, live_guard, read_status
from .journal import DurableFiles
from .maintenance import Maintenance, admissible
from .native import (TOKEN, bootstrap, candidate_path, committed_or_detected_source, linux_root,
                     native_journal, protected_bytes, save_plan)
from .package import config_supported, program_digest, verify
from .panel_http import LocalPanelReader, token_file
from .setup_discovery import CandidateDiscovery
from .setup_inputs import (REQUEST_SCHEMA, budget, candidate_config, connection, parse_request,
                           quota_units, same_business)

ACTIONS = ('preflight', 'verify')


def add_arguments(actions):
    p = actions.add_parser('preflight', help='只读发现并生成可应用计划')
    p.add_argument('--local', action='store_true', required=True)
    p.add_argument('--out', required=True)
    for name in ('request', 'package', 'package-sha256', 'token-file', 'credential-out'):
        p.add_argument('--' + name)
    p.add_argument('--display-timezone', default='UTC')
    p = actions.add_parser('verify', help='只读聚合部署、面板和账期授权状态')
    p.add_argument('--local', action='store_true', required=True)
    p.add_argument('--task')
    p.add_argument('--display-timezone', default='UTC')


def planner_identity():
    """绑定当前实际运行的源码；新主机尚无正式ENTRY，使用包的同一程序摘要算法。"""
    root = Path(__file__).resolve().parents[1]
    files = {'src/vps_kit/' + path.relative_to(root).as_posix(): protected_bytes(path)
             for path in sorted(root.rglob('*.py'))}
    require(bool(files), 'PROGRAM_FILES_MISSING')
    return program_digest(files)


def display_zone(value):
    require(type(value) is str and (value == 'UTC' or ('/' in value and not value.startswith('/')
            and '..' not in value and re.fullmatch(r'[A-Za-z0-9_+/-]+', value))), 'CONFIG_TIMEZONE')
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError):
        raise ContractError('TIMEZONE_DATA_OR_NAME') from None
    return value


def prompt(label, default=None):
    require(sys.stdin.isatty(), 'PREFLIGHT_REQUIRES_TTY_OR_REQUEST')
    print(label + (f' [{default}]' if default is not None else '') + ': ', end='', file=sys.stderr, flush=True)
    value = sys.stdin.readline(2049)
    require(value != '' and len(value) <= 2048, 'PREFLIGHT_INPUT_INVALID')
    value = value.strip()
    return value if value else str(default) if default is not None else ''


def yes(label, default=False):
    answer = prompt(label + ' (yes/no)', 'yes' if default else 'no').lower()
    require(answer in ('yes', 'no', 'y', 'n', '是', '否'), 'PREFLIGHT_INPUT_INVALID')
    return answer in ('yes', 'y', '是')


def number(label, default=None):
    answer = prompt(label, default)
    require(re.fullmatch(r'\d{1,19}', answer) is not None, 'PREFLIGHT_INPUT_INVALID')
    return int(answer)


def interactive_connection(version, old=None):
    if old:
        return deepcopy(old.data['panel'])
    panel = {'version': version, 'url': prompt('面板URL（含base path）'),
             'connect_address': prompt('回环连接地址，请确认', '127.0.0.1'), 'allow_loopback_http': False}
    if panel['url'].startswith('http:'):
        panel['allow_loopback_http'] = yes('明确允许本机回环HTTP')
    panel_url(panel)
    return panel


def interactive_schedule(old, now):
    previous = old.data['schedule'] if old else None
    kind = prompt('时间模式 monthly-calendar/fixed-interval', previous.get('kind', 'monthly-calendar') if previous else 'monthly-calendar')
    zone = display_zone(prompt('厂商时区（IANA名称）', previous['timezone'] if previous else 'UTC'))
    if kind == 'monthly-calendar':
        prior = previous if previous and previous.get('kind', 'monthly-calendar') == kind else None
        day_text = prompt('每月日期 1—31 或 last；每月1号输入1', prior['day'] if prior else 1)
        require(day_text == 'last' or re.fullmatch(r'\d{1,2}', day_text), 'CONFIG_DAY')
        day = 'last' if day_text == 'last' else int(day_text)
        require(day == 'last' or 1 <= day <= 31, 'CONFIG_DAY')
        policy = 'not-applicable' if day == 'last' or day <= 28 else prompt('短月策略 skip/clamp-last-day', prior['short_month'] if prior else 'skip')
        require(policy in ('not-applicable', 'skip', 'clamp-last-day'), 'CONFIG_SHORT_MONTH')
        clock = prompt('重置时刻 HH:MM:SS', prior['time'] if prior else '00:00:00')
        require(re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d', clock), 'CONFIG_TIME')
        result = {'kind': kind, 'timezone': zone, 'day': day, 'short_month': policy, 'time': clock}
        engine = deepcopy(result)
    else:
        require(kind == 'fixed-interval', 'CONFIG_SCHEDULE_KIND')
        prior = previous if previous and previous.get('kind') == kind else None
        days = number('固定间隔天数', prior['interval_seconds'] // 86400 if prior else 30)
        from .contracts import MAX_INT, integer
        integer(days, 'CONFIG_INTERVAL', 1, MAX_INT // 86400)
        default_anchor = utc(prior['anchor_utc'], 'CONFIG_ANCHOR').astimezone(ZoneInfo(zone)).strftime('%Y-%m-%dT%H:%M:%S') if prior else None
        local = prompt('厂商一次真实重置边界的当地日期时间 YYYY-MM-DDTHH:MM:SS', default_anchor)
        result = {'kind': kind, 'timezone': zone, 'interval_days': days, 'anchor_local': local}
        engine = {'kind': kind, 'timezone': zone, 'interval_seconds': days * 86400,
                  'anchor_utc': anchor_from_local(local, zone)}
    first = (previous['first_boundary_utc'] if previous and rule(previous) == rule(engine)
             else stamp(next_boundary(engine, now)))
    result['first_boundary_utc'] = prompt('首次允许边界（UTC整秒Z；不自动跳过维护禁区）', first)
    return result


def interactive_request(panel, inventory, old, now, activation_default='paused'):
    prior = old.data if old else None
    p = prior['provider'] if prior else None
    provider = {'amount': prompt('厂商流量额度', p['amount'] if p else None),
                'unit': prompt('单位 GB=10^9 bytes，GiB=2^30 bytes', p['unit'] if p else 'GB'),
                'reserve_percent': number('预留百分比（0—90）', p['reserve_percent'] if p else 0)}
    provider['unit_confirmed'] = yes('确认该单位与厂商套餐一致')
    cap = budget(provider, p['other_reserved_bytes'] if p else 0)
    actual = inventory['inbound']['quota_bytes']
    print(f'建议上限 {cap} bytes，单位换算 {canonical(quota_units(cap))}；面板当前上限 {actual} bytes；本工具不会自动改额。', file=sys.stderr)
    require(0 < actual <= cap, 'PANEL_ALIGNMENT_REQUIRED')
    selection = 'calculated'
    if actual < cap:
        require(yes('明确保留面板当前更低上限'), 'PREFLIGHT_QUOTA_SELECTION')
        selection = 'keep-current-lower'
    print('quota-recovery只表示明确授权按条件恢复，不能证明对象因额度耗尽而停用；长期人工停用须先暂停任务或将客户端设为hold。', file=sys.stderr)
    inbound_policy = prompt('入站策略 stop/quota-recovery（后者明确授权满足条件时恢复）', prior['inbound']['policy'] if prior else 'stop')
    old_policies = {c['record_id']: c['policy'] for c in prior['clients']} if prior else {}
    policies = [{'record_id': c['record_id'], 'policy': prompt(f'客户端 {index} 策略 stop/quota-recovery/hold', old_policies.get(c['record_id'], 'stop'))}
                for index, c in enumerate(inventory['clients'], 1)]
    schedule = interactive_schedule(old, now)
    require(yes('确认上述规则和首次边界符合厂商账期'), 'PREFLIGHT_CONFIRMATION_REQUIRED')
    activation = prompt('应用后调度 paused/enabled（已暂停任务须保持paused）', activation_default)
    attestations = {key: yes(label) for key, label in (
        ('admin_scope', '确认Token具备该版本所需管理权限'),
        ('local_accounting', '确认本机单入站计量覆盖目标代理流量，安装来源已核对'),
        ('other_reset_jobs_absent', '确认不存在未纳入检查的其他重置任务'))}
    return {'schema': REQUEST_SCHEMA, 'panel_url': panel['url'], 'connect_address': panel['connect_address'],
            'allow_loopback_http': panel['allow_loopback_http'], 'inbound_id': inventory['inbound']['id'],
            'provider': provider, 'quota_selection': selection, 'schedule': schedule,
            'inbound_policy': inbound_policy, 'client_policies': policies, 'activation': activation,
            'attestations': attestations, 'boundary_confirmed': True}


def output_path(value):
    path = candidate_path(value)
    DurableFiles().directory(path.parent)
    require(not path.exists() and not path.is_symlink(), 'PLAN_DESTINATION_EXISTS')
    return path


def manager_for(deployment, cfg):
    latest = deployment.log.read()[2]
    system = deployment.backend.system(cfg, 'retired' if latest and latest['migration'] else 'none')
    return Maintenance(deployment.journal, system, managed_reader, deployment.clock)


def managed_reader(candidate):
    live_guard(candidate)
    return LocalPanelReader(candidate, token_file(TOKEN))


class VerifySystem:
    """将部署来源读取推迟到聚合器的系统检查边界，坏日志不能吞掉其他维度。"""
    def __init__(self, deployment):
        self.deployment, self.system = deployment, None

    def inspect(self, cfg):
        if self.system is None:
            latest = self.deployment.log.read()[2]
            if latest and latest['migration']:
                from .sources import kind_of
                self.deployment.backend.select_source(kind_of(latest['migration']))
            self.system = self.deployment.backend.system(cfg, 'retired' if latest and latest['migration'] else 'none')
        return self.system.inspect(cfg)

    @property
    def program_sha256(self):
        require(self.system is not None, 'VERIFY_SYSTEM_NOT_ASSESSED')
        return self.system.program_sha256

    def verify(self, cfg):
        require(self.system is not None, 'VERIFY_SYSTEM_NOT_ASSESSED')
        return self.system.verify(cfg)


def verify_runtime(journal):
    from .deploy_files import DeploymentFiles
    from .deploy_native import NativeDeploymentBackend
    from .deployment import Deployment
    from .native import NativeClock
    fs = DeploymentFiles()
    deployment = Deployment(journal, fs, NativeDeploymentBackend(fs), NativeClock())
    manager = Maintenance(journal, VerifySystem(deployment), managed_reader, deployment.clock)
    return deployment, manager


def failure_state(deployment, manager, cfg):
    """写失败后的有限只读观测；观测自身失败也不覆盖原始错误，不请求面板。"""
    result = {'deployment_stage': 'UNKNOWN', 'maintenance': 'UNKNOWN', 'timer': 'UNKNOWN'}
    try:
        latest = deployment.log.read()[2]
        result['deployment_stage'] = latest['stage'] if latest else 'ABSENT'
    except (ContractError, OSError):
        pass
    try:
        control = Control(manager.journal.load())
        if control.maintenance:
            result['maintenance'] = {k: control.maintenance[k] for k in ('kind', 'stage', 'error_code')}
        else:
            result['maintenance'] = 'ABSENT'
        cfg = control.config if control.owner else cfg
    except (ContractError, OSError):
        pass
    try:
        result['timer'] = manager.system.inspect(cfg)['timer']
    except (ContractError, OSError):
        pass
    return result


def preflight(args, deployment, effects=None):
    effects = effects if effects is not None else {}
    readers = {phase: [] for phase in ('discovery', 'old_contract', 'strict', 'native_plan')}
    try:
        report = _preflight(args, deployment, effects, readers)
    finally:
        # 失败请求也已消耗调用预算；不能由外层CLI的空reader误报为零读取。
        effects['get_calls'] = {phase: sum(reader.attempts for reader in values)
                                for phase, values in readers.items()}
        effects['read_calls'] = sum(effects['get_calls'].values())
    report['get_calls'] = effects['get_calls']
    return report


def planned_authorization(plan):
    # 规则未变时配置中的首次允许边界可能早已过去。显示计划实际绑定的下一周期。
    native = plan['native_plan']
    boundary = native['next_boundary_utc'] if plan['workflow'] == 'install' else native['effective_boundary_utc']
    return {'task_id': native['config']['task_id'], 'revision': native['config']['revision'],
            'next_period_id': integer(native['next_period_id'], 'PLAN_PERIOD', 1),
            'effective_boundary_utc': stamp(utc(boundary, 'PLAN_BOUNDARY'))}


def _preflight(args, deployment, effects, readers):
    zone = display_zone(args.display_timezone)
    out = output_path(args.out)
    credential_out = output_path(args.credential_out) if args.credential_out else None
    require(credential_out is None or credential_out != out, 'PREFLIGHT_OUTPUT_COLLISION')
    require(not (args.token_file and credential_out), 'PREFLIGHT_CREDENTIAL_ARGUMENTS')
    journal = deployment.journal
    before = Control(journal.load())
    deployment_before, _, latest = deployment.log.read()
    old = before.config if before.owner else None
    raw, package_ref, credential_ref, credential = None, None, None, None
    old_system = None
    identity = planner_identity()
    if old:
        require(not any((args.package, args.package_sha256, args.token_file, args.credential_out)), 'PREFLIGHT_CHANGE_ARGUMENTS')
        before.ready()
        deployment.guard(old)
        require(latest and latest['active_release'], 'DEPLOY_INCOMPLETE')
        version, host_id = old.data['panel']['version'], old.data['host_id_sha256']
        live_guard(old)
        old_system = manager_for(deployment, old).system.inspect(old)
        credential = token_file(TOKEN)
    else:
        require(not before.view.events and latest is None, 'TRANSACTION_REVIEW_REQUIRED')
        require(committed_or_detected_source() is None, 'LEGACY_REVIEW_REQUIRED')
        host = read_status()
        require(host['target_platform_match'] and host['ntp_synchronized'], 'UNSUPPORTED_ENVIRONMENT')
        require(host['units'][0]['properties'].get('ActiveState') == 'active', 'HOST_PANEL_INACTIVE')
        version = command(['/usr/local/x-ui/x-ui', '-v']).removeprefix('v')
        from .config import VERSIONS
        require(version in VERSIONS, 'PANEL_VERSION_UNSUPPORTED')
        mid = read_file('/etc/machine-id', limit=128).strip()
        require(re.fullmatch(b'[0-9a-f]{32}', mid), 'HOST_MACHINE_ID')
        host_id = hashlib.sha256(mid).hexdigest()
        require(args.package and args.package_sha256, 'PREFLIGHT_PACKAGE_REQUIRED')
        raw = package_bytes(args.package, protected=True)
        manifest, _ = verify(raw, args.package_sha256)
        require(manifest['program_sha256'] == identity, 'PREFLIGHT_PROGRAM_PACKAGE_MISMATCH')
        package_ref = {'path': str(Path(args.package).absolute()), 'sha256': args.package_sha256}
        require(args.token_file or credential_out, 'PREFLIGHT_CREDENTIAL_REQUIRED')
    request = parse_request(json_load(read_file(args.request, protected=True)), version) if args.request else None
    panel = connection(request, version) if request else interactive_connection(version, old)
    if old:
        require(panel == old.data['panel'], 'OWNER_BINDING_CHANGED')
    else:
        if credential_out:
            from .deploy_commands import run as credential_input
            # 文件创建后flush/fsync仍可能失败；未返回成功不等于没有残留文件。
            effects['credential_candidate_save'] = 'NOT_CONFIRMED'
            effects['credential_candidate_purpose'] = 'REVIEW_CANDIDATE_IF_PRESENT'
            credential_input(SimpleNamespace(action='credential-input', save=str(credential_out)))
            effects['credential_candidate_save'] = 'COMPLETE'
            effects['credential_candidate_retained'] = True
            effects['credential_candidate_purpose'] = 'REUSE_FOR_PREFLIGHT_OR_INSTALL_REVIEW'
        path = args.token_file or str(credential_out)
        credential = token_file(path)
        credential_ref = {'path': str(Path(path).absolute())}
    reader = LocalPanelReader.for_discovery(panel, credential)
    readers['discovery'].append(reader)
    discovery = CandidateDiscovery(panel, reader)
    if request:
        inbound_id = request['inbound_id']
    elif old:
        inbound_id = old.data['inbound']['id']
    else:
        for row in discovery.rows:
            print(json.dumps(row, ensure_ascii=True), file=sys.stderr)
        inbound_id = number('选择可用入站ID')
    inventory = discovery.select(inbound_id)
    now = deployment.now()
    if request is None:
        request = interactive_request(panel, inventory, old, now,
                                      'enabled' if old_system and old_system['timer'] == 'waiting' else 'paused')
    try:
        cfg, quota = candidate_config(request, inventory, host_id, version, old)
    except ContractError as error:
        if error.code == 'PANEL_ALIGNMENT_REQUIRED':
            prior = old.data['provider'] if old else None
            effects['quota_alignment'] = {
                'actual_quota_bytes': inventory['inbound']['quota_bytes'],
                'calculated_quota_bytes': budget(request['provider'], prior['other_reserved_bytes'] if prior else 0),
                'next_action': 'P2_PREPARE_AND_ALIGN' if old else 'ALIGN_PANEL_AND_PREFLIGHT'}
        raise
    live_guard(cfg)
    manager = manager_for(deployment, cfg)
    initial_system = old_system or manager.system.inspect(cfg)
    if old:
        require(config_supported(cfg, latest['active_release']['contracts']), 'DEPLOY_RELEASE_CONTRACT')
        old_reader = manager.panel_factory(old)
        readers['old_contract'].append(old_reader)
        observe(old, old_reader)
    strict_reader = LocalPanelReader(cfg, credential)
    readers['strict'].append(strict_reader)
    admissible(cfg, observe(cfg, strict_reader))
    calendar = preview(cfg, now, zone)
    require(journal.load().head == before.view.head and deployment.log.read()[0].head == deployment_before.head,
            'READONLY_STATE_CHANGED')
    require(manager.system.inspect(old or cfg) == initial_system, 'READONLY_STATE_CHANGED')
    if old and same_business(old, cfg):
        return {'result': 'PREFLIGHT_NO_CHANGE', **quota, 'calendar': calendar, 'post_requests': 0,
                'managed_file_writes': 0, 'next_action': 'resume' if initial_system['timer'] == 'paused'
                and request['activation'] == 'enabled' else 'verify', 'plan_written': False}
    plan_readers = readers['native_plan']
    original_reader = deployment.backend.reader
    def tracked_reader(candidate, secret):
        result = original_reader(candidate, secret)
        plan_readers.append(result)
        return result
    def tracked_factory(candidate):
        live_guard(candidate)
        result = LocalPanelReader(candidate, token_file(TOKEN))
        plan_readers.append(result)
        return result
    manager.panel_factory = tracked_factory
    deployment.backend.reader = tracked_reader
    try:
        native = (manager.plan(cfg, request['activation'], request['attestations']) if old else
                  deployment.plan('install', cfg, raw, args.package_sha256, credential, request['activation'], request['attestations']))
    finally:
        deployment.backend.reader = original_reader
    require(journal.load().head == before.view.head and deployment.log.read()[0].head == deployment_before.head,
            'READONLY_STATE_CHANGED')
    require(manager.system.inspect(old or cfg) == initial_system, 'READONLY_STATE_CHANGED')
    from .setup_workflow import make_preflight_plan
    plan = make_preflight_plan('change' if old else 'install', native, identity,
                              {key: request[key] for key in ('boundary_confirmed', 'quota_selection')} |
                              {'unit_confirmed': request['provider']['unit_confirmed']},
                              package_ref=package_ref, credential_ref=credential_ref, created_at=stamp(now.replace(microsecond=0)))
    authorization = planned_authorization(plan)
    save_plan(out, plan)
    return {'result': 'PREFLIGHT_READY', 'sha256': plan['sha256'], 'workflow': plan['workflow'],
            'activation': request['activation'], 'calendar': calendar, **quota, **authorization,
            'post_requests': 0, 'managed_file_writes': 0,
            'credential_candidate_retained': credential_out is not None}


def run(args):
    linux_root()
    args.display_timezone = display_zone(args.display_timezone or 'UTC')
    plan = None
    if args.action == 'apply':
        from .setup_workflow import validate_preflight_plan
        require(args.preflight_plan and not args.plan and not args.expect_sha256, 'CLI_APPLY_MODES')
        plan = validate_preflight_plan(json_load(read_file(args.preflight_plan, protected=True)))
    # P2每次独占锁仍须执行原deployment guard；新装由P3自己的锁内检查负责。
    journal = native_journal(deployment_guard=bool(plan and plan['workflow'] == 'change'))
    if args.action == 'verify':
        from .setup_verify import verify_setup
        deployment, manager = verify_runtime(journal)
        report = verify_setup(deployment, manager, task_id=args.task, display_timezone=args.display_timezone)
        return report, 0 if report['result'] == 'VERIFY_PASS' else 1
    deployment = context(journal)
    if args.action == 'preflight':
        effects = {}
        try:
            return preflight(args, deployment, effects), 0
        except (ContractError, OSError, ValueError, TypeError, KeyError, RecursionError, KeyboardInterrupt) as error:
            if not effects:
                raise
            code = error.code if isinstance(error, ContractError) else 'CANCELLED' if isinstance(error, KeyboardInterrupt) else 'UNEXPECTED_INPUT_OR_ENVIRONMENT'
            return {'result': 'FAIL', 'code': code, 'raw_input_hidden': True, 'automatic_retry': False,
                    **effects}, 2 if isinstance(error, ContractError) else 130 if isinstance(error, KeyboardInterrupt) else 3
    from .setup_workflow import apply_preflight_plan
    from .config import parse_config
    if args.expect_preflight_sha256:
        require(args.expect_preflight_sha256 == plan['sha256'], 'PLAN_CONFIRMATION_MISMATCH')
    else:
        require(sys.stdin.isatty(), 'PREFLIGHT_EXPECTED_SHA256_REQUIRED')
        target = planned_authorization(plan)
        print(f"计划摘要 {plan['sha256']}  操作 {plan['workflow']}  激活 {plan['native_plan']['activation']}  零面板 POST。\n"
              f"任务 {target['task_id']}  修订 {target['revision']}  计划周期 {target['next_period_id']}  "
              f"生效边界 {target['effective_boundary_utc']}", file=sys.stderr)
        require(yes('确认应用这份计划'), 'PLAN_CONFIRMATION_REQUIRED')
    cfg = parse_config(canonical(plan['native_plan']['config']))
    identity = planner_identity()
    live_guard(cfg)
    manager = manager_for(deployment, cfg)
    def install_inputs():
        return (package_bytes(plan['package_ref']['path'], protected=True),
                token_file(plan['credential_ref']['path']))
    try:
        report = apply_preflight_plan(plan, deployment, manager, planner_program_sha256=identity,
                                      install_inputs=install_inputs if plan['workflow'] == 'install' else None,
                                      before_write=bootstrap)
    except (ContractError, OSError) as error:
        code = error.code if isinstance(error, ContractError) else 'LOCAL_IO_FAILURE'
        return {'result': 'FAIL', 'code': code, 'underlying_code': code,
                'observed': failure_state(deployment, manager, cfg), 'recovery_action': 'REVIEW_PERSISTED_STATE',
                'automatic_retry': False, 'post_requests': 0}, 2 if isinstance(error, ContractError) else 3
    return report, 2 if report['result'] in ('TRANSACTION_REVIEW_REQUIRED', 'PLAN_SUPERSEDED') else 0
