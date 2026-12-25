"""Local HTTP contract tests; the server is a fixture, not an AI model."""
import json
import http.client
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import socket
import ssl
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from benchmark.connections import Connection, HF_CHAT_URL, load_connections, save_connections
from benchmark.translation_api import GenerationSettings, build_request, translate, parse_response, test_connection, TranslationError, TranslationCancelled
from benchmark.experiment import SourceCase, Experiment
from benchmark.config import read_config


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    def handle(self):
        try:
            super().handle()
        except ConnectionError:
            pass  # Expected when timeout/cancellation tests close the fixture socket.
    def log_message(self, *args):
        pass

    def do_POST(self):
        raw = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.calls.append((self.path,raw,dict(self.headers)))
        if self.path == '/slow':
            self.send_response(200)
            self.send_header('Content-Length','100')
            self.end_headers()
            time.sleep(2)
            return
        if self.path == '/heartbeat':
            self.send_response(200)
            self.send_header('Content-Length','100')
            self.end_headers()
            for _ in range(100):
                try:
                    self.wfile.write(b'x')
                    self.wfile.flush()
                except OSError:
                    return
                time.sleep(0.1)
            return
        if self.path.startswith('/status/'):
            status = int(self.path.rsplit('/',1)[1])
            self.send_response(status)
            self.send_header('Location',self.server.base+'/trap')
            body = json.dumps({'error':{'message':'Rejected TEST_KEY_NOT_REAL'}}).encode()
        elif self.path == '/bad-json':
            self.send_response(200)
            body = b'<html>not json</html>'
        else:
            if 'messages' in raw:
                source = raw['messages'][-1]['content']
            elif 'input' in raw:
                source = raw['input']
            else:
                source = raw['prompt'].split('\n\n',2)[-1]
            if source == 'FAIL_ONCE' and self.server.fail:
                self.send_response(503)
                body = b'{"error":{"message":"temporary failure"}}'
            else:
                self.send_response(200)
                if 'instructions' in raw:
                    result = {'id':'response-fixture','model':'fixture','status':'completed','output':[{'type':'message','role':'assistant','status':'completed','content':[{'type':'output_text','text':source}]}], 'usage':{'input_tokens':2,'output_tokens':3,'total_tokens':5}}
                elif 'messages' in raw:
                    result = {'model':'fixture','choices':[{'finish_reason':'stop','message':{'role':'assistant','content':source}}],'usage':{'prompt_tokens':2,'completion_tokens':3,'total_tokens':5}}
                else:
                    result = {'choices':[{'finish_reason':'stop','text':source}]}
                body = json.dumps(result,ensure_ascii=False).encode()
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass


class ApiTests(unittest.TestCase):
    def test_transport_diagnostics_explain_failure_without_echoing_keys(self):
        secret = 'TEST_KEY_NOT_REAL'
        for failure in (socket.gaierror(11001,secret), ConnectionResetError(10054,secret),
                        ssl.SSLCertVerificationError(1,secret)):
            with patch('benchmark.translation_api.http.client.HTTPConnection.request',side_effect=failure):
                with self.assertRaises(TranslationError) as error:
                    translate(self.connection(),'source','en','ru',GenerationSettings('Translate'),threading.Event())
            message = str(error.exception)
            self.assertIn(type(failure).__name__,message)
            self.assertIn('соединение и отправка',message)
            self.assertIn('errno=',message)
            self.assertNotIn(secret,message)
            self.assertNotIn(secret,''.join(traceback.format_exception(error.exception)))
        with patch('benchmark.translation_api.http.client.HTTPConnection.getresponse',side_effect=http.client.RemoteDisconnected(secret)):
            with self.assertRaises(TranslationError) as error:
                translate(self.connection(),'source','en','ru',GenerationSettings('Translate'),threading.Event())
            self.assertIn('RemoteDisconnected',str(error.exception))
            self.assertIn('ожидание заголовков',str(error.exception))
            self.assertNotIn(secret,str(error.exception))
            self.assertNotIn(secret,''.join(traceback.format_exception(error.exception)))

    def test_timeout_and_cancel_tracebacks_do_not_echo_original_error(self):
        secret='TEST_KEY_NOT_REAL'
        cancel=threading.Event()
        with patch('benchmark.translation_api.http.client.HTTPConnection.request',side_effect=TimeoutError(secret)):
            with self.assertRaises(TranslationError) as error:
                translate(self.connection(),'source','en','ru',GenerationSettings('Translate'),cancel)
            self.assertNotIn(secret,''.join(traceback.format_exception(error.exception)))
        def interrupt(*args,**kwargs):
            cancel.set()
            raise ConnectionResetError(secret)
        with patch('benchmark.translation_api.http.client.HTTPConnection.request',side_effect=interrupt):
            with self.assertRaises(TranslationCancelled) as error:
                translate(self.connection(),'source','en','ru',GenerationSettings('Translate'),cancel)
            self.assertNotIn(secret,''.join(traceback.format_exception(error.exception)))

    def test_reasoning_disabled_in_requests_and_connection_probes(self):
        settings = GenerationSettings('Translate',max_tokens=128,disable_reasoning=True)
        source = '  data %1\\n\nnext line  '
        for protocol in ('hf','chat','responses'):
            connection = self.connection(protocol)
            default = build_request(connection,source,'en','ru',GenerationSettings('Translate'))
            self.assertNotIn('reasoning_effort',default)
            self.assertNotIn('reasoning',default)
            result = translate(connection,source,'en','ru',settings,threading.Event())
            self.assertEqual(result['text'],source)
            payload = self.server.calls[-1][1]
            if protocol=='responses':
                self.assertEqual(payload['reasoning'],{'effort':'none'})
            else:
                self.assertEqual(payload['reasoning_effort'],'none')
                self.assertEqual(payload['messages'][-1]['content'],source)
            self.assertNotIn('exclude',payload)
            test_connection(connection,settings)
            probe = self.server.calls[-1][1]
            self.assertEqual(probe.get('reasoning_effort'),'none' if protocol!='responses' else None)
            self.assertEqual(probe.get('reasoning'),{'effort':'none'} if protocol=='responses' else None)

    def test_reasoning_persistence_old_runs_and_unsupported_legacy(self):
        settings = GenerationSettings('Translate',disable_reasoning=True)
        case = SourceCase('en-ru','en','ru',('source',))
        connection = self.connection()
        with tempfile.TemporaryDirectory() as directory:
            config=read_config()
            config['storage']['results']=directory
            experiment=Experiment([case],[connection],settings,[],evaluate=False,config=config)
            experiment.run()
            path=experiment.directory/'experiment.json'
            document=json.loads(path.read_text(encoding='utf-8'))
            self.assertTrue(document['settings']['disable_reasoning'])
            self.assertTrue(Experiment.load(path,config).settings.disable_reasoning)
            document['settings'].pop('disable_reasoning')
            path.write_text(json.dumps(document),encoding='utf-8')
            self.assertFalse(Experiment.load(path,config).settings.disable_reasoning)
            before=len(self.server.calls)
            with self.assertRaises(ValueError):
                Experiment([case],[connection,self.connection('completions')],settings,[],evaluate=False,config=config)
            self.assertEqual(len(self.server.calls),before)
        with self.assertRaises(ValueError):
            build_request(self.connection('completions'),'source','en','ru',settings)
        with self.assertRaises(ValueError):
            GenerationSettings('Translate',disable_reasoning=1).validate()

    def test_six_requested_language_pairs_are_separate(self):
        pairs=['en->ru','ru->en','tr->en','en->tr','tr->ru','ru->tr']
        with tempfile.TemporaryDirectory() as directory:
            config=read_config()
            config['storage']['results']=directory
            cases=[SourceCase(pair,*pair.split('->'),('source '+pair.split('->')[0],)) for pair in pairs]
            connections=[self.connection('chat'),self.connection('responses')]
            experiment=Experiment(cases,connections,GenerationSettings('{source_language} to {target_language}'),[],evaluate=False,config=config)
            before=len(self.server.calls)
            experiment.run()
            self.assertEqual(experiment.snapshot()['status'],'Завершено')
            self.assertEqual(len(self.server.calls)-before,12)
            for case in cases:
                dataset=experiment.complete_dataset(case)
                self.assertEqual(dataset.source_language,case.source_language)
                self.assertEqual(dataset.target_language,case.target_language)
                self.assertEqual(set(dataset.translations),{'chat','responses'})
                self.assertTrue(all(values==list(case.sources) for values in dataset.translations.values()))

    def test_absolute_timeout_and_url_parameters(self):
        started=time.monotonic()
        with self.assertRaises(TranslationError) as error:
            translate(self.connection(path='/heartbeat'),'text','en','ru',GenerationSettings('Translate',timeout=1),threading.Event())
        self.assertIn('время ожидания',str(error.exception))
        self.assertLess(time.monotonic()-started,2)
        translate(self.connection(path='/ok?api-version=test'),'text','en','ru',GenerationSettings('Translate'),threading.Event())
        self.assertEqual(self.server.calls[-1][0],'/ok?api-version=test')

    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(('127.0.0.1',0),Handler)
        cls.server.base = f'http://127.0.0.1:{cls.server.server_port}'
        cls.server.calls,cls.server.fail = [],True
        cls.thread = threading.Thread(target=cls.server.serve_forever,daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def connection(self, protocol='chat', path='/ok', auth='bearer'):
        return Connection('id-'+protocol,protocol,protocol,self.server.base+path,'fixture',auth=auth,secret='TEST_KEY_NOT_REAL')

    def test_protocols_preserve_input_and_output(self):
        source = '  текст %1\\n\nещё строка  '
        settings = GenerationSettings('Инструкция {source_language} → {target_language}',temperature=None)
        for protocol in ('hf','chat','completions','responses'):
            connection = self.connection(protocol)
            request = build_request(connection,source,'ru','en',settings)
            self.assertNotIn('temperature',request)
            result = translate(connection,source,'ru','en',settings,threading.Event())
            self.assertEqual(result['text'],source)
            self.assertEqual(self.server.calls[-1][2]['Authorization'],'Bearer TEST_KEY_NOT_REAL')
            if protocol in ('hf','chat'):
                self.assertEqual(request['messages'][-1]['content'],source)
            if protocol=='responses':
                self.assertEqual(request['input'],source)
                self.assertFalse(request['store'])
                self.assertIn('max_output_tokens',request)
            if protocol=='completions':
                self.assertTrue(request['prompt'].endswith(source))

    def test_errors_are_not_translations_or_secret_leaks(self):
        for status in (400,401,403,404,429,500,503,307):
            with self.assertRaises(TranslationError) as error:
                translate(self.connection(path=f'/status/{status}'),'text','en','ru',GenerationSettings('Translate'),threading.Event())
            self.assertNotIn('TEST_KEY_NOT_REAL',str(error.exception))
            self.assertIn(str(status),str(error.exception))
        self.assertFalse(any(path=='/trap' for path,_,_ in self.server.calls))
        with self.assertRaises(TranslationError):
            translate(self.connection(path='/bad-json'),'text','en','ru',GenerationSettings('Translate'),threading.Event())
        with self.assertRaises(TranslationError):
            parse_response('chat',{'choices':[{'finish_reason':'length','message':{'content':'partial'}}]})
        with self.assertRaises(TranslationError):
            parse_response('responses',{'status':'incomplete','output':[]})
        with self.assertRaises(TranslationError):
            parse_response('responses',{'status':'completed','output':[{'type':'function_call'}]})

    def test_cancel_interrupts_active_http_read(self):
        cancel = threading.Event()
        outcome = []
        def work():
            try:
                translate(self.connection(path='/slow'),'text','en','ru',GenerationSettings('Translate',timeout=10),cancel)
            except TranslationCancelled:
                outcome.append('cancelled')
        count = len(self.server.calls)
        thread = threading.Thread(target=work)
        thread.start()
        deadline = time.monotonic()+3
        while len(self.server.calls)==count and time.monotonic()<deadline:
            time.sleep(0.01)
        cancel.set()
        thread.join(1)
        self.assertFalse(thread.is_alive())
        self.assertEqual(outcome,['cancelled'])

    def test_connection_files_and_auth_modes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'connections.json'
            connection = self.connection(auth='header')
            save_connections([connection],path)
            self.assertNotIn('TEST_KEY_NOT_REAL',path.read_text())
            self.assertEqual(load_connections(path)[0].secret,'')
        translate(self.connection(auth='header'),'source','en','ru',GenerationSettings('Translate'),threading.Event())
        self.assertEqual(self.server.calls[-1][2]['X-API-Key'],'TEST_KEY_NOT_REAL')
        translate(self.connection(auth='none'),'source','en','ru',GenerationSettings('Translate'),threading.Event())
        self.assertNotIn('Authorization',self.server.calls[-1][2])
        with self.assertRaises(ValueError):
            Connection('x','x','hf',HF_CHAT_URL,'model',auth='none').validate()
        with self.assertRaises(ValueError):
            Connection('x','x','chat','https://server/path?key=secret','model').validate(False)

    def test_retry_and_language_suite_without_fake_scores(self):
        with tempfile.TemporaryDirectory() as directory:
            config = read_config()
            config['storage']['results'] = directory
            cases = [SourceCase('en-ru','en','ru',('first','FAIL_ONCE')),SourceCase('tr-en','tr','en',('second',))]
            connection = self.connection()
            self.server.fail = True
            before = len(self.server.calls)
            experiment = Experiment(cases,[connection],GenerationSettings('Translate'),[],evaluate=False,config=config)
            experiment.run()
            self.assertEqual(len(self.server.calls)-before,3)
            self.assertEqual(experiment.snapshot()['status'],'Завершено с ошибками')
            self.assertIsNone(experiment.complete_dataset(cases[0]))
            self.assertEqual(experiment.complete_dataset(cases[1]).translations['chat'],['second'])
            self.assertEqual(experiment.snapshot()['evaluations'],{})
            self.server.fail = False
            experiment.retry([connection])
            experiment.thread.join(5)
            self.assertFalse(experiment.thread.is_alive())
            self.assertEqual(len(self.server.calls)-before,4)
            self.assertEqual(experiment.complete_dataset(cases[0]).translations['chat'],['first','FAIL_ONCE'])
            raw=(experiment.directory/'experiment.json').read_text(encoding='utf-8')
            self.assertNotIn('TEST_KEY_NOT_REAL',raw)
            self.assertEqual(experiment.snapshot()['status'],'Завершено')
            restored=Experiment.load(experiment.directory/'experiment.json',config)
            self.assertEqual(restored.complete_dataset(cases[0]).translations['chat'],['first','FAIL_ONCE'])
            self.assertEqual(restored.connections[0].secret,'')
            document=json.loads(raw)
            document['run']['finished']=False
            document['run']['records']['en-ru'][connection.id][1].update(status='pending',text=None)
            (experiment.directory/'experiment.json').write_text(json.dumps(document),encoding='utf-8')
            restored=Experiment.load(experiment.directory/'experiment.json',config)
            self.assertEqual(restored.snapshot()['status'],'Прервано в предыдущем сеансе')
            count=len(self.server.calls)
            restored.retry([connection])
            restored.thread.join(5)
            self.assertEqual(len(self.server.calls)-count,1)


if __name__=='__main__':
    unittest.main()
