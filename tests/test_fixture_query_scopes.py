"""Fixture-specific collection scopes must reach the selected match's UTC date."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from fyp_replay_api import collect_authenticated_sources as collector
from fyp_replay_api import collected_history
from fyp_replay_api import season_collection_pool
from fyp_replay_api.completed_score_archive import (
    COMPLETION_FILTERS, GAP_FILTERS, CompletedArchiveSource, archived_cutoff_inventory, cutoff_query_scopes,
    fixture_query_scopes,
)
from fyp_replay_api.source_archive import SourceArchiveError, _utc
from fyp_replay_api.strict_score_archive import INITIAL_API


@pytest.fixture
def season():
    """A complete synthetic ordered-pair inventory, with two retained match dates."""
    league = {'id': 2021, 'code': 'PL'}
    season = {'id': 2502, 'startDate': '2026-08-21'}
    matches = []
    for home in range(20):
        for away in range(20):
            if home == away:
                continue
            index = len(matches)
            kickoff = ('2026-11-08T15:00:00Z' if index < 100 else
                       '2026-11-21T15:00:00Z' if index < 102 else
                       '2026-11-22T15:00:00Z' if index < 110 else
                       '2026-11-27T20:00:00Z' if index == 110 else
                       '2026-12-01T15:00:00Z')
            matches.append(dict(id=700000 + index, utcDate=kickoff,
                                competition=dict(league), season=dict(season),
                                homeTeam={'id': home}, awayTeam={'id': away}))
    for index, fixture_id in ((100, 560642), (101, 560643), (110, 560658)):
        matches[index]['id'] = fixture_id
    return {'competition': league, 'matches': matches}


def test_new_fixture_scopes_include_new_history_and_reach_its_own_date(season):
    completion, gap = fixture_query_scopes(season, 560658)
    assert completion == dict(COMPLETION_FILTERS, to='2026-11-23T00:00:00Z')
    assert gap == dict(GAP_FILTERS, **{'from': completion['to'], 'to': '2026-11-27T00:00:00Z'})
    covered = [row for row in season['matches']
               if _utc(completion['from']) <= _utc(row['utcDate']) < _utc(completion['to'])]
    assert len(covered) == 110
    assert not any(_utc(gap['from']) <= _utc(row['utcDate']) < _utc(gap['to'])
                   for row in season['matches'])
    assert 560658 not in {row['id'] for row in covered}


@pytest.mark.parametrize('fixture_id', [560642, 560643])
def test_original_two_fixture_dates_preserve_existing_capture_scopes(season, fixture_id):
    assert fixture_query_scopes(season, fixture_id) == (COMPLETION_FILTERS, GAP_FILTERS)


def test_consecutive_matchday_retains_nonempty_gap_without_excluding_prior_games(season):
    target = next(row for row in season['matches'] if row['id'] == 560658)
    target['utcDate'] = '2026-11-23T20:00:00Z'
    completion, gap = fixture_query_scopes(season, 560658)
    assert completion['to'] == gap['from'] == '2026-11-22T15:00:01Z'
    assert gap['to'] == '2026-11-23T00:00:00Z'
    assert _utc(gap['from']) < _utc(gap['to'])
    prior = [row for row in season['matches'] if _utc(row['utcDate']) < _utc(gap['to'])]
    assert len(prior) == 110
    assert all(_utc(row['utcDate']) < _utc(completion['to']) for row in prior)


@pytest.mark.parametrize('mutation', ['missing', 'duplicate_id', 'duplicate_pair', 'foreign_league', 'mixed_season'])
def test_incomplete_or_mixed_inventory_cannot_define_collection_scope(season, mutation):
    if mutation == 'missing':
        season['matches'].pop()
    elif mutation == 'duplicate_id':
        season['matches'][1]['id'] = season['matches'][0]['id']
    elif mutation == 'duplicate_pair':
        season['matches'][1]['awayTeam'] = deepcopy(season['matches'][0]['awayTeam'])
    elif mutation == 'foreign_league':
        season['competition']['code'] = 'OTHER'
    else:
        season['matches'][0]['season']['id'] = 9999
    with pytest.raises(SourceArchiveError, match='COVERAGE_SEASON_INCOMPLETE'):
        fixture_query_scopes(season, 560658)


def test_unknown_fixture_cannot_reuse_another_fixture_scope(season):
    with pytest.raises(SourceArchiveError, match='SOURCE_TARGET_FIXTURE_MISMATCH'):
        fixture_query_scopes(season, 999999)


def test_collector_derives_all_odds_queries_from_verified_selected_fixture(season, monkeypatch):
    source, endpoint, parameters = collector.QUERIES['season_fixtures']
    receipt = dict(source=source, endpoint=endpoint, parameters=parameters, http_status=200)
    monkeypatch.setattr(collector, 'read_capture', lambda cycle, role: (receipt, json.dumps(season).encode()))
    monkeypatch.setattr(collector, 'load_proof', lambda cycle, role: object())
    monkeypatch.setattr(collector, 'verify_proof', lambda *args: ('passed', 'SOURCE_AUTHENTICATED'))
    completion, gap = fixture_query_scopes(season, 560658)
    assert collector.requested_filters(None, 'historical_completions', 560658, None) == completion
    assert collector.requested_filters(None, 'coverage_gap', 560658, None) == gap
    assert collector.requested_filters(None, 'completion_review', 560658, None) == {
        key: value for key, value in completion.items() if key != 'statusId'}
    monkeypatch.setattr(collector, 'verify_proof', lambda *args: ('failed', 'AUTH_TEST_REJECTED'))
    with pytest.raises(ValueError, match='AUTH_TEST_REJECTED'):
        collector.requested_filters(None, 'historical_completions', 560658, None)


def test_collector_rejects_wrong_season_request_before_using_payload(season, monkeypatch):
    source, endpoint, _ = collector.QUERIES['season_fixtures']
    receipt = dict(source=source, endpoint=endpoint, parameters={'season': '2025'}, http_status=200)
    monkeypatch.setattr(collector, 'read_capture', lambda cycle, role: (receipt, json.dumps(season).encode()))
    with pytest.raises(ValueError, match='COLLECTED_REQUEST_MISMATCH'):
        collector.requested_filters(None, 'historical_completions', 560658, None)


@pytest.mark.parametrize('role', ['historical_completions', 'coverage_gap'])
def test_collected_history_rejects_previous_fixture_query_receipt(season, monkeypatch, role):
    completion, gap = fixture_query_scopes(season, 560658)
    old = COMPLETION_FILTERS if role == 'historical_completions' else GAP_FILTERS
    def capture(cycle, selected_role):
        scope = old if selected_role == role else completion if selected_role == 'historical_completions' else gap
        return dict(source='oddspapi', role=selected_role, endpoint='https://api.oddspapi.io/v4/fixtures',
                    parameters={key: str(value) for key, value in scope.items()}, http_status=200), b'[]'
    monkeypatch.setattr(collected_history, 'read_capture', capture)
    with pytest.raises(SourceArchiveError, match='COLLECTED_REQUEST_MISMATCH'):
        collected_history._odds_packets(None, scopes=(completion, gap))


def test_assembly_rejects_gap_that_stops_at_previous_fixture_date(season):
    fixture = SimpleNamespace(provider_match_id=560658, kickoff_at_utc=_utc('2026-11-27T20:00:00Z'))
    with pytest.raises(SourceArchiveError, match='COVERAGE_GAP_DOES_NOT_REACH_TARGET'):
        CompletedArchiveSource.assemble_history(
            fixture, None, None, None, None, None, None, None,
            {INITIAL_API: season}, None, None, {'request_parameters': GAP_FILTERS}, None)


def test_archive_reuse_selects_only_history_available_at_its_own_cutoff(season):
    rows = season['matches']
    for row in rows:
        row['status'] = 'FINISHED' if row['utcDate'] < '2026-11-25' else 'TIMED'
    anchor, selected = rows[110], rows[111]
    fixture = SimpleNamespace(provider_match_id=selected['id'], kickoff_at_utc=_utc(selected['utcDate']))
    completion, gap = fixture_query_scopes(season, anchor['id'])
    as_of = _utc('2026-11-25T19:45:00Z')
    historical, future = archived_cutoff_inventory(season, fixture, as_of, completion, gap)
    assert historical == {row['id'] for row in rows[:110]}
    assert future == {anchor['id']}
    assert selected['id'] not in historical | future
    with pytest.raises(SourceArchiveError, match='COVERAGE_GAP_DOES_NOT_REACH_CUTOFF'):
        archived_cutoff_inventory(season, fixture, _utc('2026-11-27T00:00:01Z'), completion, gap)
    anchor['utcDate'] = '2026-11-25T18:45:00Z'
    with pytest.raises(SourceArchiveError, match='COVERAGE_RESULT_SET_MISMATCH'):
        archived_cutoff_inventory(season, fixture, as_of, completion, gap)


def test_rolling_collection_query_ends_before_next_unplayed_fixture(season):
    rows = season['matches']
    for i,row in enumerate(rows):
        row['status'] = 'FINISHED' if i < 110 else 'TIMED'
    at = _utc('2026-11-25T19:45:00Z')
    target = SimpleNamespace(provider_match_id=rows[111]['id'], kickoff_at_utc=_utc(rows[111]['utcDate']))
    completion, gap = cutoff_query_scopes(season, target.provider_match_id, at)
    assert gap['to'] == '2026-11-27T19:59:59Z'
    history, excluded = archived_cutoff_inventory(season, target, at, completion, gap)
    assert history == {row['id'] for row in rows[:110]}
    assert excluded == {rows[110]['id']}
    with pytest.raises(SourceArchiveError, match='COVERAGE_RESULT_SET_MISMATCH'):
        cutoff_query_scopes(season, target.provider_match_id, _utc(rows[110]['utcDate']))


def test_prepare_requires_fresh_schedule_on_selected_revision_mismatch(season, tmp_path, monkeypatch):
    at = _utc('2026-11-25T19:45:00Z')
    fixture = SimpleNamespace(provider_match_id=season['matches'][111]['id'], season_id=2502)
    base = SimpleNamespace(cycle=tmp_path / 'bundle', verifier=object())
    packets = {role: dict(response_received_at_utc=at.isoformat(), raw_sha256=role)
               for role in season_collection_pool.ROLES}
    monkeypatch.setattr(season_collection_pool, '_read_cycle', lambda *args: (packets, season))
    def mismatch(payload, selected):
        assert selected is fixture
        raise SourceArchiveError('SOURCE_TARGET_FIXTURE_MISMATCH')
    monkeypatch.setattr(season_collection_pool, '_target', mismatch)
    evidence, refresh = season_collection_pool._candidate(base, fixture, None, at)
    assert evidence == (base.cycle, packets, season) and refresh == 'schedule'
    def tampered(*args):
        raise ValueError('MISMATCH')
    monkeypatch.setattr(season_collection_pool, '_read_cycle', tampered)
    with pytest.raises(SourceArchiveError, match='SOURCE_CAPTURE_PROOF_UNTRUSTED'):
        season_collection_pool._candidate(base, fixture, None, at)
