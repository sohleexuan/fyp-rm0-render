"""Check strict admission before local retained-model execution."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from unittest.mock import Mock

import pytest

from epl_prediction.serialization import content_sha256
from fyp_replay_api.completed_score_archive import CompletedArchiveSource
from fyp_replay_api.strict_history import StrictHistoryReader
from fyp_replay_api.strict_model_execution import run_strict_models
from fyp_replay_api.upcoming import UpcomingFixture


ROOT = Path(__file__).resolve().parents[1]


def preparation_clock():
    return datetime(2026, 11, 18, 13, 54, 26, 243689, tzinfo=timezone.utc)


@pytest.fixture
def archived_case():
    binding_path = os.environ.get('FYP_TEST_COMPLETED_ARCHIVE')
    score_path = os.environ.get('FYP_TEST_SCORE_ARCHIVE')
    if not binding_path or not score_path:
        pytest.skip('Set FYP_TEST_COMPLETED_ARCHIVE and FYP_TEST_SCORE_ARCHIVE to the retained archives')
    bindings = Path(binding_path).resolve()
    scores = Path(score_path).resolve()
    completion = Path(os.environ.get('FYP_TEST_COMPLETION_ARCHIVE',
                                    bindings.parent / 'oddspapi-fixtures-20261118-01')).resolve()
    acceptance = json.loads((scores / 'acceptance.json').read_bytes())
    times = json.loads((scores / 'cutoff.json').read_bytes())
    fixture = UpcomingFixture.model_validate_json(json.dumps(acceptance['fixture']))
    original_cutoff = datetime.fromisoformat(times['input_cutoff_utc']).astimezone(timezone.utc)
    return fixture, CompletedArchiveSource(scores, completion, bindings), original_cutoff


def assert_no_model_execution(result, control_loader):
    assert result['status'] == 'blocked'
    assert result['snapshot_checks_passed'] is False
    assert result['model_loads'] == 0
    assert result['model_calls'] == 0
    assert result['tasks'] == {}
    control_loader.assert_not_called()


def test_original_cutoff_is_rejected_before_resolving_any_model(archived_case):
    fixture, source, old_cutoff = archived_case
    evidence = StrictHistoryReader(lambda: old_cutoff, source).read(fixture)
    assert evidence.failure_reason == 'CORE_HISTORY_INCOMPLETE'
    control_loader = Mock(side_effect=AssertionError('Model control must not be opened'))

    result = run_strict_models(fixture, evidence, clock=lambda: old_cutoff,
                               control_loader=control_loader)

    assert_no_model_execution(result, control_loader)
    assert result['checks']['snapshot'] == {'status': 'blocked', 'reason_code': 'CORE_HISTORY_INCOMPLETE'}


def test_new_snapshot_cannot_execute_with_the_original_cutoff_clock(archived_case):
    fixture, source, old_cutoff = archived_case
    evidence = StrictHistoryReader(preparation_clock, source).read(fixture)
    assert evidence.declaration is not None
    control_loader = Mock(side_effect=AssertionError('Model control must not be opened'))

    result = run_strict_models(fixture, evidence, clock=lambda: old_cutoff,
                               control_loader=control_loader)

    assert_no_model_execution(result, control_loader)
    assert result['checks']['time_order'] == {'status': 'blocked', 'reason_code': 'INPUT_CUTOFF_AFTER_CHECK'}


def test_kickoff_blocks_model_loading_even_for_previously_valid_evidence(archived_case):
    fixture, source, _ = archived_case
    evidence = StrictHistoryReader(preparation_clock, source).read(fixture)
    assert evidence.declaration is not None
    control_loader = Mock(side_effect=AssertionError('Model control must not be opened'))

    result = run_strict_models(fixture, evidence, clock=lambda: fixture.kickoff_at_utc,
                               control_loader=control_loader)

    assert_no_model_execution(result, control_loader)
    assert result['match_conditions']['kickoff']['reason_code'] == 'KICKOFF_NOT_FUTURE'


@pytest.mark.skipif(os.environ.get('FYP_TEST_REAL_MODEL_RUNTIME') != '1',
                    reason='Set FYP_TEST_REAL_MODEL_RUNTIME=1 to execute the retained numerical runtime')
def test_exact_validated_snapshot_runs_all_three_controlled_models(archived_case):
    from cloud_workers import build_retained_control
    from epl_prediction.prospective_startup import RETAINED_PINS

    fixture, source, _ = archived_case
    evidence = StrictHistoryReader(preparation_clock, source).read(fixture)
    assert evidence.declaration is not None
    before = content_sha256(evidence.declaration.snapshot)
    control_loader = Mock(side_effect=lambda: build_retained_control(ROOT / 'development'))

    immediately_before_kickoff = fixture.kickoff_at_utc - timedelta(microseconds=1)
    result = run_strict_models(fixture, evidence, clock=lambda: immediately_before_kickoff, control_loader=control_loader)

    assert result['status'] == 'computed'
    assert result['snapshot_checks_passed'] is True
    assert result['model_loads'] == 1
    assert result['model_calls'] == 3
    control_loader.assert_called_once_with()
    assert content_sha256(evidence.declaration.snapshot) == before
    feature_sets = json.loads((ROOT / 'fyp/config/experiments/feature_sets-v1.json').read_bytes())['feature_sets']
    snapshot = evidence.declaration.snapshot
    assert set(result['field_mapping']) == {'wdl', 'ou', 'goals'}
    for task, feature_set in (('wdl', 'C'), ('ou', 'C'), ('goals', 'CS')):
        mapping = result['field_mapping'][task]
        columns = feature_sets[feature_set]
        indices = [snapshot.feature_names.index(name) for name in columns]
        assert mapping['raw_features'] == columns
        assert mapping['snapshot_indices'] == indices
        assert mapping['raw_values'] == [snapshot.feature_values[index] for index in indices]
        assert mapping['transformed_features'] == columns + [f'{name}__missing' for name in columns]
    assert set(result['tasks']) == {'wdl', 'ou', 'goals'}
    assert all(task['status'] == 'computed' for task in result['tasks'].values())
    for task in ('wdl', 'ou'):
        probabilities = result['tasks'][task]['output']['probabilities']
        assert all(0 <= value <= 1 for value in probabilities)
        assert sum(probabilities) == pytest.approx(1, abs=1e-12)
    goals = result['tasks']['goals']['output']
    assert goals['expected_home_goals'] > 0
    assert goals['expected_away_goals'] > 0
    assert len(goals['top_scorelines']) == 5
    for name in ('home_goal_distribution', 'away_goal_distribution'):
        assert len(goals[name]) == goals['K'] + 1
        assert sum(goals[name]) == pytest.approx(1, abs=1e-12)
    for pin in RETAINED_PINS:
        assert result['loading']['artifacts'][pin.task]['loaded'] is True
        assert result['loading']['artifacts'][pin.task]['sha256'] == pin.sha256
