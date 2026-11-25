"""Opt-in checks using copied score, completion and coverage archives."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3

from fastapi.testclient import TestClient
import pytest

from epl_prediction.features import build_feature_snapshot
from epl_prediction.prospective_contracts import validate_snapshot
from fyp_replay_api.completed_score_archive import CompletedArchiveSource
from fyp_replay_api.source_archive import SourceArchiveError
from fyp_replay_api.strict_history import StrictHistoryEvidence
from fyp_replay_api.upcoming import UpcomingFixture, UpcomingResponse, check_match_conditions
from fyp_replay_api.upcoming_main import create_app


def read_json(path):
    return json.loads(path.read_bytes())


def write_json(path, value):
    path.write_text(json.dumps(value), encoding='utf-8')


def instant(value):
    return datetime.fromisoformat(value).astimezone(timezone.utc)


@pytest.fixture
def completed_archives(tmp_path):
    binding_path = os.environ.get('FYP_TEST_COMPLETED_ARCHIVE')
    score_path = os.environ.get('FYP_TEST_SCORE_ARCHIVE')
    if not binding_path or not score_path:
        pytest.skip('Set FYP_TEST_COMPLETED_ARCHIVE and FYP_TEST_SCORE_ARCHIVE to the retained archives')
    binding = Path(binding_path).resolve()
    completion = Path(os.environ.get('FYP_TEST_COMPLETION_ARCHIVE',
                                    binding.parent / 'oddspapi-fixtures-20261118-01')).resolve()
    sources = {'scores': Path(score_path).resolve(), 'completion': completion, 'bindings': binding}
    copies = {}
    for name, source in sources.items():
        if not source.is_dir():
            pytest.fail(f'{name} archive directory is missing')
        destination = tmp_path / name
        shutil.copytree(source, destination)
        copies[name] = destination
    return copies


@pytest.fixture
def target_fixture(completed_archives):
    acceptance = read_json(completed_archives['scores'] / 'acceptance.json')
    fixture = UpcomingFixture.model_validate_json(json.dumps(acceptance['fixture']))
    assert fixture.provider_match_id == 560643
    return fixture


def completed_source(archives):
    return CompletedArchiveSource(archives['scores'], archives['completion'], archives['bindings'])


@pytest.fixture
def accepted_cutoff(completed_archives):
    replay = read_json(completed_archives['bindings'] / 'replay-receipt.json')
    return instant(replay['new_snapshot']['information_cutoff_utc'])


def fingerprints(archives):
    return {str(path): hashlib.sha256(path.read_bytes()).hexdigest()
            for directory in archives.values() for path in directory.rglob('*') if path.is_file()}


def rewrite_artifact(archives, kind, value):
    """Reseal copied local metadata so fact checks must detect the mutation."""
    directory = archives['bindings']
    content = dict(value)
    content.pop('content_sha256', None)
    canonical = lambda obj: json.dumps(obj, ensure_ascii=False, sort_keys=True,
                                      separators=(',', ':'), allow_nan=False).encode('utf-8')
    value['content_sha256'] = hashlib.sha256(canonical(content)).hexdigest()
    raw = canonical(value)
    digest = hashlib.sha256(raw).hexdigest()
    (directory / f'{kind}.json').write_bytes(raw)
    receipt_path = directory / ('binding-receipt.json' if kind == 'bindings' else 'coverage-receipt.json')
    receipt = read_json(receipt_path)
    receipt['artifact_sha256'] = digest
    write_json(receipt_path, receipt)
    with closing(sqlite3.connect(directory / 'evidence.sqlite')) as database, database:
        updated = database.execute('UPDATE artifacts SET content_sha256=?,payload_json=? WHERE kind=?',
                                   (digest, raw.decode('utf-8'), kind))
        assert updated.rowcount == 1
    if kind == 'bindings':
        coverage = read_json(directory / 'coverage.json')
        coverage['binding_sha256'] = value['content_sha256']
        rewrite_artifact(archives, 'coverage', coverage)


class RetainedSchedule:
    def __init__(self, fixture, clock):
        self.fixture = fixture
        self.clock = clock

    def cached_fixtures(self):
        now = self.clock()
        return UpcomingResponse(state='available', issue=None, retrieved_at_utc=now,
            checked_at_utc=now, next_refresh_at_utc=now + timedelta(minutes=5),
            window_start_date=now.date(), window_end_date_exclusive=now.date() + timedelta(days=14),
            cached=True, warnings=[], items=[self.fixture.model_copy(
                update={'condition_checks': check_match_conditions(self.fixture, now)})])


def preparation(archives, fixture, clock):
    app = create_app(RetainedSchedule(fixture, clock), strict_history_source=completed_source(archives))
    with TestClient(app) as client:
        response = client.get(f'/api/v1/upcoming-fixtures/{fixture.provider_match_id}/preparation')
    assert response.status_code == 200
    return response.json()


def test_reads_complete_history_from_exact_archived_versions(completed_archives, target_fixture, accepted_cutoff):
    original = fingerprints(completed_archives)
    evidence = completed_source(completed_archives)(target_fixture)
    assert type(evidence) is StrictHistoryEvidence
    assert evidence.evidence_mode == 'prospective_unverified'
    assert len(evidence.history.matches) == 100
    assert len(evidence.history.coverage) == 1
    coverage = evidence.history.coverage[0]
    assert coverage.complete is True
    assert coverage.before_date == target_fixture.kickoff_at_utc.date()
    assert set(coverage.expected_match_ids) == {match.match_id for match in evidence.history.matches}
    expected_ends = {instant(row['trueEndTime']) for row in read_json(
        completed_archives['completion'] / 'response.json')}
    assert {match.results[0].completed_at_utc for match in evidence.history.matches} == expected_ends
    for match in evidence.history.matches:
        result = match.results[0]
        assert result.observation.first_observed_at >= result.completed_at_utc
        assert result.observation.ingested_at >= result.observation.first_observed_at
    snapshot = build_feature_snapshot(evidence.fixture, evidence.history, as_of_utc=accepted_cutoff)
    assert validate_snapshot(snapshot).core_ready is True
    assert fingerprints(completed_archives) == original


def test_preparation_passes_at_the_archived_new_cutoff(completed_archives, target_fixture, accepted_cutoff):
    assert accepted_cutoff < target_fixture.kickoff_at_utc
    body = preparation(completed_archives, target_fixture, lambda: accepted_cutoff)
    assert instant(body['checked_at_utc']) == accepted_cutoff
    assert instant(body['strict_snapshot']['information_cutoff_utc']) == accepted_cutoff
    assert body['snapshot_checks_passed'] is True
    assert body['evidence_mode'] == 'prospective_unverified'
    assert body['predictions_available'] is False
    assert body['inference_boundary'] == 'disabled'
    assert body['checks']['model'] == {'status': 'passed', 'reason_code': 'MODEL_COMPATIBLE'}
    assert body['model_tasks'] == dict.fromkeys(('wdl', 'ou', 'goals'), body['checks']['model'])
    for name in ('snapshot', 'fixture_link', 'contract', 'fixture_association',
                 'configuration_association', 'input_availability', 'time_order',
                 'retrieval_time', 'core_features'):
        assert body['checks'][name]['status'] == 'passed', name


def test_original_cutoff_rejects_later_completion_and_coverage_receipts(completed_archives, target_fixture):
    cutoff = read_json(completed_archives['scores'] / 'cutoff.json')
    old_clock = instant(cutoff['input_cutoff_utc'])
    body = preparation(completed_archives, target_fixture, lambda: old_clock)
    assert body['snapshot_checks_passed'] is False
    assert body['status'] == 'blocked'
    assert body['predictions_available'] is False
    assert body['checks']['model'] == {'status': 'unknown', 'reason_code': 'MODEL_EVIDENCE_UNVERIFIED'}
    assert body['model_tasks'] == {}


@pytest.mark.parametrize('field', ('completed_at_utc', 'score_version_sha256', 'completion_version_sha256'))
def test_rejects_binding_values_that_disagree_with_original_versions(completed_archives, target_fixture, field):
    path = completed_archives['bindings'] / 'bindings.json'
    bindings = read_json(path)
    first = bindings['matches'][0]
    first[field] = ((instant(first[field]) - timedelta(seconds=1)).isoformat()
                    if field == 'completed_at_utc' else '0' * 64)
    rewrite_artifact(completed_archives, 'bindings', bindings)
    with pytest.raises(SourceArchiveError):
        completed_source(completed_archives)(target_fixture)


def test_rejects_a_resealed_coverage_inventory_missing_a_completed_match(completed_archives, target_fixture):
    coverage = read_json(completed_archives['bindings'] / 'coverage.json')
    assert len(coverage['expected_match_ids']) == 100
    coverage['expected_match_ids'].pop()
    rewrite_artifact(completed_archives, 'coverage', coverage)
    with pytest.raises(SourceArchiveError):
        completed_source(completed_archives)(target_fixture)


@pytest.mark.parametrize('kind', ('binding', 'coverage'))
def test_rejects_an_impossible_artifact_ingestion_order(completed_archives, target_fixture, kind):
    receipt_path = completed_archives['bindings'] / f'{kind}-receipt.json'
    receipt = read_json(receipt_path)
    receipt['ingestion_started_at_utc'] = (
        instant(receipt['ingested_at_utc']) + timedelta(seconds=1)).isoformat()
    write_json(receipt_path, receipt)
    with pytest.raises(SourceArchiveError):
        completed_source(completed_archives)(target_fixture)


@pytest.mark.parametrize('field', ('gap_from', 'gap_to'))
def test_rejects_a_resealed_coverage_gap_span_that_differs_from_its_capture(completed_archives, target_fixture, field):
    coverage = read_json(completed_archives['bindings'] / 'coverage.json')
    coverage[field] = (instant(coverage[field]) + timedelta(days=1)).isoformat()
    rewrite_artifact(completed_archives, 'coverage', coverage)
    with pytest.raises(SourceArchiveError):
        completed_source(completed_archives)(target_fixture)
