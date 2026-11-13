"""Guarded narrow O/U base fit, frozen sigmoid fit and same-cohort assessment.

Numerical dependencies are imported only beyond explicit execution guards.
"""
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
from .controlled_models import canonical,digest
from .wdl_training_contract import TrainingError,read_pinned
from .wdl_training_adapter import INTEGRATION_BLOCKER
from .ou_training_contract import require_ou_spec,validate_subsets,FILES,COUNTS,CLASS_MAPPING
from .training_source_binding import binding_reasons


def calibration_binding(spec,job_id,artifact_sha):
    return dict(method='sigmoid',base_component_id='training-'+job_id+'-ou-raw',
        component_id='training-'+job_id+'-ou-sigmoid',base_selector=['base_pipeline'],calibrated_selector=['model'],
        parent_artifact_sha256=artifact_sha,configuration_sha256=spec['calibration_sha256'],
        fit_partition='validation_calibration',fit_input_sha256=spec['input_hashes']['validation_calibration'],
        frozen_base=True,classes=[0,1])


def valid_metrics(m):
    if not isinstance(m,dict):return False
    for k in ('accuracy','f1','log_loss','brier'):
        if type(m.get(k)) not in (int,float) or not math.isfinite(m[k]) or m[k]<0:return False
    if any(m[k]>1 for k in ('accuracy','f1','brier')):return False
    auc=m.get('roc_auc');reason=m.get('roc_auc_reason')
    return (auc is None and reason=='Both classes required') or (type(auc) in (int,float) and math.isfinite(auc) and 0<=auc<=1 and reason is None)


def check_calibrated(model,base,calibration_type,frozen_type):
    """Same fixed graph/encoded-class semantics as retained prospective checks."""
    def classes(v):
        a=getattr(v,'classes_',None);a=a.tolist() if hasattr(a,'tolist') else a
        return isinstance(a,list) and all(type(n) is int for n in a) and a==[0,1]
    try:
        if (type(model) is not calibration_type or model.method!='sigmoid' or model.ensemble is not False or model.n_jobs!=1
            or type(model.estimator) is not frozen_type or model.estimator.estimator is not base or len(model.calibrated_classifiers_)!=1
            or not classes(base) or not classes(model)):raise ValueError()
        fitted=model.calibrated_classifiers_[0];labels=fitted.classes.tolist() if hasattr(fitted.classes,'tolist') else fitted.classes
        if (fitted.estimator is not model.estimator or fitted.method!='sigmoid' or labels!=[0,1]
            or any(type(n) is not int for n in labels) or len(fitted.calibrators)!=1):raise ValueError()
        c=fitted.calibrators[0]
        for v in (c.a_,c.b_):
            v=v.item() if hasattr(v,'item') else v
            if type(v) not in (int,float) or not math.isfinite(v):raise ValueError()
    except (ValueError,AttributeError,TypeError):raise TrainingError('OU_CALIBRATION_BASE_MISMATCH') from None


class ExistingOuTrainer:
    def train_evaluate(self,spec,parts,stage,job_id):
        require_ou_spec(spec)
        if binding_reasons(spec):raise TrainingError(binding_reasons(spec)[0])
        import importlib.metadata
        import platform
        versions=spec['runtime_versions']
        if {n:platform.python_version() if n=='python' else importlib.metadata.version(n) for n in versions}!=versions:raise TrainingError('TRAINING_RUNTIME_MISMATCH')
        import pandas as pd
        import joblib
        from threadpoolctl import threadpool_limits
        from sklearn.calibration import CalibratedClassifierCV
        from sklearn.frozen import FrozenEstimator
        from epl_models.candidates import _make_pipelines,_fit_models,evaluate_candidate,probability_frame
        from epl_models.validation import calibrate
        from epl_models.validation_data import Partition,require_partition
        from epl_models.features import feature_columns
        from epl_models.metrics import classification_metrics,ORDERS
        if feature_columns('C')!=spec['feature_names'] or ORDERS['ou']!=[0,1]:raise TrainingError('TRAINING_CONFIGURATION_UNSUPPORTED')
        frames={}
        for role in COUNTS:
            rows=parts[role];index=pd.Index([r['match_id'] for r in rows],name='match_id')
            x=pd.DataFrame([r['values'] for r in rows],index=index,columns=spec['feature_names'],dtype=float)
            y=pd.DataFrame({'over_2_5':[r['over_2_5'] for r in rows]},index=index)
            meta=pd.DataFrame([dict(season=r['season'],match_date=r['match_date']) for r in rows],index=index)
            part=Partition(role,x,y,meta);require_partition(part,role);frames[role]=part
        train,cal,selection=(frames[k] for k in COUNTS);candidate=deepcopy(spec['candidate'])
        with threadpool_limits(limits=1):
            fitted=_fit_models(candidate,_make_pipelines(candidate),train.features,train.labels)
            if fitted.status!='ok' or fitted.fit_attempts!=1:raise TrainingError('OU_TRAINING_FAILED')
            base=fitted.models['ou'];before=joblib.hash(base)
            if base.named_steps['preprocess'].fit_rows_!=3040:raise TrainingError('OU_CALIBRATION_BASE_MISMATCH')
            calibrated=calibrate(base,candidate,cal)
            expected={str(k):sum(r['over_2_5']==k for r in parts['validation_calibration']) for k in (0,1)}
            if (calibrated['status']!='available' or calibrated['base_unchanged'] is not True
                or calibrated['fit_rows']!=196 or calibrated['class_counts']!=expected):raise TrainingError('OU_CALIBRATION_UNAVAILABLE')
            model=calibrated['model'];check_calibrated(model,base,CalibratedClassifierCV,FrozenEstimator)
            raw=evaluate_candidate(fitted,selection.features,selection.labels)
            prediction=probability_frame(model,selection.features,'ou')
            sigmoid=classification_metrics(selection.labels['over_2_5'],prediction,order=ORDERS['ou'],task='ou')
            if joblib.hash(base)!=before:raise TrainingError('OU_CALIBRATION_BASE_MISMATCH')
        # Existing artifact format: one classifier wrapper containing both fitted graphs.
        artifact=dict(kind='classifier',candidate=candidate,variant='sigmoid',model=model,base_pipeline=base,
            feature_columns=spec['feature_names'],output_order=[0,1],training_job_id=job_id,training_plan_sha256=digest(spec))
        joblib.dump(artifact,Path(stage)/'ou.joblib')
        return dict(raw=raw,sigmoid=sigmoid,base_state_hash=before,calibration_class_counts=expected)


def assessment(spec,result,job_id,artifact_sha):
    if not isinstance(result,dict) or not valid_metrics(result.get('raw')) or not valid_metrics(result.get('sigmoid')):raise TrainingError('TRAINING_EVALUATION_INVALID')
    state=result.get('base_state_hash');counts=result.get('calibration_class_counts')
    if (not isinstance(state,str) or len(state)!=32 or any(c not in '0123456789abcdef' for c in state)
        or not isinstance(counts,dict) or set(counts)!=set(('0','1'))
        or any(type(v) is not int or v<30 for v in counts.values()) or sum(counts.values())!=196):raise TrainingError('TRAINING_EVALUATION_INVALID')
    return dict(schema_version='ou-training-evaluation-v1',job_id=job_id,plan_sha256=digest(spec),task='ou',processing='sigmoid',
        scope='validation_selection',counts=spec['counts'],input_hashes=spec['input_hashes'],configuration_sha256=spec['configuration_sha256'],
        artifact_sha256=artifact_sha,class_mapping=CLASS_MAPPING,calibration_binding=calibration_binding(spec,job_id,artifact_sha),
        raw=result['raw'],sigmoid=result['sigmoid'],comparison=dict(scope='validation_selection',same_cohort=True,
            cohort_input_sha256=spec['input_hashes']['validation_selection'],rows=184,
            raw_minus_sigmoid_log_loss=result['raw']['log_loss']-result['sigmoid']['log_loss'],selection_changed=False),
        observed=dict(base_fits=1,preprocessing_fit_rows=3040,calibration_fit_rows=196,selection_rows=184,
            calibrated=True,base_unchanged=True,assessed_variants=['raw','sigmoid'],calibration_class_counts=counts,
            base_state_hash=state,base_state_hash_method='joblib.hash/md5'),
        evidence_kind=spec['evidence_kind'],qualification='awaiting_review',integration_blockers=[INTEGRATION_BLOCKER],publishable=False)


def run_training(spec,stage,job_id,*,enabled=False,authorized=False,trainer=None):
    if not enabled or not authorized:raise TrainingError('TRAINING_EXECUTION_DISABLED')
    require_ou_spec(spec)
    if binding_reasons(spec):raise TrainingError(binding_reasons(spec)[0])
    if trainer is None and spec['evidence_kind']!='authorized_training_inputs':raise TrainingError('REAL_TRAINING_INPUTS_NOT_AUTHORIZED')
    stage=Path(stage);buffers={k:read_pinned(stage/n,spec['input_hashes'][k]) for k,n in FILES.items()};parts=validate_subsets(spec,buffers)
    result=(trainer or ExistingOuTrainer()).train_evaluate(deepcopy(spec),parts,stage,job_id)
    if result.get('calibration_class_counts')!={str(k):sum(r['over_2_5']==k for r in parts['validation_calibration']) for k in (0,1)}:
        raise TrainingError('TRAINING_EVALUATION_INVALID')
    artifact=(stage/'ou.joblib').read_bytes();artifact_sha=hashlib.sha256(artifact).hexdigest()
    if not artifact or len(artifact)>16_000_000 or artifact_sha==spec['selected_artifact_sha256']:raise TrainingError('TRAINING_OUTPUT_INVALID')
    for k,n in FILES.items():read_pinned(stage/n,spec['input_hashes'][k])
    e=assessment(spec,result,job_id,artifact_sha);(stage/'evaluation.json').write_bytes(canonical(e))
    return verify_outputs(spec,stage,job_id)


def verify_outputs(spec,stage,job_id):
    """Parent checks content bytes + expected associations, never deserializes."""
    try:
        require_ou_spec(spec);bodies={}
        for n in ('ou.joblib','evaluation.json'):
            p=Path(stage)/n
            if p.is_symlink() or getattr(p.lstat(),'st_file_attributes',0)&0x400:raise ValueError()
            with p.open('rb') as f:body=f.read(16_000_001)
            if not body or len(body)>16_000_000:raise ValueError()
            bodies[n]=body
        artifact_sha=hashlib.sha256(bodies['ou.joblib']).hexdigest();e=json.loads(bodies['evaluation.json'])
        if artifact_sha==spec['selected_artifact_sha256']:raise ValueError()
        calibration=json.loads(read_pinned(Path(stage)/FILES['validation_calibration'],spec['input_hashes']['validation_calibration']))
        if e['observed']['calibration_class_counts']!={str(k):sum(r['over_2_5']==k for r in calibration['rows']) for k in (0,1)}:raise ValueError()
        expected=assessment(spec,dict(raw=e['raw'],sigmoid=e['sigmoid'],base_state_hash=e['observed']['base_state_hash'],
            calibration_class_counts=e['observed']['calibration_class_counts']),job_id,artifact_sha)
        if canonical(e)!=canonical(expected):raise ValueError()
        return dict(artifact_id='training-'+job_id+'-ou',artifact_sha256=artifact_sha,
            evaluation_id='training-'+job_id+'-evaluation',evaluation_sha256=hashlib.sha256(bodies['evaluation.json']).hexdigest(),
            qualification='awaiting_review',integration_blockers=[INTEGRATION_BLOCKER],processing='sigmoid',
            calibration_binding=e['calibration_binding'],assessments=dict(raw=e['raw'],sigmoid=e['sigmoid'],comparison=e['comparison']),observed=e['observed'])
    except (OSError,ValueError,KeyError,TypeError):raise TrainingError('TRAINING_OUTPUT_INVALID') from None
