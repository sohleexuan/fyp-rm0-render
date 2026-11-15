"""Cloud SHAP status reads committed explanations through the normal GET route."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb
import pytest

from cloud_shap import NeonSavedShapService
from fyp_replay_api.admin_auth import Identity, require_admin
from fyp_replay_api.controlled_models import canonical, digest
from fyp_replay_api.development_history import HistoryService
from fyp_replay_api.development_history_db import PreviewStore
from fyp_replay_api.saved_shap import router
from saved_shap_synthetic import explanation, rebind, reference, request


FEATURE_COUNTS = {'wdl': 21, 'ou': 21, 'goals': 25}
TIMEOUT = 10


def retained(req):
    binding = req['binding']
    scope = {key: binding[key] for key in ('task', 'version_content_sha256', 'configuration_sha256',
                                          'artifact_sha256', 'background_sha256')}
    cleanup = dict(close_confirmed=True, cleanup_pending=False,
                   records=[dict(cleanup_confirmed=True, cleanup_errors=[], elapsed_seconds=0.)])
    content = dict(binding=binding, explanation=explanation(req), cleanup=cleanup,
                   global_scope_sha256=digest(scope))
    return dict(schema_version='saved-shap-retention-v1', content=content, content_sha256=digest(content))


class PausableReads:
    def __init__(self, database):
        self.database = database
        self.held_binding = None
        self.entered = Event()
        self.release = Event()

    @contextmanager
    def connect(self):
        with self.database.connect() as connection:
            yield SimpleNamespace(execute=lambda *args, **kwargs: self.execute(connection, *args, **kwargs))

    def execute(self, connection, query, parameters=None):
        cursor = connection.execute(query, parameters)
        if ('SELECT' in query and 'fr3_preview.saved_shap_results' in query and
                self.held_binding is not None and parameters == (self.held_binding,)):
            self.entered.set()
            if not self.release.wait(TIMEOUT * 2):
                raise RuntimeError('Timed out releasing the held local SELECT')
        return cursor


@pytest.fixture
def shap_world(pg_database, tmp_path):
    requests = {task: request(task) for task in FEATURE_COUNTS}
    record = requests['wdl']['record']
    record['document'].update(mode='development_preview', publishable=False, strict_snapshot_passed=False)
    record['document']['fixture']['kickoff_at_utc'] = '9999-01-01T00:00:00Z'
    rebind(requests['wdl'])
    with pg_database.connect() as connection:
        connection.execute('''INSERT INTO fr3_preview.records
            (record_id, execution_id, provider_match_id, kickoff_at, saved_at, content_sha256, document)
            VALUES (%s,%s,%s,%s,%s,%s,%s)''',
            (record['record_id'], record['execution_id'], record['provider_match_id'],
             record['document']['fixture']['kickoff_at_utc'], record['saved_at_utc'],
             record['content_sha256'], Jsonb(record['document'])))
    history = HistoryService(True, PreviewStore(pg_database))
    record = history.detail(record['record_id'])
    for req in requests.values():
        req['record'] = record
        rebind(req)
    documents = {task: retained(req) for task, req in requests.items()}
    backgrounds = {
        (task, req['version_pin']['tasks'][task]['content_sha256']): reference(tmp_path / 'background' / task, req)
        for task, req in requests.items()
    }
    launched = []

    def launch(*args):
        launched.append(args)
        pytest.fail('SHAP status started a worker')

    database = PausableReads(pg_database)
    cache = tmp_path / 'cache'
    cache.mkdir()
    service = NeonSavedShapService(database=database, directory=cache, enabled=True,
                                   authorized=True, backgrounds=backgrounds, runner_factory=launch)
    app = FastAPI()
    app.state.saved_shap = service
    app.state.development_history = history
    app.dependency_overrides[require_admin] = lambda: Identity('synthetic-shap-status', 'admin')
    app.include_router(router)

    def seed(*tasks):
        with pg_database.connect() as connection:
            for task in tasks:
                document = documents[task]
                connection.execute('''INSERT INTO fr3_preview.saved_shap_results
                    (binding_sha256, content_sha256, document) VALUES (%s,%s,%s)''',
                    (digest(requests[task]['binding']), document['content_sha256'], Jsonb(document)))

    with TestClient(app) as client:
        def send(method, task):
            response = client.request(method, f'/api/v1/development-previews/{record["record_id"]}/saved-explanations/{task}',
                                      **({'json': {}} if method == 'POST' else {}))
            assert response.status_code == 200, response.text
            return response.json()

        yield SimpleNamespace(get=lambda task: send('GET', task), compute=lambda task: send('POST', task),
                              seed=seed, service=service, cache=cache, database=database, record=record,
                              requests=requests, documents=documents, launched=launched)
    assert service.close()


def assert_available(replies, world):
    states = {task: (body['state'], body['reason_code']) for task, body in replies.items()}
    assert states == {task: ('available', None) for task in replies}, states
    for task, body in replies.items():
        assert body['record_id'] == world.record['record_id'] and body['task'] == task
        value = body['explanation']
        assert value == world.documents[task]['content']['explanation']
        assert len(value['local']['features']) == len(value['global']['features']) == FEATURE_COUNTS[task]


def test_parallel_saved_shap_gets_read_every_committed_explanation(shap_world):
    world = shap_world
    world.seed(*FEATURE_COUNTS)
    world.database.held_binding = digest(world.requests['wdl']['binding'])

    with ThreadPoolExecutor(max_workers=3) as pool:
        wdl = pool.submit(world.get, 'wdl')
        try:
            assert world.database.entered.wait(TIMEOUT), 'WDL GET did not reach the local SELECT'
            other = {task: pool.submit(world.get, task) for task in ('ou', 'goals')}
            replies = {task: future.result(timeout=TIMEOUT) for task, future in other.items()}
        finally:
            world.database.release.set()
        replies['wdl'] = wdl.result(timeout=TIMEOUT)

    assert_available(replies, world)
    assert not list(world.cache.iterdir())
    assert not world.launched and world.service.runner is None


def test_compute_stays_serialized_while_get_reads_committed_result(shap_world):
    world = shap_world
    world.seed('wdl', 'ou')
    world.cache.rmdir()
    world.database.held_binding = digest(world.requests['wdl']['binding'])
    with ThreadPoolExecutor(max_workers=3) as pool:
        first = pool.submit(world.compute, 'wdl')
        try:
            assert world.database.entered.wait(TIMEOUT), 'First compute did not acquire the publication lock'
            blocked = pool.submit(world.compute, 'ou')
            readback = pool.submit(world.get, 'ou')
            assert blocked.result(timeout=TIMEOUT)['reason_code'] == 'SHAP_BUSY'
            assert_available({'ou': readback.result(timeout=TIMEOUT)}, world)
            assert not world.cache.exists()
        finally:
            world.database.release.set()
        assert_available({'wdl': first.result(timeout=TIMEOUT)}, world)
    assert len(list(world.cache.iterdir())) == 1
    assert not world.launched and world.service.runner is None


@pytest.mark.parametrize('committed', [True, False], ids=['retained', 'missing'])
def test_saved_shap_get_leaves_pending_file_untouched_during_compute(shap_world, committed):
    world = shap_world
    task = 'ou'
    if committed:
        world.seed(task)
    pending = world.cache / (digest(world.requests[task]['binding']) + '.json')
    raw = canonical(world.documents[task])
    # The file represents a compute result awaiting publication. Use a different
    # byte format to detect any replacement by the committed database document.
    pending.write_bytes(raw + b'\n')
    before = pending.stat()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with world.service._publication_lock, world.service.lock:
            result = pool.submit(world.get, task).result(timeout=TIMEOUT)
            assert pending.read_bytes() == raw + b'\n'
            assert pending.stat().st_mtime_ns == before.st_mtime_ns

    if committed:
        assert_available({task: result}, world)
    else:
        assert (result['state'], result['reason_code'], result['explanation']) == (
            'unavailable', 'EXPLANATION_NOT_RETAINED', None)
    assert list(world.cache.iterdir()) == [pending]
    assert not world.launched and world.service.runner is None
