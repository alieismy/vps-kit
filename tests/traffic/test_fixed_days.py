"""D1.1 T03/T04/T13：N天日历与有限能力升级的离线模型验收。"""
import copy
from datetime import timedelta
import io
from pathlib import Path
import tempfile
import unittest
import zipfile

from p2_support import ATTESTATIONS
from p3_support import TOKEN_A, harness, package
from support import config_data
from vps_kit.traffic.calendar import (anchor_from_local, expressions, next_boundary, next_wakeup,
                                    preview, stamp, switching_boundary, walk)
from vps_kit.traffic.config import SCHEMA_V2, SCHEMA_V3, parse_config
from vps_kit.traffic.contracts import ContractError, MAX_INT, canonical, json_load, utc
from vps_kit.traffic.control import Control
from vps_kit.traffic.execution import execute
from vps_kit.traffic.journal import JournalView
from vps_kit.traffic.maintenance import Maintenance
from vps_kit.traffic.package import (A6_CONTRACTS, CONTRACTS, OLD_CONTRACTS,
                                   history_supported, sha, verify)


def fixed(days=7, anchor='2027-02-01T15:44:25Z'):
    data = config_data()
    data['schema_version'] = SCHEMA_V2 if days == 30 else SCHEMA_V3
    data['schedule'] = {'kind': 'fixed-interval', 'anchor_utc': anchor,
                        'interval_seconds': days * 86400, 'timezone': 'America/Toronto',
                        'first_boundary_utc': anchor}
    return parse_config(canonical(data))


def capabilities(raw, contracts):
    """只修改合成包能力标签；此模型不冒充真实旧程序读取证明。"""
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        files = {n: archive.read(n) for n in archive.namelist()}
    manifest = json_load(files['manifest.json'])
    manifest['contracts'] = contracts
    files['manifest.json'] = canonical(manifest).encode()
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w') as archive:
        for name, value in files.items():
            archive.writestr(name, value)
    result = output.getvalue()
    verify(result, sha(result))
    return result


class FixedDaysCalendarTests(unittest.TestCase):
    def test_days_grid_daily_wakeup_and_no_delay_drift(self):
        for days in (1, 7, 30, 31, 365):
            with self.subTest(days=days):
                cfg = fixed(days)
                schedule = cfg.data['schedule']
                anchor = utc(schedule['anchor_utc'], 'TIME')
                expected = [anchor + timedelta(days=days * n) for n in range(24)]
                self.assertEqual(walk(schedule, anchor, inclusive=True), expected)
                self.assertEqual(next_boundary(schedule, anchor + timedelta(seconds=200)), expected[1])
                self.assertEqual(next_boundary(schedule, anchor + timedelta(days=days, seconds=200)), expected[2])
                self.assertEqual(next_wakeup(schedule, anchor), anchor + timedelta(days=1))
                self.assertEqual(expressions(schedule), ['*-*-* 15:44:25 UTC'])

    def test_schema_isolation_and_integer_interval_boundaries(self):
        for value in (True, 0, -86400, 86401, 86400.0, MAX_INT + 1, 2592000):
            bad = fixed().data
            bad['schedule']['interval_seconds'] = value
            with self.subTest(value=value), self.assertRaises(ContractError):
                parse_config(canonical(bad))
        bad = fixed().data
        bad['schema_version'] = SCHEMA_V2
        with self.assertRaisesRegex(ContractError, 'CONFIG_INTERVAL'):
            parse_config(canonical(bad))
        bad = fixed().data
        bad['schedule']['first_boundary_utc'] = '2027-02-02T15:44:25Z'
        with self.assertRaisesRegex(ContractError, 'CONFIG_BOUNDARY_ALIGNMENT'):
            parse_config(canonical(bad))
        bad = config_data()
        bad['schema_version'] = SCHEMA_V3
        bad['schedule']['kind'] = 'monthly-calendar'
        with self.assertRaisesRegex(ContractError, 'CONFIG_SCHEDULE_VERSION'):
            parse_config(canonical(bad))

    def test_large_interval_and_late_datetime_fail_as_contract_errors(self):
        cfg = fixed(MAX_INT // 86400)
        with self.assertRaisesRegex(ContractError, 'CALENDAR_RANGE'):
            preview(cfg, utc('2027-01-20T12:00:00Z', 'TIME'))
        cfg = fixed(7, '9999-12-24T15:44:25Z')
        with self.assertRaisesRegex(ContractError, 'CALENDAR_RANGE'):
            preview(cfg, utc('9999-12-20T12:00:00Z', 'TIME'))

    def test_dst_leap_and_remote_first_preview_preserve_utc_grid(self):
        cfg = fixed(7, anchor_from_local('2028-02-22T15:44:25', 'America/Toronto'))
        data = cfg.data
        anchor = utc(data['schedule']['anchor_utc'], 'TIME')
        data['schedule']['first_boundary_utc'] = stamp(anchor + timedelta(days=700))
        cfg = parse_config(canonical(data))
        report = preview(cfg, anchor - timedelta(days=1), 'Asia/Singapore')
        self.assertEqual(report['first_allowed_next_24_utc'][0], data['schedule']['first_boundary_utc'])
        points = report['next_24']
        self.assertTrue(any('2028-02-29' in p['utc'] for p in points))
        self.assertGreater(len({p['provider'][-6:] for p in points}), 1)
        self.assertEqual({int((utc(b['utc'], 'TIME') - utc(a['utc'], 'TIME')).total_seconds())
                          for a, b in zip(points, points[1:])}, {7 * 86400})
        for local in ('2027-03-14T02:30:00', '2027-11-07T01:30:00'):
            with self.subTest(local=local), self.assertRaisesRegex(ContractError, 'ANCHOR_DST_AMBIGUOUS_OR_MISSING'):
                anchor_from_local(local, 'America/Toronto')

    def test_versioned_config_bytes_and_switching_first_boundary(self):
        raw = canonical(config_data())
        self.assertEqual(parse_config(raw).canonical_json, raw)
        old = fixed(30)
        self.assertEqual(old.data['schema_version'], SCHEMA_V2)
        same = old.data
        same['revision'] += 1
        same['schedule']['timezone'] = 'Asia/Singapore'
        now = utc('2027-01-20T12:00:00Z', 'TIME')
        due = utc(old.data['schedule']['first_boundary_utc'], 'TIME')
        self.assertEqual(switching_boundary(old, parse_config(canonical(same)), now, due), due)
        same['schedule']['first_boundary_utc'] = stamp(due + timedelta(days=30))
        with self.assertRaisesRegex(ContractError, 'SWITCH_FIRST_BOUNDARY_CHANGED'):
            switching_boundary(old, parse_config(canonical(same)), now, due)

    def test_known_30_day_source_cannot_be_reinterpreted_as_n_days(self):
        from vmrack_support import config, harness as rack_harness, seed
        data = config().data
        data['schema_version'] = SCHEMA_V3
        data['schedule']['interval_seconds'] = 7 * 86400
        candidate = parse_config(canonical(data))
        with tempfile.TemporaryDirectory() as tmp:
            h = rack_harness(Path(tmp), candidate)
            evidence = seed(h)
            with self.assertRaisesRegex(ContractError, 'VMRACK_FIXED_REQUIRED'):
                h[4].collect_vmrack(candidate, evidence)


class FixedDaysUpgradeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.new = package(cls.root)
        cls.old = capabilities(package(cls.root, '0.3.0a2'), OLD_CONTRACTS)
        cls.a6 = capabilities(package(cls.root, '0.5.0a5'), A6_CONTRACTS)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def install(self, root, raw, cfg=None):
        h = harness(root, cfg)
        cfg, fs, clock, journal, backend, deployment = h
        plan = deployment.plan('install', cfg, raw, sha(raw), TOKEN_A, 'paused', ATTESTATIONS)
        deployment.apply(plan, raw, TOKEN_A)
        return h

    def upgrade(self, h, raw):
        cfg, fs, clock, journal, backend, deployment = h
        plan = deployment.plan('upgrade', cfg, raw, sha(raw), None, 'paused', ATTESTATIONS)
        deployment.apply(plan, raw)
        return plan

    def test_old_a6_new_chain_preserves_history_and_rejects_invalid_edges(self):
        with tempfile.TemporaryDirectory() as tmp:
            h = self.install(Path(tmp), self.old)
            self.upgrade(h, self.a6)
            prefix = copy.deepcopy(h[3].load().events)
            first_control = Control(h[3].load())
            disconnected = {**first_control.formats[0], 'to_contracts': CONTRACTS}
            with self.assertRaisesRegex(ContractError, 'FORMAT_TRANSITION'):
                Control(JournalView((*prefix, {'kind': 'format', 'payload': disconnected}), h[3].load().head))
            self.upgrade(h, self.new)
            view = h[3].load()
            control = Control(view)
            self.assertEqual(view.events[:len(prefix)], prefix)
            self.assertEqual([(f['from_contracts'], f['to_contracts']) for f in control.formats],
                             [(OLD_CONTRACTS, A6_CONTRACTS), (A6_CONTRACTS, CONTRACTS)])
            self.assertFalse(history_supported(control, A6_CONTRACTS))
            for source, target in ((CONTRACTS, A6_CONTRACTS), (CONTRACTS, CONTRACTS), (OLD_CONTRACTS, CONTRACTS)):
                payload = {**control.formats[-1], 'from_contracts': source, 'to_contracts': target}
                with self.subTest(source=source, target=target), self.assertRaisesRegex(ContractError, 'FORMAT_TRANSITION'):
                    Control(JournalView((*view.events, {'kind': 'format', 'payload': payload}), view.head))

    def test_a6_to_new_file_exit_and_execution_refusal(self):
        for executed in (False, True):
            with self.subTest(executed=executed), tempfile.TemporaryDirectory() as tmp:
                h = self.install(Path(tmp), self.a6)
                cfg, fs, clock, journal, backend, deployment = h
                plan = self.upgrade(h, self.new)
                if executed:
                    clock.set(cfg.data['schedule']['first_boundary_utc'])
                    execute(journal, lambda _: backend.panel, backend.new_system, clock)
                    clock.set('2027-01-23T12:00:00Z')
                head = journal.load().head
                images = {p: fs.image(p) for p in plan['before']}
                if executed:
                    with self.assertRaisesRegex(ContractError, 'ROLLBACK_FORMAT_INCOMPATIBLE'):
                        deployment.rollback(plan['operation_id'], cfg.data['task_id'])
                    self.assertEqual(journal.load().head, head)
                    self.assertEqual({p: fs.image(p) for p in plan['before']}, images)
                else:
                    result = deployment.rollback(plan['operation_id'], cfg.data['task_id'])
                    self.assertTrue(result['incompatible_format_file_exit'])
                    self.assertIsNone(deployment.log.read()[2]['active_release'])
                    self.assertEqual(backend.new_system.timer, 'paused')
                    self.assertEqual(journal.load().head, head)
                    with self.assertRaisesRegex(ContractError, 'DEPLOY_RELEASE_NOT_ACTIVE'):
                        deployment.guard(cfg)

    def test_v3_revision_preserves_upgrade_rollback_config_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            h = self.install(Path(tmp), self.a6)
            cfg, fs, clock, journal, backend, deployment = h
            plan = self.upgrade(h, self.new)
            data = cfg.data
            data['revision'] += 1
            data['schema_version'] = SCHEMA_V3
            data['schedule'] = fixed().data['schedule']
            candidate = parse_config(canonical(data))
            manager = Maintenance(journal, backend.new_system, lambda _: backend.panel, clock)
            change = manager.plan(candidate, 'paused', ATTESTATIONS)
            manager.prepare(change)
            manager.apply(change)
            with self.assertRaisesRegex(ContractError, 'ROLLBACK_CONFIG_CHANGED'):
                deployment.rollback(plan['operation_id'], cfg.data['task_id'])
            self.assertEqual(Control(journal.load()).config, candidate)
            self.assertFalse(backend.panel.writes)

    def test_new_fixed_install_ordinary_day_and_natural_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            h = self.install(Path(tmp), self.new, fixed())
            cfg, fs, clock, journal, backend, deployment = h
            first = utc(cfg.data['schedule']['first_boundary_utc'], 'TIME')
            clock.set(stamp(first - timedelta(days=1)))
            head = journal.load().head
            execute(journal, lambda _: backend.panel, backend.new_system, clock)
            self.assertEqual(journal.load().head, head)
            self.assertFalse(backend.panel.writes)
            clock.set(stamp(first))
            execute(journal, lambda _: backend.panel, backend.new_system, clock)
            control = Control(journal.load())
            self.assertEqual(control.next_authorization()[1], first + timedelta(days=7))
            writes = len(backend.panel.writes)
            execute(journal, lambda _: backend.panel, backend.new_system, clock)
            self.assertEqual(len(backend.panel.writes), writes)

    def test_a6_package_cannot_plan_v3_install(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg, fs, clock, journal, backend, deployment = harness(Path(tmp), fixed())
            with self.assertRaisesRegex(ContractError, 'DEPLOY_RELEASE_CONTRACT'):
                deployment.plan('install', cfg, self.a6, sha(self.a6), TOKEN_A, 'paused', ATTESTATIONS)
