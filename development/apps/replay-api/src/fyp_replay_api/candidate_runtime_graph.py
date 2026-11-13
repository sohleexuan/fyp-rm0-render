"""Candidate-specific fitted checks, never training-statistics recomputation.

state_digest is the retained inspection's canonical primitive protocol. No model
serialization, training data, historical manifest summary or numerical evaluator.
"""
from types import SimpleNamespace
from .controlled_models import digest
from .candidate_runtime_policy import require


def dependencies():
    import numpy as np
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler
    from sklearn.linear_model import LogisticRegression
    from epl_models.preprocessing import ModelPreprocessor
    return SimpleNamespace(**locals())


def state_digest(pipeline,api):
    np=api.np;types=(api.Pipeline,api.ModelPreprocessor,api.StandardScaler,api.LogisticRegression)
    def primitive(v):
        if type(v) in (str,int,bool,type(None)):return v
        if type(v) is float:
            require(np.isfinite(v),'INSPECTION_NONFINITE_STATE');return v
        if isinstance(v,np.ndarray):
            return dict(array_dtype=str(v.dtype),shape=list(v.shape),values=primitive(v.tolist()))
        if isinstance(v,np.generic):return primitive(v.item())
        if type(v) in (tuple,list):return [primitive(x) for x in v]
        if type(v) is dict:
            require(all(type(k) is str for k in v),'INSPECTION_STATE_KEY');return {k:primitive(x) for k,x in v.items()}
        if type(v) in types:return dict(type=type(v).__module__+'.'+type(v).__qualname__,state=primitive(vars(v)))
        require(False,'INSPECTION_UNEXPECTED_STATE_TYPE')
    return digest(primitive(pipeline))


def inspect_candidate(artifact,version,content,*,_api=None):
    api=_api or dependencies();np=api.np;s=version['content']['training']['job']['plan'];job=version['content']['training']['job']
    from epl_prediction.prospective_contracts import C_FEATURES
    require(type(artifact) is dict and set(artifact)=={'kind','candidate','variant','model','feature_columns','output_order','training_job_id','training_plan_sha256'},'WDL_RUNTIME_ENVELOPE_INVALID')
    require(artifact['kind']=='classifier' and artifact['variant']=='raw' and artifact['candidate']==s['candidate']
        and artifact['feature_columns']==s['feature_names']==list(C_FEATURES) and artifact['output_order']==['H','D','A']
        and artifact['training_job_id']==job['job_id'] and artifact['training_plan_sha256']==job['plan_sha256'],'WDL_RUNTIME_ENVELOPE_MISMATCH')
    p=artifact['model'];require(type(p) is api.Pipeline and [n for n,_ in p.steps]==['preprocess','estimator'] and p.memory is None,'WDL_RUNTIME_GRAPH_TYPE_INVALID')
    prep=p.named_steps['preprocess'];est=p.named_steps['estimator'];scaler=prep.scaler_
    require(type(prep) is api.ModelPreprocessor and prep.feature_set=='C' and prep.scale is True
        and type(est) is api.LogisticRegression and type(scaler) is api.StandardScaler,'WDL_RUNTIME_GRAPH_TYPE_INVALID')
    require(all(est.get_params(deep=False)[k]==v for k,v in s['candidate']['parameters'].items()),'WDL_RUNTIME_PARAMETERS_MISMATCH')
    columns=s['feature_names']
    require(list(prep.feature_names_in_)==columns and prep.n_features_in_==21 and type(prep.fit_rows_) is int and prep.fit_rows_==3040
        and list(prep.get_feature_names_out())==columns+[n+'__missing' for n in columns]
        and est.n_features_in_==42,'WDL_RUNTIME_FEATURE_LAYOUT_INVALID')
    require(list(est.classes_)==[0,1,2] and list(p.classes_)==[0,1,2] and all(type(n) is not bool and (type(n) is int or isinstance(n,np.integer)) for n in est.classes_), 'WDL_RUNTIME_CLASSES_INVALID')
    require(scaler.n_features_in_==21 and scaler.with_mean is True and scaler.with_std is True and scaler.copy is True,'WDL_RUNTIME_SCALER_INVALID')
    for value,shape in ((prep.medians_,(21,)),(scaler.mean_,(21,)),(scaler.var_,(21,)),(scaler.scale_,(21,)),(est.coef_,(3,42)),(est.intercept_,(3,))):
        a=np.asarray(value);require(a.shape==shape and np.issubdtype(a.dtype,np.number) and not np.issubdtype(a.dtype,np.bool_) and np.isfinite(a).all(),'WDL_RUNTIME_FITTED_ARRAY_INVALID')
    # Exact digest binds all fitted attributes, dtype and shape to authenticated
    # inspection state. It replaces no historical preprocessing summary globally.
    require(state_digest(p,api)==content['fitted_state_sha256'],'WDL_RUNTIME_FITTED_STATE_MISMATCH')
    return dict(raw_dimension=21,transformed_dimension=42,fit_rows=3040,inspection_state_matches=True),api


def task_binding(document):
    require(document['task'] in ('wdl','ou','goals'),'WDL_RUNTIME_TASK_UNSUPPORTED')
    from epl_prediction.prospective_contracts import (TaskBinding,FittedPipelineReference,FittedCalibrationReference,ArtifactReference,ArtifactContainedStateReference,GraphSelectorStep)
    d=dict(document);pipes=[]
    for item in d.pop('pipelines'):
        p=dict(item);p['artifact']=ArtifactReference(**p['artifact']);state=dict(p['fitted_state_binding'])
        state['parent_artifact']=ArtifactReference(**state['parent_artifact']);state['selector']=tuple(GraphSelectorStep(**x) for x in state['selector'])
        p['fitted_state_binding']=ArtifactContainedStateReference(**state);p['raw_features']=tuple(p['raw_features']);p['transformed_features']=tuple(p['transformed_features'])
        pipes.append(FittedPipelineReference(**p))
    if d['calibration'] is not None:
        c=dict(d['calibration']);c['artifact']=ArtifactReference(**c['artifact']);state=dict(c['fitted_state_binding'])
        state['parent_artifact']=ArtifactReference(**state['parent_artifact']);state['selector']=tuple(GraphSelectorStep(**x) for x in state['selector'])
        c['fitted_state_binding']=ArtifactContainedStateReference(**state);d['calibration']=FittedCalibrationReference(**c)
    return TaskBinding(**{**d,'pipelines':tuple(pipes),'class_mapping':tuple(tuple(x) for x in d['class_mapping'])})


def task_dependencies():
    api=dependencies()
    from sklearn.linear_model import PoissonRegressor
    from sklearn.calibration import CalibratedClassifierCV,_CalibratedClassifier,_SigmoidCalibration
    from sklearn.frozen import FrozenEstimator
    from sklearn._loss.loss import HalfPoissonLoss
    from sklearn._loss._loss import CyHalfPoissonLoss
    from sklearn._loss.link import LogLink,Interval
    api.PoissonRegressor=PoissonRegressor;api.CalibratedClassifierCV=CalibratedClassifierCV
    api.FrozenEstimator=FrozenEstimator;api.CalibratedClassifier=_CalibratedClassifier;api.SigmoidCalibration=_SigmoidCalibration
    api.HalfPoissonLoss=HalfPoissonLoss;api.CyHalfPoissonLoss=CyHalfPoissonLoss;api.LogLink=LogLink;api.Interval=Interval
    return api


def task_state_digest(artifact,api):
    """New typed primitive protocol, NOT the WDL/joblib.hash historical digest."""
    np=api.np;allowed=tuple(getattr(api,n) for n in ('Pipeline','ModelPreprocessor','StandardScaler',
        'LogisticRegression','PoissonRegressor','CalibratedClassifierCV','FrozenEstimator','CalibratedClassifier','SigmoidCalibration'))
    scalar_types=tuple(getattr(np,n,None) for n in ('bool_','int8','int16','int32','int64','longlong','intp',
        'uint8','uint16','uint32','uint64','ulonglong','uintp','float16','float32','float64','longdouble'))
    nodes=0
    def primitive(v,depth=0):
        nonlocal nodes
        nodes+=1;require(depth<=64 and nodes<=200000,'INSPECTION_STATE_LIMIT')
        if type(v) in (str,int,bool,type(None)):return v
        if type(v) is float:
            require(np.isfinite(v),'INSPECTION_NONFINITE_STATE');return v
        if hasattr(api,'HalfPoissonLoss') and type(v) is api.HalfPoissonLoss:
            # PoissonRegressor retains this fixed (non-fitted) loss object. Its
            # exact Python/C types and all declared state must match the local
            # implementation; never serialize it or accept an arbitrary object.
            require(set(vars(v))=={'closs','link','approx_hessian','constant_hessian','n_classes','interval_y_true','interval_y_pred'}
                and type(v.closs) is api.CyHalfPoissonLoss and not getattr(v.closs,'__dict__',{})
                and type(v.link) is api.LogLink and not vars(v.link)
                and v.approx_hessian is False and v.constant_hessian is False and v.n_classes is None,'INSPECTION_UNEXPECTED_STATE_TYPE')
            for interval,inclusive in ((v.interval_y_true,True),(v.interval_y_pred,False)):
                require(type(interval) is api.Interval and vars(interval)==dict(low=0,high=float('inf'),low_inclusive=inclusive,high_inclusive=False),
                    'INSPECTION_UNEXPECTED_STATE_TYPE')
            return dict(type='sklearn._loss.loss.HalfPoissonLoss',protocol='fixed-poisson-log-loss-v1')
        if type(v) is np.ndarray:
            values=v.tolist()
            if getattr(v.dtype,'kind',None) in ('O','U'):
                require(len(v.shape)==1 and all(type(x) is str for x in values),'INSPECTION_UNEXPECTED_STATE_TYPE')
            else:require(np.issubdtype(v.dtype,np.number) and np.isfinite(v).all(),'INSPECTION_UNEXPECTED_STATE_TYPE')
            return dict(array_dtype=str(v.dtype),shape=list(v.shape),values=primitive(values,depth+1))
        if isinstance(v,np.generic):
            # Identity before dtype/item access: an unknown subclass can replace
            # item() with arbitrary code. Public scalar aliases share identities.
            require(any(type(v) is scalar for scalar in scalar_types),'INSPECTION_UNEXPECTED_STATE_TYPE')
            return dict(scalar_type=type(v).__module__+'.'+type(v).__qualname__,dtype=str(v.dtype),value=primitive(v.item(),depth+1))
        if type(v) in (tuple,list):return [primitive(x,depth+1) for x in v]
        if type(v) is dict:
            require(all(type(k) is str for k in v),'INSPECTION_STATE_KEY');return {k:primitive(x,depth+1) for k,x in v.items()}
        if type(v) in allowed:return dict(type=type(v).__module__+'.'+type(v).__qualname__,state=primitive(vars(v),depth+1))
        require(False,'INSPECTION_UNEXPECTED_STATE_TYPE')
    return digest(dict(protocol='task-fitted-primitive-v1',state=primitive(artifact)))


def inspect_task_candidate(artifact,version,content,*,_api=None):
    """Exact job-owned O/U/Goals envelopes, fitted types and object links."""
    api=_api or task_dependencies();np=api.np;task=version['task'];job=version['content']['training']['job'];s=job['plan']
    require(task in ('ou','goals'),'WDL_RUNTIME_TASK_UNSUPPORTED')
    common={'kind','candidate','variant','feature_columns','training_job_id','training_plan_sha256'}
    require(type(artifact) is dict and set(artifact)==common|({'model','base_pipeline','output_order'} if task=='ou' else {'models','target_columns'}),
        'WDL_RUNTIME_ENVELOPE_INVALID')
    require(artifact['candidate']==s['candidate'] and artifact['feature_columns']==s['feature_names']
        and artifact['kind']==('classifier' if task=='ou' else 'goals') and artifact['variant']==s['processing']
        and artifact['training_job_id']==job['job_id'] and artifact['training_plan_sha256']==job['plan_sha256'],'WDL_RUNTIME_ENVELOPE_MISMATCH')
    if task=='ou':
        require(artifact['output_order']==[0,1],'WDL_RUNTIME_CLASSES_INVALID');pipes={'ou':artifact['base_pipeline']}
    else:
        require(artifact['target_columns']==['home_goals','away_goals'] and type(artifact['models']) is dict
            and set(artifact['models'])=={'home_goals','away_goals'},'WDL_RUNTIME_ENVELOPE_MISMATCH')
        pipes=artifact['models'];home,away=(pipes[n] for n in ('home_goals','away_goals'))
        require(home is not away and home.named_steps['preprocess'] is not away.named_steps['preprocess']
            and home.named_steps['estimator'] is not away.named_steps['estimator'],'WDL_RUNTIME_GRAPH_ALIAS_CONFLICT')
    def classes(value):
        labels=list(value)
        return labels==[0,1] and all(type(n) is int or isinstance(n,np.integer) for n in labels)
    details=[];columns=s['feature_names'];n=len(columns)
    for name,pipeline in pipes.items():
        require(type(pipeline) is api.Pipeline and [k for k,_ in pipeline.steps]==['preprocess','estimator']
            and pipeline.memory is None,'WDL_RUNTIME_GRAPH_TYPE_INVALID')
        prep=pipeline.named_steps['preprocess'];est=pipeline.named_steps['estimator'];scaler=prep.scaler_
        require(type(prep) is api.ModelPreprocessor and type(scaler) is api.StandardScaler
            and type(est) is (api.LogisticRegression if task=='ou' else api.PoissonRegressor),'WDL_RUNTIME_GRAPH_TYPE_INVALID')
        if task=='goals':require(type(est._base_loss) is api.HalfPoissonLoss,'WDL_RUNTIME_GRAPH_TYPE_INVALID')
        require(prep.feature_set==('C' if task=='ou' else 'CS') and prep.scale is True and list(prep.feature_names_in_)==columns
            and prep.n_features_in_==n and type(prep.fit_rows_) is int and prep.fit_rows_==3040
            and list(prep.get_feature_names_out())==columns+[c+'__missing' for c in columns]
            and est.n_features_in_==2*n,'WDL_RUNTIME_FEATURE_LAYOUT_INVALID')
        require(all(est.get_params(deep=False)[k]==v for k,v in s['candidate']['parameters'].items()),'WDL_RUNTIME_PARAMETERS_MISMATCH')
        require(scaler.n_features_in_==n and scaler.with_mean is True and scaler.with_std is True and scaler.copy is True
            and int(scaler.n_samples_seen_)==3040,'WDL_RUNTIME_SCALER_INVALID')
        arrays=[(prep.medians_,(n,)),(scaler.mean_,(n,)),(scaler.var_,(n,)),(scaler.scale_,(n,)),
            (est.coef_,(1,2*n) if task=='ou' else (2*n,))]
        if task=='ou':arrays.append((est.intercept_,(1,)))
        else:require(type(est.intercept_) is float or isinstance(est.intercept_,np.floating),'WDL_RUNTIME_FITTED_ARRAY_INVALID');require(np.isfinite(est.intercept_),'WDL_RUNTIME_FITTED_ARRAY_INVALID')
        for value,shape in arrays:
            a=np.asarray(value);require(a.shape==shape and np.issubdtype(a.dtype,np.number) and not np.issubdtype(a.dtype,np.bool_)
                and np.isfinite(a).all(),'WDL_RUNTIME_FITTED_ARRAY_INVALID')
        if task=='ou':require(classes(est.classes_) and classes(pipeline.classes_),'WDL_RUNTIME_CLASSES_INVALID')
        details.append(dict(pipeline=name,raw_dimension=n,transformed_dimension=2*n,fit_rows=3040,inspection_state_matches=True))
    if task=='ou':
        model=artifact['model'];base=artifact['base_pipeline']
        require(type(model) is api.CalibratedClassifierCV and model.method=='sigmoid' and model.ensemble is False and model.n_jobs==1
            and type(model.estimator) is api.FrozenEstimator and model.estimator.estimator is base
            and len(model.calibrated_classifiers_)==1 and classes(model.classes_),'WDL_RUNTIME_CALIBRATION_LINK_INVALID')
        fitted=model.calibrated_classifiers_[0]
        require(type(fitted) is api.CalibratedClassifier and fitted.estimator is model.estimator and fitted.method=='sigmoid'
            and classes(fitted.classes) and len(fitted.calibrators)==1 and type(fitted.calibrators[0]) is api.SigmoidCalibration,
            'WDL_RUNTIME_CALIBRATION_LINK_INVALID')
        require(all(np.isfinite(v) for v in (fitted.calibrators[0].a_,fitted.calibrators[0].b_)),'WDL_RUNTIME_CALIBRATION_LINK_INVALID')
    require(content['state_protocol']=='task-fitted-primitive-v1' and task_state_digest(artifact,api)==content['fitted_state_sha256'],
        'WDL_RUNTIME_FITTED_STATE_MISMATCH')
    return details,api
