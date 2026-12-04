"""Explicit DeepSeek live check for the coverage tool agent. Not part of automated tests; incurs API cost."""
import getpass
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from backend.api.web_server import BASE, app
from backend.models import model_service as service
from backend.storage import accounts

OUT_NAME = sys.argv[1] if len(sys.argv) > 1 else '2026-11-30_覆盖智能体验证'
MAX_STEPS_EXPECTED = 8


def redact(record):
    """Drop request message bodies that may contain long course text; keep decision traces."""
    keep = {k: record.get(k) for k in (
        'id', 'date', 'task', 'provider', 'model', 'prompt_version', 'endpoint', 'max_tokens',
        'retry_count', 'status', 'usage', 'error', 'http_status', 'agent_step', 'executed',
        'validation_error', 'parameters')}
    executed = keep.get('executed')
    if isinstance(executed, list):
        keep['executed'] = [
            {k: a.get(k) for k in ('name', 'ok', 'error', 'result') if k in a}
            if isinstance(a, dict) else a for a in executed]
    return {k: v for k, v in keep.items() if v is not None}


def judge(agent, covered, targets):
    steps = agent.get('steps') or []
    actions = [a for s in steps for a in s.get('actions') or []]
    used = sorted({a['name'] for a in actions if a.get('ok')})
    failed_finish = [a for a in actions if a.get('name') == 'finish' and not a.get('ok')]
    wrote_before_inspect = False
    seen_inspect = False
    for step in steps:
        for a in step.get('actions') or []:
            if a.get('name') == 'inspect_evidence' and a.get('ok'):
                seen_inspect = True
            if a.get('name') == 'write_questions' and a.get('ok') and not seen_inspect:
                wrote_before_inspect = True
    return dict(
        finished=agent.get('status') == 'finished',
        steps=len(steps),
        calls=len(agent.get('calls') or []),
        tools_used=used,
        coverage=f"{len(covered)}/{len(targets)}",
        used_inspect='inspect_evidence' in used,
        used_write='write_questions' in used,
        used_check='check_coverage' in used,
        used_review='review_questions' in used,
        recovered_after_reject=bool(failed_finish) and agent.get('status') == 'finished',
        wrote_before_inspect=wrote_before_inspect,
        unresolved=agent.get('unresolved') or [],
        summary=agent.get('summary'),
        reasonable=(
            agent.get('status') in ('finished', 'budget_exhausted')
            and 'inspect_evidence' in used
            and 'write_questions' in used
            and not wrote_before_inspect
            and len(covered) >= min(2, len(targets))
        ),
    )


def main():
    out = BASE.parent / '进度与汇报' / OUT_NAME
    out.mkdir(parents=True, exist_ok=True)
    source = service.root()
    target = BASE.parent.parent / 'tmp' / 'graduation_nov' / 'coverage_agent_live_data'
    shutil.rmtree(target, ignore_errors=True)
    (target / '.secrets').mkdir(parents=True)
    if not (source / 'accounts.sqlite3').exists() or not (source / '.secrets' / 'credentials.sqlite3').exists():
        raise SystemExit('缺少本机账号或密钥库，无法联调。')
    shutil.copyfile(source / 'accounts.sqlite3', target / 'accounts.sqlite3')
    shutil.copyfile(source / '.secrets' / 'credentials.sqlite3', target / '.secrets' / 'credentials.sqlite3')
    user = os.environ.get('COURSEWORK_LIVE_USER') or input('用户名（须已配置 DeepSeek）：')
    password = os.environ.get('COURSEWORK_LIVE_PASSWORD') or getpass.getpass('密码：')
    os.environ['COURSEWORK_DATA_DIR'] = str(target)
    client = TestClient(app)
    login = client.post('/api/auth/login', json=dict(username=user, password=password))
    if login.status_code != 200:
        raise SystemExit(login.json().get('detail', login.text))
    me = client.get('/api/auth/me').json()['user']
    settings = client.get('/api/models/settings').json()['providers']
    deepseek = next((p for p in settings if p['id'] == 'deepseek'), None)
    if not deepseek or not deepseek.get('configured') or not deepseek.get('enabled'):
        raise SystemExit('当前账号未配置或未启用 DeepSeek。')

    course = client.post(
        '/api/library/import?filename=自编电路_覆盖智能体联调.pptx',
        content=(BASE / '样例' / '电路基础.pptx').read_bytes(),
    ).json()
    points = course['points'][:2]
    for p in points:
        edit = dict(session=course['session'], operation='update', ids=[p['id']], name=p['name'],
                    chapter=p['chapter'], core=p['core'] or p['name'], conditions='',
                    orders=[e['order'] for e in p['evidence']], status='confirmed')
        client.post('/api/knowledge', json=edit).raise_for_status()
    client.post('/api/library/save', json=dict(session=course['session'])).raise_for_status()

    request = dict(
        session=course['session'], ids=[p['id'] for p in points], count=2,
        question_type='auto', difficulty='standard', provider='deepseek',
        model=deepseek.get('model') or 'deepseek-flash', effort='off',
        level='recall', quotas={},
    )
    print('calling /api/models/tool-agent …', flush=True)
    started = datetime.now(timezone.utc)
    response = client.post('/api/models/tool-agent', json=request, timeout=900)
    elapsed = (datetime.now(timezone.utc) - started).total_seconds()
    body = response.json()
    report = dict(
        date=datetime.now(timezone.utc).astimezone().date().isoformat(),
        fixture='自编《电路基础》前2个知识点、题量2、level=recall、配额空；隔离账号副本；产生真实 DeepSeek 费用',
        not_claimed=['正式A/B/C实验', '人工题目质量评价', '本校真实课件验收'],
        account=dict(username=me['username'], user_id=me['id']),
        model=dict(provider='deepseek', model=request['model'], effort='off'),
        http_status=response.status_code,
        elapsed_seconds=round(elapsed, 1),
    )
    if response.status_code != 200:
        report['error'] = body.get('detail', body)
        (out / '真实DeepSeek联调.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        raise SystemExit(f'失败 HTTP {response.status_code}: {report["error"]}')

    agent = body['agent']
    covered = body['coverage']['covered']
    assessment = judge(agent, covered, request['ids'])
    report.update(
        assessment=assessment,
        coverage=body['coverage'],
        agent=dict(
            mode=agent.get('mode'), status=agent.get('status'), summary=agent.get('summary'),
            max_steps=agent.get('max_steps'), calls=agent.get('calls'),
            unresolved=agent.get('unresolved'),
            steps=[{
                'step': s['step'], 'call_id': s['call_id'], 'reason': s.get('reason'),
                'error': s.get('error'),
                'actions': s.get('actions'),
            } for s in agent.get('steps') or []],
            slots=[{
                'plan': slot.get('plan'), 'decision': slot.get('decision'),
                'revised': slot.get('revised'),
                'before_stem': (slot.get('before') or {}).get('stem'),
                'after_stem': (slot.get('after') or {}).get('stem'),
            } for slot in agent.get('slots') or []],
        ),
        questions=[{
            'point': q.get('point'), 'concept': q.get('concept'), 'question_type': q.get('question_type'),
            'level': q.get('level'), 'stem': q.get('stem'), 'answer': q.get('answer'),
            'source_page': q.get('source_page'),
        } for q in body['coverage']['questions']],
    )
    for token in agent.get('calls') or []:
        (out / f'步骤调用_{token[:8]}.json').write_text(
            json.dumps(redact(service.audit(token, me['id'])), ensure_ascii=False, indent=2), encoding='utf-8')
    (out / '真实DeepSeek联调.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(assessment, ensure_ascii=False, indent=2))
    print('saved', out / '真实DeepSeek联调.json')
    if not assessment['reasonable']:
        raise SystemExit('联调完成，但启发式判定未达到“合理选工具”基线，请人工阅读报告。')


if __name__ == '__main__':
    main()
