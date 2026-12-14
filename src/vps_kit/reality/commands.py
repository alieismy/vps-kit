"""有限候选串行检查；报告未完成项，运行期不调用外部程序。"""
import math

from .inputs import MAX_ROWS, ProbeError, RejectedRow, port_number, read_scanner, single_candidate


def add_arguments(tools):
    parser = tools.add_parser('reality', help='REALITY 候选发现、验证、推荐和本地报告脱敏')
    actions = parser.add_subparsers(dest='action')
    probe = actions.add_parser('probe', help='单目标或 RealiTLScanner v0.2.3 CSV 配对复验；将发送 TCP/TLS')
    source = probe.add_mutually_exclusive_group(required=True)
    source.add_argument('--target', help='HOST:PORT，IPv6 使用 [IP]:PORT')
    source.add_argument('--from-scanner', metavar='FILE', help='v0.2.3 CSV，不执行扫描器')
    probe.add_argument('--sni', help='单目标的具体 DNS 名称，不接受 IP/通配符')
    probe.add_argument('--port', help='仅 CSV 输入；扫描端口，默认 443（CSV 不含端口）')
    probe.add_argument('--timeout', default='5', help='每次 TCP/TLS 阶段超时秒数，0.1–30；不含 OS DNS 等待')
    discovery = actions.add_parser('discover', help='公开数据发现同 ASN/附近机构候选；不扫描网段')
    discovery.add_argument('--vps-ip', required=True, help='VPS 公网 IPv4；会提交给 RIPEstat/IPinfo')
    discovery.add_argument('--latitude', help='显式指定 VPS 纬度，与 --longitude 一起使用')
    discovery.add_argument('--longitude', help='显式指定 VPS 经度，跳过 IPinfo 定位')
    discovery.add_argument('--radius-km', default='100', help='机构位置搜索半径，1–500 km；不是服务器距离')
    discovery.add_argument('--institution-pages', default='3', help='ROR 每类页数上限，1–5；教育/研究设施各查，每页最多 20 条')
    discovery.add_argument('--max-domains', default='40', help='最多查询 1–100 个域名，每域名最多 4 个 IPv4')
    discovery.add_argument('--domain', action='append', default=[], help='补充候选域名，可重复；优先纳入预算')
    discovery.add_argument('--timeout', default='5', help='公开源单次请求超时，0.1–30 秒；不含 OS DNS 等待')
    verify = actions.add_parser('verify', help='在执行主机刷新 DNS/ASN，验证候选 TLS 与 HTTP HEAD')
    verify.add_argument('--from-discovery', required=True, metavar='FILE', help='discover 输出的 JSON')
    verify.add_argument('--samples', default='3', help='每个地址计划采样次数，1–5；不是失败重试')
    verify.add_argument('--max-candidates', default='20', help='最多验证 1–40 个域名/IP 配对；省略项显式报告')
    verify.add_argument('--timeout', default='5', help='连接/握手/HTTP 阶段超时，0.1–30 秒；不含 OS DNS 等待')
    recommend = actions.add_parser('recommend', help='跨机构发现、从执行主机验证并按同 ASN 优先策略推荐')
    recommend.add_argument('--vps-ip', required=True, help='执行测试的 VPS 公网 IPv4')
    recommend.add_argument('--location', help='城市[, 州全名], 国家代码，如 Los Angeles, California, US；同名不唯一时返回选项')
    recommend.add_argument('--latitude', help='明确纬度；与 longitude 一起使用，不能与 location 同用')
    recommend.add_argument('--longitude', help='明确经度')
    recommend.add_argument('--country', help='坐标模式可选的两位国家代码，用于镜像目录发现顺序')
    recommend.add_argument('--domain', action='append', default=[], help='优先验证的基准/补充域名；不再受分组过滤')
    recommend.add_argument('--radius-km', default='100', help='机构发现半径，1–500 km；不是主机位置')
    recommend.add_argument('--institution-pages', default='1', help='六类机构各读取 1–3 页')
    recommend.add_argument('--max-domains', default='40', help='公开 DNS 查询域名预算，1–100')
    recommend.add_argument('--max-candidates', default='80', help='总配对验证预算，1–160；未测项显式报告')
    recommend.add_argument('--samples', default='3', help='每配对 1–5 次 TLS 采样')
    recommend.add_argument('--top', default='10', help='推荐不同域名数量，1–30')
    recommend.add_argument('--max-connect-ms', default='150', help='候选最大 TCP+TLS 耗时预算，1–30000 ms；非官方阈值')
    recommend.add_argument('--timeout', default='5', help='单阶段超时，0.1–30 秒；不含 OS DNS 等待')
    redact = actions.add_parser('redact', help='离线导出脱敏分享副本，保留原始报告')
    redact.add_argument('--from-report', required=True, metavar='FILE', help='发现、验证或推荐报告 JSON')
    redact.add_argument('--output', required=True, metavar='FILE', help='新的本地 JSON 文件，不覆盖已有文件')


def numeric(value, low, high, integer=False):
    try:
        result = int(value) if integer else float(value)
        if math.isfinite(result) and low <= result <= high:
            return result
    except (ValueError, TypeError):
        pass
    raise ProbeError('DISCOVERY_OR_VERIFY_ARGUMENTS')


def run_workflow(args, *, select_location=None):
    try:
        from .sources import PublicSources, coordinates, public_ipv4
        from .discovery import discover
        from .verification import read_candidates, verify
        timeout = numeric(args.timeout, 0.1, 30)
        if args.action == 'recommend':
            from .recommendation import recommend, location_query
            from .inputs import dns_name
            ip = public_ipv4(args.vps_ip)
            if (args.latitude is None) != (args.longitude is None):
                raise ProbeError('COORDINATES_PAIR_REQUIRED')
            center = coordinates(args.latitude, args.longitude) if args.latitude is not None else None
            if bool(args.location) == (center is not None):
                raise ProbeError('LOCATION_OR_COORDINATES_REQUIRED')
            country = args.country.upper() if args.country else None
            if country and (len(country) != 2 or not country.isascii() or not country.isalpha()):
                raise ProbeError('COUNTRY_CODE_INVALID')
            if args.location:
                _, inferred_country = location_query(args.location)
                if country and country != inferred_country:
                    raise ProbeError('LOCATION_COUNTRY_CONFLICT')
            radius = numeric(args.radius_km, 1, 500)
            pages = numeric(args.institution_pages, 1, 3, True)
            limit = numeric(args.max_domains, 1, 100, True)
            candidate_limit = numeric(args.max_candidates, 1, 160, True)
            samples = numeric(args.samples, 1, 5, True)
            top = numeric(args.top, 1, 30, True)
            latency = numeric(args.max_connect_ms, 1, 30000)
            domains = list(dict.fromkeys(dns_name(d) for d in args.domain))
            if len(domains) > limit:
                raise ProbeError('EXPLICIT_DOMAINS_EXCEED_LIMIT')
            sources = PublicSources(timeout)
            options = dict(radius=radius, pages=pages, limit=limit, extra_domains=domains,
                           samples=samples, candidate_limit=candidate_limit, top=top, max_connect_ms=latency)
            report = recommend(sources, ip, center=center, location=args.location, country=country, **options)
            if report['result'] == 'LOCATION_SELECTION_REQUIRED' and select_location is not None:
                city = select_location(report['location_choices'])
                if city is not None:
                    # 同一次公开查询预算，保留地理编码的来源和城市中心精度。
                    report = recommend(sources, ip, center=(city['latitude'], city['longitude']),
                                       location=None, country=city['country'], **options)
                    if 'location' in report.get('discovery', {}):
                        report['discovery']['location'] = city
            if report['result'] == 'LOCATION_SELECTION_REQUIRED':
                code = 2
            elif report['result'] == 'CANCELLED':
                code = 130
            else:
                code = 0 if report['result'] == 'RECOMMENDATION_COMPLETE' and report['ranking']['shortlist'] else 1
        elif args.action == 'discover':
            ip = public_ipv4(args.vps_ip)
            if (args.latitude is None) != (args.longitude is None):
                raise ProbeError('COORDINATES_PAIR_REQUIRED')
            center = coordinates(args.latitude, args.longitude) if args.latitude is not None else None
            radius = numeric(args.radius_km, 1, 500)
            pages = numeric(args.institution_pages, 1, 5, True)
            limit = numeric(args.max_domains, 1, 100, True)
            from .inputs import dns_name
            domains = list(dict.fromkeys(dns_name(d) for d in args.domain))
            if len(domains) > limit:
                raise ProbeError('EXPLICIT_DOMAINS_EXCEED_LIMIT')
            report = discover(PublicSources(timeout), ip, center=center, radius=radius,
                              pages=pages, limit=limit, extra_domains=domains)
            code = 0 if report['result'] == 'DISCOVERY_COMPLETE' else 1
        else:
            samples = numeric(args.samples, 1, 5, True)
            limit = numeric(args.max_candidates, 1, 40, True)
            ip, rows = read_candidates(args.from_discovery)
            if not rows:
                raise ProbeError('NO_CANDIDATES_TO_VERIFY')
            report = verify(PublicSources(timeout), ip, rows, timeout=timeout, samples=samples, limit=limit)
            code = 0 if (report['results'] and not report['issues'] and not report['pending_candidates']
                         and all(r['status'] == 'CANDIDATE_PASS' for r in report['results'])) else 1
            if report['result'] == 'CANCELLED':
                code = 130
        return report, code
    except ProbeError as error:
        return {'result': 'FAIL', 'code': error.code, 'script_writes': 0, 'raw_input_hidden': True}, 2
    except ImportError:
        return {'result': 'FAIL', 'code': 'PROBE_SSL_UNAVAILABLE', 'script_writes': 0}, 2
    except KeyboardInterrupt:
        return {'result': 'CANCELLED', 'script_writes': 0, 'automatic_retry': False}, 130


def run(args):
    if getattr(args, 'action', None) == 'redact':
        from .redaction import export
        return export(args.from_report, args.output)
    if getattr(args, 'action', 'probe') in ('discover', 'verify', 'recommend'):
        return run_workflow(args)
    report = {'result': 'FAIL', 'schema': 'vps-kit.reality-probe/v1', 'results': [],
              'http': 'NOT_TESTED', 'reality': 'NOT_TESTED', 'script_writes': 0,
              'automatic_retry': False, 'connections_attempted': 0, 'input_rows': 0,
              'completed_rows': 0, 'pending_rows': 0}
    try:
        if args.target is not None:
            if not args.sni or args.port is not None:
                raise ProbeError('PROBE_ARGUMENTS')
            rows = [single_candidate(args.target, args.sni)]
            report['port_source'] = 'explicit_target'
        else:
            if args.sni is not None:
                raise ProbeError('PROBE_ARGUMENTS')
            port = port_number(args.port) if args.port is not None else 443
            rows = read_scanner(args.from_scanner, port)
            report['port_source'] = 'scanner_cli_override' if args.port is not None else 'scanner_cli_default'
        try:
            timeout = float(args.timeout)
        except ValueError:
            raise ProbeError('PROBE_TIMEOUT_INVALID') from None
        if not math.isfinite(timeout) or not 0.1 <= timeout <= 30:
            raise ProbeError('PROBE_TIMEOUT_INVALID')
        report.update(input_rows=len(rows), pending_rows=len(rows), timeout_seconds=timeout)
        # ssl 的缺失/不兼容不能影响原有 traffic 命令或离线参数帮助。
        try:
            from . import probe
        except ImportError:
            raise ProbeError('PROBE_SSL_UNAVAILABLE') from None
        report.update(environment=probe.environment(), started_at=probe.timestamp(),
                      baseline='TLS1.3_X25519_H2_TRUSTED_SAN',
                      limits={'rows': MAX_ROWS, 'addresses_per_host': probe.MAX_ADDRESSES,
                              'connections': probe.MAX_CONNECTIONS})
        context = probe.create_context()
        for row in rows:
            if isinstance(row, RejectedRow):
                report['results'].append({'source_row': row.source_row, 'status': 'INCOMPLETE', 'code': row.code})
            else:
                try:
                    addresses = probe.resolve_addresses(row)
                except (OSError, ProbeError) as error:
                    report['results'].append({**probe.candidate_result(row), 'status': 'INCOMPLETE',
                                              'code': error.code if isinstance(error, ProbeError) else 'DNS_LOOKUP_FAILED'})
                else:
                    tested = 0
                    for address in addresses[:probe.MAX_ADDRESSES]:
                        if report['connections_attempted'] >= probe.MAX_CONNECTIONS:
                            break
                        report['connections_attempted'] += 1
                        report['results'].append(probe.probe_address(row, address, timeout, context))
                        tested += 1
                    # 预算耗尽仍逐行报告未覆盖范围，不把已通过的地址泛化为整个域名通过。
                    if tested < len(addresses):
                        report['results'].append({**probe.candidate_result(row), 'status': 'INCOMPLETE',
                                                  'code': 'ADDRESS_BUDGET_EXHAUSTED',
                                                  'unprobed_count': len(addresses) - tested,
                                                  'unprobed_address_sample': addresses[tested:tested + 16]})
            report['completed_rows'] += 1
            report['pending_rows'] -= 1
        report.update(result='PROBE_COMPLETE', finished_at=probe.timestamp())
        return report, 0 if report['results'] and all(item['status'] == 'BASELINE_PASS' for item in report['results']) else 1
    except ProbeError as error:
        report.update(code=error.code, raw_input_hidden=True)
        return report, 2
    except KeyboardInterrupt:
        report.update(result='CANCELLED', code='PROBE_CANCELLED')
        return report, 130
