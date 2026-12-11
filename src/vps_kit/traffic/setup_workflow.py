"""三阶段入口的计划边界与 P2/P3 编排；不提供面板写接口或第二份事务日志。"""
from datetime import datetime, timezone
from pathlib import PurePosixPath
import re

from .calendar import stamp
from .config import parse_config
from .contracts import ContractError, canonical, digest, fields, json_load, require, utc
from .control import Control, FINISHED
from .deployment import validate_plan
from .maintenance import candidate_digest
from .package import sha

SCHEMA = 'vps-kit.traffic.preflight/v1'
_ENVELOPE_FIELDS = ('schema workflow created_at planner_program_sha256 native_plan '
                    'package_ref credential_ref confirmations sha256')
_MAINTENANCE_FIELDS = ('schema_version operation_id kind config base_head before_system activation '
                       'attestations next_period_id old_next_boundary_utc effective_boundary_utc '
                       'created_at calendar changes sha256')


def _hash(value, code):
    require(type(value) is str and re.fullmatch('[0-9a-f]{64}', value), code)


def _path(value):
    require(type(value) is str and not any(ord(c) < 32 or ord(c) == 127 for c in value),
            'PREFLIGHT_REFERENCE_PATH')
    p = PurePosixPath(value)
    require(p.is_absolute() and str(p) == value and '..' not in p.parts and not value.startswith('//'),
            'PREFLIGHT_REFERENCE_PATH')


def _config(value):
    plan = value['native_plan']
    if value['workflow'] == 'install':
        cfg = validate_plan(plan)
        require(plan['kind'] == 'install', 'PREFLIGHT_WORKFLOW')
        return cfg
    fields(plan, _MAINTENANCE_FIELDS, 'PLAN_FIELDS')
    require(plan['schema_version'] == 'vps-kit.traffic.plan/v1' and plan['kind'] == 'change',
            'PREFLIGHT_WORKFLOW')
    require(plan['sha256'] == candidate_digest(plan), 'PLAN_HASH')
    return parse_config(canonical(plan['config']))


def validate_preflight_plan(value):
    """所有磁盘输入在此重新解析；返回独立的已规范化对象。"""
    value = json_load(canonical(value)) if type(value) is dict else json_load(value)
    fields(value, _ENVELOPE_FIELDS, 'PREFLIGHT_PLAN_FIELDS')
    require(value['schema'] == SCHEMA and value['workflow'] in ('install', 'change'), 'PREFLIGHT_WORKFLOW')
    _hash(value['sha256'], 'PREFLIGHT_HASH')
    require(digest({k: v for k, v in value.items() if k != 'sha256'}) == value['sha256'], 'PREFLIGHT_HASH')
    _hash(value['planner_program_sha256'], 'PREFLIGHT_PROGRAM_HASH')
    created = utc(value['created_at'], 'PREFLIGHT_CREATED_AT')
    require(created.microsecond == 0, 'PREFLIGHT_CREATED_AT')
    confirmations = fields(value['confirmations'], 'unit_confirmed boundary_confirmed quota_selection',
                           'PREFLIGHT_CONFIRMATIONS')
    require(confirmations['unit_confirmed'] is True and confirmations['boundary_confirmed'] is True
            and confirmations['quota_selection'] in ('calculated', 'keep-current-lower'), 'PREFLIGHT_CONFIRMATIONS')
    cfg = _config(value)
    plan = value['native_plan']
    require(plan['activation'] in ('paused', 'enabled'), 'PREFLIGHT_ACTIVATION')
    if value['workflow'] == 'install':
        package = fields(value['package_ref'], 'path sha256', 'PREFLIGHT_PACKAGE_REFERENCE')
        _path(package['path'])
        _hash(package['sha256'], 'PREFLIGHT_PACKAGE_REFERENCE')
        require(package['sha256'] == plan['package_sha256'], 'PREFLIGHT_PACKAGE_REFERENCE')
        credential = fields(value['credential_ref'], 'path', 'PREFLIGHT_CREDENTIAL_REFERENCE')
        _path(credential['path'])
        require(plan['release']['program_sha256'] == value['planner_program_sha256'], 'PREFLIGHT_PROGRAM_HASH')
    else:
        require(value['package_ref'] is None and value['credential_ref'] is None, 'PREFLIGHT_CHANGE_REFERENCES')
        require(type(plan['before_system']) is dict, 'PREFLIGHT_SYSTEM_FIELDS')
        _hash(plan['before_system'].get('program_sha256'), 'PREFLIGHT_PROGRAM_HASH')
        require(plan['before_system']['program_sha256'] == value['planner_program_sha256'],
                'PREFLIGHT_PROGRAM_HASH')
    require(cfg.data['provider'] is not None, 'PREFLIGHT_PROVIDER_REQUIRED')
    return value


def make_preflight_plan(workflow, native_plan, planner_program_sha256, confirmations, *,
                        package_ref=None, credential_ref=None, created_at=None):
    value = {'schema': SCHEMA, 'workflow': workflow,
             'created_at': created_at or stamp(datetime.now(timezone.utc).replace(microsecond=0)),
             'planner_program_sha256': planner_program_sha256, 'native_plan': native_plan,
             'package_ref': package_ref, 'credential_ref': credential_ref, 'confirmations': confirmations}
    value['sha256'] = digest(value)
    return validate_preflight_plan(value)


def _operation(control, operation_id):
    """原生维护历史已由 Control 验证，不能只看当前 maintenance。"""
    found = None
    index = None
    for i, event in enumerate(control.view.events):
        if event['kind'] == 'maintenance' and event['payload']['operation_id'] == operation_id:
            found, index = event['payload'], i
    return found, index


def _activation_completed(control, plan, completed_index, program):
    if plan['activation'] == 'paused':
        return True  # 原生 complete 契约已经包含暂停/静止核对。
    target = parse_config(canonical(plan['config']))
    active_revision, active_program = None, None
    for index, event in enumerate(control.view.events):
        p = event['payload']
        if event['kind'] == 'registry':
            active_revision, active_program = p['active_revision'], p['program_sha256']
        elif event['kind'] == 'program':
            active_program = p['to_sha256']
        elif (index > completed_index and event['kind'] == 'maintenance' and p['kind'] == 'resume'
              and p['stage'] == 'complete' and active_revision in control.configs
              and control.configs[active_revision].fingerprint == target.fingerprint
              and active_program == program):
            observed = p['observed_system']
            if observed.get('timer') == 'waiting' and observed.get('service') == 'inactive' and not observed.get('jobs'):
                return True
    return False


def _report(result, control, manager, cfg, reason=None, deployment_stage='UNKNOWN'):
    try:
        info = manager.system.inspect(cfg)
    except (ContractError, OSError):
        if result not in ('TRANSACTION_REVIEW_REQUIRED', 'PLAN_SUPERSEDED'):
            raise
        info = {'timer': 'unknown'}
    due = control.next_authorization()[1] if control.transitions else None
    maintenance = control.maintenance
    return {'result': result, 'underlying_code': reason, 'task_id': cfg.data['task_id'],
            'timer': info['timer'], 'revision': control.owner['active_revision'] if control.owner else None,
            'next_authorized_boundary_utc': stamp(due) if due else None, 'post_requests': 0,
            'maintenance_kind': maintenance['kind'] if maintenance else None,
            'maintenance_stage': maintenance['stage'] if maintenance else 'ABSENT',
            'maintenance_error_code': maintenance['error_code'] if maintenance else None,
            'deployment_stage': deployment_stage}


def apply_preflight_plan(value, deployment, manager, *, planner_program_sha256,
                         package_raw=None, credential=None, install_inputs=None, before_write=None):
    """只在需写分支调用 before_write；生产 change 的 journal 仍须保留原锁内部署守卫。"""
    value = validate_preflight_plan(value)
    if install_inputs is not None:
        require(callable(install_inputs) and package_raw is None and credential is None,
                'PREFLIGHT_INSTALL_INPUT_MODES')
    require(value['planner_program_sha256'] == planner_program_sha256, 'PREFLIGHT_PROGRAM_CHANGED')
    require(deployment.journal is manager.journal, 'PREFLIGHT_JOURNAL_BINDING')
    plan, cfg = value['native_plan'], _config(value)
    journal = manager.journal
    control = Control(journal.load())
    deployment_view, operations, latest = deployment.log.read()
    own, completed_index = _operation(control, plan['operation_id'])
    exact_prepared = (value['workflow'] == 'change' and control.maintenance is not None
                      and control.maintenance['operation_id'] == plan['operation_id']
                      and control.maintenance['stage'] == 'prepared'
                      and control.maintenance['plan_sha256'] == plan['sha256'])

    def readonly(result, reason=None):
        report = _report(result, control, manager, control.config if control.owner else cfg, reason,
                         latest['stage'] if latest else 'ABSENT')
        require(journal.load().head == control.view.head and deployment.log.read()[0].head == deployment_view.head,
                'READONLY_STATE_CHANGED')
        return report

    if latest and latest['stage'] != 'complete':
        return readonly('TRANSACTION_REVIEW_REQUIRED', latest['error'] or 'DEPLOY_INCOMPLETE')
    if control.maintenance and control.maintenance['stage'] not in FINISHED and not exact_prepared:
        return readonly('TRANSACTION_REVIEW_REQUIRED', control.maintenance['error_code'] or 'MAINTENANCE_INCOMPLETE')
    if control.unresolved():
        return readonly('TRANSACTION_REVIEW_REQUIRED', 'HISTORY_UNRESOLVED')

    original = operations.get(plan['operation_id']) if value['workflow'] == 'install' else own
    complete = original is not None and original['stage'] == 'complete'
    if original is not None:
        original_hash = original['plan']['sha256'] if value['workflow'] == 'install' else original['plan_sha256']
        require(original_hash == plan['sha256'], 'PREFLIGHT_OPERATION_PLAN_CHANGED')
    if complete:
        same = (control.owner is not None and control.owner['status'] == 'active'
                and control.config.fingerprint == cfg.fingerprint
                and control.owner['program_sha256'] == planner_program_sha256)
        if completed_index is not None:
            same = same and not any(e['kind'] == 'program' for e in control.view.events[completed_index + 1:])
        if value['workflow'] == 'install':
            same = same and latest is not None and latest['active_release'] == plan['release']
        if not same:
            return readonly('PLAN_SUPERSEDED')
        if completed_index is None or not _activation_completed(control, plan, completed_index, planner_program_sha256):
            return readonly('TRANSACTION_REVIEW_REQUIRED', 'ACTIVATION_NOT_CONFIRMED')
        deployment.guard(cfg)
        manager.system.verify(cfg)
        require(manager.system.program_sha256 == control.owner['program_sha256'], 'PROGRAM_CHANGED')
        return readonly('ALREADY_APPLIED')

    require(original is None or exact_prepared, 'TRANSACTION_REVIEW_REQUIRED')
    if value['workflow'] == 'install':
        require(control.view.head == plan['control_head'] and deployment_view.head == plan['deployment_head'], 'PLAN_STALE')
        if install_inputs is not None:
            package_raw, credential = install_inputs()
        require(type(package_raw) is bytes and sha(package_raw) == value['package_ref']['sha256'], 'PREFLIGHT_PACKAGE_CHANGED')
        require(type(credential) is str and sha((credential + '\n').encode()) == plan['credential_sha256'],
                'PREFLIGHT_CREDENTIAL_CHANGED')
    elif not exact_prepared:
        require(control.view.head == plan['base_head'], 'PLAN_STALE')
    if value['workflow'] == 'change':
        require(manager.system.program_sha256 == planner_program_sha256, 'PROGRAM_CHANGED')
        deployment.guard(control.config)
    if before_write is not None:
        before_write()
    if value['workflow'] == 'install':
        deployment.apply(plan, package_raw, credential)
    else:
        if not exact_prepared:
            manager.prepare(plan)
        manager.apply(plan)
    after = Control(journal.load())
    result = 'APPLIED_ENABLED' if plan['activation'] == 'enabled' else 'APPLIED_PAUSED'
    return _report(result, after, manager, cfg,
                   deployment_stage='complete' if value['workflow'] == 'install' else
                   latest['stage'] if latest else 'ABSENT')
