"""Versioned local course library scoped by owner. Originals and evidence are never overwritten."""
import hashlib
import io
import json
import os
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from project_paths import PROJECT_ROOT
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from backend.coursework.engine import clean, key


def root():
    return Path(os.environ.get('COURSEWORK_DATA_DIR', PROJECT_ROOT/'data'))/'library'


@contextmanager
def connect():
    root().mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(root()/'library.sqlite3', timeout=10)
    db.row_factory = sqlite3.Row
    try:
        with db:
            db.execute('CREATE TABLE IF NOT EXISTS courses (id TEXT PRIMARY KEY, title TEXT NOT NULL, owner TEXT)')
            db.execute('CREATE TABLE IF NOT EXISTS versions (id TEXT PRIMARY KEY, course_id TEXT NOT NULL, number INTEGER NOT NULL, filename TEXT NOT NULL, digest TEXT NOT NULL, created TEXT NOT NULL, raw TEXT NOT NULL, revision INTEGER NOT NULL, data TEXT NOT NULL, owner TEXT, UNIQUE(owner,digest))')
            db.execute('CREATE TABLE IF NOT EXISTS revisions (version_id TEXT NOT NULL, revision INTEGER NOT NULL, created TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY(version_id,revision))')
            migrate(db)
            yield db
    finally:
        db.close()


def migrate(db):
    """Single-user databases had a global UNIQUE(digest); rebuild once with per-owner uniqueness."""
    columns=lambda table:{r[1] for r in db.execute(f'PRAGMA table_info({table})')}
    if 'owner' in columns('courses') and 'owner' in columns('versions'):
        return
    db.execute('BEGIN IMMEDIATE')
    if 'owner' not in columns('courses'):
        db.execute('ALTER TABLE courses ADD COLUMN owner TEXT')
    if 'owner' not in columns('versions'):
        db.execute('ALTER TABLE versions RENAME TO versions_single_user')
        db.execute('CREATE TABLE versions (id TEXT PRIMARY KEY, course_id TEXT NOT NULL, number INTEGER NOT NULL, filename TEXT NOT NULL, digest TEXT NOT NULL, created TEXT NOT NULL, raw TEXT NOT NULL, revision INTEGER NOT NULL, data TEXT NOT NULL, owner TEXT, UNIQUE(owner,digest))')
        db.execute('INSERT INTO versions SELECT id,course_id,number,filename,digest,created,raw,revision,data,NULL FROM versions_single_user')
        db.execute('DROP TABLE versions_single_user')
    db.commit()


def dumps(value):
    return json.dumps(value, ensure_ascii=False)


def unnumbered(title):
    rest=re.sub(r'^[(（]?[\d一二三四五六七八九十]+(?:[.．]\d+)*\s*(?:[)）.．、]|\s)\s*','',title)
    return rest or title


def pdf_heading(page):
    """A short line near the top set clearly larger than the page's body text."""
    lines=[(l['bbox'][1],max(s['size'] for s in spans),clean(''.join(s['text'] for s in spans)))
           for b in page.get_text('dict')['blocks'] if b['type']==0 for l in b['lines'] if (spans:=[s for s in l['spans'] if s['text'].strip()])]
    if not lines:return ''
    sizes=sorted(size for _,size,text in lines for _ in text)
    top=[x for x in lines if x[0]<page.rect.height*0.2 and 2<=len(x[2])<=80 and not re.match(r'^[●•○▪◆■\-]',x[2])]
    if not top:return ''
    y,size,text=max(top,key=lambda x:(x[1],-x[0]))
    return text if size>=sizes[len(sizes)//2]*1.15 else ''


def split_pdf(raw):
    import pymupdf
    if not raw.startswith(b'%PDF-'):
        raise ValueError('文件内容与 PDF 扩展名不符。')
    blocks, skipped = [], []
    characters = 0
    try:
        with pymupdf.open(stream=raw, filetype='pdf') as document:
            if document.needs_pass:
                raise ValueError('PDF 已加密，请上传已解锁的副本。')
            pages = len(document)
            if pages > 1000:
                raise ValueError('PDF 超过1000页，请按章节拆分。')
            for number, page in enumerate(document, 1):
                start = len(blocks)
                heading = pdf_heading(page)
                for x0,y0,x1,y1,content,_,kind in page.get_text('blocks', sort=True):
                    if kind != 0 or not content.strip():
                        continue
                    characters += len(content)
                    if characters > 2_000_000 or len(blocks) >= 30000:
                        raise ValueError('PDF 文字量过大，请按章节拆分。')
                    blocks.append(dict(id=f'B{len(blocks)+1}', page=number,
                                       title=unnumbered(heading), kind='title' if heading and clean(content)==heading else 'paragraph', text=content.strip(),
                                       position=[x0,y0,x1-x0,y1-y0], position_unit='PDF point'))
                if len(blocks) == start:
                    skipped.append(number)
    except (pymupdf.FileDataError, RuntimeError) as exc:
        raise ValueError('PDF 损坏或无法解析，请重新导出后上传。') from exc
    warnings = ['PDF 按文本块读取，请对照原页核查分栏、公式和表格。']
    if skipped:
        warnings.append('存在未提取到文字的页面。扫描件请先进行 OCR，再上传带文字层的 PDF。')
    return assemble(pages, blocks, skipped, warnings)


def pptx_heading(slide, height):
    """Titles drawn as ordinary text boxes: the topmost single short line near the top edge."""
    found=[s for s in slide.shapes if s.has_text_frame and s.top is not None and s.top<height*0.15
           and len([p for p in s.text_frame.paragraphs if clean(p.text)])==1 and 2<=len(clean(s.text_frame.text))<=40
           and not re.search(r'[。；;]$',clean(s.text_frame.text))]
    return min(found,key=lambda s:s.top,default=None)


def split(raw):
    if raw.startswith(b'%PDF-'):
        return split_pdf(raw)
    prs = Presentation(io.BytesIO(raw))
    blocks, points, skipped, warnings = [], {}, [], []
    def add(page, title, shape, kind, text='', **extra):
        b = dict(id=f'B{len(blocks)+1}', page=page, title=title, kind=kind, text=text,
                 shape_id=shape.shape_id if shape is not None else None,
                 position=[int(getattr(shape,k,0) or 0) for k in ('left','top','width','height')], **extra)
        blocks.append(b)
        return b
    def walk(shapes, page, title, title_id):
        for shape in shapes:
            if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                walk(shape.shapes, page, title, title_id)
            elif shape.has_table:
                rows=[[c.text for c in row.cells] for row in shape.table.rows]
                add(page,title,shape,'table','\n'.join(' | '.join(r) for r in rows),rows=rows)
            elif shape.has_text_frame:
                for p in shape.text_frame.paragraphs:
                    if not clean(p.text):continue
                    kind='title' if shape.shape_id==title_id else 'paragraph'
                    if shape.is_placeholder and str(shape.placeholder_format.type).split()[0] in {'DATE','FOOTER','SLIDE_NUMBER','HEADER'}:kind='decoration'
                    add(page,title,shape,kind,p.text,level=p.level,
                        runs=[dict(text=r.text,bold=r.font.bold,size=r.font.size) for r in p.runs])
            else:
                add(page,title,shape,'visual',warning='图形或图片未解读，请对照原课件')
    for page, slide in enumerate(prs.slides,1):
        t=slide.shapes.title
        if t is None or not clean(t.text):t=pptx_heading(slide,prs.slide_height)
        title=unnumbered(clean(t.text)) if t is not None else ''
        start=len(blocks)
        walk(slide.shapes,page,title,t.shape_id if t is not None else None)
        if slide.has_notes_slide:
            frame=slide.notes_slide.notes_text_frame
            if frame is not None and clean(frame.text):add(page,title,None,'notes',frame.text)
        if not any(b['text'] for b in blocks[start:] if b['kind'] in ('paragraph','table')):skipped.append(page)
    return assemble(len(prs.slides), blocks, skipped, warnings)


def assemble(pages, blocks, skipped, warnings):
    points = {}
    order=0
    spans={}
    for b in blocks:spans.setdefault(b['title'],set()).add(b['page'])
    # A title repeated over pages (PDF animation steps, continued slides) yields one card per page; merging is easy, splitting is not.
    for b in blocks:
        if b['kind'] not in ('paragraph','table'):continue
        # Tables remain whole evidence blocks; no flattening of cells into definitions.
        text=clean(b['text'])
        if len(text)<4 or text.isdecimal():continue
        pair=re.match(r'^([^：:]{1,24})[：:](?!//)\s*(.+)$',text) if b['kind']=='paragraph' else None
        if pair and (re.fullmatch(r'\W*[A-Za-z]{0,8}\s*\d{1,3}\W*',pair[1]) or not re.search(r'[\u4e00-\u9fff]|[A-Za-z]{2}',pair[1])):pair=None
        if not pair and b['kind']=='paragraph':pair=re.match(r'^([\u4e00-\u9fffA-Za-z0-9]{2,16}?)(?:是指|指的是|定义为)(.{4,})$',text)
        name,fact=(unnumbered(re.sub(r'^[\s●•○▪◆■*\-]+','',pair[1]).strip()),clean(pair[2])) if pair else ((b['title'] if len(spans[b['title']])==1 else f"{b['title']}（第{b['page']}页）") if b['title'] else f"第{b['page']}页要点",text)
        p=points.setdefault(key(name),dict(id=f'K{len(points)+1}',name=name,chapter=b['title'],core='',conditions='',status='pending',evidence=[]))
        order+=1
        p['evidence'].append(dict(page=b['page'],title=b['title'],text=text,fact=fact,defined=bool(pair),order=order,block_id=b['id'],enabled=b['kind']!='table'))
        if pair and not p['core']:p['core']=fact
    for p in points.values():
        if not p['core']:p['core']=p['evidence'][0]['fact']
    if any(b['kind']=='visual' for b in blocks):warnings.append('存在未解读的图形或图片；可能包含公式，不能据文字判断完整性。')
    if any(b['kind']=='table' for b in blocks):warnings.append('表格结构已保存，默认不用于出题；请核对后启用。')
    warnings.append('核心内容为规则摘录，章节暂取页标题；条件未自动推断，所有知识卡默认待核对。')
    return dict(pages=pages,skipped=skipped,points=list(points.values()),blocks=blocks,warnings=warnings,parser_version=2)


def ingest(owner, raw, filename, course_id=None, parsed=None):
    digest=hashlib.sha256(raw).hexdigest()
    data=parsed if parsed is not None else split(raw)
    now=datetime.now(timezone.utc).isoformat()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        existing=db.execute('SELECT id FROM versions WHERE digest=? AND owner=?',(digest,owner)).fetchone()
        if existing:return existing['id'],True
        if course_id:
            if not db.execute('SELECT id FROM courses WHERE id=? AND owner=?',(course_id,owner)).fetchone():raise KeyError('课件不存在')
        else:
            course_id=uuid.uuid4().hex
            db.execute('INSERT INTO courses (id,title,owner) VALUES (?,?,?)',(course_id,filename,owner))
        number=db.execute('SELECT COUNT(*) FROM versions WHERE course_id=?',(course_id,)).fetchone()[0]+1
        token=uuid.uuid4().hex
        originals=root()/'originals';originals.mkdir(exist_ok=True)
        path=originals/(digest+Path(filename).suffix.lower())
        if not path.exists():path.write_bytes(raw)
        db.execute('INSERT INTO versions (id,course_id,number,filename,digest,created,raw,revision,data,owner) VALUES (?,?,?,?,?,?,?,?,?,?)',
                   (token,course_id,number,filename,digest,now,dumps(data),1,dumps(data),owner))
        db.execute('INSERT INTO revisions VALUES (?,?,?,?)',(token,1,now,dumps(data)))
    return token,False


def load(owner, token):
    with connect() as db:
        row=db.execute('SELECT * FROM versions WHERE id=? AND owner=?',(token,owner)).fetchone()
    if row is None:raise KeyError('课件版本不存在')
    data=json.loads(row['data'])
    data['library']=dict(version_id=row['id'],course_id=row['course_id'],version=row['number'],revision=row['revision'],digest=row['digest'])
    return row['filename'],data


def listing(owner, query=''):
    with connect() as db:
        rows=db.execute('SELECT * FROM versions WHERE owner=? ORDER BY created DESC',(owner,)).fetchall()
    items=[]
    for r in rows:
        data=json.loads(r['data'])
        search=r['filename']+' '+ ' '.join(p['name']+' '+p.get('core','')+' '+p.get('chapter','') for p in data['points'])
        if query.casefold() not in search.casefold():continue
        items.append(dict(id=r['id'],course_id=r['course_id'],filename=r['filename'],version=r['number'],revision=r['revision'],points=len(data['points']),pages=data.get('pages'),
                          confirmed=sum(p.get('status')=='confirmed' for p in data['points']),created=r['created']))
    return items


def save(owner, token, revision, data):
    stored={k:v for k,v in data.items() if k!='library'}
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT revision FROM versions WHERE id=? AND owner=?',(token,owner)).fetchone()
        if row is None:raise KeyError('课件版本不存在')
        if row['revision']!=revision:raise ValueError('课件已在其他页面修改，请重新打开最新版本，避免覆盖。')
        revision+=1
        db.execute('UPDATE versions SET revision=?,data=? WHERE id=?',(revision,dumps(stored),token))
        db.execute('INSERT INTO revisions VALUES (?,?,?,?)',(token,revision,datetime.now(timezone.utc).isoformat(),dumps(stored)))
    return revision


def original(owner, token):
    filename,data=load(owner, token)
    path=root()/'originals'/(data['library']['digest']+Path(filename).suffix.lower())
    if hashlib.sha256(path.read_bytes()).hexdigest()!=data['library']['digest']:raise ValueError('原文件校验失败')
    return path


def reparse(owner, token):
    # Draft only: never overwrite manual work.
    return split(original(owner, token).read_bytes())


def claim_legacy(owner):
    with connect() as db:
        db.execute('UPDATE courses SET owner=? WHERE owner IS NULL',(owner,))
        return db.execute('UPDATE versions SET owner=? WHERE owner IS NULL',(owner,)).rowcount


def usage():
    with connect() as db:
        return {r['owner']:r['n'] for r in db.execute('SELECT owner,count(*) AS n FROM versions GROUP BY owner')}


def purge(owner):
    """Delete an owner's courses; an original file is removed only when no other owner references it."""
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        rows=db.execute('SELECT id,filename,digest FROM versions WHERE owner=?',(owner,)).fetchall()
        db.executemany('DELETE FROM revisions WHERE version_id=?',[(r['id'],) for r in rows])
        db.execute('DELETE FROM versions WHERE owner=?',(owner,))
        db.execute('DELETE FROM courses WHERE owner=?',(owner,))
        orphans=[r for r in rows if not db.execute('SELECT 1 FROM versions WHERE digest=?',(r['digest'],)).fetchone()]
    for r in orphans:
        (root()/'originals'/(r['digest']+Path(r['filename']).suffix.lower())).unlink(missing_ok=True)
    return len(rows)
