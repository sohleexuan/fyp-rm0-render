"""Review-pending validation selection; deliberately no final-test entry point."""

import argparse
import hashlib
import json
from os import environ
import re
from sys import stderr
import time

from .validation_data import load_validation_workflow,preflight,reject_final_test,BASE_COMMIT
from .features import ROOT


def main(argv=None):
    parser=argparse.ArgumentParser(description='Preregistered validation-only component selection')
    parser.add_argument('--scope',default='validation')
    parser.add_argument('--run-id')
    parser.add_argument('--preflight-only',action='store_true')
    args=parser.parse_args(argv)
    try:
        if args.scope!='validation':reject_final_test()
        for name in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS'):environ[name]='1'
        folder=ROOT/'data/processed/increment1-v1'
        if args.preflight_only:
            checked=preflight(folder)
            print(json.dumps({k:v for k,v in checked.items() if k!='routing'},sort_keys=True));return 0
        if args.run_id is None or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]*',args.run_id):raise ValueError('Invalid run ID')
        output=ROOT/'reports/increment2-v1/runs'/args.run_id
        binaries=ROOT/'artifacts/increment2-v1'/args.run_id
        if output.exists() or binaries.exists():raise ValueError('Run already exists; cannot overwrite')
        from .experiments import reproducibility_metadata
        from .core_experiments import deterministic_json
        from .validation import run_validation,reload_artifact,artifact_prediction,_derived_predictions,_score
        import joblib
        import pandas as pd
        provenance=reproducibility_metadata()
        config='config/experiments/validation_selection-v1.json'
        provenance['source_and_config_hashes'][config]=hashlib.sha256((ROOT/config).read_bytes()).hexdigest()
        parts,checked=load_validation_workflow(folder)
        provenance['frozen_input_hashes']=checked['input_hashes'];provenance['dataset_artifact_hashes']=checked['dataset_hashes']
        provenance['preflight_base_commit']=BASE_COMMIT
        started=time.perf_counter()
        result=run_validation(parts,progress=lambda identity:print(json.dumps({'completed_base_configuration':identity}),flush=True))
        binaries.mkdir(parents=True,exist_ok=False)
        artifact_hashes={};artifact_paths={};loaded={}
        for role,artifact in result['artifacts'].items():
            path=binaries/(role+'.joblib');joblib.dump(artifact,path,compress=0)
            loaded[role]=reload_artifact(path,artifact,parts['validation_selection'])
            artifact_hashes[role]=hashlib.sha256(path.read_bytes()).hexdigest()
            artifact_paths[role]=path.relative_to(ROOT).as_posix()
        # One canonical goal artifact supplies every derived output, including after reload.
        goal_rates=artifact_prediction(loaded['goals'],parts['validation_selection'])
        derived,_=_derived_predictions(goal_rates,parts['validation_selection'])
        for task,original in result['selected_predictions'].items():
            actual=goal_rates if task=='goals' else artifact_prediction(loaded[task],parts['validation_selection']) if task in loaded else derived[task]
            pd.testing.assert_frame_equal(original,actual,check_exact=True)
            expected=result['manifest']['selected_components'][task]['metrics']
            if _score(parts['validation_selection'],actual,task)!=expected:raise ValueError('Selected reload metric mismatch')
        manifest=result['manifest'];manifest['provenance']=provenance
        manifest['artifact_hashes']=artifact_hashes;manifest['artifact_reload_verified']=True
        manifest['artifact_prediction_tolerance']=0
        result['aggregate']['provenance']=provenance
        output.mkdir(parents=True,exist_ok=False)
        payloads={'validation_metrics-v1.json':result['aggregate'],
                  'validation_feature_support-v1.json':dict(scope='validation_selection',comparisons=result['feature_support'],provenance=provenance),
                  'calibration_comparison-v1.json':dict(scope='validation_selection',comparisons=result['calibration'],provenance=provenance),
                  'selection_manifest-v1.json':manifest,'reproducibility.json':provenance,
                  'artifact_registry.json':dict(paths=artifact_paths,sha256=artifact_hashes,reload_exact=True),
                  'runtime.json':dict(duration_seconds=time.perf_counter()-started)}
        for name,value in payloads.items():(output/name).write_bytes(deterministic_json(value))
        print(json.dumps(dict(output=output.relative_to(ROOT).as_posix(),status='review_pending',
                              selected={k:v['id'] for k,v in manifest['selected_components'].items()},reload_exact=True)),flush=True)
        return 0
    except (ValueError,OSError,KeyError,AssertionError) as exc:
        print('Validation rejected: '+('Final test remains prohibited' if args.scope!='validation' else type(exc).__name__),file=stderr)
        return 2


if __name__=='__main__':raise SystemExit(main())
