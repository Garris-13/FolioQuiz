import unittest
from backend.coursework.engine import question
from backend.coursework.knowledge import edit_knowledge, fragment
from backend.api.web_server import sessions
from tests.test_support import isolate, register


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        isolate(self)
        self.c = register()
        self.d = self.c.post('/api/demo/circuit').json()

    def edit(self, operation, **kw):
        return self.c.post('/api/knowledge', json=dict(session=self.d['session'], operation=operation, **kw))

    def compare(self, ids):
        return self.c.post('/api/compare', json=dict(session=self.d['session'], ids=ids, count=100))

    def test_rename_exclude_and_undo(self):
        original = self.d['points'][0]
        es = original['evidence']
        r = self.edit('update', ids=[original['id']], name='电阻规律', chapter='第一章', orders=[es[-1]['order']])
        self.assertEqual(r.status_code, 200)
        changed = r.json()['points'][0]
        self.assertEqual(changed['chapter'], '第一章')
        self.assertEqual([e['text'] for e in changed['evidence']], [e['text'] for e in es])
        qs = self.compare([original['id']]).json()['coverage']['questions']
        self.assertEqual(len(qs), 1)
        self.assertEqual(qs[0]['source_text'], es[-1]['text'])
        self.assertEqual(qs[0]['concept'], '电阻规律')
        self.assertEqual(self.edit('undo').json()['points'], self.d['points'])

    def test_merge_delete_preserves_sources_and_ids(self):
        a, b, c = self.d['points']
        d = self.edit('merge', ids=[a['id'], b['id']]).json()
        self.assertEqual([p['id'] for p in d['points']], [a['id'], c['id']])
        self.assertEqual(len(d['points'][0]['evidence']), len(a['evidence'])+len(b['evidence']))
        self.assertEqual(self.compare([b['id']]).status_code, 422)
        d = self.edit('delete', ids=[a['id']]).json()
        self.assertEqual([p['id'] for p in d['points']], [c['id']])
        self.edit('undo')
        self.assertEqual(self.edit('undo').json()['points'], self.d['points'])

    def test_disabled_evidence_causes_honest_shortage(self):
        p = self.d['points'][0]
        self.edit('update', ids=[p['id']], name=p['name'], orders=[])
        result = self.compare([p['id']]).json()['coverage']
        self.assertEqual(result['generated'], 0)
        self.assertEqual(result['missing'], [p['id']])

    def test_question_configuration(self):
        payload = dict(session=self.d['session'], ids=['K1'], count=10, question_type='cloze', difficulty='guided')
        result = self.c.post('/api/compare', json=payload).json()
        for method in ['coverage', 'baseline']:
            for q in result[method]['questions']:
                self.assertIn('补全', q['stem'])
                self.assertIn('提示', q['stem'])
                self.assertIn(q['answer'], q['source_text'])
                self.assertEqual(q['difficulty'], 'guided')
        payload.update(question_type='short_answer', difficulty='standard')
        qs = self.c.post('/api/compare', json=payload).json()['coverage']['questions']
        self.assertTrue(all('一项要点' in q['stem'] and '提示' not in q['stem'] for q in qs))
        self.assertEqual(self.c.post('/api/compare', json={**payload, 'difficulty':'hard'}).status_code, 422)

    def test_cloze_blank_stays_between_words(self):
        def cloze(fact, question_type='auto'):
            q = question(dict(id='K1', name='知识点'), dict(page=1, text=fact, fact=fact, defined=False, order=1), question_type)
            return q['stem'].split('：', 1)[1].removesuffix('____。'), q['answer']
        self.assertEqual(cloze('An LLM is a box that takes tokens and produces tokens'), ('An LLM is a box that takes ', 'tokens and produces tokens'))
        self.assertEqual(cloze('Keyword search in a knowledge base', 'cloze'), ('Keyword search in ', 'a knowledge base'))
        self.assertEqual(cloze('逻辑运算使用的数学工具是逻辑代数'), ('逻辑运算使用的数学工具是', '逻辑代数'))
        self.assertEqual(cloze('判断是否满足条件后输出为高电平', 'cloze'), ('判断是否满足条件后输出为', '高电平'))
        self.assertEqual(cloze('若两个输入变量的值相异，输出为1'), ('若两个输入变量的值相异，', '输出为1'))

    def test_tidy_disables_fragments_and_repeats(self):
        for text in ['开关S1', '逻辑真值表', 'L=AB+', 'Create a prompt', '• test cases', 'Python']:
            self.assertTrue(fragment(text), text)
        for text in ['逻辑运算使用的数学工具是逻辑代数。', '与逻辑： L = A ·Ｂ= AB', 'Still not an agent.', 'Keyword search in a knowledge base']:
            self.assertFalse(fragment(text), text)
        ev = lambda order, text, enabled=True: dict(page=order, text=text, order=order, enabled=enabled)
        data = dict(points=[dict(id='K1', name='与', status='confirmed', core='c', evidence=[ev(1, '与逻辑：条件全部具备时事件才发生。'), ev(2, '开关S1')]),
                            dict(id='K2', name='重复', status='confirmed', core='c', evidence=[ev(3, '● 与逻辑：条件全部具备时事件才发生。')]),
                            dict(id='K3', name='未选', status='confirmed', core='c', evidence=[ev(4, '断')])])
        result = edit_knowledge(data, 'tidy', ['K1', 'K2'])
        self.assertEqual([[e['enabled'] for e in p['evidence']] for p in result['points']], [[True, False], [False], [True]])
        self.assertEqual([p['status'] for p in result['points']], ['pending', 'pending', 'confirmed'])
        self.assertTrue(data['points'][0]['evidence'][1]['enabled'])
        self.assertEqual(edit_knowledge(result, 'tidy', ['K1', 'K2']), result)

    def test_invalid_edits_are_atomic_and_sessions_isolated(self):
        other = self.c.post('/api/demo/circuit').json()
        for op, fields in [('update', dict(ids=['K1'], name='', orders=[])),
                           ('update', dict(ids=['K1'], name='名称', orders=[99999])),
                           ('merge', dict(ids=['K1'])), ('delete', dict(ids=['unknown'])),
                           ('delete', dict(ids=['K1','K1']))]:
            self.assertEqual(self.edit(op, **fields).status_code, 422)
        self.assertEqual(sessions[self.d['session']]['data']['points'], self.d['points'])
        self.edit('delete', ids=['K1'])
        self.assertEqual(sessions[other['session']]['data']['points'], other['points'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
