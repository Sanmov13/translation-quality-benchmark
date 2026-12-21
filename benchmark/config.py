import os
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read_config():
    config = tomllib.loads((ROOT / 'config.toml').read_text(encoding='utf-8'))
    for key, path in config['storage'].items():
        resolved = (ROOT / path).resolve()
        if not resolved.is_relative_to(ROOT):
            raise ValueError(f'storage.{key} должен находиться внутри папки проекта')
        resolved.mkdir(parents=True, exist_ok=True)
        config['storage'][key] = str(resolved)
    return config


def environment(config):
    env = {k:v for k,v in os.environ.items() if not k.upper().startswith('BENCHMARK_KEY_')}
    runtime = Path(config['storage']['runtime'])
    for name, subdir in [('HF_DATASETS_CACHE', 'datasets'), ('HF_MODULES_CACHE', 'modules'), ('TMP', 'tmp'), ('TEMP', 'tmp')]:
        path = runtime / subdir
        path.mkdir(exist_ok=True)
        env[name] = str(path)
    env.update(PYTHONUTF8='1', PYTHONIOENCODING='utf-8', PYTHONUNBUFFERED='1', HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', HF_DATASETS_OFFLINE='1', CUDA_VISIBLE_DEVICES='')
    return env
