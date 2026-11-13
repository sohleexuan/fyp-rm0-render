"""Development ablation only; no calibration, validation evaluation or final selection."""

import argparse
import hashlib
import json
from os import environ
import re
from sys import stderr
import time

from .splits import require_development


def run_ablation(*args,**kwargs):
    from .ablation import run_ablation as run
    return run(*args,**kwargs)


def main(argv=None):
    parser=argparse.ArgumentParser(description='Four-fold frozen-parameter feature ablation')
    parser.add_argument('--scope',default='train')
    parser.add_argument('--run-id')
    parser.add_argument('--roster-only',action='store_true')
    args=parser.parse_args(argv)
    try:
        require_development(args.scope)
        for name in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS'):
            environ[name]='1'
        from .ablation import (ablation_roster,make_shortlist,compact_report,FREEZE_COMMIT,
                               FREEZE_PATH,CORE_PATH,FEATURE_PATH)
        from .features import ROOT
        from .experiments import reproducibility_metadata
        from .core_experiments import deterministic_json
        roster=ablation_roster()
        if args.roster_only:
            print(json.dumps(dict(configurations=28,estimator_fits=128,candidates=roster),sort_keys=True))
            return 0
        if args.run_id is None or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]*',args.run_id):
            raise ValueError('A simple unique run ID is required')
        output=ROOT/'reports/increment2-v1/runs'/args.run_id
        if output.exists():raise ValueError('Run ID exists; no overwrite permitted')
        provenance=reproducibility_metadata()
        for path in (FREEZE_PATH,CORE_PATH,FEATURE_PATH,'config/experiments/ablation-v1.json'):
            provenance['source_and_config_hashes'][path]=hashlib.sha256((ROOT/path).read_bytes()).hexdigest()
        provenance['freeze_source_commit']=FREEZE_COMMIT
        durations=[];started=time.perf_counter()
        def progress(identity,status,fits):
            print(json.dumps(dict(candidate_id=identity,status=status,completed_estimator_fits=fits)),flush=True)
        result=run_ablation(ROOT/'data/processed/increment1-v1',scope=args.scope,progress=progress,timings=durations)
        provenance['dataset_artifact_hashes']=result['dataset_artifact_hashes']
        shortlist=make_shortlist(result['candidates'],provenance['source_and_config_hashes'])
        shortlist['provenance']=provenance
        report=compact_report(result);report['provenance']=provenance
        output.mkdir(parents=True,exist_ok=False)
        for name,value in [('aggregate_metrics.json',result),('feature_ablation-v1.json',report),
                           ('experimental_validation_shortlist-v1.json',shortlist),('reproducibility.json',provenance),
                           ('runtime.json',dict(duration_seconds=time.perf_counter()-started,folds=durations))]:
            (output/name).write_bytes(deterministic_json(value))
        print(json.dumps(dict(scope='train_development_only',estimator_fits=128,output=output.relative_to(ROOT).as_posix())))
        return 0
    except (ValueError,OSError,KeyError) as exc:
        message='Only train development scope is permitted' if args.scope!='train' else type(exc).__name__
        print('Ablation rejected: '+message,file=stderr)
        return 2


if __name__=='__main__':
    raise SystemExit(main())
