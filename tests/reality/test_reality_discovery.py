"""离线契约：公开源失败、地理/ASN 分类、导入边界及固定 IP 验证。"""
import io
import json
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from vps_kit.cli import main
from vps_kit.reality import discovery, probe, sources, verification
from vps_kit.reality.inputs import ProbeError


def institution(domain='campus.example', lat=34.05, lon=-118.24, kind='education'):
    return {'id': 'https://ror.org/synthetic', 'status': 'active', 'types': [kind],
            'names': [{'types': ['ror_display'], 'value': 'Synthetic University'}],
            'domains': [domain], 'links': [{'type': 'website', 'value': 'https://www.' + domain}],
            'locations': [{'geonames_details': {'lat': lat, 'lng': lon}}]}


def source_fixture():
    obj = Mock(requests=0)
    obj.network.side_effect = lambda ip: {'asns': [906] if ip in ('1.1.1.1', '9.9.9.9') else [52], 'prefix': ip + '/32'}
    obj.location.return_value = {'latitude': 34.05, 'longitude': -118.24}
    obj.institutions.return_value = ([institution()], {'queries': [], 'truncated': False})
    obj.mirrors.return_value = ['same.example', 'different.example']
    obj.addresses.side_effect = lambda name: ['1.1.1.1'] if name == 'same.example' else ['8.8.8.8']
    return obj


def row(**changes):
    value = {'sni': 'cover.example', 'address': '1.1.1.1', 'groups': ['same_asn'], 'port': 443}
    value.update(changes)
    return value


def sample(candidate, address, timeout, context):
    return {'status': 'BASELINE_PASS', 'tcp_ms': 10, 'tls_ms': 20, 'address': address}


class SourceTests(unittest.TestCase):
    def test_public_addresses_and_finite_coordinates(self):
        for ip in ['127.0.0.1', '10.0.0.1', '169.254.169.254', '198.18.0.1', '224.0.0.1', '::1', '192.0.2.1']:
            with self.subTest(ip=ip), self.assertRaises(ProbeError):
                sources.public_ipv4(ip)
        for lat, lon in [('nan', 1), (1, 'inf'), (91, 0), (0, -181)]:
            with self.assertRaises(ProbeError):
                sources.coordinates(lat, lon)

    def test_network_keeps_multiple_origins_and_caches(self):
        client = sources.PublicSources()
        with patch.object(client, 'fetch', return_value={'data': {'asns': ['906', '52'], 'prefix': '1.1.1.0/24'}}) as fetch:
            self.assertEqual(client.network('1.1.1.1')['asns'], [52, 906])
            client.network('1.1.1.1')
            self.assertEqual(fetch.call_count, 1)
        for data in [{'asns': ['906'], 'prefix': '1.1.1.0/24'}, {'asns': '123', 'prefix': '8.8.8.0/24'},
                     {'asns': [], 'prefix': '8.8.8.0/24'}, {'asns': [906.5], 'prefix': '8.8.8.0/24'}]:
            with patch.object(client, 'fetch', return_value={'data': data}), self.assertRaises(ProbeError):
                client.network('8.8.8.8')

    def test_dns_private_mixed_answer_is_rejected(self):
        client = sources.PublicSources()
        with patch.object(client, 'fetch', return_value={'Status': 0, 'Answer': [
                {'type': 1, 'data': '1.1.1.1'}, {'type': 1, 'data': '127.0.0.1'}]}):
            with self.assertRaisesRegex(ProbeError, 'PUBLIC_IPV4_REQUIRED'):
                client.addresses('cover.example')

    def test_source_body_and_request_budgets(self):
        client = sources.PublicSources()
        response = MagicMock()
        response.__enter__.return_value.read.return_value = b'x' * (sources.MAX_RESPONSE + 1)
        with patch.object(client.opener, 'open', return_value=response):
            with self.assertRaisesRegex(ProbeError, 'SOURCE_RESPONSE_SIZE'):
                client.fetch('https://dns.google/resolve')
        client.requests = sources.MAX_REQUESTS
        with patch.object(client.opener, 'open', side_effect=AssertionError('network')):
            with self.assertRaisesRegex(ProbeError, 'SOURCE_REQUEST_BUDGET'):
                client.fetch('https://dns.google/resolve')

    def test_ror_keeps_first_page_on_later_error_and_queries_second_type(self):
        client = sources.PublicSources()
        page = {'items': [institution()] * 20, 'number_of_results': 30}
        with patch.object(client, 'fetch', side_effect=[page, ProbeError('SOURCE_HTTP_429'),
                                                       {'items': [], 'number_of_results': 0}]):
            rows, coverage = client.institutions(34, -118, 100, 2)
        self.assertEqual(len(rows), 20)
        self.assertTrue(coverage['truncated'])
        self.assertEqual(coverage['queries'][0]['error'], 'SOURCE_HTTP_429')
        self.assertIsNone(coverage['queries'][1]['error'])

    def test_directory_parses_only_domain_links(self):
        parser = sources.Links()
        parser.feed('<a href="https://mirror.example/debian">one</a><a href="/relative">two</a>'
                    '<a href="https://token@private.example/">three</a><a href="https://mirror.example/">four</a>')
        self.assertEqual(parser.domains, ['mirror.example'])


class DiscoveryTests(unittest.TestCase):
    def test_two_groups_do_not_confuse_institution_with_server_location(self):
        client = source_fixture()
        with patch.object(discovery, 'SEEDS', ()):
            report = discovery.discover(client, '9.9.9.9', extra_domains=['same.example'])
        self.assertEqual(report['groups']['same_asn'], ['same.example@1.1.1.1'])
        self.assertIn('www.campus.example@8.8.8.8', report['groups']['nearby_institutions'])
        self.assertNotIn('different.example@8.8.8.8', [r['id'] for r in report['candidates']])
        campus = next(r for r in report['candidates'] if r['sni'] == 'www.campus.example')
        self.assertEqual(campus['server_location'], 'NOT_VERIFIED')
        self.assertEqual(campus['institutions'][0]['distance_basis'], 'INSTITUTION_NOT_SERVER')
        self.assertEqual(report['validation'], 'NOT_TESTED')

    def test_geo_failure_preserves_same_asn_and_explicit_center_skips_geo(self):
        client = source_fixture()
        client.location.side_effect = ProbeError('SOURCE_HTTP_429')
        with patch.object(discovery, 'SEEDS', ()):
            result = discovery.discover(client, '9.9.9.9')
        self.assertEqual(result['result'], 'DISCOVERY_PARTIAL')
        self.assertTrue(result['groups']['same_asn'])
        self.assertFalse(result['groups']['nearby_institutions'])
        client.location.reset_mock()
        with patch.object(discovery, 'SEEDS', ()):
            result = discovery.discover(client, '9.9.9.9', center=(34.05, -118.24))
        client.location.assert_not_called()
        self.assertTrue(result['groups']['nearby_institutions'])

    def test_exact_radius_and_invalid_record_handling(self):
        found, rejected = discovery.institution_candidates(
            [institution(), institution(lat=40), {'bad': 'record'}], (34.05, -118.24), 100)
        self.assertEqual(len(found), 1)
        self.assertEqual(rejected, 1)

    def test_vps_own_address_is_not_a_target(self):
        client = source_fixture()
        client.addresses.side_effect = lambda name: ['9.9.9.9']
        with patch.object(discovery, 'SEEDS', ()):
            result = discovery.discover(client, '9.9.9.9')
        self.assertFalse(result['candidates'])
        self.assertTrue(all(x['code'] == 'SELF_TARGET_ADDRESS' for x in result['not_matched']))

    def test_limits_report_omitted_domains_and_address_count(self):
        client = source_fixture()
        client.addresses.return_value = None
        client.addresses.side_effect = lambda name: ['1.1.1.1', '8.8.8.8', '9.9.9.9', '8.8.4.4', '1.0.0.1']
        with patch.object(discovery, 'SEEDS', ()):
            result = discovery.discover(client, '9.9.9.9', limit=1, extra_domains=['same.example'])
        self.assertGreater(result['coverage']['domains_omitted'], 0)
        self.assertEqual(client.addresses.call_count, 1)
        self.assertIn('ADDRESS_LIMIT', [x['code'] for x in result['issues']])


class VerificationTests(unittest.TestCase):
    def run_verify(self, rows=None, client=None, **kwargs):
        client = client or source_fixture()
        with patch.object(probe, 'create_context', return_value=Mock()), \
                patch.object(verification, 'current_addresses', return_value=['1.1.1.1']), \
                patch.object(probe, 'probe_address', side_effect=sample), \
                patch.object(verification, 'http_headers', return_value={'disposition': 'OK', 'hints': []}):
            return verification.verify(client, '9.9.9.9', rows or [row()], **kwargs)

    def test_fixed_address_samples_and_separate_rankings(self):
        result = self.run_verify(samples=3)
        self.assertEqual(result['results'][0]['status'], 'CANDIDATE_PASS')
        self.assertEqual(result['results'][0]['median_connect_tls_ms'], 30)
        self.assertEqual(result['connections_attempted'], 4)
        self.assertEqual(result['vantage'], 'EXECUTING_HOST_NOT_ATTESTED_AS_VPS')

    def test_changed_dns_never_connects_old_address(self):
        with patch.object(probe, 'create_context', return_value=Mock()), \
                patch.object(verification, 'current_addresses', return_value=['8.8.8.8']), \
                patch.object(probe, 'probe_address', side_effect=AssertionError('must not connect')):
            result = verification.verify(source_fixture(), '9.9.9.9', [row()])
        self.assertEqual(result['results'][0]['code'], 'DNS_CHANGED_REDISCOVER')
        self.assertEqual(result['connections_attempted'], 0)

    def test_current_dns_private_address_rejected_before_connect(self):
        records = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('127.0.0.1', 443))]
        with patch.object(socket, 'getaddrinfo', return_value=records), self.assertRaises(ProbeError):
            verification.current_addresses('cover.example')

    def test_asn_move_is_visible_and_not_ranked_as_same_asn(self):
        client = source_fixture()
        client.network.side_effect = [{'asns': [906]}, {'asns': [52]}]
        result = self.run_verify(client=client)
        self.assertEqual(result['results'][0]['status'], 'REVIEW_REQUIRED')
        self.assertIn('ASN_CHANGED', result['results'][0]['issues'])
        self.assertFalse(result['groups']['same_asn'])

    def test_unchecked_rows_are_not_reported_complete(self):
        result = self.run_verify(rows=[row(), row(sni='second.example')], limit=1)
        self.assertEqual(result['candidates_omitted'], 1)
        self.assertEqual(result['pending_candidates'], 1)

    def test_interrupt_preserves_unfinished_row(self):
        with patch.object(probe, 'create_context', return_value=Mock()), \
                patch.object(verification, 'current_addresses', return_value=['1.1.1.1']), \
                patch.object(probe, 'probe_address', side_effect=KeyboardInterrupt):
            result = verification.verify(source_fixture(), '9.9.9.9', [row()])
        self.assertEqual(result['result'], 'CANCELLED')
        self.assertEqual(result['pending_candidates'], 1)

    def test_invalid_import_tail_prevents_all_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'candidates.json'
            for bad in [row(address='127.0.0.1'), row(address='9.9.9.9'), row(sni='*.example'),
                        row(port=22), row(groups=['other'])]:
                data = {'schema': discovery.SCHEMA, 'result': 'DISCOVERY_COMPLETE',
                        'vps_ipv4': '9.9.9.9', 'candidates': [row(), bad]}
                path.write_text(json.dumps(data), encoding='utf-8')
                with patch.object(sources, 'PublicSources', side_effect=AssertionError('network')), \
                        patch('sys.stdout', new_callable=io.StringIO):
                    self.assertEqual(main(['reality', 'verify', '--from-discovery', str(path)]), 2)

    def test_invalid_cli_is_offline(self):
        for options in [['--vps-ip', '127.0.0.1'], ['--vps-ip', '1.1.1.1', '--latitude', '34'],
                        ['--vps-ip', '1.1.1.1', '--radius-km', 'nan']]:
            with patch.object(sources, 'PublicSources', side_effect=AssertionError('network')), \
                    patch('sys.stdout', new_callable=io.StringIO):
                self.assertEqual(main(['reality', 'discover', *options]), 2)

    def test_cli_discovery_report_can_be_imported_and_verified(self):
        client = source_fixture()
        with patch.object(sources, 'PublicSources', return_value=client), \
                patch.object(discovery, 'SEEDS', ()), patch('sys.stdout', new_callable=io.StringIO) as stdout:
            self.assertEqual(main(['reality', 'discover', '--vps-ip', '9.9.9.9', '--domain', 'same.example',
                                   '--max-domains', '1']), 0)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'candidates.json'
            path.write_text(stdout.getvalue(), encoding='utf-8')
            with patch.object(sources, 'PublicSources', return_value=client), \
                    patch.object(probe, 'create_context', return_value=Mock()), \
                    patch.object(verification, 'current_addresses', return_value=['1.1.1.1']), \
                    patch.object(probe, 'probe_address', side_effect=sample), \
                    patch.object(verification, 'http_headers', return_value={'disposition': 'OK', 'hints': []}), \
                    patch('sys.stdout', new_callable=io.StringIO) as stdout:
                self.assertEqual(main(['reality', 'verify', '--from-discovery', str(path)]), 0)
            self.assertEqual(json.loads(stdout.getvalue())['results'][0]['status'], 'CANDIDATE_PASS')

    def test_http_head_redirect_and_proxy_hint_no_body_or_redirect_request(self):
        ctx = MagicMock()
        tls = ctx.wrap_socket.return_value.__enter__.return_value
        tls.recv.return_value = (b'HTTP/1.1 302 Found\r\nServer: cloudflare\r\nVia: Caddy\r\n'
                                 b'Location: https://next.example/private?token=SECRET\r\n\r\n')
        with patch.object(socket, 'socket') as factory:
            result = verification.http_headers('cover.example', '1.1.1.1', 1, ctx)
        self.assertEqual(result['redirect_host'], 'next.example')
        self.assertIn('CLOUDFLARE_HEADER_HINT', result['hints'])
        self.assertNotIn('SECRET', json.dumps(result))
        self.assertTrue(tls.sendall.call_args.args[0].startswith(b'HEAD / HTTP/1.1'))
        self.assertEqual(factory.call_count, 1)

    def test_http_header_budget(self):
        ctx = MagicMock()
        ctx.wrap_socket.return_value.__enter__.return_value.recv.return_value = b'x' * 4096
        with patch.object(socket, 'socket'):
            result = verification.http_headers('cover.example', '1.1.1.1', 1, ctx)
        self.assertEqual(result['code'], 'HTTP_HEADER_LIMIT')
