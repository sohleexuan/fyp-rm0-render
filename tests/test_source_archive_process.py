"""Normal preview save, actual HTTP process restart, and immutable cutoff bindings."""
from copy import deepcopy
from datetime import timedelta
import json
from uuid import uuid4

import pytest

from archive_flow_support import ARCHIVE_REPLAY_UTC, make_preview, set_replay_clock
from fyp_replay_api.development_history_db import PreviewStore
from fyp_replay_api.provider_input import digest
from fyp_replay_api.source_archive import SourceArchiveError, validate_binding


def save_preview(database, directory, clock):
    preview, archive, client, fixture = make_preview(database, directory, clock)
    started = preview.generate(fixture.provider_match_id)
    assert started['state'] == 'running', started
    preview._pool.submit(lambda: None).result(timeout=30)
    job = preview.jobs[fixture.provider_match_id]
    assert job['state'] == 'complete', job.get('reason')
    receipt = job['save_receipt']
    assert receipt['committed']
    saved = PreviewStore(database).detail(receipt['record_id'])
    assert saved['document']['source_archive']['selected_versions']
    return preview, archive, client, fixture, saved


def test_later_score_version_target_injection_and_legacy_records(pg_database, tmp_path):
    observed = ARCHIVE_REPLAY_UTC
    set_replay_clock(pg_database, observed)
    preview, archive, client, fixture, saved = save_preview(pg_database, tmp_path, lambda: observed)
    try:
        binding = saved['document']['source_archive']
        match = next(m for m in client.client.payload['matches'] if m['status'] == 'FINISHED')
        match['score']['fullTime']['home'] += 1
        observed += timedelta(seconds=1)
        set_replay_clock(pg_database, observed)
        client.fetch_season_matches(2026)
        forged = deepcopy(binding)
        forged['captures'] = deepcopy(client.last_captures)
        forged['content_sha256'] = digest({k: v for k, v in forged.items() if k != 'content_sha256'})
        with pytest.raises(SourceArchiveError, match='SOURCE_CAPTURE_AFTER_CUTOFF'):
            validate_binding(forged, archive=archive)
        target = deepcopy(binding)
        target['selected_versions'].append(dict(provider_match_id=fixture.provider_match_id))
        target['content_sha256'] = digest({k: v for k, v in target.items() if k != 'content_sha256'})
        with pytest.raises(SourceArchiveError, match='SOURCE_BINDING_VERSIONS_MISMATCH'):
            validate_binding(target, archive=archive)
        assert PreviewStore(pg_database).detail(saved['record_id']) == saved
        legacy = deepcopy(saved['document'])
        legacy.pop('source_archive')
        execution = str(uuid4())
        legacy['execution_id'] = execution
        legacy['preview']['execution_id'] = execution
        receipt = PreviewStore(pg_database).save(legacy, lambda: None)
        assert PreviewStore(pg_database).detail(receipt['record_id'])['document'] == legacy
    finally:
        preview.close()


def test_incomplete_capture_pair_keeps_previous_cache_and_blocks_generation(pg_database, tmp_path):
    set_replay_clock(pg_database, ARCHIVE_REPLAY_UTC)
    preview, archive, client, fixture = make_preview(pg_database, tmp_path, lambda: ARCHIVE_REPLAY_UTC)
    try:
        cache = tmp_path / 'cache/season-2502.json'
        original = cache.read_bytes()

        def unavailable_csv(year):
            raise RuntimeError('synthetic_csv_failure')

        client.csv_capture = unavailable_csv
        refreshed = preview.schedule.results.refresh(fixture)
        assert refreshed.summary.state != 'available'
        assert client.last_captures is None
        assert cache.read_bytes() == original
        assert preview.generate(fixture.provider_match_id)['state'] == 'blocked'
        with pg_database.connect() as connection:
            assert connection.execute('SELECT count(*) FROM fr3_preview.source_captures').fetchone()[0] == 3
            assert connection.execute('SELECT count(*) FROM fr3_preview.records').fetchone()[0] == 0
    finally:
        preview.close()
