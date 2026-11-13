"""Version-bound saved-prediction explanations using the established SHAP math.

Only the explicit worker imports this numerical module. Every transformation uses
the authenticated fitted graph; explanation never estimates preprocessing state.
"""
from contextlib import ExitStack
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
from unittest.mock import patch

import numpy as np
import pandas as pd
from scipy.special import expit, logit

from .controlled_models import canonical, digest
from .forecast_metrics import PROBABILITY_SUM_TOLERANCE
from .saved_shap_binding import validate_request
from .wdl_shap_compute import ATOL, matrix, maximum_error, require


LABELS = {'wdl': ['H', 'D', 'A'], 'ou': ['Under', 'Over'],
          'goals': ['home_goals', 'away_goals']}


def array_digest(value):
    a = np.ascontiguousarray(value, dtype='<f8')
    return hashlib.sha256(canonical({'dtype': '<f8', 'shape': list(a.shape), 'order': 'C'})
                          + b'\n' + a.tobytes(order='C')).hexdigest()


def _frame(values, names, ids=None):
    require(isinstance(values, list) and values and all(isinstance(r, list) and len(r) == len(names)
            and all(v is None or type(v) in (int, float) and np.isfinite(v) for v in r) for r in values),
            'SAVED_SHAP_RAW_VALUES_INVALID')
    return pd.DataFrame(values, columns=names, dtype=float,
                        index=None if ids is None else pd.Index(ids, name='match_id'))


def _transform(prep, raw, names):
    # The existing Poisson helper verifies the same fitted value/indicator map
    # used by C21 and CS25; its arithmetic is dimension independent.
    from .poisson_shap_compute import transform
    require(list(prep.get_feature_names_out()) == names + [n + '__missing' for n in names]
            and prep.scale is True, 'SAVED_SHAP_PREPROCESSING_INCOMPATIBLE')
    return transform(prep, raw, names)


def _ou_selected(artifact, raw, z, target, model_id):
    """Use the existing fitted-only binary predictor and observe its routing."""
    from .model_runtime import predict_fitted_ou
    base = artifact['base_pipeline']
    calibrator = artifact['model'].calibrated_classifiers_[0].calibrators[0]
    decision = base.decision_function
    calibrate = calibrator.predict
    margins, inputs = [], []

    def decision_function(frame):
        result = decision(frame)
        margins.append(np.asarray(result).copy())
        return result

    def predict(scores):
        inputs.append(np.asarray(scores).copy())
        return calibrate(scores)

    def forbidden(*args, **kwargs):
        raise ValueError('OU_CALIBRATOR_USED_BASE_PROBABILITY')

    with patch.object(base, 'decision_function', new=decision_function), \
         patch.object(base, 'predict_proba', new=forbidden), \
         patch.object(calibrator, 'predict', new=predict):
        probabilities = np.asarray(predict_fitted_ou(artifact, raw, model_id))
    require(len(margins) == len(inputs) == 1 and margins[0].shape == (len(z),)
            and np.array_equal(margins[0], inputs[0]), 'OU_MARGIN_ROUTING_MISMATCH')
    require(probabilities.shape == (len(z), 2) and probabilities.dtype.kind in 'fiu'
            and np.isfinite(probabilities).all() and ((probabilities > 0) & (probabilities < 1)).all(),
            'OU_SELECTED_PROBABILITY_INVALID_OR_SATURATED')
    margin = z @ target['base_coefficients'] + target['base_intercept']
    score = z @ target['coefficients'] + target['intercept']
    checked = {
        'base_margin_max_abs_error': maximum_error(margins[0], margin, 'BASE_MARGIN_AFFINE_MISMATCH'),
        'calibrated_affine_max_abs_error': maximum_error(score, -(target['a'] * margin + target['b']),
                                                        'CALIBRATED_AFFINE_MISMATCH'),
        'inverse_sigmoid_max_abs_error': maximum_error(expit(score), probabilities[:, 1],
                                                      'CALIBRATED_PROBABILITY_MISMATCH'),
        'selected_log_odds_max_abs_error': maximum_error(score, logit(probabilities[:, 1]),
                                                        'SELECTED_LOG_ODDS_MISMATCH'),
        'complement_max_abs_error': maximum_error(1 - probabilities[:, 1], probabilities[:, 0],
                                                 'OU_COMPLEMENT_MISMATCH'),
    }
    return probabilities, score, checked


def _fit_guards(stack):
    from epl_models.preprocessing import ModelPreprocessor
    from sklearn.preprocessing import StandardScaler, LabelEncoder
    from sklearn.linear_model import LogisticRegression, PoissonRegressor
    from sklearn.calibration import CalibratedClassifierCV, _SigmoidCalibration
    from sklearn.frozen import FrozenEstimator

    def forbidden(*args, **kwargs):
        raise ValueError('SAVED_SHAP_FIT_FORBIDDEN')

    guards = []
    for cls, methods in ((ModelPreprocessor, ('fit', 'fit_transform')),
                         (StandardScaler, ('fit', 'fit_transform')),
                         (LabelEncoder, ('fit', 'fit_transform')),
                         (LogisticRegression, ('fit',)), (PoissonRegressor, ('fit',)),
                         (CalibratedClassifierCV, ('fit',)), (_SigmoidCalibration, ('fit',)),
                         (FrozenEstimator, ('fit',))):
        for method in methods:
            guards.append(stack.enter_context(patch.object(cls, method, side_effect=forbidden)))
    return guards


def compute(request, artifact, loading):
    """Compute one local and one same-reference global summary without writes."""
    import shap
    from threadpoolctl import threadpool_limits

    binding = validate_request(request)
    before_request = digest(request)
    task = request['task']
    record = request['record']
    doc = record['document']
    version = request['version_pin']['tasks'][task]
    bound = version['content']['binding']
    names = version['content']['feature_configuration']['raw_features']
    require(loading['artifacts'][task]['loaded'] is True
            and loading['artifacts'][task]['sha256'] == bound['pipelines'][0]['artifact']['sha256'],
            'SAVED_SHAP_ARTIFACT_MISMATCH')
    background = request['background']
    require(background['feature_names'] == names and artifact['feature_columns'] == names,
            'SAVED_SHAP_FEATURE_MAPPING_MISMATCH')
    local_values = dict(zip(doc['input']['feature_names'], doc['input']['feature_values'], strict=True))
    raw = _frame(background['values'], names, background['match_ids'])
    frame = _frame([[local_values[n] for n in names]], names)
    raw_before, local_before = raw.copy(deep=True), frame.copy(deep=True)
    transformed_hashes, preprocessing, verifications = {}, {}, {}
    transformed_local = {}
    selected = doc['preview']['tasks'][task]['output']

    with threadpool_limits(limits=1), ExitStack() as stack:
        guards = _fit_guards(stack)
        if task == 'wdl':
            from .wdl_shap_compute import build_explainer, explain, OUTPUT_SCALE
            require(artifact['kind'] == 'classifier' and artifact['variant'] == 'raw'
                    and artifact['output_order'] == LABELS[task], 'UNSUPPORTED_WDL_ARTIFACT')
            pipeline = artifact['model']
            prep, estimator = pipeline.named_steps['preprocess'], pipeline.named_steps['estimator']
            preprocessing['wdl'] = digest(prep.summary())
            bg, z = _transform(prep, raw, names), _transform(prep, frame, names)
            bg_before, z_before = bg.copy(), z.copy()
            explainer, positions = build_explainer(estimator, bg, list(prep.get_feature_names_out()), max_samples=len(bg))
            local = explain(estimator, explainer, positions, bg, z)
            global_ = explain(estimator, explainer, positions, bg, bg)
            local_groups, global_groups = local['grouped_values'], global_['grouped_values']
            channels, baselines, scores = local['values'], local['base_values'], local['scores']
            weights = np.exp(scores[0] - np.max(scores[0]))
            reconstructed = weights / weights.sum()
            actual = np.asarray(pipeline.predict_proba(frame))[:, positions]
            verifications['selected_output'] = {'softmax_pipeline_max_abs_error': maximum_error(
                reconstructed, actual[0], 'SAVED_WDL_PIPELINE_PROBABILITY_MISMATCH')}
            unchanged = np.asarray(selected['probabilities'], dtype=float)
            output_tolerance = PROBABILITY_SUM_TOLERANCE
            require(digest(prep.summary()) == preprocessing['wdl'] and np.array_equal(bg, bg_before)
                    and np.array_equal(z, z_before), 'SAVED_SHAP_OPERAND_MUTATION')
            transformed_hashes['wdl'] = array_digest(bg)
            transformed_local['wdl'] = z[0].tolist()
            verifications['local'], verifications['global'] = local['verification'], global_['verification']
            shap_calls = 2
        elif task == 'ou':
            from .ou_shap_compute import inspect_target, build_explainer, explain, OUTPUT_SCALE
            target = inspect_target(artifact)
            prep = artifact['base_pipeline'].named_steps['preprocess']
            preprocessing['ou'] = digest(prep.summary())
            bg, z = _transform(prep, raw, names), _transform(prep, frame, names)
            bg_before, z_before = bg.copy(), z.copy()
            actual, selected_score, checks = _ou_selected(artifact, frame, z, target, bound['configuration_id'])
            _, global_score, global_checks = _ou_selected(artifact, raw, bg, target, bound['configuration_id'])
            explainer = build_explainer(target, bg, list(prep.get_feature_names_out()))
            local, global_ = explain(target, explainer, bg, z), explain(target, explainer, bg, bg)
            checks['selected_affine_score_max_abs_error'] = maximum_error(local['scores'][:, 1], selected_score,
                                                                         'OU_TARGET_MODEL_MISMATCH')
            global_checks['selected_affine_score_max_abs_error'] = maximum_error(global_['scores'][:, 1], global_score,
                                                                                'OU_TARGET_MODEL_MISMATCH')
            local_groups, global_groups = local['grouped'], global_['grouped']
            channels, baselines, scores = local['channels'], local['baselines'], local['scores']
            over = float(expit(local['reconstructed_scores'][0, 1]))
            reconstructed = np.asarray([1 - over, over])
            maximum_error(reconstructed, actual[0], 'SAVED_OU_FITTED_PROBABILITY_MISMATCH')
            unchanged = np.asarray(selected['probabilities'], dtype=float)
            output_tolerance = PROBABILITY_SUM_TOLERANCE
            require(digest(prep.summary()) == preprocessing['ou'] and np.array_equal(bg, bg_before)
                    and np.array_equal(z, z_before), 'SAVED_SHAP_OPERAND_MUTATION')
            transformed_hashes['ou'] = array_digest(bg)
            transformed_local['ou'] = z[0].tolist()
            verifications.update(local=local['verification'], global_=global_['verification'],
                                 selected_output=checks, global_selected_output=global_checks)
            verifications['global'] = verifications.pop('global_')
            shap_calls = 2
        else:
            from .poisson_shap_compute import (inspect_targets, build_explainer, explain,
                                                verify_selected, OUTPUT_SCALE)
            targets = inspect_targets(artifact, names)
            results, globals_, predictions = [], [], []
            for name in LABELS['goals']:
                pipeline = artifact['models'][name]
                prep = pipeline.named_steps['preprocess']
                preprocessing[name] = digest(prep.summary())
                bg, z = _transform(prep, raw, names), _transform(prep, frame, names)
                bg_before, z_before = bg.copy(), z.copy()
                explainer = build_explainer(targets[name], bg, list(prep.get_feature_names_out()))
                local, global_ = explain(targets[name], explainer, bg, z), explain(targets[name], explainer, bg, bg)
                prediction, local_checks = verify_selected(pipeline, frame, z, targets[name], local)
                _, global_checks = verify_selected(pipeline, raw, bg, targets[name], global_)
                require(digest(prep.summary()) == preprocessing[name] and np.array_equal(bg, bg_before)
                        and np.array_equal(z, z_before), 'SAVED_SHAP_OPERAND_MUTATION')
                transformed_hashes[name] = array_digest(bg)
                transformed_local[name] = z[0].tolist()
                results.append(local)
                globals_.append(global_)
                predictions.append(float(prediction[0]))
                verifications[name] = {'local': local['verification'], 'global': global_['verification'],
                                       'selected_output': local_checks, 'global_selected_output': global_checks}
            stack_axis = lambda values, key: np.stack([r[key] for r in values], axis=-1)
            local_groups, global_groups = stack_axis(results, 'grouped'), stack_axis(globals_, 'grouped')
            channels, baselines, scores = (stack_axis(results, key) for key in ('channels', 'baselines', 'scores'))
            reconstructed = np.asarray([r['rates'][0] for r in results])
            maximum_error(reconstructed, np.asarray(predictions), 'SAVED_POISSON_PIPELINE_RATE_MISMATCH')
            unchanged = np.asarray([selected['expected_home_goals'], selected['expected_away_goals']], dtype=float)
            output_tolerance = ATOL
            shap_calls = 4
        require(all(g.call_count == 0 for g in guards), 'SAVED_SHAP_FIT_CALLED')

    require(unchanged.shape == reconstructed.shape and np.isfinite(unchanged).all(), 'SAVED_SHAP_SAVED_OUTPUT_INVALID')
    output_error = float(np.max(np.abs(reconstructed - unchanged)))
    require(output_error <= output_tolerance, 'SAVED_SHAP_SAVED_OUTPUT_MISMATCH')
    require(raw.equals(raw_before) and frame.equals(local_before) and digest(request) == before_request,
            'SAVED_SHAP_INPUT_MUTATION')
    importance = np.mean(np.abs(global_groups), axis=0)
    matrix(importance, 'SAVED_SHAP_GLOBAL_INVALID')
    generated = doc['preview']['completed_at_utc']
    return {
        'schema_version': 'saved-shap-explanation-v1', 'task': task, 'binding': binding,
        'model_id': bound['configuration_id'], 'model_sha256': bound['pipelines'][0]['artifact']['sha256'],
        'method': 'shap.LinearExplainer', 'shap_version': shap.__version__, 'output_scale': OUTPUT_SCALE,
        'labels': LABELS[task], 'computed_at_utc': datetime.now(timezone.utc).isoformat(),
        'absolute_tolerance': ATOL, 'relative_tolerance': 0, 'masker': 'Independent', 'link': 'identity',
        'background_transformed_sha256': transformed_hashes, 'preprocessing_observed_sha256': preprocessing,
        'background_sha256': binding['background_sha256'],
        'local': {'record_id': record['record_id'], 'execution_id': doc['execution_id'],
                  'document_sha256': record['content_sha256'], 'input_revision': doc['input']['revision'],
                  'raw_input_sha256': digest(doc['input']), 'generated_at_utc': generated,
                  'saved_at_utc': record['saved_at_utc'], 'baselines': baselines[0].tolist(),
                  'scores': scores[0].tolist(), 'channel_contributions': channels[0].tolist(),
                  'transformed_values': transformed_local,
                  'saved_output_unchanged': unchanged.tolist(), 'reconstructed_output': reconstructed.tolist(),
                  'max_abs_saved_output_difference': output_error, 'saved_output_absolute_tolerance': output_tolerance,
                  'features': [{'name': n, 'value': local_values[n], 'missing': local_values[n] is None,
                                'contributions': local_groups[0, i].tolist()} for i, n in enumerate(names)]},
        'global': {'rows': len(raw), 'seasons': deepcopy(background['seasons']),
                   'first_match_date': background['first_match_date'], 'last_match_date': background['last_match_date'],
                   'aggregation': 'mean(abs(phi_value + phi_missing))',
                   'background_and_explained_cohort_same': True, 'label_data_used': False,
                   'features': [{'name': n, 'importance': importance[i].tolist()} for i, n in enumerate(names)]},
        'verification': verifications, 'shap_calls': shap_calls, 'fit_calls': 0,
        'limitations': ['Independent masking breaks feature dependencies.',
                        'Background membership evidence: ' + background['provenance']['membership_basis'],
                        'Contributions describe model behavior relative to this version-bound reference; not causal effects or probability percentage points.',
                        'Global magnitudes describe the declared training reference, not predictive performance.',
                        'Sigmoid and exponential links apply to reconstructed whole scores, never individual contributions.'],
    }
