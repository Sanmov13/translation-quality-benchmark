import copy
from dataclasses import asdict
import json
import threading
import time
import uuid
from pathlib import Path

from .cache import Cache, identity
from .config import read_config
from .integrations import records, prepare_comet, prepare_metricx, read_result
from .process import Cancelled, run_process
from .languages import validate_pair


class Job:
    def __init__(self, dataset, metrics, config=None):
        self.dataset = dataset.validate()
        self.metrics = [m for m in ('comet', 'metricx') if m in metrics]
        validate_pair(dataset.source_language, dataset.target_language, self.metrics)
        self.config = config or read_config()
        if dataset.references is not None and 'comet' in self.metrics:
            if 'comet_reference' not in self.config:
                raise ValueError('Добавьте раздел [comet_reference] из config.example.toml.')
            self.config = copy.deepcopy(self.config)
            self.config['comet'].update(self.config['comet_reference'])
        self.cancel = threading.Event()
        self.mutex = threading.Lock()
        self.id = uuid.uuid4().hex
        self.directory = Path(self.config['storage']['runtime']) / self.id
        self.directory.mkdir()
        self.state = {'id': self.id, 'status': 'Ожидание', 'active': None, 'done': 0, 'total': 0, 'eta': None, 'scores': {}, 'origins': {}, 'versions': {}, 'errors': {}, 'events': [], 'finished': False}
        self.thread = None

    def snapshot(self):
        with self.mutex:
            return copy.deepcopy(self.state)

    def update(self, **values):
        with self.mutex:
            self.state.update(values)

    def event(self, metric, action):
        with self.mutex:
            self.state['events'].append({'metric': metric, 'action': action, 'time': time.time()})

    def persist(self):
        state = self.snapshot()
        payload = {'dataset': asdict(self.dataset), 'run': state}
        if self.dataset.references is not None and 'metricx' in state['scores']:
            from .index import VERSION, mean_square, normalized
            payload['direction_index'] = {'formula': VERSION, 'values': {
                name:normalized(mean_square(values)) for name,values in state['scores']['metricx'].items()}}
        path = Path(self.config['storage']['results']) / f'{self.id}.json'
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False, indent=2), encoding='utf-8')
        temporary.replace(path)

    def start(self):
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
        return self

    def run(self):
        import msvcrt
        lock = None
        locked = False
        try:
            lock = (Path(self.config['storage']['runtime']) / 'metrics.lock').open('a+b')
            lock.seek(0)
            if not lock.read(1):
                lock.write(b'0')
                lock.flush()
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                locked = True
            except OSError:
                raise RuntimeError('Другой расчёт уже выполняется. Дождитесь завершения или отмените его.')
            cache = Cache(self.config['storage']['cache'])
            for metric in self.metrics:
                if self.cancel.is_set():
                    raise Cancelled()
                total = self.dataset.count * len(self.dataset.translations)
                self.update(active=metric, status='Проверка окружения и кэша', done=0, total=total, eta=None)
                try:
                    version = identity(metric, self.config)
                    with self.mutex:
                        self.state['versions'][metric] = version
                    if self.dataset.references is not None:
                        from .cache import digest
                        version['reference_digest'] = digest(self.dataset.references)
                    keys = {name: cache.key(version, self.dataset.sources, texts, (self.dataset.source_language, self.dataset.target_language)) for name, texts in self.dataset.translations.items()}
                    found = {name: cache.get(key, self.dataset.count) for name, key in keys.items()}
                    if metric=='metricx':
                        found={n:v if v and all(0<=x<=25 for x in v) else None for n,v in found.items()}
                    missing = [name for name, value in found.items() if value is None]
                    origins = {name: 'Рассчитано заново' if name in missing else 'Из кэша' for name in found}
                    if missing:
                        rows = records(self.dataset, missing)
                        prepare = prepare_comet if metric == 'comet' else prepare_metricx
                        command, output = prepare(self.config, rows, self.directory)
                        cached_count = (len(found) - len(missing)) * self.dataset.count
                        self.update(status='Загрузка модели / оценка на CPU', done=cached_count)
                        def progress(done, batches, elapsed):
                            count = min(len(rows), done * self.config[metric]['batch_size'])
                            eta = elapsed / count * (len(rows) - count) if count else None
                            self.update(status='Оценка на CPU', done=cached_count + count, eta=eta)
                        self.event(metric, 'process_start')
                        run_process(command, metric, self.config, self.directory, self.cancel, progress)
                        self.event(metric, 'process_exit')
                        if self.cancel.is_set():
                            raise Cancelled()
                        values = read_result(metric, output, rows)
                        if metric=='metricx' and any(not 0<=v<=25 for v in values):
                            raise ValueError('MetricX вне шкалы 0–25.')
                        for index, name in enumerate(missing):
                            found[name] = values[index*self.dataset.count:(index+1)*self.dataset.count]
                            cache.put(keys[name], found[name])
                    with self.mutex:
                        self.state['scores'][metric] = found
                        self.state['origins'][metric] = origins
                    self.event(metric, 'completed')
                    self.update(done=total, eta=0)
                    self.persist()
                except Cancelled:
                    raise
                except Exception as exc:
                    with self.mutex:
                        self.state['errors'][metric] = str(exc)
                    self.event(metric, 'failed')
                    self.persist()
            self.update(status='Завершено' if not self.snapshot()['errors'] else 'Завершено с ошибками')
        except Cancelled:
            self.update(status='Отменено')
        except Exception as exc:
            with self.mutex:
                self.state['errors']['execution'] = str(exc)
            self.update(status='Ошибка запуска')
        finally:
            if locked:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            if lock:
                lock.close()
            self.update(active=None, finished=True)
            self.persist()
