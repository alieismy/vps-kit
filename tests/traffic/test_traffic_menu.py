"""菜单与真实参数解析、三阶段入口及维护命令的边界。"""
import io
import json
import unittest
from unittest.mock import patch

from support import config_data
from vps_kit.cli import main
from vps_kit.traffic import commands, host, setup_commands
from vps_kit.traffic.contracts import ContractError


class Terminal(io.StringIO):
    def isatty(self):
        return True


def menu(*answers):
    output, errors = io.StringIO(), Terminal()
    with patch('sys.stdin', Terminal('\n'.join(answers) + '\n')), \
            patch('sys.stdout', output), patch('sys.stderr', errors):
        code = main(['menu'])
    raw = output.getvalue()
    return code, json.loads(raw) if raw else None, errors.getvalue()


class TrafficMenuTests(unittest.TestCase):
    def setUp(self):
        self.setup = self.enterContext(patch.object(setup_commands, 'run'))
        self.action = self.enterContext(patch.object(commands, 'run'))
        self.status = self.enterContext(patch.object(host, 'read_status'))
        self.task = config_data()['task_id']

    def test_exit_submenus_and_input_end_do_not_dispatch(self):
        for answers in [('0',), ('5', '0'), ('5', '1', '/root/plan', '/root/pkg', 'a'*64, '0'), ('7', '0')]:
            with self.subTest(answers=answers):
                self.assertEqual(menu(*answers)[:2], (0, None))
        self.assertEqual(menu('5', '3')[0], 130)
        self.setup.assert_not_called()
        self.action.assert_not_called()
        self.status.assert_not_called()

    def test_environment_is_only_status_and_does_not_imply_ready(self):
        self.status.return_value = {'platform': 'Windows', 'target_platform_match': False,
                                    'local_status': 'LINUX_SYSTEMD_REQUIRED', 'api_requests': 0, 'script_writes': 0}
        code, report, text = menu('6')
        self.assertEqual((code, report), (0, self.status.return_value))
        self.assertIn('不匹配', text)
        self.assertIn('LINUX_SYSTEMD_REQUIRED', text)
        self.status.assert_called_once_with()
        self.setup.assert_not_called()
        self.action.assert_not_called()

    def test_status_distinguishes_unknown_missed_and_unresolved(self):
        for result, state, action, reason, hint in (
                ('VERIFY_INCOMPLETE', 'BLOCKED', 'RETRY_READ_LATER', 'READONLY_STATE_CHANGED', '稍后'),
                ('VERIFY_FAIL', 'MISSED', 'REVIEW_AND_SKIP', 'MISSED_BOUNDARY_REVIEW_REQUIRED', '漏期'),
                ('VERIFY_FAIL', 'UNRESOLVED', 'RESOLVE_UNCERTAIN', 'HISTORY_UNRESOLVED', '未决'),
                ('VERIFY_FAIL', 'BLOCKED', 'REVIEW_DEPLOYMENT', 'VMRACK_FIXED_30_DAY_REQUIRED', '原锚点')):
            with self.subTest(result=result, reason=reason):
                report = {'result': result, 'authorization_state': state, 'timer_state': 'paused',
                          'schedule': {'kind': 'fixed-interval', 'interval_seconds': 2592000,
                                       'anchor_utc': '2026-10-10T01:50:00Z', 'timezone': 'UTC'},
                          'checks': {'authorization': {'status': 'FAIL' if result == 'VERIFY_FAIL' else 'NOT_ASSESSED',
                                                       'code': reason}},
                          'recovery_action': action, 'current_cycle_alignment': 'UNVERIFIED',
                          'next_wakeup_utc': None, 'next_business_boundary_utc': '2026-12-09T01:50:00Z',
                          'next_authorized_boundary_utc': '2026-11-09T01:50:00Z'}
                self.setup.return_value = report, 1
                code, actual, text = menu('3')
                self.assertEqual((code, actual), (1, report))
                args = self.setup.call_args.args[0]
                self.assertEqual((args.action, args.local, args.task), ('verify', True, None))
                for part in (reason, hint, state, '固定 30 天', '2026-12-09', '2026-11-09', '唤醒'):
                    self.assertIn(part, text)
                self.assertNotIn('可单独恢复', text)
        self.action.assert_not_called()

    def test_history_reports_unresolved_and_disposed_without_inventing_completion(self):
        rows = [{'period_id': i, 'revision': 2, 'boundary_utc': f'2027-0{i}-01T00:00:00Z',
                 'completed_at': '2027-04-01T00:00:01Z' if i == 4 else None,
                 'steps': [{'object': 'inbound', 'status': 'confirmed' if i == 4 else 'pending'}]}
                for i in range(1, 7)]
        self.action.return_value = {'result': 'CONTROL_CONTRACT_VALID', 'task_id': self.task, 'revision': 2,
                                    'maintenance': 'complete', 'last_completed_period': 4, 'periods': rows,
                                    'unresolved_periods': [6], 'eligibility': 'BLOCKED',
                                    'eligibility_reason': 'HISTORY_UNRESOLVED'}
        code, report, text = menu('4', self.task)
        self.assertEqual((code, report), (0, self.action.return_value))
        self.assertEqual(len(report['periods']), 6)
        for part in ('最近 5', '已处置', '已完成', '未决', 'HISTORY_UNRESOLVED', 'pending'):
            self.assertIn(part, text)
        self.assertNotIn('2027-01-01', text)
        args = self.action.call_args.args[0]
        self.assertEqual((args.action, args.local, args.task), ('audit', True, self.task))
        self.setup.assert_not_called()

    def test_preflight_modes_keep_explicit_destinations_and_never_apply(self):
        sha = 'b'*64
        ready = {'result': 'PREFLIGHT_READY', 'activation': 'paused', 'workflow': 'install', 'sha256': sha,
                 'task_id': self.task, 'revision': 1, 'next_period_id': 1, 'effective_boundary_utc': '2027-01-01T00:00:00Z',
                 'actual_quota_bytes': 100, 'calculated_quota_bytes': 120,
                 'calendar': {'first_allowed_utc': '2027-01-01T00:00:00Z'}}
        self.setup.return_value = ready, 0
        for choice, credential, token in [('1', '/root/new', None), ('2', None, '/root/existing')]:
            code, report, text = menu('5', '1', '/root/plan', '/root/package.zip', sha, choice, token or credential)
            self.assertEqual((code, report), (0, ready))
            args = self.setup.call_args.args[0]
            self.assertEqual((args.action, args.local, args.request, args.out), ('preflight', True, None, '/root/plan'))
            self.assertEqual((args.package, args.package_sha256), ('/root/package.zip', sha))
            self.assertEqual((args.credential_out, args.token_file), (credential, token))
            for part in (sha, '2027-01-01', '100', '120', '未应用'):
                self.assertIn(part, text)
        self.setup.return_value = {'result': 'PREFLIGHT_NO_CHANGE', 'plan_written': False, 'next_action': 'resume'}, 0
        code, report, text = menu('5', '2', '/root/second')
        self.assertEqual((code, report), (0, self.setup.return_value[0]))
        args = self.setup.call_args.args[0]
        self.assertEqual((args.action, args.package, args.package_sha256, args.token_file, args.credential_out),
                         ('preflight', None, None, None, None))
        self.assertEqual(self.setup.call_count, 3)
        self.assertIn('未生成', text)
        self.assertIn('resume', text)
        self.action.assert_not_called()

    def test_failed_candidate_save_and_stale_apply_keep_recovery_diagnostics(self):
        for attributes, hint in [({'credential_candidate_save': 'NOT_CONFIRMED'}, '未确认'),
                                 ({'credential_candidate_retained': True}, '保留')]:
            self.setup.return_value = {'result': 'FAIL', 'code': 'PANEL_ALIGNMENT_REQUIRED', **attributes}, 2
            code, _, text = menu('5', '1', '/p', '/pkg', 'b'*64, '1', '/new')
            self.assertEqual(code, 2)
            self.assertIn(hint, text)
            self.assertIn('额度', text)
        for result in ('PLAN_SUPERSEDED', 'TRANSACTION_REVIEW_REQUIRED'):
            self.setup.return_value = {'result': result, 'underlying_code': 'MAINTENANCE_INCOMPLETE'}, 2
            code, report, text = menu('5', '3', '--expect-preflight-sha256=oops')
            args = self.setup.call_args.args[0]
            self.assertEqual((args.action, args.preflight_plan, args.expect_preflight_sha256, args.plan),
                             ('apply', '--expect-preflight-sha256=oops', None, None))
            self.assertEqual((code, report['result']), (2, result))
            self.assertIn('MAINTENANCE_INCOMPLETE', text)
            self.assertIn('核查', text)
        self.action.assert_not_called()

    def test_pause_and_normal_resume_require_explicit_target_and_confirmation(self):
        for choice, action in (('1', 'pause'), ('2', 'resume')):
            self.action.reset_mock()
            self.assertEqual(menu('7', choice, 'bad-task')[1]['code'], 'CONFIG_UUID')
            self.assertEqual(menu('7', choice, self.task, '')[1]['code'], 'MENU_CONFIRMATION_REQUIRED')
            self.assertEqual(menu('7', choice, self.task, 'yes')[1]['code'], 'MENU_CONFIRMATION_REQUIRED')
            self.action.assert_not_called()
            self.action.return_value = {'result': action.upper() + '_COMPLETE',
                                        'timer': 'paused' if action == 'pause' else 'waiting'}
            code, report, text = menu('7', choice, self.task, action)
            self.assertEqual((code, report), (0, self.action.return_value))
            self.assertIn(self.task, text)
            args = self.action.call_args.args[0]
            self.assertEqual((args.action, args.local, args.task, getattr(args, 'skip_to', None)),
                             (action, True, self.task, None))
            self.action.assert_called_once()
        self.setup.assert_not_called()

    def test_interruption_and_platform_errors_do_not_retry_or_echo_input(self):
        self.setup.side_effect = KeyboardInterrupt()
        code, report, text = menu('5', '3', '/root/plan')
        self.assertEqual((code, report['effects']), (130, 'REVIEW_PERSISTED_STATE'))
        self.assertIn('核查', text)
        self.setup.assert_called_once()
        self.action.side_effect = ContractError('PROGRAM_NOT_ACTIVE_RELEASE')
        code, report, text = menu('4', self.task)
        self.assertEqual((code, report['code']), (2, 'PROGRAM_NOT_ACTIVE_RELEASE'))
        self.assertIn('/usr/local/bin/vps-kit', text)
        self.action.assert_called_once()

    def test_timer_failure_after_dispatch_is_not_reported_as_no_change(self):
        for failure, expected in ((ContractError('RESUME_NOT_CONFIRMED'), 2), (OSError('private detail'), 3)):
            self.action.reset_mock()
            self.action.side_effect = failure
            code, report, text = menu('7', '2', self.task, 'resume')
            self.assertEqual((code, report['effects']), (expected, 'REVIEW_PERSISTED_STATE'))
            self.assertFalse(report['automatic_retry'])
            self.assertIn('核查', text)
            self.assertNotIn('private detail', text + str(report))
            self.action.assert_called_once()
