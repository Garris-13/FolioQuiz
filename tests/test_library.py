import io
import unittest
from pptx import Presentation
from pptx.util import Inches
from backend.api.web_server import BASE,sessions
from backend.coursework import course_library as lib
from tests.test_support import isolate, register


class LibraryTests(unittest.TestCase):
    def setUp(self):
        isolate(self);self.c=register()
        self.owner=self.c.registration['user']['id']
        self.raw=(BASE/'样例/电路基础.pptx').read_bytes()
    def upload(self,raw=None,suffix=''):
        r=self.c.post('/api/library/import?filename=电路.pptx'+suffix,content=raw or self.raw)
        self.assertEqual(r.status_code,200,r.text);return r.json()
    def test_dedup_versions_and_original(self):
        a=self.upload();b=self.upload();self.assertTrue(b['reused']);self.assertEqual(a['library'],b['library'])
        prs=Presentation(io.BytesIO(self.raw));prs.slides[1].shapes.title.text='修订页';buf=io.BytesIO();prs.save(buf)
        c=self.upload(buf.getvalue(),'&course_id='+a['library']['course_id'])
        self.assertEqual(c['library']['version'],2)
        self.assertEqual(len(self.c.get('/api/library').json()['items']),2)
        self.assertEqual(self.c.get('/api/library/'+a['library']['version_id']+'/original').content,self.raw)
    def test_edit_persist_reopen_conflict_and_reparse(self):
        a=self.upload();token=a['library']['version_id'];b=self.c.post(f'/api/library/{token}/open').json()
        updated=self.c.post('/api/library/card',json=dict(session=a['session'],point=a['points'][0]['id'],core='人工整理的核心',conditions='保留条件',status='confirmed'))
        self.assertEqual(updated.status_code,200)
        self.assertEqual(self.c.post('/api/library/save',json={'session':a['session']}).status_code,200)
        self.assertEqual(self.c.post('/api/library/save',json={'session':b['session']}).status_code,409)
        sessions.clear()
        reopened=self.c.post(f'/api/library/{token}/open').json()
        self.assertEqual(reopened['points'][0]['core'],'人工整理的核心')
        draft=self.c.post(f'/api/library/{token}/reparse').json()
        self.assertEqual(draft['current']['points'][0]['core'],'人工整理的核心')
        self.assertNotEqual(draft['draft']['points'][0]['core'],'人工整理的核心')
        items=self.c.get('/api/library?q=人工整理').json()['items'];self.assertEqual(len(items),1)
        self.assertEqual((items[0]['pages'],items[0]['confirmed'],items[0]['points']),(a['pages'],1,len(a['points'])))
        with lib.connect() as db:self.assertEqual(db.execute('SELECT count(*) FROM revisions').fetchone()[0],2)
    def test_merge_keeps_distinct_card_text(self):
        a=self.upload();p,q=a['points'][:2]
        for point,core,conditions in ((p,'同一核心',''),(q,' 同一核心 ','只在第二张')):
            self.c.post('/api/library/card',json=dict(session=a['session'],point=point['id'],core=core,conditions=conditions,status='confirmed'))
        merged=self.c.post('/api/knowledge',json=dict(session=a['session'],operation='merge',ids=[p['id'],q['id']])).json()['points'][0]
        self.assertEqual((merged['core'],merged['conditions'],merged['status']),('同一核心','只在第二张','pending'))
    def test_text_box_title(self):
        prs=Presentation();slide=prs.slides.add_slide(prs.slide_layouts[6])
        for top,text in [(Inches(0.3),'２、或运算'),(Inches(1.6),'只要有一个条件具备，这一事件就会发生。'),(Inches(3),'开关S1')]:
            slide.shapes.add_textbox(Inches(0.5),top,Inches(8),Inches(0.8)).text_frame.text=text
        buf=io.BytesIO();prs.save(buf);data=lib.split(buf.getvalue())
        self.assertEqual([(p['name'],p['chapter'],len(p['evidence'])) for p in data['points']],[('或运算','或运算',2)])
        self.assertEqual(data['blocks'][0]['kind'],'title')
    def test_single_card_form_keeps_chosen_status(self):
        a=self.upload();p=a['points'][0];orders=[e['order'] for e in p['evidence']]
        edit=lambda **kw:self.c.post('/api/knowledge',json=dict(session=a['session'],operation='update',ids=[p['id']],name='新名称',chapter='第一章',orders=orders[:1],**kw))
        saved=edit(core='整理后的核心',conditions='条件',status='confirmed').json()['points'][0]
        self.assertEqual((saved['name'],saved['core'],saved['status']),('新名称','整理后的核心','confirmed'))
        self.assertEqual([e['enabled'] for e in saved['evidence']],[o in orders[:1] for o in orders])
        self.assertEqual(edit().json()['points'][0]['status'],'pending')
        self.assertEqual(edit(core='  ',status='confirmed').status_code,422)
    def test_disabled_card_generation_and_snapshot(self):
        a=self.upload();p=a['points'][0]
        self.c.post('/api/library/card',json=dict(session=a['session'],point=p['id'],core=p['core'],status='disabled'))
        config=dict(session=a['session'],ids=[p['id']],count=3)
        result=self.c.post('/api/compare',json=config).json()
        self.assertEqual(result['coverage']['generated'],0)
        saved=self.c.post('/api/history',json=dict(config=config,result=result,strategy='coverage')).json()
        restored=self.c.post('/api/history/'+saved['id']+'/restore').json()
        self.assertEqual(restored['course']['library'],a['library'])

    def test_history_keeps_old_revision_after_library_save(self):
        a=self.upload();p=a['points'][0]
        self.c.post('/api/library/card',json=dict(session=a['session'],point=p['id'],core='保存前核心',status='confirmed'))
        a=self.c.post('/api/library/save',json={'session':a['session']}).json()
        config=dict(session=a['session'],ids=[p['id']],count=1)
        result=self.c.post('/api/compare',json=config).json()
        saved=self.c.post('/api/history',json=dict(config=config,result=result,strategy='coverage')).json()
        self.c.post('/api/library/card',json=dict(session=a['session'],point=p['id'],core='修订后核心',status='pending'))
        later=self.c.post('/api/library/save',json={'session':a['session']}).json()
        self.assertEqual(later['library']['revision'],a['library']['revision']+1)
        restored=self.c.post('/api/history/'+saved['id']+'/restore').json()
        point=next(x for x in restored['course']['points'] if x['id']==p['id'])
        self.assertEqual(point['core'],'保存前核心')
        self.assertEqual(point['status'],'confirmed')
        self.assertEqual(restored['course']['library']['revision'],a['library']['revision'])
    def test_structure_and_input_errors(self):
        data=lib.split(self.raw)
        self.assertTrue(data['blocks']);self.assertTrue(all(p['status']=='pending' for p in data['points']))
        ids={b['id'] for b in data['blocks']}
        self.assertTrue(all(e['block_id'] in ids for p in data['points'] for e in p['evidence']))
        self.assertEqual(self.c.post('/api/library/import?filename=x.ppt',content=self.raw).status_code,400)
        self.assertEqual(self.c.post('/api/library/import',content=b'bad').status_code,400)
        self.assertEqual(self.c.post('/api/library/no/open').status_code,404)
        self.assertEqual(self.c.post('/api/library/import?course_id=missing',content=self.raw).status_code,404)

    def test_table_notes_and_original_preservation(self):
        prs=Presentation();slide=prs.slides.add_slide(prs.slide_layouts[5]);slide.shapes.title.text='真值表'
        table=slide.shapes.add_table(2,2,Inches(1),Inches(1),Inches(4),Inches(2)).table
        table.cell(0,0).text='输入A';table.cell(0,1).text='输出L';table.cell(1,0).text='0';table.cell(1,1).text='1'
        slide.notes_slide.notes_text_frame.text='备注中的适用条件'
        buf=io.BytesIO();prs.save(buf);a=self.upload(buf.getvalue())
        b=next(b for b in a['blocks'] if b['kind']=='table')
        self.assertEqual(b['rows'],[['输入A','输出L'],['0','1']])
        self.assertTrue(any(b['text']=='备注中的适用条件' for b in a['blocks']))
        self.assertFalse(a['points'][0]['evidence'][0]['enabled'])
        before=a['blocks']
        self.c.post('/api/knowledge',json=dict(session=a['session'],operation='delete',ids=[a['points'][0]['id']]))
        self.c.post('/api/library/save',json={'session':a['session']})
        _,data=lib.load(self.owner,a['library']['version_id'])
        self.assertEqual(data['blocks'],before);self.assertEqual(data['points'],[])

if __name__=='__main__':unittest.main(verbosity=2)
