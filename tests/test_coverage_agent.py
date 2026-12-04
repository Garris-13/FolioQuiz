import io
import json
import unittest
from unittest.mock import patch

from docx import Document
from backend.api.web_server import BASE
from backend.models import model_service as service
from backend.models import coverage_agent
from tests.test_support import isolate, principal, register


def reply(output):
    return io.BytesIO(json.dumps(dict(choices=[dict(finish_reason='stop',message={'content':json.dumps(output)})])).encode())


class CoverageAgentTests(unittest.TestCase):
    def setUp(self):
        isolate(self)
        self.client=register()
        service.configure(principal(self.client),'deepseek','test-model','local-fixture-key')
        course=self.client.post('/api/library/import?filename=sample.pptx',content=(BASE/'样例/电路基础.pptx').read_bytes()).json()
        self.points=course['points'][:2]
        for p in self.points:
            self.client.post('/api/knowledge',json=dict(session=course['session'],operation='update',ids=[p['id']],name=p['name'],
                             chapter=p['chapter'],core=p['core'],conditions='',orders=[e['order'] for e in p['evidence']],
                             status='confirmed')).raise_for_status()
        self.config=dict(session=course['session'],ids=[p['id'] for p in self.points],count=2,question_type='auto',difficulty='standard')
        self.request={**self.config,'provider':'deepseek','level':'recall','quotas':{}}

    def drive(self, script):
        seen=[]
        def exchange(request, timeout):
            user=json.loads(json.loads(request.data)['messages'][1]['content'])
            seen.append(user['data'])
            return reply(script(len(seen),user['data']))
        with patch('urllib.request.build_opener') as build:
            build.return_value.open.side_effect=exchange
            response=self.client.post('/api/models/tool-agent',json=self.request)
        return response,seen

    def write(self,slot, source, stem):
        return dict(name='write_questions',args=dict(items=[dict(slot=slot,source_id=source,kind='cloze',level='recall',reason='定义见原文',
                    stem=stem+'___',options=[],answer='要点',explanation=next(e['text'] for p in self.points for e in p['evidence'] if p['id']+':'+str(e['order'])==source))]))

    def test_agent_repairs_coverage_before_finishing(self):
        a,b=self.points[0]['id'],self.points[1]['id']
        def script(n, data):
            cards={c['id']:c['evidence'][0]['id'] for c in data['state']['cards']}
            return [None,
                dict(reason='先看第一个考点',actions=[dict(name='inspect_evidence',args=dict(point_ids=[a]))]),
                dict(reason='写两题并检查',actions=[self.write(1,cards[a],'甲'),self.write(2,cards[a],'乙'),dict(name='check_coverage',args={})]),
                dict(reason='尝试结束',actions=[dict(name='finish',args=dict(summary='完成'))]),
                dict(reason='补遗漏但未看原文',actions=[self.write(2,cards[b],'丙')]),
                dict(reason='先看原文再重写',actions=[dict(name='inspect_evidence',args=dict(point_ids=[b])),self.write(2,cards[b],'丙'),dict(name='check_coverage',args={})]),
                dict(reason='审题后结束',actions=[dict(name='review_questions',args=dict(items=[dict(slot=1,verdict='keep',reason='考查明确'),
                     dict(slot=2,verdict='keep',reason='考查明确')])),dict(name='finish',args=dict(summary='两个考点各一题'))]),
            ][n]
        response,seen=self.drive(script)
        self.assertEqual(response.status_code,200,response.text)
        paper=response.json();agent=paper['agent']
        self.assertEqual((agent['mode'],agent['status'],len(agent['steps']),len(agent['calls'])),('tool_agent','finished',6,6))
        self.assertEqual(paper['coverage']['covered'],[a,b])
        self.assertFalse(agent['steps'][2]['actions'][0]['ok'])
        self.assertIn('尚未审题',agent['steps'][2]['actions'][0]['note'])
        self.assertIn('尚未查看',agent['steps'][3]['actions'][0]['note'])
        self.assertTrue(agent['slots'][1]['revised'])
        self.assertEqual(agent['slots'][1]['before']['stem'],'乙___')
        self.assertEqual(seen[1]['observation'][0]['name'],'inspect_evidence')
        self.assertTrue(seen[1]['state']['inspected'])
        payload=dict(config=self.config,result=paper,strategy='coverage')
        saved=self.client.post('/api/history',json=payload);saved.raise_for_status()
        restored=self.client.post('/api/history/'+saved.json()['id']+'/restore').json()['result']
        self.assertEqual(restored['agent'],agent)
        r=self.client.post('/api/export/word/answers',json=payload);r.raise_for_status()
        text='\n'.join(p.text for p in Document(io.BytesIO(r.content)).paragraphs)
        self.assertIn('覆盖智能体',text)
        self.assertIn('重写后保留',text)

    def test_budget_exhausted_marks_unreviewed_for_human(self):
        a=self.points[0]['id']
        def script(n, data):
            if n==1:
                source=data['state']['cards'][0]['evidence'][0]['id']
                return dict(reason='查看并写题',actions=[dict(name='inspect_evidence',args=dict(point_ids=[a])),self.write(1,source,'甲')])
            return dict(reason='反复检查',actions=[dict(name='check_coverage',args={})])
        response,_=self.drive(script)
        self.assertEqual(response.status_code,200,response.text)
        agent=response.json()['agent']
        self.assertEqual((agent['status'],len(agent['calls'])),('budget_exhausted',coverage_agent.MAX_STEPS))
        self.assertEqual(agent['slots'][0]['decision']['action'],'manual')
        self.assertEqual([u['point'] for u in agent['unresolved']],[self.points[1]['id']])

    def test_invalid_actions_stop_without_questions(self):
        response,seen=self.drive(lambda n,data:dict(reason='',actions=[dict(name='delete_course',args={})]))
        self.assertEqual(response.status_code,422)
        self.assertEqual(len(seen),coverage_agent.STALL_LIMIT)

    def test_guards_level_and_quota(self):
        a=self.points[0]['id']
        self.request.update(quotas=dict(cloze=1,judge=1))
        def script(n, data):
            source=data['state']['cards'][0]['evidence'][0]['id']
            wrong=self.write(1,source,'甲');wrong['args']['items'][0]['level']='apply'
            twice=self.write(2,source,'乙')
            return [None,dict(reason='写题',actions=[dict(name='inspect_evidence',args=dict(point_ids=[a])),wrong,self.write(1,source,'甲')]),
                    dict(reason='再写填空',actions=[twice])][min(n,2)]
        response,_=self.drive(script)
        steps=response.json()['agent']['steps']
        self.assertIn('目标层次',steps[0]['actions'][1]['note'])
        self.assertTrue(steps[0]['actions'][2]['ok'])
        self.assertIn('超过配额',steps[1]['actions'][0]['note'])

    def test_unconfirmed_cards_checked_before_call(self):
        self.client.post('/api/knowledge',json=dict(session=self.config['session'],operation='update',ids=[self.points[0]['id']],
                         name=self.points[0]['name'],chapter=self.points[0]['chapter'],core=self.points[0]['core'],conditions='',
                         orders=[e['order'] for e in self.points[0]['evidence']],status='pending')).raise_for_status()
        with patch.object(service,'call') as call:
            self.assertEqual(self.client.post('/api/models/tool-agent',json=self.request).status_code,422)
            call.assert_not_called()
