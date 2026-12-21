import json
import math
from pathlib import Path

from .config import ROOT


def records(dataset, names=None):
    return [{'source': src, 'hypothesis': dataset.translations[name][i], 'reference': dataset.references[i] if dataset.references is not None else '', 'model_id': name, 'segment_id': i + 1}
            for name in (names if names is not None else dataset.translations) for i, src in enumerate(dataset.sources)]


def prepare_comet(config, rows, directory):
    source, output = directory / 'comet_input.json', directory / 'comet_output.json'
    source.write_text(json.dumps(rows, ensure_ascii=False), encoding='utf-8')
    cfg = config['comet']
    command = [cfg['python'], str(ROOT / 'scripts/comet_worker.py'), '--input', str(source), '--output', str(output), '--model', cfg['model'], '--revision', cfg['revision'], '--batch-size', str(cfg['batch_size'])]
    return command, output


def prepare_metricx(config, rows, directory):
    source, output = directory / 'metricx_input.jsonl', directory / 'metricx_output.jsonl'
    source.write_text(''.join(json.dumps(r, ensure_ascii=False)+'\n' for r in rows), encoding='utf-8')
    cfg = config['metricx']
    command = [cfg['python'], '-m', 'metricx24.predict', '--tokenizer', cfg['tokenizer'], '--model_name_or_path', cfg['model'], '--max_input_length', str(cfg['max_input_length']), '--batch_size', str(cfg['batch_size']), '--input_file', str(source), '--output_file', str(output), '--qe']
    if rows[0]['reference']:
        command.remove('--qe')
    return command, output


def read_result(metric, output, expected):
    if not output.is_file():
        raise ValueError('Процесс не создал выходной файл. Проверьте журнал запуска.')
    if metric == 'comet':
        raw = json.loads(output.read_text(encoding='utf-8'))
        actual, scores = raw['records'], raw['scores']
        if not math.isfinite(raw['system_score']) or not math.isclose(raw['system_score'], sum(scores)/len(scores), abs_tol=1e-6):
            raise ValueError('Общая оценка COMET не соответствует сегментам')
    else:
        actual = [json.loads(line) for line in output.read_text(encoding='utf-8').splitlines()]
        scores = [r['prediction'] for r in actual]
    if len(actual) != len(expected) or len(scores) != len(expected):
        raise ValueError(f'Получено {len(scores)} оценок вместо {len(expected)}. Неполный результат не принят.')
    for received, wanted, score in zip(actual, expected, scores):
        if any(received.get(key) != value for key, value in wanted.items()):
            raise ValueError('Нарушено соответствие результата модели, сегменту или тексту')
        if isinstance(score, bool) or not isinstance(score, (float, int)) or not math.isfinite(score):
            raise ValueError('Оценка не является конечным числом')
    return [float(v) for v in scores]
