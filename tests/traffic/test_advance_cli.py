"""提前计划与有效配置导出的 CLI 边界；宿主权限及候选保存为显式替身。"""
from contextlib import ExitStack, redirect_stdout
import io
import json
import unittest
from unittest.mock import patch

from p2_support import ATTESTATIONS
import test_advance as scenarios
from vps_kit.cli import main, parser
from vps_kit.traffic import commands
from vps_kit.traffic.contracts import ContractError, canonical
from vps_kit.traffic.control import Control
from vps_kit.traffic.journal import JournalView


class AdvanceCliTests(unittest.TestCase):
    def cli(self, args):
        stream = io.StringIO()
        with redirect_stdout(stream):
            code = main(args)
        return code, json.loads(stream.getvalue())

    def installed(self):
        # 复用同一合成 VMISS 场景，避免另建一套面板/历史模型。
        scenario = scenarios.AdvanceTests()
        scenario.setUp()
        self.addCleanup(scenario.doCleanups)
        return scenario.installed()

    def environment(self, stack, h):
        cfg, clock, journal, panel, system, manager = h
        for name, value in (('linux_root', None), ('native_journal', journal), ('NativeSystem', system),
                            ('NativeClock', clock), ('binding_guard', {})):
            stack.enter_context(patch.object(commands, name, return_value=value))
        stack.enter_context(patch('vps_kit.traffic.deploy_native.guard_existing', return_value=None))
        stack.enter_context(patch.object(commands, 'token_file', side_effect=AssertionError('credential read')))
        stack.enter_context(patch.object(commands, 'LocalPanelReader', side_effect=AssertionError('panel API')))

    def test_new_actions_have_explicit_local_task_and_no_activation_override(self):
        task = '00000000-0000-4000-8000-000000000001'
        for args in (['traffic', 'advance-plan', '--task', task, '--evidence', 'e', '--attestations', 'a', '--save', 'p'],
                     ['traffic', 'export-config', '--local', '--save', 'p'],
                     ['traffic', 'advance-plan', '--local', '--task', task, '--evidence', 'e', '--attestations', 'a',
                      '--save', 'p', '--activation', 'enabled']):
            code, report = self.cli(args)
            self.assertEqual((code, report['code']), (2, 'CLI_ARGUMENTS'))
        args = parser().parse_args(['traffic', 'advance-plan', '--local', '--task', task, '--evidence', 'e',
                                    '--attestations', 'a', '--save', 'p'])
        self.assertEqual(args.action, 'advance-plan')

    def test_root_guard_runs_before_file_or_system_access(self):
        for action in ('advance-plan', 'export-config'):
            args = ['traffic', action, '--local', '--task', '00000000-0000-4000-8000-000000000001', '--save', 'p']
            if action == 'advance-plan':
                args += ['--evidence', 'e', '--attestations', 'a']
            with patch.object(commands, 'linux_root', side_effect=ContractError('P2_REQUIRES_LINUX_ROOT')), \
                 patch.object(commands, 'read_file', side_effect=AssertionError('file read')), \
                 patch.object(commands, 'native_journal', side_effect=AssertionError('journal read')):
                code, report = self.cli(args)
            self.assertEqual((code, report['code']), (2, 'P2_REQUIRES_LINUX_ROOT'))

    def test_export_saves_only_active_config_without_panel_or_journal_writes(self):
        h = self.installed()
        cfg, clock, journal, panel, system, manager = h
        before = journal.load()
        saved = []
        with ExitStack() as stack:
            self.environment(stack, h)
            stack.enter_context(patch.object(commands, 'save_plan', side_effect=lambda path, value: saved.append((path, value))))
            code, report = self.cli(['traffic', 'export-config', '--local', '--task', cfg.data['task_id'], '--save', '/root/current.json'])
        self.assertEqual((code, report['result']), (0, 'CONFIG_EXPORTED'))
        self.assertEqual(saved, [('/root/current.json', cfg.data)])
        self.assertEqual(report['config_sha256'], cfg.fingerprint)
        self.assertEqual(report['post_requests'], 0)
        self.assertNotIn('panel', report)
        self.assertEqual(journal.load(), before)
        self.assertFalse(panel.writes)

    def test_export_refuses_concurrent_control_change_before_save(self):
        h = self.installed()
        cfg, clock, journal, panel, system, manager = h
        before = journal.load()
        calls = 0
        def read():
            nonlocal calls
            calls += 1
            return before if calls == 1 else JournalView(before.events, 'f' * 64)
        with ExitStack() as stack:
            self.environment(stack, h)
            stack.enter_context(patch.object(journal, 'load', side_effect=read))
            save = stack.enter_context(patch.object(commands, 'save_plan'))
            code, report = self.cli(['traffic', 'export-config', '--local', '--task', cfg.data['task_id'], '--save', '/root/current.json'])
        self.assertEqual((code, report['code']), (2, 'READONLY_CONTROL_CHANGED'))
        save.assert_not_called()

    def test_advance_plan_saves_paused_candidate_without_credentials_or_panel(self):
        h = self.installed()
        cfg, clock, journal, panel, system, manager = h
        before = journal.load()
        e = scenarios.confirmation(Control(before))
        saved = []
        def read(path, **kwargs):
            self.assertTrue(kwargs['protected'])
            return canonical(e if path == '/root/evidence.json' else ATTESTATIONS).encode()
        with ExitStack() as stack:
            self.environment(stack, h)
            stack.enter_context(patch.object(commands, 'read_file', side_effect=read))
            stack.enter_context(patch.object(commands, 'save_plan', side_effect=lambda path, value: saved.append(value)))
            code, report = self.cli(['traffic', 'advance-plan', '--local', '--task', cfg.data['task_id'],
                                     '--evidence', '/root/evidence.json', '--attestations', '/root/attestations.json', '--save', '/root/advance.json'])
        self.assertEqual((code, report['result']), (0, 'ADVANCE_PLAN_SAVED'))
        self.assertEqual(report['activation'], 'paused')
        self.assertEqual(saved[0]['advance_authorization']['evidence'], e)
        self.assertEqual(journal.load(), before)
        self.assertFalse(panel.writes)

    def test_wrong_task_rejected_before_evidence_or_candidate_save(self):
        h = self.installed()
        with ExitStack() as stack:
            self.environment(stack, h)
            stack.enter_context(patch.object(commands, 'read_file', side_effect=AssertionError('evidence read')))
            save = stack.enter_context(patch.object(commands, 'save_plan'))
            code, report = self.cli(['traffic', 'advance-plan', '--local', '--task', '00000000-0000-4000-8000-000000000099',
                                     '--evidence', 'e', '--attestations', 'a', '--save', 'p'])
        self.assertEqual((code, report['code']), (2, 'TASK_CONFIRMATION_MISMATCH'))
        save.assert_not_called()
