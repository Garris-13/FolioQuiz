import unittest
import pymupdf
from tests.test_support import isolate, register


class PDFTests(unittest.TestCase):
    def test_pdf_lifecycle(self):
        isolate(self)
        client = register()
        with pymupdf.open() as doc:
            doc.new_page()
            doc.new_page().insert_text((60,80),'欧姆定律：端电压等于电流与电阻的乘积。',fontname='china-s')
            raw = doc.tobytes()
            encrypted = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256,user_pw='password',owner_pw='owner')
        url='/api/library/import?filename=测试.PDF'
        data=client.post(url,content=raw).json()
        self.assertEqual(data['skipped'],[1])
        point=data['points'][0]
        self.assertEqual(point['name'],'欧姆定律')
        self.assertEqual(point['evidence'][0]['page'],2)
        self.assertTrue(client.post(url,content=raw).json()['reused'])
        prefix='/api/library/'+data['library']['version_id']
        self.assertEqual(client.get(prefix+'/original').content,raw)
        self.assertEqual(client.post(prefix+'/reparse').json()['draft']['points'],data['points'])
        result=client.post('/api/compare',json=dict(session=data['session'],ids=[point['id']],count=1)).json()
        self.assertEqual(result['coverage']['questions'][0]['source_page'],2)
        self.assertEqual(client.post(url,content=encrypted).status_code,400)
        self.assertEqual(client.post(url,content=b'bad').status_code,400)
        with pymupdf.open() as doc:
            page=doc.new_page()
            page.draw_rect((20,20,90,90))
            empty=client.post(url,content=doc.tobytes()).json()
        self.assertEqual(empty['points'],[])
        self.assertIn('OCR',' '.join(empty['warnings']))

    def test_titles_and_colon_labels(self):
        from backend.coursework import course_library as lib
        with pymupdf.open() as doc:
            for title,lines in [('1. Agents',['Q1: What is an agent for this course?','See https://example.org/agents for details.']),
                                ('1. Agents',['An agent is an LLM in a loop with tools.']),('GEPA',['Reflection: learn rules from trial and error.'])]:
                page=doc.new_page();page.insert_text((60,60),title,fontsize=30)
                for i,line in enumerate(lines):page.insert_text((60,200+40*i),line,fontsize=14)
            data=lib.split_pdf(doc.tobytes())
        names={p['name']:p for p in data['points']}
        self.assertEqual(set(names),{'Agents（第1页）','Agents（第2页）','Reflection'})
        self.assertEqual({p['chapter'] for p in data['points']},{'Agents','GEPA'})
        self.assertEqual(len(names['Agents（第1页）']['evidence']),2)
        self.assertNotIn('Agents',[e['text'] for p in data['points'] for e in p['evidence']])
