"""合并有限线索，分别输出同 ASN 和附近机构候选；不把发现当成验证。"""
import urllib.parse

from .inputs import ProbeError, dns_name
from .probe import timestamp
from .sources import MIRRORS, MIRROR_MASTER, INSTITUTION_TYPES, coordinates, distance_km, public_ipv4


SCHEMA = 'vps-kit.reality-candidates/v1'
BROAD_SCHEMA = 'vps-kit.reality-candidates/v2'
GENERAL_SEEDS = (
    ('dl.google.com', 'https://github.com/XTLS/REALITY'),
    ('www.microsoft.com', 'https://www.microsoft.com/'),
    ('www.apple.com', 'https://www.apple.com/'),
    ('www.amazon.com', 'https://www.amazon.com/'),
)
# 用户提供材料及公开官网中的发现线索；每次都重新解析和查 ASN，不固定可用性或归属。
SEEDS = (
    ('marklib.com', 'https://www.nodeseek.com/post-1098682-1'),
    ('isaacsourcing.com', 'https://www.nodeseek.com/post-1098682-1'),
    ('aicloudcloud.com', 'https://www.nodeseek.com/post-1098682-1'),
    ('un-bug.com', 'https://www.nodeseek.com/post-1098682-1'),
    ('www.ipam.ucla.edu', 'https://www.ipam.ucla.edu/'),
)


def institution_candidates(records, center, radius, *, kinds=('education', 'facility')):
    found, rejected, seen = [], 0, set()
    for record in records:
        try:
            if record['status'] != 'active' or not set(record['types']) & set(kinds):
                continue
            locations = [coordinates(x['geonames_details']['lat'], x['geonames_details']['lng'])
                         for x in record['locations']]
            distance = min(distance_km(center, loc) for loc in locations)
            if distance > radius:
                continue
            identity = record['id']
            if not isinstance(identity, str) or not identity.startswith('https://ror.org/') or len(identity) > 100:
                raise ValueError()
            if identity in seen:
                continue
            name = next(n['value'] for n in record['names'] if 'ror_display' in n['types'])
            if not isinstance(name, str) or len(name) > 300:
                raise ValueError()
            domains = []
            for link in record.get('links', []):
                if link['type'] == 'website':
                    url = urllib.parse.urlsplit(link['value'])
                    if url.scheme in ('https', 'http') and not url.username:
                        domains.append(dns_name(url.hostname))
            roots = [dns_name(d) for d in record.get('domains', [])]
            domains.extend(roots)
            found.append({'name': name, 'ror': identity, 'types': record['types'],
                          'distance_km': round(distance, 1), 'domains': list(dict.fromkeys(domains)),
                          'registered_domains': roots, 'distance_basis': 'INSTITUTION_NOT_SERVER'})
            seen.add(identity)
        except (ValueError, TypeError, KeyError, IndexError, StopIteration, ProbeError):
            rejected += 1
    return sorted(found, key=lambda x: ('education' not in x['types'], x['distance_km'], x['ror'])), rejected


def discover(sources, vps_ip, *, center=None, radius=100, pages=3, limit=40, extra_domains=(),
             scope='legacy', country=None):
    vps_ip = public_ipv4(vps_ip)
    extra_domains = [dns_name(d) for d in extra_domains]
    report = {'schema': SCHEMA, 'result': 'DISCOVERY_COMPLETE', 'created_at': timestamp(),
              'vps_ipv4': vps_ip, 'groups': {'same_asn': [], 'nearby_institutions': []},
              'candidates': [], 'not_matched': [], 'issues': [], 'coverage': {}, 'script_writes': 0,
              'validation': 'NOT_TESTED', 'address_family': 'IPv4', 'paid_api': False}
    report['vps_network'] = sources.network(vps_ip)
    broad = scope == 'broad'
    if broad:
        report['schema'] = BROAD_SCHEMA
        report['groups'].update(user_supplied=[], public_candidates=[])
    if center is None:
        try:
            report['location'] = sources.location(vps_ip)
            center = (report['location']['latitude'], report['location']['longitude'])
        except ProbeError as error:
            report['issues'].append({'source': 'IPinfo', 'code': error.code})
    else:
        center = coordinates(*center)
        report['location'] = {'latitude': center[0], 'longitude': center[1], 'source': 'USER_COORDINATES'}
    institutions = []
    if center is not None:
        try:
            options = {'kinds': INSTITUTION_TYPES} if broad else {}
            records, coverage = sources.institutions(*center, radius, pages, **options)
            institutions, rejected = institution_candidates(records, center, radius, **options)
            if broad:
                institutions.sort(key=lambda x: (x['distance_km'], x['ror']))
            report['coverage']['ror'] = {**coverage, 'radius_km': radius, 'invalid_records': rejected}
            for query in coverage.get('queries', []):
                if query['error']:
                    report['issues'].append({'source': 'ROR', 'type': query['type'], 'code': query['error']})
            if rejected:
                report['issues'].append({'source': 'ROR', 'code': 'ROR_RECORDS_REJECTED', 'count': rejected})
        except ProbeError as error:
            report['issues'].append({'source': 'ROR', 'code': error.code})
    else:
        report['issues'].append({'source': 'ROR', 'code': 'LOCATION_REQUIRED_USE_COORDINATES'})

    # 先保留显式输入和已知线索，再按距离轮流分配机构域名，避免单个机构占满预算。
    leads = {}
    def add(name, source, institution=None):
        item = leads.setdefault(name, {'sni': name, 'sources': [], 'institutions': []})
        if source not in item['sources']:
            item['sources'].append(source)
        if institution and institution not in item['institutions']:
            item['institutions'].append(institution)
    for domain in extra_domains:
        add(domain, 'USER_DOMAIN')
    for domain, source in SEEDS:
        add(domain, source)
    if broad:
        for domain, source in GENERAL_SEEDS:
            add(domain, source)
    for index in range(2):
        for institution in institutions:
            if index < len(institution['domains']):
                add(institution['domains'][index], institution['ror'], institution)
    try:
        mirrors = sources.regional_mirrors(country) if broad else sources.mirrors()
        for domain in mirrors:
            add(domain, MIRROR_MASTER if broad else MIRRORS)
        report['coverage']['mirror_domains'] = len(mirrors)
    except ProbeError as error:
        report['issues'].append({'source': 'Debian', 'code': error.code})
    # 机构名下已知子域也归入附近机构组，但从不把机构位置当成主机位置。
    for item in leads.values():
        for institution in institutions:
            if any(item['sni'] == root or item['sni'].endswith('.' + root)
                   for root in institution['registered_domains']):
                if institution not in item['institutions']:
                    item['institutions'].append(institution)
    # 两路交替选取，避免机构或目录的一方占满预算；未选线索计入省略项。
    institutional = [x for x in leads.values() if x['institutions']]
    other = [x for x in leads.values() if not x['institutions']]
    selected = []
    for domain in extra_domains:
        if leads[domain] not in selected:
            selected.append(leads[domain])
    for index in range(max(len(other), len(institutional))):
        for pool in (other, institutional):
            if index < len(pool) and pool[index] not in selected:
                selected.append(pool[index])
    selected = selected[:limit]
    report['coverage'].update(domains_available=len(leads), domains_selected=len(selected),
                              domains_omitted=len(leads)-len(selected), addresses_per_domain=4,
                              same_asn_scope='SEEDS_USER_DOMAINS_AND_PUBLIC_DIRECTORIES_NOT_ASN_CENSUS')
    for item in selected:
        try:
            addresses = sources.addresses(item['sni'])
        except ProbeError as error:
            report['issues'].append({'sni': item['sni'], 'code': error.code})
            continue
        if len(addresses) > 4:
            report['issues'].append({'sni': item['sni'], 'code': 'ADDRESS_LIMIT', 'omitted': len(addresses)-4})
        for address in addresses[:4]:
            if address == vps_ip:
                report['not_matched'].append({'sni': item['sni'], 'address': address, 'code': 'SELF_TARGET_ADDRESS'})
                continue
            network = None
            try:
                network = sources.network(address)
            except ProbeError as error:
                report['issues'].append({'sni': item['sni'], 'address': address, 'code': error.code})
            groups = []
            if network and set(network['asns']) & set(report['vps_network']['asns']):
                groups.append('same_asn')
            if item['institutions']:
                groups.append('nearby_institutions')
            if broad:
                groups.append('user_supplied' if item['sni'] in extra_domains else 'public_candidates')
            if not groups:
                report['not_matched'].append({'sni': item['sni'], 'address': address,
                                              'code': 'NO_GROUP_MATCH' if network else 'ASN_UNKNOWN'})
                continue
            key = item['sni'] + '@' + address
            candidate = {**item, 'id': key, 'address': address, 'port': 443, 'groups': groups,
                         'network': network, 'status': 'DISCOVERED_NOT_VERIFIED',
                         'observed_at': timestamp(), 'server_location': 'NOT_VERIFIED'}
            report['candidates'].append(candidate)
            for group in groups:
                report['groups'][group].append(key)
    report['source_requests'] = sources.requests
    report['coverage']['complete_asn_inventory'] = False
    if report['issues']:
        report['result'] = 'DISCOVERY_PARTIAL'
    report['empty_groups'] = [key for key, values in report['groups'].items() if not values]
    return report
