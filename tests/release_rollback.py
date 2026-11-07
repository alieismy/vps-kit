"""真实旧发布包的D1.1能力拒绝与文件退出回归；系统和面板使用既有离线模型。"""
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
from vps_kit.traffic.execution import execute
from vps_kit.traffic.package import build, sha, verify

# 独立取得的原始发布物。旧代码来自这些原字节，不改标签或重打旧包。
# https://github.com/alieismy/vps-kit/releases/tag/v0.5.0a2
A2_SHA256 = 'b091d9f1ef7db47142efcbd37a81e42865682d5fd1e39e049f5b97e588c6445f'
# https://github.com/alieismy/vps-kit/releases/tag/v0.5.0a6
A6_SHA256 = 'f426ecf4cc605947f48989d0185ae1985223b53eb8a64757cf3b28f285209bcf'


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
assert before.ledgers and all(s['completed_at'] for s in before.ledgers.values())

# 保留原白名单拒绝分支：使用旧包自身manifest避免被能力错误提前拦截。
bad = dict(old_manifest, files=dict(old_manifest['files']))
bad['files']['examples/3.11.0.json'] = next(iter(bad['files'].values()))
assert rejected(lambda: inspect_manifest(bad)) == 'PACKAGE_PATH'

raw = Path(payload['new_package']).read_bytes()
package_code = rejected(lambda: verify(raw, sha(raw)))
manifest_code = rejected(lambda: inspect_manifest(payload['new_manifest']))
assert package_code == manifest_code == 'PACKAGE_CONTRACTS'
v3_code = rejected(lambda: parse_config(canonical(payload['v3_config'])))
assert v3_code == 'CONFIG_SCHEMA'

# 分别检查直接控制重放和磁盘journal读取；不借用新解析器模拟旧拒绝。
control_code = rejected(lambda: Control(JournalView(tuple(payload['current_events']), payload['current_head'])))
root = Path(payload['model'])
journal = Journal(root / 'control', root / 'lock', files=ModelFiles(root), lock=ModelLock())
journal_code = rejected(lambda: Control(journal.load()))
print(json.dumps({'old_version': vps_kit.__version__, 'own_package_and_old_history': 'PASS',
                  'original_path_rejected': True, 'new_package_rejection': package_code,
                  'new_manifest_rejection': manifest_code, 'v3_config_rejection': v3_code,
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
               'new_package': str(new_path), 'new_manifest': new_manifest, 'model': str(model),
               'baseline_events': baseline.events, 'baseline_head': baseline.head,
               'baseline_config_sha256': cfg.fingerprint, 'ledgers_sha256': digest(ledgers),
               'current_events': journal.load().events, 'current_head': journal.load().head, 'v3_config': v3.data}
    child_result = old_reader(root, old_files, payload, model)
    return {'previous_version': version, 'previous_sha256': expected, 'old_reader': child_result,
            'file_exit': 'PASS', 'timer': 'paused', 'active_release': None,
            'old_ledgers_preserved': True, 'control_history_preserved': True,
            'deployment_history_preserved': True, 'extra_panel_posts': 0, 'old_reads_changed_files': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--previous-package', type=Path, required=True,
                        help='原版v0.5.0a2.zip，按固定已知摘要校验；不自动下载')
    parser.add_argument('--previous-a6-package', type=Path,
                        help='可选原版v0.5.0a6.zip，按固定已知摘要校验；不自动下载')
    args = parser.parse_args()
    releases = [('0.5.0a2', args.previous_package, A2_SHA256)]
    if args.previous_a6_package:
        releases.append(('0.5.0a6', args.previous_a6_package, A6_SHA256))
    # 在构建或产生模型之前验证所有旧原包，错误原包不能部分通过。
    for version, path, expected in releases:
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
        print(json.dumps({'result': 'RELEASE_ROLLBACK_PASS', 'new_version': new_manifest['version'],
                          'new_package_sha256': sha(new_raw), 'previous_releases': results,
                          'a6_old_reader': 'TESTED' if args.previous_a6_package else 'NOT_PROVIDED',
                          'evidence': 'LOCAL_MODEL_WITH_REAL_OLD_CODE',
                          'linux_systemd_panel_integration': 'NOT_TESTED',
                          'normal_old_runtime_after_new_format': 'REJECTED_AS_REQUIRED'}))


if __name__ == '__main__':
    main()
