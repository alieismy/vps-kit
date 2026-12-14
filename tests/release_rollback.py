"""原包升级、同格式回滚与不兼容格式退出回归。系统和面板使用既有离线模型。"""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tests/traffic')]

from p2_support import ATTESTATIONS
from p3_support import TOKEN_A, harness
from support import config_data
from vps_kit.traffic.config import parse_config
from vps_kit.traffic.contracts import ContractError, canonical, digest
from vps_kit.traffic.control import Control
from vps_kit.traffic.deploy_files import CURRENT, TOKEN
from vps_kit.traffic.execution import execute
from vps_kit.traffic.maintenance import Maintenance
from vps_kit.traffic.calendar import anchor_from_local, stamp
from vps_kit.traffic.package import build, sha, verify

# 独立取得的原始发布物。旧代码来自这些原字节，不改标签或重打旧包。
# https://github.com/alieismy/vps-kit/releases/tag/v0.5.0a2
A2_SHA256 = 'b091d9f1ef7db47142efcbd37a81e42865682d5fd1e39e049f5b97e588c6445f'
# VMISS Core 留存的 a5 本地候选，未作为 GitHub Release 发布。
A5_SHA256 = '5f7240cd7d25308107591dcbf3267790fb3f1bf411b434db257e9c95d0f22466'
# https://github.com/alieismy/vps-kit/releases/tag/v0.5.0a6
A6_SHA256 = 'f426ecf4cc605947f48989d0185ae1985223b53eb8a64757cf3b28f285209bcf'
# D1.1 提交候选同为 a7，仅支持至 fixed-days/v1。
A7_INITIAL_SHA256 = 'b9c58a4625b624f1c03444182bdcb4ea77cc0ba9ecd64788befc4c3e43e4e127'
# 带 schedule-advance/v1 的 VMISS 历史 a7，不能用其他同版本构建替代。
A7_SHA256 = '43289a5fa0cabf3bf2812f4f6df7bf82430edc925a78e7329456e1897be6b318'


def offline_only(event, args):
    if event in ('socket.connect', 'socket.bind', 'socket.getaddrinfo',
                 'socket.gethostbyaddr', 'socket.gethostbyname'):
        raise AssertionError('回退回归禁止网络访问')


sys.addaudithook(offline_only)

OLD_READER = r'''
import json, sys
from pathlib import Path
payload = json.loads(sys.stdin.read())
sys.path[:0] = [payload['old_src'], payload['old_test_support']]

def offline_only(event, args):
    if event.startswith('socket.') or event == 'subprocess.Popen':
        raise AssertionError('旧版本读取进程禁止网络和子进程')
sys.addaudithook(offline_only)
import vps_kit
assert vps_kit.__version__ == payload['old_version']
assert Path(vps_kit.__file__).resolve().is_relative_to(Path(payload['old_src']).resolve())
from vps_kit.traffic.package import verify, sha, inspect_manifest
from vps_kit.traffic.config import parse_config
from vps_kit.traffic.contracts import ContractError, canonical, digest
from vps_kit.traffic.control import Control
from vps_kit.traffic.journal import Journal, JournalView
from p2_support import ModelFiles, ModelLock

def rejected(action):
    try:
        action()
    except ContractError as error:
        return error.code
    raise AssertionError('真实旧程序意外接受新能力')

# 正向对照：真实旧程序仍能验证自身原包和升级前真实生成的旧格式历史。
old_raw = Path(payload['old_package']).read_bytes()
old_manifest, _ = verify(old_raw, payload['old_sha256'])
before = Control(JournalView(tuple(payload['baseline_events']), payload['baseline_head']))
assert digest(before.ledgers) == payload['ledgers_sha256']
assert before.config.fingerprint == payload['baseline_config_sha256']
assert len(before.ledgers) == payload['completed_periods']
assert all(s['completed_at'] for s in before.ledgers.values())

# 保留原白名单拒绝分支：使用旧包自身manifest避免被能力错误提前拦截。
bad = dict(old_manifest, files=dict(old_manifest['files']))
bad['files']['examples/3.11.0.json'] = next(iter(bad['files'].values()))
assert rejected(lambda: inspect_manifest(bad)) == 'PACKAGE_PATH'

raw = Path(payload['new_package']).read_bytes()
root = Path(payload['model'])
journal = Journal(root / 'control', root / 'lock', files=ModelFiles(root), lock=ModelLock())
if old_manifest['contracts'] == payload['new_manifest']['contracts']:
    current, _ = verify(raw, sha(raw))
    assert current == payload['new_manifest']
    inspect_manifest(current)
    upgraded = Control(JournalView(tuple(payload['upgraded_events']), payload['upgraded_head']))
    restored = Control(journal.load())
    for control, manifest in ((upgraded, current), (restored, old_manifest)):
        assert control.owner['program_sha256'] == manifest['program_sha256']
        assert control.config.fingerprint == before.config.fingerprint
        assert control.ledgers == before.ledgers and control.formats == before.formats
        assert control.transitions == before.transitions and control.next_authorization() == before.next_authorization()
    print(json.dumps({'old_version': vps_kit.__version__, 'own_package_and_old_history': 'PASS',
                      'original_path_rejected': True, 'new_package_and_history': 'PASS',
                      'restored_disk_history': 'PASS'}))
    sys.exit(0)

package_code = rejected(lambda: verify(raw, sha(raw)))
manifest_code = rejected(lambda: inspect_manifest(payload['new_manifest']))
assert package_code == manifest_code == 'PACKAGE_CONTRACTS'
if 'config/v3' in old_manifest['contracts']:
    assert parse_config(canonical(payload['v3_config'])).data == payload['v3_config']
    v3_code = None
else:
    v3_code = rejected(lambda: parse_config(canonical(payload['v3_config'])))
    assert v3_code == 'CONFIG_SCHEMA'

# 分别检查直接控制重放和磁盘journal读取；不借用新解析器模拟旧拒绝。
control_code = rejected(lambda: Control(JournalView(tuple(payload['current_events']), payload['current_head'])))
journal_code = rejected(lambda: Control(journal.load()))
print(json.dumps({'old_version': vps_kit.__version__, 'own_package_and_old_history': 'PASS',
                  'original_path_rejected': True, 'new_package_rejection': package_code,
                  'new_manifest_rejection': manifest_code, 'v3_config_rejection': v3_code,
                  'v3_config_supported': v3_code is None,
                  'new_control_history_rejection': control_code, 'new_disk_history_rejection': journal_code}))
'''


def fingerprints(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob('*') if p.is_file()}


def old_reader(root, old_files, payload, model):
    old_root = root / 'old-code'
    for name, raw in old_files.items():
        if (name.startswith('src/vps_kit/') or name.startswith('tests/traffic/')) and name.endswith('.py'):
            path = old_root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
    payload.update(old_src=str(old_root / 'src'), old_test_support=str(old_root / 'tests/traffic'))
    before = fingerprints(model)
    child = subprocess.run([sys.executable, '-I', '-B', '-c', OLD_READER],
                           input=json.dumps(payload), text=True, capture_output=True, timeout=60)
    if child.returncode:
        raise AssertionError(child.stderr)
    assert fingerprints(model) == before
    return json.loads(child.stdout)


def verify_old_release(root, old_path, expected, version, new_path, new_raw, new_manifest):
    old_raw = old_path.read_bytes()
    old_manifest, old_files = verify(old_raw, expected)
    assert old_manifest['version'] == version and new_manifest['version'] != version
    root.mkdir()
    model = root / 'file-exit'
    model.mkdir()
    cfg = parse_config(canonical(config_data('3.10.2')))
    cfg, fs, clock, journal, backend, deployment = harness(model, cfg)
    plan = deployment.plan('install', cfg, old_raw, expected, TOKEN_A, 'enabled', ATTESTATIONS)
    deployment.apply(plan, old_raw, TOKEN_A)
    clock.set('2027-01-22T20:44:26Z')
    execute(journal, lambda _: backend.panel, backend.new_system, clock)
    baseline = journal.load()
    ledgers = copy.deepcopy(Control(baseline).ledgers)
    assert ledgers
    original_deploy_events = deployment.log.read()[0].events
    posts = list(backend.panel.writes)
    clock.set('2027-01-23T12:00:00Z')
    plan = deployment.plan('upgrade', cfg, new_raw, sha(new_raw), None, 'paused', ATTESTATIONS)
    deployment.apply(plan, new_raw)
    after_upgrade = journal.load()
    assert Control(after_upgrade).formats[-1]['to_contracts'] == new_manifest['contracts']
    result = deployment.rollback(plan['operation_id'], cfg.data['task_id'])
    assert result['result'] == 'FILES_RESTORED_AUTOMATION_PAUSED'
    assert result['incompatible_format_file_exit'] is True
    assert deployment.log.read()[2]['active_release'] is None
    assert backend.new_system.timer == 'paused' and backend.panel.writes == posts
    assert journal.load().head == after_upgrade.head
    assert Control(journal.load()).ledgers == ledgers
    assert journal.load().events[:len(baseline.events)] == baseline.events
    assert deployment.log.read()[0].events[:len(original_deploy_events)] == original_deploy_events
    try:
        deployment.guard(cfg)
    except ContractError as error:
        assert error.code == 'DEPLOY_RELEASE_NOT_ACTIVE'
    else:
        raise AssertionError('文件退出后不得恢复普通运行')

    data = cfg.data
    data['schema_version'] = 'vps-kit.traffic.config/v3'
    data['schedule'] = {'kind': 'fixed-interval', 'interval_seconds': 7 * 86400,
                        'anchor_utc': '2027-03-01T15:44:25Z', 'timezone': 'America/Toronto',
                        'first_boundary_utc': '2027-03-01T15:44:25Z'}
    v3 = parse_config(canonical(data))
    payload = {'old_package': str(old_path.absolute()), 'old_sha256': expected, 'old_version': version,
               'completed_periods': 1,
               'new_package': str(new_path), 'new_manifest': new_manifest, 'model': str(model),
               'baseline_events': baseline.events, 'baseline_head': baseline.head,
               'baseline_config_sha256': cfg.fingerprint, 'ledgers_sha256': digest(ledgers),
               'current_events': journal.load().events, 'current_head': journal.load().head, 'v3_config': v3.data}
    child_result = old_reader(root, old_files, payload, model)
    return {'previous_version': version, 'previous_sha256': expected, 'old_reader': child_result,
            'file_exit': 'PASS', 'timer': 'paused', 'active_release': None,
            'old_ledgers_preserved': True, 'control_history_preserved': True,
            'deployment_history_preserved': True, 'extra_panel_posts': 0, 'old_reads_changed_files': False}


def seed_usage(panel):
    # 模拟新周期已使用的流量，管理事务不能清零或恢复成旧快照。
    for response in panel.responses.values():
        obj = response.get('obj')
        if isinstance(obj, list):
            for row in obj:
                if 'up' in row:
                    row.update(up=123, down=456)
        elif isinstance(obj, dict) and 'up' in obj:
            obj.update(up=23, down=45)
    return copy.deepcopy(panel.responses)


def verify_schedule_advance(root, old_path, expected, new_path, new_raw, new_manifest,
                            instance, old_time, completed_periods):
    """旧包与旧读取器使用原始字节，在本地模型中覆盖首期和已有账本两种升级起点。"""
    old_raw = old_path.read_bytes()
    old_manifest, old_files = verify(old_raw, expected)
    root.mkdir()
    model = root / 'advance'
    model.mkdir()
    data = config_data('3.11.0')
    data['schedule']['time'] = old_time
    first_date = '2026-10-22' if completed_periods else '2026-11-22'
    data['schedule']['first_boundary_utc'] = anchor_from_local(first_date + ' ' + old_time, 'America/Toronto')
    cfg = parse_config(canonical(data))
    cfg, fs, clock, journal, backend, deployment = harness(model, cfg)
    clock.set('2026-10-20T12:00:00Z')
    initial = deployment.plan('install', cfg, old_raw, expected, TOKEN_A, 'enabled', ATTESTATIONS)
    deployment.apply(initial, old_raw, TOKEN_A)
    if completed_periods:
        clock.set(cfg.data['schedule']['first_boundary_utc'])
        execute(journal, lambda _: backend.panel, backend.new_system, clock)
    clock.set('2026-11-07T12:00:00Z')
    usage = seed_usage(backend.panel)
    credential_image = fs.image(TOKEN)
    baseline = journal.load()
    ledgers = copy.deepcopy(Control(baseline).ledgers)
    prefix = fingerprints(journal.root / 'records')
    posts = list(backend.panel.writes)
    upgrade = deployment.plan('upgrade', cfg, new_raw, sha(new_raw), None, 'paused', ATTESTATIONS)
    deployment.apply(upgrade, new_raw)
    control = Control(journal.load())
    old_due = stamp(control.next_authorization()[1])
    proof = {'schema': 'vps-kit.traffic.advance-evidence/v1', 'task_id': cfg.data['task_id'],
             'expected_revision': cfg.data['revision'], 'old_boundary_utc': old_due,
             'new_boundary_utc': '2026-11-22T05:00:00Z', 'provider_schedule_confirmed': True,
             'reason': 'SYNTHETIC provider midnight change'}
    manager = Maintenance(journal, backend.new_system, lambda _: backend.panel, clock)
    plan = manager.advance_plan(proof, ATTESTATIONS)
    manager.prepare(plan)
    manager.apply(plan)
    control = Control(journal.load())
    assert control.config.data['task_id'] == cfg.data['task_id'] and control.config.data['revision'] == 2
    assert control.next_authorization()[0] == completed_periods + 1
    assert stamp(control.next_authorization()[1]) == proof['new_boundary_utc']
    assert control.ledgers == ledgers and backend.panel.responses == usage and backend.panel.writes == posts
    assert fs.image(TOKEN) == credential_image
    assert journal.load().events[:len(baseline.events)] == baseline.events
    after = fingerprints(journal.root / 'records')
    assert all(after[name] == value for name, value in prefix.items())
    head, images = journal.load().head, {p: fs.image(p) for p in upgrade['before']}
    try:
        deployment.rollback(upgrade['operation_id'], cfg.data['task_id'])
    except ContractError as error:
        assert error.code == 'ROLLBACK_CONFIG_CHANGED'
    else:
        raise AssertionError('配置修订后不得恢复旧程序文件')
    assert journal.load().head == head and images == {p: fs.image(p) for p in images}
    assert backend.new_system.timer == 'paused'
    v3 = cfg.data
    v3['schema_version'] = 'vps-kit.traffic.config/v3'
    payload = {'old_package': str(old_path.absolute()), 'old_sha256': expected, 'old_version': old_manifest['version'],
               'completed_periods': completed_periods,
               'new_package': str(new_path), 'new_manifest': new_manifest, 'model': str(model),
               'baseline_events': baseline.events, 'baseline_head': baseline.head,
               'baseline_config_sha256': cfg.fingerprint, 'ledgers_sha256': digest(ledgers),
               'current_events': journal.load().events, 'current_head': journal.load().head, 'v3_config': v3}
    child_result = old_reader(root, old_files, payload, model)
    manager.resume()
    clock.set(proof['new_boundary_utc'])
    execute(journal, lambda _: backend.panel, backend.new_system, clock)
    after_posts = list(backend.panel.writes)
    assert len(after_posts) > len(posts)
    clock.set(old_due)
    assert execute(journal, lambda _: backend.panel, backend.new_system, clock)['result'] == 'NOT_DUE'
    assert backend.panel.writes == after_posts
    assert stamp(Control(journal.load()).next_authorization()[1]) == '2026-12-22T05:00:00Z'
    return {'instance': instance, 'previous_version': old_manifest['version'], 'completed_periods': completed_periods,
            'old_authorized_boundary_utc': old_due,
            'new_boundary_utc': proof['new_boundary_utc'], 'task_and_usage_preserved': True,
            'history_bytes_preserved': True, 'management_extra_posts': 0,
            'old_time_duplicate_reset': False, 'old_reader': child_result,
            'rollback_after_revision': 'ROLLBACK_CONFIG_CHANGED', 'evidence': 'LOCAL_MODEL_WITH_REAL_OLD_CODE'}


def verify_a7_upgrade(root, old_path, new_path, new_raw, new_manifest):
    """保留已提前的月历、已完成周期和本期用量，升级后不再生成提前计划。"""
    old_raw = old_path.read_bytes()
    old_manifest, old_files = verify(old_raw, A7_SHA256)
    assert old_manifest['version'] != new_manifest['version']
    assert old_manifest['contracts'] == new_manifest['contracts']
    model = root / 'same-format'
    model.mkdir(parents=True)
    data = config_data('3.11.0')
    data['schedule']['first_boundary_utc'] = '2026-11-22T20:44:25Z'
    cfg, fs, clock, journal, backend, deployment = harness(model, parse_config(canonical(data)))
    clock.set('2026-11-07T12:00:00Z')
    initial = deployment.plan('install', cfg, old_raw, A7_SHA256, TOKEN_A, 'enabled', ATTESTATIONS)
    deployment.apply(initial, old_raw, TOKEN_A)
    manager = Maintenance(journal, backend.new_system, lambda _: backend.panel, clock)
    proof = {'schema': 'vps-kit.traffic.advance-evidence/v1', 'task_id': cfg.data['task_id'],
             'expected_revision': 1, 'old_boundary_utc': data['schedule']['first_boundary_utc'],
             'new_boundary_utc': '2026-11-22T05:00:00Z', 'provider_schedule_confirmed': True,
             'reason': 'SYNTHETIC provider midnight change'}
    advance = manager.advance_plan(proof, ATTESTATIONS)
    manager.prepare(advance)
    manager.apply(advance)
    manager.resume()
    clock.set(proof['new_boundary_utc'])
    assert execute(journal, lambda _: backend.panel, backend.new_system, clock)['result'] == 'COMPLETED'
    clock.set('2026-11-23T12:00:00Z')
    baseline = journal.load()
    before = Control(baseline)
    cfg = before.config
    period, due = before.next_authorization()
    assert cfg.data['revision'] == 2 and (period, stamp(due)) == (2, '2026-12-22T05:00:00Z')
    assert len(before.ledgers) == 1 and before.owner['program_sha256'] == old_manifest['program_sha256']
    usage, posts = seed_usage(backend.panel), list(backend.panel.writes)
    token = fs.image(TOKEN)
    prefix = fingerprints(journal.root / 'records')
    original_deploy = deployment.log.read()[0]
    try:
        deployment.plan('upgrade', cfg, old_raw, A7_SHA256, None, 'paused', ATTESTATIONS)
    except ContractError as error:
        assert error.code == 'DEPLOY_RELEASE_ALREADY_ACTIVE'
    else:
        raise AssertionError('不得覆盖同版本发行目录')
    assert journal.load() == baseline and deployment.log.read()[0] == original_deploy

    def check_release(manifest, previous, previous_deploy):
        deployment.guard(cfg)
        view = journal.load()
        control = Control(view)
        deployed, _, latest = deployment.log.read()
        assert latest['active_release'] == manifest
        assert fs.image(CURRENT) == {'kind': 'link', 'target': 'releases/' + manifest['version']}
        assert control.owner['program_sha256'] == manifest['program_sha256']
        assert control.config.fingerprint == cfg.fingerprint and control.next_authorization() == (period, due)
        assert control.ledgers == before.ledgers and control.transitions == before.transitions
        assert control.formats == before.formats and view.events[:len(previous.events)] == previous.events
        assert deployed.events[:len(previous_deploy.events)] == previous_deploy.events
        assert backend.new_system.timer == 'paused' and fs.image(TOKEN) == token
        assert backend.panel.responses == usage and backend.panel.writes == posts
        return view, deployed

    plan = deployment.plan('upgrade', cfg, new_raw, sha(new_raw), None, 'paused', ATTESTATIONS)
    deployment.apply(plan, new_raw)
    upgraded, upgraded_deploy = check_release(new_manifest, baseline, original_deploy)
    result = deployment.rollback(plan['operation_id'], cfg.data['task_id'])
    assert result['result'] == 'FILES_RESTORED_AUTOMATION_PAUSED'
    assert result['incompatible_format_file_exit'] is False
    check_release(old_manifest, upgraded, upgraded_deploy)
    after = fingerprints(journal.root / 'records')
    assert all(after[name] == value for name, value in prefix.items())
    payload = {'old_package': str(old_path.absolute()), 'old_sha256': A7_SHA256,
               'old_version': old_manifest['version'], 'completed_periods': 1,
               'new_package': str(new_path), 'new_manifest': new_manifest, 'model': str(model),
               'baseline_events': baseline.events, 'baseline_head': baseline.head,
               'baseline_config_sha256': cfg.fingerprint, 'ledgers_sha256': digest(before.ledgers),
               'upgraded_events': upgraded.events, 'upgraded_head': upgraded.head}
    return {'previous_version': old_manifest['version'], 'previous_sha256': A7_SHA256,
            'old_reader': old_reader(root, old_files, payload, model), 'same_version_rejected': True,
            'upgrade_and_rollback': 'PASS', 'restored_release': old_manifest['version'], 'timer': 'paused',
            'revision': cfg.data['revision'], 'next_period_id': period, 'next_authorized_boundary_utc': stamp(due),
            'history_bytes_preserved': True, 'task_usage_and_credential_preserved': True, 'extra_panel_posts': 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--previous-package', type=Path, required=True,
                        help='原版v0.5.0a2.zip，按固定已知摘要校验；不自动下载')
    parser.add_argument('--previous-a6-package', type=Path,
                        help='可选原版v0.5.0a6.zip，按固定已知摘要校验；不自动下载')
    parser.add_argument('--previous-a5-package', type=Path,
                        help='可选原始 a5 本地候选 ZIP，验证 VMISS Core 首期和已有账本升级')
    parser.add_argument('--previous-a7-package', type=Path,
                        help='可选 VMISS 历史 a7 原包，验证同格式升级和暂停回滚')
    parser.add_argument('--previous-initial-a7-package', type=Path,
                        help='可选 D1.1 提交候选 a7，验证仅支持到 fixed-days/v1 时的文件退出')
    args = parser.parse_args()
    releases = [('0.5.0a2', args.previous_package, A2_SHA256)]
    if args.previous_a6_package:
        releases.append(('0.5.0a6', args.previous_a6_package, A6_SHA256))
    if args.previous_a5_package:
        releases.append(('0.5.0a5', args.previous_a5_package, A5_SHA256))
    if args.previous_initial_a7_package:
        releases.append(('0.5.0a7', args.previous_initial_a7_package, A7_INITIAL_SHA256))
    # 在构建或产生模型之前验证所有旧原包，错误原包不能部分通过。
    compatible = [('0.5.0a7', args.previous_a7_package, A7_SHA256)] if args.previous_a7_package else []
    for version, path, expected in releases + compatible:
        manifest, _ = verify(path.read_bytes(), expected)
        assert manifest['version'] == version
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        new_path = root / 'new-capabilities.zip'
        build(ROOT, new_path)
        new_raw = new_path.read_bytes()
        new_manifest, _ = verify(new_raw, sha(new_raw))
        results = [verify_old_release(root / version, path, expected, version, new_path, new_raw, new_manifest)
                   for version, path, expected in releases]
        advances = ([verify_schedule_advance(root / instance, args.previous_a6_package, A6_SHA256,
                                             new_path, new_raw, new_manifest, instance, old_time, 1)
                     for instance, old_time in (('Basic', '15:44:25'), ('Core', '17:41:14'))]
                    if args.previous_a6_package else [])
        core_advances = ([verify_schedule_advance(root / f'Core-a5-{count}', args.previous_a5_package, A5_SHA256,
                                                  new_path, new_raw, new_manifest, 'Core', '17:41:14', count)
                          for count in (0, 1)] if args.previous_a5_package else [])
        a7 = (verify_a7_upgrade(root / 'a7', args.previous_a7_package, new_path, new_raw, new_manifest)
              if args.previous_a7_package else 'NOT_PROVIDED')
        print(json.dumps({'result': 'RELEASE_ROLLBACK_PASS', 'new_version': new_manifest['version'],
                          'new_package_sha256': sha(new_raw), 'previous_releases': results,
                          'a7_upgrade_rollback': a7,
                          'a6_old_reader': 'TESTED' if args.previous_a6_package else 'NOT_PROVIDED',
                          'a6_schedule_advance': advances, 'a5_schedule_advance': core_advances,
                          'evidence': 'LOCAL_MODEL_WITH_REAL_OLD_CODE',
                          'linux_systemd_panel_integration': 'NOT_TESTED',
                          'normal_old_runtime_after_new_format': 'REJECTED_AS_REQUIRED'}))


if __name__ == '__main__':
    main()
