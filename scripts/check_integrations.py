import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from benchmark.config import read_config, environment
from benchmark.inputs import Dataset
from benchmark.integrations import records, prepare_comet, prepare_metricx, read_result

config = read_config()
directory = Path(config['storage']['runtime']) / 'integration_check'
directory.mkdir(exist_ok=True)
data = Dataset(['Сохранить', 'Ошибка %1.\\nПовторите попытку.'], {'A': ['Save', 'Error %1.\\nTry again.'], 'B': ['Save', 'Error %1.\\nRetry.']})
metric = sys.argv[1]
rows = records(data)
prepare = prepare_comet if metric == 'comet' else prepare_metricx
command, output = prepare(config, rows, directory)
with (directory / f'{metric}.log').open('w', encoding='utf-8') as log:
    result = subprocess.run(command, cwd=config[metric]['cwd'], env=environment(config), stdout=log, stderr=subprocess.STDOUT)
assert result.returncode == 0, result.returncode
scores = read_result(metric, output, rows)
print(json.dumps({'metric': metric, 'scores': scores}, ensure_ascii=False))
