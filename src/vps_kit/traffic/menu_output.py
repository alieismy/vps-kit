"""把原命令报告呈现给终端操作者。只读传入的结果，不再查询或改变任务。"""
from collections import Counter
import sys


def line(message):
    # 诊断码、环境和配置字段来自本机或日志，终端不解释其中的控制字符。
    print(''.join(ch for ch in message if ch.isprintable()), file=sys.stderr)


def value(report, key):
    return report.get(key) if report.get(key) is not None else '—'


def error(code):
    hints = {
        'P2_REQUIRES_LINUX_ROOT': '请在目标 Linux 主机使用 root 执行该操作。',
        'PROGRAM_NOT_ACTIVE_RELEASE': '请从已登记的 /usr/local/bin/vps-kit 运行。旧版需按升级指南处理。',
        'PROGRAM_CHANGED': '先核查受管版本和程序摘要，勿覆盖现役目录。',
        'PROGRAM_CHANGED_P3_UPGRADE_REQUIRED': '请先按整包升级流程核对受管版本，再变更任务。',
        'MENU_INPUT_REQUIRED': '必填项不能为空。',
        'MENU_CONFIRMATION_REQUIRED': '未确认，未执行调度操作。',
        'PLAN_CONFIRMATION_REQUIRED': '未确认，未应用计划。',
        'CONFIG_UUID': '请从状态总览复制完整的任务 ID。',
        'TASK_CONFIRMATION_MISMATCH': '所填 ID 与当前受管任务不一致，请重新核对。',
        'PANEL_ALIGNMENT_REQUIRED': '请核查面板额度与建议上限。受管任务须先按维护流程暂停并备份再对齐。',
        'LEGACY_REVIEW_REQUIRED': '发现旧任务，请先按对应接管流程核查。',
        'MISSED_REQUIRES_EXPLICIT_SKIP': '存在漏期，请先审计记录。菜单不提供跳期。',
        'HISTORY_UNRESOLVED': '有未决请求，请对照账本和面板证据核查，勿重发。',
        'RESUME_NEAR_BOUNDARY': '距下一边界过近，请核查授权和维护窗口。',
        'PLAN_STALE': '预检后状态已变化，请核查后重新预检。',
        'PLAN_PRESERVE_PAUSED': '已暂停的任务必须保持 paused，应用并核验后再单独确认恢复。',
        'PREFLIGHT_CHANGE_ARGUMENTS': '已有任务请使用变更预检，沿用受管凭据。',
        'PREFLIGHT_PACKAGE_REQUIRED': '首次安装预检需要匹配的安装包和独立取得的 SHA256。',
        'CANDIDATE_MANAGED_PATH': '候选文件必须保存在管理区之外。',
        'PLAN_DESTINATION_EXISTS': '目标已存在，请核对原文件并选择新路径。',
    }
    hint = hints.get(code, '')
    if code.startswith('VMRACK_'):
        hint = '核查接管证明、固定 30 天周期和原锚点。禁止绕过守卫或改写历史。'
    line(f'{code}  {hint}'.rstrip())


def show_status(report):
    line(f"任务 {value(report, 'task_id')}  修订 {value(report, 'revision')}  "
         f"受管版本 {value(report, 'active_release_version')}  面板配置版本 {value(report, 'panel_version')}")
    line(f"部署 {value(report, 'deployment_stage')}  维护 {value(report, 'maintenance_stage')}  "
         f"计时器 {report['timer_state']}  授权 {report['authorization_state']}")
    schedule = report.get('schedule')
    if schedule and schedule['kind'] == 'fixed-interval':
        line(f"固定 {schedule['interval_seconds'] // 86400} 天  锚点 {schedule['anchor_utc']}  "
             f"展示时区 {schedule['timezone']}。每日唤醒不代表每日重置。")
    elif schedule:
        day = '最后一天' if schedule['day'] == 'last' else f"{schedule['day']} 日"
        line(f"每月{day} {schedule['time']} {schedule['timezone']}  短月策略 {schedule['short_month']}")
    line(f"下次唤醒 {value(report, 'next_wakeup_utc')}  下一业务边界 {value(report, 'next_business_boundary_utc')}")
    line(f"授权周期 {value(report, 'next_period_id')}  授权边界 {value(report, 'next_authorized_boundary_utc')}")
    line(f"最近完成周期 {value(report, 'last_completed_period')}  边界 {value(report, 'last_completed_boundary_utc')}  "
         f"未决周期 {value(report, 'unresolved_periods')}")
    line(f"执行证据 {value(report, 'execution_evidence')}  商家账期对齐 {report['current_cycle_alignment']}。"
         '本机记录不能证明自然触发或商家计量。')
    labels = {'deployment': '部署', 'configuration': '配置', 'panel': '面板', 'timer': '计时器',
              'authorization': '授权', 'history': '历史'}
    line('  '.join(f"{labels[key]} {item['status']}" for key, item in report['checks'].items()))
    for code in dict.fromkeys(item['code'] for item in report['checks'].values() if item['code']):
        error(code)
    if report['result'] != 'VERIFY_PASS':
        line({'RETRY_READ_LATER': '读取未完成或状态已变化，请稍后重新查看。',
              'REVIEW_AND_SKIP': '已漏期。先核查账本和商家边界，再决定是否显式跳期，不自动补跑。',
              'RESOLVE_UNCERTAIN': '先核查未决账本和实际请求结果，勿直接重试。',
              'RECONFIGURE': '核查面板和配置，必要时重新预检。'
              }.get(report['recovery_action'], '请核查部署审计及失败项，不要直接重新安装或恢复。'))
    elif report['timer_state'] == 'paused':
        line('核验通过，任务仍暂停。确认未来边界和恢复授权后可单独恢复调度。')


def show_history(report):
    rows = report['periods']
    pending = report['unresolved_periods']
    line(f"任务 {report['task_id']}  修订 {value(report, 'revision')}  维护 {report['maintenance']}  "
         f"授权判断 {report['eligibility']}（仅控制记录和时间）")
    line(f"vps-kit 账本共 {len(rows)} 期，最近完成周期 {value(report, 'last_completed_period')}，未决周期 {pending}。"
         '下列最多显示最近 5 期，完整记录见 JSON。')
    for row in reversed(rows[-5:]):
        state = '已完成' if row['completed_at'] else '未决' if row['period_id'] in pending else '已处置，未完成'
        counts = Counter(step['status'] for step in row['steps'])
        steps = '  '.join(f'{name} × {count}' for name, count in sorted(counts.items()))
        line(f"第 {row['period_id']} 期  修订 {row['revision']}  {row['boundary_utc']}  {state}  {steps}")
    if report.get('eligibility_reason'):
        error(report['eligibility_reason'])
    line('旧任务历史另见接管记录。历史结构有效不能证明调度已启用或商家账期已对齐。')


def show(report):
    result = report.get('result')
    if result is None:
        match = '匹配' if report['target_platform_match'] else '不匹配'
        line(f"平台 {report['platform']}  目标环境{match}  NTP 同步 {value(report, 'ntp_synchronized')}  "
             f"{report.get('local_status', '')}。本次未核验流量任务。")
    elif result.startswith('VERIFY_'):
        show_status(report)
    elif result == 'CONTROL_CONTRACT_VALID':
        show_history(report)
    elif result == 'PREFLIGHT_READY':
        line(f"计划已保存，未应用。操作 {report['workflow']}  调度 {report['activation']}")
        line(f"任务 {report['task_id']}  修订 {report['revision']}  计划周期 {report['next_period_id']}  "
             f"生效边界 {report['effective_boundary_utc']}")
        line(f"当前额度 {report['actual_quota_bytes']} bytes  建议上限 {report['calculated_quota_bytes']} bytes")
        line(f"独立记录计划 SHA256 {report['sha256']}。审阅计划后再进入应用步骤。")
    elif result == 'PREFLIGHT_NO_CHANGE':
        line('业务配置无变化，未生成计划。' + ('仍需单独确认恢复调度（resume）。'
                                     if report['next_action'] == 'resume' else '请查看流量状态总览。'))
    elif result in ('APPLIED_PAUSED', 'APPLIED_ENABLED', 'ALREADY_APPLIED', 'PAUSE_COMPLETE', 'RESUME_COMPLETE'):
        line(f"计时器 {report['timer']}。请用状态总览复核实际调度和下一授权边界。")
    else:
        if report.get('code') or report.get('underlying_code'):
            error(report.get('code') or report['underlying_code'])
        if report.get('effects') == 'REVIEW_PERSISTED_STATE':
            line('调度操作的最终状态未确认，请先核查计时器和维护记录，勿直接重试。')
        elif result in ('PLAN_SUPERSEDED', 'TRANSACTION_REVIEW_REQUIRED') or report.get('recovery_action'):
            line('请先核查已保存的计划、部署审计与维护记录，勿直接重试。')
        elif report.get('code') in ('CANCELLED', 'UNEXPECTED_INPUT_OR_ENVIRONMENT'):
            line('请先核查目标文件和预检状态，勿直接重试。')
    if report.get('credential_candidate_retained'):
        line('凭据候选已保留，请保护原文件，复用时选择已有凭据文件。')
    elif report.get('credential_candidate_save') == 'NOT_CONFIRMED':
        line('凭据候选保存未确认，请先检查目标文件，勿直接复用。')
