"""Guarded real WDL adapter. Imports/training happen only past explicit guards.
Never calls the mixed-data workflow, model search, calibration or final-test loader.
"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from .controlled_models import canonical,digest,sha
from .wdl_training_contract import TrainingError,read_pinned,validate_subsets,FILES,require_wdl_spec
from .training_source_binding import binding_reasons

OUTPUTS=('wdl.joblib','evaluation.json')
INTEGRATION_BLOCKER='FR42_NEW_ARTIFACT_BINDING_UNSUPPORTED'


class ExistingWdlTrainer:
    def train_evaluate(self,spec,parts,stage,job_id):
        require_wdl_spec(spec)
        if binding_reasons(spec):raise TrainingError(binding_reasons(spec)[0])
        # These imports and calls are NEVER reached by default or by this batch's tests.
        import importlib.metadata
        import platform
        versions=spec['runtime_versions']
        if {n:platform.python_version() if n=='python' else importlib.metadata.version(n) for n in versions}!=versions:raise TrainingError('TRAINING_RUNTIME_MISMATCH')
        import pandas as pd
        import joblib
        from threadpoolctl import threadpool_limits
        from epl_models.candidates import _make_pipelines,_fit_models,evaluate_candidate
        from epl_models.validation_data import Partition,require_partition
        from epl_models.features import feature_columns
        if feature_columns('C')!=spec['feature_names']:raise TrainingError('TRAINING_CONFIGURATION_UNSUPPORTED')
        frames={}
        for role,rows in parts.items():
            index=pd.Index([r['match_id'] for r in rows],name='match_id')
            x=pd.DataFrame([r['values'] for r in rows],index=index,columns=spec['feature_names'],dtype=float)
            y=pd.DataFrame({'result':[r['result'] for r in rows]},index=index)
            metadata=pd.DataFrame([dict(season=r['season'],match_date=r['match_date']) for r in rows],index=index)
            part=Partition(role,x,y,metadata);require_partition(part,role);frames[role]=part
        train,evaluation=frames['train'],frames['validation_selection'];candidate=deepcopy(spec['candidate'])
        with threadpool_limits(limits=1):
            fitted=_fit_models(candidate,_make_pipelines(candidate),train.features,train.labels)
            if fitted.status!='ok' or fitted.fit_attempts!=1:raise TrainingError('WDL_TRAINING_FAILED')
            metrics=evaluate_candidate(fitted,evaluation.features,evaluation.labels)
        artifact=dict(kind='classifier',candidate=candidate,variant='raw',model=fitted.models['wdl'],
            feature_columns=spec['feature_names'],output_order=['H','D','A'],training_job_id=job_id,training_plan_sha256=digest(spec))
        joblib.dump(artifact,stage/'wdl.joblib')
        return metrics


def run_training(spec,stage,job_id,*,enabled=False,authorized=False,trainer=None):
    if not enabled or not authorized:raise TrainingError('TRAINING_EXECUTION_DISABLED')
    require_wdl_spec(spec)
    if binding_reasons(spec):raise TrainingError(binding_reasons(spec)[0])
    if trainer is None and spec['evidence_kind']!='authorized_training_inputs':raise TrainingError('REAL_TRAINING_INPUTS_NOT_AUTHORIZED')
    stage=Path(stage);buffers={key:read_pinned(stage/name,spec['input_hashes'][key]) for key,name in FILES.items()}
    parts=validate_subsets(spec,buffers)
    trainer=trainer or ExistingWdlTrainer()
    metrics=trainer.train_evaluate(deepcopy(spec),parts,stage,job_id)
    for name in ('accuracy','macro_f1','log_loss','brier'):
        if type(metrics.get(name)) not in (int,float) or not __import__('math').isfinite(metrics[name]) or metrics[name]<0:raise TrainingError('TRAINING_EVALUATION_INVALID')
    if metrics['accuracy']>1 or metrics['macro_f1']>1 or metrics['brier']>2:raise TrainingError('TRAINING_EVALUATION_INVALID')
    artifact=(stage/'wdl.joblib').read_bytes()
    if not artifact or len(artifact)>16_000_000 or hashlib.sha256(artifact).hexdigest()==spec['selected_artifact_sha256']:raise TrainingError('TRAINING_OUTPUT_INVALID')
    # Verify immutable staged inputs again after the injected/real trainer returned.
    for key,name in FILES.items():read_pinned(stage/name,spec['input_hashes'][key])
    evaluation=dict(schema_version='wdl-training-evaluation-v1',job_id=job_id,plan_sha256=digest(spec),task='wdl',processing='raw',
        scope='validation_selection',counts=spec['counts'],input_hashes=spec['input_hashes'],configuration_sha256=spec['configuration_sha256'],
        artifact_sha256=hashlib.sha256(artifact).hexdigest(),metrics=metrics,evidence_kind=spec['evidence_kind'],qualification='awaiting_review',
        integration_blockers=[INTEGRATION_BLOCKER],publishable=False)
    (stage/'evaluation.json').write_bytes(canonical(evaluation))
    return verify_outputs(spec,stage,job_id)


def verify_outputs(spec,stage,job_id):
    """Parent-side byte/association verification, no deserialization or metric computation."""
    try:
        bodies={}
        for name in OUTPUTS:
            p=Path(stage)/name
            if p.is_symlink() or getattr(p.lstat(),'st_file_attributes',0)&0x400:raise ValueError()
            with p.open('rb') as f:body=f.read(16_000_001)
            if not body or len(body)>16_000_000:raise ValueError()
            bodies[name]=body
        artifact_sha=hashlib.sha256(bodies['wdl.joblib']).hexdigest();e=json.loads(bodies['evaluation.json'])
        if (artifact_sha==spec['selected_artifact_sha256'] or e['schema_version']!='wdl-training-evaluation-v1'
            or e['job_id']!=job_id or e['plan_sha256']!=digest(spec) or e['input_hashes']!=spec['input_hashes']
            or e['configuration_sha256']!=spec['configuration_sha256'] or e['counts']!=spec['counts']
            or e['artifact_sha256']!=artifact_sha or e['task']!='wdl' or e['processing']!='raw' or e['scope']!='validation_selection'
            or e['evidence_kind']!=spec['evidence_kind'] or e['qualification']!='awaiting_review' or e['publishable'] is not False
            or e['integration_blockers']!=[INTEGRATION_BLOCKER]):raise ValueError()
        metrics=e['metrics']
        if any(type(metrics[k]) not in (int,float) or not __import__('math').isfinite(metrics[k]) or metrics[k]<0 for k in ('accuracy','macro_f1','log_loss','brier')):raise ValueError()
        if metrics['accuracy']>1 or metrics['macro_f1']>1 or metrics['brier']>2:raise ValueError()
        return dict(artifact_id='training-'+job_id+'-wdl',artifact_sha256=artifact_sha,
            evaluation_id='training-'+job_id+'-evaluation',evaluation_sha256=hashlib.sha256(bodies['evaluation.json']).hexdigest(),
            qualification='awaiting_review',integration_blockers=[INTEGRATION_BLOCKER])
    except (OSError,ValueError,KeyError,TypeError):raise TrainingError('TRAINING_OUTPUT_INVALID') from None
