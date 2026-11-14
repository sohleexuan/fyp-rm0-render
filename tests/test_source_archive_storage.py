"""Real local PostgreSQL persistence and the exact HTTP transport boundary."""
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import json
from uuid import uuid4

import pytest

from fyp_replay_api.source_archive import PostgresSourceArchive, SourceArchiveError, validate_capture
from fyp_replay_api.upcoming import FootballDataClient, ProviderFailure


def capture(raw=b'{ "probe": true }\n', capture_id=None):
    now = datetime.now(timezone.utc)
    canonical = json.dumps(json.loads(raw), sort_keys=True, separators=(',', ':')).encode()
    return dict(capture_id=capture_id or str(uuid4()), schema_version='source-capture-v1',
        source='football-data.org', endpoint='https://api.football-data.org/v4/competitions/PL/matches?season=2026',
        requested_season_year=2026, request_started_at_utc=(now-timedelta(seconds=1)).isoformat(),
        response_received_at_utc=now.isoformat(), response_headers={'content-type':'application/json'},
        http_status=200, raw_base64=base64.b64encode(raw).decode(),
        raw_sha256=hashlib.sha256(raw).hexdigest(), response_sha256=hashlib.sha256(canonical).hexdigest())


def test_source_commit_restart_and_late_capture(pg_database):
    store = PostgresSourceArchive(pg_database)
    original = capture()
    receipt = store.save(original)
    cutoff = datetime.now(timezone.utc)
    assert store.validate_receipt(receipt, cutoff)
    assert datetime.fromisoformat(receipt['database_ingested_at_utc']) <= cutoff
    restored = PostgresSourceArchive(pg_database).read(receipt['capture_id'])
    assert validate_capture(restored) == b'{ "probe": true }\n'
    assert restored['database_ingested_at_utc'] == receipt['database_ingested_at_utc']
    later = store.save(capture(b'{ "probe": false }\n'))
    with pytest.raises(SourceArchiveError, match='SOURCE_CAPTURE_AFTER_CUTOFF'):
        store.validate_receipt(later, cutoff)
    assert store.validate_receipt(receipt, cutoff)
    with pg_database.connect() as connection:
        assert connection.execute('SELECT count(*) FROM fr3_preview.source_captures').fetchone()[0] == 2


def test_capture_conflicts_and_app_cannot_backdate_ingestion(pg_database):
    store = PostgresSourceArchive(pg_database)
    original = capture()
    receipt = store.save(original)
    duplicate = store.save(original)
    assert duplicate['database_ingested_at_utc'] == receipt['database_ingested_at_utc']
    conflict = capture(b'{"different":1}', original['capture_id'])
    with pytest.raises(SourceArchiveError, match='SOURCE_CAPTURE_CONTENT_CONFLICT'):
        store.save(conflict)
    with pg_database.connect() as connection:
        permissions = connection.execute("""SELECT
            has_column_privilege(current_user,'fr3_preview.source_captures','ingested_at','INSERT'),
            has_table_privilege(current_user,'fr3_preview.source_captures','UPDATE'),
            has_table_privilege(current_user,'fr3_preview.source_captures','DELETE')""").fetchone()
        assert permissions == (False, False, False)
    assert validate_capture(store.read(original['capture_id'])) == b'{ "probe": true }\n'


def test_capture_transport_preserves_bytes_and_legacy_return(monkeypatch):
    raw = b'{ "matches": [], "competition": {"id": 2021} }\n'

    class Response:
        status = 200
        headers = {'Content-Type': 'application/json'}

        def __enter__(self):
            return self

        def __exit__(self, *arguments):
            return False

        def read(self, limit):
            return raw

    class Opener:
        def open(self, request, timeout):
            assert request.full_url == 'https://api.football-data.org/v4/competitions/PL/matches?season=2026'
            return Response()

    monkeypatch.setattr('fyp_replay_api.upcoming.build_opener', lambda *args: Opener())
    client = FootballDataClient('synthetic-test-token', max_requests=2)
    saved = client.fetch_season_capture(2026)
    saved['capture_id'] = str(uuid4())
    assert validate_capture(saved) == raw
    assert saved['raw_sha256'] != saved['response_sha256']
    assert client.fetch_season_matches(2026) == json.loads(raw)
    with pytest.raises(ProviderFailure, match='PROVIDER_UNAVAILABLE'):
        client.fetch_season_capture(2026)
