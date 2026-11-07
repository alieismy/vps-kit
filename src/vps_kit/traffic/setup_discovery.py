"""新任务候选发现。固定GET、完整集合、有限调用；不会放宽最终版本适配。"""
from .config import EMAIL, uuid_value
from .contracts import ContractError, boolean, canonical, integer, json_load, require, text
from .panel import ReadEndpoint, get_adapter, origin_guid, unwrap


class CandidateDiscovery:
    def __init__(self, panel, reader):
        self.reader = reader
        self.adapter = get_adapter(panel['version'])
        self.raw = reader.get(ReadEndpoint.INBOUNDS)
        values = unwrap(self.raw)
        require(type(values) is list and all(type(i) is dict for i in values), 'API_INBOUNDS_LIST')
        for value in values:
            integer(value.get('id'), 'API_INBOUND_ID', 1)
        require(len({v['id'] for v in values}) == len(values), 'API_INBOUND_DUPLICATE')
        self.rows, self.entries = [], {}
        self.status = None
        if panel['version'] == '3.11.0' and any(v.get('originNodeGuid', '') != '' for v in values):
            self.status = unwrap(reader.get(ReadEndpoint.STATUS))
            require(type(self.status) is dict and origin_guid(self.status.get('panelGuid')), 'API_PANEL_GUID')
        for value in values:
            code = None
            count = None
            try:
                require(value.get('protocol') == 'vless', 'CONFIG_PROTOCOL')
                require(value.get('nodeId') is None, 'API_REMOTE_NODE')
                origin = value.get('originNodeGuid', '')
                if panel['version'] == '3.11.0' and origin != '':
                    require(origin_guid(origin), 'API_ORIGIN_GUID')
                    require(self.status and origin == self.status['panelGuid'], 'API_REMOTE_ORIGIN')
                else:
                    require(origin == '', 'API_REMOTE_ORIGIN')
                settings = json_load(value['settings']) if type(value.get('settings')) is str else value.get('settings')
                require(type(settings) is dict and type(settings.get('clients')) is list, 'API_SETTINGS')
                clients = settings['clients']
                require(1 <= len(clients) <= 16 and all(type(c) is dict for c in clients), 'API_CLIENT_SET')
                for client in clients:
                    require(type(client.get('email')) is str and EMAIL.fullmatch(client['email']), 'CONFIG_EMAIL')
                    uuid_value(client.get('id'))
                require(len({c['email'] for c in clients}) == len(clients) and
                        len({c['id'] for c in clients}) == len(clients), 'CONFIG_CLIENT_DUPLICATE')
                text(value.get('remark'), 'API_INBOUND_BINDING')
                text(value.get('listen'), 'API_INBOUND_BINDING', 100, empty=True)
                integer(value.get('port'), 'CONFIG_PORT', 1, 65535)
                integer(value.get('total'), 'API_INBOUND_QUOTA')
                count = len(clients)
                self.entries[value['id']] = (value, clients)
            except ContractError as error:
                code = error.code
            # json输出会转义控制字符；交互输出也必须用JSON转义后的标签。
            label = value.get('remark') if type(value.get('remark')) is str else ''
            self.rows.append({'id': value['id'], 'remark': label[:256], 'protocol': value.get('protocol')
                              if value.get('protocol') in ('vless', 'vmess', 'trojan', 'shadowsocks') else 'unsupported',
                              'client_count': count, 'selectable': code is None, 'code': code})

    def select(self, inbound_id):
        require(inbound_id in self.entries, 'PREFLIGHT_INBOUND_NOT_SELECTABLE')
        inbound, embedded = self.entries[inbound_id]
        clients = []
        for entry in embedded:
            detail = unwrap(self.reader.get(ReadEndpoint.CLIENT, entry['email']))
            require(type(detail) is dict and type(detail.get('client')) is dict, 'API_CLIENT_DETAIL')
            record = detail['client']
            client = {'record_id': integer(record.get('id'), 'API_CLIENT_ID', 1),
                      'uuid': record.get('uuid'), 'email': record.get('email'),
                      'quota_bytes': integer(record.get('totalGB'), 'API_CLIENT_QUOTA')}
            uuid_value(client['uuid'])
            require(client['uuid'] == entry['id'] and client['email'] == entry['email'], 'API_CLIENT_BINDING')
            # 既有适配器在发现阶段也核对共享关联、周期和嵌入/详情一致性。
            self.adapter.periods(entry, 'embedded')
            boolean(entry.get('enable'), 'API_EMBEDDED_ENABLE')
            require(integer(entry.get('totalGB'), 'API_EMBEDDED_QUOTA') == client['quota_bytes'], 'API_EMBEDDED_QUOTA_MISMATCH')
            enabled = self.adapter.client_detail(entry, canonical({'success': True, 'obj': detail}), client, inbound_id)
            traffic = self.reader.get(ReadEndpoint.TRAFFIC, entry['email'])
            # 尚未获得用户策略，仅核对表示和计数；最终observe才核对策略授权。
            t = unwrap(traffic)
            require(type(t) is dict and type(t.get('enable')) is bool, 'API_TRAFFIC_ENABLE_TYPE')
            self.adapter.client_traffic(enabled, traffic, client, (enabled, t['enable']))
            clients.append(client)
        require(len({c['record_id'] for c in clients}) == len(clients), 'CONFIG_CLIENT_DUPLICATE')
        return {'inbound': {'id': inbound['id'], 'remark': inbound['remark'], 'listen': inbound['listen'],
                            'port': inbound['port'], 'protocol': inbound['protocol'], 'quota_bytes': inbound['total']},
                'clients': sorted(clients, key=lambda c: c['record_id'])}
