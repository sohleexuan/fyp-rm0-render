"""Frozen C-only candidate factories, fit-only training and named prediction boundaries."""

from dataclasses import dataclass, field
import hashlib
from itertools import product
import json
import warnings

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import LogisticRegression, PoissonRegressor
from sklearn.pipeline import Pipeline
from threadpoolctl import threadpool_limits
from xgboost import XGBClassifier

from .experiments import validate_protocol
from .features import feature_columns
from .metrics import (ORDERS, GOAL_COLUMNS, _validate_named_inputs, _probabilities,
                      _goal_array, classification_metrics, goal_metrics)
from .preprocessing import ModelPreprocessor
from .splits import require_development

MODEL_SPEC_SHA256 = '3e6e5c223da2231833acc69ac44ef7767aee09e837713c30444b7954417f7191'


def candidate_roster():
    config = validate_protocol()
    models = config['models']
    # Bind both grids and fixed values to the approved protocol, not just its count.
    digest = hashlib.sha256(json.dumps(models, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    if digest != MODEL_SPEC_SHA256:
        raise ValueError('Frozen model parameters or grids changed')
    result = []
    for family in ('lr', 'rf', 'xgb', 'poisson'):
        definition = models[family]
        for task in (('goals',) if family == 'poisson' else ('wdl', 'ou')):
            grid = definition['grid']
            for number, values in enumerate(product(*grid.values()), 1):
                parameters = {**definition['fixed'], **definition.get('tasks', {}).get(task, {}),
                              **dict(zip(grid, values, strict=True))}
                result.append(dict(id=f'{family}_{task}_C_g{number:02}', family=family, task=task,
                                   feature_set='C', parameters=parameters))
    counts = {family: sum(4 * (2 if c['task'] == 'goals' else 1)
                         for c in result if c['family'] == family)
              for family in models}
    if (len(result) != 40 or len({c['id'] for c in result}) != 40
            or counts != {'lr':32, 'rf':48, 'xgb':64, 'poisson':32}):
        raise ValueError('Frozen roster must have 40 configurations and 176 estimator fits')
    return result


def build_pipelines(candidate):
    if candidate not in candidate_roster():
        raise ValueError('Only exact frozen core candidate configurations are permitted')
    return _make_pipelines(candidate)


def _make_pipelines(candidate):
    """Construct fresh pipelines after the calling checkpoint validates its roster."""
    family = candidate['family']
    constructor = {'lr':LogisticRegression, 'rf':RandomForestClassifier,
                   'xgb':XGBClassifier, 'poisson':PoissonRegressor}[family]
    targets = GOAL_COLUMNS if family == 'poisson' else [candidate['task']]
    return {target: Pipeline([('preprocess', ModelPreprocessor(feature_set=candidate['feature_set'], scale=family in ('lr','poisson'))),
                              ('estimator', constructor(**candidate['parameters']))]) for target in targets}


def _index_contract(frame):
    if not isinstance(frame, (pd.Series, pd.DataFrame)):
        raise ValueError('Expected pandas input indexed by match_id')
    index = frame.index
    if (isinstance(index, pd.MultiIndex) or index.name != 'match_id' or not index.is_unique
            or not len(index) or not all(isinstance(v,str) and v.strip() for v in index)):
        raise ValueError('Expected unique nonempty string match_id index')


def encode_labels(labels, task):
    _index_contract(labels)
    if not isinstance(labels, pd.Series) or task not in ORDERS:
        raise ValueError('Expected classification Series and known task')
    order = ORDERS[task]
    if labels.isna().any() or set(labels) != set(order):
        raise ValueError('Fit labels require exactly all frozen classes without missing labels')
    return labels.map({label: code for code,label in enumerate(order)}).astype(int)


def decode_labels(encoded, task):
    _index_contract(encoded)
    if (not isinstance(encoded, pd.Series) or task not in ORDERS or encoded.isna().any()
            or not all(isinstance(v,(int,np.integer)) and not isinstance(v,bool)
                       and 0 <= v < len(ORDERS[task]) for v in encoded)):
        raise ValueError('Unexpected encoded classes')
    return encoded.map(dict(enumerate(ORDERS[task])))


def probability_frame(model, x, task):
    _index_contract(x)
    if task not in ORDERS: raise ValueError('Unknown task')
    classes = np.asarray(model.classes_)
    expected = list(range(len(ORDERS[task])))
    if (classes.ndim != 1 or not np.issubdtype(classes.dtype, np.integer)
            or len(classes) != len(expected) or set(classes.tolist()) != set(expected)):
        raise ValueError(f'Expected unique encoded classes {expected}; actual {classes.tolist()}')
    raw = model.predict_proba(x)
    # Preserve float32 tolerance for XGBoost; validate before converting/reordering.
    _probabilities(raw, len(x), len(expected))
    positions = [classes.tolist().index(code) for code in expected]
    return pd.DataFrame(raw[:,positions], index=x.index, columns=ORDERS[task])


def _aligned_partition(x, labels, feature_set='C'):
    _index_contract(x); _index_contract(labels)
    if not isinstance(x,pd.DataFrame) or list(x.columns) != feature_columns(feature_set):
        raise ValueError(f'Expected exactly the ordered {feature_set} feature columns')
    if not isinstance(labels,pd.DataFrame) or not labels.columns.is_unique:
        raise ValueError('Expected uniquely named label columns')
    if not x.index.identical(labels.index):
        raise ValueError('Expected exact ordered feature/label match_id index identity')


@dataclass
class CandidateFit:
    candidate: dict
    models: dict
    status: str = 'ok'
    reason: str | None = None
    warnings: list = field(default_factory=list)
    fit_attempts: int = 0


def fit_candidate(candidate, x_fit, labels_fit, *, scope='train'):
    require_development(scope)
    _aligned_partition(x_fit, labels_fit)
    models = build_pipelines(candidate)
    return _fit_models(candidate, models, x_fit, labels_fit)


def _fit_models(candidate, models, x_fit, labels_fit):
    """Fit validated checkpoint pipelines; no evaluation inputs are accepted."""
    task = candidate['task']
    if task == 'goals':
        targets = labels_fit[GOAL_COLUMNS]
        _validate_named_inputs(targets, targets, GOAL_COLUMNS, goals=True)
        _goal_array(targets)
        y = {name: targets[name].to_numpy() for name in GOAL_COLUMNS}
    else:
        column = 'result' if task == 'wdl' else 'over_2_5'
        y = {task: encode_labels(labels_fit[column], task).to_numpy()}
    result = CandidateFit(candidate, models)
    with threadpool_limits(limits=1):
        for target, pipeline in models.items():
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter('always')
                result.fit_attempts += 1
                try:
                    # Evaluation features/labels cannot be passed through this signature.
                    pipeline.fit(x_fit, y[target])
                except (ValueError, RuntimeError, FloatingPointError) as exc:
                    result.status = 'failed'
                    result.reason = f'{target}: estimator_fit_failed:{type(exc).__name__}'
            for warning in caught:
                convergence = issubclass(warning.category, ConvergenceWarning)
                result.warnings.append(dict(target=target, category=warning.category.__name__,
                                            reason='convergence_not_reached' if convergence else 'fit_warning'))
                if convergence and result.status != 'failed':
                    result.status = 'convergence_warning'
                    result.reason = 'Convergence warning makes the candidate ineligible'
    return result


def evaluate_candidate(fitted, x_evaluation, labels_evaluation):
    _aligned_partition(x_evaluation, labels_evaluation, fitted.candidate['feature_set'])
    if fitted.status != 'ok': raise ValueError('Ineligible candidate cannot be scored')
    task = fitted.candidate['task']
    with threadpool_limits(limits=1):
        if task == 'goals':
            rates = pd.DataFrame({target: fitted.models[target].predict(x_evaluation)
                                  for target in GOAL_COLUMNS}, index=x_evaluation.index)
            return goal_metrics(labels_evaluation[GOAL_COLUMNS], rates)
        prediction = probability_frame(fitted.models[task], x_evaluation, task)
        column = 'result' if task == 'wdl' else 'over_2_5'
        return classification_metrics(labels_evaluation[column], prediction, order=ORDERS[task], task=task)
