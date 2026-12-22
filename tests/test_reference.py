import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from streamlit.testing.v1 import AppTest
from benchmark.corpus import parallel_cases, scored_table, PAIRS, PROMPT, corpus_id
from benchmark.index import report
from benchmark.integrations import records, prepare_metricx
from benchmark.experiment import Experiment
from benchmark.connections import Connection
from benchmark.config import read_config
from benchmark.translation_api import GenerationSettings,build_request
from docx_factory import table_docx

ROWS=[['id','en','ru','tr'],['A','Save','Сохранить','Kaydet'],['B','  Open %1\\n ','Открыть %1\\n','Aç %1\\n']]

class ReferenceTests(unittest.TestCase):
    def test_six_directions_and_no_reference_in_request(self):
        cases=parallel_cases('test.docx',table_docx(ROWS),PAIRS,['metricx'])
        self.assertEqual(len(cases),6)
        self.assertEqual(cases[0].sources,cases[1].references)
        self.assertEqual(cases[0].sources[1],ROWS[2][1])
        self.assertEqual(corpus_id(cases),corpus_id(cases[::-1]))
        c=Connection('m','Model','chat','http://localhost:8000/test','m',auth='none')
        with tempfile.TemporaryDirectory() as folder:
            cfg=read_config()
            cfg['storage']['results']=folder
            exp=Experiment(cases,[c],GenerationSettings(PROMPT),['metricx'],config=cfg)
            with patch('benchmark.experiment.translate',return_value={'text':'Test','seconds':1,'usage':{}}) as send, patch('benchmark.experiment.Job') as job:
                job.return_value.thread.is_alive.return_value=False
                job.return_value.snapshot.return_value={'id':'a'*32,'errors':{},'scores':{'metricx':{'Model':[0,0]}}}
                exp.run()
                self.assertEqual(send.call_count,12)
                req=build_request(*send.call_args_list[0].args[:5])
                self.assertNotIn('Сохранить',json.dumps(req,ensure_ascii=False))
                self.assertEqual(job.call_args_list[0].args[0].references,list(cases[0].references))
            path=exp.directory/'experiment.json'
            self.assertEqual(json.loads(path.read_text(encoding='utf8'))['index']['models'][0]['Индекс, %'],100)
            restored=Experiment.load(path,cfg)
            self.assertEqual(restored.complete_dataset(restored.cases[0]).references,list(cases[0].references))

    def test_ref_alignment_and_metricx_switch(self):
        for bad in [ROWS+[ROWS[1]],ROWS+[['x','Hi','','Selam']]]:
            with self.assertRaises(ValueError):
                parallel_cases('test.docx',table_docx(bad),PAIRS,['metricx'])
        d=scored_table('x.csv',b'id,source,reference,Model\nA,save,ref,result\n','en','ru')
        with tempfile.TemporaryDirectory() as directory:
            rows=records(d)
            self.assertEqual(rows[0]['reference'],'ref')
            self.assertEqual(rows[0]['hypothesis'],'result')
            self.assertNotIn('--qe',prepare_metricx(read_config(),rows,Path(directory))[0])
            d.references=None
            self.assertIn('--qe',prepare_metricx(read_config(),records(d),Path(directory))[0])

    def test_equal_direction_weight_and_missing_scores(self):
        from benchmark.experiment import SourceCase
        cases=[SourceCase('ru-en','ru','en',('a',),references=('b',),segment_ids=('1',)),
               SourceCase('en-ru','en','ru',('c','d'),references=('e','f'),segment_ids=('2','3'))]
        runs={'ru-en':{'scores':{'metricx':{'A':[3],'B':[1]}}},
              'en-ru':{'scores':{'metricx':{'A':[4,4]}}}}
        a,b=report(cases,['A','B'],runs)['models']
        self.assertAlmostEqual(a['Индекс, %'],100-4*(12.5**0.5))
        self.assertIsNone(b['Индекс, %'])
        self.assertEqual(b['Охват'],'1/2')

    def test_docx_ui(self):
        with tempfile.TemporaryDirectory() as folder, patch('benchmark.connections.ROOT',Path(folder)):
            app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/'app.py')).run(timeout=30)
            app.toggle(key='reference_mode').set_value(True).run()
            self.assertEqual(app.multiselect(key='ref_metrics').value, ['MetricX — меньше лучше'])
            app.radio(key='workflow').set_value('Получить переводы от моделей').run()
            app.file_uploader(key='parallel_corpus').upload('corpus.docx',table_docx(ROWS)).run()
            self.assertFalse(app.exception)
            self.assertFalse(app.error)
            self.assertEqual(app.text_area(key='generation_instruction').value,PROMPT)
            self.assertTrue(any('Сегментов на направление' in c.value for c in app.caption))
