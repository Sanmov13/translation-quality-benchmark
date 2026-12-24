"""Verify that Git publication excludes local data without excluding app code."""
import shutil
import subprocess
import unittest
from pathlib import Path


class PublicationRulesTest(unittest.TestCase):
    def test_private_artifacts_ignored_and_source_allowed(self):
        root = Path(__file__).resolve().parents[1]
        if not shutil.which('git') or not (root/'.git').exists():
            self.skipTest('This policy check requires a Git checkout')
        private = [
            '.env', '.env.production', 'nested/service.env', 'nested/.env.local',
            '.venv/Lib/example.py', 'venv/Scripts/python.exe', 'env/data.txt',
            '.streamlit/secrets.toml', '.streamlit/secrets.backup.toml',
            '.secrets.yaml', '.credentials', 'secrets.yaml', 'id_ed25519',
            'config.toml', 'connections.json', '.ssh/id_rsa', '.aws/credentials',
            'private.pem', 'private.key', 'credential.pfx',
            'results/experiment.json', 'validation/report.json',
            'runtime/server.pid', 'cache/model.json', 'uploads/source.docx',
            'experiments/run/report.md', 'data/source.csv',
            'data/draft.xlsx', 'data/nested/corpus.xlsx', 'nested/data/corpus.xlsx',
            'source.txt', 'input.xlsx', 'translations.jsonl',
            'probe_comet.json', 'scripts/probe_comet.py',
            'translation-results-example.zip',
        ]
        source = [
            'app.py', 'benchmark/translation_api.py', 'README.md',
            'TRANSLATION_GUIDE.md', 'config.example.toml',
            '.streamlit/config.toml', 'requirements.txt', 'requirements-lock.txt',
            'tests/unit_fixture.py', 'scripts/validate.py',
            'data/corpus.xlsx',
        ]
        result = subprocess.run(
            ['git', '-c', 'safe.directory='+root.as_posix(),
             'check-ignore', '--no-index', '--stdin'],
            cwd=root, input=('\n'.join(private+source)+'\n').encode('utf-8'),
            capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8',errors='replace'))
        ignored = set(result.stdout.decode('utf-8').splitlines())
        self.assertTrue(set(private).issubset(ignored), set(private)-ignored)
        self.assertFalse(set(source)&ignored, set(source)&ignored)
