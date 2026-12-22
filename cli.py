"""Windows CLI. stdout contains JSON, diagnostics go to stderr."""
import argparse
import json
import os
import sys
from pathlib import Path
from getpass import getpass

from benchmark.connections import load_connections
from benchmark.corpus import DEFAULT_CORPUS, DEFAULT_PAIR, PROMPT, parallel_cases, scored_table, corpus_id
from benchmark.experiment import Experiment, SourceCase
from benchmark.index import report
from benchmark.languages import validate_pair
from benchmark.runner import Job
from benchmark.translation_api import GenerationSettings, test_connection

def emit(obj):
    print(json.dumps(obj,ensure_ascii=False,allow_nan=False,indent=2))

def main():
    parser=argparse.ArgumentParser(description='Бенчмарк переводов с эталонами')
    commands=parser.add_subparsers(dest='action',required=True)
    for command in ('check','run'):
        sub=commands.add_parser(command)
        sub.add_argument('corpus',type=Path,nargs='?',default=DEFAULT_CORPUS,help='По умолчанию data/corpus.xlsx')
        sub.add_argument('--pairs',nargs='+',help='en-ru ru-en tr-en en-tr tr-ru ru-tr')
    sub.add_argument('--models',nargs='+',required=True,help='Названия из connections.json')
    sub.add_argument('--connections',type=Path)
    sub.add_argument('--disable-reasoning',action='store_true')
    sub.add_argument('--max-tokens',type=int,default=1024)
    sub.add_argument('--timeout',type=int,default=90)
    sub.add_argument('--send',action='store_true',help='Разрешить отправку оригиналов и проверку API')
    score=commands.add_parser('score')
    score.add_argument('tables',nargs='+',help='ru-en=table.csv en-ru=table2.docx')
    for cmd in (sub,score):
        cmd.add_argument('--with-comet',action='store_true',help='Дополнительно запустить COMET с эталоном')
    args=parser.parse_args()
    metrics=['comet','metricx'] if getattr(args,'with_comet',False) else ['metricx']
    if args.action=='score':
        datasets={}
        cases=[]
        for spec in args.tables:
            pair,file=spec.split('=',1)
            src,tgt=pair.split('-')
            validate_pair(src,tgt,metrics)
            if pair in datasets:
                raise ValueError('Повтор направления '+pair)
            path=Path(file)
            d=scored_table(path.name,path.read_bytes(),src,tgt)
            datasets[pair]=d
            cases.append(SourceCase(pair,src,tgt,tuple(d.sources),path.name,tuple(d.references),d.segment_ids))
        names=list(dict.fromkeys(n for d in datasets.values() for n in d.translations))
        runs={}
        for key,d in datasets.items():
            job=Job(d,metrics)
            job.run()
            runs[key]=job.snapshot()
        result=report(cases,names,runs)
        result['runs']={k:{'id':v['id'],'errors':v['errors']} for k,v in runs.items()}
        emit(result)
        return int(any(v['errors'] for v in runs.values()) or any(r['Индекс, %'] is None for r in result['models']))
    pairs=[p.replace('-','->') for p in args.pairs] if args.pairs else [DEFAULT_PAIR]
    cases=parallel_cases(args.corpus.name,args.corpus.read_bytes(),pairs,metrics)
    plan={'corpus':corpus_id(cases),'segments':{c.id:len(c.sources) for c in cases}}
    if args.action=='check':
        emit(plan)
        return 0
    profiles={c.name:c for c in load_connections(args.connections)}
    if len(set(args.models))!=len(args.models) or not set(args.models)<=profiles.keys():
        raise ValueError('Проверьте названия моделей и отсутствие повторов в --models.')
    settings=GenerationSettings(PROMPT,args.max_tokens,None,args.timeout,args.disable_reasoning).validate()
    chosen=[profiles[n] for n in args.models]
    plan.update(endpoints=[c.url for c in chosen],models=args.models,requests=sum(plan['segments'].values())*len(chosen),probes=len(chosen),settings=settings.public())
    if not args.send:
        emit(plan)
        return 0
    connections=[]
    for i,c in enumerate(chosen,1):
        if c.auth!='none':
            key=os.getenv(f'BENCHMARK_KEY_{i}')
            if not key and sys.stdin.isatty():
                key=getpass(f'Ключ {c.name}: ')
            c=c.with_secret(key or '')
        connections.append(c.validate())
    experiment=Experiment(cases,connections,settings,metrics)
    for connection in connections:
        test_connection(connection,settings)
    experiment.start()
    try:
        while experiment.thread.is_alive():
            experiment.thread.join(0.3)
    except KeyboardInterrupt:
        experiment.stop()
        experiment.thread.join()
        raise
    state=experiment.snapshot()
    emit({'status':state['status'],'file':str(experiment.directory/'experiment.json'),
          'errors':state['errors'],'index':report(cases,args.models,state['evaluations'])})
    return int(state['status']!='Завершено')

if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as exc:
        print(str(exc),file=sys.stderr)
        sys.exit(1)
