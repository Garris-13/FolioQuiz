import io
import json
import unittest
import urllib.error
from docx import Document
from unittest.mock import patch
from backend.api.web_server import BASE,sessions
from backend.models import model_service as service
from tests.test_support import isolate, register, principal


class FakeOpener:
    def open(self,request,timeout):
        body=json.loads(request.data);user=json.loads(body['messages'][1]['content']);data=user['data']
        if user['task']=='整理知识卡':
            result={'cards':[dict(name=e['name'],chapter=e['chapter'],core=e['text'],conditions='',source_ids=[e['id']]) for e in data['evidence'][:1]]}
        else:
            qs=[]
            for i,p in enumerate(data['plan']):
                e=next(e for e in data['evidence'] if e['point']==p)
                qs.append(dict(slot=i,point=p,source_id=e['id'],stem=f'测试问题{i} {p}',answer='测试答案',explanation='测试解析'))
            result={'questions':qs}
        return io.BytesIO(json.dumps(dict(model=body['model'],choices=[dict(finish_reason='stop',message={'content':json.dumps(result)})],usage={'total_tokens':10})).encode())


class ModelTests(unittest.TestCase):
    def setUp(self):
        isolate(self)
        self.mock=patch('urllib.request.build_opener',return_value=FakeOpener());self.mock.start();self.addCleanup(self.mock.stop)
        self.c=register();self.me=principal(self.c)
        self.key='test-key-not-a-real-credential'
        service.configure(self.me,'deepseek','test-model',self.key)
    def course(self):return self.c.post('/api/library/import?filename=sample.pptx',content=(BASE/'样例/电路基础.pptx').read_bytes()).json()
    def config(self,d):return dict(session=d['session'],ids=[p['id'] for p in d['points']],count=3,question_type='auto',difficulty='standard')

    def test_other_provider_generation(self):
        config = self.config(self.course())
        original = FakeOpener.open
        for provider, model, effort in [('openai','o4-mini','medium'), ('qwen','qwen-plus','off'),
                                         ('moonshot','kimi-k2.5','on'), ('xai','grok-4.3','medium'),
                                         ('anthropic','claude-sonnet-4-6','off'), ('glm','glm-4.7','on')]:
            with self.subTest(provider=provider):
                credential = 'fixture-key-for-' + provider
                service.configure(self.me, provider, model, credential)
                sent = []
                def exchange(opener, request, timeout):
                    if provider == 'anthropic' and request.get_method() == 'GET':
                        self.assertEqual(request.get_header('X-api-key'), credential)
                        self.assertEqual(request.get_header('Anthropic-version'), '2023-06-01')
                    else:
                        self.assertEqual(request.get_header('Authorization'), 'Bearer ' + credential)
                    if request.get_method() == 'GET':
                        self.assertEqual(request.full_url, service.PROVIDERS[provider]['url']+'/models')
                        return io.BytesIO(json.dumps({'data':[{'id':model}]}).encode())
                    self.assertEqual(request.full_url, service.PROVIDERS[provider]['url']+'/chat/completions')
                    sent.append(json.loads(request.data))
                    return original(opener, request, timeout)
                with patch.object(FakeOpener,'open',exchange):
                    catalog = self.c.get('/api/models/catalog/'+provider).json()
                    self.assertEqual(catalog['models'][0]['id'], model)
                    response = self.c.post('/api/models/generate',json={
                        **config, 'provider':provider, 'model':model, 'effort':effort})
                self.assertEqual(response.status_code, 200, response.text)
                result = response.json()
                self.assertEqual(result['coverage']['generated'],3)
                self.assertEqual(len(sent),1)
                body = sent[0]
                self.assertEqual(body['model'],model)
                if provider == 'openai':
                    self.assertNotIn('max_tokens',body)
                    self.assertEqual(body['max_completion_tokens'],2048)
                    self.assertEqual(body['reasoning_effort'],'medium')
                elif provider == 'qwen':
                    self.assertFalse(body['enable_thinking'])
                    self.assertEqual(body['response_format'],{'type':'json_object'})
                elif provider == 'anthropic':
                    self.assertNotIn('response_format', body)
                elif provider == 'xai':
                    self.assertEqual(body['reasoning_effort'], 'medium')
                elif provider == 'glm':
                    self.assertEqual(body['thinking'], {'type':'enabled'})
                else:
                    self.assertEqual(body['thinking'],{'type':'enabled'})
                    self.assertNotIn('response_format',body)
                self.assertEqual(self.c.post('/api/history',json=dict(config=config,result=result)).status_code,200)
    def test_secret_storage_settings_validation_and_remove(self):
        self.assertNotIn(self.key.encode(),service.vault_path().read_bytes())
        self.assertNotIn(self.key,self.c.get('/api/models/settings').text)
        r=self.c.post('/api/models/settings',json={'api_key':self.key})
        self.assertEqual(r.status_code,422);self.assertNotIn(self.key,r.text)
        service.configure(self.me,'deepseek','test-model',remove=True)
        self.assertFalse(service.public_settings(self.me)[0]['configured'])
    def test_generate_export_restore_and_tamper(self):
        d=self.course();config=self.config(d)
        r=self.c.post('/api/models/generate',json={**config,'provider':'deepseek'})
        self.assertEqual(r.status_code,200,r.text);result=r.json()
        payload=dict(config=config,result=result,strategy='coverage')
        saved=self.c.post('/api/history',json=payload);self.assertEqual(saved.status_code,200,saved.text)
        exported=self.c.post('/api/export/word/practice',json=payload)
        self.assertEqual(exported.status_code,200)
        self.assertIn('策略：模型生成','\n'.join(p.text for p in Document(io.BytesIO(exported.content)).paragraphs))
        sessions.clear();restored=self.c.post('/api/history/'+saved.json()['id']+'/restore').json()
        payload['config']['session']=restored['course']['session']
        self.assertEqual(self.c.post('/api/export/word/answers',json=payload).status_code,200)
        payload['result']['coverage']['questions'][0]['source_text']='篡改'
        self.assertEqual(self.c.post('/api/history',json=payload).status_code,422)
    def test_cards_accept_undo_and_stale(self):
        d=self.course();config=self.config(d)
        r=self.c.post('/api/models/cards',json={**config,'provider':'deepseek'});self.assertEqual(r.status_code,200,r.text)
        token=r.json()['call_id'];a=self.c.post('/api/models/cards/accept',json={'session':d['session'],'call_id':token})
        self.assertEqual(a.status_code,200,a.text);body=a.json();self.assertEqual(body['points'][0]['status'],'pending')
        self.assertEqual(body['accepted'],1);self.assertEqual(len(body['replaced']),1)
        self.assertEqual(self.c.post('/api/models/cards/accept',json={'session':d['session'],'call_id':token}).status_code,409)
        undo=self.c.post('/api/knowledge',json={'session':d['session'],'operation':'undo'}).json()
        self.assertEqual(undo['points'],d['points'])

    def test_proposal_is_bound_to_editing_session(self):
        first = self.course()
        token = self.c.post('/api/models/cards', json={**self.config(first), 'provider':'deepseek'}).json()['call_id']
        second = self.course()
        self.assertNotEqual(first['session'], second['session'])
        self.assertEqual(first['points'], second['points'])
        response = self.c.post('/api/models/cards/accept', json={'session':second['session'], 'call_id':token})
        self.assertEqual(response.status_code, 409)

    def test_partial_accept_keeps_uncovered_and_unselected(self):
        d=self.course();ids=[p['id'] for p in d['points']];selected,unselected=ids[:2],ids[2:]
        original=FakeOpener.open
        def one_card(opener,request,timeout):
            response=json.load(original(opener,request,timeout))
            content=json.loads(response['choices'][0]['message']['content'])
            content['cards']=content['cards'][:1]
            response['choices'][0]['message']['content']=json.dumps(content)
            return io.BytesIO(json.dumps(response).encode())
        with patch.object(FakeOpener,'open',one_card):
            r=self.c.post('/api/models/cards',json={**self.config(d),'ids':selected,'provider':'deepseek'})
        self.assertEqual(r.status_code,200,r.text);token=r.json()['call_id']
        accepted=self.c.post('/api/models/cards/accept',json={'session':d['session'],'call_id':token})
        self.assertEqual(accepted.status_code,200,accepted.text);body=accepted.json()
        self.assertEqual(body['accepted'],1);self.assertEqual(body['replaced'],[selected[0]]);self.assertEqual(body['kept_selected'],[selected[1]])
        names={p['name'] for p in body['points']}
        self.assertTrue(any(p['id'].startswith('M') for p in body['points']))
        self.assertIn(next(p['name'] for p in d['points'] if p['id']==selected[1]),names)
        for p in d['points']:
            if p['id'] in unselected:self.assertIn(p['name'],names)
        self.assertEqual(len(body['points']),len(d['points']))
        other=self.c.post('/api/library/import?filename=other.pptx',content=(BASE/'样例/数字电路.pptx').read_bytes()).json()
        self.assertEqual(self.c.post('/api/models/cards/accept',json={'session':other['session'],'call_id':token}).status_code,409)
    def test_repair_no_call_is_exportable(self):
        d=self.course();config=self.config(d);result=self.c.post('/api/models/generate',json={**config,'provider':'deepseek'}).json()
        repaired=self.c.post('/api/models/repair',json={**config,'provider':'deepseek','call_id':result['model']['call_id']})
        self.assertEqual(repaired.status_code,200,repaired.text)
        self.assertEqual(self.c.post('/api/history',json=dict(config=config,result=repaired.json(),strategy='repaired')).status_code,200)

    def test_repair_edit_history_restore_and_word(self):
        from copy import deepcopy
        d=self.course();config=self.config(d)
        original=FakeOpener.open
        def partial(opener,request,timeout):
            response=json.load(original(opener,request,timeout))
            content=json.loads(response['choices'][0]['message']['content'])
            content['questions']=content['questions'][:1]
            response['choices'][0]['message']['content']=json.dumps(content)
            return io.BytesIO(json.dumps(response).encode())
        with patch.object(FakeOpener,'open',partial):
            generated=self.c.post('/api/models/generate',json={**config,'provider':'deepseek'}).json()
        self.assertEqual(generated['coverage']['generated'],1)
        fixed=self.c.post('/api/models/repair',json={**config,'provider':'deepseek','call_id':generated['model']['call_id']}).json()
        self.assertEqual(fixed['repaired']['generated'],3)
        q=fixed['repaired']['questions'][0];before=deepcopy(q)
        q['original']=dict(stem=before['stem'],answer=before['answer'],explanation=before.get('explanation',''),review=deepcopy(before['review']))
        q['stem']='补题后人工修改题干';q['answer']='人工答案';q['explanation']='人工解析'
        q['review']=dict(actually_tests_point=True,answer_correct=True,note='核对通过',reviewer='tester',recorded_at='2026-11-29T00:00:00+00:00')
        fixed['edit_history']=[dict(strategy='repaired',index=0,recorded_at=q['review']['recorded_at'],before=before,after=deepcopy(q))]
        self.assertEqual(self.c.post('/api/models/repair',json={**config,'provider':'openai','call_id':generated['model']['call_id']}).status_code,422)
        payload=dict(config=config,result=fixed,strategy='repaired')
        saved=self.c.post('/api/history',json=payload);self.assertEqual(saved.status_code,200,saved.text)
        answers=self.c.post('/api/export/word/answers',json=payload)
        practice=self.c.post('/api/export/word/practice',json=payload)
        self.assertEqual(answers.status_code,200);self.assertEqual(practice.status_code,200)
        answer_text='\n'.join(p.text for p in Document(io.BytesIO(answers.content)).paragraphs)
        practice_text='\n'.join(p.text for p in Document(io.BytesIO(practice.content)).paragraphs)
        self.assertIn('补题后人工修改题干',answer_text);self.assertIn('人工答案',answer_text)
        self.assertIn('补题后人工修改题干',practice_text);self.assertNotIn('人工答案',practice_text)
        sessions.clear()
        restored=self.c.post('/api/history/'+saved.json()['id']+'/restore').json()
        self.assertEqual(restored['result']['repaired']['questions'][0]['stem'],'补题后人工修改题干')
        self.assertEqual(restored['result']['repaired']['questions'][0]['review']['answer_correct'],True)
        self.assertEqual(restored['strategy'],'repaired')
    def test_invalid_evidence_and_limits(self):
        d=self.course();config=self.config(d)
        bad={'questions':[dict(slot=0,point='K1',source_id='fake',stem='x',answer='x',explanation='x')]}
        with patch.object(FakeOpener,'open',return_value=io.BytesIO(json.dumps(dict(choices=[dict(finish_reason='stop',message={'content':json.dumps(bad)})])).encode())):
            r=self.c.post('/api/models/generate',json={**config,'provider':'deepseek'});self.assertEqual(r.status_code,422)
        service.configure(self.me,'deepseek','test-model',daily_limit=1)
        self.assertEqual(self.c.post('/api/models/generate',json={**config,'provider':'deepseek'}).status_code,422)
        self.assertEqual(self.c.post('/api/models/generate',json={**config,'provider':'deepseek','count':11}).status_code,422)
    def test_http_failure_redacted_no_retry(self):
        with patch.object(FakeOpener,'open',side_effect=urllib.error.HTTPError('https://api.deepseek.com',401,'secret error',{},None)) as mock:
            d=self.course();r=self.c.post('/api/models/generate',json={**self.config(d),'provider':'deepseek'})
            self.assertEqual(r.status_code,422);self.assertIn('401',r.text);self.assertNotIn(self.key,r.text);self.assertEqual(mock.call_count,1)

    def test_missing_point_repair_and_current_data_binding(self):
        d=self.course();config=self.config(d)
        original=FakeOpener.open
        def partial(opener,request,timeout):
            response=json.load(original(opener,request,timeout))
            content=json.loads(response['choices'][0]['message']['content'])
            content['questions']=content['questions'][:1]
            response['choices'][0]['message']['content']=json.dumps(content)
            return io.BytesIO(json.dumps(response).encode())
        with patch.object(FakeOpener,'open',partial):
            result=self.c.post('/api/models/generate',json={**config,'provider':'deepseek'}).json()
        self.assertEqual(result['coverage']['generated'],1)
        r=self.c.post('/api/models/repair',json={**config,'provider':'deepseek','call_id':result['model']['call_id']})
        self.assertEqual(r.status_code,200,r.text);fixed=r.json()
        self.assertEqual(fixed['repaired']['generated'],3);self.assertEqual(len(fixed['repaired']['covered']),3)
        self.assertEqual(self.c.post('/api/history',json=dict(config=config,result=fixed,strategy='repaired')).status_code,200)
        p=d['points'][0]
        self.c.post('/api/library/card',json=dict(session=d['session'],point=p['id'],core='不同版本',status='pending'))
        self.assertEqual(self.c.post('/api/history',json=dict(config=config,result=fixed,strategy='repaired')).status_code,422)

if __name__=='__main__':unittest.main(verbosity=2)
