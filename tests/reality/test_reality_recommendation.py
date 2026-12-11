"""策略反例：配对与域名分判，ASN/机构身份不代替技术与地域证据。"""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from vps_kit.cli import main
from vps_kit.reality import discovery, recommendation, sources, verification, probe
from test_reality_discovery import source_fixture, institution, sample


def measured(name, ip, asn, latency, *, same=False, status='CANDIDATE_PASS', hints=()):
    return {'id': name + '@' + ip, 'sni': name, 'address': ip, 'port': 443,
            'groups': ['same_asn'] if same else ['public_candidates'],
            'network': {'asns': [asn], 'prefix': ip + '/32'}, 'status': status,
            'completed': True, 'current_addresses': [ip],
            'median_connect_tls_ms': latency, 'max_connect_tls_ms': latency + 1,
            'http': {'hints': list(hints)}, 'samples': [sample(None, ip, 1, None)] * 3}


def rank(rows, **kw):
    return recommendation.assess({'candidates': rows}, {'results': rows, 'vps_network': {'asns': [906]}}, **kw)


class RankingTests(unittest.TestCase):
    def test_same_asn_preferred_after_gates_not_university_label(self):
        university = measured('university.example', '8.8.8.8', 52, 5)
        university['institutions'] = [{'types': ['education']}]
        company = measured('company.example', '1.1.1.1', 906, 20, same=True)
        result = rank([university, company])
        self.assertEqual(result['primary_candidate'], company['id'])
        self.assertEqual(result['backup_candidate'], university['id'])
        self.assertEqual(result['institution_type_weight'], 0)

    def test_failed_slow_or_cdn_same_asn_cannot_beat_clean_alternative(self):
        good = measured('good.example', '8.8.8.8', 52, 5)
        for change in ({'status': 'BASELINE_FAIL'}, {'max_connect_tls_ms': 151},
                       {'http': {'hints': ['CLOUDFLARE_HEADER_HINT']}},
                       {'network': {'asns': [13335], 'prefix': '1.1.1.1/32'}},
                       {'network': {'asns': [906, 52], 'prefix': '1.1.1.1/32'}}):
            bad = measured('bad.example', '1.1.1.1', 906, 1, same=True)
            bad.update(change)
            with self.subTest(change=change):
                self.assertEqual(rank([bad, good])['primary_candidate'], good['id'])

    def test_multi_address_failure_or_omission_does_not_disqualify_fixed_ip(self):
        one = measured('one.example', '1.1.1.1', 906, 1, same=True)
        one['current_addresses'].append('1.0.0.1')
        result = rank([one])
        self.assertEqual(result['primary_candidate'], one['id'])
        domain = result['domain_assessments']['one.example']
        self.assertEqual(domain['ipv4_domain_coverage'], 'INCOMPLETE')
        self.assertEqual(domain['ipv4_domain_qualification'], 'INSUFFICIENT_EVIDENCE')
        self.assertEqual(domain['uncovered_addresses'], ['1.0.0.1'])
        two = measured('one.example', '1.0.0.1', 906, 1, status='BASELINE_FAIL')
        result = rank([one, two])
        self.assertEqual(result['primary_candidate'], one['id'])
        self.assertEqual(result['shortlist'][0]['recommendation_scope'], 'FIXED_IPV4_WITH_SNI')
        domain = result['domain_assessments']['one.example']
        self.assertEqual(domain['ipv4_domain_coverage'], 'COMPLETE')
        self.assertEqual(domain['ipv4_domain_qualification'], 'HAS_FAILED_ADDRESSES')
        self.assertEqual(domain['failed_addresses'], ['1.0.0.1'])

    def test_peer_policy_review_propagates_to_domain_not_good_pair(self):
        one = measured('one.example', '1.1.1.1', 906, 1, same=True)
        one['current_addresses'].append('1.0.0.1')
        for change in ({'max_connect_tls_ms': 300},
                       {'network': {'asns': [13335], 'prefix': '1.0.0.1/32'}},
                       {'network': {'asns': [906, 52], 'prefix': '1.0.0.1/32'}},
                       {'status': 'REVIEW_REQUIRED', 'http': {'hints': ['PROXY_HEADER_HINT']}}):
            two = measured('one.example', '1.0.0.1', 906, 1, same=True)
            two.update(change)
            with self.subTest(change=change):
                result = rank([one, two])
                self.assertEqual(result['primary_candidate'], one['id'])
                self.assertEqual(len(result['shortlist']), 1)
                domain = result['shortlist'][0]['domain_ipv4']
                self.assertEqual(domain, result['domain_assessments']['one.example'])
                self.assertEqual(domain['ipv4_domain_coverage'], 'COMPLETE')
                self.assertEqual(domain['ipv4_domain_qualification'], 'REVIEW_REQUIRED')
                self.assertEqual(domain['review_addresses'], ['1.0.0.1'])
                self.assertEqual(domain['unqualified_addresses'], ['1.0.0.1'])

    def test_all_addresses_qualify_but_adoption_and_region_still_pending(self):
        one = measured('one.example', '1.1.1.1', 906, 1, same=True)
        two = measured('one.example', '1.0.0.1', 906, 2, same=True)
        discovered = {'location': {'country': 'US'}, 'candidates': [one, two]}
        verified = {'vps_network': {'asns': [906]}, 'results': [one, two]}
        result = recommendation.assess(discovered, verified)
        domain = result['domain_assessments']['one.example']
        self.assertEqual(domain['ipv4_domain_coverage'], 'COMPLETE')
        self.assertEqual(domain['ipv4_domain_qualification'], 'TECHNICALLY_QUALIFIED')
        self.assertEqual(domain['unqualified_addresses'], [])
        for item in [result, domain, *result['shortlist'], *result['evaluations']]:
            self.assertEqual(item['target_outside_gfw'], 'NOT_VERIFIED')
            self.assertEqual(item['adoption_status'], 'PENDING_REQUIRED_CHECKS')

    def test_unattempted_domain_and_interrupted_address_are_explicit(self):
        one = measured('one.example', '1.1.1.1', 906, 1, same=True)
        two = measured('two.example', '8.8.8.8', 52, 1)
        one.update(completed=False, status='INCOMPLETE')
        result = recommendation.assess({'candidates': [one, two]},
                                      {'vps_network': {'asns': [906]}, 'results': [one]})
        self.assertFalse(result['shortlist'])
        for name, address in [('one.example', '1.1.1.1'), ('two.example', '8.8.8.8')]:
            domain = result['domain_assessments'][name]
            self.assertEqual(domain['ipv4_domain_coverage'], 'INCOMPLETE')
            self.assertEqual(domain['ipv4_domain_qualification'], 'INSUFFICIENT_EVIDENCE')
            self.assertEqual(domain['uncovered_addresses'], [address])

    def test_completed_connection_failure_has_coverage_but_no_qualification(self):
        one = measured('one.example', '1.1.1.1', 906, 1, status='INCOMPLETE')
        result = rank([one])
        domain = result['domain_assessments']['one.example']
        self.assertEqual(domain['ipv4_domain_coverage'], 'COMPLETE')
        self.assertEqual(domain['ipv4_domain_qualification'], 'INSUFFICIENT_EVIDENCE')
        self.assertEqual(domain['insufficient_evidence_addresses'], ['1.1.1.1'])
        self.assertFalse(result['shortlist'])

    def test_shortlist_deduplicates_domain_backup_outside_top_is_retained(self):
        one = measured('one.example', '1.1.1.1', 906, 1, same=True)
        two = measured('one.example', '1.0.0.1', 906, 1, same=True)
        other = measured('other.example', '8.8.8.8', 52, 2)
        result = rank([one, two, other], top=1)
        self.assertEqual(len(result['shortlist']), 1)
        self.assertEqual(result['backup_candidate'], other['id'])

    def test_shared_address_or_asn_not_claimed_independent_backup(self):
        one = measured('one.example', '1.1.1.1', 906, 1, same=True)
        for other in (measured('two.example', '1.1.1.1', 52, 2),
                      measured('two.example', '1.0.0.1', 906, 2, same=True)):
            self.assertIsNone(rank([one, other])['backup_candidate'])


class RecommendationWorkflowTests(unittest.TestCase):
    def client(self):
        obj = source_fixture()
        obj.timeout = 1
        obj.regional_mirrors.return_value = ['business.example']
        obj.geocode.return_value = [{'latitude': 34.05, 'longitude': -118.24, 'country': 'US'}]
        return obj

    def test_explicit_baseline_retained_and_v2_reimports_without_fake_asn(self):
        client = self.client()
        with patch.object(discovery, 'SEEDS', ()), patch.object(discovery, 'GENERAL_SEEDS', ()):
            data = discovery.discover(client, '9.9.9.9', center=(34.05, -118.24),
                                      scope='broad', extra_domains=['baseline.example'])
        baseline = next(r for r in data['candidates'] if r['sni'] == 'baseline.example')
        self.assertEqual(baseline['groups'], ['user_supplied'])
        self.assertIn('business.example', [r['sni'] for r in data['candidates']])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'candidates.json'
            path.write_text(json.dumps(data), encoding='utf-8')
            self.assertEqual(len(verification.read_candidates(path)[1]), len(data['candidates']))

    def test_broad_discovery_company_and_university_both_eligible(self):
        records = [institution('business.example', kind='company'), institution()]
        records[0]['id'] = 'https://ror.org/company'
        found, _ = discovery.institution_candidates(records, (34.05, -118.24), 100,
                                                     kinds=sources.INSTITUTION_TYPES)
        self.assertEqual(len(found), 2)

    def test_ambiguous_location_does_not_start_discovery(self):
        client = self.client()
        client.geocode.return_value *= 2
        result = recommendation.recommend(client, '9.9.9.9', center=None, location='Los Angeles, US')
        self.assertEqual(result['result'], 'LOCATION_SELECTION_REQUIRED')
        client.network.assert_not_called()

    def test_invalid_cli_never_creates_network_client(self):
        for args in ([], ['--location', 'Los Angeles'], ['--latitude', '1'],
                     ['--location', 'Los Angeles, US', '--latitude', '1', '--longitude', '2'],
                     ['--location', 'Los Angeles, US', '--country', 'JP'],
                     ['--latitude', '1', '--longitude', '2', '--max-candidates', '161']):
            with patch.object(sources, 'PublicSources', side_effect=AssertionError('network')), \
                    patch('sys.stdout', new_callable=io.StringIO):
                self.assertEqual(main(['reality', 'recommend', '--vps-ip', '9.9.9.9', *args]), 2)

    def test_cli_pipeline_preserves_baseline_http_and_reports_budget_omissions(self):
        client = self.client()
        with patch.object(sources, 'PublicSources', return_value=client), \
                patch.object(probe, 'create_context', return_value=Mock()), \
                patch.object(verification, 'current_addresses', return_value=['8.8.8.8']), \
                patch.object(probe, 'probe_address', side_effect=sample), \
                patch.object(verification, 'http_headers', return_value={'disposition': 'OK', 'hints': []}) as head, \
                patch('sys.stdout', new_callable=io.StringIO) as output:
            code = main(['reality', 'recommend', '--vps-ip', '9.9.9.9', '--location', 'Los Angeles, US',
                         '--domain', 'baseline.example', '--max-candidates', '1'])
        data = json.loads(output.getvalue())
        self.assertEqual(data['schema'], 'vps-kit.reality-recommendation/v2')
        self.assertIn('VERIFY_TARGET_OUTSIDE_GFW', data['followup'])
        self.assertEqual(code, 1)
        self.assertEqual(data['result'], 'RECOMMENDATION_PARTIAL')
        self.assertEqual(data['verification']['results'][0]['sni'], 'baseline.example')
        self.assertEqual(head.call_count, 1)
        self.assertEqual(data['verification']['connections_attempted'], 4)
        self.assertGreater(data['verification']['pending_candidates'], 0)
        self.assertEqual(data['script_writes'], 0)

    def test_geocoder_filters_country_and_ambiguous_same_named_cities(self):
        client = sources.PublicSources()
        rows = [{'name': 'Paris', 'country_code': cc, 'latitude': lat, 'longitude': 2.3}
                for cc, lat in [('FR', 48.85), ('US', 33.6), ('FR', 45.0)]]
        with patch.object(client, 'fetch', return_value={'results': rows}):
            self.assertEqual(len(client.geocode('Paris', 'FR')), 2)
        rows[0]['admin1'] = 'Ile-de-France'
        with patch.object(client, 'fetch', return_value={'results': rows}):
            self.assertEqual(len(client.geocode('Paris, Ile-de-France', 'FR')), 1)
        with patch.object(client, 'fetch', return_value={'results': 'bad'}):
            with self.assertRaisesRegex(Exception, 'GEOCODING_RESPONSE_INVALID'):
                client.geocode('Paris', 'FR')

    def test_regional_directory_prioritizes_country_not_institution_type(self):
        raw = ('Site: a.example\nCountry: DE Germany\nArchive-http: /debian/\n\n'
               'Site: b.example\nCountry: US United States\nArchive-http: /debian/\n\n'
               'Site: secret@bad.example\nCountry: US\nArchive-http: /\n')
        client = sources.PublicSources()
        with patch.object(client, 'fetch', return_value=raw):
            self.assertEqual(client.regional_mirrors('US'), ['b.example', 'a.example'])
