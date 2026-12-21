import statistics
from .index import normalized, mean_square
from .languages import language_label


def language_columns(dataset):
    return {'Язык оригинала': language_label(dataset.source_language), 'Язык перевода': language_label(dataset.target_language)}

LABELS = {'metricx': 'MetricX — меньше лучше', 'comet': 'CometKiwi — больше лучше'}


def labels(dataset):
    return {**LABELS,'comet':'COMET DA — больше лучше'} if dataset.references is not None else LABELS


def leaders(values, metric):
    best = min(values.values()) if metric == 'metricx' else max(values.values())
    return {name for name, value in values.items() if value == best}


def segment_leaders(scores, metric, index):
    return leaders({name: values[index] for name, values in scores[metric].items()}, metric)


def summary(dataset, scores):
    means = {m: {n: statistics.mean(v) for n, v in names.items()} for m, names in scores.items()}
    rows = []
    for name in dataset.translations:
        row = {'Модель': name, 'Сегментов': dataset.count}
        for metric in ('metricx', 'comet'):
            label = labels(dataset)[metric].split(' —')[0]
            if metric not in scores:
                continue
            average = means[metric][name]
            rank = 1 + sum(v < average if metric == 'metricx' else v > average for v in means[metric].values())
            wins = [segment_leaders(scores, metric, i) for i in range(dataset.count)]
            row.update({f'{label}: среднее': average, f'{label}: место': rank, f'{label}: лучших сегментов (включая равные)': sum(name in w for w in wins), f'{label}: равных лучших': sum(name in w and len(w) > 1 for w in wins)})
        if dataset.references is not None and 'metricx' in scores:
            row['Индекс направления, %'] = normalized(mean_square(scores['metricx'][name]))
        row.update(language_columns(dataset))
        rows.append(row)
    return rows


def conclusion(dataset, scores):
    if dataset.references is not None:
        return 'Оценка с эталоном · индекс направления по MetricX' if 'metricx' in scores else 'Оценка с эталоном · COMET DA'
    if not all(m in scores for m in ('metricx', 'comet')):
        return 'Для сопоставления рейтингов нужны результаты обеих метрик.'
    best = {m: leaders({n: statistics.mean(v) for n, v in scores[m].items()}, m) for m in scores}
    if best['metricx'] == best['comet']:
        return 'Обе метрики ставят на первое место: ' + ', '.join(n for n in dataset.translations if n in best['metricx']) + '.'
    return 'Метрики расходятся. Первое место MetricX: ' + ', '.join(sorted(best['metricx'])) + '; CometKiwi: ' + ', '.join(sorted(best['comet'])) + '.'


def segment_flags(dataset, scores, index):
    texts = [v[index] for v in dataset.translations.values()]
    winners = {m: segment_leaders(scores, m, index) for m in scores}
    return {'different': len(set(texts)) > 1, 'disagree': len(winners) == 2 and winners['metricx'] != winners['comet'], 'equal': any(len(set(v[index] for v in names.values())) < len(names) for names in scores.values()), 'warning': any(row == index+1 for row, _, _ in dataset.warnings)}


def segment_rows(dataset, scores, indices=None):
    rows = []
    for i in (range(dataset.count) if indices is None else indices):
        row = {'Сегмент': i+1, 'Исходный текст': dataset.sources[i]}
        if dataset.references is not None:
            row.update({'ID':dataset.segment_ids[i],'Эталон':dataset.references[i]})
        for name, values in dataset.translations.items():
            row[f'{name}: перевод'] = values[i]
            for metric in ('metricx', 'comet'):
                if metric in scores:
                    label = labels(dataset)[metric].split(' —')[0]
                    row[f'{name}: {label}'] = scores[metric][name][i]
        for metric in scores:
            row[f'Лучшие: {labels(dataset)[metric]}'] = ', '.join(n for n in dataset.translations if n in segment_leaders(scores, metric, i))
        row['Предупреждения'] = '; '.join(f'{name}: {message}' for number, name, message in dataset.warnings if number == i+1)
        row.update(language_columns(dataset))
        rows.append(row)
    return rows


def comparison(dataset, scores, a, b, metric):
    rows = []
    wins_a = wins_b = ties = 0
    for i, source in enumerate(dataset.sources):
        x, y = scores[metric][a][i], scores[metric][b][i]
        if x == y:
            ties += 1
        elif (x < y if metric == 'metricx' else x > y):
            wins_a += 1
        else:
            wins_b += 1
        rows.append({'Сегмент': i+1, 'Метрика': labels(dataset)[metric], 'Исходный текст': source, 'Первая модель': a, 'Перевод первой модели': dataset.translations[a][i], 'Оценка первой модели': x, 'Вторая модель': b, 'Перевод второй модели': dataset.translations[b][i], 'Оценка второй модели': y, 'Разница (первая минус вторая)': x-y, 'Абсолютная разница': abs(x-y)})
    for row in rows:
        if dataset.references is not None:
            i=row['Сегмент']-1
            row.update({'ID':dataset.segment_ids[i],'Эталон':dataset.references[i]})
        row.update(language_columns(dataset))
    return {'first': wins_a, 'second': wins_b, 'ties': ties}, sorted(rows, key=lambda r: (-r['Абсолютная разница'], r['Сегмент']))
