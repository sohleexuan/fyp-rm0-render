"""Isolation, ordering and integrity of the durable accepted schedule store."""
from copy import deepcopy
import json
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb
import pytest

from archive_flow_support import RetainedProvider, csv_from_payload, now, response_capture
from cloud_schedule import PostgresScheduleSnapshots, ScheduleSnapshotError
from fyp_replay_api.current_season import CurrentSeasonResults
from fyp_replay_api.provider_input import digest
from fyp_replay_api.source_archive import ArchivedSeasonClient, PostgresSourceArchive
from fyp_replay_api.upcoming import load_aliases


ROOT = Path(__file__).resolve().parents[1]
SEASON_ID = 2502
TABLE = 'fr3_preview.accepted_schedule_snapshots'


@pytest.fixture
def schedule_world(pg_database, tmp_path):
    packaged = json.loads((ROOT / 'development/.runtime/fr3-current-season/season-2502.json').read_bytes())
    provider = RetainedProvider(packaged['payload'])
    archive = PostgresSourceArchive(pg_database)
    aliases = load_aliases()
    client = ArchivedSeasonClient(provider, archive, csv_capture=lambda year: response_capture(
        'football-data.co.uk', csv_from_payload(provider.payload, aliases), year))
    results = CurrentSeasonResults(client, tmp_path / 'cache', now, aliases=aliases)
    results.restore(packaged)
    return results, provider, PostgresScheduleSnapshots(pg_database), aliases


def test_latest_requires_acceptance_and_preserves_original_entry(schedule_world, pg_database):
    results, provider, store, aliases = schedule_world
    results.refresh()
    first = results._memory[SEASON_ID]
    with pg_database.connect() as connection:
        assert connection.execute('SELECT count(*) FROM fr3_preview.source_captures').fetchone()[0] == 2
    assert store.latest(SEASON_ID, now=now(), aliases=aliases) is None
    assert store.save(SEASON_ID, first) == first

    fixture = next(match for match in provider.payload['matches'] if match['id'] == 560643)
    provider.payload = deepcopy(provider.payload)
    updated = next(match for match in provider.payload['matches'] if match['id'] == fixture['id'])
    updated['utcDate'] = '2026-11-20T12:30:00Z'
    results.refresh()
    second = results._memory[SEASON_ID]
    assert second['payload'] != first['payload']
    assert second['first_finished'] == first['first_finished']
    assert store.save(SEASON_ID, second) == second
    assert store.save(SEASON_ID, first) == first
    assert store.latest(SEASON_ID, now=now(), aliases=aliases) == second
    with pg_database.connect() as connection:
        assert connection.execute(f'SELECT count(*) FROM {TABLE}').fetchone()[0] == 2
        assert connection.execute(f'''SELECT has_table_privilege(current_user, '{TABLE}', 'UPDATE'),
            has_table_privilege(current_user, '{TABLE}', 'DELETE'),
            has_column_privilege(current_user, '{TABLE}', 'accepted_at', 'INSERT'),
            has_column_privilege(current_user, '{TABLE}', 'acceptance_order', 'INSERT')''').fetchone() == (False,) * 4

    # Inject a corrupt stored row using only the isolated cluster owner. This
    # simulates corruption past the runtime app's immutable-table privileges.
    with psycopg.connect(host='127.0.0.1', port=pg_database.port, dbname=pg_database.name,
                         user='postgres', connect_timeout=5) as owner:
        assert owner.execute("SELECT current_setting('cluster_name')").fetchone()[0] == pg_database.cluster_name
        owner.execute(f'ALTER TABLE {TABLE} DISABLE TRIGGER schedule_snapshot_immutable')
        corrupt = deepcopy(second)
        corrupt['source_captures'][0]['commit_confirmed_at_utc'] = '2026-01-01T00:00:00Z'
        owner.execute(f'UPDATE {TABLE} SET entry=%s,content_sha256=%s WHERE content_sha256=%s',
                      (Jsonb(corrupt), digest(corrupt), digest(second)))
        owner.execute(f'ALTER TABLE {TABLE} ENABLE TRIGGER schedule_snapshot_immutable')
    assert store.latest(SEASON_ID, now=now(), aliases=aliases) == first


def test_read_failure_is_distinct_from_an_empty_accepted_history():
    class UnavailableDatabase:
        def connect(self):
            raise OSError('Unavailable isolated database')

    store = PostgresScheduleSnapshots(UnavailableDatabase())
    with pytest.raises(ScheduleSnapshotError, match='SCHEDULE_SNAPSHOT_READ_FAILED'):
        store.latest(SEASON_ID, now=now(), aliases=load_aliases())
