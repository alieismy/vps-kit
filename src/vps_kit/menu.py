"""一次终端选择产生一份原命令报告，交互文字只写到 stderr。"""
import json
import sys

from . import __version__
from .reality import commands as reality
from .traffic import commands as traffic, host, menu_output, setup_commands
from .traffic.config import uuid_value
from .traffic.contracts import ContractError, require


def prompt(label):
    print(label, end=' ', file=sys.stderr, flush=True)
    return input().strip()


def choose(label, maximum):
    numbers = [str(i) for i in range(maximum + 1)]
    while True:
        answer = prompt(label)
        if answer in numbers:
            return int(answer)
        print(f'请输入 0 到 {maximum} 之间的选项编号。', file=sys.stderr)


def recommendation(cli_parser):
    print('请在要评估的 VPS 上运行。提交后将查询公开数据并连接候选站点。原始报告含 VPS 地址及位置。',
          file=sys.stderr)
    ip = prompt('该 VPS 的公网 IPv4：')
    location = prompt('城市和国家代码（例如 Los Angeles, US；直接回车改用经纬度）：')
    action = ['reality', 'recommend', '--vps-ip=' + ip]
    if location:
        position = ['--location=' + location]
    else:
        latitude = prompt('纬度：')
        longitude = prompt('经度：')
        country = prompt('两位国家代码（可直接回车跳过）：')
        position = ['--latitude=' + latitude, '--longitude=' + longitude]
        if country:
            position.append('--country=' + country)
    baseline = prompt('现用 SNI 域名（可留空；填写后将纳入公开 DNS 查询和同批验证）：')
    if baseline:
        action.append('--domain=' + baseline)
    report, code = reality.run_workflow(cli_parser.parse_args(action + position), select_location=choose_city)
    return report, code, baseline


def choose_city(cities):
    if not cities:
        print('没有找到匹配城市。可重新打开菜单，输入其他地名或改用经纬度。', file=sys.stderr)
        return None
    print('找到多个匹配地点，请选择运行 VPS 所在的位置。', file=sys.stderr)
    for index, city in enumerate(cities, 1):
        place = ', '.join(filter(None, (city['city'], city['admin1'], city['country'])))
        # 行政区名称来自公开服务，只向终端呈现可打印字符。
        place = ''.join(ch for ch in place if ch.isprintable())
        print(f"{index}. {place} ({city['latitude']}, {city['longitude']})", file=sys.stderr)
    selected = choose('地点编号（0 结束并保留地点查询报告）：', len(cities))
    return cities[selected - 1] if selected else None


def show_ranking(report, baseline):
    ranking = report['ranking']
    shortlist = ranking['shortlist']
    pending = report['verification']['pending_candidates']
    print(f'入选固定 IPv4/SNI 配对 {len(shortlist)} 个，待完成配对 {pending} 个。', file=sys.stderr)
    for row in shortlist:
        print(f"  {row['address']}:{row['port']}  SNI {row['sni']}  中位耗时 {row['median_connect_tls_ms']} ms",
              file=sys.stderr)
    if baseline:
        # 现用域名可能没有入选，仍应展示同批验证给出的所有配对结论。
        rows = [r for r in ranking['evaluations'] if 'USER_DOMAIN' in r['sources']]
        if not rows:
            print('现用域名未取得可对比的测量记录，请查看发现和验证报告。', file=sys.stderr)
        for row in rows:
            timing = (f"中位 / 最大 {row['median_connect_tls_ms']} / {row['max_connect_tls_ms']} ms"
                      if row['median_connect_tls_ms'] is not None else '无完整耗时')
            print(f"  现用域名 {row['sni']}  {row['address']}  {row['tier']}  {timing}", file=sys.stderr)
    print('采用前仍需验证实际 REALITY 客户端连接。', file=sys.stderr)


def export_report(cli_parser):
    print('离线处理发现、验证或推荐报告。分享副本保留候选地址、域名、ASN 和测量值。', file=sys.stderr)
    source = prompt('原始 JSON 报告路径：')
    output = prompt('新的分享副本路径（不能已存在）：')
    return reality.run(cli_parser.parse_args(['reality', 'redact', '--from-report=' + source, '--output=' + output]))


def required(label):
    value = prompt(label)
    require(value, 'MENU_INPUT_REQUIRED')
    return value


def configure(cli_parser):
    print('1. 首次安装预检\n2. 现有任务变更预检\n3. 应用已独立审阅的预检计划\n0. 退出', file=sys.stderr)
    mode = choose('请选择：', 3)
    if mode == 0:
        return None, 0
    if mode == 3:
        print('应用会更改受管文件或调度。请将随后显示的计划摘要、操作和激活方式与审阅记录核对。', file=sys.stderr)
        plan = required('已审阅的预检计划路径：')
        # 保留原生交互确认，不能从待应用文件自动生成确认参数。
        return setup_commands.run(cli_parser.parse_args(['traffic', 'apply', '--local', '--preflight-plan=' + plan]))

    print('预检会使用凭据读取本机面板，仅保存新计划及明确指定的新凭据文件。请使用受保护的绝对路径。', file=sys.stderr)
    action = ['traffic', 'preflight', '--local', '--out=' + required('新计划路径：')]
    if mode == 1:
        action.append('--package=' + required('安装包 ZIP 路径：'))
        action.append('--package-sha256=' + required('来自独立可信记录的包 SHA256：'))
        method = choose('凭据来源（1 隐藏输入并保存新文件，2 使用已有受保护文件，0 退出）：', 2)
        if method == 0:
            return None, 0
        if method == 1:
            action.append('--credential-out=' + required('新凭据文件路径（此处只填路径）：'))
        else:
            action.append('--token-file=' + required('已有凭据文件路径（此处只填路径）：'))
    return setup_commands.run(cli_parser.parse_args(action))


def manage_timer(cli_parser):
    mode = choose('管理调度（1 暂停，2 正常恢复，0 退出）：', 2)
    if mode == 0:
        return None, 0
    task = required('目标任务 ID（见流量状态总览）：')
    uuid_value(task)
    if mode == 1:
        action, effect = 'pause', '暂停计时器并记录维护操作。已在执行的操作可能仍会完成。'
    else:
        action, effect = 'resume', '使用现役凭据核对面板并启用未来调度，不跳过漏期，不立即清零。'
    print(f'目标任务 {task}。{effect}', file=sys.stderr)
    require(prompt(f'输入 {action} 确认，其他输入取消：') == action, 'MENU_CONFIRMATION_REQUIRED')
    args = cli_parser.parse_args(['traffic', action, '--local', '--task=' + task])
    try:
        return traffic.run(args), 0
    except (ContractError, OSError) as error:
        # 确认后的失败可能发生在写维护意图或改变 timer 之后。
        code = error.code if isinstance(error, ContractError) else 'LOCAL_IO_FAILURE'
        return {'result': 'FAIL', 'code': code, 'effects': 'REVIEW_PERSISTED_STATE',
                'automatic_retry': False, 'raw_input_hidden': True}, 2 if isinstance(error, ContractError) else 3


def traffic_action(cli_parser, choice):
    if choice == 3:
        print('使用受管凭据只读核验本机面板、调度和历史。', file=sys.stderr)
        return setup_commands.run(cli_parser.parse_args(['traffic', 'verify', '--local']))
    if choice == 4:
        task = required('任务 ID（见流量状态总览）：')
        return traffic.run(cli_parser.parse_args(['traffic', 'audit', '--local', '--task=' + task])), 0
    if choice == 5:
        return configure(cli_parser)
    if choice == 6:
        return host.read_status(), 0
    return manage_timer(cli_parser)


def run(cli_parser):
    if not (sys.stdin.isatty() and sys.stderr.isatty()):
        print('请在交互终端中运行 menu。批处理请直接使用 traffic 或 reality 子命令。', file=sys.stderr)
        print(json.dumps({'result': 'FAIL', 'code': 'MENU_REQUIRES_TTY'}))
        return 2
    choice, baseline = None, None
    try:
        print(f'vps-kit {__version__}\n1. REALITY 候选推荐与现用域名对比（联网）\n2. 离线导出脱敏分享副本\n'
              '3. 流量状态总览（使用受管凭据，只读 GET）\n4. 流量重置历史（只读审计）\n'
              '5. 配置流量任务（预检或应用）\n6. 本机环境检查（不读凭据）\n'
              '7. 管理已有任务（暂停或正常恢复）\n0. 退出', file=sys.stderr)
        choice = choose('请选择：', 7)
        if choice == 0:
            return 0
        if choice == 1:
            report, code, baseline = recommendation(cli_parser)
        elif choice == 2:
            report, code = export_report(cli_parser)
        else:
            report, code = traffic_action(cli_parser, choice)
            if report is None:
                return code
    except ContractError as error:
        menu_output.error(error.code)
        raise
    except (EOFError, KeyboardInterrupt):
        report, code = {'result': 'CANCELLED', 'automatic_retry': False}, 130
        if choice in (2, 5, 7):
            report['effects'] = 'REVIEW_PERSISTED_STATE'
            print('操作中断。请先核查目标文件或受管状态，勿直接重试。', file=sys.stderr)
    print(f"结果 {report.get('result', '环境信息已读取')}（退出码 {code}）", file=sys.stderr)
    if choice in (3, 4, 5, 6, 7) and report.get('result') != 'CANCELLED':
        menu_output.show(report)
    elif 'ranking' in report:
        show_ranking(report, baseline)
    elif report.get('result') == 'REPORT_REDACTED':
        print('分享副本已保存。发送前请复核候选域名、机构、时间和网络归属等关联信息。', file=sys.stderr)
    elif report.get('code') == 'REPORT_OUTPUT_EXISTS':
        print('目标已存在，未覆盖。请为分享副本指定新文件名。', file=sys.stderr)
    elif report.get('code') == 'REPORT_OUTPUT_NOT_CONFIRMED':
        print('无法确认副本是否完整保存，请先核对目标文件，勿直接分享。', file=sys.stderr)
    elif report.get('code'):
        print(report['code'], file=sys.stderr)
    print(json.dumps(report, ensure_ascii=True, sort_keys=True, indent=2), flush=True)
    return code
