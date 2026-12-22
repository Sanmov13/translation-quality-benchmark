import html
from benchmark.corpus import scored_table
from benchmark.results import labels
import json
from pathlib import Path

import pandas as pd
import streamlit as st

from benchmark.config import ROOT, read_config
from benchmark.export import csv_bytes, xlsx_bytes
from benchmark.inputs import Dataset, InputError, from_table, from_txt
from benchmark.docx import from_docx, from_docx_table
from benchmark.languages import available_languages, language_label
from benchmark.results import LABELS, comparison, conclusion, segment_flags, segment_leaders, segment_rows, summary
from benchmark.runner import Job
from benchmark.generation_ui import render_generation

st.set_page_config(page_title='Бенчмарк качества машинного перевода', layout='wide')
st.markdown('''<style>
.block-container{max-width:1600px;padding-top:2rem}h1{font-size:2rem!important}
.qe-table{width:100%;border-collapse:collapse;font-size:14px}.qe-table th{background:#f4f6f8;text-align:left;position:sticky;top:0}
.qe-table td,.qe-table th{padding:12px;border:1px solid #e2e6eb;vertical-align:top;white-space:pre-wrap;overflow-wrap:anywhere;min-width:140px}
.qe-table .number{text-align:right;min-width:90px;font-variant-numeric:tabular-nums}.qe-table .best{background:#edf3fb}
.table-container{overflow:auto;max-height:720px}.caption{color:#596678;font-size:13px}
</style>''', unsafe_allow_html=True)

def table(rows, marks=None):
    if not rows:
        st.info('Нет строк для выбранных условий.')
        return
    headers = list(rows[0])
    parts = ['<div class="table-container"><table class="qe-table"><thead><tr>']
    parts.extend('<th>'+html.escape(str(h))+'</th>' for h in headers)
    parts.append('</tr></thead><tbody>')
    for row in rows:
        parts.append('<tr>')
        for key in headers:
            value = row[key]
            numeric = type(value) in (float, int)
            best = marks and (row.get('Сегмент'), key) in marks
            display = '—' if value is None else f'{value:.3f}' if isinstance(value, float) else str(value)
            if best:
                display += ' ★ лучшая' + (' (равенство)' if marks[(row['Сегмент'], key)] else '')
            classes = ('number ' if numeric else '') + ('best' if best else '')
            parts.append(f'<td class="{classes}">{html.escape(display)}</td>')
        parts.append('</tr>')
    parts.append('</tbody></table></div>')
    st.markdown(''.join(parts), unsafe_allow_html=True)


def render_results(dataset, state):
    scores = state['scores']
    metric_labels=labels(dataset)
    if not scores:
        return
    st.subheader('Результаты оценки')
    st.caption(f'{language_label(dataset.source_language)} → {language_label(dataset.target_language)}')
    multiple = len(dataset.translations) > 1
    identical = sum(len(set(v[i] for v in dataset.translations.values())) == 1 for i in range(dataset.count)) if multiple else 0
    any_equal = sum(len(set(v[i] for v in dataset.translations.values())) < len(dataset.translations) for i in range(dataset.count))
    different = dataset.count-identical if multiple else 0
    st.caption(f'Всего сегментов: {dataset.count} · Все переводы одинаковы: {identical} · Переводы различаются: {different} · Есть совпадения между моделями: {any_equal}')
    st.info(conclusion(dataset, scores))
    tabs = st.tabs(['Итоги по моделям', 'Сегменты', 'Сравнение двух моделей'])
    summaries = summary(dataset, scores)
    with tabs[0]:
        columns = st.columns(min(len(summaries), 3))
        for index, row in enumerate(summaries):
            with columns[index % len(columns)]:
                with st.container(border=True):
                    st.subheader(row['Модель'])
                    if 'Индекс направления, %' in row:
                        st.metric('Индекс направления', f"{row['Индекс направления, %']:.2f}%")
                    for metric in ('metricx', 'comet'):
                        if metric in scores:
                            label = metric_labels[metric].split(' —')[0]
                            st.metric(metric_labels[metric], f'{row[label+": среднее"]:.3f}')
                            st.caption(f'Место: {row[label+": место"]} · {state["origins"].get(metric, {}).get(row["Модель"], "")}')
        table(summaries)
        for metric in scores:
            ties = sum(len(segment_leaders(scores, metric, i)) > 1 for i in range(dataset.count))
            st.caption(f'{metric_labels[metric]}: сегментов с равными лучшими оценками — {ties}')
    with tabs[1]:
        filters = st.multiselect('Фильтры (одновременно выбранные условия применяются вместе)', ['Переводы отличаются', 'Метрики расходятся', 'Есть равные оценки', 'Пустые сегменты / предупреждения'], key='filters')
        filter_keys = {'Переводы отличаются': 'different', 'Метрики расходятся': 'disagree', 'Есть равные оценки': 'equal', 'Пустые сегменты / предупреждения': 'warning'}
        options = ['По номеру сегмента']
        for metric in scores:
            options += [f'Наибольшая разница: {metric_labels[metric]}', f'По оценке: {metric_labels[metric]}']
        sort = st.selectbox('Сортировка', options, key='sort')
        model = st.selectbox('Модель для сортировки по оценке', list(dataset.translations), key='sort_model')
        indices = [i for i in range(dataset.count) if all(segment_flags(dataset, scores, i)[filter_keys[f]] for f in filters)]
        for metric in scores:
            if sort == f'Наибольшая разница: {metric_labels[metric]}':
                indices.sort(key=lambda i: (-(max(v[i] for v in scores[metric].values())-min(v[i] for v in scores[metric].values())), i))
            elif sort == f'По оценке: {metric_labels[metric]}':
                indices.sort(key=lambda i: (scores[metric][model][i] * (1 if metric == 'metricx' else -1), i))
        page = st.number_input('Страница (по 50 сегментов)', min_value=1, max_value=max(1, (len(indices)+49)//50), value=1, key='page')
        visible = indices[(page-1)*50:page*50]
        st.caption(f'Под условия подходят {len(indices)} сегментов. Тексты отображаются полностью; экспорт содержит все исходные сегменты.')
        marks = {}
        for i in visible:
            for metric in scores:
                winners = segment_leaders(scores, metric, i)
                for name in winners:
                    label = metric_labels[metric].split(' —')[0]
                    marks[(i+1, f'{name}: {label}')] = len(winners) > 1
        table(segment_rows(dataset, scores, visible), marks)
    pair_rows = []
    with tabs[2]:
        names = list(dataset.translations)
        if len(names) < 2:
            st.info('Для попарного сравнения загрузите хотя бы две модели.')
        else:
            a = st.selectbox('Первая модель', names, key='pair_a')
            b = st.selectbox('Вторая модель', [n for n in names if n != a], key='pair_b')
            for metric in ('metricx', 'comet'):
                if metric not in scores:
                    continue
                counts, rows = comparison(dataset, scores, a, b, metric)
                pair_rows.extend(rows)
                st.markdown('**'+metric_labels[metric]+'**')
                st.write(f'{a} лучше: {counts["first"]} · {b} лучше: {counts["second"]} · Равные оценки: {counts["ties"]}')
                st.caption('10 сегментов с наибольшей абсолютной разницей. Знак разницы: первая оценка минус вторая.')
                table(rows[:10])
    if not state['finished']:
        st.caption('Показаны результаты завершённых метрик. Экспорт будет доступен после завершения или отмены расчёта.')
        return
    st.subheader('Экспорт')
    tables = {'Итоги': summaries, 'Сегменты': segment_rows(dataset, scores), 'Сравнение': pair_rows}
    export_dir = Path(read_config()['storage']['results']) / state['id']
    export_dir.mkdir(exist_ok=True)
    for title, rows in tables.items():
        if rows:
            content = csv_bytes(rows)
            path = export_dir / f'{title}.csv'
            path.write_bytes(content)
            st.download_button(f'CSV · {title}', content, file_name=path.name, mime='text/csv', key=f'csv_{title}')
    try:
        content = xlsx_bytes(tables)
        (export_dir / 'Результаты.xlsx').write_bytes(content)
        st.download_button('XLSX · все результаты', content, file_name='Результаты.xlsx', mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    except ValueError as exc:
        st.error(str(exc))
    st.caption(f'Результаты сохранены: {export_dir.parent / (state["id"]+".json")}')


st.title('Бенчмарк качества машинного перевода')
st.caption('Локальная оценка переводов · вычисления на CPU')
job = st.session_state.get('job')
experiment = st.session_state.get('experiment')
running = bool((job and not job.snapshot()['finished']) or (experiment and not experiment.snapshot()['finished']))
workflow = st.radio('Режим работы',['Оценить готовые переводы','Получить переводы от моделей'],key='workflow',horizontal=True,disabled=running)
st.subheader('Языки и метрики')
reference_mode = st.toggle('Корпус с эталонами',key='reference_mode',disabled=running)
metric_options = ['COMET DA — больше лучше' if reference_mode else LABELS['comet'], LABELS['metricx']]
selected = st.multiselect('Метрики', metric_options, default=[LABELS['metricx']], disabled=running,key='ref_metrics' if reference_mode else 'qe_metrics')
metric_codes = [('comet' if name.startswith(('Comet','COMET')) else 'metricx') for name in selected]
if workflow=='Получить переводы от моделей':
    render_generation(metric_codes,render_results,table,reference_mode)
    st.stop()
language_codes = available_languages(metric_codes)
for key, fallback in [('source_language', 'ru'), ('target_language', 'en')]:
    if st.session_state.get(key) not in language_codes:
        st.session_state[key] = fallback
language_columns = st.columns(2)
source_language = language_columns[0].selectbox('Язык оригинала', language_codes, format_func=language_label, key='source_language', disabled=running)
target_language = language_columns[1].selectbox('Язык перевода', language_codes, format_func=language_label, key='target_language', disabled=running)
same_language = source_language == target_language
if same_language:
    st.error('Выберите разные языки оригинала и перевода.')
st.caption(f'Доступно языков: {len(language_codes)}. При выборе обеих метрик доступны общие языки. Выбранные языки сохраняются в результатах и экспорте.')
st.subheader('1. Загрузка файлов')
mode = "reference" if reference_mode else st.radio('Формат входных данных', ['TXT: исходный файл и переводы', 'CSV / XLSX: общая таблица', 'DOCX: исходный файл и переводы', 'DOCX: общая таблица'],key='input_format',horizontal=True, disabled=running)
dataset = None
try:
    if reference_mode:
        uploaded = st.file_uploader('Таблица с колонками id, source, reference и переводами моделей',type=['csv','xlsx','docx'],disabled=running)
        if uploaded:
            dataset = scored_table(uploaded.name,uploaded.getvalue(),source_language,target_language)
    elif mode.startswith('TXT'):
        columns = st.columns(2)
        src = columns[0].file_uploader('Исходные сегменты (UTF-8)', type=['txt'], disabled=running)
        translations = columns[1].file_uploader('Переводы: один файл на модель', type=['txt'], accept_multiple_files=True, disabled=running)
        if src and translations:
            dataset = from_txt(src.getvalue(), [(f.name, f.getvalue()) for f in translations])
    elif mode == 'DOCX: исходный файл и переводы':
        st.caption('Основной текст документа: один абзац — один сегмент. Пустые абзацы сохраняются; перенос внутри абзаца остаётся внутри сегмента. Колонтитулы не входят в набор.')
        columns = st.columns(2)
        src = columns[0].file_uploader('Оригинал DOCX', type=['docx'], disabled=running)
        translations = columns[1].file_uploader('Переводы DOCX: один файл на модель', type=['docx'], accept_multiple_files=True, disabled=running)
        if src and translations:
            dataset = from_docx(src.getvalue(), [(f.name, f.getvalue()) for f in translations])
    elif mode == 'DOCX: общая таблица':
        st.caption('Одна таблица: первый столбец source, следующие — модели. Строка таблицы — сегмент; несколько абзацев внутри ячейки сохраняются с переносами. Без объединённых ячеек и текста вне таблицы.')
        uploaded = st.file_uploader('DOCX с таблицей source + модели', type=['docx'], disabled=running)
        if uploaded:
            dataset = from_docx_table(uploaded.getvalue())
    else:
        uploaded = st.file_uploader('Таблица: source, затем столбцы моделей (первый лист XLSX)', type=['csv', 'xlsx'], disabled=running)
        if uploaded:
            dataset = from_table(uploaded.name, uploaded.getvalue())
except InputError as exc:
    st.error(str(exc))

if dataset:
    dataset.source_language = source_language
    dataset.target_language = target_language
    st.write(f'Загружено: {dataset.count} сегментов · {len(dataset.translations)} моделей')
    st.caption('Соответствие проверяется по порядку строк. Смысловое выравнивание автоматически не проверяется; сверяйте предпросмотр.')
    with st.expander('Предпросмотр первых 10 сегментов', expanded=True):
        table(segment_rows(dataset, {}, list(range(min(dataset.count, 10)))))
    if dataset.warnings:
        st.warning('Обнаружены пустые сегменты. Строки сохранены; оценка возможна после проверки предупреждений.')
        table([{'Сегмент': n, 'Столбец': name, 'Проблема': message} for n, name, message in dataset.warnings])
elif not reference_mode:
    st.info('Загрузите исходные тексты и варианты перевода. Таблица: первый столбец source; TXT: строка — сегмент; DOCX: абзац — сегмент.')

st.subheader('2. Выбор метрик и запуск')
st.caption('Для индекса выберите MetricX. При выборе обеих метрик первая завершится до запуска второй.')
checked = st.checkbox('Я проверил(а) порядок сегментов и предупреждения', disabled=running)
if st.button('Запустить оценку', type='primary', disabled=running or dataset is None or not selected or not checked or same_language):
    try:
        st.session_state.job = Job(dataset, [('comet' if name.startswith(('Comet','COMET')) else 'metricx') for name in selected]).start()
        st.rerun()
    except Exception as exc:
        st.error(f'Не удалось начать расчёт: {exc}. Проверьте config.toml и права записи в папку проекта.')


@st.fragment(run_every='1s' if running else None)
def job_view():
    current = st.session_state.get('job')
    if current is None:
        return
    state = current.snapshot()
    st.write('Статус: '+state['status'])
    if state['active']:
        st.write(labels(current.dataset)[state['active']])
        st.progress(min(1.0, state['done']/state['total']) if state['total'] else 0.0)
        eta = 'оценивается после начала обработки' if state['eta'] is None else f'примерно {state["eta"]:.0f} с'
        st.caption(f'Обработано пар «сегмент–модель»: {state["done"]}/{state["total"]} · Осталось: {state["total"]-state["done"]} · Время: {eta}')
    if not state['finished'] and st.button('Отменить вычисления'):
        current.cancel.set()
        st.info('Останавливаю процесс. Результаты завершённых метрик сохраняются.')
    for metric, message in state['errors'].items():
        st.error(f'{metric}: {message}')
    render_results(current.dataset, state)
    if state['finished'] and running:
        st.rerun()


job_view()
