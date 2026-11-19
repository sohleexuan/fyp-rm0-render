"""Run the real administrator page and read its single PostgreSQL record after a restart."""
import argparse
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from secrets import token_urlsafe
import socket
import subprocess
import sys
import threading
import time
from unittest.mock import patch
from uuid import UUID, uuid4

import replay_model_preparation as archived
from replay_completed_score_archive import ROOT, encoded, persist, utc

from fyp_replay_api.admin_auth import AdminSettings, hash_password
from fyp_replay_api.collected_history import CollectedHistorySource
from fyp_replay_api.development_history_db import APP_ROLE, DATABASE, HistoryDatabase, PreviewStore, protect
from fyp_replay_api.provider_input import digest


SERVER_SCRIPT = Path(__file__).resolve()
APP_ROOT = ROOT/'development'
MATCH = 560643
ORIGIN = '127.0.0.1'
ADMIN = 'strict-local-audit'


def current():
    return datetime.now(timezone.utc)


def launch_options():
    return {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {}


def port():
    with socket.socket() as s:
        s.bind((ORIGIN, 0))
        value = s.getsockname()[1]
    assert value not in (3003, 3303, 5440)
    return value


def save(path, data):
    persist(path, encoded(data))


def pg_command(binary, *arguments):
    log_path = Path(arguments[1]).parent/'postgres-commands.log'
    with log_path.open('ab') as log:
        result = subprocess.run([str(binary), *map(str, arguments)], check=False,
                                stdout=log, stderr=log, timeout=55, **launch_options())
    if result.returncode:
        raise RuntimeError(binary.name + ' failed. See ' + str(log_path))


def archive_settings(reports):
    cycle = reports/'strict-source-authentication-560643-20261118-01'
    joint = reports/'strict-joint-560643-20261119-01'
    previous = reports/'strict-freshness-cycle-560643-20261118-01'
    completion_archive = (reports/'strict-completion-ledger-20261118-01/ledger.sqlite3',
                          reports/'strict-completion-bindings-20261118-01',
                          reports/'oddspapi-fixtures-20261118-01')
    return cycle, joint, previous, completion_archive


def archived_source(reports):
    cycle, joint, previous, completion_archive = archive_settings(reports)
    source = CollectedHistorySource(cycle, accepted_schedules=joint/'accepted-schedules.json',
                                    freshness_policy=previous/'policy', completion_archive=completion_archive)
    return source, utc(archived.read_json(cycle/'cutoff.json')['information_cutoff_utc'])


def retained_hashes(reports):
    cycle, joint, previous, completion_archive = archive_settings(reports)
    key = Path(os.environ['LOCALAPPDATA'])/'FYP/strict-source-collector/v1/observer-public.pem'
    directories = [cycle/'captures', previous/'policy', completion_archive[1], completion_archive[2]]
    paths = [cycle/'history.sqlite', cycle/'captures.sqlite', cycle/'cutoff.json', key,
             joint/'accepted-schedules.json', joint/'export-receipt.json', completion_archive[0]]
    paths.extend(p for directory in directories for p in directory.rglob('*') if p.is_file())
    return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}


def create_postgres(runtime, binaries, reports):
    import psycopg
    from psycopg import sql

    private = runtime/'private'
    private.mkdir(parents=True)
    cfg = dict(host=ORIGIN, port=port(), database=DATABASE, user=APP_ROLE,
               cluster_name='fyp-fr3-preview-strict-' + uuid4().hex,
               data_directory=str(runtime/'data'), secret_file=str(private/'creds.dpapi'),
               bin_directory=str(binaries))
    secrets = {'owner':token_urlsafe(32), 'app':token_urlsafe(32), 'admin':token_urlsafe(24)}
    persist(Path(cfg['secret_file']), protect(encoded(secrets)))
    save(runtime/'history-config.json', cfg)
    password_file = private/'initdb-password'
    persist(password_file, (secrets['owner'] + '\n').encode())
    data = Path(cfg['data_directory'])
    try:
        pg_command(binaries/'initdb.exe', '-D', data, '-U', 'postgres', '-A', 'scram-sha-256',
                   '--pwfile', password_file, '--encoding=UTF8', '--no-locale')
    finally:
        password_file.unlink(missing_ok=True)
    wire = dict(host=ORIGIN, port=cfg['port'], user='postgres', password=secrets['owner'],
                sslmode='disable', connect_timeout=5, autocommit=True)
    with postgres_running(cfg):
        with psycopg.connect(dbname='postgres', **wire) as owner:
            owner.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(DATABASE)))
        with psycopg.connect(dbname=DATABASE, **wire) as owner:
            for name in ('init.sql', 'source_archive.sql', 'accepted_schedule.sql'):
                owner.execute((ROOT/'cloud_src'/name).read_text(encoding='utf-8'))
            owner.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(APP_ROLE), sql.Literal(secrets['app'])))
        database = HistoryDatabase.load(runtime/'history-config.json')
        assert records(database) == []
    save(reports/'local-postgres.json', dict(cfg, configuration_path=str(runtime/'history-config.json')))
    return cfg


@contextmanager
def postgres_running(cfg):
    binaries = Path(cfg['bin_directory'])
    data = Path(cfg['data_directory'])
    pg_command(binaries/'pg_ctl.exe', '-D', data, '-l', data.parent/'postgres.log',
               '-o', f"-h {ORIGIN} -p {cfg['port']} -c cluster_name={cfg['cluster_name']}",
               '-w', '-t', '30', 'start')
    try:
        yield
    finally:
        pg_command(binaries/'pg_ctl.exe', '-D', data, '-m', 'fast', '-w', '-t', '30', 'stop')


def records(database):
    with database.connect() as connection:
        connection.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        return [dict(record_id=str(record_id), execution_id=str(execution_id), provider_match_id=match,
                     saved_at_utc=saved_at.isoformat(), content_sha256=sha256, document=document)
                for record_id, execution_id, match, saved_at, sha256, document in connection.execute(
                    'SELECT record_id,execution_id,provider_match_id,saved_at,content_sha256,document FROM fr3_preview.records')]


def serve(runtime, report, dist, runtime_packages, server_port, phase):
    import uvicorn
    from fastapi.staticfiles import StaticFiles
    from fyp_replay_api.development_main import create_app
    from fyp_replay_api.preview_process import PreviewProcess

    network = archived.NetworkAudit()
    sys.addaudithook(network)
    cfg = archived.read_json(runtime/'history-config.json')
    secrets = json.loads(protect(Path(cfg['secret_file']).read_bytes(), decrypt=True))
    settings = AdminSettings(ADMIN, hash_password(secrets['admin']), f'http://{ORIGIN}:{server_port}', loopback_http=True)
    source, cutoff = archived_source(report.parent)
    runner = PreviewProcess(APP_ROOT, python_executable=sys.executable, dependency_paths=(runtime_packages,))
    database = HistoryDatabase.load(runtime/'history-config.json')
    app = create_app(settings, enabled=True, history_read_enabled=True, strict_history_source=source,
                     strict_input_cutoff_utc=cutoff, history_store=PreviewStore(database), runner=runner)
    app.mount('/', StaticFiles(directory=dist, html=True))
    config = uvicorn.Config(app, host=ORIGIN, port=server_port, access_log=False, log_level='error',
                            proxy_headers=False)
    server = uvicorn.Server(config)

    def stop_on_signal():
        while not (runtime/(phase+'.stop')).is_file():
            time.sleep(0.10)
        server.should_exit = True

    threading.Thread(target=stop_on_signal, daemon=True).start()
    target = 'fyp_replay_api.model_runtime.'
    denied_calls = []
    with ExitStack() as stack:
        if phase == 'history':
            for name in ('DiagnosticRuntime.run', 'predict_task', 'deserialize_captured'):
                denied_calls.append(stack.enter_context(patch(target+name, side_effect=AssertionError(name))))
            denied_calls.append(stack.enter_context(patch('subprocess.Popen', side_effect=AssertionError('worker launch'))))
        server.run()
    save(report/(phase+'-server.json'), dict(pid=os.getpid(), port=server_port,
        provider_requests=network.external_attempts, oddspapi_requests=network.oddspapi_requests,
        worker_attempts=len(runner.records),
        children=[{key:value for key,value in row.items() if key in
                   {'pid','elapsed_seconds','failure','cleanup_confirmed','worker_diagnostic','loading',
                    'fit_calls','task_states','output_validation'}} for row in runner.records],
        guarded_history_execution_attempts=sum(spy.call_count for spy in denied_calls)))


@contextmanager
def server_process(runtime, report, dist, runtime_packages, server_port, phase):
    log_path = report/(phase+'-server.log')
    with log_path.open('xb') as log:
        child = subprocess.Popen([sys.executable, '-B', str(SERVER_SCRIPT), 'serve',
                                   str(runtime), str(report), str(dist), str(runtime_packages),
                                   str(server_port), phase], stdout=log, stderr=log, **launch_options())
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if child.poll() is not None:
                    raise RuntimeError('Administrator service exited during startup. See ' + str(log_path))
                try:
                    with socket.create_connection((ORIGIN, server_port), timeout=0.3):
                        break
                except OSError:
                    time.sleep(0.15)
            else:
                raise TimeoutError('Administrator service did not bind. See ' + str(log_path))
            yield
        finally:
            (runtime/(phase+'.stop')).touch(exist_ok=False)
            try:
                child.wait(timeout=18)
            except subprocess.TimeoutExpired:
                child.terminate()
                child.wait(timeout=10)


def browser(runtime, report, playwright, server_port, phase, record_id=''):
    cfg = archived.read_json(runtime/'history-config.json')
    credentials = json.loads(protect(Path(cfg['secret_file']).read_bytes(), decrypt=True))
    env = dict(os.environ, FYP_STRICT_ACCEPTANCE_ADMIN_PASSWORD=credentials['admin'])
    for name in ('ODDSPAPI_API_KEY', 'FOOTBALL_DATA_API_KEY'):
        env.pop(name, None)
    cmd = ['node', str(SERVER_SCRIPT.with_name('strict_forecast_history_browser.cjs')), str(playwright),
           f'http://{ORIGIN}:{server_port}', phase, record_id]
    result = subprocess.run(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding='utf-8', timeout=165, **launch_options())
    if result.returncode:
        raise RuntimeError(result.stderr)
    body = json.loads(result.stdout)
    save(report/(phase+'-browser.json'), body)
    return body


def check_inference_closed(server_port):
    from urllib.request import Request, urlopen
    from urllib.error import HTTPError
    request = Request(f'http://{ORIGIN}:{server_port}/api/v1/upcoming-fixtures/{MATCH}/inference',
                      method='POST')
    try:
        with urlopen(request, timeout=5):
            raise AssertionError('Formal inference is open')
    except HTTPError as error:
        with error:
            body = json.loads(error.read())
            assert error.code == 503 and body['reason'] == 'REAL_INFERENCE_DISABLED'
            return dict(http_status=error.code, body=body)


def run(report, dist, playwright, binaries, runtime_packages):
    assert not report.exists() or (report.is_dir() and not any(report.iterdir()))
    assert dist.joinpath('index.html').is_file() and playwright.is_dir() and runtime_packages.is_dir()
    assert (binaries/'initdb.exe').is_file()
    report.mkdir(parents=True, exist_ok=True)
    runtime = APP_ROOT/'.runtime'/('strict-forecast-history-' + uuid4().hex)
    source, cutoff = archived_source(report.parent)
    kickoff_date = utc('2026-11-21T12:30:00Z')
    assert cutoff < current() < kickoff_date
    hashes = retained_hashes(report.parent)
    cfg = create_postgres(runtime, binaries, report)
    database = HistoryDatabase.load(runtime/'history-config.json')
    started = current()
    with postgres_running(cfg):
        assert records(database) == []
        server_port = port()
        with server_process(runtime, report, dist, runtime_packages, server_port, 'generate'):
            generated = browser(runtime, report, playwright, server_port, 'generate')
        first, = records(database)
        record_id = generated['record_id']
        assert str(UUID(record_id)) == record_id == first['record_id']
        assert first['provider_match_id'] == MATCH and digest(first['document']) == first['content_sha256']
        assert first['execution_id'] == generated['output']['execution_id']
        assert first['document']['preview']['tasks'] == generated['output']['tasks']
        with server_process(runtime, report, dist, runtime_packages, server_port, 'history'):
            history = browser(runtime, report, playwright, server_port, 'history', record_id)
            inference = check_inference_closed(server_port)
        second, = records(database)
        assert first == second
    body = history['body']
    assert all(body[k] == first[k] for k in ('record_id','execution_id','content_sha256','document'))
    marker = body['document']['local_strict_prediction']
    assert utc(marker['input_cutoff_utc']) == cutoff
    assert cutoff <= utc(marker['execution_started_at_utc']) <= utc(marker['execution_completed_at_utc'])
    assert utc(marker['execution_completed_at_utc']) <= utc(first['saved_at_utc']) < kickoff_date
    assert retained_hashes(report.parent) == hashes
    generation = archived.read_json(report/'generate-server.json')
    after = archived.read_json(report/'history-server.json')
    assert generation['pid'] != after['pid'] and generation['worker_attempts'] == 1
    assert all(row['cleanup_confirmed'] and not row.get('failure') for row in generation['children'])
    assert after['worker_attempts'] == after['guarded_history_execution_attempts'] == 0
    assert generation['provider_requests'] == after['provider_requests'] == 0
    assert generation['oddspapi_requests'] == after['oddspapi_requests'] == 0
    save(report/'receipt.json', dict(provider_match_id=MATCH, record_id=record_id,
        execution_id=first['execution_id'], started_at_utc=started.isoformat(), completed_at_utc=current().isoformat(),
        saved_at_utc=first['saved_at_utc'], content_sha256=first['content_sha256'],
        strict_forecast_input=marker, prediction=body['document']['preview']['tasks'],
        version_association=body['document']['version_association'], database_records_before=0,
        database_records_after_generation=1, database_records_after_restart=1,
        history_exact_content_after_restart=True, original_files_unchanged=hashes, inference=inference,
        generation_process=generation, history_process=after))
    print(report/'receipt.json')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    acceptance = sub.add_parser('run')
    for name in ('report', 'dist', 'playwright', 'postgres_binaries', 'runtime_packages'):
        acceptance.add_argument(name, type=lambda value: Path(value).resolve())
    server = sub.add_parser('serve')
    for name in ('runtime', 'report', 'dist', 'runtime_packages'):
        server.add_argument(name, type=lambda value: Path(value).resolve())
    server.add_argument('port', type=int)
    server.add_argument('phase', choices=('generate', 'history'))
    args = vars(parser.parse_args())
    action = args.pop('action')
    (run if action == 'run' else serve)(*args.values())
