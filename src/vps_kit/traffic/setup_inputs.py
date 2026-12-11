"""三阶段业务请求边界；不读凭据、系统或网络，不修改活动配置。"""
from copy import deepcopy
from decimal import Decimal, localcontext
import re
import uuid

from .calendar import anchor_from_local, rule
from .config import panel_url, parse_config
from .contracts import MAX_INT, canonical, fields, integer, require

REQUEST_SCHEMA = 'vps-kit.traffic.setup-request/v1'


def parse_request(value, version):
    fields(value, 'schema panel_url connect_address allow_loopback_http inbound_id provider '
           'quota_selection schedule inbound_policy client_policies activation attestations boundary_confirmed',
           'PREFLIGHT_INPUT_INVALID')
    require(value['schema'] == REQUEST_SCHEMA, 'PREFLIGHT_INPUT_INVALID')
    panel_url(connection(value, version))
    integer(value['inbound_id'], 'PREFLIGHT_INBOUND_ID', 1)
    provider = fields(value['provider'], 'amount unit reserve_percent unit_confirmed', 'PREFLIGHT_PROVIDER')
    require(provider['unit_confirmed'] is True and value['boundary_confirmed'] is True, 'PREFLIGHT_CONFIRMATION_REQUIRED')
    budget(provider)
    require(value['quota_selection'] in ('calculated', 'keep-current-lower'), 'PREFLIGHT_QUOTA_SELECTION')
    schedule = value['schedule']
    require(type(schedule) is dict, 'PREFLIGHT_SCHEDULE')
    if schedule.get('kind') == 'monthly-calendar':
        fields(schedule, 'kind day time timezone short_month first_boundary_utc', 'PREFLIGHT_SCHEDULE')
    else:
        fields(schedule, 'kind interval_days anchor_local timezone first_boundary_utc', 'PREFLIGHT_SCHEDULE')
        require(schedule['kind'] == 'fixed-interval', 'PREFLIGHT_SCHEDULE')
        integer(schedule['interval_days'], 'CONFIG_INTERVAL', 1, MAX_INT // 86400)
    require(value['inbound_policy'] in ('stop', 'quota-recovery'), 'CONFIG_INBOUND_POLICY')
    clients = value['client_policies']
    require(type(clients) is list and 1 <= len(clients) <= 16, 'CONFIG_CLIENT_COUNT')
    for client in clients:
        fields(client, 'record_id policy', 'PREFLIGHT_CLIENT_POLICY')
        integer(client['record_id'], 'CONFIG_CLIENT_ID', 1)
        require(client['policy'] in ('stop', 'quota-recovery', 'hold'), 'CONFIG_CLIENT_POLICY')
    require(len({c['record_id'] for c in clients}) == len(clients), 'CONFIG_CLIENT_DUPLICATE')
    require(value['activation'] in ('paused', 'enabled'), 'PREFLIGHT_ACTIVATION')
    fields(value['attestations'], 'admin_scope local_accounting other_reset_jobs_absent', 'PREFLIGHT_ATTESTATIONS')
    require(all(v is True for v in value['attestations'].values()), 'PREFLIGHT_ATTESTATIONS')
    return deepcopy(value)


def connection(request, version):
    return {'version': version, 'url': request['panel_url'], 'connect_address': request['connect_address'],
            'allow_loopback_http': request['allow_loopback_http']}


def budget(provider, other_reserved=0):
    amount = provider.get('amount')
    require(type(amount) is str and re.fullmatch(r'[1-9]\d{0,12}(?:\.\d{1,9})?', amount), 'CONFIG_PROVIDER_AMOUNT')
    require(provider.get('unit') in ('GB', 'GiB'), 'CONFIG_PROVIDER_UNIT')
    reserve = integer(provider.get('reserve_percent'), 'CONFIG_RESERVE', 0, 90)
    integer(other_reserved, 'CONFIG_OTHER_RESERVE')
    with localcontext() as context:
        context.prec = 50
        count = Decimal(amount) * (10**9 if provider['unit'] == 'GB' else 2**30)
        require(count == int(count) and 0 < count <= MAX_INT, 'CONFIG_PROVIDER_BYTES')
        available = count * (100 - reserve) / 100 - other_reserved
        cap = int(available // 2)
        require(available > 0 and cap >= 1, 'CONFIG_BUDGET')
    return cap


def quota_units(byte_count):
    """仅作精确显示，不将面板单位显示值反向写入bytes或声称可直接提交UI。"""
    with localcontext() as context:
        context.prec = 50
        return {unit: format(Decimal(byte_count) / divisor, 'f')
                for unit, divisor in (('GB', 10**9), ('GiB', 2**30))}


def schedule_from_request(value, old=None):
    schedule = deepcopy(value)
    if schedule['kind'] == 'fixed-interval':
        schedule['anchor_utc'] = anchor_from_local(schedule.pop('anchor_local'), schedule['timezone'])
        schedule['interval_seconds'] = schedule.pop('interval_days') * 86400
    schema = 'vps-kit.traffic.config/v2'
    if schedule['kind'] == 'fixed-interval' and schedule['interval_seconds'] != 2592000:
        schema = 'vps-kit.traffic.config/v3'
    elif old and old.data['schema_version'].endswith('/v1') and schedule['kind'] == 'monthly-calendar':
        schema = 'vps-kit.traffic.config/v1'
        schedule.pop('kind')
    if old and rule(old.data['schedule']) == rule(schedule):
        require(schedule['first_boundary_utc'] == old.data['schedule']['first_boundary_utc'], 'SWITCH_FIRST_BOUNDARY_CHANGED')
    return schema, schedule


def candidate_config(request, inventory, host_id, version, old=None):
    """发现结果只提供身份；最终配置还须经parse_config和原有严格observe。"""
    request = parse_request(request, version)
    panel = connection(request, version)
    if old:
        require(panel == old.data['panel'] and request['inbound_id'] == old.data['inbound']['id'], 'OWNER_BINDING_CHANGED')
    inbound, clients = deepcopy(inventory['inbound']), deepcopy(inventory['clients'])
    require(inbound['id'] == request['inbound_id'], 'PREFLIGHT_INBOUND_ID')
    policies = {c['record_id']: c['policy'] for c in request['client_policies']}
    require(set(policies) == {c['record_id'] for c in clients}, 'API_CLIENT_SET')
    for client in clients:
        client['policy'] = policies[client['record_id']]
    inbound['policy'] = request['inbound_policy']
    prior = old.data['provider'] if old else None
    other = prior['other_reserved_bytes'] if prior else 0
    calculated = budget(request['provider'], other)
    actual = inbound['quota_bytes']
    require(0 < actual <= calculated, 'PANEL_ALIGNMENT_REQUIRED')
    require((actual == calculated and request['quota_selection'] == 'calculated') or
            (0 < actual < calculated and request['quota_selection'] == 'keep-current-lower'), 'PREFLIGHT_QUOTA_SELECTION')
    schema, schedule = schedule_from_request(request['schedule'], old)
    data = {'schema_version': schema, 'task_id': old.data['task_id'] if old else str(uuid.uuid4()),
            'revision': old.data['revision'] + 1 if old else 1, 'host_id_sha256': host_id,
            'panel_binding_id': old.data['panel_binding_id'] if old else str(uuid.uuid4()),
            'panel': panel, 'inbound': inbound, 'clients': clients, 'schedule': schedule,
            'provider': {k: request['provider'][k] for k in ('amount', 'unit', 'reserve_percent')}}
    data['provider'].update(model=prior['model'] if prior else 'proxy-duplex-2', other_reserved_bytes=other)
    cfg = parse_config(canonical(data))
    if old:
        require(cfg.object_fingerprint == old.object_fingerprint, 'OWNER_BINDING_CHANGED')
    return cfg, {'calculated_quota_bytes': calculated, 'actual_quota_bytes': actual,
                 'calculated_quota_units': quota_units(calculated), 'actual_quota_units': quota_units(actual),
                 'quota_selection': request['quota_selection'], 'current_cycle_alignment': 'UNVERIFIED'}


def same_business(old, candidate):
    before, after = old.data, candidate.data
    before.pop('revision'); after.pop('revision')
    return before == after
