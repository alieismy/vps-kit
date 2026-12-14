"""仅在本地处理工具报告。原始证据保持不变，分享副本不可重新导入。"""
import hashlib
import json
import os
import re

from ..traffic.contracts import ContractError, json_load, read_file, require
from ..traffic.native import candidate_path
from . import BROAD_SCHEMA, DISCOVERY_SCHEMA, RECOMMENDATION_SCHEMA, VERIFICATION_SCHEMA
from .inputs import ProbeError, public_ipv4


# 推荐报告会同时包含发现、逐轮采样和排序投影，可能大于单次公开服务响应。
REPORT_LIMIT = 16 * 1024 * 1024
SHARE_SCHEMA = 'vps-kit.reality-share/v1'


def _address(report, schemas, results, rows):
    require(isinstance(report, dict) and report.get('schema') in schemas
            and report.get('result') in results and isinstance(report.get(rows), list), 'REPORT_INVALID')
    address = report.get('vps_ipv4')
    require(isinstance(address, str) and public_ipv4(address) == address, 'REPORT_ADDRESS_INVALID')
    return address


def _vps_address(report):
    require(isinstance(report, dict), 'REPORT_INVALID')
    schema = report.get('schema')
    candidates = (DISCOVERY_SCHEMA, BROAD_SCHEMA)
    found = ('DISCOVERY_COMPLETE', 'DISCOVERY_PARTIAL')
    measured = (VERIFICATION_SCHEMA,)
    completed = ('VERIFICATION_COMPLETE', 'CANCELLED')
    if schema in candidates:
        return _address(report, candidates, found, 'candidates')
    if schema in measured:
        return _address(report, measured, completed, 'results')
    require(schema == RECOMMENDATION_SCHEMA, 'REPORT_SCHEMA_UNSUPPORTED')
    require(report.get('result') in ('RECOMMENDATION_COMPLETE', 'RECOMMENDATION_PARTIAL', 'CANCELLED')
            and isinstance(report.get('ranking'), dict)
            and isinstance(report['ranking'].get('shortlist'), list)
            and isinstance(report['ranking'].get('evaluations'), list), 'REPORT_INVALID')
    ip = _address(report.get('discovery'), (BROAD_SCHEMA,), found, 'candidates')
    require(ip == _address(report.get('verification'), measured, completed, 'results'), 'REPORT_ADDRESS_MISMATCH')
    return ip


def _scrub(value, address):
    if isinstance(value, list):
        return [_scrub(item, address) for item in value]
    if not isinstance(value, dict):
        # 自身目标、DNS 地址集合和域名评价可能反复包含本机地址。只处理完整值。
        return '<VPS_IP>' if value == address else value
    copy = {}
    for key, item in value.items():
        # ROR 查询 URL 中的经纬度范围和多个机构距离都可能泄露定位中心。
        if key in ('location', 'urls', 'distance_km'):
            continue
        if key == 'vps_network' and item is not None:
            require(isinstance(item, dict) and isinstance(item.get('asns'), list)
                    and all(type(n) is int for n in item['asns']), 'REPORT_INVALID')
            item = {'asns': item['asns']}
        if key == 'vps_ipv4':
            require(item == address, 'REPORT_ADDRESS_MISMATCH')
        copy[key] = _scrub(item, address)
    return copy


def export(source, destination):
    """先校验并生成完整副本，最后独占创建文件。出错时不打印输入或文件路径。"""
    try:
        raw = read_file(source, limit=REPORT_LIMIT)
        original = json_load(raw.removeprefix(b'\xef\xbb\xbf'), limit=REPORT_LIMIT)
        address = _vps_address(original)
        report = _scrub(original, address)
        report.update(schema=SHARE_SCHEMA, source_schema=original['schema'], purpose='SHARE_ONLY')
        data = (json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode()
        # 遇到未知字段中嵌入的本机地址时停止，不能全局替换而破坏其他候选。
        require(not re.search(rb'(?<![0-9])' + re.escape(address.encode()) + rb'(?![0-9])', data),
                'REPORT_ADDRESS_REMAINING')
        output = candidate_path(destination)
        candidate_path(output.resolve())
        fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0), 0o600)
    except (ContractError, ProbeError) as error:
        return {'result': 'FAIL', 'code': error.code, 'script_writes': 0, 'raw_input_hidden': True}, 2
    except FileExistsError:
        return {'result': 'FAIL', 'code': 'REPORT_OUTPUT_EXISTS', 'script_writes': 0}, 2
    except (OSError, ValueError, RuntimeError):
        return {'result': 'FAIL', 'code': 'REPORT_OUTPUT_CREATE_FAILED', 'script_writes': 0}, 3
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    except (OSError, KeyboardInterrupt) as error:
        cancelled = isinstance(error, KeyboardInterrupt)
        return {'result': 'CANCELLED' if cancelled else 'FAIL', 'code': 'REPORT_OUTPUT_NOT_CONFIRMED',
                'automatic_retry': False}, 130 if cancelled else 3
    return {'result': 'REPORT_REDACTED', 'source_schema': original['schema'],
            'sha256': hashlib.sha256(data).hexdigest(), 'script_writes': 1}, 0
