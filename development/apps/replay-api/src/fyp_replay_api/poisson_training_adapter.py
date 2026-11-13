"""Guarded selected Poisson fit/assessment; no search, calibration or mixed loader."""
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
from .controlled_models import canonical,digest
from .wdl_training_contract import TrainingError,read_pinned
from .wdl_training_adapter import INTEGRATION_BLOCKER
from .poisson_training_contract import require_poisson_spec,validate_subsets,FILES,TARGETS
from .training_source_binding import binding_reasons

METRICS=('home_mae','home_rmse','home_poisson_deviance','away_mae','away_rmse',
    'away_poisson_deviance','mean_poisson_deviance','joint_nll')


class ExistingPoissonTrainer:
    def train_evaluate(self,spec,parts,stage,job_id):
        require_poisson_spec(spec)
        if binding_reasons(spec):raise TrainingError(binding_reasons(spec)[0])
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
        from epl_models.metrics import GOAL_COLUMNS
        if feature_columns('CS')!=spec['feature_names'] or GOAL_COLUMNS!=TARGETS:raise TrainingError('TRAINING_CONFIGURATION_UNSUPPORTED')
        frames={}
        for role,rows in parts.items():
            index=pd.Index([r['match_id'] for r in rows],name='match_id')
            x=pd.DataFrame([r['values'] for r in rows],index=index,columns=spec['feature_names'],dtype=float)
            y=pd.DataFrame({t:[r[t] for r in rows] for t in TARGETS},index=index)
            metadata=pd.DataFrame([dict(season=r['season'],match_date=r['match_date']) for r in rows],index=index)
            part=Partition(role,x,y,metadata);require_partition(part,role);frames[role]=part
        train,evaluation=frames['train'],frames['validation_selection'];candidate=deepcopy(spec['candidate'])
        with threadpool_limits(limits=1):
            fitted=_fit_models(candidate,_make_pipelines(candidate),train.features,train.labels)
            if fitted.status!='ok' or fitted.fit_attempts!=2 or set(fitted.models)!=set(TARGETS):raise TrainingError('POISSON_TRAINING_FAILED')
            if fitted.models[TARGETS[0]] is fitted.models[TARGETS[1]]:raise TrainingError('POISSON_MODEL_ASSOCIATION_INVALID')
            for target in TARGETS:
                p=fitted.models[target].named_steps['preprocess']
                if p.fit_rows_!=3040 or p.feature_set!='CS' or p.scale is not True:raise TrainingError('POISSON_MODEL_ASSOCIATION_INVALID')
            metrics=evaluate_candidate(fitted,evaluation.features,evaluation.labels)
        # Same retained format: both named fitted pipelines in a single goals artifact.
        artifact=dict(kind='goals',candidate=candidate,models=fitted.models,variant='raw',
            feature_columns=spec['feature_names'],target_columns=TARGETS.copy(),
            training_job_id=job_id,training_plan_sha256=digest(spec))
        joblib.dump(artifact,Path(stage)/'goals.joblib')
        return metrics


def model_binding(spec,job_id,artifact_sha):
    return dict(processing='raw',calibration='none',parent_artifact_sha256=artifact_sha,
        configuration_sha256=spec['configuration_sha256'],feature_names=spec['feature_names'],
        fit_partition='train',fit_input_sha256=spec['input_hashes']['train'],
        components=[dict(component_id='training-'+job_id+'-'+t,target=t,selector=['models',t],
            output='expected_'+t,unit='goals per match') for t in TARGETS])


def assessment(spec,metrics,job_id,artifact_sha):
    if (not isinstance(metrics,dict) or set(metrics)!=set(METRICS)
        or any(type(v) not in (int,float) or not math.isfinite(v) or v<0 for v in metrics.values())
        or metrics['mean_poisson_deviance']!=(metrics['home_poisson_deviance']+metrics['away_poisson_deviance'])/2):raise TrainingError('TRAINING_EVALUATION_INVALID')
    return dict(schema_version='poisson-training-evaluation-v1',job_id=job_id,plan_sha256=digest(spec),task='goals',processing='raw',
        scope='validation_selection',counts=spec['counts'],input_hashes=spec['input_hashes'],configuration_sha256=spec['configuration_sha256'],
        artifact_sha256=artifact_sha,target_columns=TARGETS.copy(),model_binding=model_binding(spec,job_id,artifact_sha),metrics=metrics,
        metric_protocol='epl_models.metrics.goal_metrics',
        observed=dict(estimator_fits=2,preprocessing_fit_rows={t:3040 for t in TARGETS},selection_rows=184,calibrated=False,assessed_variants=['raw']),
        evidence_kind=spec['evidence_kind'],qualification='awaiting_review',integration_blockers=[INTEGRATION_BLOCKER],publishable=False)


def run_training(spec,stage,job_id,*,enabled=False,authorized=False,trainer=None):
    if not enabled or not authorized:raise TrainingError('TRAINING_EXECUTION_DISABLED')
    require_poisson_spec(spec)
    if binding_reasons(spec):raise TrainingError(binding_reasons(spec)[0])
    if trainer is None and spec['evidence_kind']!='authorized_training_inputs':raise TrainingError('REAL_TRAINING_INPUTS_NOT_AUTHORIZED')
    stage=Path(stage);buffers={k:read_pinned(stage/n,spec['input_hashes'][k]) for k,n in FILES.items()};parts=validate_subsets(spec,buffers)
    metrics=(trainer or ExistingPoissonTrainer()).train_evaluate(deepcopy(spec),parts,stage,job_id)
    artifact=(stage/'goals.joblib').read_bytes();artifact_sha=hashlib.sha256(artifact).hexdigest()
    if not artifact or len(artifact)>16_000_000 or artifact_sha==spec['selected_artifact_sha256']:raise TrainingError('TRAINING_OUTPUT_INVALID')
    for k,n in FILES.items():read_pinned(stage/n,spec['input_hashes'][k])
    (stage/'evaluation.json').write_bytes(canonical(assessment(spec,metrics,job_id,artifact_sha)))
    return verify_outputs(spec,stage,job_id)


def verify_outputs(spec,stage,job_id):
    """Parent verifies output bytes/associations only; never deserializes or evaluates."""
    try:
        require_poisson_spec(spec);bodies={}
        for n in ('goals.joblib','evaluation.json'):
            p=Path(stage)/n
            if p.is_symlink() or getattr(p.lstat(),'st_file_attributes',0)&0x400:raise ValueError()
            with p.open('rb') as f:body=f.read(16_000_001)
            if not body or len(body)>16_000_000:raise ValueError()
            bodies[n]=body
        artifact_sha=hashlib.sha256(bodies['goals.joblib']).hexdigest();e=json.loads(bodies['evaluation.json'])
        if artifact_sha==spec['selected_artifact_sha256'] or canonical(e)!=canonical(assessment(spec,e['metrics'],job_id,artifact_sha)):raise ValueError()
        return dict(artifact_id='training-'+job_id+'-goals',artifact_sha256=artifact_sha,
            evaluation_id='training-'+job_id+'-evaluation',evaluation_sha256=hashlib.sha256(bodies['evaluation.json']).hexdigest(),
            qualification='awaiting_review',integration_blockers=[INTEGRATION_BLOCKER],processing='raw',
            model_binding=e['model_binding'],metrics=e['metrics'],observed=e['observed'])
    except (OSError,ValueError,KeyError,TypeError):raise TrainingError('TRAINING_OUTPUT_INVALID') from None
