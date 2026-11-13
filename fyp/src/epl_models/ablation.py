"""Frozen-parameter experimental features: development eligibility only."""

import hashlib
import json
import time

from .frozen_evidence import ablation_bytes, path_for
from .frozen_evidence import AblationEvidenceId

import numpy as np

from .candidates import (_make_pipelines, _fit_models, _aligned_partition, evaluate_candidate,
                         candidate_roster)
from .core_experiments import aggregate_candidate, deterministic_json
from .data import _load_development
from .features import ROOT, feature_columns
from .splits import require_development, development_folds, FOLDS

FREEZE_COMMIT = 'c8a561b991139b8db75fe82fb8f1ebdc5a20f64f'
FREEZE_PATH = 'reports/increment2-v1/published/core_hyperparameters-v1.json'
CORE_PATH = 'reports/increment2-v1/published/core_candidates-v1.json'
FEATURE_PATH = 'config/experiments/feature_sets-v1.json'
FEATURE_SETS = ('C','CS','CO','CSO')


def _working_bytes(path):
    return (ROOT/path).read_bytes()


def _sha(content):
    return hashlib.sha256(content).hexdigest()


def _verified_bytes(identifier):
    committed=ablation_bytes(identifier)
    path=path_for(identifier)
    actual=_working_bytes(path)
    # Git's Windows checkout may convert LF to CRLF; JSON content may not change.
    if actual.replace(b'\r\n',b'\n') != committed.replace(b'\r\n',b'\n'):
        raise ValueError(f'Canonical record differs from committed version: {path}')
    return actual


def verified_freeze():
    record = json.loads(_verified_bytes(AblationEvidenceId.FREEZE))
    core = json.loads(_verified_bytes(AblationEvidenceId.CORE))
    _verified_bytes(AblationEvidenceId.FEATURES)
    if (record['record_type'] != 'development_hyperparameter_freeze'
            or record['status'] != 'development_hyperparameters_frozen'
            or record['scope'] != 'train_development_only' or record['feature_set'] != 'C'
            or record['final_components_selected'] is not False or len(record['selected']) != 7
            or record['selected'] != core['hyperparameters']):
        raise ValueError('Invalid committed development freeze contract')
    # Historic source fingerprints are checked against the committed source snapshot,
    # not the intentionally evolving ablation working tree. Both original newline forms
    # are supported because historical fingerprints recorded working-tree bytes.
    for path, digest in record['provenance']['source_and_config_hashes'].items():
        blob = ablation_bytes(AblationEvidenceId(path)).replace(b'\r\n',b'\n')
        if digest not in {_sha(blob),_sha(blob.replace(b'\n',b'\r\n'))}:
            raise ValueError(f'Historical freeze provenance mismatch: {path}')
    if record['provenance'] != core['provenance']:
        raise ValueError('Core record provenance mismatch')
    roster = candidate_roster()
    for selected in record['selected']:
        matches = [c for c in roster if c['id']==selected['id']]
        if len(matches)!=1 or matches[0]['parameters']!=selected['parameters']:
            raise ValueError('Frozen selection differs from protocol parameters')
    return record


def ablation_roster():
    result=[]
    for selected in verified_freeze()['selected']:
        for features in FEATURE_SETS:
            result.append(dict(id=f"{selected['family']}_{selected['task']}_{features}_ablation",
                               family=selected['family'],task=selected['task'],feature_set=features,
                               parameters=selected['parameters'],core_candidate_id=selected['id']))
    if (len(result)!=28 or len({c['id'] for c in result})!=28
            or sum(8 if c['task']=='goals' else 4 for c in result)!=128):
        raise ValueError('Ablation roster must contain 28 configurations and 128 estimator fits')
    return result


def build_ablation_pipelines(candidate):
    if candidate not in ablation_roster():
        raise ValueError('Only frozen ablation parameters and feature sets are permitted')
    return _make_pipelines(candidate)


def fit_ablation(candidate, x_fit, labels_fit, *, scope='train'):
    require_development(scope)
    _aligned_partition(x_fit,labels_fit,candidate['feature_set'])
    return _fit_models(candidate,build_ablation_pipelines(candidate),x_fit,labels_fit)


def load_ablation_development(folder, *, scope='train', feature_set='CSO', expected_per_season=None):
    require_development(scope)
    if feature_set not in FEATURE_SETS: raise ValueError('Unknown ablation feature set')
    return _load_development(folder,scope,feature_set,expected_per_season)


def check_core_invariant(observed, reference):
    keys=('fold','fit_seasons','evaluation_seasons','fit_rows','evaluation_rows','status','metrics')
    if any(observed[k]!=reference[k] for k in keys) or observed['status']!='ok':
        raise ValueError('Core invariant failed: exact committed fold metrics required; experimental fitting stopped')


def admission(core, experimental):
    if len(core)!=4 or len(experimental)!=4:
        raise ValueError('Admission requires four paired development metrics')
    if not np.isfinite(core).all() or not np.isfinite(experimental).all():
        raise ValueError('Admission requires finite primary metrics')
    deltas=[c-e for c,e in zip(core,experimental,strict=True)]
    improved=sum(d>0 for d in deltas)
    mean=float(np.mean(deltas))
    folds_pass,mean_pass=improved>=3,mean>=.005
    reasons=[]
    if not folds_pass: reasons.append('Fewer than three strictly improving folds')
    if not mean_pass: reasons.append('Mean primary-metric improvement below 0.005')
    return dict(fold_deltas=deltas,improved_folds=improved,mean_delta=mean,
                conditions=dict(at_least_three_improving_folds=folds_pass,mean_at_least_0_005=mean_pass),
                eligible_for_validation=folds_pass and mean_pass,rejection_reason='; '.join(reasons) or None)


def make_shortlist(candidates, source_hashes):
    groups={}
    for c in candidates:
        group=groups.setdefault((c['family'],c['task']),{})
        if c['feature_set'] in group: raise ValueError('Duplicate ablation comparison')
        group[c['feature_set']]=c
    if len(groups)!=7 or any(set(g)!=set(FEATURE_SETS) for g in groups.values()):
        raise ValueError('Shortlist requires all 28 configurations')
    comparisons,units=[],[]
    for (family,task),group in groups.items():
        core=group['C'];metric=core['primary_metric'];allowed=['C']
        for features in FEATURE_SETS[1:]:
            exp=group[features]
            if core['parameters']!=exp['parameters']:raise ValueError('Ablation hyperparameters changed')
            valid=(core['status']=='ok' and exp['status']=='ok')
            if valid:
                decision=admission([f['metrics'][metric] for f in core['folds']],
                                   [f['metrics'][metric] for f in exp['folds']])
            else:
                decision=dict(fold_deltas=None,improved_folds=None,mean_delta=None,
                              conditions=dict(at_least_three_improving_folds=False,mean_at_least_0_005=False),
                              eligible_for_validation=False,rejection_reason='Failed or unconverged comparison')
            if decision['eligible_for_validation']:allowed.append(features)
            comparisons.append(dict(family=family,task=task,feature_set=features,parameters=core['parameters'],
                                    primary_metric=metric,core_fold_metrics=[f['metrics'] for f in core['folds']],
                                    experimental_fold_metrics=[f['metrics'] for f in exp['folds']],**decision))
        units.append(dict(family=family,task=task,feature_sets=allowed,core_always_retained=True))
    return dict(record_type='development_experimental_feature_shortlist',scope='train_development_only',
                status='development_eligibility_only',validation_support='not_evaluated',
                final_components_selected=False,threshold_is_statistical_significance=False,
                combined_set_does_not_admit_individual_groups=True,comparisons=comparisons,units=units,
                source_and_configuration_hashes=source_hashes)


def run_ablation(folder, *, scope='train', expected_per_season=380, progress=None, timings=None):
    require_development(scope)
    roster=ablation_roster()  # Integrity and count check before any dataset opens.
    references=json.loads(_verified_bytes(AblationEvidenceId.CORE))['candidates']
    data=load_ablation_development(folder,scope=scope,feature_set='C',expected_per_season=expected_per_season)
    _aligned_partition(data.features,data.labels)
    if not data.metadata.index.identical(data.features.index):raise ValueError('Metadata index mismatch')
    partitions=list(development_folds(data.metadata))
    summaries=[];attempts=0;core_checks=0
    for stage in ('core','experimental'):
        if stage=='experimental':
            expanded=load_ablation_development(folder,scope=scope,feature_set='CSO',expected_per_season=expected_per_season)
            if (expanded.artifact_hashes!=data.artifact_hashes or not expanded.metadata.equals(data.metadata)
                    or not expanded.labels.equals(data.labels)
                    or not expanded.features[feature_columns('C')].equals(data.features)):
                raise ValueError('Development dataset changed after core invariant check')
            data=expanded
        for candidate in roster:
            if (candidate['feature_set']=='C') != (stage=='core'):continue
            features=candidate['feature_set'];columns=feature_columns(features)
            selected=data.features.loc[:,columns]
            folds=[]
            reference=next(c for c in references if c['id']==candidate['core_candidate_id'])
            for number,(fit,evaluate) in enumerate(partitions,1):
                xf,xe=selected.loc[fit],selected.loc[evaluate]
                yf,ye=data.labels.loc[fit],data.labels.loc[evaluate]
                started=time.perf_counter()
                fitted=fit_ablation(candidate,xf,yf,scope=scope)
                attempts+=fitted.fit_attempts
                metrics,status,reason=None,fitted.status,fitted.reason
                if status=='ok':
                    try:metrics=evaluate_candidate(fitted,xe,ye)
                    except (ValueError,RuntimeError,FloatingPointError) as exc:
                        status,reason='failed',f'evaluation_failed:{type(exc).__name__}'
                fold=dict(fold=number,fit_seasons=list(FOLDS[number-1][0]),evaluation_seasons=list(FOLDS[number-1][1]),
                          fit_rows=len(fit),evaluation_rows=len(evaluate),status=status,reason=reason,metrics=metrics,
                          warnings=fitted.warnings,fit_attempts=fitted.fit_attempts,
                          missingness=dict(fit=xf.isna().sum().to_dict(),evaluation=xe.isna().sum().to_dict()),
                          preprocessing={k:p.named_steps['preprocess'].summary() for k,p in fitted.models.items()
                                         if hasattr(p.named_steps['preprocess'],'medians_')})
                if features=='C':
                    check_core_invariant(fold,reference['folds'][number-1]);core_checks+=1
                folds.append(fold)
                if timings is not None:timings.append(dict(candidate_id=candidate['id'],fold=number,duration_seconds=time.perf_counter()-started))
            summaries.append(aggregate_candidate(candidate,folds))
            if progress is not None:progress(candidate['id'],summaries[-1]['status'],attempts)
    if attempts!=128 or core_checks!=28:raise ValueError('Ablation execution count mismatch')
    return dict(scope='train_development_only',configurations=28,actual_estimator_fits=attempts,std_ddof=0,
                core_invariant=dict(exact=True,fold_comparisons=core_checks,tolerance=0),
                dataset_artifact_hashes=data.artifact_hashes,candidates=summaries)


def compact_report(result):
    """Keep fold metrics/missingness/fallbacks; full preprocessing stays local."""
    candidates=[]
    for c in result['candidates']:
        folds=[]
        for f in c['folds']:
            compact={k:v for k,v in f.items() if k!='preprocessing'}
            compact['fallback_columns']={target:p['fallback_columns'] for target,p in f['preprocessing'].items()}
            folds.append(compact)
        candidates.append({**c,'folds':folds})
    return {**result,'candidates':candidates}
