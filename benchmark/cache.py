import hashlib
import json
import subprocess
from pathlib import Path

from .config import ROOT, environment


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()


def identity(metric, config):
    cfg = config[metric]
    if not Path(cfg['python']).is_file() or not Path(cfg['cwd']).is_dir():
        raise ValueError(f'{metric}: Python или рабочая папка отсутствуют. Исправьте config.toml.')
    code = "import json,importlib.metadata as m;from huggingface_hub import try_to_load_from_cache;from pathlib import Path;"
    packages = ['unbabel-comet', 'torch', 'transformers', 'pytorch-lightning'] if metric == 'comet' else ['torch', 'transformers', 'datasets', 'numpy', 'protobuf', 'pyarrow', 'fsspec', 'pandas']
    code += f"p=try_to_load_from_cache({cfg['model']!r},'config.json' if {metric!r}=='metricx' else 'hparams.yaml');"
    code += f"print(json.dumps({{'packages':{{x:m.version(x) for x in {packages!r}}},'model_path':str(p)}}))"
    result = subprocess.run([cfg['python'], '-c', code], cwd=cfg['cwd'], env=environment(config), capture_output=True, text=True, encoding='utf-8', timeout=60)
    if result.returncode:
        raise RuntimeError(f'Не удалось проверить окружение {metric}: {result.stderr}')
    metadata = json.loads(result.stdout)
    if cfg['revision'] not in metadata['model_path']:
        raise ValueError(f'{metric}: ревизия локальной модели отличается от config.toml или модель отсутствует. Укажите фактическую ревизию кэша.')
    files = [ROOT / 'scripts/comet_worker.py'] if metric == 'comet' else [Path(cfg['cwd']) / 'metricx24/predict.py', Path(cfg['cwd']) / 'metricx24/models.py']
    metadata['code'] = [hashlib.sha256(p.read_bytes()).hexdigest() for p in files]
    if metric == 'metricx':
        # The command resolves tokenizer main too; include its actual cached revision.
        token_code = f"from huggingface_hub import try_to_load_from_cache;print(try_to_load_from_cache({cfg['tokenizer']!r},'config.json'))"
        token = subprocess.run([cfg['python'], '-c', token_code], env=environment(config), capture_output=True, text=True, encoding='utf-8', timeout=60, check=True)
        metadata['tokenizer_path'] = token.stdout.strip()
    return {'metric': metric, 'config': cfg, 'environment': metadata, 'contract': 1}


class Cache:
    def __init__(self, path):
        self.path = Path(path)

    def key(self, identity, sources, translations, language_pair=('ru', 'en')):
        return digest({'identity': identity, 'sources': sources, 'translations': translations, 'language_pair': language_pair})

    def get(self, key, count):
        import math
        try:
            values = json.loads((self.path / f'{key}.json').read_text(encoding='utf-8'))['scores']
            if len(values) == count and all(type(v) in (int, float) and math.isfinite(v) for v in values):
                return values
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return None

    def put(self, key, scores):
        target = self.path / f'{key}.json'
        temporary = target.with_suffix('.tmp')
        temporary.write_text(json.dumps({'scores': scores}, allow_nan=False), encoding='utf-8')
        temporary.replace(target)
