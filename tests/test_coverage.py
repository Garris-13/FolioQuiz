import unittest
from copy import deepcopy
from backend.coursework.coverage import repair
from backend.coursework.engine import generate
from tests.test_support import isolate, register


class CoverageTests(unittest.TestCase):
    def setUp(self):
        isolate(self)
        self.c = register()
        self.d = self.c.post('/api/demo/circuit').json()

    def payload(self, count=3):
        return dict(session=self.d['session'], ids=[p['id'] for p in self.d['points']], count=count)

    def test_replace_preserves_quantity_and_original(self):
        original = self.c.post('/api/compare', json=self.payload()).json()
        result = self.c.post('/api/repair', json=self.payload()).json()
        r = result['repair']
        self.assertEqual(r['before'], original['baseline'])
        self.assertEqual(result['baseline'], original['baseline'])
        self.assertEqual(len(r['before']['covered']), 2)
        self.assertEqual(len(r['after']['covered']), 3)
        self.assertEqual(r['after']['generated'], 3)
        self.assertEqual(r['changes'][0]['action'], 'replace')
        self.assertEqual(r['after']['missing'], [])
        for q in r['after']['questions']:
            p = next(p for p in self.d['points'] if p['id']==q['point'])
            self.assertTrue(any(e['text']==q['source_text'] and e['page']==q['source_page'] for e in p['evidence']))

    def test_fixed_quantity_cannot_cover_more_than_slots(self):
        r = self.c.post('/api/repair', json=self.payload(1)).json()['repair']
        self.assertEqual(len(r['after']['questions']), 1)
        self.assertEqual(r['changes'], [])
        self.assertEqual(len(r['unresolved']), 2)

    def test_disabled_evidence_not_fabricated(self):
        self.c.post('/api/knowledge', json=dict(session=self.d['session'], operation='update', ids=['K3'], name='电阻并联', orders=[]))
        r = self.c.post('/api/repair', json=self.payload()).json()['repair']
        self.assertEqual(r['after']['missing'], ['K3'])
        self.assertIn('没有可用', r['unresolved'][0]['reason'])

    def test_fill_slot_and_idempotence(self):
        data = dict(points=self.d['points'])
        before = generate(data, self.payload()['ids'], 1)
        before['requested'] = 3
        untouched = deepcopy(before)
        r = repair(data, before)
        self.assertEqual(before, untouched)
        self.assertEqual(r['after']['generated'], 3)
        self.assertTrue(all(c['action']=='append' for c in r['changes']))
        again = repair(data, r['after'])
        self.assertEqual(again['changes'], [])
        self.assertEqual(again['after'], r['after'])

    def test_validation_and_config(self):
        self.assertEqual(self.c.post('/api/repair', json={**self.payload(), 'source':'unknown'}).status_code, 422)
        r = self.c.post('/api/repair', json={**self.payload(), 'source':'coverage', 'question_type':'cloze', 'difficulty':'guided'}).json()['repair']
        self.assertEqual(r['changes'], [])
        self.assertTrue(all('提示' in q['stem'] for q in r['after']['questions']))


if __name__ == '__main__':
    unittest.main(verbosity=2)
