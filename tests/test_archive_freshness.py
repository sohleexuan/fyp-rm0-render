"""Use isolated, explicitly modified copies of accepted captures to test the offline GET."""
import base64
import csv
from dataclasses import replace
from datetime import timedelta
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from replay_completed_score_archive import CachedSchedule, utc
from fyp_replay_api.completed_score_archive import CompletedArchiveSource
from fyp_replay_api import archive_freshness, completion_ledger, freshness_policy
from fyp_replay_api.source_archive import API_SOURCE, _canonical, _digest, _document
from fyp_replay_api.upcoming import ProviderFailure, UpcomingFixture
from fyp_replay_api.upcoming_main import create_app


@pytest.fixture
def archived():
    names = ('FYP_TEST_SCORE_ARCHIVE', 'FYP_TEST_COMPLETION_ARCHIVE', 'FYP_TEST_COMPLETED_ARCHIVE',
             'FYP_TEST_ACCEPTED_SCHEDULES')
    if not all(os.environ.get(name) for name in names):
        pytest.skip('The archived scores, completions, bindings and accepted schedule export are required')
    scores, completion, bindings, export = (Path(os.environ[name]) for name in names)
    fixture = UpcomingFixture.model_validate_json(json.dumps(json.loads((scores / 'acceptance.json').read_bytes())['fixture']))
    cutoff = utc(json.loads((bindings / 'replay-receipt.json').read_bytes())['new_snapshot']['information_cutoff_utc'])
    return scores, completion, bindings, export, fixture, cutoff


def correct_score(ledger, acceptance_time, *, update_csv=True, invalid_column=None):
    row = ledger['snapshots'][-1]
    row['accepted_at_utc'] = acceptance_time.isoformat()
    entry = row['entry']
    match = next(m for m in entry['payload']['matches'] if m['id'] == 560542)
    match['score']['fullTime']['home'] += 1
    for receipt in entry['source_captures']:
        if receipt['source'] == API_SOURCE:
            raw = _canonical(entry['payload'])
            receipt['response_sha256'] = entry['record']['response_sha256'] = _digest(entry['payload'])
        elif update_csv:
            rows = list(csv.DictReader(io.StringIO(base64.b64decode(receipt['raw_base64']).decode('utf-8-sig'))))
            score = next(r for r in rows if r['HomeTeam'] == 'Arsenal' and r['AwayTeam'] == 'Coventry')
            score['FTHG'] = str(int(score['FTHG']) + 1)
            if invalid_column is not None:
                score[invalid_column] = 'invalid'
            stream = io.StringIO(newline='')
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
            raw = stream.getvalue().encode('utf-8')
        else:
            continue
        receipt.update(raw_base64=base64.b64encode(raw).decode(), raw_sha256=hashlib.sha256(raw).hexdigest())
        saved = ledger['captures'][receipt['capture_id']]
        saved['document'] = _document(receipt)
        saved['content_sha256'] = _digest(saved['document'])
    row['content_sha256'] = _digest(entry)


@pytest.mark.parametrize('case,score_status', [
    ('before', 'blocked'), ('after', 'passed'), ('disagreement', 'unknown'), ('omitted-acceptance', None),
    ('invalid-shots', 'blocked'), ('invalid-score', 'unknown'), ('invalid-identity', 'unknown')])
def test_get_uses_only_verified_semantic_revisions_by_cutoff(archived, tmp_path, case, score_status):
    score, completion, binding, export, fixture, cutoff = archived
    ledger = json.loads(export.read_bytes())
    receipt = json.loads(export.with_name('export-receipt.json').read_bytes())
    if case == 'omitted-acceptance':
        removed = ledger['snapshots'].pop()
        for capture in removed['entry']['source_captures']:
            del ledger['captures'][capture['capture_id']]
    else:
        shift = 1 if case == 'after' else -1
        corrupt_column = {'invalid-shots': 'HST', 'invalid-score': 'FTHG', 'invalid-identity': 'Date'}.get(case)
        correct_score(ledger, cutoff + timedelta(microseconds=shift), update_csv=case != 'disagreement',
                      invalid_column=corrupt_column)
    data = _canonical(ledger)
    if case != 'omitted-acceptance':
        receipt.update(export_sha256=hashlib.sha256(data).hexdigest(),
                       accepted_rows=[{k:v for k,v in r.items() if k != 'entry'} for r in ledger['snapshots']])
    path = tmp_path / export.name
    path.write_bytes(data)
    path.with_name('export-receipt.json').write_bytes(_canonical(receipt))
    source = CompletedArchiveSource(score, completion, binding, accepted_schedules=path)
    with TestClient(create_app(CachedSchedule(fixture, lambda: cutoff), strict_history_source=source)) as client:
        response = client.get('/api/v1/upcoming-fixtures/560643/preparation')
    assert response.status_code == 200
    body = response.json()
    assert body['snapshot_checks_passed'] and body['checks']['model']['status'] == 'passed'
    assert body['checks']['source_authentication']['status'] == 'unknown'
    if case == 'omitted-acceptance':
        assert body['checks']['freshness'] == {'status':'unknown','reason_code':'FRESHNESS_SCHEDULE_EXPORT_INCOMPLETE'}
        return
    assert body['freshness_items']['scores']['revision_status'] == score_status
    for name in ('history_inventory', 'target_fixture'):
        assert body['freshness_items'][name]['revision_status'] == 'passed'
    shots = body['freshness_items']['shots']
    if case in ('invalid-shots', 'invalid-identity'):
        assert shots['revision_reason_code'] == 'FRESHNESS_SHOT_VALUES_INCOMPLETE'
    else:
        assert shots['revision_status'] == 'passed'
    if score_status == 'unknown':
        assert body['freshness_items']['scores']['revision_reason_code'] == 'FRESHNESS_SCORE_VALUES_INCOMPLETE'
    assert body['checks']['freshness']['status'] == ('blocked' if score_status == 'blocked' else 'unknown')


def test_get_replays_completion_acceptances_and_rule_from_their_actual_boundaries(archived, tmp_path, monkeypatch):
    """Synthetic batches on copied real rows, in an isolated ledger with an explicit test clock."""
    scores, completion, bindings, export, fixture, cutoff = archived
    policy_dir, ledger = tmp_path / 'synthetic-policy', tmp_path / 'synthetic-batches.sqlite'
    source = CompletedArchiveSource(scores, completion, bindings, accepted_schedules=export,
                                    completion_ledger=ledger, freshness_policy=policy_dir)
    _, links, original, _ = completion_ledger.bound_roster(bindings, completion)
    effective = cutoff + timedelta(seconds=1)
    monkeypatch.setattr(freshness_policy, 'utc_now', lambda: effective)
    freshness_policy.activate_policy(policy_dir, fixture,
                                     {v['provider_match_id']: v['match_id'] for v in links.values()})
    fid = next(iter(links))
    original_end = original[fid]['trueEndTime']
    def collect(offset, end):
        at = cutoff + timedelta(seconds=offset)
        rows = [dict(row, trueEndTime=end) if key == fid else row for key, row in original.items()]
        raw = _canonical(rows)
        observed = (at - timedelta(microseconds=1)).isoformat()
        capture = dict(capture_id=str(uuid4()), endpoint=completion_ledger.BULK,
                       parameters=completion_ledger.SCOPE, http_status=200, request_started_at_utc=observed,
                       received_at_utc=observed, raw_sha256=hashlib.sha256(raw).hexdigest())
        with monkeypatch.context() as local_clock:
            local_clock.setattr(completion_ledger, 'utc_now', lambda: at)
            completion_ledger.append_batch(ledger, bindings, completion, [(capture, raw)])

    collect(2, original_end)
    collect(3, (utc(original_end) + timedelta(seconds=15)).isoformat())
    collect(4, None)
    collect(5, original_end)
    monkeypatch.setattr(completion_ledger, 'utc_now', lambda: cutoff + timedelta(days=1))
    def inspect(offset):
        at = cutoff + timedelta(seconds=offset)
        with TestClient(create_app(CachedSchedule(fixture, lambda: at), strict_history_source=source)) as client:
            response = client.get('/api/v1/upcoming-fixtures/560643/preparation')
        assert response.status_code == 200
        body = response.json()
        assert body['snapshot_checks_passed'] and body['checks']['source_authentication']['status'] == 'unknown'
        assert body['inference_boundary'] == 'disabled'
        return body

    for offset, overall, reason in (
        (0, 'unknown', 'FRESHNESS_ACCEPTED_REVISIONS_UNVERIFIED'),
        (1, 'unknown', 'FRESHNESS_COMPLETION_BATCH_MISSING'),
        (2, 'passed', 'FRESHNESS_REVISIONS_CURRENT'),
        (3, 'blocked', 'FRESHNESS_ACCEPTED_REVISION_OUTDATED'),
        (4, 'blocked', 'FRESHNESS_ACCEPTED_REVISION_WITHDRAWN'),
        (5, 'passed', 'FRESHNESS_REVISIONS_CURRENT'),
    ):
        body = inspect(offset)
        assert body['checks']['freshness']['status'] == overall
        for name, item in body['freshness_items'].items():
            assert item['policy_status'] == ('unknown' if offset == 0 else 'passed')
            assert item['revision_reason_code'] == (reason if name == 'completion_times' else 'FRESHNESS_REVISIONS_CURRENT')
    def invalid_schedule(*args, **kwargs):
        raise ProviderFailure('INVALID_SEASON')

    with monkeypatch.context() as invalid:
        invalid.setattr('fyp_replay_api.archive_freshness.validate_cache_entry', invalid_schedule)
        body = inspect(5)
        assert body['freshness_items']['completion_times']['status'] == 'passed'
        for name in ('target_fixture', 'history_inventory', 'scores', 'shots'):
            assert body['freshness_items'][name]['revision_reason_code'] == 'FRESHNESS_SCHEDULE_EXPORT_INCOMPLETE'
            assert body['freshness_items'][name]['policy_status'] == 'passed'
    with sqlite3.connect(ledger) as db:
        db.execute("UPDATE responses SET raw = X'00'")
    body = inspect(5)
    item = body['freshness_items']['completion_times']
    assert item['revision_reason_code'] == 'FRESHNESS_COMPLETION_LEDGER_INVALID'
    assert item['policy_status'] == 'passed'
    assert body['freshness_items']['scores']['status'] == 'passed'


@pytest.mark.parametrize('new_value,expected', [(False, 'unknown'), (True, 'blocked')])
def test_partial_selected_shots_require_a_complete_matching_row(archived, monkeypatch, new_value, expected):
    """An isolated partial input remains unknown until a confirmed replacement blocks it."""
    score, completion, binding, export, fixture, cutoff = archived
    mid = 560542
    class PartialShots(CompletedArchiveSource):
        def __call__(self, fixture):
            history = super().__call__(fixture)
            entity = next(s.match_id for s in self.scores(fixture).matches if s.provider_match_id == mid)
            matches = tuple(replace(m, shots=(replace(m.shots[0], home_shots_on_target=None),))
                            if m.match_id == entity else m for m in history.history.matches)
            return replace(history, history=replace(history.history, matches=matches))

    original_projection = archive_freshness.projections
    def projected(*args):
        projected_rows = original_projection(*args)
        if not new_value:
            del projected_rows['shots'][mid]
        return projected_rows
    monkeypatch.setattr(archive_freshness, 'projections', projected)
    source = PartialShots(score, completion, binding, accepted_schedules=export)
    with TestClient(create_app(CachedSchedule(fixture, lambda: cutoff), strict_history_source=source)) as client:
        response = client.get('/api/v1/upcoming-fixtures/560643/preparation')
    assert response.status_code == 200
    body = response.json()
    assert body['snapshot_checks_passed']
    assert body['freshness_items']['shots']['revision_status'] == expected
    assert body['freshness_items']['scores']['revision_status'] == 'passed'
