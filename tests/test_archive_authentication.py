"""Check the actual selected capture graph against the retained strict-input archive."""
from dataclasses import replace
import json
import os
from pathlib import Path

import pytest

from epl_prediction.features import build_feature_snapshot
from epl_prediction.serialization import content_sha256
from fyp_replay_api.archive_authentication import trace_snapshot_captures
from fyp_replay_api.completed_score_archive import CompletedArchiveSource
from fyp_replay_api.source_archive import SourceArchiveError, _utc
from fyp_replay_api.upcoming import UpcomingFixture


@pytest.fixture
def archived():
    variables = ('FYP_TEST_SCORE_ARCHIVE', 'FYP_TEST_COMPLETION_ARCHIVE', 'FYP_TEST_COMPLETED_ARCHIVE')
    if not all(os.environ.get(name) for name in variables):
        pytest.skip('The retained scores, completions and bindings are required')
    scores, completions, bindings = (Path(os.environ[name]) for name in variables)
    data = json.loads((scores / 'acceptance.json').read_bytes())
    fixture = UpcomingFixture.model_validate_json(json.dumps(data['fixture']))
    cutoff = _utc(json.loads((bindings / 'replay-receipt.json').read_bytes())['new_snapshot']['information_cutoff_utc'])
    source = CompletedArchiveSource(scores, completions, bindings)
    original = source(fixture)
    snapshot = build_feature_snapshot(original.fixture, original.history, as_of_utc=cutoff)
    return source, fixture, snapshot


def test_trace_resolves_both_coverage_sources_and_only_selected_versions(archived):
    source, fixture, snapshot = archived
    inventory = trace_snapshot_captures(source, fixture, snapshot)
    assert inventory.snapshot_sha256 == content_sha256(snapshot)
    rows = {item.role: item.as_dict() for item in inventory.captures}
    assert set(rows) == {'season_fixtures', 'season_results_csv', 'historical_completions', 'coverage_gap'}
    assert rows['season_fixtures']['capture_id'] == 'initial-provider'
    assert rows['season_fixtures']['parameters'] == {'season': '2026'}
    assert rows['season_results_csv']['capture_id'] == 'initial-csv'
    assert rows['season_results_csv']['parameters'] == {}
    full, gap = rows['historical_completions'], rows['coverage_gap']
    assert full['capture_id'] != gap['capture_id'] and full['source'] == gap['source'] == 'oddspapi'
    assert full['http_status'] == 200 and gap['http_status'] == 404
    assert full['parameters']['statusId'] == '2'
    assert full['parameters']['to'] == gap['parameters']['from'] and 'statusId' not in gap['parameters']
    for item in rows.values():
        assert len(item['raw_sha256']) == 64 and item['endpoint'].startswith('https://') and '?' not in item['endpoint']
        assert _utc(item['request_started_at_utc']) <= _utc(item['response_received_at_utc']) <= _utc(item['ingested_at_utc'])


def test_legacy_raw_bytes_and_archive_hashes_need_transport_receipts(archived):
    source, fixture, snapshot = archived
    checked = source.authentication_evidence(fixture, snapshot)
    assert checked.status == 'unknown'
    expected = {
        'football-data.org': ['season_fixtures'],
        'football-data.co.uk': ['season_results_csv'],
        'oddspapi': ['historical_completions', 'coverage_gap'],
    }
    assert set(checked.items) == set(expected)
    for name, item in checked.items.items():
        assert item['status'] == 'unknown'
        assert [row['role'] for row in item['evidence']] == expected[name]
        assert all(row['reason_code'] == 'SOURCE_CAPTURE_PROOF_MISSING' for row in item['evidence'])


@pytest.mark.parametrize('change', ['value', 'receipt'])
def test_authentication_inventory_rejects_snapshot_or_receipt_substitution(archived, change):
    source, fixture, snapshot = archived
    if change == 'value':
        values = list(snapshot.feature_values)
        values[0] = 1987
        snapshot = replace(snapshot, feature_values=tuple(values))
    else:
        first, *remaining = snapshot.selected_revisions
        snapshot = replace(snapshot, selected_revisions=(replace(first, receipt_id='other-batch'), *remaining))
    with pytest.raises(SourceArchiveError, match='AUTH_SNAPSHOT_BINDING_MISMATCH'):
        trace_snapshot_captures(source, fixture, snapshot)
