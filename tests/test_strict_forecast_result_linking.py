"""Settle the unchanged, locally retained 560642 production record in disposable PostgreSQL."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import subprocess

from fastapi.testclient import TestClient
import psycopg
from psycopg.types.json import Jsonb
import pytest

import cloud_app
from fyp_replay_api import forecast_evaluation
from fyp_replay_api.admin_auth import hash_password
from fyp_replay_api.development_history_db import PreviewStore
from fyp_replay_api.execution_processing import validate_local_strict_record
from fyp_replay_api.provider_input import digest
from fyp_replay_api.result_linking import CachedFinalResults, ResultLinkService


ROOT = Path(__file__).resolve().parents[1]
RECORD_ID = '2f690762-008b-4de6-9952-446e97734ef9'
CONTENT_SHA256 = 'ff1a9bc2a5f0d4ab02af27260a88ff48fcf66d25cca4d53525d2a2885aea8a58'
MATCH_ID = 560642
SYNTHETIC_ID = 'bf307557-4817-4573-8700-692165f7d0f4'
MISMATCH_ID = '6d72af4f-71ce-4c36-aa84-5f080b29e225'
ORIGIN = 'https://strict-fr31-local.test'
HEADERS = {'Origin': ORIGIN, 'X-FYP-Admin': '1'}
HISTORY = '/api/v1/development-previews/'
HISTORY_LISTING = '/api/v1/development-previews?page=1&page_size=10'
EVALUATION = '/api/v1/forecast-evaluation'
PACKAGED_SCHEDULE = ROOT / 'development/.runtime/fr3-current-season/season-2502.json'


def post_match_utc():
    return datetime(2026, 11, 21, 18, tzinfo=timezone.utc)


@pytest.fixture
def strict_record():
    source = os.environ.get('FYP_TEST_STRICT_FORECAST_READBACK')
    if source is None:
        pytest.skip('Set FYP_TEST_STRICT_FORECAST_READBACK to the local 560642 browser-readback.json')
    source = Path(source)
    accepted = json.loads(source.read_bytes())['history']['body']
    assert accepted['record_id'] == RECORD_ID and accepted['provider_match_id'] == MATCH_ID
    assert accepted['document']['evidence_kind'] == 'local_strict_prediction'
    # The browser receipt serialized integral Python floats as integers.
    # Restore their types from the native run of the identical input snapshot.
    native_receipt = source.parent.parent / 'strict-schedule-refresh-560642-20261119-01/forecast-receipt.json'
    native = json.loads(native_receipt.read_bytes())['history']['document']['input']
    observed = accepted['document']['input']
    assert observed['feature_names'] == native['feature_names']
    assert observed['feature_snapshot_sha256'] == native['feature_snapshot_sha256']
    assert observed['feature_values'] == native['feature_values']
    observed['feature_values'] = native['feature_values']
    assert digest(accepted['document']) == accepted['content_sha256'] == CONTENT_SHA256
    return accepted


@contextmanager
def isolated_owner(database, *, autocommit=False):
    with psycopg.connect(host='127.0.0.1', port=database.port, user='postgres',
                         dbname=database.name, connect_timeout=5, autocommit=autocommit,
                         options='-c timezone=UTC') as connection:
        assert connection.execute(
            "SELECT current_database(),current_user,current_setting('cluster_name')").fetchone() == (
                database.name, 'postgres', database.cluster_name)
        yield connection


def seed_records(database, rows):
    # Restore historical rows in the test cluster before requests run.
    # Keep the original saved timestamp and re-enable the insert guard in the same transaction.
    with isolated_owner(database) as connection:
        connection.execute('ALTER TABLE fr3_preview.records DISABLE TRIGGER record_pre_kickoff')
        for record_id, saved_at, document in rows:
            connection.execute('''INSERT INTO fr3_preview.records
                (record_id,execution_id,provider_match_id,kickoff_at,saved_at,content_sha256,document)
                VALUES(%s,%s,%s,%s,%s,%s,%s)''',
                (record_id, document['execution_id'], document['fixture']['provider_match_id'],
                 document['fixture']['kickoff_at_utc'], saved_at, digest(document), Jsonb(document)))
        connection.execute('ALTER TABLE fr3_preview.records ENABLE TRIGGER record_pre_kickoff')


def stage_result(directory, *, status='FINISHED', trusted=True, synthetic=False):
    """Produce a simulated post-match provider replay for the disposable database only."""
    entry = json.loads(PACKAGED_SCHEDULE.read_bytes())
    match = next(match for match in entry['payload']['matches'] if match['id'] == MATCH_ID)
    assert match['utcDate'] == '2026-11-21T15:00:00Z' and match['status'] == 'TIMED'
    match.update(status=status, lastUpdated='2026-11-21T17:00:00Z')
    match['score'].update(duration='REGULAR', winner='HOME_TEAM', fullTime={'home': 2, 'away': 1})
    entry['record'].update(fetched_started_at_utc='2026-11-21T17:01:00Z',
                           fetched_at_utc='2026-11-21T17:01:01Z',
                           response_sha256=digest(entry['payload']) if trusted else '0' * 64)
    if synthetic:
        entry['synthetic_test'] = True
    directory.mkdir(parents=True, exist_ok=True)
    (directory / PACKAGED_SCHEDULE.name).write_text(json.dumps(entry), encoding='utf-8')


def variants(record):
    synthetic = deepcopy(record['document'])
    synthetic['execution_id'] = SYNTHETIC_ID
    synthetic['preview']['execution_id'] = SYNTHETIC_ID
    synthetic['evidence_kind'] = 'synthetic_test'
    synthetic.pop('local_strict_prediction')
    mismatched = deepcopy(record['document'])
    mismatched['execution_id'] = MISMATCH_ID
    mismatched['preview']['execution_id'] = MISMATCH_ID
    validate_local_strict_record(mismatched)
    mismatched['models']['wdl']['artifact_sha256'] = 'a' * 64
    return synthetic, mismatched


def test_strict_real_forecast_settles_once_and_enters_evaluation(strict_record, pg_database, tmp_path, monkeypatch):
    original = strict_record['document']
    saved_at = strict_record['saved_at_utc']
    seed_records(pg_database, [(RECORD_ID, saved_at, original)])
    # The forecast is real and historical. Only the disposable post-match
    # capture/write clock is simulated, so the wire receipt stays chronological.
    with isolated_owner(pg_database) as connection:
        connection.execute("""ALTER TABLE fr3_preview.final_results ALTER recorded_at
                              SET DEFAULT TIMESTAMPTZ '2026-11-21T17:01:10Z'""")
        connection.execute("""ALTER TABLE fr3_preview.result_links ALTER linked_at
                              SET DEFAULT TIMESTAMPTZ '2026-11-21T17:01:11Z'""")
    store = PreviewStore(pg_database)
    password = secrets.token_urlsafe(24)
    web = tmp_path / 'web'
    web.mkdir()
    (web / 'index.html').write_text('<!doctype html><title>Local strict FR31 test</title>', encoding='utf-8')
    for name in ('FYP_STRICT_FORECAST_CONFIG', 'FYP_STRICT_FORECAST_BUNDLE_FILE',
                 'FYP_STRICT_FORECAST_BUNDLE_SHA256', 'FYP_STRICT_FORECAST_OFFLINE_SCHEDULE',
                 'FYP_CLOUD_LOCAL_HISTORY_CONFIG', 'FOOTBALL_DATA_API_KEY'):
        monkeypatch.delenv(name, raising=False)
    for name, value in {
        'FYP_ADMIN_USERNAME': 'strict-fr31-admin',
        'FYP_ADMIN_PASSWORD_HASH': hash_password(password),
        'FYP_ADMIN_ORIGIN': ORIGIN,
        'FYP_ADMIN_LOOPBACK_HTTP': '0',
        'FYP_CLOUD_STATE_DIR': str(tmp_path / 'state'),
        'FYP_CLOUD_WEB_DIST': str(web),
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(cloud_app, 'configured_store', lambda: store)
    app = cloud_app.create_app()
    reader = app.state.result_linking.reader
    assert isinstance(reader, CachedFinalResults) and not reader.synthetic
    monkeypatch.setattr(reader, 'clock', post_match_utc)
    monkeypatch.setattr(forecast_evaluation, 'utc_now', post_match_utc)

    def result_url(record_id):
        return HISTORY + record_id + '/verified-result'

    with TestClient(app, base_url=ORIGIN) as client:
        assert client.post('/api/v1/auth/login', headers=HEADERS,
            json={'username': 'strict-fr31-admin', 'password': password}).status_code == 200
        before = client.get(HISTORY + RECORD_ID).json()
        pending_listing = client.get(HISTORY_LISTING)
        assert pending_listing.status_code == 200, pending_listing.text
        assert before['result_status']['state'] == 'awaiting_verified_result'
        assert before['result_status']['eligible_for_completed_evaluation'] is False
        assert before['result_status']['evaluation_eligibility']['reason_codes'] == [
            'VERIFIED_RESULT_REQUIRED', 'SOURCE_KICKOFF_UNKNOWN']
        early = client.post(result_url(RECORD_ID), headers=HEADERS, json={})
        assert early.status_code == 409 and early.json()['error'] == 'RESULT_NOT_FINISHED', early.text

        stage_result(reader.directory, trusted=False)
        untrusted = client.post(result_url(RECORD_ID), headers=HEADERS, json={})
        assert untrusted.status_code == 409 and untrusted.json()['error'] == 'RESULT_SOURCE_INVALID', untrusted.text
        assert client.get(HISTORY + RECORD_ID).json()['result_status']['state'] == 'awaiting_verified_result'
        open_evaluation = client.get(EVALUATION)
        assert open_evaluation.status_code == 200, open_evaluation.text
        assert open_evaluation.json()['has_eligible_samples'] is False
        assert all(group['exclusion_reasons']['VERIFIED_RESULT_REQUIRED'] == 1
                   and 'REAL_EXECUTION_REQUIRED' not in group['exclusion_reasons']
                   for group in open_evaluation.json()['groups'])

        stage_result(reader.directory)
        # A FINISHED capture alone does not admit the forecast to evaluation.
        finished_unlinked = client.get(EVALUATION)
        assert finished_unlinked.status_code == 200, finished_unlinked.text
        assert finished_unlinked.json()['has_eligible_samples'] is False
        assert all(group['exclusion_reasons']['VERIFIED_RESULT_REQUIRED'] == 1
                   for group in finished_unlinked.json()['groups'])
        linked = client.post(result_url(RECORD_ID), headers=HEADERS, json={})
        assert linked.status_code == 200, linked.text
        receipt = linked.json()
        assert receipt['committed'] and receipt['state'] == 'linked'
        result_status = receipt['result_status']
        assert result_status['state'] == 'verified_result_linked'
        assert result_status['eligible_for_completed_evaluation'] is True
        assert result_status['evaluation_eligibility']['reason_codes'] == []
        assert (result_status['result']['home_goals'], result_status['result']['away_goals']) == (2, 1)
        again = client.post(result_url(RECORD_ID), headers=HEADERS, json={})
        assert again.status_code == 200 and again.json()['state'] == 'already_linked', again.text
        assert again.json()['result_id'] == receipt['result_id']

        after = client.get(HISTORY + RECORD_ID).json()
        assert after['document'] == original
        assert after['content_sha256'] == before['content_sha256'] == CONTENT_SHA256
        assert after['saved_at_utc'] == before['saved_at_utc']
        history_listing = client.get(HISTORY_LISTING)
        assert history_listing.status_code == 200, history_listing.text
        assert app.state.development_preview.runner.records == []
        with pg_database.connect() as connection:
            assert connection.execute('SELECT count(*) FROM fr3_preview.final_results').fetchone()[0] == 1
            assert connection.execute('SELECT count(*) FROM fr3_preview.result_links').fetchone()[0] == 1
            assert connection.execute('SELECT count(*) FROM fr3_preview.result_conflicts').fetchone()[0] == 0

        synthetic, mismatched = variants(strict_record)
        seed_records(pg_database, [(SYNTHETIC_ID, saved_at, synthetic), (MISMATCH_ID, saved_at, mismatched)])
        fake = client.post(result_url(SYNTHETIC_ID), headers=HEADERS, json={})
        assert fake.status_code == 409 and fake.json()['error'] == 'RESULT_SOURCE_DOMAIN_MISMATCH', fake.text
        incorrect = client.post(result_url(MISMATCH_ID), headers=HEADERS, json={})
        assert incorrect.status_code == 503 and incorrect.json()['error'] == 'HISTORY_STRICT_RECORD_INVALID', incorrect.text

        # A verified synthetic result still cannot enter the real evaluation.
        synthetic_cache = tmp_path / 'synthetic'
        stage_result(synthetic_cache, synthetic=True)
        isolated_synthetic = ResultLinkService(store, CachedFinalResults(synthetic_cache, synthetic=True, clock=post_match_utc))
        assert isolated_synthetic.link(SYNTHETIC_ID)['state'] == 'linked'
        # Emulate a previously linked imported row whose saved artifact binding is invalid.
        with pg_database.connect() as connection:
            connection.execute('INSERT INTO fr3_preview.result_links(record_id,result_id) VALUES(%s,%s)',
                               (MISMATCH_ID, receipt['result_id']))

        evaluated = client.get(EVALUATION)
        assert evaluated.status_code == 200, evaluated.text
        grouped = evaluated.json()
        assert grouped['computed_at_utc'] == post_match_utc().isoformat()
        assert grouped['has_eligible_samples'] is True
        samples = [sample for group in grouped['groups'] for sample in group['samples']]
        assert len(samples) == 3
        assert {sample['record_id'] for sample in samples} == {RECORD_ID}
        assert {sample['prediction_content_sha256'] for sample in samples} == {CONTENT_SHA256}
        assert {group['task'] for group in grouped['groups'] if group['eligible_matches'] == 1} == {'wdl', 'ou', 'goals'}
        assert sum(group['exclusion_reasons'].get('REAL_EXECUTION_REQUIRED', 0)
                   for group in grouped['groups']) == 6

        report = os.environ.get('FYP_TEST_STRICT_FR31_REPORT')
        if report:
            destination = Path(report)
            destination.mkdir(parents=True, exist_ok=True)
            artifacts = {'pending-history': before, 'pending-listing': pending_listing.json(),
                         'pending-evaluation': open_evaluation.json(),
                         'finished-before-link-evaluation': finished_unlinked.json(),
                         'linked-receipt': receipt, 'linked-history': after,
                         'linked-listing': history_listing.json(), 'forecast-evaluation': grouped,
                         'test-context': {'isolated_database': True, 'original_prediction_sha256': CONTENT_SHA256,
                                          'final_score_replay': 'simulated post-match FINISHED capture (2-1)',
                                          'captured_at_utc': '2026-11-21T17:01:01Z',
                                          'recorded_at_utc': '2026-11-21T17:01:10Z',
                                          'linked_at_utc': '2026-11-21T17:01:11Z'}}
            for name, value in artifacts.items():
                (destination / f'{name}.json').write_text(json.dumps(value, indent=2) + '\n', encoding='utf-8')


def test_owner_reapplies_init_with_retained_link_and_strict_prediction(strict_record, empty_pg_database, tmp_path):
    database = empty_pg_database
    baseline = '577cc96b78d2a534dc4dc926ff975723576483e7'
    old_sql = subprocess.check_output(['git', 'show', baseline + ':cloud_src/init.sql'], cwd=ROOT)
    updated_sql = (ROOT / 'cloud_src/init.sql').read_bytes()
    with isolated_owner(database, autocommit=True) as owner:
        role, database_owner = owner.execute(
            'SELECT current_user,pg_get_userbyid(datdba) FROM pg_database WHERE datname=current_database()'
        ).fetchone()
        assert role == database_owner
        owner.execute(old_sql.decode('utf-8'))

    # Restore the archived IDs, documents and timestamps from the legacy association.
    legacy = json.loads((ROOT / 'tests/fixtures/saved-prediction-560614.json').read_bytes())
    archive = Path(os.environ['FYP_TEST_STRICT_FORECAST_READBACK']).parent.parent / 'fr31-560614-20261114'
    result, = json.loads((archive / 'final-results-online.json').read_bytes())
    link, = json.loads((archive / 'links-online.json').read_bytes())
    assert result['provider_match_id'] == legacy['provider_match_id'] == 560614
    assert link['record_id'] == legacy['record_id'] and link['result_id'] == result['result_id']
    assert digest(legacy['document']) == legacy['content_sha256']
    assert digest({k: result['document'][k] for k in ('evidence_kind', 'identity', 'home_goals', 'away_goals')}) == result['facts_sha256']
    seed_records(database, [(row['record_id'], row['saved_at_utc'], row['document'])
                            for row in (legacy, strict_record)])
    with isolated_owner(database) as owner:
        owner.execute('''INSERT INTO fr3_preview.final_results
            (result_id,evidence_kind,provider_match_id,facts_sha256,document,recorded_at)
            VALUES (%s,%s,%s,%s,%s,%s)''', (result['result_id'], result['evidence_kind'],
            result['provider_match_id'], result['facts_sha256'], Jsonb(result['document']), result['recorded_at_utc']))
        owner.execute('INSERT INTO fr3_preview.result_links (record_id,result_id,linked_at) VALUES (%s,%s,%s)',
                      (link['record_id'], link['result_id'], link['linked_at_utc']))
    store = PreviewStore(database)
    legacy_history = store.detail(legacy['record_id'])
    old_link = legacy_history['result_status']['result']
    assert legacy_history['result_status']['state'] == 'verified_result_linked'
    assert old_link == {**result['document'], 'result_id': result['result_id'],
                        'recorded_at_utc': result['recorded_at_utc'], 'linked_at_utc': link['linked_at_utc']}
    assert store.detail(RECORD_ID)['result_status']['state'] == 'awaiting_verified_result'

    stage_result(tmp_path)
    reader = CachedFinalResults(tmp_path, clock=post_match_utc)
    service = ResultLinkService(store, reader)
    receipts = []
    for attempt in (1, 2):
        with isolated_owner(database, autocommit=True) as owner:
            owner.execute(updated_sql.decode('utf-8'))  # Includes its own BEGIN and COMMIT.
        assert store.detail(legacy['record_id']) == legacy_history
        if attempt == 2:
            assert store.detail(RECORD_ID)['result_status'] == receipts[0]['result_status']
        receipt = service.link(RECORD_ID)
        assert receipt['committed']
        assert receipt['state'] == ('linked' if attempt == 1 else 'already_linked')
        receipts.append(receipt)

    assert receipts[0]['result_id'] == receipts[1]['result_id']
    assert receipts[0]['result_status'] == receipts[1]['result_status']
    strict_history = store.detail(RECORD_ID)
    assert strict_history['content_sha256'] == CONTENT_SHA256
    assert strict_history['document'] == strict_record['document']
    assert strict_history['result_status']['eligible_for_completed_evaluation']
    with database.connect() as connection:
        counts = connection.execute('''SELECT (SELECT count(*) FROM fr3_preview.records),
            (SELECT count(*) FROM fr3_preview.final_results), (SELECT count(*) FROM fr3_preview.result_links),
            (SELECT count(*) FROM fr3_preview.result_conflicts)''').fetchone()
        assert counts == (2, 2, 2, 0)

    report = os.environ.get('FYP_TEST_STRICT_FR31_REPORT')
    if report:
        directory = Path(report)
        directory.mkdir(parents=True, exist_ok=True)
        evidence = {'baseline_commit': baseline, 'baseline_init_sha256': sha256(old_sql).hexdigest(),
                    'updated_init_sha256': sha256(updated_sql).hexdigest(), 'successful_updated_init_runs': 2,
                    'host': '127.0.0.1', 'database': database.name, 'cluster': database.cluster_name,
                    'executing_role': role, 'database_owner': database_owner, 'legacy_history_equal_after_each_run': True,
                    'legacy_record_id': legacy['record_id'], 'legacy_content_sha256': legacy['content_sha256'],
                    'legacy_result_id': old_link['result_id'], 'legacy_result_recorded_at_utc': old_link['recorded_at_utc'],
                    'legacy_linked_at_utc': old_link['linked_at_utc'], 'strict_record_id': RECORD_ID,
                    'strict_content_sha256': CONTENT_SHA256, 'strict_receipts': receipts,
                    'strict_final_score_source': 'Simulated post-match FINISHED capture (2-1)',
                    'rows': dict(zip(('records', 'final_results', 'result_links', 'result_conflicts'), counts))}
        (directory / 'owner-init-replay.json').write_text(json.dumps(evidence, indent=2) + '\n', encoding='utf-8')
