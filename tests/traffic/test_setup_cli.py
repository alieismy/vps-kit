"""三阶段CLI和真实P3计划集成；仅系统/权限/面板传输使用显式替身。"""
from contextlib import ExitStack, redirect_stdout
import copy
import io
import json
from pathlib import Path, PurePosixPath
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

from p3_support import harness, package, TOKEN_A
from test_setup_inputs import request_for
from test_traffic_menu import menu
from vps_kit.cli import main, parser
from vps_kit.traffic.contracts import ContractError, canonical, require
from vps_kit.traffic.control import Control
from vps_kit.traffic.maintenance import Maintenance
from vps_kit.traffic.package import sha, verify
from vps_kit.traffic.setup_workflow import apply_preflight_plan, make_preflight_plan
from vps_kit.traffic import setup_commands as setup


class CountReader:
    def __init__(self, panel):
        self.panel, self.attempts = panel, 0

    def get(self, endpoint, email=None):
        self.attempts += 1
        return self.panel.get(endpoint, email)


class SetupCliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.raw = package(Path(cls.tmp.name))
        cls.manifest = verify(cls.raw, sha(cls.raw))[0]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def cli(self, arguments):
        stream = io.StringIO()
        with redirect_stdout(stream): code = main(arguments)
        return code, json.loads(stream.getvalue())

    def test_apply_modes_require_matching_confirmation_and_preserve_legacy_dispatch(self):
        base = ['traffic', 'apply', '--local']
        with patch.object(setup, 'linux_root'), patch('vps_kit.traffic.commands.linux_root') as guard:
            for extra in (['--plan', 'p'], ['--plan', 'p', '--expect-preflight-sha256', 'a'*64],
                          ['--plan', 'p', '--preflight-plan', 'q'],
                          ['--plan', 'p', '--expect-sha256', 'a'*64, '--display-timezone', 'UTC']):
                code, report = self.cli(base + extra)
                self.assertEqual(code, 2)
                self.assertIn(report['code'], ('CLI_APPLY_MODES', 'CLI_ARGUMENTS'))
            guard.assert_not_called()
        with patch('vps_kit.traffic.commands.run', return_value={'result': 'OLD_APPLY'}) as old:
            self.assertEqual(self.cli(base + ['--plan', 'p', '--expect-sha256', 'a'*64])[1]['result'], 'OLD_APPLY')
            old.assert_called_once()

    def test_new_actions_require_local_and_hide_invalid_argument(self):
        for args in (['traffic', 'preflight', '--out', 'p'], ['traffic', 'verify'],
                     ['traffic', 'preflight', '--local', '--out', 'p', '--token', 'SYNTHETIC_SECRET']):
            code, report = self.cli(args)
            self.assertEqual(code, 2)
            self.assertNotIn('SYNTHETIC_SECRET', canonical(report))

    def test_managed_output_rejected_before_any_credential_or_api(self):
        with patch.object(setup, 'linux_root'), patch.object(setup, 'native_journal'), \
             patch.object(setup, 'context'), patch.object(setup, 'token_file', side_effect=AssertionError('credential read')), \
             patch.object(setup, 'LocalPanelReader', side_effect=AssertionError('API')):
            code, report = self.cli(['traffic', 'preflight', '--local', '--out', '/etc/vps-kit/traffic/plan.json'])
        self.assertEqual(code, 2)
        self.assertEqual(report['code'], 'CANDIDATE_MANAGED_PATH')

    def test_hidden_credential_failure_keeps_retention_diagnostic(self):
        def failure(args, deployment, effects):
            effects['credential_candidate_retained'] = True
            effects['credential_candidate_purpose'] = 'REUSE_FOR_PREFLIGHT_OR_INSTALL_REVIEW'
            raise ContractError('API_EMBEDDED_ENABLE')
        with patch.object(setup, 'linux_root'), patch.object(setup, 'native_journal'), patch.object(setup, 'context'), \
             patch.object(setup, 'preflight', side_effect=failure):
            code, report = self.cli(['traffic', 'preflight', '--local', '--out', '/root/plan'])
        self.assertEqual(code, 2)
        self.assertTrue(report['credential_candidate_retained'])
        self.assertEqual(report['code'], 'API_EMBEDDED_ENABLE')

    def modeled_preflight(self, deployment, cfg, backend, request, existing=False, via_cli=False, credential_out=False,
                          menu_answers=None):
        """Windows仅替换路径权限/主机/传输；候选、原生计划及外层摘要均用实际代码。"""
        captured = []
        argv = ['traffic', 'preflight', '--local', '--out', '/root/plan.json',
                                   '--request', '/root/request.json'] + ([] if existing else
                                  ['--package', '/root/package.zip', '--package-sha256', sha(self.raw),
                                   '--credential-out' if credential_out else '--token-file', '/root/token'])
        args = parser().parse_args(argv)
        real_uuid = uuid.uuid4
        pending = [uuid.UUID(cfg.data['task_id']), uuid.UUID(cfg.data['panel_binding_id'])]
        def identifier(): return pending.pop(0) if pending else real_uuid()
        def file_read(path, **kwargs):
            if str(path) == '/etc/machine-id': return b'0' * 32
            if str(path) == args.request: return canonical(request).encode()
            raise AssertionError('unexpected read')
        original_backend_reader = backend.reader
        backend.reader = lambda c, token: CountReader(original_backend_reader(c, token))
        with ExitStack() as stack:
            for name, value in (('planner_identity', self.manifest['program_sha256']), ('committed_or_detected_source', None),
                                ('package_bytes', self.raw), ('token_file', TOKEN_A), ('live_guard', {}),
                                ('command', cfg.data['panel']['version'])):
                stack.enter_context(patch.object(setup, name, return_value=value))
            stack.enter_context(patch.object(setup, 'read_status', return_value={'target_platform_match': True, 'ntp_synchronized': True,
                                                                              'units': [{'properties': {'ActiveState': 'active'}}]}))
            stack.enter_context(patch.object(setup, 'read_file', side_effect=file_read))
            stack.enter_context(patch.object(setup, 'output_path', side_effect=PurePosixPath))
            stack.enter_context(patch.object(setup, 'Path', side_effect=lambda p: SimpleNamespace(absolute=lambda: PurePosixPath(p))))
            stack.enter_context(patch.object(setup, 'save_plan', side_effect=lambda path, plan: captured.append(plan)))
            stack.enter_context(patch('vps_kit.traffic.setup_inputs.uuid.uuid4', side_effect=identifier))
            cls = stack.enter_context(patch.object(setup, 'LocalPanelReader', side_effect=lambda *a, **k: CountReader(backend.panel)))
            cls.for_discovery.side_effect = lambda *a, **k: CountReader(backend.panel)
            if via_cli or menu_answers is not None:
                stack.enter_context(patch.object(setup, 'linux_root'))
                stack.enter_context(patch.object(setup, 'native_journal', return_value=deployment.journal))
                stack.enter_context(patch.object(setup, 'context', return_value=deployment))
                report = self.cli(argv) if menu_answers is None else menu(*menu_answers)
            else:
                report = setup.preflight(args, deployment)
        backend.reader = original_backend_reader
        return report, captured

    def test_menu_install_confirm_verify_history_pause_and_resume_in_model(self):
        from vps_kit.traffic import commands
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            cfg, _, clock, journal, backend, deployment = harness(Path(tmp))
            task = cfg.data['task_id']
            answers = ('5', '1', '/root/plan', '/root/package.zip', sha(self.raw), '2', '/root/token',
                       cfg.data['panel']['url'], '', '7', '500', 'GiB', '0', 'yes', 'stop', 'stop',
                       'quota-recovery', 'monthly-calendar', 'America/Toronto', '22', '15:44:25',
                       cfg.data['schedule']['first_boundary_utc'], 'yes', '', 'yes', 'yes', 'yes')
            (code, report, text), plans = self.modeled_preflight(deployment, cfg, backend, None, menu_answers=answers)
            self.assertEqual((code, report['result']), (0, 'PREFLIGHT_READY'))
            self.assertEqual((len(plans), report['activation']), (1, 'paused'))
            self.assertEqual((report['next_period_id'], report['effective_boundary_utc']),
                             (1, cfg.data['schedule']['first_boundary_utc']))
            self.assertIn(plans[0]['sha256'], text)
            self.assertNotIn(TOKEN_A, text + str(report))
            self.assertFalse(journal.load().events or backend.new_system.calls or backend.panel.writes)

            manager = Maintenance(journal, backend.new_system, lambda _: backend.panel, clock)
            for name, value in (('linux_root', None), ('native_journal', journal), ('context', deployment),
                                ('planner_identity', self.manifest['program_sha256']), ('live_guard', {}),
                                ('read_file', canonical(plans[0]).encode()), ('verify_runtime', (deployment, manager))):
                stack.enter_context(patch.object(setup, name, return_value=value))
            create = stack.enter_context(patch.object(setup, 'bootstrap'))
            raw = stack.enter_context(patch.object(setup, 'package_bytes', return_value=self.raw))
            secret = stack.enter_context(patch.object(setup, 'token_file', return_value=TOKEN_A))
            apply = ('5', '3', '/root/plan')
            code, declined, text = menu(*apply, '')
            self.assertEqual((code, declined['code']), (2, 'PLAN_CONFIRMATION_REQUIRED'))
            self.assertIn(plans[0]['sha256'], text)
            self.assertIn(cfg.data['schedule']['first_boundary_utc'], text)
            self.assertIn(task, text)
            create.assert_not_called()
            raw.assert_not_called()
            secret.assert_not_called()
            self.assertFalse(journal.load().events or backend.new_system.calls)
            code, applied, _ = menu(*apply, 'yes')
            self.assertEqual((code, applied['result'], backend.new_system.timer), (0, 'APPLIED_PAUSED', 'paused'))
            head = journal.load().head
            self.assertEqual(menu(*apply, 'yes')[1]['result'], 'ALREADY_APPLIED')
            create.assert_called_once()
            raw.assert_called_once()
            secret.assert_called_once()
            code, verified, text = menu('3')
            self.assertEqual((code, verified['result'], verified['authorization_state']), (0, 'VERIFY_PASS', 'PAUSED'))
            for label in (task, 'America/Toronto', 'NOT_OBSERVED', 'UNVERIFIED', '仍暂停'):
                self.assertIn(label, text)
            self.assertNotIn(TOKEN_A, text + str(verified))
            self.assertEqual(journal.load().head, head)

            for name, value in (('linux_root', None), ('native_journal', journal), ('NativeSystem', backend.new_system),
                                ('NativeClock', clock), ('live_guard', {}), ('binding_guard', {}), ('token_file', TOKEN_A),
                                ('LocalPanelReader', backend.panel), ('ensure_runtime_directory', None)):
                stack.enter_context(patch.object(commands, name, return_value=value))
            stack.enter_context(patch('vps_kit.traffic.deploy_native.context', return_value=deployment))
            reads = len(backend.panel.reads)
            code, history, text = menu('4', task)
            self.assertEqual((code, history['periods'], len(backend.panel.reads)), (0, [], reads))
            self.assertEqual(journal.load().head, head)
            self.assertIn('账本共 0 期', text)
            self.assertEqual(menu('7', '2', task, 'resume')[1]['result'], 'RESUME_COMPLETE')
            self.assertEqual(backend.new_system.timer, 'waiting')
            self.assertEqual(menu('7', '1', task, 'pause')[1]['result'], 'PAUSE_COMPLETE')
            self.assertEqual(backend.new_system.timer, 'paused')
            head = journal.load().head
            clock.set('2027-01-23T12:00:00Z')
            code, blocked, _ = menu('7', '2', task, 'resume')
            self.assertEqual((code, blocked['code']), (2, 'MISSED_REQUIRES_EXPLICIT_SKIP'))
            self.assertEqual((journal.load().head, backend.new_system.timer, backend.panel.writes), (head, 'paused', []))

    def test_change_preview_uses_the_next_authorization_after_completed_period(self):
        from p2_support import ATTESTATIONS
        from vps_kit.traffic.execution import execute
        with tempfile.TemporaryDirectory() as tmp:
            cfg, _, clock, journal, backend, deployment = harness(Path(tmp))
            plan = deployment.plan('install', cfg, self.raw, sha(self.raw), TOKEN_A, 'enabled', ATTESTATIONS)
            deployment.apply(plan, self.raw, TOKEN_A)
            clock.set(cfg.data['schedule']['first_boundary_utc'])
            execute(journal, lambda _: backend.panel, backend.new_system, clock)
            clock.set('2027-01-23T12:00:00Z')
            head, posts = journal.load().head, list(backend.panel.writes)
            request = request_for(cfg)
            request['client_policies'][0]['policy'] = 'quota-recovery'
            report, plans = self.modeled_preflight(deployment, cfg, backend, request, existing=True)
            self.assertEqual(report['calendar']['first_allowed_utc'], '2027-01-22T20:44:25Z')
            self.assertEqual((report['next_period_id'], report['effective_boundary_utc']), (2, '2027-02-22T20:44:25Z'))
            self.assertEqual(report['effective_boundary_utc'], plans[0]['native_plan']['effective_boundary_utc'])
            self.assertEqual((journal.load().head, backend.panel.writes), (head, posts))

    def test_preflight_install_apply_nochange_and_explicit_resume_hint(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg, fs, clock, journal, backend, deployment = harness(Path(tmp))
            request = request_for(cfg)
            initial_head = journal.load().head
            report, plans = self.modeled_preflight(deployment, cfg, backend, request)
            self.assertEqual(report['result'], 'PREFLIGHT_READY')
            self.assertEqual(journal.load().head, initial_head)
            self.assertEqual(len(plans), 1)
            self.assertEqual(report['get_calls'], {'discovery': 5, 'old_contract': 0, 'strict': 5, 'native_plan': 5})
            self.assertEqual(backend.panel.writes, [])
            manager = Maintenance(journal, backend.new_system, lambda c: CountReader(backend.panel), clock)
            applied = apply_preflight_plan(plans[0], deployment, manager, planner_program_sha256=self.manifest['program_sha256'],
                                           package_raw=self.raw, credential=TOKEN_A)
            self.assertEqual(applied['result'], 'APPLIED_PAUSED')
            current = Control(journal.load()).config
            request = request_for(current); request['activation'] = 'enabled'
            head = journal.load().head
            report, plans = self.modeled_preflight(deployment, current, backend, request, existing=True)
            self.assertEqual(report['result'], 'PREFLIGHT_NO_CHANGE')
            self.assertEqual(report['next_action'], 'resume')
            self.assertEqual(report['get_calls'], {'discovery': 5, 'old_contract': 5, 'strict': 5, 'native_plan': 0})
            self.assertEqual(plans, [])
            self.assertEqual(journal.load().head, head)
            self.assertEqual(backend.new_system.timer, 'paused')
            self.assertEqual(backend.panel.writes, [])
            over_budget = copy.deepcopy(request)
            over_budget['provider']['amount'] = '1'
            (code, blocked), rejected = self.modeled_preflight(
                deployment, current, backend, over_budget, existing=True, via_cli=True)
            self.assertEqual((code, blocked['code']), (2, 'PANEL_ALIGNMENT_REQUIRED'))
            self.assertEqual(blocked['quota_alignment']['next_action'], 'P2_PREPARE_AND_ALIGN')
            self.assertEqual((rejected, journal.load().head, backend.new_system.timer), ([], head, 'paused'))
            request['activation'] = 'paused'
            request['schedule'] = {'kind': 'fixed-interval', 'interval_days': 7,
                                   'anchor_local': '2027-01-22T15:44:25', 'timezone': 'America/Toronto',
                                   'first_boundary_utc': '2027-01-22T20:44:25Z'}
            report, changes = self.modeled_preflight(deployment, current, backend, request, existing=True)
            self.assertEqual(report['workflow'], 'change')
            self.assertTrue(changes[0]['native_plan']['config']['schema_version'].endswith('/v3'))
            result = apply_preflight_plan(changes[0], deployment, manager,
                                          planner_program_sha256=self.manifest['program_sha256'])
            self.assertEqual(result['result'], 'APPLIED_PAUSED')
            self.assertEqual(Control(journal.load()).config.data['schedule']['interval_seconds'], 7 * 86400)
            self.assertEqual(backend.panel.writes, [])

    def test_failed_preflight_reports_completed_gets_without_plan_or_secret(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg, _, _, journal, backend, deployment = harness(Path(tmp))
            request = request_for(cfg)
            request['provider']['amount'] = '1'  # 发现后才知道实际入站额度超出预算。
            head = journal.load().head
            (code, report), plans = self.modeled_preflight(deployment, cfg, backend, request, via_cli=True)
            self.assertEqual((code, report['code']), (2, 'PANEL_ALIGNMENT_REQUIRED'))
            self.assertEqual(report['read_calls'], 5)
            self.assertEqual(report['get_calls'], {'discovery': 5, 'old_contract': 0, 'strict': 0, 'native_plan': 0})
            self.assertEqual(report['quota_alignment'], {
                'actual_quota_bytes': cfg.data['inbound']['quota_bytes'],
                'calculated_quota_bytes': 2**29,
                'next_action': 'ALIGN_PANEL_AND_PREFLIGHT'})
            self.assertEqual(journal.load().head, head)
            self.assertEqual(plans, [])
            self.assertFalse(backend.panel.writes)
            self.assertNotIn(TOKEN_A, canonical(report))

    def test_credential_save_failure_reports_uncertain_candidate_without_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg, _, _, journal, backend, deployment = harness(Path(tmp))
            head = journal.load().head
            candidate = Path(tmp) / 'candidate.secret'
            def partial_save(_args):
                candidate.write_bytes(b'partial synthetic candidate')
                raise OSError('synthetic fsync failure')
            with patch('vps_kit.traffic.deploy_commands.run', side_effect=partial_save) as save:
                (code, report), plans = self.modeled_preflight(
                    deployment, cfg, backend, request_for(cfg), via_cli=True, credential_out=True)
            self.assertEqual(code, 3)
            self.assertEqual(report['credential_candidate_save'], 'NOT_CONFIRMED')
            self.assertEqual(report['credential_candidate_purpose'], 'REVIEW_CANDIDATE_IF_PRESENT')
            self.assertTrue(candidate.exists())
            self.assertEqual(save.call_count, 1)
            self.assertEqual((plans, backend.panel.reads), ([], []))
            self.assertEqual(journal.load().head, head)
            self.assertNotIn('synthetic fsync failure', canonical(report))

    def test_get_failures_report_attempts_in_each_started_phase(self):
        cases = ((1, (1, 0, 0, 0)), (3, (3, 0, 0, 0)),
                 (6, (5, 0, 1, 0)), (11, (5, 0, 5, 1)))
        for fail_at, counts in cases:
            with self.subTest(fail_at=fail_at), tempfile.TemporaryDirectory() as tmp:
                cfg, _, _, journal, backend, deployment = harness(Path(tmp))
                original = backend.panel.get
                attempts = 0
                def fail_get(endpoint, email=None):
                    nonlocal attempts
                    attempts += 1
                    if attempts == fail_at:
                        raise ContractError('API_TRANSPORT')
                    return original(endpoint, email)
                with patch.object(backend.panel, 'get', side_effect=fail_get):
                    (code, report), plans = self.modeled_preflight(
                        deployment, cfg, backend, request_for(cfg), via_cli=True)
                self.assertEqual((code, report['code'], report['read_calls']), (2, 'API_TRANSPORT', fail_at))
                self.assertEqual(report['get_calls'], dict(zip(('discovery', 'old_contract', 'strict', 'native_plan'), counts)))
                self.assertEqual(plans, [])
                self.assertIsNone(journal.load().head)
                self.assertFalse(backend.panel.writes)

    def test_missing_package_stops_before_token_and_api(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg, _, _, _, backend, deployment = harness(Path(tmp))
            args = parser().parse_args(['traffic', 'preflight', '--local', '--out', '/root/plan'])
            with patch.object(setup, 'output_path', return_value=PurePosixPath('/root/plan')), \
                 patch.object(setup, 'planner_identity', return_value=self.manifest['program_sha256']), \
                 patch.object(setup, 'committed_or_detected_source', return_value=None), \
                 patch.object(setup, 'read_status', return_value={'target_platform_match': True, 'ntp_synchronized': True,
                                                               'units': [{'properties': {'ActiveState': 'active'}}]}), \
                 patch.object(setup, 'command', return_value='3.7.0'), \
                 patch.object(setup, 'read_file', return_value=b'0'*32), \
                 patch.object(setup, 'token_file', side_effect=AssertionError('must not request credential')), \
                 patch.object(setup, 'LocalPanelReader', side_effect=AssertionError('must not query API')):
                with self.assertRaisesRegex(ContractError, 'PREFLIGHT_PACKAGE_REQUIRED'): setup.preflight(args, deployment)
            self.assertEqual(backend.panel.reads, [])

    def test_verify_bad_deployment_log_does_not_bypass_aggregation(self):
        from p2_support import ATTESTATIONS
        with tempfile.TemporaryDirectory() as tmp:
            cfg, fs, clock, journal, backend, deployment = harness(Path(tmp))
            native = deployment.plan('install', cfg, self.raw, sha(self.raw), TOKEN_A, 'paused', ATTESTATIONS)
            deployment.apply(native, self.raw, TOKEN_A)
            with ExitStack() as stack:
                stack.enter_context(patch.object(setup, 'linux_root'))
                stack.enter_context(patch.object(setup, 'native_journal', return_value=journal))
                stack.enter_context(patch.object(setup, 'context', side_effect=AssertionError('eager log read')))
                stack.enter_context(patch('vps_kit.traffic.deploy_files.DeploymentFiles', return_value=fs))
                stack.enter_context(patch('vps_kit.traffic.deploy_native.NativeDeploymentBackend', return_value=backend))
                stack.enter_context(patch('vps_kit.traffic.deployment.Deployment', return_value=deployment))
                stack.enter_context(patch('vps_kit.traffic.native.NativeClock', return_value=clock))
                stack.enter_context(patch.object(setup, 'managed_reader', side_effect=lambda c: CountReader(backend.panel)))
                stack.enter_context(patch.object(deployment.log, 'read', side_effect=ContractError('SYNTHETIC_BAD_DEPLOY_LOG')))
                code, report = self.cli(['traffic', 'verify', '--local'])
            self.assertEqual(code, 1)
            self.assertEqual(report['checks']['deployment']['code'], 'SYNTHETIC_BAD_DEPLOY_LOG')
            self.assertEqual(report['checks']['configuration']['status'], 'PASS')
            self.assertEqual(report['checks']['panel']['status'], 'PASS')
            self.assertFalse(backend.panel.writes)

    def test_apply_reports_resume_failure_and_does_not_reopen_install_inputs(self):
        from p2_support import ATTESTATIONS
        with tempfile.TemporaryDirectory() as tmp:
            cfg, fs, clock, journal, backend, deployment = harness(Path(tmp))
            native = deployment.plan('install', cfg, self.raw, sha(self.raw), TOKEN_A, 'enabled', ATTESTATIONS)
            plan = make_preflight_plan('install', native, self.manifest['program_sha256'],
                                       {'unit_confirmed': True, 'boundary_confirmed': True, 'quota_selection': 'calculated'},
                                       package_ref={'path': '/root/package.zip', 'sha256': sha(self.raw)},
                                       credential_ref={'path': '/root/token'})
            argv = ['traffic', 'apply', '--local', '--preflight-plan', '/root/plan', '--expect-preflight-sha256', plan['sha256']]
            with ExitStack() as stack:
                for name, value in (('linux_root', None), ('native_journal', journal), ('context', deployment),
                                    ('planner_identity', self.manifest['program_sha256']), ('live_guard', {}),
                                    ('read_file', canonical(plan).encode()), ('bootstrap', None)):
                    stack.enter_context(patch.object(setup, name, return_value=value))
                raw = stack.enter_context(patch.object(setup, 'package_bytes', return_value=self.raw))
                secret = stack.enter_context(patch.object(setup, 'token_file', return_value=TOKEN_A))
                stack.enter_context(patch.object(backend.new_system, 'resume', side_effect=ContractError('SYNTHETIC_RESUME')))
                code, report = self.cli(argv)
                self.assertEqual(code, 2)
                self.assertEqual(report['code'], 'SYNTHETIC_RESUME')
                self.assertEqual(report['observed']['deployment_stage'], 'complete')
                self.assertEqual(report['observed']['maintenance']['stage'], 'failed')
                raw.side_effect = secret.side_effect = AssertionError('must not reopen original inputs')
                code, report = self.cli(argv)
                self.assertEqual((code, report['result']), (2, 'TRANSACTION_REVIEW_REQUIRED'))
                self.assertEqual(report['maintenance_stage'], 'failed')
            self.assertFalse(backend.panel.writes)
