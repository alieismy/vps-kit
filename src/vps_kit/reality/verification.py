"""在执行主机刷新 DNS/ASN，复用 TLS 探针并读取有限 HTTP 响应头。"""
import json
import os
import socket
import stat
import statistics
import time
import urllib.parse

from . import DISCOVERY_SCHEMA as SCHEMA, BROAD_SCHEMA, VERIFICATION_SCHEMA, probe
from .inputs import Candidate, ProbeError, dns_name
from .sources import MAX_RESPONSE, public_ipv4


GROUPS = {'same_asn', 'nearby_institutions'}
EXTENDED_GROUPS = GROUPS | {'user_supplied', 'public_candidates'}


def read_candidates(path):
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0))
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_RESPONSE:
                raise ProbeError('CANDIDATE_FILE_SIZE_OR_TYPE')
            raw = stream.read(MAX_RESPONSE + 1)
        if len(raw) > MAX_RESPONSE:
            raise ProbeError('CANDIDATE_FILE_SIZE_OR_TYPE')
        data = json.loads(raw.decode('utf-8-sig'))
        if (data['schema'] not in (SCHEMA, BROAD_SCHEMA) or data['result'] not in ('DISCOVERY_COMPLETE', 'DISCOVERY_PARTIAL')
                or not isinstance(data['candidates'], list) or len(data['candidates']) > 400):
            raise ValueError()
        vps_ip = public_ipv4(data['vps_ipv4'])
        candidates, seen = [], set()
        for row in data['candidates']:
            domain, address = dns_name(row['sni']), public_ipv4(row['address'])
            if address == vps_ip:
                raise ProbeError('SELF_TARGET_ADDRESS')
            groups = row['groups']
            if (type(row['port']) is not int or row['port'] != 443 or not isinstance(groups, list)
                    or not groups or any(not isinstance(g, str) or g not in
                                        (EXTENDED_GROUPS if data['schema'] == BROAD_SCHEMA else GROUPS) for g in groups)):
                raise ValueError()
            key = (domain, address)
            if key not in seen:
                seen.add(key)
                candidates.append({'sni': domain, 'address': address, 'groups': sorted(set(groups))})
        return vps_ip, candidates
    except OSError:
        raise ProbeError('CANDIDATE_FILE_READ') from None
    except (ValueError, UnicodeError, TypeError, KeyError, RecursionError):
        raise ProbeError('CANDIDATE_FILE_INVALID') from None


def current_addresses(domain):
    records = socket.getaddrinfo(domain, 443, socket.AF_INET, socket.SOCK_STREAM)
    addresses = []
    for family, _, _, _, destination in records:
        if family == socket.AF_INET:
            try:
                address = public_ipv4(destination[0])
            except ProbeError:
                raise ProbeError('DNS_NONPUBLIC_OR_RESERVED_ADDRESS') from None
            if address not in addresses:
                addresses.append(address)
    if not addresses:
        raise ProbeError('DNS_NO_A_RECORDS')
    return addresses


def http_headers(domain, address, timeout, context, *, port=443):
    """固定 IP + 原 SNI/Host；只发 HEAD，不跟随跳转、不下载站点内容。"""
    result = {'method': 'HEAD', 'path': '/', 'status': 'INCOMPLETE', 'redirect_followed': False}
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
            connection.settimeout(timeout)
            connection.connect((public_ipv4(address), port))
            with context.wrap_socket(connection, server_hostname=domain) as tls:
                tls.sendall(('HEAD / HTTP/1.1\r\nHost: ' + domain +
                             '\r\nUser-Agent: vps-kit-reality-verify/1\r\nConnection: close\r\n\r\n').encode('ascii'))
                deadline = time.monotonic() + timeout
                raw = b''
                while b'\r\n\r\n' not in raw:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError()
                    tls.settimeout(remaining)
                    chunk = tls.recv(min(4096, 32768 - len(raw)))
                    if not chunk:
                        raise ProbeError('HTTP_HEADERS_INCOMPLETE')
                    raw += chunk
                    if len(raw) >= 32768 and b'\r\n\r\n' not in raw:
                        raise ProbeError('HTTP_HEADER_LIMIT')
                lines = raw.split(b'\r\n\r\n', 1)[0].decode('iso-8859-1').split('\r\n')
                parts = lines[0].split(' ', 2)
                if len(parts) < 2 or parts[0] not in ('HTTP/1.0', 'HTTP/1.1') or not parts[1].isdigit():
                    raise ProbeError('HTTP_STATUS_INVALID')
                status = int(parts[1])
                if not 100 <= status <= 599:
                    raise ProbeError('HTTP_STATUS_INVALID')
                headers = {}
                for line in lines[1:]:
                    name, sep, value = line.partition(':')
                    if sep:
                        headers[name.lower()] = value.strip()
                hints = []
                if 'cloudflare' in headers.get('server', '').lower() or 'cf-ray' in headers:
                    hints.append('CLOUDFLARE_HEADER_HINT')
                if 'via' in headers:
                    hints.append('PROXY_HEADER_HINT')
                result.update(status='OBSERVED', status_code=status, hints=hints,
                              disposition='OK' if 200 <= status < 300 else 'REVIEW_REQUIRED')
                if 300 <= status < 400:
                    # 不保存 Location 的路径、查询或用户信息，防止记录动态令牌。
                    location = urllib.parse.urlsplit(headers.get('location', ''))
                    result['redirect_host'] = dns_name(location.hostname) if location.hostname else None
                return result
    except ProbeError as error:
        result['code'] = error.code
    except (OSError, ValueError, UnicodeError):
        result['code'] = 'HTTP_CONNECTION_OR_RESPONSE_FAILED'
    return result


def verify(sources, vps_ip, rows, *, timeout=5, samples=3, limit=20):
    context = probe.create_context()
    http_context = probe.create_context()
    http_context.set_alpn_protocols(['http/1.1'])
    groups = EXTENDED_GROUPS if any(set(r['groups']) - GROUPS for r in rows) else GROUPS
    report = {'schema': VERIFICATION_SCHEMA, 'result': 'VERIFICATION_COMPLETE',
              'started_at': probe.timestamp(), 'vps_ipv4': vps_ip, 'environment': probe.environment(),
              'vantage': 'EXECUTING_HOST_NOT_ATTESTED_AS_VPS', 'script_writes': 0,
              'reality': 'NOT_TESTED', 'results': [], 'groups': {g: [] for g in sorted(groups)},
              'issues': [], 'connections_attempted': 0, 'candidates_omitted': max(0, len(rows)-limit),
              'samples_per_address': samples, 'automatic_retry': False, 'address_family': 'IPv4'}
    try:
        network = sources.network(vps_ip)
    except ProbeError as error:
        network = None
        report['issues'].append({'source': 'VPS_ASN', 'code': error.code})
    report['vps_network'] = network
    dns_cache = {}
    try:
        for row in rows[:limit]:
            domain, address = row['sni'], row['address']
            item = {'id': domain + '@' + address, 'sni': domain, 'address': address, 'port': 443,
                    'discovery_groups': row['groups'], 'status': 'INCOMPLETE', 'samples': [],
                    'http': {'status': 'NOT_TESTED'}, 'groups': [], 'issues': [], 'completed': False}
            report['results'].append(item)
            try:
                if domain not in dns_cache:
                    dns_cache[domain] = current_addresses(domain)
                item['current_addresses'] = dns_cache[domain]
                if address not in dns_cache[domain]:
                    item['code'] = 'DNS_CHANGED_REDISCOVER'
                    item['completed'] = True
                    continue
            except (OSError, ProbeError) as error:
                item['code'] = error.code if isinstance(error, ProbeError) else 'DNS_LOOKUP_FAILED'
                item['completed'] = True
                continue
            try:
                item['network'] = sources.network(address)
                if network and set(network['asns']) & set(item['network']['asns']):
                    item['groups'].append('same_asn')
                elif network and 'same_asn' in row['groups']:
                    item['issues'].append('ASN_CHANGED')
            except ProbeError as error:
                item['issues'].append(error.code)
            if 'nearby_institutions' in row['groups']:
                item['groups'].append('nearby_institutions')
                item['institution_evidence'] = 'DISCOVERY_FILE_NOT_REQUERIED'
            item['groups'].extend(g for g in ('user_supplied', 'public_candidates') if g in row['groups'])
            candidate = Candidate(address, 443, domain, sni_source='discovery_revalidated_dns')
            for _ in range(samples):
                report['connections_attempted'] += 1
                item['samples'].append(probe.probe_address(candidate, address, timeout, context))
            passed = [s for s in item['samples'] if s['status'] == 'BASELINE_PASS']
            item['baseline_passes'] = len(passed)
            if len(passed) == samples:
                report['connections_attempted'] += 1
                item['http'] = http_headers(domain, address, timeout, http_context)
                item['median_connect_tls_ms'] = round(statistics.median(s['tcp_ms'] + s['tls_ms'] for s in passed), 3)
                item['max_connect_tls_ms'] = max(s['tcp_ms'] + s['tls_ms'] for s in passed)
                if item['http'].get('disposition') == 'OK' and not item['http'].get('hints') and not item['issues']:
                    item['status'] = 'CANDIDATE_PASS'
                else:
                    item['status'] = 'REVIEW_REQUIRED'
            elif any(s['status'] == 'BASELINE_FAIL' for s in item['samples']):
                item['status'] = 'BASELINE_FAIL'
            else:
                item['status'] = 'INCOMPLETE'
            item['completed'] = True
        for domain, addresses in dns_cache.items():
            tested = {r['address'] for r in report['results'] if r['sni'] == domain and r['samples']}
            untested = [address for address in addresses if address not in tested]
            if untested:
                report['issues'].append({'sni': domain, 'code': 'CURRENT_ADDRESSES_UNTESTED', 'addresses': untested})
        order = {'CANDIDATE_PASS': 0, 'REVIEW_REQUIRED': 1, 'INCOMPLETE': 2, 'BASELINE_FAIL': 3}
        for item in sorted(report['results'], key=lambda x: (order[x['status']], -x.get('baseline_passes', 0),
                                                           x.get('median_connect_tls_ms', float('inf')), x['id'])):
            for group in item['groups']:
                report['groups'][group].append(item['id'])
    except KeyboardInterrupt:
        report['result'] = 'CANCELLED'
    report.update(finished_at=probe.timestamp(), source_requests=sources.requests,
                  stability='SHORT_RUN_ONLY', pending_candidates=len(rows)-sum(r['completed'] for r in report['results']))
    return report
