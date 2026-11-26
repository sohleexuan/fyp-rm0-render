"""Retention, retry and fixture selection across cache/worker lifetimes."""
from datetime import timedelta
from contextlib import nullcontext
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from fyp_replay_api.development_preview import PreviewService
from fyp_replay_api.prepared_fixture_store import PreparedFixtureStore
from fyp_replay_api.prediction_preparation import PreparationService, router, strict_admin_router
from fyp_replay_api.strict_history import StrictFixtureSelection, StrictFixtureSource, StrictHistoryReader
from test_strict_forecast_input import CachedSchedule, CHECK_AT


def test_approval_is_atomic_and_reused_by_fresh_store(tmp_path, monkeypatch):
    from fyp_replay_api import fixture_archive_preparation as archive

    fixture = CachedSchedule(CHECK_AT).fixture
    selection = StrictFixtureSelection(lambda item: None, CHECK_AT)
    builds = []

    def prepare(source, selected, directory, *, database, on_provider_request):
        assert selected == fixture
        on_provider_request()
        builds.append(1)
        directory.mkdir()
        (directory / 'evidence').write_bytes(b'fixture evidence')
        return selection

    def restore(source, selected, directory):
        assert (directory / 'evidence').read_bytes() == b'fixture evidence'
        return selection

    monkeypatch.setattr(archive, 'prepare_archive_fixture', prepare)
    monkeypatch.setattr(archive, 'restore_archive_fixture', restore)
    lock_is_available = True
    db = SimpleNamespace(execute=lambda sql, params: SimpleNamespace(fetchone=lambda: (lock_is_available,)))
    database = SimpleNamespace(connect=lambda: nullcontext(db))
    store = PreparedFixtureStore(tmp_path, 'a' * 64, None, database)
    assert store.read(fixture) is None
    failed = SimpleNamespace(status='blocked')
    lock_is_available = False
    with pytest.raises(ValueError, match='STRICT_PREPARATION_BUSY'):
        store.prepare(fixture, lambda attempt: failed)
    assert not builds
    lock_is_available = True
    assert store.prepare(fixture, lambda attempt: failed) is failed
    assert store.read(fixture) is None
    digest = 'f' * 64
    passed = SimpleNamespace(status='passed', checked_at_utc=CHECK_AT,
        strict_snapshot=SimpleNamespace(feature_snapshot_sha256=digest, history_match_count=23))
    assert store.prepare(fixture, lambda attempt: passed) is passed
    cold = PreparedFixtureStore(tmp_path, 'a' * 64, None, database)
    assert cold.read(fixture).expected_snapshot_sha256 == digest
    existing = cold.prepare(fixture, lambda attempt: attempt)
    assert existing.cutoff_utc == CHECK_AT and existing.expected_snapshot_sha256 == digest
    assert len(builds) == 2
    assert store.provider_requests == 2 and cold.provider_requests == 0
    assert cold.read(fixture.model_copy(update={'provider_updated_at_utc': CHECK_AT - timedelta(minutes=3)})) is None
    receipt_file, = tmp_path.rglob('approval.json')
    receipt = json.loads(receipt_file.read_bytes())
    receipt['feature_snapshot_sha256'] = None
    receipt_file.write_text(json.dumps(receipt))
    with pytest.raises(ValueError, match='RECEIPT_MISMATCH'):
        cold.read(fixture)


def test_strict_per_fixture_limit_does_not_exhaust_other_fixtures():
    schedule = CachedSchedule(CHECK_AT)
    preview = PreviewService(schedule, None, per_fixture_limit=True, max_runs=2)
    try:
        preview.runs = 2
        preview.fixture_runs[123] = 2
        assert preview.run_limit_reached(123)
        assert not preview.run_limit_reached(456)
    finally:
        preview.close()


def test_postgres_retains_only_approved_inputs_across_empty_cache_restart(pg_database, tmp_path, monkeypatch):
    from fyp_replay_api import fixture_archive_preparation as archive

    fixture = CachedSchedule(CHECK_AT).fixture
    selection = StrictFixtureSelection(lambda item: None, CHECK_AT)

    def build(source, target, directory, **kwargs):
        directory.mkdir()
        (directory / 'receipt.json').write_bytes(b'{"version":1}')
        return selection

    def restore(source, target, directory):
        assert (directory / 'receipt.json').read_bytes() == b'{"version":1}'
        return selection

    monkeypatch.setattr(archive, 'prepare_archive_fixture', build)
    monkeypatch.setattr(archive, 'restore_archive_fixture', restore)
    active_collection = {'archive_sha256': 'b' * 64}
    service = SimpleNamespace(status=lambda: active_collection.copy())
    store = PreparedFixtureStore(tmp_path / 'first', 'a' * 64, None, pg_database,
                                 postgres=True, archive_service=service)
    approved = SimpleNamespace(status='passed', checked_at_utc=CHECK_AT, strict_snapshot=SimpleNamespace(
        feature_snapshot_sha256='f' * 64, history_match_count=100))
    store.prepare(fixture, lambda _: SimpleNamespace(status='blocked'))
    assert store.read(fixture) is None
    store.prepare(fixture, lambda _: approved)
    assert not store._directory(fixture).exists()
    cold = PreparedFixtureStore(tmp_path / 'cold', 'a' * 64, None, pg_database,
                                postgres=True, archive_service=service)
    assert cold.read(fixture).expected_snapshot_sha256 == 'f' * 64
    assert cold.prepare(fixture, lambda existing: existing).cutoff_utc == CHECK_AT
    with pg_database.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM fr3_preview.strict_prepared_fixtures').fetchone() == (1,)
        assert db.execute('SELECT COUNT(*) FROM fr3_preview.strict_preparation_files').fetchone() == (2,)
    active_collection['archive_sha256'] = 'c' * 64
    assert cold.read(fixture) is None
    cold.prepare(fixture, lambda _: approved)
    assert cold.read(fixture).expected_snapshot_sha256 == 'f' * 64
    with pg_database.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM fr3_preview.strict_prepared_fixtures').fetchone() == (2,)
        assert db.execute('SELECT COUNT(*) FROM fr3_preview.strict_preparation_files').fetchone() == (3,)
    (cold._directory(fixture) / 'inputs/receipt.json').write_bytes(b'{}')
    with pytest.raises(ValueError, match='RECEIPT_MISMATCH'):
        cold.read(fixture)


def test_preparation_writes_only_on_explicit_admin_post():
    from fyp_replay_api.admin_auth import COOKIE_NAME, Identity, SessionStore
    from fyp_replay_api.source_archive import SourceArchiveError

    schedule = CachedSchedule(CHECK_AT)
    fixture = schedule.fixture
    store = SimpleNamespace(read=lambda target: None)
    calls = []
    def prepare(target, validate):
        calls.append(target.provider_match_id)
        return service.inspect(target.provider_match_id)
    store.prepare = prepare
    source = StrictFixtureSource({1: StrictFixtureSelection(lambda target: None, CHECK_AT)})
    reader = StrictHistoryReader(schedule.clock, source, prepared_store=store)
    service = PreparationService(schedule, reader, strict_schedule=True)
    app = FastAPI()
    app.include_router(router)
    app.include_router(strict_admin_router)
    origin = 'https://testserver'
    sessions = SessionStore()
    app.state.auth = SimpleNamespace(settings=SimpleNamespace(frontend_origin=origin), sessions=sessions)
    app.state.preparation_service = service
    path = f'/api/v1/upcoming-fixtures/{fixture.provider_match_id}/preparation'
    headers = {'Origin': origin, 'X-FYP-Admin': '1'}
    with TestClient(app, base_url=origin) as client:
        assert client.get(path).json()['can_prepare_strict_inputs'] is False
        assert client.post(path, json={}, headers=headers).status_code == 401
        client.cookies.set(COOKIE_NAME, sessions.create(Identity('admin', 'admin')))
        assert client.get(path).json()['can_prepare_strict_inputs'] is True
        assert client.post(path, json={}).status_code == 403
        assert client.post(path, json={'cutoff': '2030-01-01'}, headers=headers).status_code == 400
        assert not calls
        assert client.post(path, json={}, headers=headers).status_code == 200
        assert calls == [fixture.provider_match_id]
        def busy(target, validate):
            raise SourceArchiveError('STRICT_PREPARATION_BUSY')
        store.prepare = busy
        response = client.post(path, json={}, headers=headers)
        assert response.status_code == 409 and response.json() == {'error': 'STRICT_PREPARATION_BUSY'}
