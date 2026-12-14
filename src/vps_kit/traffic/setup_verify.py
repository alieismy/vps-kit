"""无锁、无写入的部署/控制/系统/面板聚合检查。"""
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .calendar import WINDOW_SECONDS, next_boundary, stamp
from .config import uuid_value
from .contracts import ContractError, require, utc
from .control import Control, FINISHED
from .execution import observe
from .maintenance import safe_system

SCHEMA = 'vps-kit.traffic.verify/v1'
_CHECKS = ('deployment', 'configuration', 'panel', 'timer', 'authorization', 'history')


def verify_setup(deployment, manager, *, task_id=None, display_timezone='UTC'):
    """检测到读竞争时返回不完整，不通过重采样或持锁掩盖竞争。"""
    require(deployment.journal is manager.journal, 'PREFLIGHT_JOURNAL_BINDING')
    try:
        display = ZoneInfo(display_timezone)
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        raise ContractError('TIMEZONE_DATA_OR_NAME') from None
    report = {'schema': SCHEMA, 'result': 'VERIFY_INCOMPLETE',
              'checks': {k: {'status': 'NOT_ASSESSED', 'code': None} for k in _CHECKS},
              'active_release_version': None, 'panel_version': None, 'maintenance_stage': None,
              'schedule': None, 'next_period_id': None, 'last_completed_period': None,
              'unresolved_periods': None,
              'timer_state': 'unknown', 'authorization_state': 'BLOCKED',
              'next_wakeup_utc': None, 'next_business_boundary_utc': None,
              'next_authorized_boundary_utc': None, 'last_completed_boundary_utc': None,
              'execution_evidence': 'NOT_OBSERVED', 'current_cycle_alignment': 'UNVERIFIED',
              'recovery_action': 'REVIEW_DEPLOYMENT',
              'side_effects': {'panel_posts': 0, 'managed_file_writes': 0, 'timer_changes': 0},
              'scope': 'LOCAL_READ_AND_HISTORY'}

    def check(key, action):
        try:
            result = action()
        except ContractError as error:
            report['checks'][key] = {'status': 'FAIL', 'code': error.code}
            return None
        except OSError:
            report['checks'][key] = {'status': 'NOT_ASSESSED', 'code': 'LOCAL_IO_FAILURE'}
            return None
        report['checks'][key] = {'status': 'PASS', 'code': None}
        return result

    deployed = check('deployment', deployment.log.read)
    if deployed is not None:
        report['deployment_stage'] = deployed[2]['stage'] if deployed[2] else 'ABSENT'
        if report['deployment_stage'] == 'complete' and deployed[2]['active_release']:
            report['active_release_version'] = deployed[2]['active_release']['version']
        report['checks']['deployment'] = ({'status': 'FAIL', 'code': 'DEPLOY_INCOMPLETE'}
                                           if not deployed[2] or deployed[2]['stage'] != 'complete' else
                                           {'status': 'NOT_ASSESSED', 'code': 'DEPLOY_GUARD_REQUIRES_CONFIGURATION'})
    view = check('history', manager.journal.load)
    if view is None:
        report['execution_evidence'] = 'INVALID_HISTORY'
        return _finish(report)
    control = check('history', lambda: Control(view))
    if control is None:
        report['execution_evidence'] = 'INVALID_HISTORY'
        return _finish(report)
    cfg = check('configuration', lambda: _configuration(control, task_id))
    if cfg is None:
        return _finish(report)
    # 摘要与各项检查共用同一次读取，避免再次查询拼出不同修订的状态。
    data = cfg.data
    report.update(task_id=data['task_id'], revision=data['revision'], panel_version=data['panel']['version'],
                  schedule={'kind': 'monthly-calendar', **data['schedule']},
                  maintenance_stage=control.maintenance['stage'] if control.maintenance else 'ABSENT',
                  unresolved_periods=control.unresolved())
    report['recovery_policy_notice'] = {'disabled_cause': 'NOT_PROVEN', 'manual_disable': 'USE_HOLD_OR_PAUSE'}
    if deployed is not None and deployed[2] and deployed[2]['stage'] == 'complete':
        check('deployment', lambda: deployment.guard(cfg))
    info = check('timer', lambda: manager.system.inspect(cfg))
    if info is not None:
        report['timer_state'] = info['timer'] if info['timer'] in ('waiting', 'paused', 'absent') else 'busy'
        report['next_wakeup_utc'] = info.get('next_utc')
        check('timer', lambda: _timer(manager, cfg, control, info))
    sample = check('authorization', manager.clock.sample)
    now, mono, synced = sample if sample is not None else (None, None, None)
    completed = max((p for p, s in control.ledgers.items() if s['completed_at'] is not None), default=None)
    if completed is not None:
        report['last_completed_period'] = completed
        report['last_completed_boundary_utc'] = control.ledgers[completed]['boundary_utc']
        report['execution_evidence'] = 'RECORDED_COMPLETE'
    if control.unresolved():
        report['execution_evidence'] = 'UNRESOLVED'
    busy = info is not None and (info['service'] not in ('inactive', 'absent') or info['jobs'])
    if sample is None:
        due = None
    elif busy and not control.unresolved() and (control.maintenance is None or control.maintenance['stage'] in FINISHED):
        report['checks']['authorization'] = {'status': 'NOT_ASSESSED', 'code': 'EXECUTION_IN_PROGRESS'}
        report['next_period_id'], due = control.next_authorization()
        report['next_authorized_boundary_utc'] = stamp(due)
    else:
        due = check('authorization', lambda: _authorization(control, info, now, synced, report))
        if (report['checks']['timer']['status'] == 'NOT_ASSESSED'
                and report['checks']['authorization']['code'] == 'TIMER_NOT_ASSESSED'):
            # 未读到系统状态属于缺少授权输入；独立证明的漏期/未决/时钟失败不走此分支。
            report['checks']['authorization'] = {'status': 'NOT_ASSESSED', 'code': 'TIMER_NOT_ASSESSED'}
    if sample is not None:
        try:
            report['next_business_boundary_utc'] = stamp(next_boundary(cfg.data['schedule'], now))
        except ContractError as error:
            report['checks']['configuration'] = {'status': 'FAIL', 'code': error.code}
    if due is not None:
        report['next_authorized_boundary_utc'] = stamp(due)
        report['next_authorized_display'] = due.astimezone(display).isoformat()
    if busy:
        report['checks']['panel'] = {'status': 'NOT_ASSESSED', 'code': 'EXECUTION_IN_PROGRESS'}
        if not control.unresolved() and (control.maintenance is None or control.maintenance['stage'] in FINISHED):
            report['recovery_action'] = 'RETRY_READ_LATER'
    else:
        check('panel', lambda: observe(cfg, manager.panel_factory(cfg)))
    try:
        require(manager.journal.load().head == view.head, 'READONLY_STATE_CHANGED')
        if deployed is not None:
            require(deployment.log.read()[0].head == deployed[0].head, 'READONLY_STATE_CHANGED')
        if info is not None:
            require(manager.system.inspect(cfg) == info, 'READONLY_STATE_CHANGED')
        if sample is not None:
            after_wall, after_mono, after_sync = manager.clock.sample()
            require(after_sync == synced and after_mono >= mono
                    and abs((after_wall - now).total_seconds() - (after_mono - mono)) <= 2, 'READONLY_STATE_CHANGED')
            if due is not None:
                # 暂停时systemd的next_utc为空，仍不能漏掉读取期间跨过账期/写窗口。
                def window_phase(wall):
                    age = (wall - due).total_seconds()
                    return 0 if age < 0 else 1 if age < WINDOW_SECONDS else 2
                require(window_phase(now) == window_phase(after_wall), 'READONLY_STATE_CHANGED')
    except (ContractError, OSError):
        report['checks']['history'] = {'status': 'NOT_ASSESSED', 'code': 'READONLY_STATE_CHANGED'}
        report['result'] = 'VERIFY_INCOMPLETE'
        report['recovery_action'] = 'RETRY_READ_LATER'
        return _finish(report, incomplete=True)
    return _finish(report)


def _configuration(control, task_id):
    require(control.owner is not None and control.owner['status'] == 'active', 'OWNER_NOT_ACTIVE')
    if task_id is not None:
        uuid_value(task_id)
        require(task_id == control.config.data['task_id'], 'TASK_CONFIRMATION_MISMATCH')
    return control.config


def _timer(manager, cfg, control, info):
    safe_system(info)
    require(info['program_sha256'] == control.owner['program_sha256'], 'PROGRAM_CHANGED')
    manager.system.verify(cfg)
    return info


def _authorization(control, info, now, synced, report):
    report['next_period_id'], due = control.next_authorization()
    report['next_authorized_boundary_utc'] = stamp(due)
    if control.unresolved():
        report['authorization_state'], report['recovery_action'] = 'UNRESOLVED', 'RESOLVE_UNCERTAIN'
        require(False, 'HISTORY_UNRESOLVED')
    if control.maintenance is not None and control.maintenance['stage'] not in FINISHED:
        report['recovery_action'] = 'REVIEW_DEPLOYMENT'
        require(False, 'MAINTENANCE_INCOMPLETE')
    control.validate_vmrack_schedule(control.config)
    require(synced is True, 'CLOCK_UNSYNCHRONIZED')
    if (now - due).total_seconds() >= WINDOW_SECONDS:
        report['authorization_state'], report['recovery_action'] = 'MISSED', 'REVIEW_AND_SKIP'
        require(False, 'MISSED_BOUNDARY_REVIEW_REQUIRED')
    require(info is not None, 'TIMER_NOT_ASSESSED')
    require(info['timer'] in ('paused', 'waiting'), 'TIMER_NOT_READY')
    require(info['service'] == 'inactive' and not info['jobs'], 'EXECUTION_IN_PROGRESS')
    first = utc(control.config.data['schedule']['first_boundary_utc'], 'FIRST_BOUNDARY')
    report['authorization_state'] = ('PAUSED' if info['timer'] == 'paused' else 'BEFORE_FIRST' if now < first
                                     else 'IN_WINDOW' if now >= due else 'FUTURE')
    report['recovery_action'] = 'NONE'
    return due


def _finish(report, *, incomplete=False):
    statuses = [item['status'] for item in report['checks'].values()]
    report['result'] = ('VERIFY_INCOMPLETE' if incomplete else 'VERIFY_FAIL' if 'FAIL' in statuses else 'VERIFY_INCOMPLETE' if 'NOT_ASSESSED' in statuses
                        else 'VERIFY_PASS')
    if report['result'] == 'VERIFY_INCOMPLETE':
        if report['authorization_state'] in ('FUTURE', 'BEFORE_FIRST', 'IN_WINDOW', 'PAUSED'):
            # 历史日期仍保留，但未完成的现场读取不能证明最终授权可用。
            report['authorization_state'] = 'BLOCKED'
            unknown = next(v['code'] for v in report['checks'].values() if v['status'] == 'NOT_ASSESSED')
            report['checks']['authorization'] = {'status': 'NOT_ASSESSED', 'code': unknown}
        if report['recovery_action'] == 'NONE':
            report['recovery_action'] = 'RETRY_READ_LATER'
    if report['result'] == 'VERIFY_FAIL' and report['authorization_state'] in ('FUTURE', 'BEFORE_FIRST', 'IN_WINDOW', 'PAUSED'):
        # 控制日志的未来日期不能覆盖面板/部署/程序守卫已经证明的阻断。
        report['authorization_state'] = 'BLOCKED'
        failure = next(v['code'] for v in report['checks'].values() if v['status'] == 'FAIL')
        report['checks']['authorization'] = {'status': 'FAIL', 'code': failure}
    if report['result'] == 'VERIFY_FAIL' and report['recovery_action'] == 'NONE':
        report['recovery_action'] = ('REVIEW_DEPLOYMENT'
                                     if any(report['checks'][k]['status'] == 'FAIL'
                                            for k in ('deployment', 'timer', 'history', 'authorization'))
                                     else 'RECONFIGURE')
    return report
