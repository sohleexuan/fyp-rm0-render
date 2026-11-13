"""Explicit local WDL pilot composition; no HTTP/launcher/default enablement."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from concurrent.futures import TimeoutError
from . import wdl_pilot_policy as policy
from .controlled_models import digest,canonical
from .wdl_history import SUBSET,POLICY
from .wdl_training_contract import TrainingError,FILES,selected_plan,read_pinned,verify_execution_sources

REQUEST_ID='463f5912-340c-4b0c-b049-272047761729'
_unresolved_service=None


def template():
    """Only called after explicit action guards; reads fixed metadata/code only."""
    from .admin_model_versions import ModelVersionService
    plan=selected_plan(ModelVersionService(root=policy.DEVELOPMENT_ROOT.parent/'fyp'))
    plan.spec=deepcopy(plan.spec)
    plan.spec.update(plan_id=policy.PILOT_ID,evidence_kind='authorized_training_inputs',
        subset_schema_version=SUBSET,history_policy=POLICY,
        pilot_application_source_hashes={n:hashlib.sha256((policy.DEVELOPMENT_ROOT/'apps/replay-api'/n).read_bytes()).hexdigest() for n in policy.TOOL_SOURCES})
    policy.install_qualification(plan.spec)
    verify_execution_sources(plan.spec,plan.execution_root)
    for name,h in plan.spec['adapter_source_hashes'].items():read_pinned(plan.wrapper_files[name],h,2_000_000)
    return plan


def export_pilot_inputs():
    if policy.EXPORT_ENABLED is not True:raise TrainingError('WDL_PILOT_EXPORT_DISABLED')
    if policy.SOURCE_QUALIFICATION is None:raise TrainingError('WDL_PILOT_SOURCE_QUALIFICATION_MISSING')
    try:grant=policy.input_grant()
    except ValueError as error:raise TrainingError(str(error)) from None
    plan=template()
    plan.spec['pilot_input_authorization']=deepcopy(grant)
    from .wdl_pilot_inputs import build_export
    return build_export(plan.spec,policy.DEVELOPMENT_ROOT.parent/'fyp/data/processed/increment1-v1',policy.PILOT_ROOT/'inputs',grant,enabled=True)


def retained_plan():
    """Source verification precedes even export-manifest/input inspection."""
    plan=template()
    try:grant=policy.input_grant(require_hashes=True)
    except ValueError as error:raise TrainingError(str(error)) from None
    folder=policy.PILOT_ROOT/'inputs'
    manifest=json.loads(read_pinned(folder/'export-manifest.json',grant['export_manifest_sha256'],262144))
    if manifest.get('schema_version')!='wdl-pilot-export-v1' or manifest.get('input_hashes')!=grant['input_hashes'] or manifest.get('history_policy')!=POLICY:raise TrainingError('WDL_PILOT_EXPORT_BINDING_INVALID')
    plan.spec['input_hashes']=deepcopy(grant['input_hashes'])
    plan.spec['pilot_input_authorization']=deepcopy(grant)
    plan.input_files={k:folder/n for k,n in FILES.items()};plan.inputs_authorized=True
    return plan,grant


def run_pilot():
    global _unresolved_service
    if policy.EXECUTION_ENABLED is not True or policy.EXECUTION_AUTHORIZED is not True:raise TrainingError('TRAINING_EXECUTION_DISABLED')
    if _unresolved_service is not None:raise TrainingError('TRAINING_CLEANUP_UNCONFIRMED')
    if policy.SOURCE_QUALIFICATION is None:raise TrainingError('WDL_PILOT_SOURCE_QUALIFICATION_MISSING')
    plan,grant=retained_plan()
    if plan.blockers():raise TrainingError(plan.blockers()[0])
    from .wdl_pilot_inputs import safe
    directory=safe(policy.PILOT_ROOT/'jobs');directory.mkdir(parents=True,exist_ok=True)
    from .wdl_training import configured_training_service
    service=configured_training_service(plan,directory,policy.DEVELOPMENT_ROOT,enabled=True,execution_authorized=True)
    _unresolved_service=service;owned=[]
    factory=service.runner_factory
    def construct():
        runner=factory();owned.append(runner);return runner
    service.runner_factory=construct
    try:
        # One fixed request identity; other retained pilot jobs are not adopted.
        if any(j['request_id']!=REQUEST_ID for j in service.store.read()):raise TrainingError('WDL_PILOT_ALREADY_ATTEMPTED')
        receipt=service.start(dict(plan_id=plan.spec['plan_id'],dataset_snapshot_id=plan.spec['dataset_snapshot_id'],
            configuration_id=plan.spec['configuration_id'],plan_sha256=plan.fingerprint,request_id=REQUEST_ID),grant['authorized_identity'])
        if service._pool:
            try:service._pool.submit(lambda:None).result(timeout=135)
            except TimeoutError:
                service.interrupt(receipt['job']['job_id']);raise TrainingError('TRAINING_TIMEOUT') from None
        jobs=service.jobs();job=next(j for j in jobs if j['job_id']==receipt['job']['job_id'])
        result=dict(accepted=True,reused=receipt['reused'],job=job,publishable=False,predictions_available=False,strict_snapshot_passed=False)
        folder=policy.PILOT_ROOT/'diagnostics';folder.mkdir(parents=True,exist_ok=True)
        # Exclusive evidence writes; immutable job/output retention is authoritative.
        path=folder/(job['job_id']+'-receipt.json')
        if not path.exists():
            with path.open('xb') as stream:stream.write(canonical(result))
        if job['state']!='succeeded':raise TrainingError(job['reason_code'] or 'WDL_PILOT_NOT_SUCCEEDED')
        return result
    finally:
        service.close()
        clean=all(getattr(r,'child',None) is None and not getattr(r,'cleanup_pending',False) for r in owned)
        if 'receipt' in locals():
            folder=policy.PILOT_ROOT/'diagnostics';folder.mkdir(parents=True,exist_ok=True)
            path=folder/(receipt['job']['job_id']+'-process.json')
            if not path.exists():
                with path.open('xb') as stream:stream.write(canonical(dict(cleanup_confirmed=clean,records=[r.records for r in owned])))
        if clean:_unresolved_service=None
        else:raise TrainingError('TRAINING_CLEANUP_UNCONFIRMED')


def main(action,argv=None):
    import argparse
    parser=argparse.ArgumentParser(description='Default-disabled, server-owned WDL pilot only.')
    parser.add_argument('--plan-id',choices=[policy.PILOT_ID],required=True)
    parser.add_argument('--execute-once',action='store_true')
    args=parser.parse_args(argv)
    if not args.execute_once:raise TrainingError('TRAINING_EXECUTION_DISABLED')
    value=export_pilot_inputs() if action=='export' else run_pilot() if action=='pilot' else None
    if value is None:raise TrainingError('WDL_PILOT_ACTION_INVALID')
    print(json.dumps(value,allow_nan=False))
