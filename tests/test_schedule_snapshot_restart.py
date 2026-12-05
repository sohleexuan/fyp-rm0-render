"""Accepted schedules survive complete app process and volatile-cache loss."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
REFRESHED_KICKOFF = '2026-11-20T12:30:00Z'


def service_process(database, directory, mode, *, strict=False):
    directory.mkdir()
    output = directory / 'observed.json'
    config = directory / 'config.json'
    config.write_text(json.dumps(dict(mode=mode, strict=strict, match_id=560642 if strict else 560643,
        state_directory=str(directory / 'state'), output=str(output),
        database=dict(port=database.port, name=database.name, cluster_name=database.cluster_name))), encoding='utf-8')
    environment = {key: value for key, value in os.environ.items()
        if not key.startswith(('FYP_', 'PG')) and key not in (
            'PYTHONPATH', 'DATABASE_URL', 'FOOTBALL_DATA_API_KEY', 'ODDSPAPI_API_KEY')}
    result = subprocess.run([sys.executable, '-I', '-B', str(ROOT / 'tests/schedule_restart_process.py'), str(config)],
        cwd=ROOT, env=environment, capture_output=True, text=True, timeout=60,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    (directory / 'process.log').write_text(result.stdout + result.stderr, encoding='utf-8')
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(output.read_text(encoding='utf-8'))


@pytest.mark.parametrize('strict', [False, True], ids=['standard', 'strict'])
def test_full_hosted_refresh_and_fresh_process_restore_only_the_last_accepted_schedule(pg_database, tmp_path, strict):
    first = service_process(pg_database, tmp_path / 'process-a', 'refresh', strict=strict)
    second = service_process(pg_database, tmp_path / 'process-b', 'restore', strict=strict)
    assert first['pid'] != second['pid']
    assert first['initial_state_directory_empty'] and second['initial_state_directory_empty']
    accepted = first['accepted']['entry']
    restored = second['initial']['entry']
    assert restored == accepted
    assert first['initial']['entry']['first_finished'] == accepted['first_finished']
    assert first['after_failure']['entry'] == accepted
    assert second['initial']['upcoming']['retrieved_at_utc'] == first['accepted']['upcoming']['retrieved_at_utc']
    assert first['accepted']['kickoff'] == second['initial']['kickoff'] == REFRESHED_KICKOFF
    assert first['initial']['kickoff'] != second['initial']['kickoff']
    assert second['initial']['provider_calls'] == second['expired']['provider_calls'] == 0
    assert second['initial']['csv_calls'] == second['expired']['csv_calls'] == 0
    assert first['source_capture_count'] == second['source_capture_count'] == 4
    assert first['accepted_snapshot_count'] == second['accepted_snapshot_count'] == 1
    accepted_digest = accepted['record']['response_sha256']
    captured_digests = [row[0] for row in first['source_capture_digests']]
    assert captured_digests[0] == accepted_digest
    assert captured_digests[-1] != accepted_digest
    assert second['expired']['upcoming']['state'] == 'stale'
    assert second['expired']['entry'] == accepted


def test_hosted_guest_routes_fail_gracefully_during_database_outage(pg_database, tmp_path):
    state = service_process(pg_database, tmp_path / 'outage', 'outage', strict=True)['outage']
    assert state['health'] == {'status': 'ok'}
    assert state['upcoming']['state'] in ('stale', 'unavailable')
    assert state['upcoming']['issue'] == 'SCHEDULE_SNAPSHOT_READ_FAILED'
    assert state['preparation']['checks']['schedule']['status'] != 'passed'
    assert state['preparation']['snapshot_checks_passed'] is False
    assert state['preparation']['can_prepare_strict_inputs'] is False
    assert state['public_status'] == 503
    assert state['public_body'] == {'error': 'PUBLIC_RECORD_UNAVAILABLE'}
    assert state['provider_calls'] == state['csv_calls'] == 0


def test_packed_schedule_export_preserves_accepted_inputs(pg_database, tmp_path, monkeypatch):
    from datetime import date
    from types import SimpleNamespace
    from fyp_replay_api.archive_freshness import accepted_entries
    from fyp_replay_api.fixture_archive_preparation import _export_local_schedule
    from fyp_replay_api import schedule_export_codec
    from fyp_replay_api.schedule_export_codec import unpack_document
    from fyp_replay_api.source_archive import _canonical, _digest
    from fyp_replay_api.upcoming import load_aliases

    service_process(pg_database, tmp_path / 'seed', 'refresh')
    fixture = SimpleNamespace(season_id=2502, season_start_date=date(2026, 8, 21),
                              season_end_date=date(2027, 5, 30), season_label='2026/27')
    cutoff = _export_local_schedule(pg_database, fixture, tmp_path)
    packed = tmp_path / 'accepted-schedules.json'
    ledger = json.loads(packed.read_bytes())
    for row in ledger['snapshots']:
        row['entry'] = unpack_document(row['entry'])
    for cap in ledger['captures'].values():
        cap['document'] = unpack_document(cap['document'])
    legacy = tmp_path / 'legacy' / packed.name
    legacy.parent.mkdir()
    legacy.write_bytes(_canonical(ledger))
    receipt = json.loads(packed.with_name('export-receipt.json').read_bytes())
    receipt.update(schema_version='accepted-schedule-export-receipt-v1', export_sha256=_digest(ledger))
    legacy.with_name('export-receipt.json').write_bytes(_canonical(receipt))
    for compact in (False, True):
        rows, covered = accepted_entries(packed, fixture, cutoff, load_aliases(), compact=compact)
        assert rows and covered
        assert (rows, covered) == accepted_entries(legacy, fixture, cutoff, load_aliases(), compact=compact)
        with monkeypatch.context() as patch:
            patch.setattr(schedule_export_codec, 'LEGACY_STREAM_THRESHOLD', 0)
            assert (rows, covered) == accepted_entries(legacy, fixture, cutoff, load_aliases(), compact=compact)
