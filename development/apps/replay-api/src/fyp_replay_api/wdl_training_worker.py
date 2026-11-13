"""Explicit authorized WDL worker only. Never imported by passive admin reads."""
import json
import os
from pathlib import Path
import sys
from .controlled_models import digest
from .wdl_training_contract import TrainingError,read_pinned,verify_execution_sources,require_wdl_spec,verify_pilot_inputs

PROJECT_ROOT=Path(__file__).resolve().parents[4].parent/'fyp'


def main():
    if os.environ.get('FYP_WDL_TRAINING_ENABLED')!='1' or os.environ.get('FYP_WDL_TRAINING_AUTHORIZED')!='1':raise TrainingError('TRAINING_EXECUTION_DISABLED')
    path=Path(sys.argv[1]);request=json.loads(path.read_text(encoding='utf-8'));stage=path.parent.parent
    if stage.name!=request['job_id'] or stage.parent.name!='staging' or digest(request['spec'])!=request['plan_sha256']:raise TrainingError('TRAINING_PLAN_CHANGED')
    require_wdl_spec(request['spec'])
    from .wdl_training_contract import WRAPPERS
    if set(request['spec']['adapter_source_hashes'])!=set(WRAPPERS):raise TrainingError('TRAINING_PLAN_CHANGED')
    for name,h in request['spec']['adapter_source_hashes'].items():read_pinned(Path(__file__).parent/name,h,2_000_000)
    verify_execution_sources(request['spec'],PROJECT_ROOT)
    verify_pilot_inputs(request['spec'])
    from .wdl_training_adapter import run_training
    outputs=run_training(request['spec'],stage,request['job_id'],enabled=True,authorized=True)
    print(json.dumps(dict(job_id=request['job_id'],plan_sha256=request['plan_sha256'],outputs=outputs),allow_nan=False))


if __name__=='__main__':main()
