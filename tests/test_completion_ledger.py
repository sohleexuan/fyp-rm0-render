"""Exercise the local end-time ledger using two synthetic fixtures and real SQLite commits."""
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json
import sqlite3
from threading import Event
from uuid import uuid4

import pytest

from fyp_replay_api import completion_ledger as ledger
from fyp_replay_api.source_archive import SourceArchiveError


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def capture(body, *, fixture_id=None, status=200):
    raw = json.dumps(body, ensure_ascii=False).encode()
    started = ledger.utc_now()
    receipt = dict(capture_id=str(uuid4()), endpoint=ledger.DETAIL if fixture_id else ledger.BULK,
                   parameters={'fixtureId': fixture_id} if fixture_id else ledger.SCOPE.copy(),
                   http_status=status, request_started_at_utc=started.isoformat(),
                   received_at_utc=ledger.utc_now().isoformat(), raw_sha256=sha(raw))
    return receipt, raw


class SyntheticRoster:
    def __init__(self, root, monkeypatch):
        self.path = root / 'ledger.sqlite3'
        self.bindings = root / 'synthetic-bindings'
        self.completions = root / 'synthetic-completions'
        first_kickoff = min(datetime.fromisoformat(ledger.SCOPE['from']) + timedelta(hours=12),
                            datetime.now(timezone.utc) - timedelta(days=4))
        self.rows, self.links = [], {}
        for n in (1, 2):
            kickoff = first_kickoff + timedelta(days=n-1)
            fixture_id = f'synthetic-fixture-{n}'
            row = dict(fixtureId=fixture_id, participant1Id=n, participant2Id=n+10,
                       sportId=10, seasonId=140756, tournamentId=17, statusId=2,
                       startTime=kickoff.isoformat(), trueEndTime=(kickoff + timedelta(hours=2)).isoformat())
            self.rows.append(row)
            self.links[fixture_id] = dict(match_id=f'synthetic-match-{n}', provider_match_id=310+n,
                                          score_version_sha256=sha(f'synthetic-score-{n}'.encode()),
                                          completed_at_utc=row['trueEndTime'])
        rows = {r['fixtureId']: r for r in self.rows}
        binding_digest = sha(b'synthetic-binding')

        def verify_roster(binding_directory, completion_directory):
            assert binding_directory == self.bindings and completion_directory == self.completions
            return binding_digest, self.links, rows, first_kickoff + timedelta(days=2)

        monkeypatch.setattr(ledger, 'bound_roster', verify_roster)

    def append(self, *captures):
        receipt = ledger.append_batch(self.path, self.bindings, self.completions, list(captures))
        return datetime.fromisoformat(receipt['accepted_at_utc'])

    def read(self, cutoff):
        return ledger.read_completion_ledger(self.path, self.bindings, self.completions, cutoff)


@pytest.fixture
def roster(tmp_path, monkeypatch):
    # Adjacent Windows wall-clock reads can coincide. Give each synthetic event its own tick.
    now = datetime.now(timezone.utc)

    def next_tick():
        nonlocal now
        now += timedelta(microseconds=1)
        return now

    monkeypatch.setattr(ledger, 'utc_now', next_tick)
    return SyntheticRoster(tmp_path, monkeypatch)


def test_receipt_time_not_provider_time_controls_cutoff_and_replay_is_read_only(roster):
    first, second = roster.rows
    corrected = (datetime.fromisoformat(first['trueEndTime']) + timedelta(minutes=2)).isoformat()
    values = [first, dict(first, trueEndTime=corrected), dict(first, trueEndTime=None), first]
    changes = ['unchanged', 'corrected', 'withdrawn', 'restored']
    old_cutoff = ledger.utc_now()
    accepted, captures = [], []
    for row in values:
        packet = capture([row, second])
        captures.append(packet[0])
        accepted.append(roster.append(packet))
    assert accepted == sorted(set(accepted)) and old_cutoff < accepted[0]
    before = roster.path.read_bytes()
    old = roster.read(old_cutoff)
    assert not old['complete'] and not old['versions'] and old['reason'] == ledger.MISSING
    for i, (row, change, at, packet) in enumerate(zip(values, changes, accepted, captures)):
        snapshot = roster.read(at)
        assert snapshot['complete'] and snapshot['reason'] is None
        assert len(snapshot['batches']) == i+1
        assert snapshot['batches'][-1]['coverage_count'] == 2
        version = snapshot['versions']['synthetic-match-1']
        assert (version['trueEndTime'], version['change']) == (row['trueEndTime'], change)
        assert version['capture_id'] == packet['capture_id'] and version['raw_sha256'] == packet['raw_sha256']
        assert version['received_at_utc'] == packet['received_at_utc']
        assert datetime.fromisoformat(version['accepted_at_utc']) == at >= datetime.fromisoformat(packet['received_at_utc'])
        assert version['oddspapi_fixture_id'] == first['fixtureId'] and version['football_data_match_id'] == 311
        assert version['score_version_sha256'] == roster.links[first['fixtureId']]['score_version_sha256']
        assert version['version_sha256'] == ledger._digest(row)
        assert snapshot['versions']['synthetic-match-2']['change'] == 'unchanged'
    assert roster.path.read_bytes() == before


def test_out_of_scope_match_cannot_replace_missing_bound_id(roster):
    first, second = roster.rows
    other = dict(second, fixtureId='synthetic-unbound-fixture')
    bulk = capture([first, other])
    with pytest.raises(SourceArchiveError, match='ID_LOOKUP_REQUIRED'):
        roster.append(bulk)
    lookup = capture(second, fixture_id=second['fixtureId'])
    at = roster.append(bulk, lookup)
    snapshot = roster.read(at)
    assert snapshot['complete'] and set(snapshot['versions']) == {'synthetic-match-1', 'synthetic-match-2'}
    assert snapshot['versions']['synthetic-match-2']['capture_id'] == lookup[0]['capture_id']


def test_confirmed_lookup_without_record_leaves_coverage_unknown(roster):
    first, second = roster.rows
    original = roster.append(capture(roster.rows))
    missing = capture({'error': {'code': 'FIXTURE_NOT_FOUND'}}, fixture_id=second['fixtureId'], status=404)
    partial = roster.append(capture([first]), missing)
    snapshot = roster.read(partial)
    assert not snapshot['complete'] and snapshot['reason'] == 'COMPLETION_BATCH_FIXTURE_UNRESOLVED'
    batch = snapshot['batches'][-1]
    assert batch['missing_fixture_ids'] == [second['fixtureId']] and batch['coverage_count'] == 1
    restored = roster.append(capture(roster.rows))
    assert roster.read(restored)['complete'] and roster.read(original)['complete']
    assert roster.read(partial) == snapshot


def test_single_fixture_response_uses_reported_status_and_actual_kickoff(roster):
    first, second = roster.rows
    bulk = capture([first])
    detail = dict(second, statusId=3, statusName='Ended')
    at = roster.append(bulk, capture(detail, fixture_id=second['fixtureId']))
    assert roster.read(at)['versions']['synthetic-match-2']['trueEndTime'] == second['trueEndTime']
    invalid = dict(detail, trueStartTime=second['trueEndTime'])
    with pytest.raises(SourceArchiveError, match='END_TIME_INVALID'):
        roster.append(capture([first]), capture(invalid, fixture_id=second['fixtureId']))


def test_new_non_final_status_withdraws_time_even_if_supplier_keeps_previous_value(roster):
    first, second = roster.rows
    at = roster.append(capture([dict(first, statusId=1), second]))
    snapshot = roster.read(at)
    assert snapshot['complete']
    assert snapshot['versions']['synthetic-match-1']['change'] == 'withdrawn'
    assert snapshot['versions']['synthetic-match-1']['trueEndTime'] is None


def test_retry_preserves_first_acceptance_and_delayed_older_batch_is_rejected(roster):
    older = capture(roster.rows)
    newer = capture(roster.rows)
    at = roster.append(newer)
    original = roster.read(at)
    assert roster.append(newer) == at
    with pytest.raises(SourceArchiveError, match='OUT_OF_ORDER_BATCH'):
        roster.append(older)
    assert roster.read(ledger.utc_now()) == original


@pytest.mark.parametrize('field,value', [
    ('participant2Id', 99), ('seasonId', 9999), ('trueEndTime', '1970-01-01T00:00:00Z'),
])
def test_mismatched_identity_or_impossible_timestamp_cannot_replace_an_accepted_value(roster, field, value):
    first, second = roster.rows
    at = roster.append(capture(roster.rows))
    expected = roster.read(at)
    with pytest.raises(SourceArchiveError):
        roster.append(capture([dict(first, **{field: value}), second]))
    assert roster.read(ledger.utc_now()) == expected


@pytest.mark.parametrize('table,sql', [
    ('raw_capture', "UPDATE responses SET raw=?"),
    ('batch_digest', "UPDATE batches SET sha256=?"),
    ('acceptance_proof', "UPDATE acceptances SET proof=?"),
])
def test_damaged_acceptance_fails_closed_without_rewriting_old_conclusion(roster, table, sql):
    before = ledger.utc_now()
    at = roster.append(capture(roster.rows))
    with closing(sqlite3.connect(roster.path)) as db:
        db.execute(sql, (b'[]' if table == 'raw_capture' else '0'*64,))
        db.commit()
    assert roster.read(before)['reason'] == ledger.MISSING
    with pytest.raises(SourceArchiveError):
        roster.read(at)


def test_missing_ledger_is_not_created_on_read(roster):
    result = roster.read(ledger.utc_now())
    assert result['reason'] == ledger.MISSING and not result['complete']
    assert not roster.path.exists()


def test_real_utc_acceptance_is_visible_at_its_receipt_time_only(tmp_path, monkeypatch):
    roster = SyntheticRoster(tmp_path, monkeypatch)
    packet = capture(roster.rows)
    at = roster.append(packet)
    wall_time = datetime.now(timezone.utc)
    assert datetime.fromisoformat(packet[0]['received_at_utc']) <= at <= wall_time
    assert roster.read(at - timedelta(microseconds=1))['reason'] == ledger.MISSING
    assert roster.read(at)['complete'] and roster.read(wall_time)['complete']


def test_precommit_cutoff_cannot_read_the_superseded_version(roster, monkeypatch):
    original = roster.append(capture(roster.rows))
    first, second = roster.rows
    packet = capture([dict(first, trueEndTime=None), second])
    stamped, release = Event(), Event()
    sqlite_connect = sqlite3.connect

    def hold_before_acceptance(sql):
        # SQLite has the writer lock and the accepted_at parameter at this point.
        if sql.startswith('INSERT INTO acceptances'):
            stamped.set()
            release.wait(10)

    def connect(*args, **kwargs):
        reader = kwargs.get('uri') is True
        if reader:
            kwargs['timeout'] = 0  # Observe the real lock synchronously without polling.
        db = sqlite_connect(*args, **kwargs)
        if not reader:
            db.set_trace_callback(hold_before_acceptance)
        return db

    monkeypatch.setattr(ledger.sqlite3, 'connect', connect)
    with ThreadPoolExecutor(max_workers=1) as executor:
        acceptance = executor.submit(roster.append, packet)
        try:
            assert stamped.wait(10)
            cutoff_during_commit = ledger.utc_now()
            with pytest.raises(sqlite3.OperationalError, match='locked'):
                roster.read(cutoff_during_commit)
        finally:
            release.set()
        assert acceptance.result(timeout=10) <= cutoff_during_commit
    assert roster.read(cutoff_during_commit)['versions']['synthetic-match-1']['change'] == 'withdrawn'
    assert roster.read(original)['versions']['synthetic-match-1']['change'] == 'unchanged'
