"""Local core development runs only; aggregate publication is a separate review step."""

import argparse
import hashlib
import json
from os import environ
import re
from sys import stderr
import time

from .features import ROOT
from .splits import require_development


def reproducibility_metadata():
    from .experiments import reproducibility_metadata as metadata
    return metadata()


def run_core_development(*args, **kwargs):
    from .core_experiments import run_core_development as run
    return run(*args, **kwargs)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Four-fold C-only candidate search; 176 fits')
    parser.add_argument('--scope', default='train')
    parser.add_argument('--run-id')
    parser.add_argument('--roster-only', action='store_true')
    args = parser.parse_args(argv)
    try:
        require_development(args.scope)
        for name in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS'):
            environ[name] = '1'
        from .candidates import candidate_roster
        from .core_experiments import deterministic_json, published_summary, hyperparameter_freeze
        roster = candidate_roster()
        if args.roster_only:
            print(json.dumps(dict(expected_estimator_fits=176, candidates=roster), sort_keys=True))
            return 0
        if args.run_id is None or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]*', args.run_id):
            raise ValueError('A simple, unique run ID is required')
        output = ROOT/'reports/increment2-v1/runs'/args.run_id
        if output.exists(): raise ValueError('Run ID already exists; outputs cannot be overwritten')
        metadata = reproducibility_metadata()
        spec_path = 'config/experiments/core_search-v1.json'
        metadata['source_and_config_hashes'][spec_path] = hashlib.sha256((ROOT/spec_path).read_bytes()).hexdigest()
        timings = []
        started = time.perf_counter()
        def progress(candidate_id, status, fits):
            print(json.dumps(dict(candidate_id=candidate_id, status=status, completed_estimator_fits=fits)), flush=True)
        result = run_core_development(ROOT/'data/processed/increment1-v1', scope=args.scope,
                                      timings=timings, progress=progress)
        metadata['dataset_artifact_hashes'] = result['dataset_artifact_hashes']
        summary = published_summary(result)
        freeze = hyperparameter_freeze(result)
        metadata['baseline_report_sha256'] = hashlib.sha256(
            (ROOT/'reports/increment2-v1/published/development_baselines-v1.json').read_bytes()).hexdigest()
        summary['provenance'] = metadata
        freeze['provenance'] = metadata
        output.mkdir(parents=True, exist_ok=False)
        for filename, value in [('aggregate_metrics.json',result), ('core_candidates-v1.json',summary),
                                ('core_hyperparameters-v1.json',freeze), ('reproducibility.json',metadata),
                                ('runtime.json',dict(duration_seconds=time.perf_counter()-started, folds=timings))]:
            (output/filename).write_bytes(deterministic_json(value))
        print(json.dumps(dict(scope='train_development_only', estimator_fits=176,
                              output=output.relative_to(ROOT).as_posix())), flush=True)
        return 0
    except (ValueError, OSError, KeyError) as exc:
        # Do not print row payloads, dataset contents or local filesystem paths.
        message = 'Only train development scope is permitted' if args.scope != 'train' else type(exc).__name__
        print('Core development rejected: ' + message, file=stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
