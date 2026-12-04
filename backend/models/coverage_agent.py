"""Coverage-driven paper agent: the model chooses tool actions each step; the controller executes and guards them."""
from backend.models.question_quality import GUIDANCE, QualityReview, review_issue
from collections import Counter
from copy import deepcopy
from typing import Literal

from pydantic import BaseModel, Field, ValidationError, field_validator
from backend.models import model_service as service
from backend.models.model_workflow import sources
from backend.models.paper_agent import Kind, Level, TYPES, LEVELS, RULES, build_question
from backend.coursework.engine import key

MAX_STEPS = 8
MAX_ACTIONS = 3
MAX_INSPECT = 6
STALL_LIMIT = 3
PREVIEW = 60
NAMES = dict(inspect_evidence='查看原文', write_questions='写入题目', check_coverage='检查覆盖',
             review_questions='审题', finish='结束组卷')
PROTOCOL = ('你是覆盖驱动的组卷智能体。每一步读取data中的goal、state、observation（上一步工具结果）和history，自主决定下一步调用哪些工具。'
            '返回 {"reason":"本步决策理由","actions":[{"name":"工具名","args":{}}]}，每步1至3个动作，按顺序执行，某个动作失败不影响其后动作。'
            '工具：inspect_evidence {"point_ids":["K1"]} 查看知识点的完整原文，每次最多6个；只能依据已查看的原文出题。'
            'write_questions {"items":[{"slot":1,"source_id":"K1:1","kind":"single","level":"recall","reason":"选择该证据与题型的理由",'
            '"stem":"题干","options":[],"answer":"答案","explanation":"解析"}]} 写入或覆盖题位，slot从1到goal.count；'
            'check_coverage {} 统计已覆盖与遗漏考点、重复覆盖、空题位、题型配额与待审题位；'
            'review_questions {"items":[{"slot":1,"verdict":"keep","reason":"理由"}]} 依据原文审查真实考查目标、答案、选项唯一性、填空歧义和目标层次，'
            'verdict为keep保留、revise需重写（随后用write_questions覆盖该题位）、manual证据不足交人工；'
            'finish {"summary":"本次组卷总结"} 结束。程序核验：题位已满，最近一次修改后检查过覆盖，没有可通过替换重复题补上的遗漏，全部题目已审且无待重写。'
            '目标：在题量内覆盖尽可能多的不同考点。kind与level用英文编码；goal.level不是auto时所有题使用该层次；goal.quotas非空时各题型不得超过配额。'
            '步数有限（见state.step与max_steps），尽量在一步中组合相关动作。' + RULES + GUIDANCE)


class AgentError(ValueError):pass


class WriteItem(BaseModel):
    slot: int = Field(strict=True)
    source_id: str = Field(max_length=80)
    kind: Kind
    level: Level
    reason: str = Field(min_length=1, max_length=800)
    stem: str = Field(min_length=1, max_length=4000)
    options: list[str] = Field(default_factory=list, max_length=4)
    answer: str = Field(min_length=1, max_length=4000)
    explanation: str = Field(min_length=1, max_length=4000)

    @field_validator('level', mode='before')
    @classmethod
    def normalize_level(cls, value):
        return next((code for code, label in LEVELS.items() if value == label), value)


class Verdict(QualityReview):
    slot: int = Field(strict=True)
    verdict: Literal['keep','revise','manual']
    reason: str = Field(min_length=1, max_length=800)


def items(args, limit):
    rows = args.get('items') if isinstance(args, dict) else None
    if not isinstance(rows, list) or not 1 <= len(rows) <= limit:
        raise AgentError(f'items须为1至{limit}项的数组。')
    return rows


def invalid(exc):
    return '；'.join(f"{'.'.join(map(str,e['loc']))}：{e['msg']}" for e in exc.errors())[:300]


class Workspace:
    def __init__(self, points, count, level, quotas, hint):
        self.points, self.count, self.level, self.hint = points, count, level, hint
        self.quotas = {k:v for k,v in quotas.items() if v}
        self.evidence = sources(points)
        self.lookup = {e['id']:e for e in self.evidence}
        self.active = [p['id'] for p in points if any(e['point']==p['id'] for e in self.evidence)]
        self.names = {p['id']:p['name'] for p in points}
        self.inspected, self.slots, self.reviews, self.revised = set(), {}, {}, set()
        self.changes, self.checked, self.summary = 0, -1, None

    def stale(self, slot):
        review = self.reviews.get(slot)
        return review is None or review['version'] != self.slots[slot]['version']

    def pending(self, slot):
        return not self.stale(slot) and self.reviews[slot]['verdict'] == 'revise'

    def coverage(self):
        hit = Counter(s['question']['point'] for s in self.slots.values())
        missing = [p for p in self.active if not hit[p]]
        duplicated = {p:sorted(i for i,s in self.slots.items() if s['question']['point']==p) for p,n in hit.items() if n>1}
        return dict(covered=[p['id'] for p in self.points if hit[p['id']]], missing=missing, duplicated=duplicated,
                    empty=[i for i in range(1,self.count+1) if i not in self.slots],
                    kinds=dict(Counter(s['question']['question_type'] for s in self.slots.values())),
                    unreviewed=sorted(i for i in self.slots if self.stale(i)),
                    to_revise=sorted(i for i in self.slots if self.pending(i)))

    def state(self, step):
        slots = []
        for i in range(1, self.count+1):
            if i not in self.slots:
                slots.append(dict(slot=i, empty=True))
                continue
            q, plan = self.slots[i]['question'], self.slots[i]['plan']
            review = None if self.stale(i) else {k:self.reviews[i][k] for k in ('verdict','reason')}
            slots.append(dict(slot=i, point=q['point'], source_id=plan['source_id'], kind=q['question_type'], level=q['level'],
                              stem=q['stem'], options=q['options'], answer=q['answer'], explanation=q['explanation'], review=review))
        cards = [dict(id=p['id'], name=p['name'], chapter=p.get('chapter',''), core=p.get('core',''), conditions=p.get('conditions',''),
                      evidence=[dict(id=e['id'], page=e['page'], preview=e['text'][:PREVIEW]) for e in self.evidence if e['point']==p['id']])
                 for p in self.points]
        return dict(step=step, max_steps=MAX_STEPS, cards=cards, slots=slots,
                    inspected=[dict(id=e['id'], page=e['page'], text=e['text']) for e in self.evidence if e['point'] in self.inspected],
                    coverage_checked_after_last_change=self.checked==self.changes)

    def inspect_evidence(self, args, token):
        ids = args.get('point_ids') if isinstance(args, dict) else None
        if not isinstance(ids, list) or not 1 <= len(ids) <= MAX_INSPECT or any(i not in self.names for i in ids):
            raise AgentError(f'point_ids须为1至{MAX_INSPECT}个所选知识点ID。')
        ids = list(dict.fromkeys(ids))
        self.inspected.update(ids)
        found = [e['id'] for e in self.evidence if e['point'] in ids]
        return dict(added=found, note='完整原文已加入state.inspected'), f"查看{'、'.join(self.names[i] for i in ids)}的{len(found)}条原文"

    def write_questions(self, args, token):
        written, errors = [], []
        for row in items(args, self.count):
            slot = row.get('slot') if isinstance(row, dict) else None
            try:
                try:
                    item = WriteItem.model_validate(row).model_dump()
                except ValidationError as exc:
                    raise AgentError('字段无效：'+invalid(exc)) from None
                slot = item['slot']
                if not 1 <= slot <= self.count:
                    raise AgentError('题位超出题量。')
                evidence = self.lookup.get(item['source_id'])
                if evidence is None:
                    raise AgentError('证据编号不存在或已停用。')
                if evidence['point'] not in self.inspected:
                    raise AgentError('尚未查看该知识点的完整原文，请先inspect_evidence。')
                if self.level != 'auto' and item['level'] != self.level:
                    raise AgentError(f'目标层次须为{self.level}。')
                if self.quotas:
                    kinds = Counter(s['question']['question_type'] for i,s in self.slots.items() if i!=slot)
                    if kinds[item['kind']] + 1 > self.quotas.get(item['kind'], 0):
                        raise AgentError(f"{TYPES[item['kind']]}题超过配额。")
                plan = {k:item[k] for k in ('slot','source_id','kind','level','reason')}
                try:
                    q = build_question(item, plan, evidence, token, self.hint)
                except service.ModelError as exc:
                    raise AgentError(str(exc)) from None
                if any(key(s['question']['stem'])==key(q['stem']) for i,s in self.slots.items() if i!=slot):
                    raise AgentError('题干与其他题位重复。')
            except AgentError as exc:
                errors.append(f'第{slot}题：{exc}')
                continue
            old = self.slots.get(slot)
            if old:
                self.revised.add(slot)
            self.slots[slot] = dict(question=q, plan=plan, version=(old['version']+1 if old else 1), first=old['first'] if old else deepcopy(q))
            self.changes += 1
            written.append(slot)
        if not written:
            raise AgentError('；'.join(errors))
        note = '写入第' + '、'.join(map(str, written)) + '题' + ('；未通过：' + '；'.join(errors) if errors else '')
        return dict(written=written, errors=errors), note

    def check_coverage(self, args, token):
        self.checked = self.changes
        result = self.coverage()
        missing = '、'.join(self.names[p] for p in result['missing'])
        return result, f"覆盖{len(result['covered'])}/{len(self.points)}" + (f"，遗漏：{missing}" if missing else '') + (f"，重复：{len(result['duplicated'])}个考点" if result['duplicated'] else '')

    def review_questions(self, args, token):
        recorded, errors = [], []
        for row in items(args, self.count):
            try:
                item = Verdict.model_validate(row).model_dump()
            except ValidationError as exc:
                errors.append('审题字段无效：'+invalid(exc))
                continue
            if item['slot'] not in self.slots:
                errors.append(f"第{item['slot']}题位为空，不能审题。")
                continue
            slot=self.slots[item['slot']]
            issue=review_issue(slot['question'],item)
            if item['verdict']=='keep' and issue:
                item.update(verdict='manual' if item['slot'] in self.revised else 'revise',reason=issue)
            self.reviews[item['slot']] = dict(**item,version=slot['version'])
            recorded.append(item)
        if not recorded:
            raise AgentError('；'.join(errors))
        labels = dict(keep='保留', revise='需重写', manual='交人工')
        return dict(recorded=[r['slot'] for r in recorded], decisions=recorded, errors=errors), '；'.join(f"第{r['slot']}题{labels[r['verdict']]}" for r in recorded)

    def finish(self, args, token):
        summary = args.get('summary') if isinstance(args, dict) else None
        if not isinstance(summary, str) or not summary.strip() or len(summary) > 800:
            raise AgentError('summary须为1至800字的总结。')
        c, problems = self.coverage(), []
        if c['empty']:
            problems.append('仍有空题位：' + '、'.join(map(str, c['empty'])))
        if self.checked != self.changes:
            problems.append('最近一次写入后尚未检查覆盖。')
        if c['missing'] and c['duplicated']:
            problems.append('仍有遗漏考点，且存在可替换的重复覆盖题。')
        if c['unreviewed']:
            problems.append('尚未审题：第' + '、'.join(map(str, c['unreviewed'])) + '题。')
        if c['to_revise']:
            problems.append('审题要求重写但尚未重写：第' + '、'.join(map(str, c['to_revise'])) + '题。')
        if problems:
            raise AgentError(' '.join(problems))
        self.summary = summary.strip()
        return dict(accepted=True), '程序核验通过，组卷结束'

    def decision(self, slot):
        if self.stale(slot) or self.pending(slot):
            return dict(action='manual', reason='智能体未在步数内完成该题审题或重写，请人工核对。')
        review = self.reviews[slot]
        return dict(action=review['verdict'], reason=review['reason'],student_step=review['student_step'],supports=review['supports'])


def brief(steps):
    return [dict(step=s['step'], reason=s['reason'][:200], actions=[dict(name=a['name'], ok=a['ok'], note=a['note'][:200]) for a in s['actions']],
                 error=s.get('error')) for s in steps]


def run(provider, points, count, level, quotas, hint):
    if any(p.get('status')!='confirmed' for p in points):
        raise service.ModelError('请在课件库确认知识卡，再选择已确认的考点组卷。')
    if quotas and sum(quotas.values())!=count:
        raise service.ModelError('各题型配额之和须等于题量。')
    ws = Workspace(points, count, level, quotas, hint)
    if set(ws.active) != {p['id'] for p in points}:
        raise service.ModelError('部分已选知识卡没有启用的依据，请检查后再组卷。')
    goal = dict(count=count, level=level, quotas=ws.quotas, hint=hint, types=TYPES, levels=LEVELS,
                targets=[dict(id=p['id'], name=p['name']) for p in points])
    steps, calls, observation, stalls, status = [], [], None, 0, 'budget_exhausted'
    for n in range(1, MAX_STEPS+1):
        output, token = service.call(provider, f'覆盖组卷智能体·第{n}步',
                                     dict(goal=goal, state=ws.state(n), observation=observation, history=brief(steps)), PROTOCOL)
        calls.append(token)
        reason, actions = output.get('reason'), output.get('actions')
        record = dict(step=n, call_id=token, reason=reason.strip()[:800] if isinstance(reason, str) else '', actions=[])
        observation = []
        if not isinstance(actions, list) or not 1 <= len(actions) <= MAX_ACTIONS:
            record['error'] = f'动作格式无效：actions须为1至{MAX_ACTIONS}项的数组。'
            observation = dict(error=record['error'])
        else:
            for action in actions:
                name = action.get('name') if isinstance(action, dict) else None
                if name not in NAMES:
                    entry, note = dict(name=str(name)[:40], ok=False, error='未知工具。'), '未知工具'
                else:
                    try:
                        result, note = getattr(ws, name)(action.get('args') or {}, token)
                        entry = dict(name=name, ok=True, result=result)
                    except AgentError as exc:
                        entry, note = dict(name=name, ok=False, error=str(exc)), str(exc)
                observation.append(entry)
                record['actions'].append(dict(name=entry['name'], label=NAMES.get(entry['name'], entry['name']), ok=entry['ok'], note=note))
                if ws.summary is not None:
                    break
        service.annotate(token, agent_step=n, executed=observation)
        steps.append(record)
        if ws.summary is not None:
            status = 'finished'
            break
        stalls = 0 if any(a['ok'] for a in record['actions']) else stalls + 1
        if stalls >= STALL_LIMIT:
            status = 'stalled'
            break
    if not ws.slots:
        raise service.ModelError('智能体未产出可用题目（' + (f'连续{STALL_LIMIT}步动作无效' if status=='stalled' else '步数预算用尽') + '），调用记录已保留。')
    final = ws.coverage()
    order = sorted(ws.slots)
    questions = [ws.slots[i]['question'] for i in order]
    trace = [dict(plan=ws.slots[i]['plan'], decision=ws.decision(i), before=ws.slots[i]['first'],
                  after=deepcopy(ws.slots[i]['question']), revised=i in ws.revised) for i in order]
    short = not final['duplicated'] and not final['empty']
    unresolved = [dict(point=p, reason='题量少于所选考点数，未分配题位。' if short else '智能体结束时仍未覆盖该考点，请人工补题或检查原文。')
                  for p in final['missing']]
    meta = dict(mode='tool_agent', status=status, summary=ws.summary, steps=steps, slots=trace, calls=calls, level=level,
                quotas=quotas, max_steps=MAX_STEPS, unresolved=unresolved)
    return questions, meta, calls[-1]
