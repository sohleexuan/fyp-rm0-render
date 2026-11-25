"""Normal preview/save and process restart with offline source bytes and a synthetic runner."""
import base64
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from archive_flow_support import ARCHIVE_REPLAY_UTC, set_replay_clock
from fyp_replay_api.admin_auth import Identity, require_admin
from fyp_replay_api.current_season import CurrentSeasonResults
from fyp_replay_api.development_history import HistoryService, router as history_router
from fyp_replay_api.development_history_db import PreviewStore
from fyp_replay_api.development_preview import ObservedSchedule, PreviewService, router as preview_router
from fyp_replay_api.local_history import LocalHistoryReader, LocalHistorySettings
from fyp_replay_api.provider_input import digest
from fyp_replay_api.source_archive import ArchivedSeasonClient, PostgresSourceArchive, validate_binding
from fyp_replay_api.upcoming import UpcomingFixture, check_match_conditions, load_aliases, project, team


ROOT = Path(__file__).resolve().parents[1]
MATCH_ID = 560643


def now():
    return ARCHIVE_REPLAY_UTC


def captured(raw, source, year):
    received = now()
    endpoint = ('https://api.football-data.org/v4/competitions/PL/matches?season=' + str(year)
                if source == 'football-data.org' else
                f'https://football-data.co.uk/mmz4281/{year % 100:02d}{(year + 1) % 100:02d}/E0.csv')
    return dict(capture_id=str(uuid4()), schema_version='source-capture-v1', source=source,
        endpoint=endpoint, requested_season_year=year, request_started_at_utc=received.isoformat(),
        response_received_at_utc=received.isoformat(), http_status=200,
        response_headers={'content-type': 'application/json' if source == 'football-data.org' else 'text/csv'},
        raw_base64=base64.b64encode(raw).decode(), raw_sha256=hashlib.sha256(raw).hexdigest(),
        response_sha256=digest(json.loads(raw)) if source == 'football-data.org' else None)


class OfflineProvider:
    """An explicit transport double replays retained bytes, without an HTTP request."""
    request_count = 0
    halted = False

    def __init__(self, raw):
        self.raw = raw

    def fetch_season_capture(self, year):
        self.request_count += 1
        return captured(self.raw, 'football-data.org', year)


class SyntheticRunner:
    def __init__(self):
        self.calls = 0

    def __call__(self, evidence):
        self.calls += 1
        models = {'wdl': 'lr_wdl_C_raw', 'ou': 'lr_ou_C_sigmoid', 'goals': 'poisson_goals_CS_raw'}
        return dict(evidence_kind='synthetic_test', completed_at_utc=now().isoformat(), tasks={
            task: dict(status='computed', model_id=model, processing='sigmoid' if task == 'ou' else 'raw',
                       output={'synthetic_test_probability': 0.5}, reason=None)
            for task, model in models.items()})


def csv_bytes(payload, aliases):
    names = {}
    for alias, identities in aliases.items():
        if len(identities) == 1:
            names.setdefault(next(iter(identities)), alias)
    names['coventry_city'] = 'Coventry'
    output = io.StringIO(newline='')
    writer = csv.writer(output, lineterminator='\r\n')
    writer.writerow(['Div', 'Date', 'HomeTeam', 'AwayTeam', 'FTHG', 'FTAG'])
    for match in payload['matches']:
        if match['status'] == 'FINISHED':
            pair = [team(match[side], aliases).canonical_team_id for side in ('homeTeam', 'awayTeam')]
            day = datetime.fromisoformat(match['utcDate'].replace('Z', '+00:00')).strftime('%d/%m/%Y')
            score = match['score']['fullTime']
            writer.writerow(['E0', day, names[pair[0]], names[pair[1]], score['home'], score['away']])
    return output.getvalue().encode()


def read_in_new_process(database, record_id):
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
    token = secrets.token_hex(16)
    process = subprocess.Popen([sys.executable, '-I', '-B', str(ROOT / 'tests/readback_server.py'),
        '--port', str(port), '--database-port', str(database.port), '--database-name', database.name,
        '--cluster-name', database.cluster_name, '--token', token],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    request = urllib.request.Request(f'http://127.0.0.1:{port}/api/v1/development-previews/{record_id}',
                                     headers={'X-Local-Test-Token': token})
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            assert process.poll() is None, 'Readback server exited before returning its saved record'
            try:
                with urllib.request.urlopen(request, timeout=2) as response:
                    return process.pid, json.loads(response.read())
            except urllib.error.HTTPError:
                raise
            except (urllib.error.URLError, TimeoutError):
                time.sleep(0.05)
        raise AssertionError('Readback server did not become ready')
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def test_normal_preview_save_retains_sources_across_real_service_restarts(pg_database, tmp_path):
    set_replay_clock(pg_database, now())
    payload = json.loads((ROOT / 'development/.runtime/fr3-current-season/season-2502.json').read_bytes())['payload']
    raw = json.dumps(payload, indent=2, ensure_ascii=False).encode() + b'\n'
    aliases = load_aliases()
    csv_raw = csv_bytes(payload, aliases)
    archive = PostgresSourceArchive(pg_database, now)
    provider = OfflineProvider(raw)
    archived = ArchivedSeasonClient(provider, archive, now, csv_capture=lambda year: captured(csv_raw, 'football-data.co.uk', year))
    item = next(item for item in project(payload, aliases)[0] if item.provider_match_id == MATCH_ID)
    anchor = UpcomingFixture(**item.model_dump(), condition_checks=check_match_conditions(item, now()))
    results = CurrentSeasonResults(archived, tmp_path / 'cache', now, aliases=aliases, refresh_on_read=False)
    assert results.refresh(anchor).summary.state == 'available'
    base = ROOT / 'development/apps/replay-api/config/provider-history-base.csv'
    configuration = ROOT / 'fyp/data/processed/increment1-v1/configuration.json'
    reader = LocalHistoryReader(now, LocalHistorySettings(base, configuration), current_results=results, source_archive=archive)
    evidence = reader.read(anchor)
    assert evidence.local_data.provider_observed.status == 'passed'
    assert evidence.source_archive and len(evidence.source_archive['selected_versions']) == 89
    runner = SyntheticRunner()
    preview = PreviewService(ObservedSchedule(results, anchor, now), reader, enabled=True, runner=runner)
    store = PreviewStore(pg_database)
    history = HistoryService(True, store, preview)
    preview.history_service = history
    app = FastAPI()
    app.state.development_preview = preview
    app.state.development_history = history
    app.dependency_overrides[require_admin] = lambda: Identity('synthetic-source-test', 'admin')
    app.include_router(preview_router)
    app.include_router(history_router)
    try:
        with TestClient(app) as client:
            launched = client.post(f'/api/v1/upcoming-fixtures/{MATCH_ID}/development-preview', json={})
            assert launched.status_code == 202 and launched.json()['state'] == 'running', launched.text
            execution = launched.json()['execution_id']
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                response = client.get(f'/api/v1/upcoming-fixtures/{MATCH_ID}/development-preview').json()
                if response['state'] not in ('running', 'saving'):
                    break
                time.sleep(0.02)
            assert response['state'] == 'complete', response
            record = store.execution(execution)
            detail = client.get('/api/v1/development-previews/' + record['record_id'])
            assert detail.status_code == 200 and detail.json() == record
        binding = record['document']['source_archive']
        assert validate_binding(binding, archive=archive)
        assert binding['input_cutoff_utc'] == record['document']['preview']['input_cutoff_utc']
        assert binding['snapshot_sha256'] == record['document']['input']['feature_snapshot_sha256']
        assert len({row['provider_match_id'] for row in binding['selected_versions']}) == 89
        assert all(row['provider_match_id'] != MATCH_ID and row['actual_full_time_utc'] == 'unknown'
                   for row in binding['selected_versions'])
        assert {base64.b64decode(capture['raw_base64']) for capture in binding['captures']} == {raw, csv_raw}
        cutoff = datetime.fromisoformat(binding['input_cutoff_utc'])
        assert all(datetime.fromisoformat(capture['response_received_at_utc']) <=
                   datetime.fromisoformat(capture['database_ingested_at_utc']) <=
                   datetime.fromisoformat(capture['commit_confirmed_at_utc']) <= cutoff
                   for capture in binding['captures'])
        original_hash = record['content_sha256']
    finally:
        preview.close()
    # Remove this test's volatile cache, then use two distinct API server processes.
    import shutil
    cache = (tmp_path / 'cache').resolve()
    assert cache.is_relative_to(tmp_path.resolve()) and cache.name == 'cache'
    shutil.rmtree(cache)
    first_pid, first = read_in_new_process(pg_database, record['record_id'])
    second_pid, second = read_in_new_process(pg_database, record['record_id'])
    assert first_pid != second_pid
    assert first == second == record and first['content_sha256'] == original_hash
    assert first['document']['source_archive']['content_sha256'] == binding['content_sha256']
    assert runner.calls == provider.request_count == 1
    proof_directory = ROOT.parents[2].parent / 'fyp/reports/deployment-source-archive-20261114'
    proof_directory.mkdir(parents=True, exist_ok=True)
    proof = dict(status='passed', checked_at_utc=datetime.now(timezone.utc).isoformat(),
        simulated_service_clock_utc=now().isoformat(),
        evidence_kind='retained_source_replay_and_synthetic_numerical_runner',
        record_id=record['record_id'], execution_id=execution,
        content_sha256=original_hash, source_archive_sha256=binding['content_sha256'],
        feature_snapshot_sha256=binding['snapshot_sha256'], selected_versions=89,
        input_cutoff_utc=binding['input_cutoff_utc'], server_process_ids=[first_pid, second_pid],
        original_cache_removed=True, both_readbacks_equal_original=True,
        source_capture_ids=[capture['capture_id'] for capture in binding['captures']],
        numerical_runner_calls=runner.calls, offline_provider_calls=provider.request_count,
        external_network_calls=0, actual_full_time_utc='unknown')
    (proof_directory / 'service-restart-proof.json').write_text(
        json.dumps(proof, indent=2, sort_keys=True), encoding='utf-8')
