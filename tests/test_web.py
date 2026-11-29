import io
import time
import unittest
from unittest.mock import patch
from pptx import Presentation
from backend.api.web_server import BASE, sessions, TTL
from backend.coursework.engine import extract, generate
from tests.test_support import isolate, register


class WebTests(unittest.TestCase):
    def setUp(self):
        isolate(self);self.c=register()
    def load(self,name='circuit'):
        r=self.c.post('/api/demo/'+name);self.assertEqual(r.status_code,200);return r.json()
    def payload(self,d,n=3):return dict(session=d['session'],ids=[p['id'] for p in d['points']],count=n)
    def test_demo_matches_existing_engine(self):
        for name,file in [('circuit','电路基础.pptx'),('digital','数字电路.pptx')]:
            d=self.load(name);s=self.payload(d);r=self.c.post('/api/compare',json=s).json()
            original=extract(BASE/'样例'/file)
            self.assertEqual(r['coverage'],generate(original,s['ids'],3))
            self.assertEqual(r['baseline'],generate(original,s['ids'],3,'order'))
    def test_upload_and_export(self):
        raw=(BASE/'样例'/'电路基础.pptx').read_bytes()
        d=self.c.post('/api/upload',params={'filename':'测试课件.pptx'},content=raw).json()
        s=self.payload(d);r=self.c.post('/api/compare',json=s)
        self.assertEqual(r.status_code,200)
        e=self.c.post('/api/export',json=s)
        self.assertIn('attachment',e.headers['content-disposition']);self.assertEqual(e.json(),r.json())
    def test_selection_validation(self):
        d=self.load();s=self.payload(d)
        for patch_data in [{'ids':[]},{'ids':['unknown']},{'ids':['K1','K1']},{'count':0},{'count':101},{'count':1.5},{'count':True}]:
            self.assertEqual(self.c.post('/api/compare',json={**s,**patch_data}).status_code,422)
    def test_upload_errors(self):
        self.assertEqual(self.c.post('/api/upload?filename=bad.ppt',content=b'bad').status_code,400)
        self.assertEqual(self.c.post('/api/upload',content=b'bad').status_code,400)
        with patch('backend.api.web_server.MAX_UPLOAD',10):
            self.assertEqual(self.c.post('/api/upload',content=b'x'*11).status_code,413)
    def test_empty_and_shortage(self):
        buf=io.BytesIO();Presentation().save(buf)
        d=self.c.post('/api/upload',content=buf.getvalue()).json();self.assertEqual(d['points'],[])
        d=self.load();s=self.payload(d,100);s['ids']=['K3']
        r=self.c.post('/api/compare',json=s).json();self.assertEqual(r['coverage']['generated'],1)
    def test_expired_session_and_isolation(self):
        a=self.load();b=self.load('digital');self.assertNotEqual(a['session'],b['session'])
        sessions[a['session']]['time']=time.monotonic()-TTL-1
        self.assertEqual(self.c.post('/api/compare',json=self.payload(a)).status_code,404)
        self.assertEqual(self.c.post('/api/compare',json=self.payload(b)).status_code,200)
    def test_static_and_origin(self):
        html=self.c.get('/');self.assertEqual(html.status_code,200)
        self.assertIn('/assets/logo.png',html.text)
        self.assertEqual(self.c.get('/assets/logo.png').status_code,200)
        self.assertEqual(self.c.get('/assets/favicon.png').status_code,200)
        self.assertEqual(self.c.get('/assets/app.js').status_code,200)
        self.assertIn('javascript',self.c.get('/assets/review.mjs').headers['content-type'])
        self.assertIn('javascript',self.c.get('/assets/account.mjs').headers['content-type'])
        self.assertEqual(self.c.post('/api/demo/circuit',headers={'Origin':'https://other.example'}).status_code,403)

if __name__=='__main__':unittest.main(verbosity=2)
