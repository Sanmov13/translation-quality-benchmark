"""Trusted and untrusted local TLS fixtures, not external model calls."""
import shutil
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from http.server import ThreadingHTTPServer
from unittest.mock import patch

from benchmark.connections import Connection
from benchmark.translation_api import translate,GenerationSettings,TranslationError,TranslationCancelled
from test_translation_api import Handler


class HttpsTests(unittest.TestCase):
    def test_certificate_verification_and_https_cancellation(self):
        executable = shutil.which('openssl')
        if not executable and shutil.which('git'):
            candidate=Path(shutil.which('git')).parents[1]/'usr/bin/openssl.exe'
            if candidate.is_file():
                executable=str(candidate)
        if not executable:
            self.skipTest('OpenSSL is needed to generate a local test certificate')
        with tempfile.TemporaryDirectory() as directory:
            cert,key=Path(directory)/'cert.pem',Path(directory)/'key.pem'
            subprocess.run([executable,'req','-x509','-newkey','rsa:2048','-nodes','-keyout',str(key),'-out',str(cert),'-days','1','-subj','/CN=localhost','-addext','subjectAltName=IP:127.0.0.1'],capture_output=True,check=True)
            server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
            context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert,key)
            server.socket=context.wrap_socket(server.socket,server_side=True)
            server.base=f'https://127.0.0.1:{server.server_port}'
            server.calls,server.fail=[],False
            worker=threading.Thread(target=server.serve_forever,daemon=True)
            worker.start()
            connection=Connection('tls','TLS fixture','chat',server.base+'/ok','fixture',auth='none')
            try:
                with self.assertRaises(TranslationError):
                    translate(connection,'source','en','ru',GenerationSettings('Translate'),threading.Event())
                trusted=ssl.create_default_context(cafile=str(cert))
                with patch('benchmark.translation_api.ssl.create_default_context',return_value=trusted):
                    self.assertEqual(translate(connection,' source ','en','ru',GenerationSettings('Translate'),threading.Event())['text'],' source ')
                    slow=Connection('tls','TLS fixture','chat',server.base+'/slow','fixture',auth='none')
                    cancel=threading.Event()
                    outcome=[]
                    def call():
                        try:
                            translate(slow,'source','en','ru',GenerationSettings('Translate',timeout=10),cancel)
                        except TranslationCancelled:
                            outcome.append('cancelled')
                    count=len(server.calls)
                    request=threading.Thread(target=call)
                    request.start()
                    deadline=time.monotonic()+3
                    while len(server.calls)==count and time.monotonic()<deadline:
                        time.sleep(0.01)
                    cancel.set()
                    request.join(1)
                    self.assertFalse(request.is_alive())
                    self.assertEqual(outcome,['cancelled'])
            finally:
                server.shutdown()
                server.server_close()
                worker.join()
