"""Multi-user localhost Web API. All extraction/generation uses engine.py; every course, record and key is owner-scoped."""
import io
import json
import time
import threading
import uuid
import zipfile
import mimetypes
import sqlite3
from copy import deepcopy
from typing import Literal
from pathlib import Path
from project_paths import PROJECT_ROOT
from urllib.parse import quote

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StrictInt
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware
from backend.coursework.engine import extract, generate, key
from backend.coursework.knowledge import edit_knowledge
from backend.coursework.coverage import repair
from backend.storage import history_store
from backend.coursework import course_library
from backend.api import auth_routes
from backend.models import model_service
from backend.storage.snapshot_validation import validate_result
from backend.export.word_export import render_word

BASE = PROJECT_ROOT
# Windows registry may label ES modules as plain text, which browsers reject.
mimetypes.add_type('application/javascript', '.mjs')
MAX_UPLOAD = 20 * 1024 * 1024
TTL = 2 * 60 * 60
PER_OWNER = 12
sessions = {}
lock = threading.RLock()
app = FastAPI(title='课件知识点与习题工作台', version='0.4.0')
app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost', 'testserver'])


def gate(request):
    """Reject cross-site writes and unauthenticated API calls; attach the signed-in account."""
    origin = request.headers.get('origin')
    if request.method not in ('GET', 'HEAD', 'OPTIONS'):
        if (origin and origin != str(request.base_url).rstrip('/')) or request.headers.get('sec-fetch-site') == 'cross-site':
            return JSONResponse({'detail': '请从本机工作台发起操作。'}, status_code=403)
    path = request.url.path
    if not path.startswith('/api/') or path in auth_routes.PUBLIC:
        return None
    account = auth_routes.lookup(request)
    if account is None:
        return JSONResponse({'detail': '请先登录。', 'code': 'auth_required'}, status_code=401)
    if account['user']['must_change'] and path not in auth_routes.WHILE_MUST_CHANGE:
        return JSONResponse({'detail': '管理员已重置你的密码，请先设置新密码。', 'code': 'password_change_required'}, status_code=403)
    request.state.account = account
    return None


@app.middleware('http')
async def local_requests(request: Request, call_next):
    response = gate(request) or await call_next(request)
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Cache-Control'] = 'no-store'
    response.headers['Referrer-Policy'] = 'no-referrer'
    response.headers['Content-Security-Policy'] = "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; form-action 'self'"
    return response


def owner(request):
    return request.state.account['user']['id']


def principal(request):
    account = request.state.account
    return model_service.Principal(account['user']['id'], account['dek'])


async def limited_body(request, limit):
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > limit:
            raise HTTPException(413, '文件过大，请使用不超过20 MB的课件。' if limit == MAX_UPLOAD else '请求内容过大。')
    return bytes(data)


def parse(raw, filename='课件.pptx', library=False):
    if filename.lower().endswith('.pdf'):
        try:
            return course_library.split_pdf(raw)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            members = z.infolist()
            if len(members) > 5000 or sum(m.file_size for m in members) > 96 * 1024 * 1024:
                raise HTTPException(413, '课件解压后过大，请拆分章节再试。')
            if 'ppt/presentation.xml' not in z.namelist():
                raise ValueError('Not PPTX')
        return course_library.split(raw) if library else extract(io.BytesIO(raw))
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(400, '无法读取课件，请确认文件是未损坏、未加密的PPTX。') from None


def remember(data, name, user):
    now = time.monotonic()
    token = uuid.uuid4().hex
    with lock:
        for k in list(sessions):
            if now - sessions[k]['time'] > TTL:
                del sessions[k]
        mine = [k for k in sessions if sessions[k]['owner'] == user]
        if len(mine) >= PER_OWNER:
            del sessions[min(mine, key=lambda k: sessions[k]['time'])]
        sessions[token] = dict(time=now, data=data, name=name, undo=[], edits=[], owner=user)
    return dict(session=token, file=name, **data)


@app.get('/api/health')
def health():
    return {'status': 'ok', 'version': '0.4.0'}


@app.post('/api/upload')
async def upload(request: Request, filename: str = '课件.pptx'):
    name = filename.replace('\\', '/').split('/')[-1][:180]
    if not name.lower().endswith(('.pptx','.pdf')):
        raise HTTPException(400, '支持 PPTX 和 PDF 文件。')
    raw = await limited_body(request, MAX_UPLOAD)
    return remember(await run_in_threadpool(parse, raw, name), name, owner(request))


@app.post('/api/library/import')
async def import_course(request: Request, filename: str = '课件.pptx', course_id: str | None = None):
    name=filename.replace('\\','/').split('/')[-1][:180]
    if not name.lower().endswith(('.pptx','.pdf')):raise HTTPException(400,'支持 PPTX 和 PDF 文件。')
    raw=await limited_body(request,MAX_UPLOAD)
    parsed=await run_in_threadpool(parse,raw,name,True)
    user=owner(request)
    try:
        token,reused=await run_in_threadpool(course_library.ingest,user,raw,name,course_id,parsed)
        name,data=await run_in_threadpool(course_library.load,user,token)
    except KeyError as e:raise HTTPException(404,str(e)) from None
    return {**remember(data,name,user),'reused':reused}


@app.get('/api/library')
def library_list(request: Request, q: str = ''):
    return dict(items=course_library.listing(owner(request),q[:200]))


@app.post('/api/library/{token}/open')
def library_open(request: Request, token: str):
    user=owner(request)
    try:name,data=course_library.load(user,token)
    except KeyError:raise HTTPException(404,'课件版本不存在') from None
    return remember(data,name,user)


@app.get('/api/library/{token}/original')
def library_original(request: Request, token: str):
    user=owner(request)
    try:
        name,_=course_library.load(user,token)
        path=course_library.original(user,token)
    except KeyError:raise HTTPException(404,'课件版本不存在') from None
    except (OSError,ValueError):raise HTTPException(409,'原文件缺失或校验失败，请恢复备份。') from None
    return FileResponse(path,filename=name)


@app.post('/api/library/{token}/reparse')
def library_reparse(request: Request, token: str):
    user=owner(request)
    try:
        _,current=course_library.load(user,token)
        draft=course_library.reparse(user,token)
    except KeyError:raise HTTPException(404,'课件版本不存在') from None
    except (OSError,ValueError):raise HTTPException(409,'原文件无法读取或校验失败。') from None
    return dict(current=current,draft=draft,note='重新解析候选仅供比较；未覆盖任何整理结果。')


class LibrarySave(BaseModel):
    session: str = Field(max_length=64)


@app.post('/api/library/save')
def library_save(request: Request, s: LibrarySave):
    user=owner(request)
    with lock:
        item=get_session(s.session,user)
        ref=item['data'].get('library')
        if not ref:raise HTTPException(422,'请先上传入库或打开课件库中的版本。')
        try:ref['revision']=course_library.save(user,ref['version_id'],ref['revision'],item['data'])
        except KeyError:raise HTTPException(404,'课件版本不存在') from None
        except ValueError as e:raise HTTPException(409,str(e)) from None
        return dict(session=s.session,file=item['name'],**deepcopy(item['data']))


class CardEdit(BaseModel):
    session: str = Field(max_length=64)
    point: str = Field(max_length=64)
    core: str = Field(min_length=1,max_length=8000)
    conditions: str = Field(default='',max_length=8000)
    status: Literal['pending','confirmed','disabled'] = 'pending'


@app.post('/api/library/card')
def library_card(request: Request, s: CardEdit):
    with lock:
        item=get_session(s.session,owner(request))
        if not item['data'].get('library'):raise HTTPException(422,'请先打开课件库。')
        data=deepcopy(item['data'])
        point=next((p for p in data['points'] if p['id']==s.point),None)
        if point is None:raise HTTPException(422,'知识点不存在')
        if not s.core.strip():raise HTTPException(422,'核心内容不能为空')
        point.update(core=s.core.strip(),conditions=s.conditions.strip(),status=s.status)
        item['undo'].append(item['data']);item['undo']=item['undo'][-20:]
        item['data']=data
        return dict(session=s.session,file=item['name'],**deepcopy(data))


@app.post('/api/demo/{name}')
async def demo(request: Request, name: str):
    file = {'circuit': '电路基础.pptx', 'digital': '数字电路.pptx'}.get(name)
    if not file:
        raise HTTPException(404, '未找到这个演示课件。')
    path = BASE/'样例'/file
    if not path.exists():
        raise HTTPException(404, '样例缺失，请在项目目录运行 python check_demo.py。')
    return remember(await run_in_threadpool(parse, path.read_bytes()), file, owner(request))


class Selection(BaseModel):
    session: str = Field(min_length=1, max_length=64)
    ids: list[str] = Field(min_length=1, max_length=2000)
    count: StrictInt = Field(ge=1, le=100)
    question_type: Literal['auto', 'short_answer', 'cloze'] = 'auto'
    difficulty: Literal['standard', 'guided'] = 'standard'


class KnowledgeEdit(BaseModel):
    session: str = Field(min_length=1, max_length=64)
    operation: Literal['update', 'merge', 'delete', 'tidy', 'undo']
    ids: list[str] = Field(default_factory=list, max_length=2000)
    name: str = Field(default='', max_length=120)
    chapter: str = Field(default='', max_length=120)
    orders: list[StrictInt] | None = Field(default=None, max_length=10000)
    core: str | None = Field(default=None, max_length=8000)
    conditions: str = Field(default='', max_length=8000)
    status: Literal['pending', 'confirmed', 'disabled'] = 'pending'


def get_session(token, user):
    item = sessions.get(token)
    if item is not None and time.monotonic() - item['time'] > TTL:
        sessions.pop(token, None)
        item = None
    if item is None or item['owner'] != user:
        raise HTTPException(404, '课件会话已失效，请重新载入课件。')
    item['time'] = time.monotonic()
    return item


@app.post('/api/knowledge')
async def knowledge_route(request: Request):
    try:
        edit = KnowledgeEdit.model_validate_json(await limited_body(request, 262144))
    except ValueError:
        raise HTTPException(422, '编辑内容无效或超过长度限制。') from None
    with lock:
        item = get_session(edit.session, owner(request))
        if edit.operation == 'undo':
            if not item['undo']:
                raise HTTPException(422, '没有可撤销的编辑。')
            item['data'] = item['undo'].pop()
        else:
            try:
                card = None if edit.core is None else dict(core=edit.core, conditions=edit.conditions, status=edit.status)
                updated = edit_knowledge(item['data'], edit.operation, edit.ids, edit.name, edit.chapter, edit.orders, card)
            except ValueError as e:
                raise HTTPException(422, str(e)) from None
            item['undo'].append(item['data'])
            item['undo'] = item['undo'][-20:]
            item['data'] = updated
        item['edits'].append(edit.model_dump(exclude={'session'}))
        return dict(session=edit.session, file=item['name'], **deepcopy(item['data']))


async def selection(request):
    try:
        return Selection.model_validate_json(await limited_body(request, 65536))
    except (ValueError, TypeError):
        raise HTTPException(422, '请选择至少一个知识点，并将题量设为1至100的整数。') from None


def compare(s, user):
    with lock:
        item = deepcopy(get_session(s.session, user))
    data = item['data']
    if not set(s.ids) <= {p['id'] for p in data['points']} or len(set(s.ids)) != len(s.ids):
        raise HTTPException(422, '知识点选择无效，请重新选择。')
    return dict(file=item['name'], knowledge=[p for p in data['points'] if p['id'] in s.ids],
                coverage=generate(data, s.ids, s.count, question_type=s.question_type, difficulty=s.difficulty),
                baseline=generate(data, s.ids, s.count, 'order', s.question_type, s.difficulty))


@app.post('/api/compare')
async def compare_route(request: Request):
    return compare(await selection(request), owner(request))


class RepairSelection(Selection):
    source: Literal['baseline', 'coverage'] = 'baseline'


@app.post('/api/repair')
async def repair_route(request: Request):
    try:
        s = RepairSelection.model_validate_json(await limited_body(request, 65536))
    except ValueError:
        raise HTTPException(422, '补题配置无效，请重新选择范围、题量与策略。') from None
    result = compare(s, owner(request))
    result['repair'] = repair(dict(points=result['knowledge']), result[s.source], s.question_type, s.difficulty)
    result['repair']['source'] = s.source
    result['repaired'] = result['repair']['after']
    return result


class SnapshotRequest(BaseModel):
    config: Selection
    result: dict
    strategy: Literal['coverage','baseline','repaired'] = 'coverage'
    title: str = Field(default='', max_length=120)


async def snapshot_request(request):
    try:
        return SnapshotRequest.model_validate_json(await limited_body(request, 16*1024*1024))
    except ValueError:
        raise HTTPException(422, '历史或导出请求格式错误，或内容超出限制。') from None


def make_snapshot(s, user):
    with lock:
        item = deepcopy(get_session(s.config.session, user))
        canonical = compare(s.config, user)
    if 'model' in s.result:
        try:
            canonical = model_routes.canonical(s.result,s.config.model_dump(exclude={'session'}),item['data'],user)
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from None
    elif 'repair' in s.result:
        source = s.result['repair'].get('source') if isinstance(s.result['repair'],dict) else None
        if source not in ('coverage','baseline'):
            raise HTTPException(422, '补题策略无效。')
        canonical['repair'] = repair(dict(points=canonical['knowledge']), canonical[source], s.config.question_type, s.config.difficulty)
        canonical['repair']['source'] = source
        canonical['repaired'] = deepcopy(canonical['repair']['after'])
    if s.strategy not in canonical:
        raise HTTPException(422, '请选择存在的题目策略。')
    try:
        result = validate_result(canonical, s.result)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    return dict(course=dict(file=item['name'], **item['data']), knowledge_edits=item['edits'],
                config=s.config.model_dump(exclude={'session'}), result=result, strategy=s.strategy)


@app.post('/api/history')
async def save_history(request: Request):
    s = await snapshot_request(request)
    user = owner(request)
    snapshot = make_snapshot(s, user)
    try:
        return await run_in_threadpool(history_store.save, user, snapshot, s.title.strip() or snapshot['course']['file'])
    except (OSError, sqlite3.Error):
        raise HTTPException(500, '保存失败，请检查本地数据目录权限与磁盘空间；当前页面结果仍保留。') from None


@app.get('/api/history')
async def list_history(request: Request):
    try:
        return dict(items=await run_in_threadpool(history_store.listing, owner(request)))
    except (OSError, sqlite3.Error):
        raise HTTPException(500, '无法读取本地历史，请检查数据目录。') from None


@app.post('/api/history/{token}/restore')
async def restore_history(request: Request, token: str):
    if len(token)!=32 or any(c not in '0123456789abcdef' for c in token):
        raise HTTPException(404, '未找到该历史记录。')
    user = owner(request)
    try:
        snapshot = await run_in_threadpool(history_store.load, user, token)
    except KeyError:
        raise HTTPException(404, '未找到该历史记录。') from None
    except (ValueError, OSError, sqlite3.Error):
        raise HTTPException(409, '历史记录无法读取或校验失败，请使用备份。') from None
    course = deepcopy(snapshot['course'])
    name = course.pop('file')
    restored = remember(course, name, user)
    with lock:
        sessions[restored['session']]['edits'] = snapshot.get('knowledge_edits',[])
    return {**snapshot, 'course':restored}


@app.post('/api/export/word/{kind}')
async def export_word(request: Request, kind: str):
    if kind not in ('practice','answers'):
        raise HTTPException(404, '未找到该导出类型。')
    s = await snapshot_request(request)
    snapshot = make_snapshot(s, owner(request))
    try:
        data = await run_in_threadpool(render_word, snapshot['result'], s.strategy, kind=='answers')
    except (ValueError, TypeError):
        raise HTTPException(422, '内容含Word不支持的字符，请检查编辑文本。') from None
    filename = Path(snapshot['course']['file']).stem + ('_解析版.docx' if kind=='answers' else '_练习版.docx')
    return Response(data, media_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                    headers={'Content-Disposition': "attachment; filename*=UTF-8''" + quote(filename)})


@app.post('/api/export')
async def export_route(request: Request):
    result = compare(await selection(request), owner(request))
    filename = Path(result['file']).stem + '_出题记录.json'
    return Response(json.dumps(result, ensure_ascii=False, indent=2), media_type='application/json',
                    headers={'Content-Disposition': "attachment; filename*=UTF-8''" + quote(filename)})


@app.get('/')
def index():
    return FileResponse(BASE/'web'/'index.html')


app.mount('/assets', StaticFiles(directory=BASE/'web'), name='assets')

import sys
from backend.api import model_routes
model_routes.install(sys.modules[__name__])
auth_routes.install(sys.modules[__name__])
