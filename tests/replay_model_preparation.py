"""Exercise the normal GET /preparation with an accepted archive and isolated model faults."""
import argparse
from contextlib import ExitStack
from copy import copy
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
from ipaddress import ip_address
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlsplit

from replay_completed_score_archive import (
    CachedSchedule, RecordingReader, ROOT, encoded, persist, require, utc,
)

from fastapi.testclient import TestClient
from fyp_replay_api.completed_score_archive import CompletedArchiveSource
from fyp_replay_api.controlled_models import ActivationStore
from fyp_replay_api.retained_model_control import MODEL_DIRECTORY, build_retained_control
from fyp_replay_api.upcoming import UpcomingFixture
from fyp_replay_api.upcoming_main import create_app


class NetworkAudit:
    """Deny external DNS and connections; TestClient uses an in-process transport."""
    def __init__(self):
        self.external_attempts = 0
        self.oddspapi_requests = 0

    def __call__(self, event, args):
        if event == 'urllib.Request':
            host = urlsplit(args[0]).hostname or ''
        elif event == 'http.client.connect':
            host = args[1]
        elif event == 'socket.getaddrinfo':
            host = args[0]
        elif event == 'socket.connect' and isinstance(args[1], tuple):
            host = args[1][0]
        else:
            return
        if isinstance(host, str) and (host == 'oddspapi.io' or host.endswith('.oddspapi.io')):
            self.oddspapi_requests += 1
        try:
            if ip_address(host).is_loopback:
                return
        except ValueError:
            pass
        self.external_attempts += 1
        raise RuntimeError('OFFLINE_PREPARATION_ATTEMPTED_NETWORK')


def read_json(path):
    return json.loads(path.read_bytes())


def file_hashes(directories):
    return {f'{label}/{path.relative_to(directory).as_posix()}':
            hashlib.sha256(path.read_bytes()).hexdigest()
            for label, directory in directories.items()
            for path in sorted(directory.rglob('*')) if path.is_file()
            and '__pycache__' not in path.parts}


def omit_ou_version(control, directory, at):
    """Install only the original WDL and Poisson versions in a disposable registry."""
    changed = copy(control)
    changed.store = ActivationStore(directory / 'partial-activation.json')
    revision = changed.store.read()['revision']
    for version in control.versions():
        if version['task'] != 'ou':
            event = changed.store.activate(version, revision, 'local acceptance fixture', at.isoformat())
            revision = event['event_sha256']
    return changed


def verify_request(schedule, source, network, expected_snapshot, expected_failures, **settings):
    app = create_app(schedule, strict_history_source=source, **settings)
    service = app.state.preparation_service
    recorder = RecordingReader(service.evidence_reader)
    service.evidence_reader = recorder
    with ExitStack() as stack:
        def guard(target):
            return stack.enter_context(patch(target, side_effect=AssertionError(target)))

        runtime = 'fyp_replay_api.model_runtime.'
        inference = guard(runtime + 'DiagnosticRuntime.run')
        predict = guard(runtime + 'predict_task')
        deserialize = guard(runtime + 'deserialize_captured')
        worker = guard('subprocess.Popen')
        with TestClient(app) as client:
            result = client.get('/api/v1/upcoming-fixtures/560643/preparation')
        calls = {'model_inference_calls': inference.call_count + predict.call_count,
                 'model_deserializations': deserialize.call_count, 'worker_launches': worker.call_count,
                 'oddspapi_requests': network.oddspapi_requests, 'external_attempts': network.external_attempts}
    require(not any(calls.values()), 'PREPARATION_SIDE_EFFECT_ATTEMPTED')
    require(result.status_code == 200, 'PREPARATION_HTTP_FAILURE')
    body = result.json()
    require(body['provider_match_id'] == 560643 and body['snapshot_checks_passed'] is True
            and body['inference_boundary'] == 'disabled' and body['predictions_available'] is False,
            'PREPARATION_INPUT_OR_EXECUTION_BOUNDARY_FAILED')
    require(recorder.evidence.declaration.feature_snapshot_sha256 == expected_snapshot,
            'REPLAY_SNAPSHOT_HAS_CHANGED')
    passed = {'status': 'passed', 'reason_code': 'MODEL_COMPATIBLE'}
    expected = {task: ({'status': 'blocked', 'reason_code': expected_failures[task]}
                       if task in expected_failures else passed) for task in ('wdl', 'ou', 'goals')}
    overall = expected[next(iter(expected_failures))] if expected_failures else passed
    require(body['checks']['model'] == overall and body['model_tasks'] == expected,
            'MODEL_CHECK_RESPONSE_MISMATCH: ' + str((body['checks']['model'], body.get('model_tasks'))))
    require(body['checks']['source_authentication'] == {
        'status': 'unknown', 'reason_code': 'SOURCE_AUTHENTICATION_UNVERIFIED',
    }, 'SOURCE_AUTHENTICATION_CHECK_CHANGED')
    return body, calls


def run(score, completion, bindings, output):
    require(not output.exists(), 'OUTPUT_ALREADY_EXISTS')
    started = datetime.now(timezone.utc)
    fixture = UpcomingFixture.model_validate_json(json.dumps(read_json(score / 'acceptance.json')['fixture']))
    previous = read_json(bindings / 'replay-receipt.json')['new_snapshot']
    cutoff = utc(previous['information_cutoff_utc'])
    require(fixture.provider_match_id == 560643 and cutoff < fixture.kickoff_at_utc,
            'WRONG_FIXTURE_OR_REPLAY_TIME')
    schedule = CachedSchedule(fixture, lambda: cutoff)
    source = CompletedArchiveSource(score, completion, bindings)
    model_root = ROOT / 'fyp'
    directories = {'scores': score, 'completion': completion, 'bindings': bindings,
                   'registry': ROOT / 'development' / MODEL_DIRECTORY,
                   'model_artifacts': model_root / 'artifacts'}
    original = file_hashes(directories)
    network = NetworkAudit()
    sys.addaudithook(network)
    control = build_retained_control(ROOT / 'development')
    responses, counters = {}, {}

    def case(name, reader, failures, **settings):
        responses[name], counters[name] = verify_request(
            schedule, reader, network, previous['feature_snapshot_sha256'], failures, **settings)

    case('matched', source, {})
    with TemporaryDirectory() as temporary:
        scratch = Path(temporary)
        partial = omit_ou_version(control, scratch, cutoff)
        case('missing-version', source, {'ou': 'MODEL_VERSION_MISSING'},
             controlled_model_service=partial)

        def incompatible(f):
            return replace(source(f), configuration_version='acceptance-incompatible-config')

        incompatible.freshness_evidence = source.freshness_evidence
        case('incompatible-configuration', incompatible,
             dict.fromkeys(('wdl', 'ou', 'goals'), 'MODEL_INPUT_CONFIGURATION_MISMATCH'))
        copied = scratch / 'fyp'
        shutil.copytree(model_root, copied, ignore=shutil.ignore_patterns('__pycache__'))
        path = copied / 'artifacts/increment2-v1/validation-selection-v1-review/goals.joblib'
        damaged = bytearray(path.read_bytes())
        damaged[0] ^= 1
        path.write_bytes(damaged)
        case('wrong-artifact-digest', source, {'goals': 'MODEL_ARTIFACT_DIGEST_MISMATCH'},
             controlled_model_service=control, model_artifact_root=copied)
    for body in responses.values():
        require(body['checks']['freshness'] == responses['matched']['checks']['freshness']
                and body['freshness_items'] == responses['matched']['freshness_items'],
                'MODEL_FAULT_CHANGED_FRESHNESS')
    require(file_hashes(directories) == original, 'RETAINED_INPUT_CHANGED')
    receipt = {
        'provider_match_id': 560643, 'method': 'GET',
        'path': '/api/v1/upcoming-fixtures/560643/preparation',
        'started_at_utc': started.isoformat(), 'completed_at_utc': datetime.now(timezone.utc).isoformat(),
        'replay_cutoff_utc': cutoff.isoformat(), 'fixture_kickoff_utc': fixture.kickoff_at_utc.isoformat(),
        'feature_snapshot_sha256': previous['feature_snapshot_sha256'],
        'checked_files_unchanged': len(original), 'calls_by_case': counters,
        'faults_on_test_copies': {
            'missing-version': 'isolated activation store with WDL and Poisson only',
            'incompatible-configuration': 'isolated input declaration with altered configuration version',
            'wrong-artifact-digest': 'one changed byte in a temporary copy of goals.joblib',
        },
        'responses': {name: hashlib.sha256(encoded(body)).hexdigest() for name, body in responses.items()},
    }
    output.mkdir(parents=True, exist_ok=False)
    for name, body in responses.items():
        persist(output / (name + '.json'), encoded(body))
    persist(output / 'receipt.json', encoded(receipt))
    return receipt


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('score', 'completion', 'bindings', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.score, args.completion, args.bindings, args.output), indent=2))
