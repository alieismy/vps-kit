"""通过 CLI 验证下载后的报告副本，所有网络数据均为合成输入。"""
import copy
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from test_reality_discovery import institution, sample, source_fixture
from vps_kit.cli import main
from vps_kit.reality import discovery, probe, recommendation, sources, verification
from vps_kit.traffic.contracts import MAX_BYTES, ContractError, json_load


VPS = '9.9.9.9'
OTHER = '19.9.9.90'  # 含相同子串的另一个地址也必须原样保留。


def measured_report():
    client = source_fixture()
    client.timeout = 1
    client.regional_mirrors.return_value = []
    client.institutions.return_value = ([institution()], {
        'queries': [{'type': 'education', 'error': None, 'urls': ['https://example.invalid/?bbox=private-box']}]})
    client.geocode.return_value = [{'city': 'private-city', 'country': 'US', 'latitude': 34.05,
                                    'longitude': -118.24, 'source': 'https://example.invalid/?name=private-city',
                                    'accuracy': 'CITY_CENTER_NOT_DATACENTER'}]
    client.addresses.side_effect = lambda name: [VPS, OTHER]
    client.network.side_effect = lambda ip: {'asns': [906], 'prefix': ip + '/32',
                                              'source': 'https://example.invalid/?resource=' + ip}
    with patch.object(probe, 'create_context', return_value=Mock()), \
            patch.object(verification, 'current_addresses', return_value=[VPS, OTHER]), \
            patch.object(probe, 'probe_address', side_effect=sample), \
            patch.object(verification, 'http_headers', return_value={'disposition': 'OK', 'hints': []}):
        return recommendation.recommend(client, VPS, center=None, location='private-city, US',
                                        extra_domains=['campus.example'], limit=1)


class ReportSharingTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.source = Path(directory) / 'private report.json'
        self.dest = Path(directory) / 'copy.json'
        self.report = measured_report()

    def export(self, raw, target=None):
        self.source.write_bytes(raw)
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sources, 'PublicSources', side_effect=AssertionError('network')), \
                patch('sys.stdout', out), patch('sys.stderr', err):
            code = main(['reality', 'redact', '--from-report', str(self.source),
                         '--output', str(target or self.dest)])
        self.assertEqual(self.source.read_bytes(), raw)
        for value in (VPS, 'private-city', str(self.source), 'private report.json'):
            self.assertNotIn(value, out.getvalue() + err.getvalue())
        return code, json.loads(out.getvalue())

    def test_actual_partial_recommendation_preserves_evidence_without_vps_identifiers(self):
        original = self.report
        self.assertEqual(original['result'], 'RECOMMENDATION_PARTIAL')
        self.assertEqual(original['discovery']['not_matched'][0]['address'], VPS)
        self.assertIn(VPS, original['ranking']['shortlist'][0]['domain_ipv4']['expected_addresses'])
        self.assertIn('distance_km', original['ranking']['evaluations'][0]['institutions'][0])
        code, result = self.export(json.dumps(original).encode('utf-8-sig'))
        self.assertEqual((code, result['result'], result['script_writes']), (0, 'REPORT_REDACTED', 1))
        raw = self.dest.read_text(encoding='utf-8')
        report = json.loads(raw)
        self.assertNotIn('private-box', raw)
        self.assertNotIn('private-city', raw)
        self.assertNotIn('distance_km', raw)
        self.assertNotIn('latitude', raw)
        self.assertNotIn(VPS, raw.replace(OTHER, ''))
        self.assertEqual(report['schema'], 'vps-kit.reality-share/v1')
        self.assertEqual(report['source_schema'], original['schema'])
        self.assertEqual(report['result'], original['result'])
        self.assertEqual(report['discovery']['vps_network'], {'asns': [906]})
        self.assertEqual(report['verification']['results'][0]['samples'], original['verification']['results'][0]['samples'])
        self.assertEqual(report['verification']['issues'][0]['code'], 'CURRENT_ADDRESSES_UNTESTED')
        for key in ('sni', 'address', 'tier', 'median_connect_tls_ms', 'adoption_status', 'reasons', 'prefix'):
            self.assertEqual(report['ranking']['shortlist'][0][key], original['ranking']['shortlist'][0][key])
        self.assertEqual(report['ranking']['shortlist'][0]['address'], OTHER)

    def test_legacy_discovery_batch_location_url_and_verification_are_supported(self):
        found = self.report['discovery']
        found['schema'] = discovery.SCHEMA
        found['location']['source'] = 'https://example.invalid/' + VPS + '/json'
        found['batch'] = {'number': 1, 'total': 1, 'original_candidate_count': 1}
        verified = self.report['verification']
        verified.update(result='CANCELLED', vps_network=None)
        for index, original in enumerate((found, verified)):
            target = self.dest.with_name(f'shared-{index}.json')
            with self.subTest(schema=original['schema']):
                code, result = self.export(json.dumps(original).encode(), target)
                self.assertEqual(code, 0, result)
                shared = target.read_text(encoding='utf-8')
                self.assertNotIn(VPS, shared.replace(OTHER, ''))
                self.assertEqual(json.loads(shared)['source_schema'], original['schema'])
                self.assertEqual(json.loads(shared)['result'], original['result'])
                self.assertIn(OTHER, shared)
        with self.assertRaisesRegex(sources.ProbeError, 'CANDIDATE_FILE_INVALID'):
            verification.read_candidates(self.dest.with_name('shared-0.json'))

    def test_rejects_inconsistent_empty_invalid_and_unsupported_input_before_create(self):
        inconsistent = copy.deepcopy(self.report)
        inconsistent['verification']['vps_ipv4'] = '1.1.1.1'
        bad_address = dict(self.report['verification'], vps_ipv4=1234567)
        extra = dict(self.report, unrecognized='https://example.invalid/?resource=' + VPS)
        missing = dict(self.report, ranking=None)
        for raw in (b'', b'{', b'[]', b'{"schema":"a","schema":"b"}', b'{"value":NaN}',
                    *(json.dumps(obj).encode() for obj in (inconsistent, missing, extra, bad_address,
                      {'schema': recommendation.SCHEMA, 'result': 'LOCATION_SELECTION_REQUIRED'},
                      {'schema': 'unknown', 'vps_ipv4': VPS}))):
            with self.subTest(size=len(raw)):
                code, result = self.export(raw)
                self.assertEqual((code, result['result']), (2, 'FAIL'))
                self.assertNotEqual(result['code'], 'CLI_ARGUMENTS')
                self.assertFalse(self.dest.exists())

    def test_protects_original_and_existing_output(self):
        raw = json.dumps(self.report).encode()
        self.dest.write_bytes(b'existing')
        for target in (self.source, self.dest):
            code, result = self.export(raw, target)
            self.assertEqual((code, result['code']), (2, 'REPORT_OUTPUT_EXISTS'))
            self.assertEqual(self.dest.read_bytes(), b'existing')

    def test_large_report_is_local_to_redaction_and_does_not_change_default_json_limits(self):
        raw = b' ' * MAX_BYTES + json.dumps(self.report).encode()
        with self.assertRaisesRegex(ContractError, 'JSON_SIZE'):
            json_load(raw)
        code, result = self.export(raw)
        self.assertEqual((code, result['result']), (0, 'REPORT_REDACTED'))
        shared = self.dest.read_bytes()
        code, result = self.export(shared, self.dest.with_name('second.json'))
        self.assertEqual((code, result['code']), (2, 'REPORT_SCHEMA_UNSUPPORTED'))
        self.assertFalse(self.dest.with_name('second.json').exists())

    def test_offline_export_does_not_import_probe_or_require_ssl(self):
        self.source.write_text(json.dumps(self.report), encoding='utf-8')
        code = """import sys
sys.path.insert(0, sys.argv[1])
sys.modules['ssl'] = None
def offline_only(event, args):
    if event.startswith('socket.') or event == 'subprocess.Popen':
        raise AssertionError('offline export')
sys.addaudithook(offline_only)
from vps_kit.cli import main
result = main(['reality', 'redact', '--from-report', sys.argv[2], '--output', sys.argv[3]])
assert 'vps_kit.reality.probe' not in sys.modules
sys.exit(result)
"""
        src = Path(__file__).resolve().parents[2] / 'src'
        child = subprocess.run([sys.executable, '-I', '-B', '-c', code, str(src), str(self.source), str(self.dest)],
                               capture_output=True, timeout=30)
        self.assertEqual(child.returncode, 0, child.stderr)
        self.assertEqual(json.loads(child.stdout)['result'], 'REPORT_REDACTED')
        self.assertEqual(json.loads(self.dest.read_bytes())['purpose'], 'SHARE_ONLY')

    def test_interrupted_sync_never_reports_a_confirmed_copy_or_retries(self):
        with patch('os.fsync', side_effect=OSError('failure')) as sync:
            code, result = self.export(json.dumps(self.report).encode())
        self.assertEqual((code, result['code']), (3, 'REPORT_OUTPUT_NOT_CONFIRMED'))
        self.assertFalse(result['automatic_retry'])
        sync.assert_called_once()
        self.assertTrue(self.dest.exists())
        self.assertNotIn(VPS, self.dest.read_text(encoding='utf-8').replace(OTHER, ''))
