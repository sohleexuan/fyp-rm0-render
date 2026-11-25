"""Exercise current schedule admission for the retained 560642 strict forecast."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import secrets
import subprocess
import time

from fastapi.testclient import TestClient
import pytest

from archive_flow_support import RetainedProvider, response_capture
import cloud_app
from fyp_replay_api import source_archive, upcoming
from fyp_replay_api.admin_auth import hash_password
from fyp_replay_api.development_history_db import PreviewStore
from fyp_replay_api.strict_release_config import load_strict_source
from fyp_replay_api.transport_proof import read_capture
from schedule_restart_process import Clock, HEADERS, ORIGIN


MATCH_ID = 560642
KICKOFF = datetime(2026, 11, 21, 15, tzinfo=timezone.utc)
MATCH_URL = f'/api/v1/upcoming-fixtures/{MATCH_ID}'
REFRESH_URL = f'/api/v1/admin/upcoming-fixtures/{MATCH_ID}/refresh'
PREVIEW_URL = f'{MATCH_URL}/development-preview'
SNAPSHOT_SHA = '2b1db52a7b4cbbefd4d7e6cbed752141d42ac767a072f35ecde69b173f63e72b'
CONFIGURATION = os.environ.get('FYP_TEST_STRICT_SCHEDULE_CONFIG')
pytestmark = pytest.mark.skipif(CONFIGURATION is None,
    reason='Set FYP_TEST_STRICT_SCHEDULE_CONFIG to the accepted 560642 release configuration')


@pytest.fixture
def collected_schedule(monkeypatch, pg_database, tmp_path):
    binding = load_strict_source(CONFIGURATION).selections[MATCH_ID]
    clock = Clock(pg_database, KICKOFF - timedelta(minutes=6, seconds=1))
    assert binding.cutoff_utc <= clock.now() < KICKOFF
    _, schedule_raw = read_capture(binding.source.cycle, 'season_fixtures')
    _, csv_raw = read_capture(binding.source.cycle, 'season_results_csv')
    provider = RetainedProvider(json.loads(schedule_raw), clock=clock.now)
    fetch_retained = provider.fetch_season_capture
    csv_calls = []
    archived_client = source_archive.ArchivedSeasonClient

    def fetch_csv(year):
        csv_calls.append(year)
        return response_capture('football-data.co.uk', csv_raw, year, clock=clock.now)

    class LocalArchivedClient(archived_client):
        def __init__(self, client, archive, clock, **options):
            super().__init__(client, archive, clock, csv_capture=fetch_csv, **options)

    def fetch_season(year=None):
        if provider.request_count:
            return fetch_retained(year)
        provider.request_count += 1
        return response_capture('football-data.org', schedule_raw, year, clock=clock.now)

    monkeypatch.setattr(provider, 'fetch_season_capture', fetch_season)
    monkeypatch.setattr(source_archive, 'ArchivedSeasonClient', LocalArchivedClient)
    monkeypatch.setattr(upcoming, 'FootballDataClient', lambda *args, **kwargs: provider)
    monkeypatch.setattr(upcoming, 'utc_now', clock.now)
    monkeypatch.setattr(cloud_app, 'configured_store', lambda: PreviewStore(pg_database))
    monkeypatch.delenv('FYP_CLOUD_LOCAL_HISTORY_CONFIG', raising=False)
    monkeypatch.delenv('FYP_STRICT_FORECAST_OFFLINE_SCHEDULE', raising=False)
    password = secrets.token_urlsafe(24)
    web = tmp_path / 'static'
    web.mkdir()
    (web / 'index.html').write_text('<!doctype html><title>Schedule admission test</title>', encoding='utf-8')
    for name, value in {
        'FYP_STRICT_FORECAST_CONFIG': str(Path(CONFIGURATION).resolve()),
        'FYP_CLOUD_STATE_DIR': str(tmp_path / 'state'),
        'FYP_CLOUD_WEB_DIST': str(web),
        'FYP_ADMIN_ORIGIN': ORIGIN,
        'FYP_ADMIN_USERNAME': 'schedule-regression-admin',
        'FYP_ADMIN_PASSWORD_HASH': hash_password(password),
        'FYP_ADMIN_LOOPBACK_HTTP': '0',
    }.items():
        monkeypatch.setenv(name, value)
    app = cloud_app.create_app()
    app.state.development_preview.monotonic = clock.monotonic
    with TestClient(app, base_url=ORIGIN) as client:
        login = client.post('/api/v1/auth/login', headers=HEADERS,
            json={'username': 'schedule-regression-admin', 'password': password})
        assert login.status_code == 200, login.text
        yield client, app.state.development_preview, provider, csv_calls, clock


def get(client, url):
    response = client.get(url)
    assert response.status_code == 200, response.text
    return response.json()


def refresh(client):
    response = client.post(REFRESH_URL, headers=HEADERS, json={})
    assert response.status_code == 200 and response.json()['state'] == 'refreshed', response.text


def assert_initial_preparation(client):
    preparation = get(client, f'{MATCH_URL}/preparation')
    assert preparation['status'] == 'passed', preparation
    assert preparation['snapshot_checks_passed'] is True
    assert preparation['strict_snapshot']['feature_snapshot_sha256'] == SNAPSHOT_SHA
    assert preparation['strict_snapshot']['home_form_ppg_5'] == 1.8
    assert preparation['strict_snapshot']['away_form_ppg_5'] == 1.0
    assert all(check['status'] == 'passed' for check in preparation['checks'].values())
    return preparation


@pytest.mark.parametrize(('status', 'date', 'reason'), [
    ('TIMED', '2026-11-21T17:00:00Z', 'STRICT_FIXTURE_REVISION_MISMATCH'),
    ('POSTPONED', '2026-11-21T15:00:00Z', 'STATUS_NOT_PRE_MATCH_ALLOWED'),
    ('CANCELLED', '2026-11-21T15:00:00Z', 'STATUS_NOT_PRE_MATCH_ALLOWED'),
])
def test_accepted_schedule_change_blocks_before_worker(collected_schedule, status, date, reason):
    client, preview, provider, csv_calls, clock = collected_schedule
    refresh(client)
    assert_initial_preparation(client)
    assert provider.request_count == len(csv_calls) == 1
    selected = next(match for match in provider.payload['matches'] if match['id'] == MATCH_ID)
    selected.update(status=status, utcDate=date)
    clock.advance(timedelta(seconds=61))
    refresh(client)
    listing = get(client, '/api/v1/upcoming-fixtures')
    observed = next(item for item in listing['items'] if item['provider_match_id'] == MATCH_ID)
    assert observed['status'] == status
    assert observed['provider_utc_date'] == date
    preparation = get(client, f'{MATCH_URL}/preparation')
    assert preparation['status'] == 'blocked' and not preparation['snapshot_checks_passed'], preparation
    assert preparation['strict_snapshot'] is None
    response = client.post(PREVIEW_URL, headers=HEADERS, json={})
    assert response.status_code == 200, response.text
    assert response.json()['state'] == 'blocked' and response.json()['reason_code'] == reason, response.text
    assert preview.runner.records == []
    assert get(client, '/api/v1/development-previews')['total'] == 0
    assert provider.request_count == len(csv_calls) == 2


@pytest.mark.skipif(os.environ.get('FYP_TEST_REAL_MODEL_RUNTIME') != '1',
                    reason='Set FYP_TEST_REAL_MODEL_RUNTIME=1 to execute the retained numerical runtime')
def test_matching_schedule_saves_one_real_forecast(collected_schedule, tmp_path, monkeypatch):
    client, preview, provider, csv_calls, clock = collected_schedule
    # Only the child UTC source is replaced. The hosted runner still starts a
    # process and checks the original numerical worker's output and bindings.
    launch = subprocess.Popen

    def launch_at_replay_time(command, **options):
        if command[1:4] == ['-B', '-m', 'fyp_replay_api.preview_worker']:
            wrapper = Path(__file__).with_name('fixed_clock_preview_worker.py')
            command = [command[0], '-B', str(wrapper), clock.now().isoformat(), command[4]]
        return launch(command, **options)

    monkeypatch.setattr(subprocess, 'Popen', launch_at_replay_time)
    refresh(client)
    initial = get(client, '/api/v1/upcoming-fixtures')
    clock.advance(timedelta(minutes=6))
    assert clock.now() == KICKOFF - timedelta(seconds=1)
    observed = get(client, '/api/v1/upcoming-fixtures')
    assert observed['retrieved_at_utc'] == initial['retrieved_at_utc']
    assert observed['checked_at_utc'] > initial['checked_at_utc']
    assert observed['state'] == 'stale'
    assert_initial_preparation(client)
    assert preview.runner.records == []
    refresh(client)
    refreshed = get(client, '/api/v1/upcoming-fixtures')
    assert refreshed['state'] == 'available'
    assert datetime.fromisoformat(refreshed['retrieved_at_utc']) == clock.now()
    preparation = assert_initial_preparation(client)
    assert get(client, '/api/v1/development-previews')['total'] == 0
    assert client.post(f'{MATCH_URL}/inference').status_code == 503
    response = client.post(PREVIEW_URL, headers=HEADERS, json={})
    assert response.status_code == 202, response.text
    deadline = time.monotonic() + 120
    result = response.json()
    while result['state'] in ('running', 'saving') and time.monotonic() < deadline:
        time.sleep(0.25)
        result = get(client, PREVIEW_URL)
    assert result['state'] == 'complete', (result, preview.runner.records)
    assert {task: item['status'] for task, item in result['tasks'].items()} == {
        'wdl': 'computed', 'ou': 'computed', 'goals': 'computed',
    }
    receipt = result['save_receipt']
    record = get(client, f"/api/v1/development-previews/{receipt['record_id']}")
    document = record['document']
    assert datetime.fromisoformat(record['saved_at_utc']) == clock.now()
    assert datetime.fromisoformat(document['preview']['completed_at_utc']) == clock.now()
    assert document['evidence_kind'] == 'local_strict_prediction'
    assert document['input']['feature_snapshot_sha256'] == SNAPSHOT_SHA
    assert document['preview']['tasks'] == result['tasks']
    outputs = {task: item['output'] for task, item in result['tasks'].items()}
    assert outputs['wdl']['probabilities'] == pytest.approx([0.56315034, 0.20370668, 0.23314298])
    assert outputs['ou']['probabilities'] == pytest.approx([0.37451056, 0.62548944])
    assert outputs['goals']['expected_home_goals'] == pytest.approx(1.746215199489026)
    assert outputs['goals']['expected_away_goals'] == pytest.approx(1.018448055835499)
    repeated = client.post(PREVIEW_URL, headers=HEADERS, json={})
    assert repeated.status_code == 200 and repeated.json()['save_receipt'] == receipt, repeated.text
    assert get(client, '/api/v1/development-previews')['total'] == 1
    assert len(preview.runner.records) == 1
    assert provider.request_count == len(csv_calls) == 2
    (tmp_path / 'forecast-receipt.json').write_text(json.dumps({
        'preparation': preparation, 'result': result, 'history': record,
        'worker_attempts': len(preview.runner.records), 'schedule_transport_replays': provider.request_count + len(csv_calls),
    }, indent=2) + '\n', encoding='utf-8')


def test_kickoff_blocks_generation_before_worker(collected_schedule):
    client, preview, provider, csv_calls, clock = collected_schedule
    clock.advance(KICKOFF - timedelta(seconds=1) - clock.now())
    refresh(client)
    assert_initial_preparation(client)
    clock.advance(timedelta(seconds=1))
    response = client.post(PREVIEW_URL, headers=HEADERS, json={})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['state'] == 'blocked' and body['reason_code'] == 'FIXTURE_NOT_UPCOMING', body
    assert datetime.fromisoformat(body['checked_at_utc']) == KICKOFF
    assert preview.runs == 0 and preview.runner.records == []
    assert get(client, '/api/v1/development-previews')['total'] == 0
    assert provider.request_count == len(csv_calls) == 1
