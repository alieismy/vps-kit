"""有界发现与本机实测排序；输出候选证据，不生成或应用代理配置。"""
import ipaddress
import re

from . import discovery, verification
from .inputs import ProbeError
from .probe import timestamp, create_context


POLICY = 'same-asn-after-technical-gates/v2'
SCHEMA = 'vps-kit.reality-recommendation/v2'
QUALIFIED_TIERS = ('PREFERRED_SAME_ASN', 'ALTERNATIVE_OTHER_ASN')


def domain_assessments(discovered, verified, evaluations):
    """聚合最终策略结果；已尝试所有地址不等于所有地址都合格。"""
    domains = sorted({r['sni'] for r in discovered['candidates']} | {r['sni'] for r in evaluations})
    result = {}
    for domain in domains:
        rows = [r for r in verified['results'] if r['sni'] == domain]
        peers = [r for r in evaluations if r['sni'] == domain]
        current = {ip for r in rows for ip in r.get('current_addresses', [])}
        known = {r['address'] for r in discovered['candidates'] if r['sni'] == domain}
        expected = current | known
        tested = {r['address'] for r in rows if r.get('completed') and r.get('samples')}
        qualified = {r['address'] for r in peers if r['tier'] in QUALIFIED_TIERS}
        missing = sorted(expected - tested)
        coverage = 'COMPLETE' if current and not missing else 'INCOMPLETE'
        # 失败、待复核与缺失项分别保留；不以某个通过地址代表整个域名。
        failed = sorted(r['address'] for r in peers if r['tier'] == 'EXCLUDED')
        review = sorted(r['address'] for r in peers if r['tier'] == 'REVIEW')
        insufficient = sorted(r['address'] for r in peers if r['tier'] == 'INSUFFICIENT_EVIDENCE')
        if failed:
            qualification = 'HAS_FAILED_ADDRESSES'
        elif review:
            qualification = 'REVIEW_REQUIRED'
        elif coverage != 'COMPLETE' or insufficient or expected - qualified:
            qualification = 'INSUFFICIENT_EVIDENCE'
        else:
            qualification = 'TECHNICALLY_QUALIFIED'
        result[domain] = {
            'ipv4_domain_coverage': coverage, 'ipv4_domain_qualification': qualification,
            'expected_addresses': sorted(expected), 'uncovered_addresses': missing,
            'unqualified_addresses': sorted(expected - qualified),
            'failed_addresses': failed, 'review_addresses': review,
            'insufficient_evidence_addresses': insufficient,
            'target_outside_gfw': 'NOT_VERIFIED',
            'adoption_status': 'PENDING_REQUIRED_CHECKS',
        }
    return result


def location_query(value):
    parts = value.rsplit(',', 1)
    if (len(parts) != 2 or not 1 <= len(parts[0].strip()) <= 100
            or not re.fullmatch(r'[A-Za-z]{2}', parts[1].strip())):
        raise ProbeError('LOCATION_EXPECTED_CITY_COMMA_COUNTRY_CODE')
    return parts[0].strip(), parts[1].strip().upper()


def assess(discovered, verified, *, top=10, max_connect_ms=150):
    """先证据门槛，再同 ASN、实测耗时；机构类别、名气不参与打分。"""
    evidence = {r['id']: r for r in discovered['candidates']}
    all_rows = verified['results']
    evaluations = []
    for row in all_rows:
        reasons = []
        asns = row.get('network', {}).get('asns', [])
        same = 'same_asn' in row.get('groups', [])
        http = row.get('http', {})
        if row['status'] == 'BASELINE_FAIL':
            tier = 'EXCLUDED'
            reasons.append('TLS_BASELINE_FAILED')
        elif row['status'] == 'INCOMPLETE' or not row.get('completed'):
            tier = 'INSUFFICIENT_EVIDENCE'
            reasons.append(row.get('code', 'TLS_EVIDENCE_INCOMPLETE'))
        else:
            if row['status'] != 'CANDIDATE_PASS':
                reasons.append('HTTP_OR_NETWORK_REVIEW_REQUIRED')
            if not asns:
                reasons.append('TARGET_ASN_UNKNOWN')
            elif len(asns) != 1:
                reasons.append('MULTIPLE_ORIGIN_ASNS_REVIEW')
            if not verified.get('vps_network'):
                reasons.append('VPS_ASN_UNKNOWN')
            if 13335 in asns or 'CLOUDFLARE_HEADER_HINT' in http.get('hints', []):
                reasons.append('SHARED_CDN_FALLBACK_REVIEW')
            if row.get('max_connect_tls_ms', float('inf')) > max_connect_ms:
                reasons.append('CONNECT_TIME_OVER_USER_BUDGET')
            tier = 'REVIEW' if reasons else ('PREFERRED_SAME_ASN' if same else 'ALTERNATIVE_OTHER_ASN')
        evaluations.append({
            'id': row['id'], 'sni': row['sni'], 'address': row['address'], 'port': 443,
            'tier': tier, 'same_asn': same, 'asns': asns,
            'prefix': row.get('network', {}).get('prefix'),
            'median_connect_tls_ms': row.get('median_connect_tls_ms'),
            'max_connect_tls_ms': row.get('max_connect_tls_ms'),
            'reasons': reasons or ['TLS_HTTP_PASS', 'SAME_ASN_PREFERRED' if same else 'OTHER_ASN_FALLBACK'],
            'http_hints': http.get('hints', []),
            'recommendation_scope': 'FIXED_IPV4_WITH_SNI',
            'target_outside_gfw': 'NOT_VERIFIED',
            'adoption_status': 'PENDING_REQUIRED_CHECKS',
            'institutions': evidence.get(row['id'], {}).get('institutions', []),
            'sources': evidence.get(row['id'], {}).get('sources', []),
        })
    domain_results = domain_assessments(discovered, verified, evaluations)
    for row in evaluations:
        row['domain_ipv4'] = domain_results[row['sni']]
    order = {name: i for i, name in enumerate(('PREFERRED_SAME_ASN', 'ALTERNATIVE_OTHER_ASN',
                                              'REVIEW', 'INSUFFICIENT_EVIDENCE', 'EXCLUDED'))}
    evaluations.sort(key=lambda r: (order[r['tier']],
                                    r['median_connect_tls_ms'] if r['median_connect_tls_ms'] is not None else float('inf'),
                                    r['max_connect_tls_ms'] if r['max_connect_tls_ms'] is not None else float('inf'), r['id']))
    # 一个域名只占一个名额，全部地址的原始结果仍留在 verification / evaluations。
    shortlist, domains = [], set()
    for row in evaluations:
        if row['tier'] not in QUALIFIED_TIERS or row['sni'] in domains:
            continue
        if len(shortlist) >= top:
            break
        shortlist.append(row)
        domains.add(row['sni'])
    primary = shortlist[0] if shortlist else None
    backup = None
    if primary:
        for row in evaluations:
            if (row['tier'] not in QUALIFIED_TIERS
                    or row['sni'] == primary['sni']):
                continue
            # 只能证明观测到的地址/ASN 分离，不能证明运营商、机房或机构故障域独立。
            a, b = ipaddress.ip_address(primary['address']), ipaddress.ip_address(row['address'])
            prefixes = [ipaddress.ip_network(r['prefix']) for r in (primary, row) if r.get('prefix')]
            if (set(primary['asns']).isdisjoint(row['asns']) and a != b
                    and not any(a in p and b in p for p in prefixes)):
                backup = row
                break
    return {'policy': POLICY, 'shortlist': shortlist, 'evaluations': evaluations,
            'domain_assessments': domain_results,
            'recommendation_scope': 'FIXED_IPV4_WITH_SNI',
            'target_outside_gfw': 'NOT_VERIFIED', 'adoption_status': 'PENDING_REQUIRED_CHECKS',
            'primary_candidate': primary['id'] if primary else None,
            'backup_candidate': backup['id'] if backup else None,
            'backup_basis': 'OBSERVED_ASN_AND_ADDRESS_SEPARATION_ONLY' if backup else 'NO_DIVERSE_BACKUP_IN_TESTED_SET',
            'max_connect_ms': max_connect_ms, 'institution_type_weight': 0,
            'security_score': 'NOT_ESTIMATED', 'actual_reality': 'NOT_TESTED',
            'ipv6': 'NOT_TESTED', 'post_quantum': 'NOT_TESTED', 'stability': 'SHORT_RUN_ONLY'}


def recommend(sources, vps_ip, *, center, location=None, country=None, radius=100, pages=1,
              limit=40, extra_domains=(), samples=3, candidate_limit=80, top=10, max_connect_ms=150):
    started = timestamp()
    # 先检查本机能力，避免在最终无法 TLS 验证的主机上消耗发现预算。
    create_context()
    location_info = None
    if location:
        city, country = location_query(location)
        choices = sources.geocode(city, country)
        if len(choices) != 1:
            return {'schema': SCHEMA, 'result': 'LOCATION_SELECTION_REQUIRED',
                    'location_choices': choices, 'code': 'USE_EXPLICIT_LATITUDE_LONGITUDE',
                    'source_requests': sources.requests, 'script_writes': 0}
        location_info = choices[0]
        center = (location_info['latitude'], location_info['longitude'])
    found = discovery.discover(sources, vps_ip, center=center, radius=radius, pages=pages,
                               limit=limit, extra_domains=extra_domains, scope='broad', country=country)
    if location_info:
        found['location'] = location_info
    # 用户基准保证优先，随后同 ASN，余下沿用多来源发现顺序。
    rows = sorted(found['candidates'], key=lambda r: ('user_supplied' not in r['groups'],
                                                     'same_asn' not in r['groups']))
    verified = verification.verify(sources, vps_ip, rows, timeout=sources.timeout,
                                   samples=samples, limit=candidate_limit)
    ranking = assess(found, verified, top=top, max_connect_ms=max_connect_ms)
    if verified['result'] == 'CANCELLED':
        result = 'CANCELLED'
    elif verified['pending_candidates'] or found['issues'] or verified['issues']:
        result = 'RECOMMENDATION_PARTIAL'
    else:
        result = 'RECOMMENDATION_COMPLETE'
    return {'schema': SCHEMA, 'result': result,
            'started_at': started, 'finished_at': timestamp(), 'script_writes': 0,
            'vantage': verified['vantage'], 'discovery': found, 'verification': verified,
            'ranking': ranking, 'limits': {'domains': limit, 'candidate_pairs': candidate_limit,
                                         'target_connections': candidate_limit * (samples + 1)},
            'scope': 'BEST_OBSERVED_WITHIN_BUDGET_NOT_GLOBAL_OPTIMUM',
            'followup': ['VERIFY_TARGET_OUTSIDE_GFW', 'MULTI_TIME_WINDOW_RETEST', 'XRAY_TLS_PING_AND_REALITY_CLIENT_ACCEPTANCE',
                         'CHECK_IPV6_BEFORE_USING_A_DOMAIN_TARGET']}
