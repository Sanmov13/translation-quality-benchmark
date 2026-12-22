import tempfile
import unittest
import threading
from types import SimpleNamespace
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest
from benchmark.connections import load_connections
from benchmark.config import read_config
from test_translation_api import Handler


class GenerationUiTests(unittest.TestCase):
    def test_reasoning_toggle_is_explicit_and_persists_across_reruns(self):
        with tempfile.TemporaryDirectory() as directory,patch('benchmark.connections.ROOT',Path(directory)):
            app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/'app.py')).run(timeout=30)
            app.radio(key='workflow').set_value('Получить переводы от моделей').run()
            self.assertFalse(app.toggle(key='generation_disable_reasoning').value)
            app.toggle(key='generation_disable_reasoning').set_value(True).run()
            self.assertFalse(app.exception)
            app.number_input(key='generation_max_tokens').set_value(4096).run()
            self.assertTrue(app.toggle(key='generation_disable_reasoning').value)

    def test_credentials_have_one_session_value_and_are_not_saved(self):
        with tempfile.TemporaryDirectory() as directory,patch('benchmark.connections.ROOT',Path(directory)):
            app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/'app.py')).run(timeout=30)
            app.radio(key='workflow').set_value('Получить переводы от моделей').run()
            app.text_input(key='connection_name_new').set_value('Credential fixture')
            app.text_input(key='connection_url_new_chat').set_value('http://127.0.0.1:12345/api')
            app.text_input(key='connection_model_new').set_value('fixture')
            app.text_input(key='draft_api_key').set_value('TEST_FIRST_KEY_NOT_REAL')
            app.button(key='save_connection').click().run()
            self.assertFalse(app.exception)
            profile=load_connections(Path(directory)/'connections.json')[0]
            self.assertEqual(app.selectbox(key='connection_editor').value,profile.id)
            self.assertEqual(app.text_input(key='api_key_'+profile.id).value,'TEST_FIRST_KEY_NOT_REAL')
            app.text_input(key='api_key_'+profile.id).set_value('TEST_UPDATED_KEY_NOT_REAL').run()
            app.button(key='save_connection').click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.text_input(key='api_key_'+profile.id).value,'TEST_UPDATED_KEY_NOT_REAL')
            self.assertNotIn('TEST_UPDATED_KEY_NOT_REAL',(Path(directory)/'connections.json').read_text())
            app.text_input(key='connection_url_'+profile.id+'_chat').set_value('https://example.invalid/v1/chat/completions')
            app.button(key='save_connection').click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.text_input(key='api_key_'+profile.id).value,'')
            app.selectbox(key='connection_editor').select('new').run()
            self.assertEqual(app.text_input(key='draft_api_key').value,'')

    def test_user_flow_gets_translations_from_local_contract_server(self):
        server = ThreadingHTTPServer(('127.0.0.1',0),Handler)
        server.base = f'http://127.0.0.1:{server.server_port}'
        server.calls,server.fail = [],False
        thread = threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        upload = SimpleNamespace(name='original.txt',getvalue=lambda:b'  first %1\\n  \nsecond\n')
        def uploaded(*args,**kwargs):
            return upload if kwargs.get('key')=='generation_source_en' else None
        try:
            with tempfile.TemporaryDirectory() as directory:
                config=read_config()
                config['storage']['results']=str(Path(directory)/'results')
                Path(config['storage']['results']).mkdir()
                with patch('benchmark.connections.ROOT',Path(directory)),patch('streamlit.file_uploader',side_effect=uploaded),patch('benchmark.generation_ui.read_config',return_value=config),patch('benchmark.experiment.read_config',return_value=config):
                    self.run_user_flow(server,directory)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def run_user_flow(self,server,directory):
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1]/'app.py')).run(timeout=30)
        app.radio(key='workflow').set_value('Получить переводы от моделей').run()
        app.text_input(key='connection_name_new').set_value('Contract fixture')
        app.text_input(key='connection_url_new_chat').set_value(server.base+'/ok')
        app.text_input(key='connection_model_new').set_value('fixture')
        app.selectbox(key='connection_auth_new').select('none')
        app.button(key='save_connection').click().run()
        self.assertFalse(app.exception)
        profile=load_connections(Path(directory)/'connections.json')[0]
        app.multiselect(key='generation_pairs').set_value(['en->ru']).run()
        app.text_area(key='generation_instruction').set_value('Translate {source_language} to {target_language}').run()
        app.checkbox(key='evaluate_generated').uncheck().run()
        app.checkbox(key='generation_reviewed').check().run()
        app.button(key='test_connection_'+profile.id).click().run(timeout=30)
        self.assertFalse(app.exception)
        self.assertFalse(app.button(key='start_generation').disabled)
        app.toggle(key='generation_disable_reasoning').set_value(True).run()
        self.assertTrue(app.button(key='start_generation').disabled)
        app.button(key='test_connection_'+profile.id).click().run(timeout=30)
        self.assertFalse(app.exception)
        self.assertFalse(app.button(key='start_generation').disabled)
        app.button(key='start_generation').click().run(timeout=30)
        experiment=app.session_state['experiment']
        experiment.thread.join(10)
        app.run(timeout=30)
        self.assertFalse(app.exception)
        self.assertEqual(experiment.snapshot()['status'],'Завершено')
        self.assertEqual(experiment.complete_dataset(experiment.cases[0]).translations['Contract fixture'],['  first %1\\n  ','second'])
        self.assertTrue(experiment.settings.disable_reasoning)
        self.assertEqual(len(server.calls),4)  # Two probes (before/after toggle) and two segments.
        self.assertTrue(all(payload.get('reasoning_effort')=='none' for _,payload,_ in server.calls[1:]))
        self.assertTrue((experiment.directory/'experiment.json').exists())

    def test_empty_workflow_and_connection_lifecycle(self):
        with tempfile.TemporaryDirectory() as directory, patch('benchmark.connections.ROOT',Path(directory)):
            app = AppTest.from_file(str(Path(__file__).resolve().parents[1]/'app.py')).run(timeout=30)
            app.radio(key='workflow').set_value('Получить переводы от моделей').run()
            self.assertFalse(app.exception)
            self.assertEqual(app.multiselect(key='generation_pairs').value,['ru->en'])
            self.assertEqual(len(app.multiselect(key='generation_pairs').options),6)
            self.assertTrue(app.button(key='start_generation').disabled)
            app.text_input(key='connection_name_new').set_value('Test profile')
            app.text_input(key='connection_url_new_chat').set_value('http://127.0.0.1:12345/v1/chat/completions')
            app.text_input(key='connection_model_new').set_value('fixture-model')
            app.selectbox(key='connection_auth_new').select('none')
            app.button(key='save_connection').click().run()
            self.assertFalse(app.exception)
            profiles = load_connections(Path(directory)/'connections.json')
            self.assertEqual(len(profiles),1)
            self.assertEqual(profiles[0].name,'Test profile')
            self.assertTrue(app.button(key='start_generation').disabled)
            app.selectbox(key='connection_editor').select(profiles[0].id).run()
            self.assertFalse(app.exception)
            app.button(key='delete_connection').click().run()
            self.assertFalse(app.exception)
            self.assertEqual(load_connections(Path(directory)/'connections.json'),[])
            app.selectbox(key='api_category_new').select('Hugging Face').run()
            self.assertFalse(app.exception)
            self.assertEqual(app.selectbox(key='connection_auth_new').value,'bearer')
            self.assertIn('Сервис Hugging Face',[radio.label for radio in app.radio])
            app.radio(key='hf_service_new').set_value('Отдельный Inference Endpoint').run()
            self.assertFalse(app.exception)
            app.selectbox(key='api_category_new').select('Responses API').run()
            self.assertFalse(app.exception)
            self.assertIn('connection_url_new_responses',[element.key for element in app.text_input])
            app.radio(key='workflow').set_value('Оценить готовые переводы').run()
            self.assertFalse(app.exception)


if __name__=='__main__':
    unittest.main()
