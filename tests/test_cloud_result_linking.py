"""The real saved forecast uses hosted admin auth and FR31 on disposable PG.

The record is the unchanged retained prediction captured before result linking.
The FINISHED result is read from the already packaged football-data.org cache.
No model execution, upstream acquisition, hosted store or auth override is used.
"""
from copy import deepcopy
import json
from pathlib import Path
import secrets
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest
import psycopg
from psycopg.types.json import Jsonb

import cloud_app
from fyp_replay_api.admin_auth import COOKIE_NAME, hash_password
from fyp_replay_api.controlled_models import digest
from fyp_replay_api.development_history_db import PreviewStore
from fyp_replay_api.result_linking import CachedFinalResults, ResultLinkService


ROOT = Path(__file__).resolve().parents[1]
RECORD_ID = '3d5aa4b6-79f0-48fe-90fc-1eae0a9b0618'
CONTENT_SHA256 = 'c770f504c3af2bc82e486381ab552d59e3f3f86af7e25e0c3a01c0285f23b4ce'
ORIGIN = 'https://fr31-local.test'
HEADERS = {'Origin': ORIGIN, 'X-FYP-Admin': '1'}
URL = '/api/v1/development-previews/' + RECORD_ID + '/verified-result'


def retained_prediction():
    path = ROOT / 'tests/fixtures/saved-prediction-560614.json'
    value = json.loads(path.read_text(encoding='utf-8'))
    assert value['record_id'] == RECORD_ID and value['provider_match_id'] == 560614
    assert digest(value['document']) == value['content_sha256'] == CONTENT_SHA256
    return value


def seed_prediction(database):
    value = retained_prediction()
    # Historical restoration occurs as the disposable cluster owner, before
    # the app starts. The current-clock insert guard is restored immediately;
    # no request receives owner authority or a changed prediction timestamp.
    with psycopg.connect(host='127.0.0.1', port=database.port, user='postgres',
                         dbname=database.name, connect_timeout=5,
                         options='-c timezone=UTC') as connection:
        assert connection.execute('SELECT current_database(),current_user,current_setting(\'cluster_name\')').fetchone() == (
            database.name, 'postgres', database.cluster_name)
        connection.execute('ALTER TABLE fr3_preview.records DISABLE TRIGGER record_pre_kickoff')
        connection.execute('''INSERT INTO fr3_preview.records
            (record_id,execution_id,provider_match_id,kickoff_at,saved_at,content_sha256,document)
            VALUES(%s,%s,%s,%s,%s,%s,%s)''',
            (value['record_id'], value['execution_id'], value['provider_match_id'],
             value['document']['fixture']['kickoff_at_utc'], value['saved_at_utc'],
             value['content_sha256'], Jsonb(value['document'])))
        connection.execute('ALTER TABLE fr3_preview.records ENABLE TRIGGER record_pre_kickoff')
        assert connection.execute("SELECT tgenabled FROM pg_trigger WHERE tgrelid='fr3_preview.records'::regclass AND tgname='record_pre_kickoff'").fetchone()[0] == 'O'
    return PreviewStore(database).detail(RECORD_ID)


@pytest.fixture
def hosted_result_app(pg_database, tmp_path, monkeypatch):
    before = seed_prediction(pg_database)
    password = secrets.token_urlsafe(24)
    username = 'local-fr31-admin'
    monkeypatch.setenv('FYP_ADMIN_USERNAME', username)
    monkeypatch.setenv('FYP_ADMIN_PASSWORD_HASH', hash_password(password))
    monkeypatch.setenv('FYP_ADMIN_ORIGIN', ORIGIN)
    monkeypatch.setenv('FYP_ADMIN_LOOPBACK_HTTP', '0')
    monkeypatch.setenv('FYP_CLOUD_STATE_DIR', str(tmp_path / 'state'))
    web = tmp_path / 'web'
    web.mkdir()
    (web / 'index.html').write_text('<!doctype html><title>Local FR31 test</title>', encoding='utf-8')
    monkeypatch.setenv('FYP_CLOUD_WEB_DIST', str(web))
    monkeypatch.setattr(cloud_app, 'configured_store', lambda: PreviewStore(pg_database))
    app = cloud_app.create_app()
    return app, username, password, before, pg_database


def test_hosted_admin_links_retained_result_once_and_preserves_eligible_forecast(hosted_result_app):
    app, username, password, before, database = hosted_result_app
    source = CachedFinalResults(ROOT / 'development/.runtime/fr3-current-season')
    candidate = source.read(before['document']['fixture'], before['document']['evidence_kind'])
    assert (candidate['home_goals'], candidate['away_goals']) == (2, 1)
    assert candidate['source']['actual_completed_at_utc'] is None
    original = deepcopy(before['document'])

    # The ordinary login endpoint creates a Secure cookie; no dependency or
    # session-store override bypasses the administrator's normal entry point.
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get('/api/v1/development-previews/' + RECORD_ID).status_code == 401
        assert client.post(URL, headers=HEADERS, json={}).status_code == 401
        login = client.post('/api/v1/auth/login', headers=HEADERS,
                            json={'username': username, 'password': password})
        assert login.status_code == 200
        assert COOKIE_NAME in client.cookies
        assert 'Secure' in login.headers['set-cookie'] and 'HttpOnly' in login.headers['set-cookie']
        assert client.post(URL, json={}).status_code == 403
        assert client.post(URL, headers={**HEADERS, 'Origin': 'https://other.test'}, json={}).status_code == 403
        assert client.post(URL + '?score=2-1', headers=HEADERS, json={}).status_code == 400
        assert client.post(URL, headers=HEADERS, json={'score': [2, 1]}).status_code == 400
        with database.connect() as connection:
            assert connection.execute('SELECT count(*) FROM fr3_preview.result_links').fetchone()[0] == 0

        # There must be no implicit refresh, inference or SHAP work in a link.
        with patch.object(app.state.development_preview, 'generate', side_effect=AssertionError('inference')):
            first = client.post(URL, headers=HEADERS, json={})
            assert first.status_code == 200, first.text
            linked = first.json()
            assert linked['committed'] is True and linked['state'] == 'linked'
            assert linked['record_id'] == RECORD_ID and linked['provider_match_id'] == 560614
            assert linked['result_status']['state'] == 'verified_result_linked'
            assert linked['result_status']['eligible_for_completed_evaluation'] is True
            assert linked['result_status']['evaluation_eligibility']['timing_state'] == 'passed'
            result = linked['result_status']['result']
            assert (result['home_goals'], result['away_goals']) == (2, 1)
            assert result['source']['response_sha256'] == candidate['source']['response_sha256']
            again = client.post(URL, headers=HEADERS, json={})
            assert again.status_code == 200, again.text
            assert again.json()['state'] == 'already_linked'
            assert again.json()['result_id'] == linked['result_id']

        assert isinstance(app.state.result_linking, ResultLinkService)
        assert isinstance(app.state.result_linking.reader, CachedFinalResults)
        assert app.state.result_linking.reader.directory == Path(app.state.development_preview.schedule.results.directory)
        after = client.get('/api/v1/development-previews/' + RECORD_ID).json()
        assert after['document'] == original
        assert after['content_sha256'] == CONTENT_SHA256 == digest(after['document'])
        assert after['saved_at_utc'] == before['saved_at_utc']

        # This is the actual anonymous Forecast results endpoint and the
        # original pinned admission, not a test-only PublicForecastService.
        client.cookies.clear()
        forecasts = client.get('/api/v1/saved-forecast-results')
        assert forecasts.status_code == 200, forecasts.text
        item = next(value for value in forecasts.json()['items'] if value['record_id'] == RECORD_ID)
        assert item['result_status']['eligible_for_completed_evaluation'] is True
        assert item['result_status']['result']['home_goals'] == 2
        assert item['result_status']['result']['away_goals'] == 1

    with database.connect() as connection:
        assert connection.execute('SELECT count(*) FROM fr3_preview.result_links WHERE record_id=%s',
                                  (RECORD_ID,)).fetchone()[0] == 1
        assert connection.execute('SELECT count(*) FROM fr3_preview.final_results WHERE provider_match_id=560614').fetchone()[0] == 1
        assert connection.execute('SELECT count(*) FROM fr3_preview.result_conflicts').fetchone()[0] == 0
    assert PreviewStore(database).detail(RECORD_ID)['document'] == original
