"""同一月账期日期内提前时刻的授权契约；不操作面板或重写历史。"""
from datetime import timedelta
from zoneinfo import ZoneInfo

from .calendar import MAINTENANCE_SECONDS, stamp
from .config import parse_config, uuid_value
from .contracts import canonical, fields, integer, require, text, utc

CAPABILITY = 'schedule-advance/v1'


def evidence(value):
    fields(value, 'schema task_id expected_revision old_boundary_utc new_boundary_utc '
                  'provider_schedule_confirmed reason', 'ADVANCE_EVIDENCE_FIELDS')
    require(value['schema'] == 'vps-kit.traffic.advance-evidence/v1', 'ADVANCE_EVIDENCE_SCHEMA')
    uuid_value(value['task_id'])
    integer(value['expected_revision'], 'ADVANCE_REVISION', 1)
    utc(value['old_boundary_utc'], 'ADVANCE_OLD_BOUNDARY')
    utc(value['new_boundary_utc'], 'ADVANCE_NEW_BOUNDARY')
    require(value['provider_schedule_confirmed'] is True, 'ADVANCE_PROVIDER_CONFIRMATION_REQUIRED')
    require(text(value['reason'], 'ADVANCE_REASON', maximum=512).strip(), 'ADVANCE_REASON')
    return value


def candidate(old, confirmation):
    """仅从活动配置复制；输入不能夹带配额、对象或时区修改。"""
    e = evidence(confirmation)
    data = old.data
    require(data['schedule'].get('kind', 'monthly-calendar') == 'monthly-calendar', 'ADVANCE_MONTHLY_ONLY')
    local = utc(e['new_boundary_utc'], 'ADVANCE_NEW_BOUNDARY').astimezone(ZoneInfo(data['schedule']['timezone']))
    data['revision'] += 1
    data['schedule']['time'] = local.strftime('%H:%M:%S')
    data['schedule']['first_boundary_utc'] = e['new_boundary_utc']
    return parse_config(canonical(data))


def validate_change(old, new, old_next, authorization):
    fields(authorization, 'evidence old_config_sha256 new_config_sha256 confirmed_at_utc', 'ADVANCE_AUTHORIZATION_FIELDS')
    e = evidence(authorization['evidence'])
    require(e['task_id'] == old.data['task_id'] and e['expected_revision'] == old.data['revision'], 'ADVANCE_OWNER_OR_REVISION')
    require(authorization['old_config_sha256'] == old.fingerprint
            and authorization['new_config_sha256'] == new.fingerprint, 'ADVANCE_CONFIG_BINDING')
    require(utc(e['old_boundary_utc'], 'ADVANCE_OLD_BOUNDARY') == old_next, 'ADVANCE_OLD_BOUNDARY_CHANGED')
    require(candidate(old, e).data == new.data, 'ADVANCE_SCHEDULE_ONLY')
    target = utc(e['new_boundary_utc'], 'ADVANCE_NEW_BOUNDARY')
    zone = ZoneInfo(old.data['schedule']['timezone'])
    require(target < old_next and target.astimezone(zone).date() == old_next.astimezone(zone).date(),
            'ADVANCE_SAME_DATE_EARLIER_REQUIRED')
    confirmed = utc(authorization['confirmed_at_utc'], 'ADVANCE_CONFIRMED_AT')
    require(target > confirmed + timedelta(seconds=MAINTENANCE_SECONDS), 'ADVANCE_NOT_FUTURE')
    return target


def history_guard(control, period, target):
    require(not control.unresolved() and period not in control.ledgers, 'ADVANCE_PERIOD_OCCUPIED')
    boundaries = [utc(s['boundary_utc'], 'ADVANCE_HISTORY') for s in control.ledgers.values()]
    if control.legacy_import:
        boundaries += [utc(s['boundary_utc'], 'ADVANCE_IMPORTED_HISTORY')
                       for s in control.legacy_import['history'].get('records', [])]
    require(all(target > b for b in boundaries), 'ADVANCE_REUSES_HISTORY')
    # 人工处置/漏期跳过的下界不能被后续普通修订再包装成商家提前授权。
    floors = [utc(t['effective_boundary_utc'], 'ADVANCE_HISTORY_FLOOR') for t in control.transitions
              if t['next_period_id'] == period and t['reason'] in ('resume-skip', 'resolve-future')]
    require(all(target >= b for b in floors), 'ADVANCE_HISTORY_FLOOR')


def authorize(control, new, confirmation, now):
    period, old_next = control.next_authorization()
    authorization = {'evidence': evidence(confirmation), 'old_config_sha256': control.config.fingerprint,
                     'new_config_sha256': new.fingerprint, 'confirmed_at_utc': stamp(now.replace(microsecond=0))}
    target = validate_change(control.config, new, old_next, authorization)
    history_guard(control, period, target)
    return authorization, target
