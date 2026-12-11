"""受控月账期提前：真实追加日志，面板/systemd 为离线模型。"""
import copy
from datetime import timedelta
from pathlib import Path
import tempfile
import unittest

from p2_support import ATTESTATIONS, harness, install
from support import config_data
from vps_kit.traffic.advance import candidate, history_guard
from vps_kit.traffic.calendar import anchor_from_local, stamp, walk
from vps_kit.traffic.config import parse_config
from vps_kit.traffic.contracts import ContractError, canonical, utc
from vps_kit.traffic.control import Control
from vps_kit.traffic.execution import execute
from vps_kit.traffic.journal import JournalView
from vps_kit.traffic.maintenance import candidate_digest
from vps_kit.traffic.setup_workflow import make_preflight_plan


TARGET = '2026-11-22T05:00:00Z'


def confirmation(control, target=TARGET):
    return {'schema': 'vps-kit.traffic.advance-evidence/v1',
            'task_id': control.config.data['task_id'],
            'expected_revision': control.config.data['revision'],
            'old_boundary_utc': stamp(control.next_authorization()[1]),
            'new_boundary_utc': target, 'provider_schedule_confirmed': True,
            'reason': 'SYNTHETIC: provider confirmed monthly Toronto midnight'}


class AdvanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.number = 0

    def installed(self, profile='Basic', *, completed=False, schema='v2'):
        self.number += 1
        root = self.root / str(self.number)
        root.mkdir()
        data = config_data('3.11.0')
        old_time = '15:44:25' if profile == 'Basic' else '17:41:14'
        first = '2026-10-22' if completed else '2026-11-22'
        data['schedule'].update(time=old_time, first_boundary_utc=anchor_from_local(first + ' ' + old_time, 'America/Toronto'))
        if schema == 'v2':
            data['schema_version'] = 'vps-kit.traffic.config/v2'
            data['schedule']['kind'] = 'monthly-calendar'
        h = harness(root, '3.11.0', data)
        cfg, clock, journal, panel, system, manager = h
        clock.set('2026-10-20T12:00:00Z' if completed else '2026-11-07T12:00:00Z')
        install(h)
        if completed:
            clock.set(cfg.data['schedule']['first_boundary_utc'])
            execute(journal, lambda _: panel, system, clock)
            # 表示新账期已产生实际流量；维护不得清零这些计数。
            panel.responses['/panel/api/inbounds/list']['obj'][0].update(up=1001, down=2002)
            for c in cfg.data['clients']:
                panel.responses['/panel/api/clients/traffic/' + c['email']]['obj'].update(up=1234, down=5678)
            clock.set('2026-11-07T12:00:00Z')
        return h

    def test_basic_core_v1_v2_preserve_identity_usage_and_history(self):
        for profile in ('Basic', 'Core'):
            for completed in (False, True):
                for schema in ('v1', 'v2'):
                    with self.subTest(profile=profile, completed=completed, schema=schema):
                        h = self.installed(profile, completed=completed, schema=schema)
                        cfg, clock, journal, panel, system, manager = h
                        before = journal.load()
                        old = Control(before)
                        responses, posts = copy.deepcopy(panel.responses), list(panel.writes)
                        p = manager.advance_plan(confirmation(old), ATTESTATIONS)
                        self.assertEqual(journal.load(), before)
                        self.assertEqual(p['schema_version'], 'vps-kit.traffic.plan/v2')
                        self.assertEqual(p['activation'], 'paused')
                        self.assertEqual(p['changes']['quota_change_method'], 'UNCHANGED')
                        self.assertFalse(p['changes']['panel_api_may_restart_xray'])
                        self.assertEqual(p['next_period_id'], 2 if completed else 1)
                        self.assertEqual(p['effective_boundary_utc'], TARGET)
                        self.assertEqual(manager.prepare(p)['next_action'], 'APPLY_WITHOUT_PANEL_CHANGES')
                        self.assertEqual(manager.apply(p)['result'], 'INSTALLED_PAUSED')
                        after = journal.load()
                        current = Control(after)
                        expected = cfg.data
                        expected['revision'] += 1
                        expected['schedule'].update(time='00:00:00', first_boundary_utc=TARGET)
                        self.assertEqual(current.config.data, expected)
                        self.assertEqual(current.next_authorization(), (p['next_period_id'], utc(TARGET, 'TIME')))
                        self.assertEqual(after.events[:len(before.events)], before.events)
                        self.assertEqual(current.ledgers, old.ledgers)
                        self.assertEqual(current.ledger_hashes, old.ledger_hashes)
                        self.assertEqual(panel.responses, responses)
                        self.assertEqual(panel.writes, posts)
                        self.assertEqual(system.timer, 'paused')
                        self.assertEqual(current.transitions[-1]['reason'], 'schedule-advance')
                        self.assertIn('OnCalendar=*-*-22 00:00:00 America/Toronto', '\n'.join(system.units.values()))

    def test_new_boundary_once_old_hour_does_not_reset_and_dst_follows_toronto(self):
        for profile in ('Basic', 'Core'):
            with self.subTest(profile=profile):
                cfg, clock, journal, panel, system, manager = self.installed(profile, completed=True)
                p = manager.advance_plan(confirmation(Control(journal.load())), ATTESTATIONS)
                manager.prepare(p)
                manager.apply(p)
                manager.resume()
                before_posts = len(panel.writes)
                clock.set(TARGET)
                self.assertEqual(execute(journal, lambda _: panel, system, clock)['post_requests'], 3)
                completed_view = journal.load()
                self.assertEqual(execute(journal, lambda _: panel, system, clock)['result'], 'ALREADY_COMPLETED')
                self.assertEqual(journal.load(), completed_view)
                clock.set(p['old_next_boundary_utc'])
                self.assertEqual(execute(journal, lambda _: panel, system, clock)['result'], 'NOT_DUE')
                self.assertEqual(len(panel.writes), before_posts + 3)
                current = Control(journal.load())
                self.assertEqual(stamp(current.next_authorization()[1]), '2026-12-22T05:00:00Z')
                future = [stamp(t) for t in walk(current.config.data['schedule'], utc(TARGET, 'TIME'), 12)]
                self.assertIn('2027-03-22T04:00:00Z', future)
                self.assertIn('2027-11-22T05:00:00Z', future)

    def test_ordinary_plan_still_rejects_and_wrapper_cannot_discard_authorization(self):
        cfg, clock, journal, panel, system, manager = self.installed()
        e = confirmation(Control(journal.load()))
        new = candidate(cfg, e)
        before = journal.load()
        with self.assertRaisesRegex(ContractError, 'SWITCH_SHORTENS_PERIOD'):
            manager.plan(new, 'paused', ATTESTATIONS)
        p = manager.advance_plan(e, ATTESTATIONS)
        with self.assertRaisesRegex(ContractError, 'PLAN_FIELDS|PREFLIGHT_WORKFLOW'):
            make_preflight_plan('change', p, system.program_sha256,
                                {'unit_confirmed': True, 'boundary_confirmed': True,
                                 'quota_selection': 'keep-current-lower'}, created_at='2026-11-07T12:00:00Z')
        self.assertEqual(journal.load(), before)
        self.assertFalse(panel.writes)

    def test_evidence_wrong_identity_revision_old_boundary_and_confirmation_fail_readonly(self):
        changes = [
            ('task_id', '00000000-0000-4000-8000-000000000099', 'ADVANCE_OWNER_OR_REVISION'),
            ('expected_revision', 2, 'ADVANCE_OWNER_OR_REVISION'),
            ('old_boundary_utc', '2026-11-22T20:44:26Z', 'ADVANCE_OLD_BOUNDARY_CHANGED'),
            ('provider_schedule_confirmed', False, 'ADVANCE_PROVIDER_CONFIRMATION_REQUIRED'),
            ('provider_schedule_confirmed', 1, 'ADVANCE_PROVIDER_CONFIRMATION_REQUIRED'),
            ('reason', ' ', 'ADVANCE_REASON')]
        for key, value, code in changes:
            with self.subTest(key=key, value=value):
                cfg, clock, journal, panel, system, manager = self.installed()
                e = confirmation(Control(journal.load()))
                e[key] = value
                before, calls = journal.load(), list(system.calls)
                with self.assertRaisesRegex(ContractError, code):
                    manager.advance_plan(e, ATTESTATIONS)
                self.assertEqual(journal.load(), before)
                self.assertEqual(system.calls, calls)
                self.assertFalse(panel.writes)

    def test_same_date_and_strict_advance_required(self):
        for target in ('2026-10-22T04:00:00Z', '2026-12-22T05:00:00Z',
                       '2026-11-22T20:44:25Z', '2026-11-22T21:00:00Z'):
            with self.subTest(target=target):
                cfg, clock, journal, panel, system, manager = self.installed()
                before = journal.load()
                with self.assertRaisesRegex(ContractError, 'ADVANCE_SAME_DATE_EARLIER_REQUIRED'):
                    manager.advance_plan(confirmation(Control(before), target), ATTESTATIONS)
                self.assertEqual(journal.load(), before)

    def test_fixed_period_is_not_supported(self):
        cfg, clock, journal, panel, system, manager = self.installed()
        data = cfg.data
        data['schema_version'] = 'vps-kit.traffic.config/v2'
        data['schedule'] = {'kind': 'fixed-interval', 'anchor_utc': '2026-11-22T20:44:25Z',
                            'interval_seconds': 2592000, 'timezone': 'America/Toronto',
                            'first_boundary_utc': '2026-11-22T20:44:25Z'}
        with self.assertRaisesRegex(ContractError, 'ADVANCE_MONTHLY_ONLY'):
            candidate(parse_config(canonical(data)), confirmation(Control(journal.load())))

    def test_near_boundary_busy_service_and_unsynced_clock_fail_without_writes(self):
        for condition, code in (('near', 'ADVANCE_NOT_FUTURE'), ('busy', 'SERVICE_OR_JOB_ACTIVE'),
                                ('unsynced', 'CLOCK_UNSYNCHRONIZED')):
            with self.subTest(condition=condition):
                cfg, clock, journal, panel, system, manager = self.installed()
                if condition == 'near':
                    clock.set('2026-11-22T04:45:00Z')
                elif condition == 'busy':
                    system.service = 'active'
                else:
                    clock.synced = False
                before, calls = journal.load(), list(system.calls)
                with self.assertRaisesRegex(ContractError, code):
                    manager.advance_plan(confirmation(Control(before)), ATTESTATIONS)
                self.assertEqual(journal.load(), before)
                self.assertEqual(system.calls, calls)
                self.assertFalse(panel.writes)

    def test_prepare_rechecks_evidence_and_refuses_hash_valid_quota_change(self):
        for condition in ('evidence', 'quota', 'stale'):
            with self.subTest(condition=condition):
                cfg, clock, journal, panel, system, manager = self.installed()
                p = manager.advance_plan(confirmation(Control(journal.load())), ATTESTATIONS)
                if condition == 'evidence':
                    p['advance_authorization']['old_config_sha256'] = 'f' * 64
                    code = 'ADVANCE_CONFIG_BINDING'
                elif condition == 'quota':
                    p['config']['clients'][0]['quota_bytes'] -= 1
                    p['advance_authorization']['new_config_sha256'] = parse_config(canonical(p['config'])).fingerprint
                    code = 'ADVANCE_SCHEDULE_ONLY'
                else:
                    manager.pause()
                    code = 'PLAN_STALE'
                p['sha256'] = candidate_digest(p)
                before, calls = journal.load(), list(system.calls)
                with self.assertRaisesRegex(ContractError, code):
                    manager.prepare(p)
                self.assertEqual(journal.load(), before)
                self.assertEqual(system.calls, calls)
                self.assertFalse(panel.writes)

    def test_prepare_cancel_keeps_old_authorization_usage_and_history(self):
        cfg, clock, journal, panel, system, manager = self.installed(completed=True)
        before = Control(journal.load())
        responses, posts = copy.deepcopy(panel.responses), list(panel.writes)
        p = manager.advance_plan(confirmation(before), ATTESTATIONS)
        manager.prepare(p)
        self.assertEqual(manager.cancel(p)['result'], 'PREPARED_CHANGE_CANCELLED')
        current = Control(journal.load())
        self.assertEqual(current.config, cfg)
        self.assertEqual(current.next_authorization(), before.next_authorization())
        self.assertEqual(current.ledgers, before.ledgers)
        self.assertEqual(panel.responses, responses)
        self.assertEqual(panel.writes, posts)
        self.assertEqual(system.timer, 'paused')
        manager.resume()
        self.assertEqual(system.timer, 'waiting')

    def test_lost_response_history_and_failed_maintenance_block_new_plan(self):
        for condition in ('pending', 'failed'):
            with self.subTest(condition=condition):
                cfg, clock, journal, panel, system, manager = self.installed()
                if condition == 'pending':
                    clock.set(cfg.data['schedule']['first_boundary_utc'])
                    def lost(stage, key):
                        if stage == 'after_send':
                            raise ContractError('SYNTHETIC_LOST_RESPONSE')
                    panel.hook = lost
                    with self.assertRaisesRegex(ContractError, 'LOST_RESPONSE'):
                        execute(journal, lambda _: panel, system, clock)
                    code = 'HISTORY_UNRESOLVED'
                else:
                    p = manager.advance_plan(confirmation(Control(journal.load())), ATTESTATIONS)
                    def failed(stage):
                        if stage == 'before_pause':
                            raise ContractError('SYNTHETIC_PAUSE_FAILURE')
                    system.hook = failed
                    with self.assertRaisesRegex(ContractError, 'PAUSE_FAILURE'):
                        manager.prepare(p)
                    code = 'MAINTENANCE_INCOMPLETE'
                e = confirmation(Control(journal.load()))
                before, posts = journal.load(), list(panel.writes)
                with self.assertRaisesRegex(ContractError, code):
                    manager.advance_plan(e, ATTESTATIONS)
                self.assertEqual(journal.load(), before)
                self.assertEqual(panel.writes, posts)

    def test_apply_expired_advance_stays_prepared_without_install(self):
        cfg, clock, journal, panel, system, manager = self.installed()
        p = manager.advance_plan(confirmation(Control(journal.load())), ATTESTATIONS)
        manager.prepare(p)
        clock.set('2026-11-22T04:45:01Z')
        before, calls = journal.load(), list(system.calls)
        with self.assertRaisesRegex(ContractError, 'PLAN_EXPIRED|MAINTENANCE_NEAR_BOUNDARY'):
            manager.apply(p)
        self.assertEqual(journal.load(), before)
        self.assertEqual(system.calls, calls)
        self.assertEqual(Control(journal.load()).maintenance['stage'], 'prepared')
        self.assertFalse(panel.writes)

    def test_prepare_rechecks_future_window_after_panel_reads_before_pausing(self):
        for end in ('2026-11-22T04:45:00Z', '2026-11-22T05:15:01Z'):
            with self.subTest(end=end):
                cfg, clock, journal, panel, system, manager = self.installed()
                if system.timer == 'paused':
                    manager.resume()
                plan = manager.advance_plan(confirmation(Control(journal.load())), ATTESTATIONS)
                clock.set('2026-11-22T04:44:59Z')
                panel.hook = lambda *args: clock.set(end)
                before, calls = journal.load(), list(system.calls)
                with self.assertRaisesRegex(ContractError, 'PLAN_EXPIRED'):
                    manager.prepare(plan)
                self.assertEqual(journal.load(), before)
                self.assertEqual(system.calls, calls)
                self.assertEqual(system.timer, 'waiting')
                self.assertFalse(panel.writes)

    def test_equivalent_whole_second_boundaries_survive_prepare_apply_and_replay(self):
        for field in ('old_boundary_utc', 'new_boundary_utc'):
            with self.subTest(field=field):
                cfg, clock, journal, panel, system, manager = self.installed()
                proof = confirmation(Control(journal.load()))
                proof[field] = proof[field].replace('Z', '.000Z')
                plan = manager.advance_plan(proof, ATTESTATIONS)
                self.assertEqual(plan['effective_boundary_utc'], TARGET)
                manager.prepare(plan)
                self.assertEqual(manager.apply(plan)['result'], 'INSTALLED_PAUSED')
                current = Control(journal.load())
                self.assertEqual(stamp(current.next_authorization()[1]), TARGET)
                self.assertEqual(current.transitions[-1]['advance_authorization']['evidence'], proof)
                self.assertFalse(panel.writes)

    def test_ordinary_change_plan_keeps_panel_instructions(self):
        cfg, clock, journal, panel, system, manager = self.installed()
        revised = cfg.data
        revised['revision'] += 1
        plan = manager.plan(parse_config(canonical(revised)), 'paused', ATTESTATIONS)
        self.assertEqual(plan['schema_version'], 'vps-kit.traffic.plan/v1')
        self.assertEqual(plan['changes']['quota_change_method'], 'MANUAL_PANEL_AFTER_PREPARE')
        self.assertTrue(plan['changes']['panel_api_may_restart_xray'])

    def test_replay_independently_rejects_changed_authorization(self):
        cfg, clock, journal, panel, system, manager = self.installed()
        p = manager.advance_plan(confirmation(Control(journal.load())), ATTESTATIONS)
        manager.prepare(p)
        manager.apply(p)
        original = journal.load()
        for key, value, code in (('old_config_sha256', 'f' * 64, 'ADVANCE_CONFIG_BINDING'),
                                 ('new_config_sha256', 'f' * 64, 'ADVANCE_CONFIG_BINDING'),
                                 ('confirmed_at_utc', TARGET, 'ADVANCE_NOT_FUTURE')):
            with self.subTest(key=key):
                events = copy.deepcopy(original.events)
                transition = next(e['payload'] for e in reversed(events) if e['kind'] == 'transition')
                transition['advance_authorization'][key] = value
                with self.assertRaisesRegex(ContractError, code):
                    Control(JournalView(events, original.head))

    def test_history_floor_blocks_advance_after_skip(self):
        cfg, clock, journal, panel, system, manager = self.installed()
        manager.pause()
        clock.set('2026-11-23T12:00:00Z')
        manager.resume('2026-12-22T20:44:25Z')
        before = journal.load()
        with self.assertRaisesRegex(ContractError, 'ADVANCE_HISTORY_FLOOR'):
            manager.advance_plan(confirmation(Control(before), '2026-12-22T05:00:00Z'), ATTESTATIONS)
        self.assertEqual(journal.load(), before)
        self.assertFalse(panel.writes)

    def test_imported_history_boundary_is_a_floor_even_without_native_ledgers(self):
        class Imported:
            ledgers = {}
            transitions = []
            legacy_import = {'history': {'records': [{'boundary_utc': TARGET}]}}
            @staticmethod
            def unresolved():
                return []
        with self.assertRaisesRegex(ContractError, 'ADVANCE_REUSES_HISTORY'):
            history_guard(Imported(), 1, utc(TARGET, 'TIME'))
        history_guard(Imported(), 1, utc(TARGET, 'TIME') + timedelta(seconds=1))
