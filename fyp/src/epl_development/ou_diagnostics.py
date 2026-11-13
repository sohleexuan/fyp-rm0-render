"""O/U diagnosis: frozen label orientation, metrics, bins and threshold."""
import numpy as np
import pandas as pd
from scipy.special import expit
from scipy.stats import rankdata

from epl_models.features import feature_columns
from epl_models.metrics import (_goal_array, _probabilities, _validate_named_inputs,
                               classification_metrics)

QUANTILES = [0., .05, .25, .5, .75, .95, 1.]


def _reliability(y, p):
    output={}
    for cls in (0,1):
        values=p[cls].to_numpy()
        observed=(y.to_numpy()==cls).astype(float)
        bins=np.minimum((values*10).astype(int),9)
        output[str(cls)]=[]
        for b in range(10):
            mask=bins==b
            count=int(mask.sum())
            output[str(cls)].append(dict(bin=b,lower=b/10,upper=(b+1)/10,upper_inclusive=b==9,
                count=count,mean_probability=float(values[mask].mean()) if count else None,
                observed_frequency=float(observed[mask].mean()) if count else None))
    return output


def _summary(y,p):
    metrics=classification_metrics(y,p,order=[0,1],task='ou')
    values=p[1].to_numpy()
    predictions=(values>=.5).astype(int)
    truth=y.to_numpy()
    matrix=[[int(((truth==a)&(predictions==b)).sum()) for b in (0,1)] for a in (0,1)]
    tn,fp=matrix[0]
    fn,tp=matrix[1]
    return dict(metrics=metrics,
        distribution=dict(quantile_levels=QUANTILES.copy(),quantiles=np.quantile(values,QUANTILES).tolist(),
                          mean=float(values.mean()),std=float(values.std()),minimum=float(values.min()),
                          maximum=float(values.max()),distinct_count=int(len(np.unique(values))),
                          tied_rows=int(len(values)-len(np.unique(values)))),
        reliability=_reliability(y,p),
        predicted_counts=dict(Under=int((predictions==0).sum()),Over=int((predictions==1).sum())),
        confusion_labels=['Under','Over'],confusion_matrix=matrix,
        precision=tp/(tp+fp) if tp+fp else 0.,recall=tp/(tp+fn) if tp+fn else 0.)


def evidence_note(evidence_mode):
    """Reporting attribution only; this cannot authorize acquisition or execution."""
    if evidence_mode=='synthetic_validation':
        return ('Generated fixture validation only. These generated rows were not used '
                'for real candidate selection or real-model evaluation. '
                'This synthetic evidence grants no real authorization.')
    if evidence_mode=='development_validation':
        return ('Validation selection only. These rows participated in model selection; '
                'selection data reused after candidate choice. Selection metrics are reused '
                'development evidence, not independent final-test performance.')
    raise ValueError('INVALID_EVIDENCE_MODE')


def diagnose(truth, base, selected, goals, *, evidence_mode='synthetic_validation'):
    # Standalone calculations default to generated evidence; orchestration supplies
    # its registered, validated context mode. Neither value grants permission.
    note=evidence_note(evidence_mode)
    if not isinstance(goals,pd.DataFrame) or list(goals.columns)!=['home_goals','away_goals']:
        raise ValueError('GOAL_COLUMN_MISMATCH')
    for p in (base,selected):
        _validate_named_inputs(truth,p,[0,1])
        _probabilities(p,len(truth),2)
    if not truth.index.identical(goals.index):
        raise ValueError('GOAL_ROW_ALIGNMENT_MISMATCH')
    goal_values=_goal_array(goals)
    expected=(goal_values.sum(axis=1)>=3).astype(int)
    if not np.array_equal(expected,truth.to_numpy()):
        raise ValueError('OVER_LABEL_ORIENTATION_MISMATCH')
    raw_ranks=rankdata(base[1].to_numpy(),method='average')
    calibrated_ranks=rankdata(selected[1].to_numpy(),method='average')
    order=np.argsort(base[1].to_numpy(),kind='stable')
    ordered=selected[1].to_numpy()[order]
    return dict(schema_version='stage1c-ou-diagnostics-v1',scope='validation_selection',
        status='diagnostic_observation',action='diagnose_only',threshold=.5,positive_class=1,
        over_definition='home_goals + away_goals >= 3',rows=len(truth),
        class_counts=dict(Under=int((truth==0).sum()),Over=int((truth==1).sum())),
        base=_summary(truth,base),selected=_summary(truth,selected),
        ranking=dict(equal_tie_aware_ranks=bool(np.array_equal(raw_ranks,calibrated_ranks)),
                     monotone_increasing=bool((np.diff(ordered)>=0).all()),
                     monotone_decreasing=bool((np.diff(ordered)<=0).all())),
        evidence_mode=evidence_mode,limitations=[note,
                     'weak ranking or one-class predictions alone do not establish a coding defect'],
        final_test_authorized=False)


def calibration_trace(artifact, features):
    base=artifact['base_pipeline']
    calibrated=artifact['model']
    if (calibrated.estimator.estimator is not base or calibrated.method!='sigmoid'
            or calibrated.ensemble is not False or len(calibrated.calibrated_classifiers_)!=1):
        raise ValueError('CALIBRATION_RELATIONSHIP_MISMATCH')
    fitted=calibrated.calibrated_classifiers_[0]
    if fitted.estimator is not calibrated.estimator or len(fitted.calibrators)!=1:
        raise ValueError('CALIBRATION_RELATIONSHIP_MISMATCH')
    if set(base.classes_.tolist())!={0,1} or set(calibrated.classes_.tolist())!={0,1}:
        raise ValueError('CALIBRATION_CLASSES_MISMATCH')
    x=features[feature_columns('C')]
    scores=base.decision_function(x)
    sigmoid=fitted.calibrators[0]
    a,b=float(sigmoid.a_),float(sigmoid.b_)
    if not np.isfinite([a,b]).all() or not np.isfinite(scores).all():
        raise ValueError('NONFINITE_CALIBRATION')
    # sklearn's binary response is for base.classes_[1]. Map to the named Over class.
    expected=expit(-(a*scores+b))
    if int(base.classes_[1])!=1:
        expected=1-expected
    probabilities=calibrated.predict_proba(x)
    _probabilities(probabilities,len(x),2)
    observed=probabilities[:,calibrated.classes_.tolist().index(1)]
    error=np.abs(expected-observed)
    if not np.all(error<=1e-12+1e-10*np.abs(expected)):
        raise ValueError('CALIBRATION_MAPPING_MISMATCH')
    return dict(a=a,b=b,response_method='decision_function',formula='expit(-(a * score + b))',
        response_positive_class=int(base.classes_[1]),base_classes=base.classes_.tolist(),
        calibrated_classes=calibrated.classes_.tolist(),
        direction='reversing' if a>0 else 'preserving' if a<0 else 'constant',
        mapping_max_absolute_error=float(error.max()),decision_scores=scores.tolist(),
        over_probabilities=observed.tolist(),final_test_authorized=False)


def render_markdown(report):
    raw,selected=report['base'],report['selected']
    return ('# O/U development diagnostics\n\n'
        f"Scope: {evidence_note(report['evidence_mode'])}\n\n"
        f"Rows: {report['rows']}. Frozen threshold: p(Over) >= 0.5.\n\n"
        '| Metric | Retained base | Selected sigmoid |\n|---|---:|---:|\n'+
        ''.join(f"| {name} | {raw['metrics'][name]} | {selected['metrics'][name]} |\n"
                for name in ('log_loss','brier','roc_auc','accuracy','f1'))+
        f"\nSelected predicted counts: {selected['predicted_counts']}.\n\n"
        'Ranking, calibration and thresholded classification are separate diagnostics. '
        'No probability inversion, threshold tuning or candidate reselection occurred.\n\n'
        'Historical receipts and operational source authenticity are unverified. '
        'final_test_authorized=false.\n')

def reconcile_published(report, published):
    """Reconcile the two frozen O/U entries, not a new candidate competition."""
    from .equivalence import Comparison
    comparison=Comparison('ou_published_reconciliation')
    for identity,role in (('lr_ou_C_raw','base'),('lr_ou_C_sigmoid','selected')):
        entries=[c for c in published['candidates'] if c['id']==identity]
        if len(entries)!=1:
            raise ValueError('PUBLISHED_OU_ID_MISMATCH')
        row=entries[0]
        if set(row['metrics'])!=set(report[role]['metrics']):
            raise ValueError('PUBLISHED_OU_METRIC_FIELDS_MISMATCH')
        for name,value in row['metrics'].items():
            comparison.add('aggregate',identity,'metrics/'+name,value,report[role]['metrics'][name],metric=True)
        for cls in ('0','1'):
            if len(row['reliability_bins'][cls])!=10:
                raise ValueError('PUBLISHED_RELIABILITY_BINS_MISMATCH')
            for expected,actual in zip(row['reliability_bins'][cls],report[role]['reliability'][cls],strict=True):
                if set(expected)!=set(actual):
                    raise ValueError('PUBLISHED_RELIABILITY_FIELDS_MISMATCH')
                for name,value in expected.items():
                    comparison.add('aggregate',identity,f'bins/{cls}/{expected["bin"]}/{name}',value,actual[name],
                                   metric=True,exact=name in ('bin','count','lower','upper','upper_inclusive'))
    return comparison.report(cases=report['rows'])
