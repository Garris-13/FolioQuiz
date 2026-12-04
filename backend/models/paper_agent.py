"""Bounded planning, writing, review and targeted revision of a course-based paper."""
from backend.models.question_quality import GUIDANCE, QualityReview, review_issue
from collections import Counter
from copy import deepcopy
from typing import Literal

from pydantic import BaseModel, Field, field_validator
from backend.models import model_service as service
from backend.models.model_workflow import sources
from backend.coursework.engine import key

Kind = Literal['single', 'judge', 'cloze', 'short_answer']
Level = Literal['recall', 'understand', 'apply']
TYPES = {'single':'单选', 'judge':'判断', 'cloze':'填空', 'short_answer':'简答'}
LEVELS = {'recall':'记忆', 'understand':'理解', 'apply':'应用'}


class Plan(BaseModel):
    slot: int = Field(strict=True)
    source_id: str
    kind: Kind
    level: Level
    reason: str = Field(min_length=1, max_length=800)

    @field_validator('level', mode='before')
    @classmethod
    def normalize_level(cls, value):
        return next((code for code, label in LEVELS.items() if value == label), value)


class Draft(BaseModel):
    slot: int = Field(strict=True)
    stem: str = Field(min_length=1, max_length=4000)
    options: list[str] = Field(default_factory=list, max_length=4)
    answer: str = Field(min_length=1, max_length=4000)
    explanation: str = Field(min_length=1, max_length=4000)


class Review(QualityReview):
    slot: int = Field(strict=True)
    action: Literal['keep','revise','change_type','manual']
    reason: str = Field(min_length=1, max_length=800)
    new_kind: Kind | None = None


def ask(provider, task, data, prompt, schema, slots, calls):
    result, token = service.call(provider,task,data,prompt)
    calls.append(token)
    try:
        rows = result['items']
        if not isinstance(rows,list) or len(rows)!=len(slots):
            raise ValueError()
        items = [schema.model_validate(r).model_dump() for r in rows]
        if {r['slot'] for r in items} != set(slots):
            raise ValueError()
    except (KeyError, TypeError, ValueError):
        raise service.ModelError(f'{task}的题位或字段无效，请缩小题量后重试。') from None
    return {r['slot']:r for r in items}


RULES = ('严格按题位、指定证据、题型和目标层次。single给四个不带编号的选项，答案为单个A/B/C/D；'
         'judge答案为正确或错误，错误时解析给出修正；cloze用___标出空位。其余题型options为空。'
         'guided在题干给作答线索，standard不加提示。用中文，应用题自拟条件且解法必须来自证据。')
RULES += '理解题必须要求比较、辨析或解释；避免仅复述。解析优先逐字引用支持结论的原文，仅可补充由原文和题设直接推出的步骤。'
WRITE = '返回 {"items":[{"slot":1,"stem":"题干","options":[],"answer":"答案","explanation":"解析"}]}。' + RULES


def build_question(draft, plan, evidence, token, hint):
    kind = plan['kind']
    opts = [v.strip() for v in draft['options']]
    answer = draft['answer'].strip()
    valid = bool(answer and draft['stem'].strip() and draft['explanation'].strip())
    if kind=='single':
        valid &= len(opts)==4 and all(0<len(v)<=4000 for v in opts) and len({key(v) for v in opts})==4 and answer in ('A','B','C','D')
    else:
        valid &= not opts
    if kind=='judge':
        valid &= answer in ('正确','错误')
    if kind=='cloze':
        valid &= '___' in draft['stem']
    if not valid:
        raise service.ModelError(f"第{plan['slot']}题不符合{TYPES[kind]}题结构。")
    return dict(stem=draft['stem'],answer=answer,explanation=draft['explanation'],options=opts,
                question_type=kind,level=plan['level'],difficulty=hint,source_page=evidence['page'],
                source_text=evidence['text'],point=evidence['point'],concept=evidence['name'],
                order=int(evidence['id'].rsplit(':',1)[1]),model_call_id=token,
                review=dict(actually_tests_point=None,answer_correct=None,note=''))


def compose(provider, points, count, level, quotas, hint):
    if any(p.get('status')!='confirmed' for p in points):
        raise service.ModelError('请在课件库确认知识卡，再选择已确认的考点组卷。')
    if quotas and sum(quotas.values())!=count:
        raise service.ModelError('各题型配额之和须等于题量。')
    evidence = sources(points)
    if {e['point'] for e in evidence} != {p['id'] for p in points}:
        raise service.ModelError('部分已选知识卡没有启用的依据，请检查后再组卷。')
    lookup = {e['id']:e for e in evidence}
    cards = [{k:p.get(k,'') for k in ('id','name','core','conditions','chapter')} for p in points]
    slots = list(range(1,count+1))
    calls = []
    common = dict(evidence=evidence,hint=hint)
    plans = ask(provider,'智能组卷规划',dict(**common,cards=cards,count=count,level=level,quotas=quotas,
                types=TYPES,levels=LEVELS),
                '返回items数组，每题含slot（1起）、source_id、kind、level、reason。按证据选择合适题型并尽量覆盖不同考点。'
                'kind和level使用英文编码。遵守指定配额；配额为空时自主混合。level=auto时按证据尽量兼顾记忆、理解、应用，'
                '关系式可用于自拟条件下的简单应用题；否则按指定层次规划，证据不足在理由中指出。',Plan,slots,calls)
    if any(p['source_id'] not in lookup or level!='auto' and p['level']!=level for p in plans.values()):
        raise service.ModelError('计划的来源或目标层次不符合配置。')
    if quotas and Counter(p['kind'] for p in plans.values())!=Counter(quotas):
        raise service.ModelError('模型计划的题型数量与指定配额不一致。')
    active={e['point'] for e in evidence}
    if len({lookup[p['source_id']]['point'] for p in plans.values()})<min(count,len(active)):
        raise service.ModelError('组卷计划遗漏了本可覆盖的考点。')
    drafts = ask(provider,'按计划出卷',dict(**common,plan=list(plans.values())),WRITE,Draft,slots,calls)
    questions = {i:build_question(drafts[i],plans[i],lookup[plans[i]['source_id']],calls[-1],hint) for i in slots}
    original = deepcopy(questions)
    decisions = ask(provider,'逐题审题',dict(**common,plan=list(plans.values()),questions=list(drafts.values())),
                    '依据原文逐题核查真实考查目标、答案、选项唯一性或填空歧义、目标层次、重复题。'
                    '返回items数组，每项slot,action(keep/revise/change_type/manual),reason,new_kind(仅换题型填写)。'
                    '证据不能支撑指定层次则交人工，说明可降低到何层次。'+GUIDANCE,Review,slots,calls)
    pending = {}
    seen = set()
    for i in slots:
        decision = decisions[i]
        issue = review_issue(questions[i],decision)
        if decision['action']=='keep' and issue:
            decision.update(action='revise',reason=issue)
        stem = key(questions[i]['stem'])
        if stem in seen and decision['action']=='keep':
            decision.update(action='revise',reason='程序检测到重复题干。')
        seen.add(stem)
        if decision['action']=='change_type' and (quotas or not decision['new_kind']):
            decision.update(action='revise',reason=decision['reason']+' 在原题型内修订。')
        if decision['action'] in ('revise','change_type'):
            pending[i]=dict(plans[i])
            if decision['action']=='change_type':
                pending[i]['kind']=decision['new_kind']
    if pending:
        try:
            revised=ask(provider,'定向修订一次',dict(**common,plan=list(pending.values()),
                        drafts=[drafts[i] for i in pending],feedback=[decisions[i] for i in pending]),WRITE,Draft,pending,calls)
        except service.ModelError as exc:
            for i in pending:
                decisions[i].update(action='manual',reason=f'修订未完整通过校验：{exc}')
        else:
            for i,p in pending.items():
                try:
                    candidate=build_question(revised[i],p,lookup[p['source_id']],calls[-1],hint)
                except service.ModelError as exc:
                    decisions[i].update(action='manual',reason=str(exc))
                    continue
                if any(key(q['stem'])==key(candidate['stem']) for j,q in questions.items() if j!=i):
                    decisions[i].update(action='manual',reason='修订后题干仍重复，请人工核对。')
                else:
                    questions[i]=candidate
                    issue=review_issue(candidate,{})
                    if issue:
                        decisions[i].update(action='manual',reason='已修订，需复核新稿：'+issue)
    trace = [dict(plan=plans[i],decision=decisions[i],before=original[i],after=deepcopy(questions[i])) for i in slots]
    return list(questions.values()),dict(slots=trace,calls=calls,level=level,quotas=quotas),calls[-1]
