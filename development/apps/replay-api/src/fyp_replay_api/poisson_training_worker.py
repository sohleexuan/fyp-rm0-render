"""Explicit default-off Poisson worker; source verification precedes numerical imports."""
import json
import os
from pathlib import Path
import sys
from .controlled_models import digest
from .wdl_training_contract import TrainingError,read_pinned,verify_execution_sources

PROJECT_ROOT=Path(__file__).resolve().parents[4].parent/'fyp'


def main():
    if os.environ.get('FYP_POISSON_TRAINING_ENABLED')!='1' or os.environ.get('FYP_POISSON_TRAINING_AUTHORIZED')!='1':raise TrainingError('TRAINING_EXECUTION_DISABLED')
    path=Path(sys.argv[1]);r=json.loads(path.read_text(encoding='utf-8'));stage=path.parent.parent
    if stage.name!=r['job_id'] or stage.parent.name!='staging' or digest(r['spec'])!=r['plan_sha256']:raise TrainingError('TRAINING_PLAN_CHANGED')
    from .poisson_training_contract import WRAPPERS,require_poisson_spec
    require_poisson_spec(r['spec'])
    if set(r['spec']['adapter_source_hashes'])!=set(WRAPPERS):raise TrainingError('TRAINING_PLAN_CHANGED')
    for n,h in r['spec']['adapter_source_hashes'].items():read_pinned(Path(__file__).parent/n,h,2_000_000)
    verify_execution_sources(r['spec'],PROJECT_ROOT)
    from .poisson_training_adapter import run_training
    outputs=run_training(r['spec'],stage,r['job_id'],enabled=True,authorized=True)
    print(json.dumps(dict(job_id=r['job_id'],plan_sha256=r['plan_sha256'],outputs=outputs),allow_nan=False))


if __name__=='__main__':main()
