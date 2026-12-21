"""Proposed MetricX reference index. Equal weight per direction."""
from math import sqrt, fsum
from .corpus import corpus_id

VERSION = 'metricx-ref-rms-v1'

def mean_square(values):
    if not values or any(type(x) not in (int,float) or not 0 <= x <= 25 for x in values):
        raise ValueError('Нужны полные оценки MetricX от 0 до 25.')
    return fsum(x*x for x in values)/len(values)

def normalized(mse):
    return 100 - 4*sqrt(mse)

def report(cases,names,evaluations):
    if not cases or not all(c.references for c in cases):
        return None
    pairs = [c.source_language+'→'+c.target_language for c in cases]
    if len(set(pairs))!=len(pairs):
        raise ValueError('Направления не должны повторяться.')
    rows=[]
    for name in names:
        squares={}
        for case,pair in zip(cases,pairs):
            scores=evaluations.get(case.id,{}).get('scores',{}).get('metricx',{}).get(name)
            if scores and len(scores)==len(case.sources):
                squares[pair]=mean_square(scores)
        total=normalized(fsum(squares.values())/len(cases)) if len(squares)==len(cases) else None
        rows.append({'Модель':name,'Индекс, %':total,
                     **{p:normalized(squares[p]) if p in squares else None for p in pairs},
                     'Охват':f'{len(squares)}/{len(cases)}'})
    rows.sort(key=lambda r:(r['Индекс, %'] is None,-(r['Индекс, %'] or 0)))
    return {'formula':VERSION,'corpus':corpus_id(cases),'models':rows}
