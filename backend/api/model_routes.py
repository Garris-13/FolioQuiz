from copy import deepcopy
import uuid
from typing import Annotated, Literal
from fastapi import HTTPException,Request
from pydantic import BaseModel,Field,StrictInt
from starlette.concurrency import run_in_threadpool
from backend.models import model_service as service
from backend.models import model_workflow as flow
from backend.models import paper_agent, coverage_agent


class SettingsEdit(BaseModel):
    provider:str=Field(max_length=30)
    model:str=Field(max_length=120)
    api_key:str=Field(default='',max_length=512)
    remove:bool=False
    max_tokens:StrictInt=Field(default=2048,ge=256,le=4096)
    daily_limit:StrictInt=Field(default=30,ge=1,le=100)


class ModelRequest(BaseModel):
    model:str | None=Field(default=None,max_length=120)
    effort:Literal['off','on','default','low','medium','high','max']='off'
    session:str=Field(max_length=64)
    provider:str=Field(max_length=30)
    ids:list[str]=Field(min_length=1,max_length=20)
    count:StrictInt=Field(default=3,ge=1,le=10)
    question_type:Literal['auto','short_answer','cloze']='auto'
    difficulty:Literal['standard','guided']='standard'


class PaperRequest(ModelRequest):
    level: Literal['auto','recall','understand','apply']='auto'
    quotas: dict[paper_agent.Kind, Annotated[int, Field(strict=True,ge=0,le=10)]]=Field(default_factory=dict)


class AcceptRequest(BaseModel):
    session:str=Field(max_length=64)
    call_id:str=Field(max_length=64)


class FixRequest(ModelRequest):
    call_id:str=Field(max_length=64)


def canonical(result,config,data,owner):
    meta=result.get('model')
    if not isinstance(meta,dict):raise ValueError('缺少模型调用记录。')
    record=service.audit(meta.get('call_id',''),owner)
    expected=record.get('canonical')
    if not expected or record.get('config')!=config or record.get('course_hash')!=service.digest(data):raise ValueError('模型结果与当前课件或配置不匹配，请恢复原记录或重新生成。')
    return deepcopy(expected)


def install(api):
    app=api.app
    @app.exception_handler(service.ModelError)
    async def model_error(request,exc):return api.JSONResponse({'detail':str(exc)},status_code=422)

    @app.get('/api/models/settings')
    def settings(request:Request):return dict(providers=service.public_settings(api.principal(request)))

    @app.get('/api/models/catalog/{provider}')
    def catalog(request:Request,provider:str):return service.catalog(api.principal(request),provider)

    @app.post('/api/models/settings/{provider}/enabled')
    def toggle(request:Request,provider:str,enabled:bool):
        principal=api.principal(request)
        service.set_enabled(principal,provider,enabled)
        return dict(providers=service.public_settings(principal))

    @app.post('/api/models/settings')
    async def save_settings(request:Request):
        try:s=SettingsEdit.model_validate_json(await api.limited_body(request,8192))
        except ValueError:raise HTTPException(422,'设置格式无效，请检查模型ID和调用限制。') from None
        principal=api.principal(request)
        await run_in_threadpool(service.configure,principal,**s.model_dump())
        return dict(providers=service.public_settings(principal))

    def context(s,owner):
        selection=api.Selection.model_validate(s.model_dump(exclude={'provider','call_id'}))
        with api.lock:
            item=deepcopy(api.get_session(s.session,owner));base=api.compare(selection,owner)
        return item,base,selection.model_dump(exclude={'session'})

    @app.post('/api/models/generate')
    async def generate(request:Request,s:ModelRequest):
        return await create_paper(request,s)

    @app.post('/api/models/agent')
    async def agent(request:Request,s:PaperRequest):
        return await create_paper(request,s,paper_agent.compose)

    @app.post('/api/models/tool-agent')
    async def tool_agent(request:Request,s:PaperRequest):
        return await create_paper(request,s,coverage_agent.run)

    async def create_paper(request,s,compose=None):
        principal=api.principal(request);owner=principal.user_id
        item,base,config=context(s,owner)
        args=(principal,s.provider,s.model,s.effort)
        if compose:
            qs,base['agent'],token=await run_in_threadpool(service.with_selection,*args,compose,
                base['knowledge'],s.count,s.level,s.quotas,s.difficulty)
        else:
            qs,token=await run_in_threadpool(service.with_selection,*args,flow.questions,base['knowledge'],s.count,s.question_type,s.difficulty)
        base['coverage']=flow.batch(base['knowledge'],qs,s.count)
        base['model']=dict(provider=s.provider,call_id=token,model=service.audit(token,owner)['model'],effort=s.effort)
        service.annotate(token,canonical=base,config=config,course_hash=service.digest(item['data']))
        with api.lock:
            if api.get_session(s.session,owner)['data']!=item['data']:raise HTTPException(409,'调用期间课件已修改，结果保存在调用记录中，请重新生成。')
        return base

    @app.post('/api/models/repair')
    async def fix(request:Request,s:FixRequest):
        principal=api.principal(request);owner=principal.user_id
        item,base,config=context(s,owner)
        try:base=canonical({'model':{'call_id':s.call_id}},config,item['data'],owner)
        except ValueError as e:raise HTTPException(409,str(e)) from None
        if base['model']['provider']!=s.provider:raise HTTPException(422,'请使用原生成服务商补题。')
        if 'agent' in base:raise HTTPException(422,'智能组卷已完成审题，请在题目卡中人工核对。')
        repaired,calls=await run_in_threadpool(service.with_selection,principal,s.provider,base['model']['model'],base['model'].get('effort','off'),flow.fix,base['knowledge'],base['coverage'],s.question_type,s.difficulty)
        with api.lock:
            if api.get_session(s.session,owner)['data']!=item['data']:raise HTTPException(409,'补题期间课件已修改，请重新生成。')
        base['repair']=repaired;base['repaired']=deepcopy(repaired['after'])
        if calls:
            base['model']['parent_call_id']=base['model']['call_id'];base['model']['call_id']=calls[-1]
            service.annotate(calls[-1],canonical=base,config=config,course_hash=service.digest(item['data']))
        else:
            # No paid call; keep separate immutable derived record for export validation.
            token=uuid.uuid4().hex
            service.record_derived(owner,dict(id=token,status='derived',config=config,course_hash=service.digest(item['data'])))
            base['model']['parent_call_id']=base['model']['call_id'];base['model']['call_id']=token
            service.annotate(token,canonical=base)
        return base

    @app.post('/api/models/cards')
    async def cards(request:Request,s:ModelRequest):
        principal=api.principal(request);owner=principal.user_id
        item,base,config=context(s,owner)
        if not item['data'].get('library'):raise HTTPException(422,'请先将课件入库。')
        proposed,token=await run_in_threadpool(service.as_principal,principal,flow.cards,s.provider,base['knowledge'])
        service.annotate(token,course_hash=service.digest(item['data']),selected_ids=s.ids,
                         proposal_session=s.session)
        return dict(cards=proposed,call_id=token,note='模型建议尚未写入课件。采纳后：建议引用到的选中卡会被替换为新卡；选中但未被建议引用的原卡保留；未勾选的卡不动。原始内容块始终保留，新卡仍待核对。')

    @app.post('/api/models/cards/accept')
    def accept(request:Request,s:AcceptRequest):
        owner=api.owner(request)
        record=service.audit(s.call_id,owner)
        if record.get('proposal_session') != s.session:
            raise HTTPException(409,'请在生成建议的编辑会话中采纳，或重新生成建议。')
        if record.get('task')!='整理知识卡' or record.get('status')!='validated':raise HTTPException(422,'没有可采纳的有效建议')
        with api.lock:
            item=api.get_session(s.session,owner)
            if service.digest(item['data'])!=record.get('course_hash'):raise HTTPException(409,'课件已变化，请重新生成建议。')
            data=deepcopy(item['data']);ids=record['selected_ids']
            evidence={f"{p['id']}:{e['order']}":e for p in data['points'] if p['id'] in ids for e in p['evidence'] if e.get('enabled',True)}
            new=[]
            for c in record['validated']:
                if any(i not in evidence for i in c['source_ids']):raise HTTPException(422,'建议引用了当前不可用的原文，请重新生成。')
                new.append(dict(id='M'+uuid.uuid4().hex[:12],name=c['name'],chapter=c['chapter'],core=c['core'],conditions=c['conditions'],status='pending',
                                evidence=[deepcopy(evidence[i]) for i in c['source_ids']],model_call_id=s.call_id))
            # Replace only selected cards whose evidence appears in accepted suggestions; keep the rest.
            covered={sid.rsplit(':',1)[0] for c in record['validated'] for sid in c['source_ids']}
            if not covered<=set(ids):raise HTTPException(422,'建议引用了本次未选中的知识点，请重新生成。')
            kept=[p for p in data['points'] if p['id'] not in covered]
            if {api.key(p['name']) for p in kept}&{api.key(p['name']) for p in new}:raise HTTPException(409,'建议与未替换知识点同名，请调整范围后重新整理。')
            data['points']=kept+new
            item['undo'].append(item['data']);item['undo']=item['undo'][-20:];item['data']=data
            untouched=sorted(set(ids)-covered)
            return dict(session=s.session,file=item['name'],accepted=len(new),replaced=sorted(covered),kept_selected=untouched,**deepcopy(data))

    @app.get('/api/models/runs/{token}')
    def audit(request:Request,token:str):return service.audit(token,api.owner(request))
