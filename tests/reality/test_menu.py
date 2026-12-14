"""通过实际 CLI 入口核对菜单的终端与推荐报告契约。"""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from vps_kit.cli import main
from vps_kit.reality import recommendation, sources


class Terminal(io.StringIO):
    def isatty(self):
        return True


class MenuTests(unittest.TestCase):
    def setUp(self):
        self.client = self.enterContext(patch.object(sources, 'PublicSources'))
        self.recommend = self.enterContext(patch.object(recommendation, 'recommend'))

    def menu(self, input_stream, *, error_stream=None):
        output = io.StringIO()
        errors = Terminal() if error_stream is None else error_stream
        with patch('sys.stdin', input_stream), patch('sys.stdout', output), patch('sys.stderr', errors):
            code = main(['menu'])
        raw = output.getvalue()
        return code, json.loads(raw) if raw else None, errors.getvalue()

    def test_exit_and_nonterminal_checks_do_not_start_network(self):
        code, report, _ = self.menu(Terminal('0\n'))
        self.assertEqual((code, report), (0, None))
        for stdin, stderr in ((io.StringIO('1\n'), Terminal()), (Terminal('1\n'), io.StringIO())):
            with self.subTest(stdin_tty=stdin.isatty(), stderr_tty=stderr.isatty()):
                code, report, _ = self.menu(stdin, error_stream=stderr)
                self.assertEqual(code, 2)
                self.assertEqual(report['code'], 'MENU_REQUIRES_TTY')
                self.assertEqual(stdin.tell(), 0)
        self.client.assert_not_called()

    def test_input_interrupt_does_not_start_network(self):
        for error in (None, KeyboardInterrupt):
            with self.subTest(error=error):
                stream = Terminal('1\n') if error is None else Terminal()
                with patch.object(stream, 'readline', side_effect=error, wraps=stream.readline):
                    code, report, _ = self.menu(stream)
                self.assertEqual(code, 130)
                self.assertEqual(report['result'], 'CANCELLED')
        self.client.assert_not_called()

    def test_invalid_ip_keeps_cli_validation_without_network(self):
        code, report, _ = self.menu(Terminal('1\n127.0.0.1\nParis, FR\n\n'))
        self.assertEqual(code, 2)
        self.assertEqual(report['code'], 'PUBLIC_IPV4_REQUIRED')
        self.client.assert_not_called()
        self.recommend.assert_not_called()

    def test_city_reuses_cli_defaults_and_preserves_partial_report(self):
        report = {
            'schema': recommendation.SCHEMA,
            'result': 'RECOMMENDATION_PARTIAL',
            'vantage': 'EXECUTING_HOST_NOT_ATTESTED_AS_VPS',
            'discovery': {'issues': []},
            'verification': {'pending_candidates': 2, 'issues': []},
            'ranking': {
                'shortlist': [{'sni': 'candidate.example', 'address': '1.1.1.1', 'port': 443,
                               'tier': 'PREFERRED_SAME_ASN', 'median_connect_tls_ms': 3,
                               'max_connect_tls_ms': 5}],
                'actual_reality': 'NOT_TESTED',
            },
        }
        self.recommend.return_value = report
        code, actual, errors = self.menu(Terminal('1\n9.9.9.9\nParis, FR\n\n'))
        self.assertEqual((code, actual), (1, report))
        self.assertIn('1.1.1.1:443', errors)
        self.assertIn('candidate.example', errors)
        self.recommend.assert_called_once()
        menu_args = self.recommend.call_args
        self.recommend.reset_mock()
        direct_output = io.StringIO()
        with patch('sys.stdout', direct_output):
            direct_code = main(['reality', 'recommend', '--vps-ip', '9.9.9.9', '--location', 'Paris, FR'])
        self.assertEqual((direct_code, json.loads(direct_output.getvalue())), (code, actual))
        self.assertEqual(self.recommend.call_args, menu_args)

    def test_coordinates_preserve_negative_values_and_complete_without_candidates(self):
        report = {'result': 'RECOMMENDATION_COMPLETE', 'ranking': {'shortlist': [], 'evaluations': []},
                  'verification': {'pending_candidates': 0, 'issues': []}, 'discovery': {'issues': []}}
        self.recommend.return_value = report
        code, actual, _ = self.menu(Terminal('1\n9.9.9.9\n\n-33.87\n151.21\nau\ncurrent.example\n'))
        self.assertEqual((code, actual), (1, report))
        self.recommend.assert_called_once()
        self.assertEqual(self.recommend.call_args.kwargs['center'], (-33.87, 151.21))
        self.assertEqual(self.recommend.call_args.kwargs['country'], 'AU')
        self.assertEqual(self.recommend.call_args.kwargs['extra_domains'], ['current.example'])

    def test_baseline_is_validated_before_any_network_and_includes_non_shortlisted_result(self):
        code, report, _ = self.menu(Terminal('1\n9.9.9.9\nParis, FR\nbad:443\n'))
        self.assertEqual((code, report['code']), (2, 'DNS_NAME_INVALID'))
        self.client.assert_not_called()
        evaluated = {'sni': 'current.example', 'address': '1.1.1.1', 'tier': 'REVIEW',
                     'sources': ['USER_DOMAIN'], 'median_connect_tls_ms': 15, 'max_connect_tls_ms': 230}
        self.recommend.return_value = {
            'result': 'RECOMMENDATION_COMPLETE', 'verification': {'pending_candidates': 0},
            'ranking': {'shortlist': [], 'evaluations': [evaluated]}}
        code, report, errors = self.menu(Terminal('1\n9.9.9.9\nParis, FR\nCURRENT.Example.\n'))
        self.assertEqual(code, 1)
        self.assertEqual(self.recommend.call_args.kwargs['extra_domains'], ['current.example'])
        self.assertEqual(report, self.recommend.return_value)
        for text in ('current.example', '1.1.1.1', 'REVIEW', '230'):
            self.assertIn(text, errors)

    def test_selected_city_keeps_source_and_accuracy_and_preserves_baseline(self):
        paris = {'city': 'Paris', 'admin1': 'Region II', 'latitude': 45.0, 'longitude': 2.3,
                 'country': 'FR', 'source': 'https://example.invalid/city', 'accuracy': 'CITY_CENTER_NOT_DATACENTER'}
        location = {'result': 'LOCATION_SELECTION_REQUIRED', 'location_choices': [dict(paris, latitude=49), paris]}
        final = {'result': 'RECOMMENDATION_PARTIAL', 'discovery': {'location': {'source': 'USER_COORDINATES'}},
                 'verification': {'pending_candidates': 0}, 'ranking': {'shortlist': [], 'evaluations': []}}
        self.recommend.side_effect = [location, final]
        code, report, errors = self.menu(Terminal('1\n9.9.9.9\nParis, FR\ncurrent.example\n2\n'))
        self.assertEqual(code, 1)
        self.assertEqual(report['discovery']['location'], paris)
        self.assertEqual(self.recommend.call_count, 2)
        self.client.assert_called_once()
        self.assertIs(self.recommend.call_args_list[0].args[0], self.recommend.call_args_list[1].args[0])
        for call in self.recommend.call_args_list:
            self.assertEqual(call.kwargs['extra_domains'], ['current.example'])
        self.assertIn('未取得', errors)

    def test_location_selection_uses_only_explicit_choice(self):
        choices = [
            {'city': 'Paris', 'admin1': 'Ile-de-France', 'latitude': 48.85, 'longitude': 2.3, 'country': 'FR'},
            {'city': 'Paris', 'admin1': 'Auvergne-Rhone-Alpes\x1b[2J', 'latitude': 45.0, 'longitude': 2.3,
             'country': 'FR'},
        ]
        location = {'result': 'LOCATION_SELECTION_REQUIRED', 'location_choices': choices,
                    'code': 'USE_EXPLICIT_LATITUDE_LONGITUDE'}
        cancelled = {'result': 'CANCELLED', 'verification': {'pending_candidates': 3, 'issues': []},
                     'ranking': {'shortlist': []}, 'discovery': {'issues': []}}
        self.recommend.side_effect = [location, cancelled]
        code, report, errors = self.menu(Terminal('1\n9.9.9.9\nParis, FR\n\n2\n'))
        self.assertEqual((code, report), (130, cancelled))
        self.assertIn('Auvergne-Rhone-Alpes', errors)
        self.assertNotIn('\x1b', errors)
        first, second = self.recommend.call_args_list
        self.assertEqual(first.kwargs['location'], 'Paris, FR')
        self.assertIsNone(second.kwargs['location'])
        self.assertEqual(second.kwargs['center'], (45.0, 2.3))
        self.assertEqual(second.kwargs['country'], 'FR')

    def test_no_location_or_declined_choice_keeps_original_report(self):
        choice = {'city': 'Paris', 'admin1': 'Ile-de-France', 'latitude': 48.85,
                  'longitude': 2.3, 'country': 'FR'}
        for choices in ([], [choice, dict(choice, latitude=45.0)]):
            with self.subTest(choices=choices):
                original = {'result': 'LOCATION_SELECTION_REQUIRED', 'location_choices': choices,
                            'code': 'USE_EXPLICIT_LATITUDE_LONGITUDE'}
                self.recommend.reset_mock(return_value=True)
                self.recommend.return_value = original
                code, report, errors = self.menu(Terminal('1\n9.9.9.9\nParis, FR\n\n0\n'))
                self.assertEqual((code, report), (2, original))
                if not choices:
                    self.assertIn('没有找到匹配城市', errors)
                    self.assertIn('经纬度', errors)
                self.recommend.assert_called_once()

    def test_interrupt_before_verification_preserves_cli_cancellation_report(self):
        self.recommend.side_effect = KeyboardInterrupt
        code, report, _ = self.menu(Terminal('1\n9.9.9.9\nParis, FR\n\n'))
        self.assertEqual(code, 130)
        self.assertEqual(report, {'result': 'CANCELLED', 'script_writes': 0, 'automatic_retry': False})
        self.recommend.assert_called_once()

    def test_offline_report_export_only_writes_the_explicit_new_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            original = Path(tmp) / 'source report.json'
            shared = Path(tmp) / 'shared report.json'
            raw = json.dumps({'schema': 'vps-kit.reality-verification/v1', 'result': 'VERIFICATION_COMPLETE',
                              'vps_ipv4': '9.9.9.9', 'vps_network': None, 'results': []})
            original.write_text(raw)
            answers = f'2\n{original}\n{shared}\n'
            code, report, errors = self.menu(Terminal(answers))
            self.assertEqual((code, report['result']), (0, 'REPORT_REDACTED'))
            self.assertIn('分享', errors)
            self.assertNotIn('9.9.9.9', shared.read_text(encoding='utf-8'))
            self.assertEqual(original.read_text(), raw)
            code, report, errors = self.menu(Terminal(answers))
            self.assertEqual((code, report['code']), (2, 'REPORT_OUTPUT_EXISTS'))
            self.assertIn('已存在', errors)
            self.client.assert_not_called()
