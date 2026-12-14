"""Local HTTP fixtures + REAL QE. No real translation model is claimed."""
import json
import sys
import threading
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from benchmark.connections import Connection
from benchmark.experiment import Experiment,SourceCase
from benchmark.translation_api import GenerationSettings
from benchmark.config import read_config

sources=['Сохранить','Ошибка %1.\\nПовторите попытку.','','Platform','Введите число 42.']
translations=['Save','Error %1.\\nTry again.','','Platform','Enter number 42.']


class Fixture(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_POST(self):
        raw=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        source=raw['input'] if 'input' in raw else raw['messages'][-1]['content']
        text=translations[sources.index(source)]
        if 'input' in raw:
            payload={'status':'completed','model':'local-contract-fixture','output':[{'type':'message','role':'assistant','status':'completed','content':[{'type':'output_text','text':text}]}]}
        else:
            payload={'model':'local-contract-fixture','choices':[{'finish_reason':'stop','message':{'role':'assistant','content':text}}]}
        body=json.dumps(payload,ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        self.wfile.write(body)


server=ThreadingHTTPServer(('127.0.0.1',0),Fixture)
thread=threading.Thread(target=server.serve_forever,daemon=True)
thread.start()
try:
    url=f'http://127.0.0.1:{server.server_port}/'
    connections=[Connection('chat','HTTP fixture: Chat','chat',url,'fixture',auth='none'),Connection('responses','HTTP fixture: Responses','responses',url,'fixture',auth='none')]
    case=SourceCase('ru->en','ru','en',tuple(sources),'local fixture')
    directory=ROOT/'validation/generation_pipeline'
    directory.mkdir(parents=True,exist_ok=True)
    config=read_config()
    config['storage']['results']=str(directory/'results')
    Path(config['storage']['results']).mkdir(exist_ok=True)
    experiment=Experiment([case],connections,GenerationSettings('Translate {source_language} to {target_language}'),['comet','metricx'],config=config)
    print('Testing local HTTP adapters and REAL sequential COMET/MetricX scoring.',flush=True)
    experiment.run()
    state=experiment.snapshot()
    assert state['status']=='Завершено',state
    assert experiment.complete_dataset(case).sources==sources
    assert all(values==translations for values in experiment.complete_dataset(case).translations.values())
    evaluation=state['evaluations'][case.id]
    assert not evaluation['errors'] and set(evaluation['scores'])=={'comet','metricx'}
    assert all(len(values)==5 for names in evaluation['scores'].values() for values in names.values())
    starts={e['metric']:e['time'] for e in evaluation['events'] if e['action']=='process_start'}
    exits={e['metric']:e['time'] for e in evaluation['events'] if e['action']=='process_exit'}
    if 'metricx' in starts and 'comet' in exits:
        assert exits['comet']<starts['metricx']
    report={'status':'passed','translation_provider':'LOCAL HTTP CONTRACT FIXTURES, NOT AI MODELS','real_metrics':['comet','metricx'],'segments':5,'experiment_id':experiment.id,'scores':evaluation['scores'],'origins':evaluation['origins']}
    (directory/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print('Pipeline check passed. Translation providers were local fixtures; QE scores are real.',flush=True)
finally:
    server.shutdown()
    server.server_close()
    thread.join()
