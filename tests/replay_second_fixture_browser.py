"""Exercise a second strict fixture on the original isolated administrator database."""
import argparse
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import replay_strict_forecast_history as first
import replay_strict_saved_shap as saved_shap
from replay_model_preparation import NetworkAudit, read_json
from replay_second_fixture_sources import build_source

from fyp_replay_api.admin_auth import AdminSettings, hash_password
from fyp_replay_api.development_history_db import HistoryDatabase, PreviewStore, protect
from fyp_replay_api.provider_input import digest
from fyp_replay_api.strict_history import StrictHistoryReader


MATCH = 560642
HOME = 'Chelsea FC'
AWAY = 'Leeds United FC'
KICKOFF = '2026-11-21T15:00:00Z'
PPG = {'home_form_ppg_5': 1.8, 'away_form_ppg_5': 1.0}
HERE = Path(__file__).resolve()
APP_ROOT = first.APP_ROOT
ORIGIN = first.ORIGIN
TASKS = ('wdl', 'ou', 'goals')


def serve(report, config, dist, runtime_packages, server_port, phase):
    import uvicorn
    from fastapi.staticfiles import StaticFiles
    from fyp_replay_api.development_main import create_app
    from fyp_replay_api.postgres_saved_shap import PostgresSavedShapService
    from fyp_replay_api.preview_process import PreviewProcess
    from fyp_replay_api.retained_shap_backgrounds import background_references

    database = HistoryDatabase.load(config)
    credentials = json.loads(protect(database.secret_file.read_bytes(), decrypt=True))
    settings = AdminSettings(first.ADMIN, hash_password(credentials['admin']),
                             f'http://{ORIGIN}:{server_port}', loopback_http=True)
    network = NetworkAudit()
    sys.addaudithook(network)
    source = build_source(report.parent)
    worker = PreviewProcess(APP_ROOT, python_executable=sys.executable, dependency_paths=(runtime_packages,))
    shap_cache = report/(phase+'-shap-cache')
    assert not shap_cache.exists()

    with ExitStack() as guards:
        # Count attempted calls to the factory even if a handler catches its error.
        shap_guard = Mock(side_effect=AssertionError('No SHAP computation is part of this acceptance'))
        explanations = PostgresSavedShapService(APP_ROOT, database=database, directory=shap_cache,
                                                enabled=True, authorized=False, runner_factory=shap_guard,
                                                backgrounds=background_references(APP_ROOT))
        app = create_app(settings, enabled=True, history_read_enabled=True, history_store=PreviewStore(database),
                         strict_history_source=source, runner=worker, saved_shap_service=explanations)
        app.mount('/', StaticFiles(directory=dist, html=True))
        server = uvicorn.Server(uvicorn.Config(app, host=ORIGIN, port=server_port, log_level='error',
                                               access_log=False, proxy_headers=False))

        def stop():
            while not (report/(phase+'.stop')).is_file():
                time.sleep(0.10)
            server.should_exit = True

        threading.Thread(target=stop, daemon=True).start()
        guarded = []
        if phase == 'history':
            for name in ('DiagnosticRuntime.run', 'predict_task', 'deserialize_captured'):
                guarded.append(guards.enter_context(patch('fyp_replay_api.model_runtime.'+name,
                                                          side_effect=AssertionError(name))))
            guarded.append(guards.enter_context(patch('subprocess.Popen', side_effect=AssertionError('child launch'))))
        server.run()
    first.save(report/(phase+'-server.json'), dict(pid=os.getpid(), port=server_port,
        external_requests=network.external_attempts, oddspapi_requests=network.oddspapi_requests,
        worker_attempts=len(worker.records), shap_worker_attempts=shap_guard.call_count,
        live_shap_cache_files=len(list(shap_cache.glob('*.json'))),
        forbidden_history_execution_attempts=sum(spy.call_count for spy in guarded),
        children=[{k: v for k, v in row.items() if k in {'pid', 'elapsed_seconds', 'failure',
                  'cleanup_confirmed', 'worker_diagnostic', 'loading', 'fit_calls', 'task_states'}}
                  for row in worker.records]))


@contextmanager
def server_process(report, config, dist, runtime_packages, server_port, phase):
    log_path = report/(phase+'-server.log')
    command = [sys.executable, '-B', str(HERE), 'serve', str(report), str(config), str(dist),
               str(runtime_packages), str(server_port), phase]
    with log_path.open('xb') as log:
        child = subprocess.Popen(command, stdout=log, stderr=log, cwd=first.ROOT, **first.launch_options())
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if child.poll() is not None:
                    raise RuntimeError('Administrator service did not start. Read ' + str(log_path))
                try:
                    with socket.create_connection((ORIGIN, server_port), timeout=0.3):
                        break
                except OSError:
                    time.sleep(0.15)
            else:
                raise TimeoutError('Administrator service did not bind. Read ' + str(log_path))
            yield
        finally:
            (report/(phase+'.stop')).touch(exist_ok=False)
            try:
                child.wait(timeout=18)
            except subprocess.TimeoutExpired:
                child.terminate()
                child.wait(timeout=10)


def browser(report, database, playwright, server_port, phase, *, record_id='', options=None):
    credentials = json.loads(protect(database.secret_file.read_bytes(), decrypt=True))
    env = dict(os.environ, FYP_STRICT_ACCEPTANCE_ADMIN_PASSWORD=credentials['admin'])
    for key in ('ODDSPAPI_API_KEY', 'FOOTBALL_DATA_API_KEY'):
        env.pop(key, None)
    command = ['node', str(HERE.with_name('strict_forecast_history_browser.cjs')), str(playwright),
               f'http://{ORIGIN}:{server_port}', phase, record_id, json.dumps(options or {})]
    if phase == 'saved-shap':
        command = ['node', str(HERE.with_name('strict_saved_shap_browser.cjs')), str(playwright),
                   f'http://{ORIGIN}:{server_port}', 'restart', saved_shap.RECORD_ID, saved_shap.DOCUMENT_SHA]
    child = subprocess.run(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding='utf-8',
                           timeout=168, **first.launch_options())
    if child.returncode:
        raise RuntimeError(child.stderr)
    result = json.loads(child.stdout)
    name = phase if phase != 'history' else 'history-' + record_id
    first.save(report/(name+'-browser.json'), result)
    return result


def closed_inference(server_port):
    path = f'/api/v1/upcoming-fixtures/{MATCH}/inference'
    request = Request(f'http://{ORIGIN}:{server_port}{path}', method='POST')
    try:
        with urlopen(request, timeout=5):
            raise AssertionError('Formal inference opened')
    except HTTPError as error:
        with error:
            body = json.loads(error.read())
            assert error.code == 503 and body['reason'] == 'REAL_INFERENCE_DISABLED'
            return dict(http_status=error.code, body=body, path=path)


def selected_eligibility(report):
    source = build_source(report.parent)
    schedule = source.offline_schedule(clock=first.current)
    fixture, = [f for f in schedule.cached_fixtures().items if f.provider_match_id == MATCH]
    assert fixture.home_team.name == HOME and fixture.away_team.name == AWAY
    assert fixture.kickoff_at_utc == first.utc(KICKOFF)
    evidence = StrictHistoryReader(first.current, source).read(fixture)
    assert evidence.declaration is not None, evidence.failure_reason
    snapshot = evidence.declaration.snapshot
    receipt_cutoff = first.utc(read_json(report.parent/'cutoff.json')['information_cutoff_utc'])
    assert snapshot.information_cutoff_utc == receipt_cutoff < first.current() < fixture.kickoff_at_utc
    assert {key: snapshot.feature_map[key] for key in PPG} == PPG
    return dict(match=MATCH, snapshotSha=evidence.declaration.feature_snapshot_sha256,
                cutoff=receipt_cutoff.isoformat(), expectedFixture=dict(home=HOME, away=AWAY, kickoff=KICKOFF),
                expectedPPG=PPG)


def indexed_records(database):
    return {row['record_id']: row for row in first.records(database)}


def run(report, config, dist, runtime_packages, playwright):
    assert report.parent.is_dir() and not report.exists()
    assert dist.joinpath('index.html').is_file() and playwright.is_dir() and runtime_packages.is_dir()
    expected = selected_eligibility(report)
    database = HistoryDatabase.load(config)
    cfg = read_json(config)
    report.mkdir()
    old_hashes = first.retained_hashes(report.parent.parent)
    started = first.current()
    with first.postgres_running(cfg):
        before = indexed_records(database)
        assert set(before) == {saved_shap.RECORD_ID}, 'Existing local database already has an additional record'
        original = before[saved_shap.RECORD_ID]
        saved_shap.assert_record(original)
        old_shap = saved_shap.store_rows(database)
        assert set(old_shap) == set(TASKS) and saved_shap.row_counts(database) == dict.fromkeys(TASKS, 1)
        server_port = first.port()
        with server_process(report, config, dist, runtime_packages, server_port, 'generate'):
            generated = browser(report, database, playwright, server_port, 'generate', options=expected)
        record_id = generated['record_id']
        persisted = indexed_records(database)
        assert set(persisted) == {saved_shap.RECORD_ID, record_id} and persisted[saved_shap.RECORD_ID] == original
        record = persisted[record_id]
        assert record['provider_match_id'] == MATCH and digest(record['document']) == record['content_sha256']
        assert record['execution_id'] == generated['output']['execution_id']
        assert record['document']['preview']['tasks'] == generated['output']['tasks']
        marker = record['document']['local_strict_prediction']
        assert marker['feature_snapshot_sha256'] == expected['snapshotSha'] != saved_shap.SNAPSHOT_SHA
        assert first.utc(marker['input_cutoff_utc']) == first.utc(expected['cutoff'])
        assert first.utc(expected['cutoff']) <= first.utc(marker['execution_started_at_utc'])
        assert first.utc(marker['execution_completed_at_utc']) <= first.utc(record['saved_at_utc']) < first.utc(KICKOFF)
        feature_values = dict(zip(record['document']['input']['feature_names'],
                                  record['document']['input']['feature_values'], strict=True))
        assert {key: feature_values[key] for key in PPG} == PPG
        assert set(marker['complete_outputs']) == set(TASKS)

        with server_process(report, config, dist, runtime_packages, server_port, 'history'):
            history = browser(report, database, playwright, server_port, 'history', record_id=record_id,
                              options=dict(expected, documentSha=record['content_sha256']))
            old_history = browser(report, database, playwright, server_port, 'history',
                                  record_id=saved_shap.RECORD_ID, options=dict(documentSha=saved_shap.DOCUMENT_SHA))
            old_explanations = browser(report, database, playwright, server_port, 'saved-shap')
            inference = closed_inference(server_port)
        for response, expected_row in ((history['body'], record), (old_history['body'], original)):
            assert all(response[key] == expected_row[key] for key in (
                'record_id', 'execution_id', 'provider_match_id', 'content_sha256', 'document'))
        assert indexed_records(database) == persisted and saved_shap.store_rows(database) == old_shap
        for task, explanation in old_explanations['initial'].items():
            assert explanation['state'] == 'available'
            assert explanation['explanation'] == old_shap[task]['document']['content']['explanation']
            saved_shap.check_explanation(explanation['explanation'], original, task)
    assert first.retained_hashes(report.parent.parent) == old_hashes
    generation = read_json(report/'generate-server.json')
    after = read_json(report/'history-server.json')
    assert generation['pid'] != after['pid'] and generation['worker_attempts'] == 1
    assert all(child['cleanup_confirmed'] and not child.get('failure') for child in generation['children'])
    assert after['worker_attempts'] == after['forbidden_history_execution_attempts'] == 0
    for status in (generation, after):
        assert status['shap_worker_attempts'] == status['live_shap_cache_files'] == 0
        assert status['external_requests'] == status['oddspapi_requests'] == 0
    first.save(report/'receipt.json', dict(
        provider_match_id=MATCH, prior_record_id=saved_shap.RECORD_ID, record_id=record_id,
        execution_id=record['execution_id'], information_cutoff_utc=expected['cutoff'],
        kickoff_at_utc=KICKOFF, snapshot_sha256=expected['snapshotSha'], content_sha256=record['content_sha256'],
        ppg={key: feature_values[key] for key in PPG}, started_at_utc=started.isoformat(),
        completed_at_utc=first.current().isoformat(), saved_at_utc=record['saved_at_utc'],
        strict_forecast_input=marker, model_versions=record['document']['models'],
        preparation_matches_selected_fixture=True, generation_outputs_match_history=True,
        earlier_record_and_shap_unchanged=True, earlier_document_sha256=saved_shap.DOCUMENT_SHA,
        earlier_shap_status={task: result['state'] for task, result in old_explanations['initial'].items()},
        database_record_counts=[len(before), len(persisted), len(persisted)], older_archive_files_unchanged=len(old_hashes),
        generation_process=generation, history_process=after, inference=inference))
    print(report/'receipt.json')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest='mode', required=True)
    for mode in ('run', 'serve'):
        child = modes.add_parser(mode)
        for name in ('report', 'config', 'dist', 'runtime_packages'):
            child.add_argument(name, type=lambda text: Path(text).resolve())
        if mode == 'run':
            child.add_argument('playwright', type=lambda text: Path(text).resolve())
        else:
            child.add_argument('server_port', type=int)
            child.add_argument('phase', choices=('generate', 'history'))
    arguments = vars(parser.parse_args())
    mode = arguments.pop('mode')
    (run if mode == 'run' else serve)(**arguments)
