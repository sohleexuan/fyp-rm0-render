"""Regression for two strict fixtures sharing the same authenticated season archive."""
import os
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from fyp_replay_api.source_archive import _utc
from fyp_replay_api.strict_history import StrictFixtureSelection, StrictFixtureSource
from fyp_replay_api.upcoming_main import create_app
from replay_second_fixture_sources import build_source


@pytest.fixture
def source():
    directory = os.environ.get('FYP_TEST_SECOND_STRICT_HISTORY')
    if not directory:
        pytest.skip('Set FYP_TEST_SECOND_STRICT_HISTORY to the second fixture history directory')
    return build_source(Path(directory).parent)


def test_normal_route_resolves_each_cutoff_and_snapshot_from_selected_fixture(source):
    both_accepted = max(binding.cutoff_utc for binding in source.selections.values())
    schedule = source.offline_schedule(clock=lambda: both_accepted)
    with TestClient(create_app(schedule, strict_history_source=source)) as client:
        def verify(match_id, home_id, away_id):
            result = client.get(f'/api/v1/upcoming-fixtures/{match_id}/preparation')
            assert result.status_code == 200
            body = result.json()
            assert body['provider_match_id'] == body['fixture']['provider_match_id'] == match_id
            assert body['fixture']['home_team']['canonical_team_id'] == home_id
            assert body['fixture']['away_team']['canonical_team_id'] == away_id
            assert body['snapshot_checks_passed'] and body['status'] == 'passed'
            assert body['inference_boundary'] == 'disabled'
            assert len(body['checks']) == 13 and all(c['status'] == 'passed' for c in body['checks'].values())
            assert len(body['freshness_items']) == 5 and len(body['source_authentication_items']) == 3
            snapshot = body['strict_snapshot']
            assert _utc(snapshot['information_cutoff_utc']) == source.selections[match_id].cutoff_utc
            return snapshot

        chelsea = verify(560642, 'chelsea', 'leeds')
        city = verify(560643, 'manchester_city', 'fulham')
        assert (chelsea['home_form_ppg_5'], chelsea['away_form_ppg_5']) == (1.8, 1.0)
        assert chelsea['feature_snapshot_sha256'] != city['feature_snapshot_sha256']
        assert city['feature_snapshot_sha256'] == (
            'c248b5393078070f28ee4730f6914d2a2bbcf883262bbf4d6baf0e3e233a8e24'
        )


def test_wrong_source_cannot_substitute_another_fixture_binding(source):
    selected = source.selections[560642]
    wrong = StrictFixtureSelection(source.selections[560643].source, selected.cutoff_utc)
    swapped = StrictFixtureSource({560642: wrong}, schedule_source=selected.source)
    schedule = swapped.offline_schedule(clock=lambda: selected.cutoff_utc)
    with TestClient(create_app(schedule, strict_history_source=swapped)) as client:
        body = client.get('/api/v1/upcoming-fixtures/560642/preparation').json()
        assert body['status'] == 'blocked'
        assert body['checks']['snapshot']['reason_code'] == 'STRICT_HISTORY_EVIDENCE_MISSING'
        assert body['strict_snapshot'] is None
