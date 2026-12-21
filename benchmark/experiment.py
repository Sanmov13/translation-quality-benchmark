"""Sequential remote translation and local QE across language pairs."""
import copy
import json
import threading
import time
import uuid
import math
from dataclasses import dataclass, asdict
from .corpus import validate_refs
from .index import report
from pathlib import Path

from .config import read_config
from .inputs import Dataset
from .languages import validate_pair, language_label
from .runner import Job
from .translation_api import translate, TranslationCancelled
from .translation_api import GenerationSettings
from .translation_api import validate_reasoning_control
from .connections import Connection


@dataclass(frozen=True)
class SourceCase:
    id: str
    source_language: str
    target_language: str
    sources: tuple[str, ...]
    filename: str = ''
    references: tuple[str, ...] = ()
    segment_ids: tuple[str, ...] = ()

    def __post_init__(self):
        if self.references or self.segment_ids:
            validate_refs(self.sources,self.references,self.segment_ids)

    @property
    def label(self):
        return f'{language_label(self.source_language)} → {language_label(self.target_language)}'


class Experiment:
    @classmethod
    def load(cls, path, config=None):
        config = config or read_config()
        path = Path(path).resolve()
        root = (Path(config['storage']['results'])/'experiments').resolve()
        if not path.is_relative_to(root) or path.name!='experiment.json':
            raise ValueError('Открывать можно только сохранённые эксперименты из папки результатов.')
        try:
            raw = json.loads(path.read_text(encoding='utf-8'))
            if raw['version']!=1 or raw['id']!=path.parent.name or len(raw['id'])!=32 or any(c not in '0123456789abcdef' for c in raw['id']):
                raise ValueError('Неверная версия или идентификатор эксперимента.')
            obj = cls.__new__(cls)
            obj.id,obj.config,obj.directory = raw['id'],config,path.parent
            obj.cases = tuple(SourceCase(**{**case,'sources':tuple(case['sources']),
                'references':tuple(case.get('references',())), 'segment_ids':tuple(case.get('segment_ids',()))}) for case in raw['cases'])
            obj.connections = tuple(Connection(**{**item,'languages':tuple(item.get('languages',()))}) for item in raw['connections'])
            obj.settings = GenerationSettings(**raw['settings']).validate()
            if any(c.references for c in obj.cases) and (not all(c.references for c in obj.cases) or len({(c.source_language,c.target_language) for c in obj.cases})!=len(obj.cases)):
                raise ValueError('Некорректные идентификаторы направлений.')
            obj.metrics = tuple(raw['metrics'])
            if any(metric not in ('comet','metricx') for metric in obj.metrics):
                raise ValueError('Неизвестная метрика в сохранённом эксперименте.')
            obj.evaluate = raw['evaluate']
            if type(obj.evaluate) is not bool or not obj.cases or not obj.connections or len({case.id for case in obj.cases})!=len(obj.cases) or len({c.id for c in obj.connections})!=len(obj.connections) or len({c.name for c in obj.connections})!=len(obj.connections):
                raise ValueError('Некорректные наборы или подключения эксперимента.')
            saved = raw['run']
            obj.records,obj.evaluations = saved['records'],saved['evaluations']
            for connection in obj.connections:
                connection.validate(require_secret=False)
                if connection.secret:
                    raise ValueError('Файл эксперимента не должен содержать ключи подключения.')
            for case in obj.cases:
                validate_pair(case.source_language,case.target_language,obj.metrics)
                if not case.sources or any(not isinstance(text,str) for text in case.sources):
                    raise ValueError('Некорректные исходные сегменты.')
                for connection in obj.connections:
                    rows = obj.records[case.id][connection.id]
                    if len(rows)!=len(case.sources):
                        raise ValueError('Число сохранённых переводов не совпадает с исходными сегментами.')
                    for i,row in enumerate(rows):
                        if row['segment']!=i+1 or row['status'] not in ('ok','error','pending') or (row['status']=='ok' and (not isinstance(row['text'],str) or ((not row['text'] or row['text'].isspace()) and case.sources[i] and not case.sources[i].isspace()))):
                            raise ValueError('Нарушено соответствие сохранённых переводов сегментам.')
                evaluation = obj.evaluations.get(case.id)
                if evaluation:
                    if not isinstance(evaluation.get('id'),str) or len(evaluation['id'])!=32 or any(ch not in '0123456789abcdef' for ch in evaluation['id']):
                        raise ValueError('Некорректный идентификатор оценки.')
                    if any(name not in {c.name for c in obj.connections} for name in evaluation.get('evaluated_models', [])):
                        raise ValueError('Неизвестная модель в отчёте.')
                    for metric,names in evaluation['scores'].items():
                        if metric not in obj.metrics:
                            raise ValueError('Оценки не соответствуют выбранным метрикам.')
                        for name,values in names.items():
                            connection=next((c for c in obj.connections if c.name==name),None)
                            if connection is None or not all(row['status']=='ok' for row in obj.records[case.id][connection.id]) or len(values)!=len(case.sources) or any(type(value) not in (int,float) or not math.isfinite(value) for value in values):
                                raise ValueError('Сохранённая оценка неполна или не соответствует переводам.')
                    evaluation['finished'] = True
            obj.cancel,obj.mutex = threading.Event(),threading.Lock()
            obj.thread,obj.current_job = None,None
            obj.state = {key:saved[key] for key in ('status','finished','phase','active_pair','active_model','done','total','errors','eta','evaluation_progress')}
            obj.state['total'] = sum(len(case.sources)*len(obj.connections) for case in obj.cases)
            obj.state['done'] = sum(row['status']!='pending' for models in obj.records.values() for rows in models.values() for row in rows)
            if not obj.state['finished']:
                obj.state.update(status='Прервано в предыдущем сеансе',finished=True,active_model=None,eta=None,evaluation_progress=None)
            return obj
        except (OSError,ValueError,KeyError,TypeError,AttributeError,OverflowError,StopIteration) as exc:
            raise ValueError(f'Не удалось открыть эксперимент: {exc}') from exc

    def __init__(self, cases, connections, settings, metrics, evaluate=True, config=None):
        settings.validate()
        if not cases or not connections:
            raise ValueError('Добавьте исходные наборы и выберите модели.')
        if any(c.references for c in cases) and (not all(c.references for c in cases) or len({(c.source_language,c.target_language) for c in cases})!=len(cases)):
            raise ValueError('Для индекса нужны уникальные направления с эталонами.')
        if evaluate and not metrics:
            raise ValueError('Для оценки переводов выберите хотя бы одну метрику.')
        if len({c.id for c in cases}) != len(cases) or len({c.id for c in connections}) != len(connections) or len({c.name for c in connections}) != len(connections):
            raise ValueError('Наборы и модели должны иметь уникальные идентификаторы и названия.')
        for case in cases:
            validate_pair(case.source_language, case.target_language, metrics)
            if not case.sources or any(not isinstance(s,str) for s in case.sources):
                raise ValueError('Набор должен содержать исходные текстовые сегменты.')
        for connection in connections:
            connection.validate()
            validate_reasoning_control(connection, settings)
            if any(c.references for c in cases) and connection.name in ('id','reference'):
                raise ValueError('Названия id и reference зарезервированы в корпусе с эталонами.')
            if connection.languages:
                missing = {code for case in cases for code in (case.source_language,case.target_language)}-set(connection.languages)
                if missing:
                    raise ValueError(f'{connection.name}: в заданном покрытии модели нет языков '+', '.join(sorted(missing))+'. Измените направления или настройки модели.')
        self.id = uuid.uuid4().hex
        self.config = config or read_config()
        self.cases = tuple(cases)
        self.connections = tuple(connections)
        self.settings = settings
        self.metrics = tuple(metrics)
        self.evaluate = evaluate
        self.cancel = threading.Event()
        self.mutex = threading.Lock()
        self.thread = None
        self.directory = Path(self.config['storage']['results'])/'experiments'/self.id
        self.directory.mkdir(parents=True)
        self.records = {}
        for case in self.cases:
            self.records[case.id] = {connection.id: [{'segment':i+1,'status':'pending','text':None,'error':'','seconds':None,'usage':{},'response_model':None,'response_id':None} for i in range(len(case.sources))] for connection in self.connections}
        self.evaluations = {}
        self.current_job = None
        self.state = {'status':'Ожидание','finished':False,'phase':'generation','active_pair':None,'active_model':None,'done':0,'total':sum(len(case.sources)*len(connections) for case in cases),'errors':[],'eta':None,'evaluation_progress':None}

    def snapshot(self):
        with self.mutex:
            return copy.deepcopy({'id':self.id, **self.state, 'records':self.records, 'evaluations':self.evaluations})

    def update(self, **values):
        with self.mutex:
            self.state.update(values)

    def index_report(self, state):
        if self.evaluate and 'metricx' in self.metrics and state['finished']:
            return report(self.cases,[c.name for c in self.connections],state['evaluations'])
        return None

    def persist(self, final=False):
        raw = {'version':1,'id':self.id,'cases':[asdict(c) for c in self.cases], 'connections':[c.public() for c in self.connections], 'settings':self.settings.public(), 'metrics':list(self.metrics),'evaluate':self.evaluate,'run':self.snapshot()}
        raw['run']['finished'] = final
        raw['index'] = self.index_report(raw['run'])
        target = self.directory/'experiment.json'
        temporary = target.with_suffix('.tmp')
        temporary.write_text(json.dumps(raw, ensure_ascii=False, allow_nan=False, indent=2), encoding='utf-8')
        temporary.replace(target)

    def start(self):
        if self.thread and self.thread.is_alive():
            raise ValueError('Эксперимент уже выполняется.')
        self.cancel.clear()
        self.update(finished=False)
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
        return self

    def stop(self):
        self.cancel.set()
        if self.current_job:
            self.current_job.cancel.set()

    def complete_dataset(self, case):
        with self.mutex:
            translations = {connection.name:[row['text'] for row in self.records[case.id][connection.id]] for connection in self.connections if all(row['status']=='ok' for row in self.records[case.id][connection.id])}
        if not translations:
            return None
        return Dataset(list(case.sources),translations,case.source_language,case.target_language,list(case.references) or None,case.segment_ids).validate()

    def retry(self, connections):
        if not self.snapshot()['finished']:
            raise ValueError('Дождитесь окончания текущего запуска.')
        by_id = {c.id:c for c in connections}
        for previous in self.connections:
            current = by_id.get(previous.id)
            if current is None or current.public()!=previous.public():
                raise ValueError('При повторе должны совпадать адреса, модели и параметры исходных подключений. Для изменённых настроек создайте новый эксперимент.')
            current.validate()
        self.connections = tuple(by_id[c.id] for c in self.connections)
        with self.mutex:
            for models in self.records.values():
                for rows in models.values():
                    for row in rows:
                        if row['status']!='ok':
                            row.update(status='pending',error='',text=None)
            self.state['errors'] = []
        return self.start()

    def run(self):
        started = time.monotonic()
        attempts = 0
        try:
            self.update(phase='generation',status='Получение переводов',evaluation_progress=None)
            with self.mutex:
                self.state['done'] = sum(row['status']=='ok' for names in self.records.values() for rows in names.values() for row in rows)
            self.persist()
            for case in self.cases:
                for connection in self.connections:
                    self.update(active_pair=case.id,active_model=connection.name)
                    for index, source in enumerate(case.sources):
                        if self.cancel.is_set():
                            raise TranslationCancelled()
                        with self.mutex:
                            if self.records[case.id][connection.id][index]['status']=='ok':
                                continue
                        try:
                            result = translate(connection,source,case.source_language,case.target_language,self.settings,self.cancel)
                            if self.cancel.is_set():
                                raise TranslationCancelled()
                            row = {'segment':index+1,'status':'ok','error':'',**result}
                        except TranslationCancelled:
                            raise
                        except Exception as exc:
                            message = str(exc)
                            if connection.secret:
                                message = message.replace(connection.secret,'[ключ скрыт]')
                            row = {'segment':index+1,'status':'error','text':None,'error':message,'seconds':None,'usage':{},'response_model':None,'response_id':None}
                        attempts += 1
                        with self.mutex:
                            self.records[case.id][connection.id][index] = row
                            done = self.state['done'] + 1
                        remaining = self.state['total']-done
                        self.update(done=done,eta=(time.monotonic()-started)/attempts*remaining)
                        self.persist()
            if self.evaluate:
                self.update(phase='evaluation',status='Оценка полученных переводов',active_model=None,eta=None)
                for case in self.cases:
                    if self.cancel.is_set():
                        raise TranslationCancelled()
                    dataset = self.complete_dataset(case)
                    if dataset is None:
                        continue
                    self.update(active_pair=case.id)
                    job = Job(dataset,self.metrics,self.config)
                    self.current_job = job
                    job.start()
                    while job.thread.is_alive():
                        if self.cancel.wait(0.1):
                            job.cancel.set()
                        self.update(evaluation_progress=job.snapshot())
                    job.thread.join()
                    result = job.snapshot()
                    result['evaluated_models'] = list(dataset.translations)
                    with self.mutex:
                        self.evaluations[case.id] = result
                    self.persist()
                    if self.cancel.is_set():
                        raise TranslationCancelled()
            snap = self.snapshot()
            failed = any(row['status']!='ok' for names in snap['records'].values() for rows in names.values() for row in rows)
            metric_failed = any(value['errors'] for value in snap['evaluations'].values())
            self.update(status='Завершено с ошибками' if failed or metric_failed else 'Завершено')
        except TranslationCancelled:
            self.update(status='Отменено')
        except Exception as exc:
            message = str(exc)
            for connection in self.connections:
                if connection.secret:
                    message = message.replace(connection.secret,'[ключ скрыт]')
            with self.mutex:
                self.state['errors'].append(message)
            self.update(status='Ошибка выполнения')
        finally:
            self.current_job = None
            self.update(active_model=None,eta=None)
            try:
                self.persist(final=True)
            except OSError as exc:
                self.update(status='Ошибка сохранения',errors=[str(exc)])
            finally:
                self.update(finished=True)

    def translation_rows(self):
        snap = self.snapshot()
        result = []
        for case in self.cases:
            for connection in self.connections:
                for index, row in enumerate(snap['records'][case.id][connection.id]):
                    usage = row.get('usage') or {}
                    result.append({'Набор':case.id,'ID':case.segment_ids[index] if case.references else index+1,'Эталон':case.references[index] if case.references else '','Язык оригинала':language_label(case.source_language),'Язык перевода':language_label(case.target_language),'Сегмент':index+1,'Исходный текст':case.sources[index],'Модель':connection.name,'Перевод':row['text'] if row['text'] is not None else '', 'Статус':{'ok':'Получен','error':'Ошибка','pending':'Не выполнен'}[row['status']],'Ошибка':row['error'],'Время, с':row.get('seconds'),'API':connection.protocol,'Модель API':connection.model,'Адрес API':connection.url,'Модель из ответа':row.get('response_model'),'Токены входа':usage.get('input_tokens'),'Токены выхода':usage.get('output_tokens'),'Всего токенов':usage.get('total_tokens')})
        return result
