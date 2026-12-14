"""Real CPU smoke check: DOCX input, English -> German, both metrics."""
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT/'tests'))
from docx_factory import paragraphs_docx, table_docx
from benchmark.docx import from_docx, from_docx_table
from benchmark.runner import Job
from benchmark.results import summary, segment_rows
from benchmark.export import xlsx_bytes, csv_bytes
from openpyxl import load_workbook

directory = ROOT/'validation/languages_docx'
directory.mkdir(exist_ok=True)
sources = ['Save', 'Error %1.\\nTry again.', '', 'The document has been saved.', 'Enter 42 before saving.']
translations = {'A': ['Speichern', 'Fehler %1.\\nVersuchen Sie es erneut.', '', 'Das Dokument wurde gespeichert.', 'Geben Sie vor dem Speichern 42 ein.'], 'B': ['Speichern', 'Fehler %1.\\nErneut versuchen.', '', 'Das Dokument ist gespeichert.', 'Geben Sie vor dem Speichern 43 ein.']}
for name, texts in [('source', sources), *translations.items()]:
    (directory/f'{name}.docx').write_bytes(paragraphs_docx(texts))
dataset = from_docx((directory/'source.docx').read_bytes(), [(f'{name}.docx', (directory/f'{name}.docx').read_bytes()) for name in translations])
rows = [('source','A','B'), *zip(sources,translations['A'],translations['B'])]
(directory/'table.docx').write_bytes(table_docx(rows))
assert from_docx_table((directory/'table.docx').read_bytes()) == dataset
dataset.source_language, dataset.target_language = 'en', 'de'
print('DOCX parsed losslessly; starting real English -> German COMET and MetricX.', flush=True)
job = Job(dataset, ['comet','metricx'])
job.run()
state = job.snapshot()
assert not state['errors'], state['errors']
assert all(len(values)==5 for names in state['scores'].values() for values in names.values())
persisted = json.loads((ROOT/'results'/f'{job.id}.json').read_text(encoding='utf-8'))
assert persisted['dataset']['source_language']=='en' and persisted['dataset']['target_language']=='de'
cached = Job(dataset, ['comet','metricx'])
cached.run()
assert cached.snapshot()['scores']==state['scores']
assert not any(e['action']=='process_start' for e in cached.snapshot()['events'])
tables={'Итоги':summary(dataset,state['scores']),'Сегменты':segment_rows(dataset,state['scores'])}
for name, data in tables.items():
    (directory/f'{name}.csv').write_bytes(csv_bytes(data))
raw=xlsx_bytes(tables)
(directory/'Результаты.xlsx').write_bytes(raw)
workbook=load_workbook(io.BytesIO(raw))
header=list(next(workbook['Сегменты'].values))
first=list(workbook['Сегменты'].values)[1]
assert first[header.index('Язык оригинала')]=='Английский (en)'
assert first[header.index('Язык перевода')]=='Немецкий (de)'
report={'status':'passed','source_language':'en','target_language':'de','segments':5,'models':list(translations),'run_id':job.id,'scores':state['scores'],'checks':['DOCX paragraphs','DOCX table','real COMET','real MetricX','language persistence','cache reuse','language export']}
(directory/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print('Real DOCX/language checks passed.', flush=True)
