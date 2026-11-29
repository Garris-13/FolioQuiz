import io
import sqlite3
import unittest
from copy import deepcopy
from pathlib import Path
from docx import Document
from backend.api.web_server import sessions
from tests.test_support import isolate, register, login


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.folder=isolate(self);self.c=register()
        self.d=self.c.post('/api/demo/circuit').json()
        self.config=dict(session=self.d['session'],ids=['K1','K2','K3'],count=3,question_type='auto',difficulty='standard')
        self.result=self.c.post('/api/repair',json=self.config).json()

    def payload(self):
        return dict(config=self.config,result=self.result,strategy='repaired')

    def edit(self):
        q=self.result['repaired']['questions'][0];before=deepcopy(q)
        q['original']={k:q.get(k,'') for k in ['stem','answer','explanation']};q['original']['review']=deepcopy(q['review'])
        q.update(stem='测试修改题干',answer='仅解析版应出现的测试答案',explanation='仅解析版应出现的补充解析',review=dict(actually_tests_point=True,answer_correct=False,note='测试说明',reviewer='自动化测试（非人工评价）',recorded_at='2026-11-22T00:00:00Z'))
        self.result['edit_history']=[dict(strategy='repaired',index=0,recorded_at=q['review']['recorded_at'],before=before,after=deepcopy(q))]

    def test_save_and_restore_without_session(self):
        self.edit()
        r=self.c.post('/api/history',json=self.payload());self.assertEqual(r.status_code,200,r.text)
        token=r.json()['id'];sessions.clear()
        other=login()
        listing=other.get('/api/history').json()['items'];self.assertEqual(listing[0]['id'],token)
        restored=other.post(f'/api/history/{token}/restore').json()
        self.assertEqual(restored['result'],self.result)
        self.assertEqual(restored['course']['points'],self.d['points'])
        self.assertNotEqual(restored['course']['session'],self.d['session'])
        config={**restored['config'],'session':restored['course']['session']}
        again=other.post('/api/history',json={**self.payload(),'config':config})
        self.assertEqual(again.status_code,200,again.text)
        self.assertNotEqual(again.json()['id'],token)
        self.assertEqual(len(other.get('/api/history').json()['items']),2)

    def test_knowledge_edits_restored(self):
        p=self.d['points'][0]
        d=self.c.post('/api/knowledge',json=dict(session=self.d['session'],operation='update',ids=['K1'],name='修改名称',chapter='测试章节',orders=[p['evidence'][0]['order']])).json()
        self.result=self.c.post('/api/compare',json=self.config).json()
        r=self.c.post('/api/history',json={**self.payload(),'strategy':'coverage'})
        self.assertEqual(r.status_code,200,r.text)
        restored=self.c.post(f"/api/history/{r.json()['id']}/restore").json()
        self.assertEqual(restored['course']['points'],d['points']);self.assertEqual(len(restored['knowledge_edits']),1)

    def test_word_excludes_answers_and_preserves_edits(self):
        self.edit()
        for kind in ['practice','answers']:
            response=self.c.post('/api/export/word/'+kind,json=self.payload());self.assertEqual(response.status_code,200,response.text if response.status_code!=200 else '')
            doc=Document(io.BytesIO(response.content));text='\n'.join(p.text for p in doc.paragraphs)
            self.assertIn('测试修改题干',text)
            for secret in ['仅解析版应出现的测试答案','仅解析版应出现的补充解析','自动化测试（非人工评价）']:
                self.assertEqual(secret in text,kind=='answers')
            self.assertEqual('尚未补充解析' in text,kind=='answers')

    def test_tampered_source_and_audit_rejected(self):
        self.edit()
        for tamper in ['source','history','coverage','original']:
            payload=deepcopy(self.payload())
            if tamper=='source':payload['result']['repaired']['questions'][0]['source_page']=99
            if tamper=='history':payload['result']['edit_history'][0]['before']['answer']='伪造'
            if tamper=='coverage':payload['result']['repaired']['covered']=[]
            if tamper=='original':payload['result']['edit_history'][0]['after']['original']['stem']='伪造'
            self.assertEqual(self.c.post('/api/history',json=payload).status_code,422)
        self.assertEqual(self.c.get('/api/history').json()['items'],[])

    def test_corruption_and_missing(self):
        token=self.c.post('/api/history',json=self.payload()).json()['id']
        db=sqlite3.connect(Path(self.folder)/'history.sqlite3')
        db.execute('UPDATE snapshots SET payload=? WHERE id=?',('{}',token));db.commit();db.close()
        self.assertEqual(self.c.post(f'/api/history/{token}/restore').status_code,409)
        self.assertEqual(self.c.post('/api/history/'+'0'*32+'/restore').status_code,404)
        self.assertEqual(self.c.post('/api/history/invalid/restore').status_code,404)


if __name__=='__main__':unittest.main(verbosity=2)
