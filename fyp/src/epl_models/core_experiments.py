"""Four-fold core search and within-family hyperparameter freeze only."""

import json
import math
import time

import numpy as np

from .candidates import candidate_roster, fit_candidate, evaluate_candidate, _aligned_partition
from .data import load_development
from .features import ROOT
from .splits import require_development, development_folds, FOLDS


def deterministic_json(value):
    return (json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + '\n').encode('utf-8')


def aggregate_candidate(candidate, folds):
    if len(folds) != 4 or [f['fold'] for f in folds] != [1,2,3,4]:
        raise ValueError('Exactly four ordered development folds required')
    ok = all(f['status'] == 'ok' for f in folds)
    primary_name = 'mean_poisson_deviance' if candidate['task'] == 'goals' else 'log_loss'
    names = sorted({name for f in folds if f['metrics'] is not None for name in f['metrics']
                    if not name.endswith('_reason')})
    metrics = {}
    for name in names:
        values = [f['metrics'][name] for f in folds if f['metrics'] is not None
                  and f['metrics'].get(name) is not None]
        metrics[name] = dict(mean=float(np.mean(values)) if values else None,
                             std=float(np.std(values, ddof=0)) if values else None,
                             defined_folds=len(values))
    primary = metrics.get(primary_name, dict(mean=None, std=None, defined_folds=0)).copy()
    if not ok: primary = dict(mean=None, std=None, defined_folds=primary['defined_folds'])
    return {**candidate, 'status':'ok' if ok else 'ineligible',
            'reason':None if ok else 'One or more folds failed or did not converge',
            'primary_metric':primary_name, 'primary':primary, 'metrics':metrics, 'folds':folds}


def _simplicity(candidate):
    p, family = candidate['parameters'], candidate['family']
    if family == 'lr': return (p['C'],)
    if family == 'rf': return (math.inf if p['max_depth'] is None else p['max_depth'], -p['min_samples_leaf'])
    if family == 'xgb': return (p['max_depth'], p['n_estimators'], p['learning_rate'])
    return (-p['alpha'],)


def select_hyperparameters(summaries):
    expected = candidate_roster()
    if len(summaries) != 40 or {s['id'] for s in summaries} != {s['id'] for s in expected}:
        raise ValueError('Selection requires the complete frozen development roster')
    for row in summaries:
        if {key:row[key] for key in ('id','family','task','feature_set','parameters')} not in expected:
            raise ValueError('Selection candidate differs from frozen roster')
    selected = []
    for family, task in [('lr','wdl'),('rf','wdl'),('xgb','wdl'),('lr','ou'),('rf','ou'),('xgb','ou'),('poisson','goals')]:
        eligible = [s for s in summaries if s['family'] == family and s['task'] == task
                    and s['status'] == 'ok' and s['primary']['mean'] is not None
                    and math.isfinite(s['primary']['mean'])]
        if not eligible:
            selected.append(dict(family=family, task=task, status='no_eligible_candidate', id=None,
                                 parameters=None, reason='No candidate succeeded and converged on all four folds'))
            continue
        minimum = min(s['primary']['mean'] for s in eligible)
        pool = [s for s in eligible if s['primary']['mean'] <= minimum + .005]
        winner = min(pool, key=lambda s: (_simplicity(s), s['id']))
        selected.append(dict(family=family, task=task, status='hyperparameters_frozen', id=winner['id'],
                             parameters=winner['parameters'], mean_primary=winner['primary']['mean'],
                             minimum_mean_primary=minimum, practical_tolerance=.005,
                             within_tolerance_ids=sorted(s['id'] for s in pool),
                             reason='Simplest eligible configuration within 0.005 of the family/task minimum'))
    return selected


def run_core_development(folder, *, scope='train', expected_per_season=380, progress=None, timings=None):
    require_development(scope)  # Before roster reads, dataset opens, or logging.
    roster = candidate_roster()  # Exact parameters and 176 fits checked before loader.
    data = load_development(folder, scope=scope, feature_set='C', expected_per_season=expected_per_season)
    _aligned_partition(data.features, data.labels)
    if not data.metadata.index.identical(data.features.index):
        raise ValueError('Development metadata match_id index mismatch')
    partitions = list(development_folds(data.metadata))
    summaries, attempts = [], dict(lr=0, rf=0, xgb=0, poisson=0)
    for candidate in roster:
        folds = []
        for number, (fit, evaluate) in enumerate(partitions, 1):
            xf, xe = data.features.loc[fit], data.features.loc[evaluate]
            yf, ye = data.labels.loc[fit], data.labels.loc[evaluate]
            started = time.perf_counter()
            fitted = fit_candidate(candidate, xf, yf, scope=scope)
            attempts[candidate['family']] += fitted.fit_attempts
            metrics, status, reason = None, fitted.status, fitted.reason
            if status == 'ok':
                try:
                    metrics = evaluate_candidate(fitted, xe, ye)
                except (ValueError, RuntimeError, FloatingPointError) as exc:
                    status, reason = 'failed', f'evaluation_failed:{type(exc).__name__}'
            preprocessing = {target:pipeline.named_steps['preprocess'].summary()
                             for target,pipeline in fitted.models.items()
                             if hasattr(pipeline.named_steps['preprocess'], 'medians_')}
            folds.append(dict(fold=number, fit_seasons=list(FOLDS[number-1][0]),
                              evaluation_seasons=list(FOLDS[number-1][1]),
                              fit_rows=len(fit), evaluation_rows=len(evaluate),
                              status=status, reason=reason, warnings=fitted.warnings,
                              fit_attempts=fitted.fit_attempts, preprocessing=preprocessing, metrics=metrics))
            if timings is not None:
                timings.append(dict(candidate_id=candidate['id'], fold=number,
                                    duration_seconds=time.perf_counter()-started))
        summaries.append(aggregate_candidate(candidate, folds))
        if progress is not None: progress(candidate['id'], summaries[-1]['status'], sum(attempts.values()))
    if attempts != {'lr':32, 'rf':48, 'xgb':64, 'poisson':32}:
        raise ValueError('Actual estimator fit count differs from approved 176')
    return dict(scope='train_development_only', feature_set='C', rows=len(data.metadata),
                configurations=len(roster), expected_estimator_fits=176, actual_estimator_fits=sum(attempts.values()),
                fit_counts_by_family=attempts, std_ddof=0, candidates=summaries,
                hyperparameters=select_hyperparameters(summaries), dataset_artifact_hashes=data.artifact_hashes)


def published_summary(result):
    if result['scope'] != 'train_development_only': raise ValueError('Development summaries only')
    baseline_path = ROOT/'reports/increment2-v1/published/development_baselines-v1.json'
    baseline = json.loads(baseline_path.read_text(encoding='utf-8'))
    compact = []
    for candidate in result['candidates']:
        baseline_name = {'wdl':'wdl_frequency','ou':'ou_frequency','goals':'mean_goal_poisson'}[candidate['task']]
        metric = candidate['primary_metric']
        folds = []
        baseline_values = []
        for f, b in zip(candidate['folds'], baseline['folds'], strict=True):
            for key in ('fold','fit_seasons','evaluation_seasons','fit_rows','evaluation_rows'):
                if f[key] != b[key]: raise ValueError('Frozen baseline fold mismatch')
            baseline_values.append(b['metrics'][baseline_name][metric])
            folds.append({k:v for k,v in f.items() if k != 'preprocessing'})
        baseline_mean = float(np.mean(baseline_values))
        mean = candidate['primary']['mean']
        compact.append({**candidate, 'folds':folds, 'baseline':dict(name=baseline_name, mean_primary=baseline_mean,
                        improvement=baseline_mean-mean if mean is not None else None)})
    return {**result, 'candidates':compact}


def hyperparameter_freeze(result):
    complete = all(s['status'] == 'hyperparameters_frozen' for s in result['hyperparameters'])
    status = 'development_hyperparameters_frozen' if complete else 'development_hyperparameters_incomplete'
    return dict(record_type='development_hyperparameter_freeze', status=status,
                scope='train_development_only', feature_set='C', final_components_selected=False,
                std_ddof=0, practical_tolerance=.005, threshold_is_statistical_significance=False,
                selected=result['hyperparameters'])
