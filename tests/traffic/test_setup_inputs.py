"""D1.1 T01/T02/T03/T05/T06/T12：请求和发现的真实解析边界。"""
import copy
import io
import unittest
from unittest.mock import patch

from support import config_data, fixture_data
from p2_support import ATTESTATIONS
from vps_kit.traffic.config import parse_config
from vps_kit.traffic.contracts import ContractError, canonical
from vps_kit.traffic.discovery import FixtureReader
from vps_kit.traffic.execution import observe
from vps_kit.traffic.maintenance import admissible
from vps_kit.traffic.panel import ReadEndpoint
from vps_kit.traffic.panel_http import LocalPanelReader, ProcessResult
from vps_kit.traffic.setup_discovery import CandidateDiscovery
from vps_kit.traffic.setup_inputs import REQUEST_SCHEMA, budget, candidate_config, parse_request, same_business
from vps_kit.traffic.setup_commands import interactive_request


def request_for(cfg):
    d = cfg.data
    schedule = copy.deepcopy(d['schedule'])
    schedule.setdefault('kind', 'monthly-calendar')
    return {'schema': REQUEST_SCHEMA, 'panel_url': d['panel']['url'],
            'connect_address': d['panel']['connect_address'], 'allow_loopback_http': d['panel']['allow_loopback_http'],
            'inbound_id': d['inbound']['id'],
            'provider': {k: d['provider'][k] for k in ('amount', 'unit', 'reserve_percent')} | {'unit_confirmed': True},
            'quota_selection': 'calculated', 'schedule': schedule, 'inbound_policy': d['inbound']['policy'],
            'client_policies': [{'record_id': c['record_id'], 'policy': c['policy']} for c in d['clients']],
            'activation': 'paused', 'attestations': dict(ATTESTATIONS), 'boundary_confirmed': True}


def inventory_for(cfg, fixture=None):
    discovery = CandidateDiscovery(cfg.data['panel'], FixtureReader(fixture or fixture_data(cfg.data), cfg))
    return discovery, discovery.select(cfg.data['inbound']['id'])


class SetupInputTests(unittest.TestCase):
    def setUp(self):
        self.cfg = parse_config(canonical(config_data()))
        self.request = request_for(self.cfg)
        _, self.inventory = inventory_for(self.cfg)

    def candidate(self, request=None, inventory=None, old=None):
        return candidate_config(request or self.request, inventory or self.inventory,
                                self.cfg.data['host_id_sha256'], self.cfg.data['panel']['version'], old)

    def test_strict_fields_confirmation_types_and_http_optin(self):
        for key in ('connect_address', 'allow_loopback_http'):
            request = copy.deepcopy(self.request); del request[key]
            with self.assertRaises(ContractError): parse_request(request, '3.7.0')
        for changes in ({'inbound_id': True}, {'boundary_confirmed': 1}, {'allow_loopback_http': 1}):
            with self.assertRaises(ContractError): parse_request(self.request | changes, '3.7.0')
        request = self.request | {'panel_url': 'http://127.0.0.1:2053/test'}
        with self.assertRaisesRegex(ContractError, 'CONFIG_HTTP_LOOPBACK_ONLY'): parse_request(request, '3.7.0')
        self.assertTrue(parse_request(request | {'allow_loopback_http': True}, '3.7.0')['allow_loopback_http'])
        with self.assertRaisesRegex(ContractError, 'CONFIG_IP_TARGET'):
            parse_request(request | {'connect_address': '::1', 'allow_loopback_http': True}, '3.7.0')
        self.assertEqual(parse_request(self.request | {'connect_address': '::1'}, '3.7.0')['connect_address'], '::1')

    def test_decimal_units_reserve_rounding_and_invalid_amounts(self):
        self.assertEqual(budget({'amount': '500', 'unit': 'GB', 'reserve_percent': 0}), 250_000_000_000)
        self.assertEqual(budget({'amount': '500', 'unit': 'GiB', 'reserve_percent': 0}), 250 * 2**30)
        self.assertEqual(budget({'amount': '1.000000001', 'unit': 'GB', 'reserve_percent': 0}), 500_000_000)
        self.assertEqual(budget({'amount': '500', 'unit': 'GB', 'reserve_percent': 10}, 100), 224_999_999_950)
        for amount in ('NaN', 'Infinity', '0', '1e3', 500.0, True, '1.0000000001'):
            with self.assertRaises(ContractError): budget({'amount': amount, 'unit': 'GB', 'reserve_percent': 0})
        with self.assertRaisesRegex(ContractError, 'CONFIG_PROVIDER_BYTES'):
            budget({'amount': '1.000000001', 'unit': 'GiB', 'reserve_percent': 0})

    def test_keep_lower_must_be_explicit_unlimited_and_over_budget_reject(self):
        inventory = copy.deepcopy(self.inventory)
        inventory['inbound']['quota_bytes'] -= 1
        with self.assertRaisesRegex(ContractError, 'PREFLIGHT_QUOTA_SELECTION'): self.candidate(inventory=inventory)
        cfg, report = self.candidate(self.request | {'quota_selection': 'keep-current-lower'}, inventory)
        self.assertEqual(cfg.data['inbound']['quota_bytes'], inventory['inbound']['quota_bytes'])
        self.assertEqual(report['actual_quota_bytes'], inventory['inbound']['quota_bytes'])
        from decimal import Decimal
        self.assertEqual(Decimal(report['actual_quota_units']['GiB']) * 2**30, inventory['inbound']['quota_bytes'])
        for value in (0, 500 * 2**30):
            inventory['inbound']['quota_bytes'] = value
            with self.assertRaisesRegex(ContractError, 'PANEL_ALIGNMENT_REQUIRED'): self.candidate(inventory=inventory)

    def test_existing_v1_identity_first_boundary_and_manual_model_preserved(self):
        cfg, _ = self.candidate(old=self.cfg)
        self.assertTrue(same_business(self.cfg, cfg))
        request = copy.deepcopy(self.request)
        request['schedule']['first_boundary_utc'] = '2027-02-22T20:44:25Z'
        with self.assertRaisesRegex(ContractError, 'SWITCH_FIRST_BOUNDARY_CHANGED'): self.candidate(request, old=self.cfg)
        data = self.cfg.data; data['provider']['model'] = 'manual'
        old = parse_config(canonical(data))
        changed, _ = self.candidate(old=old)
        self.assertEqual(changed.data['provider']['model'], 'manual')

    def test_new_monthly_and_fixed_days_schema_and_range(self):
        self.assertTrue(self.candidate()[0].data['schema_version'].endswith('/v2'))
        for days, schema in ((30, '/v2'), (7, '/v3')):
            schedule = {'kind': 'fixed-interval', 'interval_days': days, 'anchor_local': '2027-01-22T15:44:25',
                        'timezone': 'America/Toronto', 'first_boundary_utc': '2027-01-22T20:44:25Z'}
            cfg, _ = self.candidate(self.request | {'schedule': schedule})
            self.assertTrue(cfg.data['schema_version'].endswith(schema))
            self.assertEqual(cfg.data['schedule']['interval_seconds'], days * 86400)
            self.assertNotIn('interval_days', cfg.data['schedule'])
        for days in (True, 1.5, 0, -1, 2**63):
            with self.assertRaises(ContractError): self.candidate(self.request | {'schedule': schedule | {'interval_days': days}})

    def test_discovery_full_collection_shared_remote_and_bad_types(self):
        fixture = fixture_data(self.cfg.data)
        detail = fixture['responses'][ReadEndpoint.CLIENT.path('sample-a')]['obj']
        detail['inboundIds'].append(99)
        with self.assertRaisesRegex(ContractError, 'API_CLIENT_ASSOCIATION'): inventory_for(self.cfg, fixture)
        for mutation in ({'nodeId': 2}, {'protocol': 'vmess'}, {'originNodeGuid': 'remote'}):
            fixture = fixture_data(self.cfg.data)
            fixture['responses'][ReadEndpoint.INBOUNDS.path()]['obj'][0].update(mutation)
            discovery = CandidateDiscovery(self.cfg.data['panel'], FixtureReader(fixture, self.cfg))
            self.assertFalse(discovery.rows[0]['selectable'])
            with self.assertRaisesRegex(ContractError, 'PREFLIGHT_INBOUND_NOT_SELECTABLE'): discovery.select(7)
        fixture = fixture_data(self.cfg.data)
        fixture['responses'][ReadEndpoint.INBOUNDS.path()]['obj'][0]['id'] = True
        with self.assertRaisesRegex(ContractError, 'API_INBOUND_ID'): inventory_for(self.cfg, fixture)

    def test_311_origin_is_compared_to_independent_status(self):
        cfg = parse_config(canonical(config_data('3.11.0')))
        fixture = fixture_data(cfg.data)
        guid = '11111111-1111-4111-8111-111111111111'
        fixture['responses'][ReadEndpoint.INBOUNDS.path()]['obj'][0]['originNodeGuid'] = guid
        fixture['responses'][ReadEndpoint.STATUS.path()] = {'success': True, 'obj': {'panelGuid': guid}}
        discovery, _ = inventory_for(cfg, fixture)
        self.assertTrue(discovery.rows[0]['selectable'])
        self.assertEqual(discovery.reader.attempts, 6)
        fixture['responses'][ReadEndpoint.STATUS.path()]['obj']['panelGuid'] = '22222222-2222-4222-8222-222222222222'
        discovery = CandidateDiscovery(cfg.data['panel'], FixtureReader(fixture, cfg))
        self.assertEqual(discovery.rows[0]['code'], 'API_REMOTE_ORIGIN')

    def test_mixed_hold_passes_but_nonhold_exhausted_or_all_hold_refuse(self):
        fixture = fixture_data(self.cfg.data)
        fixture['responses'][ReadEndpoint.INBOUNDS.path()]['obj'][0]['settings']['clients'][1]['enable'] = False
        fixture['responses'][ReadEndpoint.CLIENT.path('sample-b')]['obj']['client']['enable'] = False
        fixture['responses'][ReadEndpoint.TRAFFIC.path('sample-b')]['obj']['enable'] = False
        request = copy.deepcopy(self.request); request['client_policies'][1]['policy'] = 'hold'
        cfg, _ = self.candidate(request)
        admissible(cfg, observe(cfg, FixtureReader(fixture, cfg)))
        for client in request['client_policies']: client['policy'] = 'hold'
        with self.assertRaisesRegex(ContractError, 'CONFIG_NO_MANAGED_CLIENT'): self.candidate(request)
        fixture['responses'][ReadEndpoint.TRAFFIC.path('sample-a')]['obj']['up'] = cfg.data['clients'][0]['quota_bytes']
        with self.assertRaisesRegex(ContractError, 'INSTALL_CLIENT_NOT_AVAILABLE'):
            admissible(cfg, observe(cfg, FixtureReader(fixture, cfg)))

    def test_interactive_and_batch_produce_same_business_request(self):
        from datetime import datetime, timezone
        answers = {'厂商流量额度': '500', '单位 GB=10^9 bytes，GiB=2^30 bytes': 'GiB',
                   '入站策略 stop/quota-recovery（后者明确授权满足条件时恢复）': 'stop',
                   '客户端 1 策略 stop/quota-recovery/hold': 'stop', '客户端 2 策略 stop/quota-recovery/hold': 'quota-recovery',
                   '应用后调度 paused/enabled（已暂停任务须保持paused）': 'paused'}
        with patch('vps_kit.traffic.setup_commands.prompt', side_effect=lambda label, default=None: answers.get(label, str(default))), \
             patch('vps_kit.traffic.setup_commands.number', return_value=0), \
             patch('vps_kit.traffic.setup_commands.yes', return_value=True), \
             patch('vps_kit.traffic.setup_commands.interactive_schedule', return_value=self.request['schedule']), \
             patch('sys.stderr', new=io.StringIO()) as stderr:
            result = interactive_request(self.cfg.data['panel'], self.inventory, None, datetime.now(timezone.utc))
        self.assertEqual(parse_request(result, '3.7.0'), parse_request(self.request, '3.7.0'))
        self.assertIn('不能证明对象因额度耗尽而停用', stderr.getvalue())
        self.assertIn('暂停任务或将客户端设为hold', stderr.getvalue())

    def test_discovery_transport_budget_tls_and_token_not_in_args(self):
        calls = []
        def execute(args, **kwargs):
            calls.append((args, kwargs))
            return ProcessResult(0, b'{}\n200')
        reader = LocalPanelReader.for_discovery(self.cfg.data['panel'], 'A' * 48, execute)
        for _ in range(33): reader.get(ReadEndpoint.INBOUNDS)
        with self.assertRaisesRegex(ContractError, 'API_CALL_BUDGET'): reader.get(ReadEndpoint.INBOUNDS)
        self.assertTrue(all('POST' not in args and '--insecure' not in args and 'A' * 48 not in str(args) for args, _ in calls))
        self.assertTrue(all(args[args.index('--retry') + 1] == '0' for args, _ in calls))
