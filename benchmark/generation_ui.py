"""User workflow for connections, shared prompt and multilingual experiments."""
import hashlib
import json
import uuid
from pathlib import Path

import streamlit as st

from .cache import digest
from .config import read_config
from .connections import Connection, HF_CHAT_URL, load_connections, save_connections
from .experiment import Experiment, SourceCase
from .export import csv_bytes, xlsx_bytes
from .inputs import InputError, Dataset, load_sources
from .languages import available_languages, language_label
from .results import LABELS, summary
from .translation_api import GenerationSettings, build_request, test_connection

from .corpus import PAIRS as PRESET_PAIRS, DEFAULT_CORPUS, DEFAULT_PAIR, PROMPT, parallel_cases, corpus_id
from dataclasses import replace
PROTOCOL_LABELS = {'hf':'Hugging Face','chat':'Chat Completions','completions':'Completions (текстовый prompt)','responses':'Responses API'}
AUTH_LABELS = {'bearer':'Bearer-токен','header':'Ключ в заголовке','none':'Без авторизации'}


def pair_label(pair):
    source,target = pair.split('->')
    return f'{language_label(source)} → {language_label(target)}'


def credential_fingerprint(connection, settings):
    return digest({'connection':connection.public(),'credential':hashlib.sha256(connection.secret.encode()).hexdigest(),'max_tokens':settings.max_tokens,'temperature':settings.temperature,'timeout':settings.timeout,'disable_reasoning':settings.disable_reasoning})


def active_connections():
    return [c.with_secret(st.session_state.get('api_key_'+c.id,'')) for c in st.session_state.get('connections',[])]


def connections_ui(busy):
    st.subheader('1. Подключения к моделям')
    if st.session_state.get('clear_changed_endpoint'):
        st.session_state['api_key_'+st.session_state.pop('clear_changed_endpoint')] = ''
    if st.session_state.get('next_connection_editor'):
        st.session_state.connection_editor = st.session_state.pop('next_connection_editor')
    if st.session_state.pop('clear_draft_secret',False):
        st.session_state.draft_api_key = ''
    if 'connections' not in st.session_state:
        try:
            st.session_state.connections = load_connections()
        except ValueError as exc:
            st.session_state.connections = []
            st.error(str(exc))
    profiles = st.session_state.connections
    options = ['new']+[c.id for c in profiles]
    selected = st.selectbox('Добавить или изменить подключение',options,format_func=lambda value:'Новое подключение' if value=='new' else next(c.name for c in profiles if c.id==value),key='connection_editor',disabled=busy)
    profile = next((c for c in profiles if c.id==selected),None)
    suffix = selected
    category_default = 'Hugging Face' if profile and profile.protocol=='hf' else 'Responses API' if profile and profile.protocol=='responses' else 'Completions API'
    category = st.selectbox('Способ подключения',['Hugging Face','Completions API','Responses API'],index=['Hugging Face','Completions API','Responses API'].index(category_default),key='api_category_'+suffix,disabled=busy)
    protocol = 'hf' if category=='Hugging Face' else 'responses' if category=='Responses API' else st.selectbox('Формат Completions',['chat','completions'],index=1 if profile and profile.protocol=='completions' else 0,format_func=lambda value:PROTOCOL_LABELS[value],key='api_protocol_'+suffix,disabled=busy,help='Chat Completions использует сообщения; обычный Completions — текстовый prompt. Выберите формат, который поддерживает ваш сервер.')
    hf_router = False
    if protocol=='hf':
        hf_router = st.radio('Сервис Hugging Face',['Inference Providers','Отдельный Inference Endpoint'],index=1 if profile and profile.url!=HF_CHAT_URL else 0,key='hf_service_'+suffix,disabled=busy)=='Inference Providers'
        st.caption('Для Inference Providers нужны идентификатор доступной модели и HF-токен с правом вызова Inference Providers. Отдельный Endpoint должен поддерживать Chat Completions; закрытый Endpoint требует HF-токен.')
    name = st.text_input('Название модели в результатах',value=profile.name if profile else '',key='connection_name_'+suffix,disabled=busy,placeholder='Название для сравнения')
    if hf_router:
        url = HF_CHAT_URL
        st.caption('Адрес сервиса: '+HF_CHAT_URL)
    else:
        url = st.text_input('Полный URL метода API',value=profile.url if profile else '',key='connection_url_'+suffix+'_'+protocol,disabled=busy,placeholder='https://SERVER/v1/'+('responses' if protocol=='responses' else 'completions' if protocol=='completions' else 'chat/completions'),help='Вставьте конечный URL из инструкции сервера, включая путь метода. Инструмент не дописывает путь автоматически.')
    model = st.text_input('Идентификатор модели в API',value=profile.model if profile else '',key='connection_model_'+suffix,disabled=busy,help='Для HF — идентификатор модели, доступной через выбранный сервис; для вашей инфраструктуры — точное имя, которое ожидает сервер. Его можно получить у администратора сервера.')
    auth_default = profile.auth if profile else 'bearer'
    auth_key = 'connection_auth_'+suffix
    if hf_router or auth_key not in st.session_state:
        st.session_state[auth_key] = 'bearer' if hf_router else auth_default
    auth = st.selectbox('Авторизация',list(AUTH_LABELS),format_func=AUTH_LABELS.get,key=auth_key,disabled=busy or hf_router,help='HF Inference Providers: Bearer и HF-токен. Внутренний сервер: Bearer, заданный заголовок API-ключа или без авторизации — по его настройкам.')
    header = st.text_input('Имя заголовка API-ключа',value=profile.header if profile else 'X-API-Key',key='connection_header_'+suffix,disabled=busy) if auth=='header' else 'X-API-Key'
    secret_key = 'api_key_'+profile.id if profile else 'draft_api_key'
    secret = st.text_input('API-ключ / токен',type='password',key=secret_key,disabled=busy or auth=='none',help='Укажите только сам ключ, без слова Bearer. Ключ хранится в текущем сеансе и не записывается в настройки, отчёты или GitHub.')
    with st.expander('Дополнительные настройки подключения'):
        token_field = st.selectbox('Поле лимита ответа Chat Completions',['max_tokens','max_completion_tokens'],index=1 if profile and profile.token_field=='max_completion_tokens' else 0,key='connection_token_field_'+suffix,disabled=busy or protocol!='chat',help='Используйте поле, указанное в документации сервера. Для HF, обычного Completions и Responses поле выбирается по формату API.')
        languages = st.multiselect('Языки модели, если список известен',list(sorted(available_languages(['comet'])+list(set(available_languages(['metricx']))-set(available_languages(['comet']))))),default=list(profile.languages) if profile else [],format_func=language_label,key='connection_languages_'+suffix,disabled=busy,help='Можно оставить пустым, если список пока неизвестен. Если заполнить, инструмент проверит выбранные направления по этому списку.')
    if st.button('Сохранить подключение',key='save_connection',disabled=busy):
        try:
            connection = Connection(profile.id if profile else uuid.uuid4().hex,name.strip(),protocol,url.strip(),model.strip(),auth,header.strip(),token_field,tuple(languages))
            connection.validate(require_secret=False)
            updated = [c for c in profiles if c.id!=connection.id]+[connection]
            save_connections(updated)
            st.session_state.connections = updated
            if profile and (profile.url,profile.auth,profile.header)!=(connection.url,connection.auth,connection.header):
                st.session_state.clear_changed_endpoint = connection.id
            if profile is None:
                st.session_state['api_key_'+connection.id] = secret if auth!='none' else ''
                st.session_state['generation_models'] = st.session_state.get('generation_models',[])+[connection.id]
                st.session_state.next_connection_editor = connection.id
                st.session_state.clear_draft_secret = True
            st.session_state['connection_notice'] = 'Подключение сохранено. Теперь выберите его для теста и проверьте соединение.'
            st.rerun()
        except (ValueError,OSError) as exc:
            st.error(str(exc))
    def delete_profile():
        updated = [c for c in st.session_state.connections if c.id!=profile.id]
        save_connections(updated)
        st.session_state.connections = updated
        st.session_state.pop('api_key_'+profile.id,None)
        st.session_state.connection_editor = 'new'
        st.session_state.generation_models = [identifier for identifier in st.session_state.get('generation_models',[]) if identifier!=profile.id]
    if profile:
        st.button('Удалить это подключение',key='delete_connection',disabled=busy,on_click=delete_profile)
    if st.session_state.get('connection_notice'):
        st.success(st.session_state.pop('connection_notice'))
    profiles = st.session_state.connections
    if 'generation_models' not in st.session_state:
        st.session_state.generation_models = [c.id for c in profiles]
    selected_ids = st.multiselect('Модели для тестирования',[c.id for c in profiles],format_func=lambda identifier:next(c.name for c in profiles if c.id==identifier),key='generation_models',disabled=busy)
    # Saved profiles omit secrets; session credentials can be updated without saving.
    for connection in profiles:
        if connection.id in selected_ids and connection.auth!='none' and connection.id!=selected:
            st.text_input(f'Ключ для «{connection.name}»',type='password',key='api_key_'+connection.id,disabled=busy,help='После перезапуска браузерного сеанса ключ нужно ввести заново.')
    return [c for c in active_connections() if c.id in selected_ids]


def sources_ui(metrics,busy,table,reference_mode):
    st.subheader('2. Языковые направления и исходные тексты')
    allowed = available_languages(metrics)
    existing = st.session_state.get('pair_options',PRESET_PAIRS)
    options = [pair for pair in existing if all(code in allowed for code in pair.split('->'))]
    st.session_state.pair_options = options
    if 'generation_pairs' in st.session_state:
        st.session_state.generation_pairs = [pair for pair in st.session_state.generation_pairs if pair in options]
    else:
        st.session_state.generation_pairs = [DEFAULT_PAIR] if DEFAULT_PAIR in options else []
    pairs = st.multiselect('Направления теста',options,format_func=pair_label,key='generation_pairs',disabled=busy)
    columns = st.columns(2)
    source = columns[0].selectbox('Добавить направление: язык оригинала',allowed,index=allowed.index('en'),format_func=language_label,key='extra_source_language',disabled=busy)
    target = columns[1].selectbox('Добавить направление: язык перевода',allowed,index=allowed.index('ru'),format_func=language_label,key='extra_target_language',disabled=busy)
    def add_pair():
        if source==target:
            st.session_state.pair_error = 'Выберите разные языки.'
            return
        pair = source+'->'+target
        st.session_state.pair_options = list(dict.fromkeys(st.session_state.pair_options+[pair]))
        st.session_state.generation_pairs = list(dict.fromkeys(st.session_state.generation_pairs+[pair]))
    st.button('Добавить направление',on_click=add_pair,key='add_generation_pair',disabled=busy)
    if st.session_state.get('pair_error'):
        st.error(st.session_state.pop('pair_error'))
    if reference_mode:
        uploaded=st.file_uploader('Другой корпус с колонками id и кодами языков (например, ru и en)',type=['docx','csv','xlsx'],key='parallel_corpus',disabled=busy)
        if not pairs:
            return [],False
        try:
            if uploaded:
                name,data = uploaded.name,uploaded.getvalue()
            elif DEFAULT_CORPUS.is_file():
                name,data = DEFAULT_CORPUS.name,DEFAULT_CORPUS.read_bytes()
                st.caption('Используется локальный корпус data/corpus.xlsx.')
            else:
                st.caption('Загрузите таблицу корпуса или поместите её в data/corpus.xlsx.')
                return [],False
            cases=parallel_cases(name,data,pairs,metrics)
        except (ValueError,OSError) as exc:
            st.error(str(exc))
            return [],False
        st.caption(f'Сегментов на направление — {len(cases[0].sources)} · версия {corpus_id(cases)[:12]}. Эталоны остаются локально.')
        with st.expander('Проверить соответствие строк'):
            table([{'Направление':c.label,'ID':key,'Оригинал':src,'Эталон':ref}
                   for c in cases for key,src,ref in zip(c.segment_ids[:3],c.sources,c.references)])
        return cases,True
    st.caption('Загрузите один исходный набор на каждый язык оригинала. Он будет использован для всех выбранных направлений из этого языка. В CSV/XLSX и DOCX-таблице используется первый столбец source; переводы пока не нужны.')
    docx_mode = st.selectbox('Как читать исходные DOCX',['paragraphs','table'],format_func=lambda value:'Абзацы: один абзац — сегмент' if value=='paragraphs' else 'Таблица: одна строка — сегмент, первый столбец source',key='source_docx_mode',disabled=busy)
    originals = {}
    filenames = {}
    for language in dict.fromkeys(pair.split('->')[0] for pair in pairs):
        uploaded = st.file_uploader(f'Исходные тексты: {language_label(language)}',type=['txt','csv','xlsx','docx'],key='generation_source_'+language,disabled=busy)
        if uploaded:
            try:
                originals[language] = tuple(load_sources(uploaded.name,uploaded.getvalue(),docx_mode))
                filenames[language] = uploaded.name
                st.caption(f'{uploaded.name}: {len(originals[language])} сегментов, пустых или из пробелов — {sum(not value or value.isspace() for value in originals[language])}. Пустые строки сохраняются и тоже передаются модели.')
                with st.expander('Предпросмотр '+language_label(language)):
                    table([{'Сегмент':index+1,'Исходный текст':text} for index,text in enumerate(originals[language][:10])])
            except InputError as exc:
                st.error(str(exc))
    cases = [SourceCase(pair,*pair.split('->'),originals[pair.split('->')[0]],filenames[pair.split('->')[0]]) for pair in pairs if pair.split('->')[0] in originals]
    return cases, len(cases)==len(pairs) and bool(pairs)


def instruction_ui(busy):
    st.subheader('3. Общая инструкция и параметры')
    instruction = st.text_area('Инструкция перевода для всех моделей',value=PROMPT,key='generation_instruction',height=160,disabled=busy,help='Введите свою инструкцию сейчас или перед запуском. Можно использовать {source_language} и {target_language}; они будут заменены кодами языков, например en и ru. Направление также указывается отдельными строками в инструкции запроса. Исходный сегмент передаётся без изменений.')
    columns = st.columns(2)
    max_tokens = columns[0].number_input('Максимум токенов ответа',min_value=1,max_value=1000000,value=1024,key='generation_max_tokens',disabled=busy,help='Один лимит для всех моделей. Если сервер сообщает об обрезанном ответе, этот перевод не принимается. Для нового лимита начните новый эксперимент.')
    timeout = columns[1].number_input('Ожидание одного запроса, секунд',min_value=1,max_value=600,value=90,key='generation_timeout',disabled=busy)
    disable_reasoning = st.toggle('Отключить reasoning',key='generation_disable_reasoning',disabled=busy,help='HF и Chat Completions: reasoning_effort=none. Responses API: reasoning.effort=none. Сервер должен поддерживать отключение; при отказе параметр не удаляется автоматически. Применяется к проверке подключения и новым экспериментам. Повтор старого запуска сохраняет прежние настройки.')
    use_temperature = st.checkbox('Указать температуру для всех моделей',key='use_generation_temperature',disabled=busy,help='Если выключено, параметр не отправляется и используется настройка сервера. Некоторые модели не поддерживают температуру.')
    temperature = st.number_input('Температура',min_value=0.0,max_value=2.0,value=0.0,step=0.1,key='generation_temperature',disabled=busy) if use_temperature else None
    return GenerationSettings(instruction,int(max_tokens),temperature,int(timeout),disable_reasoning)


def render_experiment(experiment,render_results,table):
    state = experiment.snapshot()
    # A live browser session can still hold settings created before this field existed.
    reasoning_disabled = getattr(experiment.settings,'disable_reasoning',False)
    index = experiment.index_report(state)
    if index:
        st.subheader('Общий индекс по направлениям · выше лучше')
        st.caption(f"{index['formula']} · корпус {index['corpus'][:12]} · прочерк означает неполное покрытие")
        table(index['models'])
    st.subheader('Ход эксперимента')
    st.write('Статус: '+state['status'])
    st.caption('Reasoning этого эксперимента: '+('запрошено отключение' if reasoning_disabled else 'настройка сервера'))
    if state['phase']=='generation':
        st.progress(state['done']/state['total'] if state['total'] else 0)
        eta = 'ещё рассчитывается' if state['eta'] is None else f'примерно {state["eta"]:.0f} с'
        st.caption(f'Обработано запросов: {state["done"]}/{state["total"]} · Осталось: {state["total"]-state["done"]} · Оставшееся время: {eta}')
        if state['active_pair']:
            st.caption(pair_label(state['active_pair'])+' · '+str(state['active_model'] or ''))
    elif state.get('evaluation_progress'):
        progress = state['evaluation_progress']
        label = 'COMET DA' if experiment.cases[0].references and progress['active']=='comet' else LABELS.get(progress['active'],progress['status'])
        st.caption(pair_label(state['active_pair'])+' · '+label)
        st.progress(min(1.0,progress['done']/progress['total']) if progress['total'] else 0)
        st.caption(f'Оценено пар «сегмент–модель»: {progress["done"]}/{progress["total"]}')
    if not state['finished'] and st.button('Отменить эксперимент',key='cancel_experiment'):
        experiment.stop()
        st.info('Останавливаю запрос или текущую метрику. Полученные переводы и завершённые оценки сохраняются.')
    for message in state['errors']:
        st.error(message)
    statistics = []
    for case in experiment.cases:
        for connection in experiment.connections:
            rows = state['records'][case.id][connection.id]
            statistics.append({'Направление':case.label,'Модель':connection.name,'Всего':len(rows),'Получено':sum(row['status']=='ok' for row in rows),'Ошибок':sum(row['status']=='error' for row in rows),'Не выполнено':sum(row['status']=='pending' for row in rows)})
    table(statistics)
    st.caption('Для оценки используется полный набор сегментов каждой модели. Модели с ошибками или невыполненными запросами не включаются в рейтинг; строки и ошибки остаются в отчёте.')
    with st.expander('Переводы и ошибки запросов'):
        rows = experiment.translation_rows()
        page = st.number_input('Страница переводов (по 25 строк)',min_value=1,max_value=max(1,(len(rows)+24)//25),value=1,key='generation_rows_page')
        visible = rows[(page-1)*25:page*25]
        table([{key:row[key] for key in ('Набор','Сегмент','Исходный текст','Модель','Перевод','Статус','Ошибка')} for row in visible])
    if state['finished'] and (state['status'] in ('Отменено','Прервано в предыдущем сеансе','Ошибка выполнения') or any(row['status']!='ok' for models in state['records'].values() for rows in models.values() for row in rows) or any(value['errors'] for value in state['evaluations'].values())):
        st.caption('Повтор использует инструкцию и параметры этого эксперимента. Успешные переводы повторно не запрашиваются; можно обновить ключи в подключениях.')
        if st.button('Повторить неудачные запросы / оценку',key='retry_experiment'):
            try:
                experiment.retry(active_connections())
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))
    if state['evaluations']:
        pair = st.selectbox('Результаты оценки по направлению',list(state['evaluations']),format_func=lambda p:next(c.label for c in experiment.cases if c.id==p),key='generation_result_pair')
        case = next(c for c in experiment.cases if c.id==pair)
        evaluation = state['evaluations'][pair]
        current = experiment.complete_dataset(case)
        if current is not None:
            included = evaluation.get('evaluated_models',list(current.translations))
            dataset = replace(current,translations={name:current.translations[name] for name in included})
            for metric,message in evaluation['errors'].items():
                st.error(f'{metric}: {message}')
            render_results(dataset,evaluation)
    if not state['finished']:
        return
    st.subheader('Сохранение переводов и отчёта')
    st.caption('Готовую таблицу можно загрузить в режим оценки готовых переводов. В ней только модели, для которых получены все сегменты.')
    for case in experiment.cases:
        dataset = experiment.complete_dataset(case)
        if dataset is None:
            continue
        rows = [{**({'id':case.segment_ids[index],'source':source,'reference':case.references[index]} if case.references else {'source':source}),**{name:values[index] for name,values in dataset.translations.items()}} for index,source in enumerate(dataset.sources)]
        content = csv_bytes(rows)
        filename = f'{case.source_language}-{case.target_language}_{digest(case.id)[:8]}_translations.csv'
        path = experiment.directory/filename
        path.write_bytes(content)
        st.download_button('Готовые переводы · '+case.label,content,file_name=path.name,mime='text/csv',key='generated_csv_'+case.id)
    rows = experiment.translation_rows()
    csv = csv_bytes(rows)
    (experiment.directory/'requests.csv').write_bytes(csv)
    st.download_button('CSV · все переводы и ошибки',csv,file_name='requests.csv',mime='text/csv',key='generation_report_csv')
    summaries = []
    for case in experiment.cases:
        evaluation = state['evaluations'].get(case.id)
        dataset = experiment.complete_dataset(case)
        if evaluation and evaluation['scores'] and dataset:
            included = evaluation.get('evaluated_models',list(dataset.translations))
            evaluated = replace(dataset,translations={name:dataset.translations[name] for name in included})
            summaries.extend(summary(evaluated,evaluation['scores']))
    parameters = [{'Модель':connection.name,'API':connection.protocol,'Адрес':connection.url,'Идентификатор модели':connection.model,'Авторизация':connection.auth,'Инструкция':experiment.settings.instruction,'Лимит ответа':experiment.settings.max_tokens,'Температура':experiment.settings.temperature,'Ожидание, с':experiment.settings.timeout,'Reasoning': 'Запрошено отключение' if reasoning_disabled else 'Настройка сервера'} for connection in experiment.connections]
    extra={}
    if index:
        extra={'Общий индекс':index['models']}
        st.download_button('CSV · общий индекс',csv_bytes(index['models']),file_name='index.csv',mime='text/csv')
        for row in parameters:
            row.update({'Корпус':index['corpus'],'Формула':index['formula']})
    try:
        xlsx = xlsx_bytes({**extra,'Переводы':rows,'Итоги':summaries,'Параметры':parameters})
        (experiment.directory/'experiment.xlsx').write_bytes(xlsx)
        st.download_button('XLSX · переводы, итоги и параметры',xlsx,file_name='experiment.xlsx',mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',key='generation_report_xlsx')
    except ValueError as exc:
        st.error(str(exc))
    st.download_button('JSON · полный эксперимент',(experiment.directory/'experiment.json').read_bytes(),file_name='experiment.json',mime='application/json',key='generation_report_json')
    st.caption('Эксперимент сохранён: '+str(experiment.directory))


def render_generation(metrics,render_results,table,reference_mode=False):
    experiment = st.session_state.get('experiment')
    busy = bool(experiment and not experiment.snapshot()['finished'])
    connections = connections_ui(busy)
    cases,all_sources = sources_ui(metrics,busy,table,reference_mode)
    settings = instruction_ui(busy)
    with st.expander('Открыть сохранённый эксперимент'):
        saved_root = Path(read_config()['storage']['results'])/'experiments'
        saved = sorted(saved_root.glob('*/experiment.json'),key=lambda path:path.stat().st_mtime,reverse=True) if saved_root.exists() else []
        if saved:
            selected_path = st.selectbox('Сохранённые эксперименты',[str(path) for path in saved],format_func=lambda value:Path(value).parent.name,key='saved_experiment',disabled=busy)
            if st.button('Открыть эксперимент',key='load_experiment',disabled=busy):
                try:
                    st.session_state.experiment = Experiment.load(selected_path)
                    st.rerun()
                except ValueError as exc:
                    st.error(str(exc))
            st.caption('Открытие не отправляет запросы. Для повтора ошибок используются прежняя инструкция, параметры и подключения; ключи берутся из текущего сеанса.')
        else:
            st.caption('Здесь появятся эксперименты после первого запуска.')
    st.subheader('4. Проверка подключений и запуск')
    st.caption('Проверка подключения отправляет один короткий технический запрос по выбранному адресу. Исходные тексты будут отправлены выбранным моделям после нажатия кнопки запуска.')
    checks = st.session_state.setdefault('connection_checks',{})
    verified = bool(connections)
    for connection in connections:
        fingerprint = credential_fingerprint(connection,settings)
        check = checks.get(connection.id)
        valid = bool(check and check['fingerprint']==fingerprint and check['ok'])
        verified &= valid
        st.write(connection.name+' · '+('Подключение проверено' if valid else 'Нужно проверить подключение'))
        if st.button('Проверить '+connection.name,key='test_connection_'+connection.id,disabled=busy):
            try:
                with st.spinner('Отправляю тестовый запрос…'):
                    result = test_connection(connection,settings)
                checks[connection.id] = {'fingerprint':fingerprint,'ok':True}
                st.success(f'Получен текстовый ответ за {result["seconds"]:.2f} с. Формат API проверен.')
                st.rerun()
            except Exception as exc:
                message = str(exc).replace(connection.secret,'[ключ скрыт]') if connection.secret else str(exc)
                checks[connection.id] = {'fingerprint':fingerprint,'ok':False}
                st.error(message)
    if cases and connections and settings.instruction and not settings.instruction.isspace():
        with st.expander('Предпросмотр запроса перед запуском'):
            case_id = st.selectbox('Направление для предпросмотра',[case.id for case in cases],format_func=pair_label,key='request_preview_pair',disabled=busy)
            identifier = st.selectbox('Модель для предпросмотра',[c.id for c in connections],format_func=lambda value:next(c.name for c in connections if c.id==value),key='request_preview_connection',disabled=busy)
            case = next(case for case in cases if case.id==case_id)
            connection = next(c for c in connections if c.id==identifier)
            try:
                st.json(build_request(connection,case.sources[0],case.source_language,case.target_language,settings,require_secret=False))
            except ValueError as exc:
                st.error(str(exc))
            st.caption('Показаны инструкция, параметры и первый исходный сегмент. Ключ авторизации здесь не отображается.')
    if reference_mode and 'metricx' not in metrics:
        st.caption('Для общего индекса требуется MetricX.')
    evaluate = st.checkbox('После получения переводов выполнить оценку выбранными метриками',value=True,key='evaluate_generated',disabled=busy)
    checked = st.checkbox('Я проверил(а) исходные наборы и общую инструкцию',key='generation_reviewed',disabled=busy)
    requests = sum(len(case.sources)*len(connections) for case in cases)
    st.caption(f'Направлений с загруженным набором: {len(cases)} · Выбрано моделей: {len(connections)} · Запросов перевода: {requests}. Один запрос — один сегмент; автоматических повторов нет.')
    ready = all_sources and bool(connections) and verified and bool(settings.instruction and not settings.instruction.isspace()) and checked and (bool(metrics) or not evaluate)
    if not connections:
        st.info('Адресов пока нет? Подключения можно добавить позже. Для запуска понадобятся URL метода API, идентификатор модели и способ авторизации от владельца сервера либо HF-токен.')
    elif not all_sources:
        st.info('Загрузите исходные наборы для всех выбранных направлений либо уменьшите список направлений.')
    if st.button('Получить переводы и оценить' if evaluate else 'Получить переводы',type='primary',disabled=busy or not ready,key='start_generation'):
        try:
            st.session_state.experiment = Experiment(cases,connections,settings,metrics,evaluate=evaluate).start()
            st.rerun()
        except (ValueError,OSError) as exc:
            st.error(str(exc))
    @st.fragment(run_every='1s' if busy else None)
    def progress():
        current = st.session_state.get('experiment')
        if current is None:
            return
        render_experiment(current,render_results,table)
        if current.snapshot()['finished'] and busy:
            st.rerun()
    progress()
