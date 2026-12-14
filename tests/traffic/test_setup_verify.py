"""综合验证的真实历史与故障模型；检查入口自身不加锁、不写入、不重试。"""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from p2_support import ATTESTATIONS
from p3_support import TOKEN_A, harness, package
from vps_kit import __version__
from vps_kit.traffic.contracts import ContractError
from vps_kit.traffic.deploy_files import TOKEN
from vps_kit.traffic.execution import execute
from vps_kit.traffic.journal import JournalView
from vps_kit.traffic.maintenance import Maintenance
from vps_kit.traffic.package import sha
from vps_kit.traffic.setup_verify import verify_setup


class SetupVerifyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cfg, self.fs, self.clock, self.journal, self.backend, self.deployment = harness(self.root)
        self.manager = Maintenance(self.journal, self.backend.new_system,
                                   lambda cfg: self.backend.reader(cfg, self.backend.token(TOKEN)), self.clock)
        raw = package(self.root)
        plan = self.deployment.plan('install', self.cfg, raw, sha(raw), TOKEN_A, 'enabled', ATTESTATIONS)
        self.deployment.apply(plan, raw, TOKEN_A)

    def verify(self):
        return verify_setup(self.deployment, self.manager, display_timezone='Asia/Singapore')

    def test_healthy_install_passes_without_claiming_natural_execution(self):
        head, deploy_head = self.journal.load().head, self.deployment.log.read()[0].head
        calls = list(self.backend.new_system.calls)
        with patch.object(self.journal, 'exclusive', side_effect=AssertionError('verify must not lock')):
            report = self.verify()
        self.assertEqual(report['result'], 'VERIFY_PASS')
        self.assertEqual(report['execution_evidence'], 'NOT_OBSERVED')
        self.assertEqual(report['current_cycle_alignment'], 'UNVERIFIED')
        self.assertEqual(report['active_release_version'], __version__)
        self.assertEqual(report['panel_version'], self.cfg.data['panel']['version'])
        self.assertEqual(report['schedule'], {'kind': 'monthly-calendar', **self.cfg.data['schedule']})
        self.assertEqual((report['maintenance_stage'], report['next_period_id']), ('complete', 1))
        self.assertEqual((report['last_completed_period'], report['unresolved_periods']), (None, []))
        self.assertNotIn(self.cfg.data['panel']['url'], str(report))
        self.assertNotIn(TOKEN_A, str(report))
        self.assertEqual(report['recovery_policy_notice'],
                         {'disabled_cause': 'NOT_PROVEN', 'manual_disable': 'USE_HOLD_OR_PAUSE'})
        self.assertEqual(self.journal.load().head, head)
        self.assertEqual(self.deployment.log.read()[0].head, deploy_head)
        self.assertEqual(self.backend.new_system.calls, calls)
        self.assertFalse(self.backend.panel.writes)

    def test_explicit_paused_is_pass_but_does_not_hide_missed(self):
        self.manager.pause()
        self.assertEqual(self.verify()['authorization_state'], 'PAUSED')
        self.clock.set('2027-01-22T20:50:00Z')
        report = self.verify()
        self.assertEqual((report['result'], report['authorization_state']), ('VERIFY_FAIL', 'MISSED'))
        self.assertEqual(report['timer_state'], 'paused')
        self.assertEqual(report['recovery_action'], 'REVIEW_AND_SKIP')
        self.assertNotEqual(report['next_authorized_boundary_utc'], report['next_business_boundary_utc'])

    def test_unresolved_request_stays_visible_and_is_not_replayed(self):
        self.clock.set(self.cfg.data['schedule']['first_boundary_utc'])
        def fail(stage, key):
            if stage == 'before_send':
                raise ContractError('SYNTHETIC_TRANSPORT_UNCERTAIN')
        self.backend.panel.hook = fail
        with self.assertRaisesRegex(ContractError, 'SYNTHETIC_TRANSPORT_UNCERTAIN'):
            execute(self.journal, lambda cfg: self.backend.panel, self.backend.new_system, self.clock)
        self.backend.panel.hook = lambda *_: None
        head, writes = self.journal.load().head, list(self.backend.panel.writes)
        report = self.verify()
        self.assertEqual(report['authorization_state'], 'UNRESOLVED')
        self.assertEqual(report['execution_evidence'], 'UNRESOLVED')
        self.assertEqual(report['unresolved_periods'], [1])
        self.assertEqual(report['recovery_action'], 'RESOLVE_UNCERTAIN')
        self.assertEqual(self.backend.panel.writes, writes)
        self.assertEqual(self.journal.load().head, head)

        self.backend.new_system.service = 'active'
        report = self.verify()
        self.assertEqual(report['authorization_state'], 'UNRESOLVED')
        self.assertEqual(report['recovery_action'], 'RESOLVE_UNCERTAIN')
        self.assertEqual(report['checks']['panel']['code'], 'EXECUTION_IN_PROGRESS')

    def test_completed_record_is_reported_as_history_evidence(self):
        self.clock.set(self.cfg.data['schedule']['first_boundary_utc'])
        execute(self.journal, lambda cfg: self.backend.panel, self.backend.new_system, self.clock)
        writes = list(self.backend.panel.writes)
        report = self.verify()
        self.assertEqual(report['result'], 'VERIFY_PASS')
        self.assertEqual(report['execution_evidence'], 'RECORDED_COMPLETE')
        self.assertEqual((report['last_completed_period'], report['next_period_id']), (1, 2))
        self.assertEqual(report['last_completed_boundary_utc'], self.cfg.data['schedule']['first_boundary_utc'])
        self.assertEqual(self.backend.panel.writes, writes)

    def test_busy_service_reports_incomplete_and_skips_panel(self):
        self.backend.new_system.service = 'active'
        reads = len(self.backend.panel.reads)
        report = self.verify()
        self.assertEqual(report['result'], 'VERIFY_INCOMPLETE')
        self.assertEqual(report['checks']['panel']['code'], 'EXECUTION_IN_PROGRESS')
        self.assertEqual(len(self.backend.panel.reads), reads)

    def test_head_race_is_incomplete_without_retry(self):
        original = self.journal.load
        calls = []
        def changed():
            value = original()
            calls.append(True)
            return value if len(calls) == 1 else JournalView(value.events, 'b' * 64)
        with patch.object(self.journal, 'load', side_effect=changed):
            report = self.verify()
        self.assertEqual(report['result'], 'VERIFY_INCOMPLETE')
        self.assertEqual(report['checks']['history']['code'], 'READONLY_STATE_CHANGED')
        self.assertEqual(report['authorization_state'], 'BLOCKED')
        self.assertEqual(report['checks']['authorization'],
                         {'status': 'NOT_ASSESSED', 'code': 'READONLY_STATE_CHANGED'})
        self.assertEqual(len(calls), 2)

    def test_panel_io_failure_blocks_authorization_but_keeps_history_date(self):
        head = self.journal.load().head
        with patch.object(self.manager, 'panel_factory', side_effect=OSError('synthetic unavailable credential')):
            report = self.verify()
        self.assertEqual(report['result'], 'VERIFY_INCOMPLETE')
        self.assertEqual(report['authorization_state'], 'BLOCKED')
        self.assertEqual(report['checks']['panel'], {'status': 'NOT_ASSESSED', 'code': 'LOCAL_IO_FAILURE'})
        self.assertEqual(report['checks']['authorization'],
                         {'status': 'NOT_ASSESSED', 'code': 'LOCAL_IO_FAILURE'})
        self.assertEqual(report['recovery_action'], 'RETRY_READ_LATER')
        self.assertEqual(report['next_authorized_boundary_utc'], self.cfg.data['schedule']['first_boundary_utc'])
        self.assertEqual(self.journal.load().head, head)
        self.assertFalse(self.backend.panel.writes)

    def test_timer_io_failure_is_unknown_without_hiding_independent_blockers(self):
        with patch.object(self.manager.system, 'inspect', side_effect=OSError('synthetic system unavailable')):
            report = self.verify()
            self.assertEqual(report['result'], 'VERIFY_INCOMPLETE')
            self.assertEqual(report['checks']['timer']['status'], 'NOT_ASSESSED')
            self.assertEqual(report['checks']['authorization'],
                             {'status': 'NOT_ASSESSED', 'code': 'TIMER_NOT_ASSESSED'})
            self.assertEqual(report['authorization_state'], 'BLOCKED')
            self.clock.synced = False
            report = self.verify()
            self.assertEqual(report['result'], 'VERIFY_FAIL')
            self.assertEqual(report['checks']['authorization']['code'], 'CLOCK_UNSYNCHRONIZED')
            self.clock.synced = True
            self.clock.set('2027-01-22T20:50:00Z')
            report = self.verify()
            self.assertEqual(report['result'], 'VERIFY_FAIL')
            self.assertEqual(report['authorization_state'], 'MISSED')
        self.clock.set(self.cfg.data['schedule']['first_boundary_utc'])
        def fail(stage, key):
            if stage == 'before_send':
                raise ContractError('SYNTHETIC_TRANSPORT_UNCERTAIN')
        self.backend.panel.hook = fail
        with self.assertRaisesRegex(ContractError, 'SYNTHETIC_TRANSPORT_UNCERTAIN'):
            execute(self.journal, lambda cfg: self.backend.panel, self.backend.new_system, self.clock)
        self.backend.panel.hook = lambda *_: None
        with patch.object(self.manager.system, 'inspect', side_effect=OSError('synthetic system unavailable')):
            report = self.verify()
        self.assertEqual(report['result'], 'VERIFY_FAIL')
        self.assertEqual(report['authorization_state'], 'UNRESOLVED')
        self.assertEqual(report['checks']['authorization']['code'], 'HISTORY_UNRESOLVED')

    def test_read_race_preserves_known_missed_and_unresolved_diagnostics(self):
        self.clock.set('2027-01-22T20:50:00Z')
        original = self.journal.load
        calls = []
        def changed():
            value = original()
            calls.append(True)
            return value if len(calls) == 1 else JournalView(value.events, 'b' * 64)
        with patch.object(self.journal, 'load', side_effect=changed):
            report = self.verify()
        self.assertEqual(report['result'], 'VERIFY_INCOMPLETE')
        self.assertEqual(report['authorization_state'], 'MISSED')
        self.assertEqual(report['checks']['authorization']['code'], 'MISSED_BOUNDARY_REVIEW_REQUIRED')

        self.clock.set(self.cfg.data['schedule']['first_boundary_utc'])
        def fail(stage, key):
            if stage == 'before_send':
                raise ContractError('SYNTHETIC_TRANSPORT_UNCERTAIN')
        self.backend.panel.hook = fail
        with self.assertRaisesRegex(ContractError, 'SYNTHETIC_TRANSPORT_UNCERTAIN'):
            execute(self.journal, lambda cfg: self.backend.panel, self.backend.new_system, self.clock)
        self.backend.panel.hook = lambda *_: None
        calls.clear()
        with patch.object(self.journal, 'load', side_effect=changed):
            report = self.verify()
        self.assertEqual(report['result'], 'VERIFY_INCOMPLETE')
        self.assertEqual(report['authorization_state'], 'UNRESOLVED')
        self.assertEqual(report['checks']['authorization']['code'], 'HISTORY_UNRESOLVED')

    def test_paused_read_crossing_boundary_is_incomplete_without_retry(self):
        self.manager.pause()
        self.clock.set('2027-01-22T20:44:24Z')
        def cross(*args):
            self.clock.set('2027-01-22T20:48:26Z')
        self.backend.panel.hook = cross
        before = self.journal.load().head
        report = self.verify()
        self.assertEqual(report['result'], 'VERIFY_INCOMPLETE')
        self.assertEqual(report['checks']['history']['code'], 'READONLY_STATE_CHANGED')
        self.assertEqual(report['authorization_state'], 'BLOCKED')
        self.assertEqual(self.journal.load().head, before)
        self.assertFalse(self.backend.panel.writes)

    def test_readable_history_allows_panel_checks_when_deployment_incomplete(self):
        original = self.deployment.log.read
        def failed():
            view, operations, latest = original()
            return view, operations, {**latest, 'stage': 'failed'}
        with patch.object(self.deployment.log, 'read', side_effect=failed):
            report = self.verify()
        self.assertEqual(report['result'], 'VERIFY_FAIL')
        self.assertEqual(report['checks']['deployment']['code'], 'DEPLOY_INCOMPLETE')
        self.assertIsNone(report['active_release_version'])
        self.assertEqual(report['checks']['panel']['status'], 'PASS')
        self.assertEqual(report['authorization_state'], 'BLOCKED')
        self.assertFalse(self.backend.panel.writes)

    def test_missing_owner_does_not_hide_readable_partial_deployment(self):
        original = self.deployment.log.read
        def failed():
            view, operations, latest = original()
            return view, operations, {**latest, 'stage': 'failed'}
        with patch.object(self.deployment.log, 'read', side_effect=failed), \
                patch.object(self.journal, 'load', return_value=JournalView((), None)):
            report = self.verify()
        self.assertEqual(report['checks']['configuration']['code'], 'OWNER_NOT_ACTIVE')
        self.assertEqual(report['checks']['deployment']['code'], 'DEPLOY_INCOMPLETE')
        self.assertEqual(report['result'], 'VERIFY_FAIL')

    def test_invalid_control_does_not_hide_readable_deployment(self):
        with patch.object(self.journal, 'load', side_effect=ContractError('JOURNAL_PARTIAL_COMMIT')):
            report = self.verify()
        self.assertEqual(report['checks']['history']['code'], 'JOURNAL_PARTIAL_COMMIT')
        self.assertEqual(report['checks']['deployment']['status'], 'NOT_ASSESSED')
        self.assertEqual(report['deployment_stage'], 'complete')
        self.assertEqual(report['execution_evidence'], 'INVALID_HISTORY')
        self.assertIsNone(report['unresolved_periods'])
        self.assertIsNone(report['schedule'])

    def test_clock_read_failure_retains_other_readable_dimensions(self):
        with patch.object(self.clock, 'sample', side_effect=ContractError('SYNTHETIC_CLOCK_UNAVAILABLE')) as sampled:
            report = self.verify()
        self.assertEqual(report['checks']['authorization']['code'], 'SYNTHETIC_CLOCK_UNAVAILABLE')
        self.assertEqual(report['checks']['panel']['status'], 'PASS')
        self.assertEqual(report['checks']['deployment']['status'], 'PASS')
        self.assertEqual(sampled.call_count, 1)
