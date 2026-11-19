"""Use the administrator page to check, compute and cold-read one strict forecast's SHAP."""
import argparse
from contextlib import ExitStack, contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
from unittest.mock import patch

import replay_strict_forecast_history as previous
from replay_model_preparation import NetworkAudit, read_json

from fyp_replay_api.admin_auth import AdminSettings, hash_password
from fyp_replay_api.development_history_db import HistoryDatabase, PreviewStore, protect
from fyp_replay_api.provider_input import digest


RECORD_ID = '8565519d-bc12-4d0d-a3ae-8658bc895960'
DOCUMENT_SHA = 'a4f43d5b9afa3c886b869ab1d68593c547e3b0846c777cecc4024aabdc1d0ed7'
EXECUTION_ID = 'a9f55791-0d25-4f17-af76-be46cf97ee62'
SNAPSHOT_SHA = 'c248b5393078070f28ee4730f6914d2a2bbcf883262bbf4d6baf0e3e233a8e24'
CUTOFF = '2026-11-18T13:54:26.243689+00:00'
TASKS = dict(wdl=21, ou=21, goals=25)
ORIGIN = '127.0.0.1'
ROOT = previous.ROOT
APP_ROOT = previous.APP_ROOT
SERVER = Path(__file__).resolve()


def store_rows(database):
    with database.connect() as db:
        db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        return {doc['content']['binding']['task']: dict(binding_sha256=binding, content_sha256=sha, document=doc)
                for binding, sha, doc in db.execute(
                    """SELECT binding_sha256,content_sha256,document FROM fr3_preview.saved_shap_results
                    WHERE document->'content'->'binding'->>'record_id'=%s""", (RECORD_ID,))}


def row_counts(database):
    with database.connect() as db:
        db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        return dict(db.execute(
            """SELECT document->'content'->'binding'->>'task', count(*)
            FROM fr3_preview.saved_shap_results WHERE document->'content'->'binding'->>'record_id'=%s
            GROUP BY 1""", (RECORD_ID,)))


def assert_record(record):
    assert record['record_id'] == RECORD_ID and record['execution_id'] == EXECUTION_ID
    assert record['content_sha256'] == DOCUMENT_SHA == digest(record['document'])
    marker = record['document']['local_strict_prediction']
    assert marker['feature_snapshot_sha256'] == SNAPSHOT_SHA
    assert previous.utc(marker['input_cutoff_utc']) == previous.utc(CUTOFF)


def check_explanation(value, record, task):
    from fyp_replay_api.saved_shap_binding import ATOL, PROBABILITY_ATOL, validate_explanation

    binding, local, cohort = (value[k] for k in ('binding', 'local', 'global'))
    validate_explanation(value, record, task, binding['background_sha256'])
    assert cohort['rows'] == 3040 and cohort['background_and_explained_cohort_same'] is True
    assert cohort['label_data_used'] is False
    assert len(local['features']) == len(cohort['features']) == TASKS[task]
    scores = [base + math.fsum(f['contributions'][index] for f in local['features'])
              for index, base in enumerate(local['baselines'])]
    output = record['document']['local_strict_prediction']['complete_outputs'][task]
    if task == 'wdl':
        weights = [math.exp(score - max(scores)) for score in scores]
        reconstruction = [weight/math.fsum(weights) for weight in weights]
        saved = output['probabilities']
    elif task == 'ou':
        over = 1/(1 + math.exp(-scores[1]))
        reconstruction, saved = [1-over, over], output['probabilities']
    else:
        reconstruction = list(map(math.exp, scores))
        saved = [output['expected_home_goals'], output['expected_away_goals']]
        assert [round(rate, 6) for rate in reconstruction] == [1.911717, 1.027346]
    error = max(abs(left-right) for left, right in zip(reconstruction, saved, strict=True))
    assert error <= (ATOL if task == 'goals' else PROBABILITY_ATOL)
    return dict(features=TASKS[task], rows=cohort['rows'], version_id=binding['version_id'],
                model_version_id=binding['model_version_id'], artifact_sha256=binding['artifact_sha256'],
                background_sha256=binding['background_sha256'], reconstructed=reconstruction, saved=saved,
                max_absolute_error=error, computed_at_utc=value['computed_at_utc'])


def serve(report, config, dist, worker_python, server_port, phase):
    import uvicorn
    from fastapi.staticfiles import StaticFiles
    from fyp_replay_api import saved_shap, postgres_saved_shap
    from fyp_replay_api.development_main import create_app
    from fyp_replay_api.retained_shap_backgrounds import background_references
    from fyp_replay_api.saved_shap_process import SavedShapProcess

    database = HistoryDatabase.load(config)
    credentials = json.loads(protect(database.secret_file.read_bytes(), decrypt=True))
    observer = NetworkAudit()
    sys.addaudithook(observer)
    attempts = []
    def runner(root):
        worker = SavedShapProcess(root, python_executable=worker_python, dependency_paths=())
        attempts.append(worker)
        return worker

    cache = report/(phase+'-working-cache')
    assert not cache.exists()
    service = postgres_saved_shap.PostgresSavedShapService(APP_ROOT, database=database, directory=cache,
        enabled=True, authorized=True, backgrounds=background_references(APP_ROOT), runner_factory=runner)
    settings = AdminSettings(previous.ADMIN, hash_password(credentials['admin']),
                             f'http://{ORIGIN}:{server_port}', loopback_http=True)
    source, cutoff = previous.archived_source(report.parent)
    app = create_app(settings, enabled=True, history_read_enabled=True, history_store=PreviewStore(database),
                     strict_history_source=source, strict_input_cutoff_utc=cutoff, saved_shap_service=service)
    app.mount('/', StaticFiles(directory=dist, html=True))
    server = uvicorn.Server(uvicorn.Config(app, host=ORIGIN, port=server_port, log_level='error',
                                          access_log=False, proxy_headers=False))
    def stop():
        while not (report/(phase+'.stop')).exists():
            time.sleep(.1)
        server.should_exit = True

    threading.Thread(target=stop, daemon=True).start()
    with ExitStack() as stack:
        if phase == 'baseline':
            # Read the original function from HEAD in this one child. The real
            # prediction was saved on the working branch, so keep its history
            # validator and all live SQL and HTTP behavior.
            from fyp_replay_api import saved_shap_binding
            legacy = dict(vars(saved_shap_binding))
            path = 'development/apps/replay-api/src/fyp_replay_api/saved_shap_binding.py'
            raw = (report/'baseline-binding.py').read_bytes()
            exec(compile(raw, path, 'exec'), legacy)
            legacy['Unavailable'] = saved_shap_binding.Unavailable
            stack.enter_context(patch.object(saved_shap, 'record_binding', legacy['record_binding']))
            stack.enter_context(patch.object(postgres_saved_shap, 'record_binding', legacy['record_binding']))
        denied = None
        if phase != 'compute':
            denied = stack.enter_context(patch('subprocess.Popen', side_effect=AssertionError('SHAP worker start')))
        server.run()
    previous.save(report/(phase+'-server.json'), dict(pid=os.getpid(),
        external_requests=observer.external_attempts, oddspapi_requests=observer.oddspapi_requests,
        factory_calls=len(attempts), workers=[row for worker in attempts for row in worker.records],
        guarded_spawns=denied.call_count if denied else 0, cache_files=len(list(cache.glob('*.json')))))


@contextmanager
def server_process(report, config, dist, worker_python, server_port, phase):
    argv = [sys.executable, '-B', str(SERVER), 'serve', str(report), str(config), str(dist),
            str(worker_python), str(server_port), phase]
    with (report/(phase+'-server.log')).open('xb') as log:
        child = subprocess.Popen(argv, cwd=ROOT, stdout=log, stderr=log, **previous.launch_options())
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if child.poll() is not None:
                    raise RuntimeError('Administrator service exited during startup. Check the server log.')
                try:
                    with socket.create_connection((ORIGIN, server_port), timeout=.3):
                        break
                except OSError:
                    time.sleep(.1)
            else:
                raise TimeoutError('Administrator service did not bind.')
            yield
        finally:
            (report/(phase+'.stop')).touch(exist_ok=False)
            try:
                child.wait(timeout=18)
            except subprocess.TimeoutExpired:
                child.terminate()
                child.wait(timeout=10)


def browser(report, config, playwright, server_port, phase):
    database = HistoryDatabase.load(config)
    credentials = json.loads(protect(database.secret_file.read_bytes(), decrypt=True))
    env = dict(os.environ, FYP_STRICT_ACCEPTANCE_ADMIN_PASSWORD=credentials['admin'])
    for key in ('FOOTBALL_DATA_API_KEY', 'ODDSPAPI_API_KEY'):
        env.pop(key, None)
    argv = ['node', str(SERVER.with_name('strict_saved_shap_browser.cjs')), str(playwright),
            f'http://{ORIGIN}:{server_port}', phase, RECORD_ID, DOCUMENT_SHA]
    child = subprocess.run(argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding='utf-8',
                           timeout=440, **previous.launch_options())
    if child.returncode:
        raise RuntimeError(child.stderr)
    result = json.loads(child.stdout)
    previous.save(report/(phase+'-browser.json'), result)
    return result


def execute(report, config, dist, playwright, worker_python, action):
    from fyp_replay_api.saved_shap import canonical

    if action == 'baseline':
        report.mkdir(exist_ok=False, parents=True)
        filename = 'development/apps/replay-api/src/fyp_replay_api/saved_shap_binding.py'
        original = subprocess.run(['git', 'show', 'HEAD:'+filename], cwd=ROOT, check=True, capture_output=True).stdout
        previous.persist(report/'baseline-binding.py', original)
    cfg = read_json(config)
    database = HistoryDatabase.load(config)
    archive_hashes = previous.retained_hashes(report.parent)
    with previous.postgres_running(cfg):
        record, = previous.records(database)
        assert_record(record)
        before_counts = row_counts(database)
        local_port = previous.port()
        phases = ('baseline',) if action == 'baseline' else ('compute', 'restart')
        browser_cases, server_cases = {}, {}
        for phase in phases:
            with server_process(report, config, dist, worker_python, local_port, phase):
                browser_cases[phase] = browser(report, config, playwright, local_port, phase)
                if phase == 'restart':
                    inference = previous.check_inference_closed(local_port)
            audit = server_cases[phase] = read_json(report/(phase+'-server.json'))
            assert audit['external_requests'] == audit['oddspapi_requests'] == audit['guarded_spawns'] == 0
            assert previous.records(database) == [record]
        if action == 'baseline':
            initial = browser_cases['baseline']['initial']
            assert all(item['reason_code'] == 'SAVED_MODEL_BINDING_MISMATCH' for item in initial.values())
            assert row_counts(database) == before_counts and server_cases['baseline']['factory_calls'] == 0
            previous.save(report/'baseline-receipt.json', dict(original_module_sha256=hashlib.sha256(original).hexdigest(),
                record_id=RECORD_ID, saved_document_sha256=DOCUMENT_SHA, counts=before_counts, server=audit,
                reasons={task: item['reason_code'] for task, item in initial.items()}))
            return
        counts = row_counts(database)
        assert counts == dict.fromkeys(TASKS, 1)
        computed, restart = (browser_cases[name] for name in phases)
        held = store_rows(database)
        expected_spawns = len(computed['computed'])
        assert server_cases['compute']['factory_calls'] == len(server_cases['compute']['workers']) == expected_spawns
        assert server_cases['restart']['factory_calls'] == server_cases['restart']['cache_files'] == 0
        assert server_cases['compute']['pid'] != server_cases['restart']['pid']
        results = {}
        for task, envelope in restart['initial'].items():
            explanation = envelope['explanation']
            immutable = held[task]
            assert immutable['binding_sha256'] == digest(explanation['binding'])
            assert immutable['content_sha256'] == digest(immutable['document']['content'])
            assert explanation == immutable['document']['content']['explanation']
            assert explanation == computed['computed'].get(task, computed['initial'][task])['explanation']
            results[task] = check_explanation(explanation, record, task)
            previous.persist(report/(task+'-retained.json'), canonical(immutable['document']))
    assert previous.retained_hashes(report.parent) == archive_hashes
    previous.save(report/'receipt.json', dict(record_id=RECORD_ID, execution_id=EXECUTION_ID,
        information_cutoff_utc=CUTOFF, snapshot_sha256=SNAPSHOT_SHA, saved_document_sha256=DOCUMENT_SHA,
        original_record_unchanged=True, archive_files_unchanged=len(archive_hashes), database_rows_before=before_counts,
        database_rows_after=counts, inference=inference, results=results,
        server=server_cases, cold_parallel_checks_read_from_postgresql=True))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    modes = cli.add_subparsers(dest='mode', required=True)
    for name in ('baseline', 'run', 'serve'):
        mode = modes.add_parser(name)
        for field in ('report', 'config', 'dist'):
            mode.add_argument(field, type=lambda text: Path(text).resolve())
        if name != 'serve':
            mode.add_argument('playwright', type=lambda text: Path(text).resolve())
        mode.add_argument('worker_python', type=lambda text: Path(text).resolve())
        if name == 'serve':
            mode.add_argument('server_port', type=int)
            mode.add_argument('phase', choices=('baseline', 'compute', 'restart'))
    arguments = vars(cli.parse_args())
    method = arguments.pop('mode')
    if method == 'serve':
        serve(*arguments.values())
    else:
        execute(*arguments.values(), method)
