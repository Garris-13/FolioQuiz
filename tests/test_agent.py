import io
import json
import unittest
from unittest.mock import patch

from docx import Document
from backend.api.web_server import BASE
from backend.models import model_service as service
from tests.test_support import isolate, principal, register


class AgentTests(unittest.TestCase):
    def setUp(self):
        isolate(self)
        self.client=register()
        service.configure(principal(self.client),'deepseek','test-model','local-fixture-key')
        course=self.client.post('/api/library/import?filename=sample.pptx',content=(BASE/'样例/电路基础.pptx').read_bytes()).json()
        p=course['points'][0]
        self.config=dict(session=course['session'],ids=[p['id']],count=4,question_type='auto',difficulty='standard')
        self.request={**self.config,'provider':'deepseek','level':'recall','quotas':dict(single=1,judge=1,cloze=1,short_answer=1)}
        self.edit=dict(session=course['session'],operation='update',ids=[p['id']],name=p['name'],chapter=p['chapter'],
                       core=p['core'],conditions='',orders=[e['order'] for e in p['evidence']],status='confirmed')

    def test_checks_before_call(self):
        with patch.object(service,'call') as call:
            self.assertEqual(self.client.post('/api/models/agent',json=self.request).status_code,422)
            self.client.post('/api/knowledge',json=self.edit).raise_for_status()
            self.assertEqual(self.client.post('/api/models/agent',json={**self.request,'count':2}).status_code,422)
            call.assert_not_called()

    def test_mixed_paper_review_revision_and_export(self):
        self.client.post('/api/knowledge',json=self.edit).raise_for_status()
        tasks=[]
        def exchange(request, timeout):
            user=json.loads(json.loads(request.data)['messages'][1]['content'])
            task,data=user['task'],user['data']
            tasks.append(task)
            if task=='智能组卷规划':
                items=[dict(slot=i,kind=k,level='recall',source_id=data['evidence'][0]['id'],reason='定义见原文')
                       for i,k in enumerate(self.request['quotas'],1)]
            elif task=='逐题审题':
                items=[dict(slot=i,action='revise' if i==4 else 'keep',reason='题目措辞') for i in range(1,5)]
            else:
                items=[dict(slot=p['slot'],stem=('修订' if task=='定向修订一次' else '')+'题___'+str(p['slot']),
                            options=['甲','乙','丙','丁'] if p['kind']=='single' else [],
                            answer={'single':'A','judge':'正确'}.get(p['kind'],'要点'),explanation=data['evidence'][0]['text']) for p in data['plan']]
            return io.BytesIO(json.dumps(dict(choices=[dict(finish_reason='stop',message={'content':json.dumps(dict(items=items))})])).encode())
        with patch('urllib.request.build_opener') as build:
            build.return_value.open.side_effect=exchange
            response=self.client.post('/api/models/agent',json=self.request)
        self.assertEqual(response.status_code,200,response.text)
        paper=response.json()
        self.assertEqual(len(tasks),4)
        steps=paper['agent']['slots']
        self.assertEqual(steps[0]['before'],steps[0]['after'])
        self.assertNotEqual(steps[-1]['before']['stem'],steps[-1]['after']['stem'])
        payload=dict(config=self.config,result=paper,strategy='coverage')
        saved=self.client.post('/api/history',json=payload)
        saved.raise_for_status()
        restored=self.client.post('/api/history/'+saved.json()['id']+'/restore').json()['result']
        self.assertEqual(restored['agent'],paper['agent'])
        for variant in ('answers','practice'):
            r=self.client.post('/api/export/word/'+variant,json=payload)
            r.raise_for_status()
            paragraphs=[p.text for p in Document(io.BytesIO(r.content)).paragraphs]
            self.assertIn('B. 乙',paragraphs)
            self.assertEqual('参考答案' in paragraphs,variant=='answers')
