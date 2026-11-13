"""Development references only. No validation or test evaluation command."""

import argparse
import json
from os import environ
from sys import stderr
import re
from pathlib import Path

from .splits import require_development


def run_development(*args,**kwargs):
    # Import after CLI sets native thread environment.
    from .experiments import run_development as run
    return run(*args,**kwargs)


def main(argv=None):
    parser=argparse.ArgumentParser(description='Development-only fold-fitted reference baselines')
    parser.add_argument('--scope',default='train')
    parser.add_argument('--run-id',required=True)
    args=parser.parse_args(argv)
    try:
        require_development(args.scope)
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]*',args.run_id): raise ValueError('Invalid run ID')
        root=Path(__file__).resolve().parents[2]
        output=root/'reports/increment2-v1/runs'/args.run_id
        if output.exists(): raise ValueError('Run ID already exists; outputs cannot be overwritten')
        for variable in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS'):
            environ[variable]='1'
        from .experiments import reproducibility_metadata
        from .data import _hash
        metadata=reproducibility_metadata()
        folder=root/'data/processed/increment1-v1'
        result=run_development(folder,scope=args.scope)
        metadata['dataset_artifact_hashes']={name:_hash(folder/name) for name in
                                            ('matches.csv','features.csv','labels.csv','splits.csv')}
        output.mkdir(parents=True,exist_ok=False)
        for filename,value in [('aggregate_metrics.json',result),('reproducibility.json',metadata)]:
            (output/filename).write_text(json.dumps(value,indent=2,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf-8')
        print(json.dumps({'scope':'train','folds':4,'training_rows':result['rows'],
                          'output':output.relative_to(root).as_posix()}))
        return 0
    except (ValueError,OSError,KeyError) as exc:
        # No row payloads are included in the errors from the data layer.
        print('Development run rejected: '+str(exc),file=stderr)
        return 2
