"""Check the new capture-linked history with the original accepted local archive."""
from dataclasses import replace
from datetime import timedelta
import json
import os
from pathlib import Path

import pytest

from epl_prediction.features import build_feature_snapshot
from fyp_replay_api.collected_history import CollectedHistorySource
from fyp_replay_api.source_archive import SourceArchiveError, _utc
from fyp_replay_api.strict_history import StrictHistoryReader
from fyp_replay_api.upcoming import UpcomingFixture, check_match_conditions, load_aliases, project


@pytest.fixture
def collected():
    score = os.environ.get('FYP_TEST_SCORE_ARCHIVE')
    if not score:
        pytest.skip('Set FYP_TEST_SCORE_ARCHIVE to the retained score archive')
    score = Path(score)
    cycle = Path(os.environ.get('FYP_TEST_AUTHENTICATED_COLLECTION',
                                score.parent / 'strict-source-authentication-560643-20261118-01'))
    if not (cycle / 'history.sqlite').is_file():
        pytest.skip('Set FYP_TEST_AUTHENTICATED_COLLECTION to the accepted collection')
    fixture = UpcomingFixture.model_validate_json(json.dumps(json.loads((score / 'acceptance.json').read_bytes())['fixture']))
    cutoff = _utc(json.loads((cycle / 'history-acceptance.json').read_bytes())['accepted_at_utc'])
    return CollectedHistorySource(cycle), fixture, cutoff


def test_collected_capture_ids_are_the_ones_consumed_by_the_snapshot(collected):
    source, fixture, cutoff = collected
    history = source(fixture)
    snapshot = build_feature_snapshot(history.fixture, history.history, as_of_utc=cutoff)
    by_role = {r.role: r for r in source.selected_capture_records(fixture, snapshot).captures}
    assert set(by_role) == {'season_fixtures', 'season_results_csv', 'historical_completions', 'coverage_gap'}
    assert sum(r.group == 'result' for r in snapshot.selected_revisions) == 100
    assert next(r.receipt_id for r in snapshot.selected_revisions if r.group == 'fixture') == by_role['season_fixtures'].capture_id
    assert all(r.capture_id == json.loads((source.cycle / 'captures' / r.role / 'capture.json').read_bytes())['capture_id']
               for r in by_role.values())
    with pytest.raises(SourceArchiveError, match='AUTH_SNAPSHOT_BINDING_MISMATCH'):
        source.selected_capture_records(fixture, replace(snapshot, selected_revisions=snapshot.selected_revisions[:-1]))


def test_cutoff_before_history_acceptance_blocks_even_with_all_four_captures(collected):
    source, fixture, accepted = collected
    reader = StrictHistoryReader(lambda: accepted, source, input_cutoff_utc=accepted - timedelta(microseconds=1))
    assert reader.read(fixture).failure_reason == 'CORE_HISTORY_INCOMPLETE'


@pytest.mark.parametrize('role,field,bad', [
    ('historical_completions', 'parameters', {}),
    ('coverage_gap', 'endpoint', 'https://unrelated.invalid/v4/fixtures'),
])
def test_collected_history_rejects_wrong_request_binding(collected, monkeypatch, role, field, bad):
    from fyp_replay_api import collected_history
    source, fixture, _ = collected
    read = collected_history.read_capture

    def changed(cycle, selected_role):
        record, raw = read(cycle, selected_role)
        return (dict(record, **{field: bad}) if selected_role == role else record), raw

    monkeypatch.setattr(collected_history, 'read_capture', changed)
    with pytest.raises(SourceArchiveError, match='COLLECTED_REQUEST_MISMATCH'):
        source(fixture)


def test_two_fixture_bindings_reuse_originals_without_reusing_the_snapshot(collected):
    from epl_prediction.serialization import content_sha256

    original, first_fixture, first_cutoff = collected
    setting = os.environ.get('FYP_TEST_SECOND_STRICT_HISTORY')
    if not setting:
        pytest.skip('Set FYP_TEST_SECOND_STRICT_HISTORY to the separately accepted history directory')
    directory = Path(setting)
    second_cutoff = _utc(json.loads((directory/'history-acceptance.json').read_bytes())['accepted_at_utc'])
    schedule, _ = project(original.season_payload(), load_aliases())
    target, = (f for f in schedule if f.provider_match_id == 560642)
    second_fixture = UpcomingFixture(**target.model_dump(),
                                    condition_checks=check_match_conditions(target, second_cutoff))
    second = CollectedHistorySource(original.cycle, history_directory=directory)
    first_evidence = StrictHistoryReader(lambda: first_cutoff, original).read(first_fixture)
    second_evidence = StrictHistoryReader(lambda: second_cutoff, second).read(second_fixture)
    assert first_evidence.declaration is not None and second_evidence.declaration is not None
    first_snapshot = first_evidence.declaration.snapshot
    second_snapshot = second_evidence.declaration.snapshot
    assert original(second_fixture) is None and second(first_fixture) is None
    assert second_snapshot.fixture_id != first_snapshot.fixture_id
    assert content_sha256(second_snapshot) != content_sha256(first_snapshot)
    assert second_snapshot.feature_map['home_form_ppg_5'] == 1.8
    assert second_snapshot.feature_map['away_form_ppg_5'] == 1.0
    assert second.selected_capture_records(second_fixture, second_snapshot).captures == \
        original.selected_capture_records(first_fixture, first_snapshot).captures
