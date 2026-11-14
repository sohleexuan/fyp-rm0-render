"""Reuse the repository's authored SHAP fixture against the packaged validator."""

import pytest

from fyp_replay_api.controlled_models import digest
from fyp_replay_api.saved_shap_binding import Unavailable, validate_explanation


from saved_shap_synthetic import explanation, rebind, request


def case(task, saved_value):
    req = request(task)
    name = req['background']['feature_names'][1]
    data = req['record']['document']['input']
    data['feature_values'][data['feature_names'].index(name)] = saved_value
    data['missing_features'] = [n for n, v in zip(data['feature_names'], data['feature_values'])
                                if v is None]
    rebind(req)
    return req, explanation(req)


@pytest.mark.parametrize('task', ['wdl', 'ou', 'goals'])
@pytest.mark.parametrize('saved_value,changed_value', [(0.0, False), (1.0, True)])
def test_boolean_cannot_replace_equal_numeric_saved_feature(task, saved_value, changed_value):
    req, value = case(task, saved_value)
    value['local']['features'][1]['value'] = changed_value
    with pytest.raises(Unavailable, match='EXPLANATION_FEATURE_MAPPING_MISMATCH'):
        validate_explanation(value, req['record'], task, digest(req['background']))


@pytest.mark.parametrize('task', ['wdl', 'ou', 'goals'])
@pytest.mark.parametrize('saved_value', [None, 0, 0.0, 1, 1.0])
def test_original_null_and_finite_numeric_features_remain_valid(task, saved_value):
    req, value = case(task, saved_value)
    assert validate_explanation(value, req['record'], task, digest(req['background'])) is value
