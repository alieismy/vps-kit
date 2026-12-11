"""真实 P2/P3 事务、临时文件与现有模型依赖；不调用真实面板或 systemd。"""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace

from p2_support import ATTESTATIONS
from p3_support import TOKEN_A, harness, package
from vps_kit.traffic.config import parse_config
from vps_kit.traffic.contracts import ContractError, canonical
from vps_kit.traffic.control import Control
from vps_kit.traffic.deploy_files import ENTRY, TOKEN
from vps_kit.traffic.maintenance import Maintenance
from vps_kit.traffic.package import sha
from vps_kit.traffic.setup_workflow import (apply_preflight_plan, make_preflight_plan,
                                            validate_preflight_plan)

CONFIRMATIONS = {'unit_confirmed': True, 'boundary_confirmed': True, 'quota_selection': 'calculated'}


class ReportFailureTests(unittest.TestCase):
    def test_readonly_block_keeps_diagnostic_when_system_inspection_fails(self):
        from vps_kit.traffic.setup_workflow import _report
        cfg = SimpleNamespace(data={'task_id': 'test-task'})
        control = SimpleNamespace(transitions=[], maintenance=None, owner=None)
        for error in (ContractError('SYSTEM_UNAVAILABLE'), OSError('unavailable')):
            def inspect(_cfg):
                raise error
            manager = SimpleNamespace(system=SimpleNamespace(inspect=inspect))
            report = _report('TRANSACTION_REVIEW_REQUIRED', control, manager, cfg, 'MAINTENANCE_INCOMPLETE')
            self.assertEqual(report['timer'], 'unknown')
            self.assertEqual(report['underlying_code'], 'MAINTENANCE_INCOMPLETE')
            with self.assertRaises(type(error)):
                _report('APPLIED_PAUSED', control, manager, cfg)


class SetupWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cfg, self.fs, self.clock, self.journal, self.backend, self.deployment = harness(self.root)
        self.manager = Maintenance(self.journal, self.backend.new_system,
                                   lambda cfg: self.backend.reader(cfg, self.backend.token(TOKEN)), self.clock)
        self.raw = package(self.root)
        self.callback_calls = []

    def plan(self, activation='enabled'):
        native = self.deployment.plan('install', self.cfg, self.raw, sha(self.raw), TOKEN_A, activation, ATTESTATIONS)
        self.program = native['release']['program_sha256']
        return make_preflight_plan('install', native, self.program, CONFIRMATIONS,
                                   package_ref={'path': '/root/package.zip', 'sha256': sha(self.raw)},
                                   credential_ref={'path': '/root/candidate-token'},
                                   created_at='2027-01-20T12:00:00Z')

    def apply(self, plan):
        return apply_preflight_plan(plan, self.deployment, self.manager,
                                    planner_program_sha256=self.program, package_raw=self.raw, credential=TOKEN_A,
                                    before_write=lambda: self.callback_calls.append('write'))

    def change(self):
        data = Control(self.journal.load()).config.data
        data['revision'] += 1
        data['provider']['amount'] = '600'
        cfg = parse_config(canonical(data))
        native = self.manager.plan(cfg, 'paused', ATTESTATIONS)
        return make_preflight_plan('change', native, self.program, CONFIRMATIONS)

    def test_install_repeat_and_later_pause_do_not_reapply_or_enable(self):
        plan = self.plan()
        self.assertEqual(self.apply(plan)['result'], 'APPLIED_ENABLED')
        self.manager.pause()
        head, calls = self.journal.load().head, list(self.backend.new_system.calls)
        self.assertEqual(self.apply(plan)['result'], 'ALREADY_APPLIED')
        self.assertEqual(self.backend.new_system.timer, 'paused')
        self.assertEqual(self.journal.load().head, head)
        self.assertEqual(self.backend.new_system.calls, calls)
        self.assertEqual(self.callback_calls, ['write'])
        self.assertFalse(self.backend.panel.writes)

    def test_pause_plan_repeat_preserves_later_explicit_resume(self):
        plan = self.plan('paused')
        self.apply(plan)
        self.manager.resume()
        head = self.journal.load().head
        report = self.apply(plan)
        self.assertEqual((report['result'], report['timer']), ('ALREADY_APPLIED', 'waiting'))
        self.assertEqual(self.journal.load().head, head)

    def test_change_exact_prepared_continues_without_old_head_equality(self):
        self.apply(self.plan())
        changed = self.change()
        self.manager.prepare(changed['native_plan'])
        before_calls = len([x for x in self.backend.new_system.calls if x == 'pause'])
        self.assertNotEqual(self.journal.load().head, changed['native_plan']['base_head'])
        self.assertEqual(self.apply(changed)['result'], 'APPLIED_PAUSED')
        self.assertEqual(len([x for x in self.backend.new_system.calls if x == 'pause']), before_calls)
        self.assertEqual(Control(self.journal.load()).config.data['revision'], 2)
        self.assertFalse(self.backend.panel.writes)

    def test_completed_old_install_is_superseded_by_business_revision(self):
        plan = self.plan()
        self.apply(plan)
        self.apply(self.change())
        head = self.journal.load().head
        report = self.apply(plan)
        self.assertEqual(report['result'], 'PLAN_SUPERSEDED')
        self.assertEqual(self.journal.load().head, head)

    def test_upgrade_then_rollback_does_not_revive_an_old_plan(self):
        plan = self.plan()
        self.apply(plan)
        newer = package(self.root, '0.9.0a1')
        upgrade = self.deployment.plan('upgrade', self.cfg, newer, sha(newer), None, 'paused', ATTESTATIONS)
        self.deployment.apply(upgrade, newer)
        self.deployment.rollback(upgrade['operation_id'], self.cfg.data['task_id'])
        self.assertEqual(Control(self.journal.load()).owner['program_sha256'], self.program)
        head = self.journal.load().head
        self.assertEqual(self.apply(plan)['result'], 'PLAN_SUPERSEDED')
        self.assertEqual(self.journal.load().head, head)

    def test_resume_failure_is_not_hidden_by_original_complete(self):
        plan = self.plan()
        original_resume = self.backend.new_system.resume
        def failing_resume(cfg):
            original_resume(cfg)
            raise ContractError('SYNTHETIC_RESUME_FAILED')
        self.backend.new_system.resume = failing_resume
        with self.assertRaisesRegex(ContractError, 'SYNTHETIC_RESUME_FAILED'):
            self.apply(plan)
        self.assertEqual(self.deployment.log.read()[2]['stage'], 'complete')
        self.assertEqual(Control(self.journal.load()).maintenance['stage'], 'failed')
        head = self.journal.load().head
        def unavailable_inputs():
            raise AssertionError('blocked state must not read original package or credential')
        report = apply_preflight_plan(plan, self.deployment, self.manager,
                                      planner_program_sha256=self.program, install_inputs=unavailable_inputs)
        self.assertEqual(report['result'], 'TRANSACTION_REVIEW_REQUIRED')
        self.assertEqual(report['underlying_code'], 'SYNTHETIC_RESUME_FAILED')
        self.assertEqual(report['maintenance_kind'], 'resume')
        self.assertEqual(report['maintenance_stage'], 'failed')
        self.assertEqual(report['maintenance_error_code'], 'SYNTHETIC_RESUME_FAILED')
        self.assertEqual(report['deployment_stage'], 'complete')
        self.assertEqual(self.journal.load().head, head)
        self.assertEqual(self.callback_calls, ['write'])

    def test_interruption_before_resume_completion_is_not_already_applied(self):
        from unittest.mock import patch
        plan = self.plan()
        with patch.object(Maintenance, '_resume_locked', side_effect=ContractError('SYNTHETIC_INTERRUPTION')):
            with self.assertRaisesRegex(ContractError, 'SYNTHETIC_INTERRUPTION'):
                self.apply(plan)
        report = self.apply(plan)
        self.assertEqual(report['result'], 'TRANSACTION_REVIEW_REQUIRED')
        self.assertEqual(report['underlying_code'], 'ACTIVATION_NOT_CONFIRMED')
        self.assertEqual(self.callback_calls, ['write'])

    def test_change_stale_before_start_does_not_bootstrap_or_pause(self):
        self.apply(self.plan())
        changed = self.change()
        self.manager.pause()
        calls = len(self.callback_calls)
        with self.assertRaisesRegex(ContractError, 'PLAN_STALE'):
            self.apply(changed)
        self.assertEqual(len(self.callback_calls), calls)

    def test_change_checks_deployment_before_bootstrap_and_pause(self):
        self.apply(self.plan())
        changed = self.change()
        self.fs.write(ENTRY, b'synthetic entry drift', 0o755)
        head, calls = self.journal.load().head, len(self.callback_calls)
        with self.assertRaisesRegex(ContractError, 'DEPLOY_ENTRY_DRIFT'):
            self.apply(changed)
        self.assertEqual(self.journal.load().head, head)
        self.assertEqual(self.backend.new_system.timer, 'waiting')
        self.assertEqual(len(self.callback_calls), calls)

    def test_external_input_and_native_hashes_are_validated_without_writes(self):
        plan = self.plan()
        changed = deepcopy(plan)
        changed['native_plan']['activation'] = 'paused'
        with self.assertRaisesRegex(ContractError, 'PREFLIGHT_HASH'):
            validate_preflight_plan(changed)
        with self.assertRaisesRegex(ContractError, 'PREFLIGHT_PROGRAM_CHANGED'):
            apply_preflight_plan(plan, self.deployment, self.manager, planner_program_sha256='b' * 64)
        with self.assertRaisesRegex(ContractError, 'PREFLIGHT_CREDENTIAL_CHANGED'):
            apply_preflight_plan(plan, self.deployment, self.manager, planner_program_sha256=self.program,
                                 package_raw=self.raw, credential='B' * 48,
                                 before_write=lambda: self.callback_calls.append('write'))
        self.assertFalse(self.journal.load().events)
        self.assertFalse(self.callback_calls)

    def test_plan_does_not_save_counter_baseline_or_require_counter_equality(self):
        plan = self.plan()
        traffic = self.backend.panel.responses['/panel/api/clients/traffic/sample-a']['obj']
        traffic['up'] = traffic['down'] = 0
        self.assertNotIn('snapshot', plan)
        self.assertEqual(self.apply(plan)['result'], 'APPLIED_ENABLED')
        self.assertFalse(self.backend.panel.writes)

    def test_malformed_change_system_is_contract_error_before_io(self):
        from vps_kit.traffic.contracts import digest
        from vps_kit.traffic.maintenance import candidate_digest
        self.apply(self.plan())
        plan = self.change()
        plan['native_plan']['before_system'] = []
        plan['native_plan']['sha256'] = candidate_digest(plan['native_plan'])
        plan['sha256'] = digest({k: v for k, v in plan.items() if k != 'sha256'})
        head = self.journal.load().head
        with self.assertRaisesRegex(ContractError, 'PREFLIGHT_SYSTEM_FIELDS'):
            validate_preflight_plan(plan)
        self.assertEqual(self.journal.load().head, head)

    def test_lazy_install_inputs_are_not_read_after_completion(self):
        plan = self.plan()
        order = []
        def load():
            order.append('load')
            return self.raw, TOKEN_A
        result = apply_preflight_plan(plan, self.deployment, self.manager,
                                      planner_program_sha256=self.program, install_inputs=load,
                                      before_write=lambda: order.append('write'))
        self.assertEqual(result['result'], 'APPLIED_ENABLED')
        self.assertEqual(order, ['load', 'write'])
        self.assertEqual(result['deployment_stage'], 'complete')
        def unavailable_inputs():
            raise ContractError('FILE_READ_FAILED')
        before = self.journal.load().head
        result = apply_preflight_plan(plan, self.deployment, self.manager,
                                      planner_program_sha256=self.program, install_inputs=unavailable_inputs,
                                      before_write=lambda: order.append('unexpected write'))
        self.assertEqual(result['result'], 'ALREADY_APPLIED')
        self.assertEqual(self.journal.load().head, before)
        self.assertEqual(order, ['load', 'write'])

    def test_lazy_install_inputs_are_checked_before_bootstrap(self):
        plan = self.plan()
        def wrong_inputs():
            return self.raw, 'B' * 48
        with self.assertRaisesRegex(ContractError, 'PREFLIGHT_CREDENTIAL_CHANGED'):
            apply_preflight_plan(plan, self.deployment, self.manager,
                                 planner_program_sha256=self.program, install_inputs=wrong_inputs,
                                 before_write=lambda: self.callback_calls.append('write'))
        self.assertFalse(self.callback_calls)
        self.assertFalse(self.journal.load().events)
        with self.assertRaisesRegex(ContractError, 'PREFLIGHT_INSTALL_INPUT_MODES'):
            apply_preflight_plan(plan, self.deployment, self.manager,
                                 planner_program_sha256=self.program, package_raw=self.raw, credential=TOKEN_A,
                                 install_inputs=wrong_inputs)
        self.assertFalse(self.journal.load().events)

    def test_stale_install_does_not_load_candidate_inputs(self):
        plan = self.plan()
        other = self.manager.plan(self.cfg, 'paused', ATTESTATIONS)
        self.manager.prepare(other)
        self.manager.cancel(other)
        def unavailable_inputs():
            raise AssertionError('stale plan must not read candidate inputs')
        before = self.journal.load().head
        with self.assertRaisesRegex(ContractError, 'PLAN_STALE'):
            apply_preflight_plan(plan, self.deployment, self.manager,
                                 planner_program_sha256=self.program, install_inputs=unavailable_inputs,
                                 before_write=lambda: self.callback_calls.append('write'))
        self.assertFalse(self.callback_calls)
        self.assertEqual(self.journal.load().head, before)
