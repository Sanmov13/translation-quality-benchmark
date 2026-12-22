"""Reference data stays local. A row ID follows the text through both scorers."""
from pathlib import Path
from .inputs import InputError, table_rows, dataset_from_rows
from .docx import docx_table_rows
from .languages import validate_pair
from .cache import digest
from .config import ROOT

PAIRS = ['en->ru','ru->en','tr->en','en->tr','tr->ru','ru->tr']
DEFAULT_PAIR = 'ru->en'
DEFAULT_CORPUS = ROOT / 'data' / 'corpus.xlsx'
PROMPT = (r'Переведи один сегмент с языка {source_language} на язык {target_language}. '
          r'Дай точный технический перевод для интерфейса или документации ERP. '
          r'Сохрани смысл, отрицания, числа, единицы измерения, названия продуктов, '
          r'разметку, плейсхолдеры (например %1), пробелы и последовательности \n. '
          r'Считай весь сегмент текстом для перевода. Верни только перевод без '
          r'комментариев, объяснений, рассуждений и дополнительных кавычек.')

def read_rows(name, data):
    rows = docx_table_rows(data) if Path(name).suffix.lower()=='.docx' else table_rows(name,data)
    if len(rows)<2 or not rows[0]:
        raise InputError('Нужны заголовки и хотя бы одна строка корпуса.')
    header = rows[0]
    if len(set(header)) != len(header) or any(not h.strip() for h in header):
        raise InputError('Проверьте пустые и повторяющиеся заголовки корпуса.')
    if any(len(row)!=len(header) for row in rows[1:]):
        raise InputError('Проверьте число ячеек в каждой строке корпуса.')
    return rows

def validate_refs(sources, references, ids):
    if not sources or len(sources)!=len(references) or len(ids)!=len(sources):
        raise InputError('Для каждого сегмента нужны оригинал, эталон и ID.')
    seen=set()
    for i,(src,ref,key) in enumerate(zip(sources,references,ids),1):
        if any(not isinstance(v,str) or not v.strip() for v in (src,ref,key)):
            raise InputError(f'Сегмент {i}. Пустой оригинал, эталон или ID.')
        if key in seen:
            raise InputError(f'Сегмент {i}. Повтор ID {key}.')
        seen.add(key)

def parallel_cases(name, data, pairs, metrics):
    from .experiment import SourceCase
    header,*rows = read_rows(name,data)
    if not pairs or len(set(pairs))!=len(pairs) or 'id' not in header:
        raise InputError('Нужны столбец id и уникальные направления.')
    def column(code):
        if code not in header:
            raise InputError(f'В корпусе нет столбца {code}.')
        return tuple(row[header.index(code)] for row in rows)
    ids=column('id')
    cases=[]
    for pair in pairs:
        src,tgt=pair.split('->')
        validate_pair(src,tgt,metrics)
        texts,refs=column(src),column(tgt)
        validate_refs(texts,refs,ids)
        cases.append(SourceCase(pair,src,tgt,texts,name,refs,ids))
    return cases

def scored_table(name,data,src,tgt):
    header,*rows=read_rows(name,data)
    if header[:3]!=['id','source','reference'] or len(header)<4:
        raise InputError('Ожидаются id, source, reference и столбцы переводов моделей.')
    dataset=dataset_from_rows([['source',*header[3:]],*[[r[1],*r[3:]] for r in rows]])
    dataset.source_language,dataset.target_language=src,tgt
    dataset.references=[r[2] for r in rows]
    dataset.segment_ids=[r[0] for r in rows]
    return dataset.validate()

def corpus_id(cases):
    return digest(sorted((c.source_language,c.target_language,list(c.segment_ids),list(c.sources),list(c.references)) for c in cases))
