"""有界的公开数据读取；不扫描地址空间，不使用账户或付费接口。"""
import ipaddress
import json
import math
import ssl
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

from .inputs import ProbeError, dns_name


MAX_RESPONSE = 2 * 1024 * 1024
MAX_REQUESTS = 256
MIRRORS = 'https://www.debian.org/mirror/list'
MIRROR_MASTER = 'https://mirror-master.debian.org/status/Mirrors.masterlist'
INSTITUTION_TYPES = ('education', 'facility', 'company', 'nonprofit', 'government', 'healthcare')


def public_ipv4(value):
    try:
        ip = ipaddress.ip_address(value)
        if ip.version == 4 and ip.is_global and not ip.is_multicast:
            return str(ip)
    except (ValueError, TypeError):
        pass
    raise ProbeError('PUBLIC_IPV4_REQUIRED')


def coordinates(lat, lon):
    try:
        lat, lon = float(lat), float(lon)
        if math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180:
            return lat, lon
    except (ValueError, TypeError):
        pass
    raise ProbeError('COORDINATES_INVALID')


def distance_km(a, b):
    lat1, lat2 = math.radians(a[0]), math.radians(b[0])
    value = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(math.radians(b[1] - a[1]) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(min(1, max(0, value))))


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.domains = []

    def handle_starttag(self, tag, attrs):
        if tag != 'a':
            return
        for key, value in attrs:
            if key == 'href' and value:
                try:
                    url = urllib.parse.urlsplit(value)
                    if url.scheme in ('http', 'https', 'ftp', 'rsync') and not url.username:
                        name = dns_name(url.hostname)
                        if name not in self.domains:
                            self.domains.append(name)
                except (ValueError, ProbeError):
                    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class PublicSources:
    def __init__(self, timeout=5):
        self.timeout = timeout
        self.requests = 0
        self.network_cache = {}
        # 避免 create_default_context 的 SSLKEYLOGFILE 副作用和环境代理凭据。
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.load_default_certs()
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                                  urllib.request.HTTPSHandler(context=ctx), NoRedirect())

    def fetch(self, url, *, text=False):
        if self.requests >= MAX_REQUESTS:
            raise ProbeError('SOURCE_REQUEST_BUDGET')
        self.requests += 1
        try:
            request = urllib.request.Request(url, headers={'User-Agent': 'vps-kit-reality-discovery/1',
                                                          'Accept': 'text/html' if text else 'application/json'})
            with self.opener.open(request, timeout=self.timeout) as response:
                raw = response.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE:
                raise ProbeError('SOURCE_RESPONSE_SIZE')
            return raw.decode('utf-8') if text else json.loads(raw)
        except urllib.error.HTTPError as error:
            code = error.code
            error.close()
            raise ProbeError('SOURCE_HTTP_' + str(code)) from None
        except (OSError, urllib.error.URLError, UnicodeError, ValueError, RecursionError):
            raise ProbeError('SOURCE_UNAVAILABLE_OR_FORMAT') from None

    def network(self, address):
        address = public_ipv4(address)
        if address not in self.network_cache:
            url = 'https://stat.ripe.net/data/network-info/data.json?' + urllib.parse.urlencode({'resource': address})
            data = self.fetch(url)
            try:
                data = data['data']
                if (not isinstance(data['asns'], list) or not 1 <= len(data['asns']) <= 32
                        or any(type(n) not in (str, int) for n in data['asns'])):
                    raise ValueError()
                prefix = ipaddress.ip_network(data['prefix'])
                asns = sorted({int(n) for n in data['asns']})
                if not asns or any(not 1 <= n <= 4294967295 for n in asns) or ipaddress.ip_address(address) not in prefix:
                    raise ValueError()
            except (ValueError, TypeError, KeyError):
                raise ProbeError('ASN_RESPONSE_INVALID') from None
            self.network_cache[address] = {'asns': asns, 'prefix': str(prefix), 'source': url}
        return self.network_cache[address]

    def location(self, address):
        url = 'https://ipinfo.io/' + public_ipv4(address) + '/json'
        data = self.fetch(url)
        try:
            lat, lon = coordinates(*data['loc'].split(','))
            city, country = data.get('city', ''), data.get('country', '')
            if not isinstance(city, str) or not isinstance(country, str):
                raise ValueError()
            return {'latitude': lat, 'longitude': lon, 'city': city[:100], 'country': country[:2],
                    'source': url, 'accuracy': 'APPROXIMATE_IP_LOCATION'}
        except (ValueError, TypeError, KeyError, AttributeError):
            raise ProbeError('LOCATION_RESPONSE_INVALID') from None

    def addresses(self, domain):
        url = 'https://dns.google/resolve?' + urllib.parse.urlencode({'name': dns_name(domain), 'type': 'A'})
        data = self.fetch(url)
        try:
            if data['Status'] != 0:
                raise ProbeError('DNS_NO_A_RECORDS')
            result = []
            for record in data.get('Answer', []):
                if record['type'] == 1:
                    address = public_ipv4(record['data'])
                    if address not in result:
                        result.append(address)
            if not result:
                raise ProbeError('DNS_NO_A_RECORDS')
            return result
        except (KeyError, TypeError):
            raise ProbeError('DNS_RESPONSE_INVALID') from None

    def mirrors(self):
        parser = Links()
        parser.feed(self.fetch(MIRRORS, text=True))
        if not parser.domains:
            raise ProbeError('MIRROR_DIRECTORY_EMPTY')
        return parser.domains

    def geocode(self, city, country):
        """只返回明确匹配的城市；同名城市交给调用者选择，不静默取第一条。"""
        city_name, _, admin = city.partition(',')
        city_name, admin = city_name.strip(), admin.strip()
        url = 'https://geocoding-api.open-meteo.com/v1/search?' + urllib.parse.urlencode(
            {'name': city, 'countryCode': country, 'count': 20, 'language': 'en', 'format': 'json'})
        data = self.fetch(url)
        try:
            rows = data.get('results', [])
            if not isinstance(rows, list) or len(rows) > 20:
                raise ValueError()
            choices = []
            for row in rows:
                if row['country_code'] != country or row['name'].casefold() != city_name.casefold():
                    continue
                if admin and str(row.get('admin1', '')).casefold() != admin.casefold():
                    continue
                lat, lon = coordinates(row['latitude'], row['longitude'])
                choices.append({'latitude': lat, 'longitude': lon, 'city': row['name'],
                                'country': country, 'admin1': str(row.get('admin1', ''))[:100],
                                'source': url, 'accuracy': 'CITY_CENTER_NOT_DATACENTER'})
            return choices
        except (ValueError, TypeError, KeyError, AttributeError):
            raise ProbeError('GEOCODING_RESPONSE_INVALID') from None

    def regional_mirrors(self, country=None):
        """目录位置仅用于发现预算，不能证明 TLS 或网络距离。"""
        raw = self.fetch(MIRROR_MASTER, text=True)
        rows = []
        for block in raw.replace('\r\n', '\n').split('\n\n'):
            fields = {}
            for line in block.splitlines():
                key, sep, value = line.partition(':')
                if sep:
                    fields[key] = value.strip()
            if not fields.get('Archive-http'):
                continue
            try:
                domain = dns_name(fields.get('Site'))
            except (ProbeError, TypeError):
                continue
            rows.append((fields.get('Country', '').split(' ')[0], domain))
        if not rows:
            raise ProbeError('MIRROR_DIRECTORY_EMPTY')
        return list(dict.fromkeys(domain for _, domain in sorted(rows, key=lambda r: r[0] != country)))

    def institutions(self, latitude, longitude, radius, pages, *, kinds=('education', 'facility')):
        # 先按包围框查询，再用球面距离筛选；跨日期变更线时放宽经度，避免漏掉邻区。
        delta = radius / 111.0
        lon_delta = min(180, delta / max(0.001, math.cos(math.radians(latitude))))
        west, east = longitude - lon_delta, longitude + lon_delta
        if west < -180 or east > 180:
            west, east = -180, 180
        query = (f'locations.geonames_details.lat:[{max(-90, latitude-delta)} TO {min(90, latitude+delta)}] AND '
                 f'locations.geonames_details.lng:[{west} TO {east}]')
        records, coverage = [], []
        for kind in kinds:
            count, total, urls = 0, 0, []
            error_code = None
            for page in range(1, pages + 1):
                url = 'https://api.ror.org/v2/organizations?' + urllib.parse.urlencode(
                    {'query.advanced': query, 'filter': 'status:active,types:' + kind, 'page': page})
                try:
                    data = self.fetch(url)
                    urls.append(url)
                    if (not isinstance(data, dict) or not isinstance(data.get('items'), list)
                            or len(data['items']) > 20 or type(data.get('number_of_results')) is not int
                            or data['number_of_results'] < 0):
                        raise ProbeError('ROR_RESPONSE_INVALID')
                    total = data['number_of_results']
                    count += len(data['items'])
                    records.extend(data['items'])
                    if count >= total or not data['items']:
                        break
                except ProbeError as error:
                    error_code = error.code
                    break
            coverage.append({'type': kind, 'urls': urls, 'total_in_bounding_box': total,
                             'records_read': count, 'truncated': count < total, 'error': error_code})
        return records, {'source': 'ROR', 'queries': coverage,
                         'truncated': any(x['truncated'] for x in coverage)}
