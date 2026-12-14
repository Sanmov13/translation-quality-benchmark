"""Real acceptance checks. No substitute or simulated metric results."""
import copy
import csv
import io
import json
import math
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from openpyxl import Workbook, load_workbook
from benchmark.config import ROOT, environment, read_config
from benchmark.export import csv_bytes, xlsx_bytes
from benchmark.inputs import Dataset, from_table, from_txt
from benchmark.integrations import prepare_metricx, read_result, records
from benchmark.results import comparison, segment_rows, summary
from benchmark.runner import Job

config = read_config()
directory = ROOT / 'validation'
directory.mkdir(exist_ok=True)
dataset = Dataset(['Сохранить', 'Ошибка %1.\\nПовторите попытку.', '', 'Platform', 'Введите число 42 перед сохранением документа.'], {'A': ['Save', 'Error %1.\\nTry again.', '', 'Platform', 'Enter number 42 before saving the document.'], 'B': ['Save', 'Error %1.\\nRetry.', '', 'Platform', 'Enter 43 before saving the document.']})

def announce(message):
    print(message, flush=True)


def evaluate(data, metrics, cfg=None):
    job = Job(data, metrics, cfg)
    job.run()
    return job


announce('1. TXT/CSV/XLSX: five segments, two models, blank rows, whitespace, literal \\n, %1')
assert from_txt('  Сохранить  \n'.encode(), [('A.txt', b'  Save  \n')]).sources == ['  Сохранить  ']
for name, texts in [('source', dataset.sources), *dataset.translations.items()]:
    (directory/f'{name}.txt').write_text('\n'.join(texts)+'\n', encoding='utf-8')
loaded = from_txt((directory/'source.txt').read_bytes(), [(f'{n}.txt', (directory/f'{n}.txt').read_bytes()) for n in dataset.translations])
assert loaded == dataset
rows = [{'source': s, **{n: t[i] for n,t in dataset.translations.items()}} for i,s in enumerate(dataset.sources)]
(directory/'input.csv').write_bytes(csv_bytes(rows))
(directory/'input.xlsx').write_bytes(xlsx_bytes({'Данные': rows}))
for ext in ('csv','xlsx'):
    assert from_table('input.'+ext, (directory/('input.'+ext)).read_bytes()) == dataset

announce('2. Real sequential COMET and MetricX through application runner')
job = evaluate(dataset, ['comet','metricx'])
state = job.snapshot()
assert not state['errors'], state['errors']
events = state['events']
if any(e['action']=='process_start' and e['metric']=='metricx' for e in events):
    comet_exit = next(e['time'] for e in events if e['metric']=='comet' and e['action']=='process_exit')
    metricx_start = next(e['time'] for e in events if e['metric']=='metricx' and e['action']=='process_start')
    assert comet_exit < metricx_start

announce('3. Direct comet-score CLI comparison: segment scores and system means')
command = [str(Path(config['comet']['python']).parent/'comet-score.exe'), '-s', str(directory/'source.txt'), '-t', str(directory/'A.txt'), str(directory/'B.txt'), '--model', config['comet']['model'], '--gpus','0','--batch_size','1','--to_json',str(directory/'comet_cli.json')]
with (directory/'comet_cli.log').open('w',encoding='utf-8') as log:
    result = subprocess.run(command, env=environment(config), cwd=config['comet']['cwd'], stdout=log, stderr=subprocess.STDOUT)
assert result.returncode == 0
direct = json.loads((directory/'comet_cli.json').read_text(encoding='utf-8'))
for key, values in direct.items():
    name = Path(key).stem
    expected = state['scores']['comet'][name]
    assert len(values)==dataset.count
    for i,value in enumerate(values):
        assert value['src']==dataset.sources[i] and value['mt']==dataset.translations[name][i]
        assert math.isclose(value['COMET'], expected[i], abs_tol=1e-6)
    mean = sum(expected)/len(expected)
    assert math.isclose(mean, sum(v['COMET'] for v in values)/len(values), abs_tol=1e-6)

announce('4. Direct MetricX command comparison: all models in one JSONL')
command, output = prepare_metricx(config, records(dataset), directory)
with (directory/'metricx_cli.log').open('w',encoding='utf-8') as log:
    result = subprocess.run(command, env=environment(config), cwd=config['metricx']['cwd'], stdout=log, stderr=subprocess.STDOUT)
assert result.returncode==0
values = read_result('metricx', output, records(dataset))
assert values == [v for name in dataset.translations for v in state['scores']['metricx'][name]]

announce('5. Cache reuse: no metric subprocesses')
cached = evaluate(dataset, ['comet','metricx']).snapshot()
assert not cached['errors'] and cached['scores']==state['scores']
assert not any(e['action']=='process_start' for e in cached['events'])

announce('6. Changed one segment: corresponding model recalculated, other model cached')
changed = copy.deepcopy(dataset)
changed.translations['B'][-1] = 'Enter 42 before saving the document.'
updated = evaluate(changed, ['comet','metricx']).snapshot()
assert not updated['errors'], updated['errors']
for metric in ('comet','metricx'):
    assert updated['origins'][metric]['A']=='Из кэша'
    assert updated['origins'][metric]['B']=='Рассчитано заново'

announce('7. Failure of second metric retains completed COMET scores')
bad = copy.deepcopy(config)
bad['metricx']['python'] = str(directory/'absent_python.exe')
failed = evaluate(dataset, ['comet','metricx'], bad).snapshot()
assert 'metricx' in failed['errors'] and failed['scores']['comet']==state['scores']['comet']

announce('8. Real cancellation and concurrent-run lock')
cancel_data = copy.deepcopy(dataset)
cancel_data.translations['A'][0] = 'Save this document.'
cancel_job = Job(cancel_data, ['comet']).start()
deadline = time.monotonic()+60
while not any(e['action']=='process_start' for e in cancel_job.snapshot()['events']):
    assert time.monotonic()<deadline and not cancel_job.snapshot()['finished']
    time.sleep(0.1)
concurrent = evaluate(dataset, ['metricx']).snapshot()
assert 'execution' in concurrent['errors']
cancel_job.cancel.set()
cancel_job.thread.join(30)
cancelled = cancel_job.snapshot()
assert cancelled['finished'] and cancelled['status']=='Отменено' and not cancelled['scores']

announce('9. CSV/XLSX round trip of real scores and full comparison results')
tables = {'Итоги': summary(dataset,state['scores']), 'Сегменты': segment_rows(dataset,state['scores']), 'Сравнение': [r for m in state['scores'] for r in comparison(dataset,state['scores'],'A','B',m)[1]]}
for title, content in tables.items():
    raw = csv_bytes(content)
    (directory/f'{title}.csv').write_bytes(raw)
    decoded = list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))))
    assert len(decoded)==len(content)
    for a,b in zip(decoded,content):
        for key,value in b.items():
            assert a[key]==str(value)
raw = xlsx_bytes(tables)
(directory/'Результаты.xlsx').write_bytes(raw)
workbook=load_workbook(io.BytesIO(raw))
for title, content in tables.items():
    values=list(workbook[title].values)
    assert len(values)==len(content)+1
    for row, expected in zip(values[1:],content):
        for a,b in zip(row,expected.values()):
            if isinstance(b,float):
                assert math.isclose(a,b,abs_tol=1e-12)
            else:
                assert ('' if a is None else a)==b
report={'status':'passed','segments':dataset.count,'models':list(dataset.translations),'real_run_id':job.id,'sequential_events':events,'checks':['TXT','CSV','XLSX','COMET CLI agreement','MetricX CLI agreement','sequential processes','cache reuse','cache invalidation','partial result preservation','real cancellation','concurrent-run lock','CSV export','XLSX export']}
(directory/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
announce('ALL REAL ACCEPTANCE CHECKS PASSED')
