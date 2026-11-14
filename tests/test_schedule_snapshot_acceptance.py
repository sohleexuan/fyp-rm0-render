"""Accepted schedule publication ordering and immutable restart evidence."""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import json
from types import SimpleNamespace

import pytest

from fyp_replay_api.current_season import CurrentSeasonResults, validate_cache_entry
from fyp_replay_api.upcoming import ProviderFailure


def season_payload():
    competition = dict(id=2021, code='PL')
    season = dict(id=2502, startDate='2026-08-21', endDate='2027-05-30')
    return dict(competition=competition, resultSet=dict(count=2), filters=dict(season='2026'), matches=[
        dict(id=101, competition=competition, season=season, status='FINISHED',
             utcDate='2026-11-01T12:30:00Z', lastUpdated='2026-11-01T15:00:00Z',
             homeTeam=dict(id=1, name='Alpha', statistics=dict(shots=8, shots_on_goal=3)),
             awayTeam=dict(id=2, name='Beta', statistics=dict(shots=5, shots_on_goal=2)),
             score=dict(duration='REGULAR', fullTime=dict(home=2, away=1))),
        dict(id=102, competition=competition, season=season, status='TIMED',
             utcDate='2026-11-21T12:30:00Z', lastUpdated='2026-11-01T15:00:00Z',
             homeTeam=dict(id=2, name='Beta'), awayTeam=dict(id=1, name='Alpha'))])


class SnapshotStore:
    def __init__(self):
        self.saved = []
        self.failure = False

    def save(self, season_id, entry):
        if self.failure:
            raise ValueError('SYNTHETIC_DATABASE_WRITE_FAILURE')
        self.saved.append((season_id, deepcopy(entry)))


@pytest.fixture
def world(tmp_path):
    clock = SimpleNamespace(now=datetime(2026, 11, 15, tzinfo=timezone.utc))
    client = SimpleNamespace(payload=season_payload(), calls=0)

    def fetch(year):
        client.calls += 1
        assert year == 2026
        return deepcopy(client.payload)

    client.fetch_season_matches = fetch
    fixture = SimpleNamespace(season_id=2502, season_start_date=date(2026, 8, 21),
        season_end_date=date(2027, 5, 30), season_label='2026/27')
    aliases = {'alpha': {'alpha'}, 'beta': {'beta'}}
    store = SnapshotStore()
    results = CurrentSeasonResults(client, tmp_path / 'cache', lambda: clock.now,
        aliases=aliases, snapshot_store=store)
    return SimpleNamespace(clock=clock, client=client, fixture=fixture, aliases=aliases,
        store=store, results=results, directory=tmp_path / 'cache')


def test_durable_acceptance_precedes_local_cache_and_memory_publication(world, monkeypatch):
    w = world
    commit = w.results._commit
    events = []
    save = w.store.save

    def durable_save(sid, entry):
        assert sid not in w.results._memory and not w.results._path(sid).exists()
        events.append('durable')
        save(sid, entry)

    def local_commit(sid, entry):
        assert events == ['durable'] and sid not in w.results._memory
        events.append('local')
        commit(sid, entry)

    monkeypatch.setattr(w.store, 'save', durable_save)
    monkeypatch.setattr(w.results, '_commit', local_commit)
    view = w.results.refresh(w.fixture)
    assert events == ['durable', 'local']
    assert view.summary.state == 'available'
    assert view.acquisition['state'] == 'successful'
    accepted = w.store.saved[0][1]
    assert accepted == w.results._memory[2502] == json.loads(w.results._path(2502).read_bytes())
    assert view.acquisition['counts']['persisted_inventory_records'] == 2


@pytest.mark.parametrize(('change', 'reason'), [
    ('inventory', 'INVENTORY_REGRESSION'),
    ('score', 'SOURCE_CONFLICT'),
    ('measurement', 'SOURCE_CONFLICT'),
    ('duplicate', 'DUPLICATE_MATCH_ID'),
])
def test_rejected_refresh_never_reaches_durable_store(world, change, reason):
    w = world
    assert w.results.refresh(w.fixture).summary.state == 'available'
    previous = deepcopy(w.results._memory[2502])
    if change == 'inventory':
        w.client.payload['matches'].pop()
    elif change == 'score':
        w.client.payload['matches'][0]['score']['fullTime']['home'] = 3
    elif change == 'measurement':
        del w.client.payload['matches'][0]['homeTeam']['statistics']
    else:
        w.client.payload['matches'].append(deepcopy(w.client.payload['matches'][0]))
    w.client.payload['resultSet']['count'] = len(w.client.payload['matches'])
    w.clock.now += timedelta(minutes=1)
    view = w.results.refresh(w.fixture)
    assert view.summary.state == 'stale' and view.summary.issue == reason
    assert view.acquisition['state'] == 'failed'
    assert len(w.store.saved) == 1
    assert w.results._memory[2502] == previous
    assert json.loads(w.results._path(2502).read_bytes()) == previous


def test_durable_write_failure_retains_previous_and_does_not_publish_file(world, monkeypatch):
    w = world
    w.results.refresh(w.fixture)
    previous = deepcopy(w.results._memory[2502])
    w.store.failure = True
    w.client.payload['matches'][1]['utcDate'] = '2026-11-22T12:30:00Z'
    w.clock.now += timedelta(minutes=1)
    monkeypatch.setattr(w.results, '_commit', lambda *args: pytest.fail('Local cache published before durable acceptance'))
    view = w.results.refresh(w.fixture)
    assert view.summary.state == 'stale' and view.summary.issue == 'CACHE_WRITE_FAILED'
    assert view.acquisition['state'] == 'failed'
    assert view.acquisition['counts']['persisted_inventory_records'] == 0
    assert w.results._memory[2502] == previous
    assert json.loads(w.results._path(2502).read_bytes()) == previous
    assert w.results._warning_attempts[2502]['outcome'] == 'rejected'


@pytest.mark.parametrize('log_available', [True, False])
def test_accepted_durable_snapshot_remains_published_when_local_file_fails(world, monkeypatch, log_available):
    w = world
    w.results.refresh(w.fixture)
    previous = deepcopy(w.results._memory[2502])
    w.client.payload['matches'][1]['utcDate'] = '2026-11-22T12:30:00Z'
    w.clock.now += timedelta(minutes=1)

    def fail_local(*args):
        raise OSError('SYNTHETIC_LOCAL_WRITE_FAILURE')

    monkeypatch.setattr(w.results, '_commit', fail_local)
    monkeypatch.setattr(w.results, '_log', lambda record: log_available)
    view = w.results.refresh(w.fixture)
    accepted = w.store.saved[-1][1]
    assert len(w.store.saved) == 2 and accepted != previous
    assert w.results._memory[2502] == accepted
    assert json.loads(w.results._path(2502).read_bytes()) == previous
    assert accepted['first_finished'] == previous['first_finished']
    assert view.summary.state == 'stale' and view.summary.issue == 'CACHE_WRITE_FAILED'
    assert view.acquisition['state'] == 'partial'
    assert view.acquisition['reason_code'] == 'CACHE_WRITE_FAILED'
    assert view.acquisition['counts']['persisted_inventory_records'] == 2
    assert w.results._warning_attempts[2502]['outcome'] == 'cached'
    assert w.results.read_cached(w.fixture).summary.response_sha256 == accepted['record']['response_sha256']


def test_without_durable_store_local_file_failure_retains_legacy_rejection(world, monkeypatch):
    w = world
    w.results.snapshot_store = None
    w.results.refresh(w.fixture)
    previous = deepcopy(w.results._memory[2502])
    w.clock.now += timedelta(minutes=1)

    def fail_local(*args):
        raise OSError('SYNTHETIC_LOCAL_WRITE_FAILURE')

    monkeypatch.setattr(w.results, '_commit', fail_local)
    view = w.results.refresh(w.fixture)
    assert view.acquisition['state'] == 'failed'
    assert view.summary.issue == 'CACHE_WRITE_FAILED'
    assert w.results._memory[2502] == previous and not w.store.saved


@pytest.mark.parametrize('change', ['hash', 'future', 'started', 'ledger', 'season', 'fixture'])
def test_shared_validator_rejects_invalid_original_evidence(world, change):
    w = world
    w.results.refresh(w.fixture)
    entry = deepcopy(w.store.saved[0][1])
    fixture = None
    if change == 'hash':
        entry['payload']['matches'][1]['utcDate'] = '2026-11-22T12:30:00Z'
    elif change == 'future':
        entry['record']['fetched_at_utc'] = (w.clock.now + timedelta(seconds=1)).isoformat()
    elif change == 'started':
        entry['record']['fetched_started_at_utc'] = (w.clock.now + timedelta(seconds=1)).isoformat()
    elif change == 'ledger':
        entry['first_finished'].clear()
    elif change == 'season':
        entry['record']['season_id'] = 2503
    else:
        fixture = SimpleNamespace(season_id=2503, season_start_date=date(2026, 8, 21),
            season_end_date=date(2027, 5, 30))
    with pytest.raises((ValueError, ProviderFailure)):
        validate_cache_entry(entry, w.clock.now, w.aliases, fixture)


@pytest.mark.parametrize('local_write_available', [True, False])
def test_restore_preserves_old_evidence_and_ttl_without_fetch_or_durable_write(world, monkeypatch, local_write_available):
    w = world
    w.results.refresh(w.fixture)
    entry = deepcopy(w.store.saved[0][1])
    original = deepcopy(entry)
    calls = w.client.calls
    w.clock.now += timedelta(hours=1)
    restored = CurrentSeasonResults(w.client, w.directory / 'restart', lambda: w.clock.now,
        aliases=w.aliases, snapshot_store=w.store)
    if not local_write_available:
        def fail_local(*args):
            raise OSError('SYNTHETIC_LOCAL_WRITE_FAILURE')
        monkeypatch.setattr(restored, '_commit', fail_local)
    view = restored.restore(entry)
    assert view.summary.state == 'stale'
    assert view.summary.issue == ('CACHE_EXPIRED' if local_write_available else 'CACHE_WRITE_FAILED')
    assert entry == original == restored._memory[2502]
    assert view.summary.fetched_at_utc == datetime.fromisoformat(original['record']['fetched_at_utc'])
    assert restored._next[2502] == view.summary.fetched_at_utc + restored.ttl
    assert w.client.calls == calls and len(w.store.saved) == 1
    entry['first_finished'].clear()
    assert restored.read_cached(w.fixture).rows[0]['first_finished_observed_at_utc'] == original['first_finished']['101']
