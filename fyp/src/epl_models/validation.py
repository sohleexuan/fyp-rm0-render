"""Automated validation support, independent sigmoid calibration and component choice."""

import warnings

import joblib
import numpy as np
import pandas as pd
from sklearn.calibration import CalibratedClassifierCV
from sklearn.frozen import FrozenEstimator
from sklearn.exceptions import ConvergenceWarning
from threadpoolctl import threadpool_limits

from .validation_data import require_partition, validation_roster, load_validation_workflow
from .candidates import _make_pipelines, _fit_models, _aligned_partition, encode_labels, probability_frame, CandidateFit
from .baselines import FrequencyBaseline, MeanGoalBaseline
from .features import feature_columns
from .metrics import (ORDERS,GOAL_COLUMNS,classification_metrics,goal_metrics,_validate_named_inputs,_probabilities)
from .poisson import score_distribution
from .splits import TRAIN_SEASONS


def fit_base(candidate,train):
    require_partition(train,'train')
    if candidate not in validation_roster():raise ValueError('Unregistered validation candidate')
    task=candidate['task'];family=candidate['family']
    if family in ('frequency','mean_goal_poisson'):
        if family=='frequency':
            column='result' if task=='wdl' else 'over_2_5'
            model=FrequencyBaseline(task).fit(np.zeros((len(train.labels),0)),train.labels[column].to_numpy())
        else:model=MeanGoalBaseline().fit(np.zeros((len(train.labels),0)),train.labels[GOAL_COLUMNS].to_numpy())
        return CandidateFit(candidate,{task:model},fit_attempts=1)
    x=train.features[feature_columns(candidate['feature_set'])]
    _aligned_partition(x,train.labels,candidate['feature_set'])
    return _fit_models(candidate,_make_pipelines(candidate),x,train.labels)


def calibrate(model,candidate,calibration):
    require_partition(calibration,'validation_calibration')
    task=candidate['task'];column='result' if task=='wdl' else 'over_2_5'
    labels=calibration.labels[column]
    counts={str(c):int((labels==c).sum()) for c in ORDERS[task]}
    result=dict(status='unavailable',reason=None,fit_rows=len(labels),class_counts=counts,model=None,base_unchanged=True)
    if any(n<30 for n in counts.values()):
        result['reason']=f'Class count below frozen minimum 30: {counts}';return result
    before=joblib.hash(model)
    try:
        with warnings.catch_warnings(record=True) as caught, threadpool_limits(limits=1):
            warnings.simplefilter('always')
            calibrated=CalibratedClassifierCV(FrozenEstimator(model),method='sigmoid',ensemble=False,n_jobs=1)
            calibrated.fit(calibration.features[feature_columns(candidate['feature_set'])],encode_labels(labels,task))
        if any(issubclass(w.category,ConvergenceWarning) for w in caught):
            result['reason']='Sigmoid calibration convergence warning'
        else:result.update(status='available',model=calibrated)
    except (ValueError,RuntimeError,FloatingPointError) as exc:
        result['reason']=f'Sigmoid fit failed: {type(exc).__name__}'
    if joblib.hash(model)!=before:raise ValueError('Frozen base estimator changed during calibration')
    return result


def support_decision(core,experimental,task):
    if core['variant']!='raw' or experimental['variant']!='raw':raise ValueError('Feature support requires raw variants')
    metric='mean_poisson_deviance' if task=='goals' else 'log_loss'
    valid=core['status']=='ok' and experimental['status']=='ok'
    delta=core['metrics'][metric]-experimental['metrics'][metric] if valid else None
    return dict(core_id=core['id'],experimental_id=experimental['id'],task=task,primary_metric=metric,
                raw_core_metric=core['metrics'][metric] if core['status']=='ok' else None,
                raw_experimental_metric=experimental['metrics'][metric] if experimental['status']=='ok' else None,
                improvement=delta,supported=valid and delta>0,
                reason='Strictly positive raw validation-selection improvement' if valid and delta>0 else
                       'Raw improvement is zero or negative' if valid else 'Unavailable raw candidate')


def select_component(rows,task):
    metric='mean_poisson_deviance' if task=='goals' else 'log_loss'
    eligible=[r for r in rows if r['status']=='ok' and r.get('eligible',False)
              and (task=='goals' or r['family']!='frequency')]
    if not eligible:raise ValueError(f'No eligible {task} component')
    minimum=min(r['metrics'][metric] for r in eligible)
    pool=[r for r in eligible if r['metrics'][metric]<=minimum+.005]
    def key(r):
        if task=='goals':return (r['feature_count'],0 if r['family']=='mean_goal_poisson' else 1,r['id'])
        return (r['feature_count'],0 if r['variant']=='raw' else 1,
                {'lr':0,'derived':1,'rf':2,'xgb':3}[r['family']],r['id'])
    winner=min(pool,key=key)
    return dict(id=winner['id'],primary_metric=metric,selected_metric=winner['metrics'][metric],minimum_metric=minimum,
                tolerance=.005,tolerance_pool=sorted(r['id'] for r in pool),
                simplicity_tuple=list(key(winner)),reason='Minimum-metric tolerance pool followed by preregistered simplicity tuple')


def reliability_bins(truth,predictions,task):
    _validate_named_inputs(truth,predictions,ORDERS[task]);_probabilities(predictions,len(truth),len(ORDERS[task]))
    output={}
    for c in ORDERS[task]:
        p=predictions[c].to_numpy();y=(truth.to_numpy()==c).astype(float)
        index=np.minimum((p*10).astype(int),9);rows=[]
        for b in range(10):
            selected=index==b;n=int(selected.sum())
            rows.append(dict(bin=b,lower=b/10,upper=(b+1)/10,upper_inclusive=b==9,count=n,
                             mean_probability=float(p[selected].mean()) if n else None,
                             observed_frequency=float(y[selected].mean()) if n else None))
        output[str(c)]=rows
    return output


def artifact_prediction(artifact,selection):
    require_partition(selection,'validation_selection')
    c=artifact['candidate'];task=c['task'];family=c['family']
    if artifact['kind']=='classifier':
        return probability_frame(artifact['model'],selection.features[feature_columns(c['feature_set'])],task)
    if artifact['kind']=='frequency':
        return pd.DataFrame(artifact['model'].predict_proba(selection.features),index=selection.features.index,columns=ORDERS[task])
    if family=='mean_goal_poisson':raw=artifact['model'].predict(selection.features)
    else:
        x=selection.features[feature_columns(c['feature_set'])]
        raw=np.column_stack([artifact['models'][target].predict(x) for target in GOAL_COLUMNS])
    return pd.DataFrame(raw,index=selection.features.index,columns=GOAL_COLUMNS)


def _score(part,prediction,task):
    require_partition(part,'validation_selection')
    if task=='goals':return goal_metrics(part.labels[GOAL_COLUMNS],prediction)
    return classification_metrics(part.labels['result' if task=='wdl' else 'over_2_5'],prediction,order=ORDERS[task],task=task)


def reload_artifact(path,original,selection):
    loaded=joblib.load(path)
    a=artifact_prediction(original,selection);b=artifact_prediction(loaded,selection)
    pd.testing.assert_frame_equal(a,b,check_exact=True)
    if _score(selection,a,original['candidate']['task'])!=_score(selection,b,loaded['candidate']['task']):
        raise ValueError('Reloaded metrics differ')
    return loaded


def _derived_predictions(goals,selection):
    require_partition(selection,'validation_selection')
    outputs=[score_distribution(h,a) for h,a in goals.to_numpy()]
    frames={task:pd.DataFrame([d[task] for d in outputs],index=goals.index,columns=ORDERS[task]) for task in ('wdl','ou')}
    summary=dict(max_K=max(d['K'] for d in outputs),max_tail_mass=max(d['tail_mass'] for d in outputs),
                 scorelines=len(outputs),canonical_source_only=True)
    return frames,summary


def run_validation(parts,progress=None):
    for role,part in parts.items():require_partition(part,role)
    if set(parts)!={'train','validation_calibration','validation_selection'}:raise ValueError('Exactly three distinct partitions required')
    for a,b in [('train','validation_calibration'),('train','validation_selection'),('validation_calibration','validation_selection')]:
        if set(parts[a].features.index)&set(parts[b].features.index):raise ValueError('Partition overlap')
    train,cal,selection=parts['train'],parts['validation_calibration'],parts['validation_selection']
    roster=validation_roster();rows=[];artifacts={};predictions={};support=[];calibration=[];base_fits=0
    def record(c,artifact,variant,status='ok',reason=None):
        identity=c['id']+'_'+variant
        row={**c,'id':identity,'variant':variant,'status':status,'reason':reason,'eligible':False,'metrics':None}
        if status=='ok':
            try:
                prediction=artifact_prediction(artifact,selection)
                row['metrics']=_score(selection,prediction,c['task']);predictions[identity]=prediction;artifacts[identity]=artifact
                if c['task']!='goals':
                    truth=selection.labels['result' if c['task']=='wdl' else 'over_2_5']
                    row['reliability_bins']=reliability_bins(truth,prediction,c['task'])
                    row['per_class_brier']={str(k):float(((prediction[k].to_numpy()-(truth.to_numpy()==k))**2).mean()) for k in ORDERS[c['task']]}
            except (ValueError,RuntimeError,FloatingPointError) as exc:
                row.update(status='unavailable',reason=f'Invalid {variant} selection probabilities/metrics: {type(exc).__name__}')
        rows.append(row);return row
    # Goals are evaluated and selected before any derived classification is constructed.
    for c in [c for c in roster if c['task']=='goals']:
        fitted=fit_base(c,train);base_fits+=fitted.fit_attempts
        artifact=dict(kind='goals',candidate=c,models=fitted.models,variant='raw')
        if c['family']=='mean_goal_poisson':artifact['model']=fitted.models['goals']
        r=record(c,artifact,'raw',fitted.status,fitted.reason)
        r['fit_warnings']=fitted.warnings
        r['eligible']=c['feature_set']=='C' or c['family']=='mean_goal_poisson'
    goal_core=next(r for r in rows if r['family']=='poisson' and r['feature_set']=='C')
    for r in rows:
        if r['family']=='poisson' and r['feature_set']!='C':
            decision=support_decision(goal_core,r,'goals');support.append(decision);r['eligible']=decision['supported']
    goals_choice=select_component(rows,'goals');canonical=goals_choice['id']
    derived,score_summary=_derived_predictions(predictions[canonical],selection)
    canonical_row=next(r for r in rows if r['id']==canonical)
    for task in ('wdl','ou'):
        identity=canonical+'_'+task+'_derived';p=derived[task]
        rows.append(dict(id=identity,family='derived',task=task,feature_count=canonical_row['feature_count'],
                         feature_set=canonical_row['feature_set'],parameters=canonical_row['parameters'],
                         goal_component_id=canonical,variant='raw',status='ok',eligible=True,metrics=_score(selection,p,task),
                         reliability_bins=reliability_bins(selection.labels['result' if task=='wdl' else 'over_2_5'],p,task)))
        predictions[identity]=p
    for c in [c for c in roster if c['task']!='goals']:
        fitted=fit_base(c,train);base_fits+=fitted.fit_attempts;task=c['task']
        artifact=dict(kind='frequency' if c['family']=='frequency' else 'classifier',candidate=c,model=fitted.models[task],variant='raw')
        raw=record(c,artifact,'raw',fitted.status,fitted.reason);raw['fit_warnings']=fitted.warnings
        raw['eligible']=c['family']!='frequency' and c['feature_set']=='C'
        if c['family']!='frequency':
            calibrated=calibrate(fitted.models[task],c,cal) if fitted.status=='ok' else dict(
                status='unavailable',reason='Base estimator unavailable',fit_rows=0,class_counts={},model=None,base_unchanged=True)
            variant=dict(kind='classifier',candidate=c,model=calibrated['model'],base_pipeline=fitted.models[task],variant='sigmoid')
            sig=record(c,variant,'sigmoid','ok' if calibrated['status']=='available' else 'unavailable',calibrated['reason'])
            sig['eligible']=raw['eligible'] and sig['status']=='ok'
            comparison={k:v for k,v in calibrated.items() if k!='model'}
            comparison.update(candidate_id=c['id'],raw_metrics=raw['metrics'],sigmoid_metrics=sig['metrics'],
                              raw_minus_sigmoid_log_loss=raw['metrics']['log_loss']-sig['metrics']['log_loss']
                              if raw['status']==sig['status']=='ok' else None)
            if sig['status']!='ok':comparison.update(status='unavailable',reason=sig['reason'])
            calibration.append(comparison)
        if progress:progress(c['id'])
    for family,features in [('rf','CS'),('xgb','CS'),('xgb','CSO')]:
        core=next(r for r in rows if r['id']==f'{family}_wdl_C_raw')
        exp=next(r for r in rows if r['id']==f'{family}_wdl_{features}_raw')
        decision=support_decision(core,exp,'wdl');support.append(decision)
        for variant in ('raw','sigmoid'):
            r=next(r for r in rows if r['id']==f'{family}_wdl_{features}_{variant}')
            r['eligible']=decision['supported'] and r['status']=='ok'
    choices={'goals':goals_choice}
    for task in ('wdl','ou'):choices[task]=select_component([r for r in rows if r['task']==task],task)
    selected={task:next(r for r in rows if r['id']==choice['id']) for task,choice in choices.items()}
    for task in ('wdl','ou'):
        baseline=next(r for r in rows if r['id']==f'frequency_{task}_raw')
        choices[task]['historical_baseline_log_loss']=baseline['metrics']['log_loss']
        choices[task]['beats_historical_baseline']=selected[task]['metrics']['log_loss']<baseline['metrics']['log_loss']
    selected_artifacts={'goals':artifacts[canonical]}
    for task in ('wdl','ou'):
        if selected[task]['family']!='derived':selected_artifacts[task]=artifacts[choices[task]['id']]
    preprocessing={}
    for role,artifact in selected_artifacts.items():
        c=artifact['candidate']
        artifact['feature_columns']=feature_columns(c['feature_set']) if c['feature_set'] else []
        artifact['output_order']=GOAL_COLUMNS if role=='goals' else ORDERS[role]
        pipelines=artifact.get('models',{}) if role=='goals' else {role:artifact.get('base_pipeline',artifact['model'])}
        preprocessing[role]={target:p.named_steps['preprocess'].summary() for target,p in pipelines.items() if hasattr(p,'named_steps')}
    manifest=dict(schema_version='validation-selection-v1',status='review_pending',final_test_unopened=True,
                  final_test_authorized=False,validation_selection_completed=True,
                  partitions={'train':dict(seasons=list(TRAIN_SEASONS),rows=3040),
                              'calibration':dict(season='2023/24',date_operator='<2024-01-01',rows=196),
                              'selection':dict(season='2023/24',date_operator='>=2024-01-01',rows=184)},
                  selected_components={task:{k:v for k,v in r.items() if k not in ('reliability_bins','per_class_brier')}
                                       for task,r in selected.items()},selection_rationale=choices,
                  canonical_goal_component=canonical,artifact_roles={task:('goals' if r['family']=='derived' else task) for task,r in selected.items()},
                  preprocessing_metadata=preprocessing,
                  output_orders={'wdl':ORDERS['wdl'],'ou':ORDERS['ou'],'goals':GOAL_COLUMNS},
                  feature_columns={role:a['feature_columns'] for role,a in selected_artifacts.items()})
    aggregate=dict(scope='validation_selection',evaluation_rows=184,training_rows=3040,calibration_rows=196,
                   base_estimator_fits=base_fits,classifier_calibration_configurations=len(calibration),
                   candidates=rows,selection=choices,canonical_goal_distribution=score_summary)
    return dict(aggregate=aggregate,feature_support=support,calibration=calibration,manifest=manifest,
                artifacts=selected_artifacts,selected_predictions={task:predictions[c['id']] for task,c in choices.items()})
