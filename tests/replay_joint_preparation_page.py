"""Verify freshness and source authentication on one normal browser GET."""
import argparse
import base64
from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

import replay_model_preparation as replay
from replay_freshness_cycle_page import browse_checks, sha_file

from epl_prediction.serialization import content_sha256
from fyp_replay_api.collected_history import CollectedHistorySource


class ObservedReader(replay.RecordingReader):
    """Record the arguments sent to both independent checks and delegate to the real checks."""
    def __init__(self, reader):
        super().__init__(reader)
        self.preparation_reads = 0
        self.snapshots = {}

    def read(self, fixture):
        self.preparation_reads += 1
        evidence = super().read(fixture)

        def watch(name, reader, snapshot):
            assert name not in self.snapshots
            self.snapshots[name] = snapshot
            return reader(snapshot)

        return replace(evidence,
                       freshness_reader=lambda snapshot: watch('freshness', evidence.freshness_reader, snapshot),
                       authentication_reader=lambda snapshot: watch('source_authentication',
                                                                    evidence.authentication_reader, snapshot))


def verify_closed_inference(app, preparation_path):
    path = preparation_path.removesuffix('/preparation') + '/inference'
    runtime = 'fyp_replay_api.model_runtime.'
    with ExitStack() as stack:
        spies = [stack.enter_context(patch(runtime + name, side_effect=AssertionError(name)))
                 for name in ('DiagnosticRuntime.run', 'predict_task', 'deserialize_captured')]
        with replay.TestClient(app) as client:
            response = client.post(path)
    assert response.status_code == 503 and not any(spy.call_count for spy in spies)
    body = response.json()
    assert body['status'] == 'disabled' and body['reason'] == 'REAL_INFERENCE_DISABLED'
    assert body['predictions_available'] is False
    assert all(task['status'] == 'unavailable' and task['output'] is None for task in body['tasks'].values())
    return dict(path=path, http_status=503, body=body, model_calls=0)


def run(auth_cycle, joint_cycle, dist, playwright):
    output = joint_cycle/'browser'
    assert not output.exists()
    reports = auth_cycle.parent
    policy = reports/'strict-freshness-cycle-560643-20261118-01/policy'
    completion_archive = (reports/'strict-completion-ledger-20261118-01/ledger.sqlite3',
                          reports/'strict-completion-bindings-20261118-01',
                          reports/'oddspapi-fixtures-20261118-01')
    original_choice = replay.read_json(auth_cycle/'cutoff.json')['information_cutoff_utc']
    cutoff_file = joint_cycle/'cutoff.json'
    selected = replay.read_json(cutoff_file)['information_cutoff_utc'] if cutoff_file.is_file() else original_choice
    cutoff = replay.utc(selected)
    export = joint_cycle/'accepted-schedules.json'
    key = Path(os.environ['LOCALAPPDATA'])/'FYP/strict-source-collector/v1/observer-public.pem'
    retained = {p: sha_file(p) for p in (
        auth_cycle/'history.sqlite', auth_cycle/'captures.sqlite', auth_cycle/'cutoff.json',
        export, joint_cycle/'export-receipt.json', policy/'policy.sqlite', key,
        completion_archive[0], completion_archive[1]/'evidence.sqlite', completion_archive[2]/'archive.sqlite',
        *(p for p in (auth_cycle/'captures').rglob('*') if p.is_file()),
    )}
    started = datetime.now(timezone.utc)
    assert cutoff <= started
    network = replay.NetworkAudit()
    sys.addaudithook(network)
    source = CollectedHistorySource(auth_cycle, accepted_schedules=export, freshness_policy=policy,
                                    completion_archive=completion_archive)
    app = replay.create_app(strict_history_source=source, strict_input_cutoff_utc=cutoff)
    schedule = app.state.upcoming_service
    assert schedule.provider.local_reads == 1
    service = app.state.preparation_service
    observed = service.evidence_reader = ObservedReader(service.evidence_reader)
    browser, spies = browse_checks({'joint': app}, dist, playwright, 'joint')
    completed = datetime.now(timezone.utc)
    assert observed.preparation_reads == 1 and schedule.provider.local_reads == 1
    declaration = observed.evidence.declaration
    snapshot = declaration.snapshot
    assert snapshot.information_cutoff_utc == cutoff and completed < snapshot.fixture.kickoff_at_utc
    assert set(observed.snapshots) == {'freshness', 'source_authentication'}
    assert all(value is snapshot for value in observed.snapshots.values())
    digest = content_sha256(snapshot)
    assert digest == declaration.feature_snapshot_sha256
    if cutoff == replay.utc(original_choice):
        assert digest == replay.read_json(auth_cycle/'selected-capture-trace.json')['snapshot_sha256']
    result = browser['cases']['joint']
    exact_body = base64.b64decode(result.pop('response_body_base64'), validate=True)
    body = result.pop('body')
    assert json.loads(exact_body) == body
    assert started <= replay.utc(body['checked_at_utc']) <= completed
    snapshot_reference = body['strict_snapshot']
    assert replay.utc(snapshot_reference['information_cutoff_utc']) == cutoff
    assert snapshot_reference['feature_snapshot_sha256'] == digest
    checks = body['checks']
    assert checks['freshness']['status'] == checks['source_authentication']['status'] == 'passed'
    assert body['snapshot_checks_passed'] and body['inference_boundary'] == 'disabled'
    assert result['preparation_methods'] == ['GET'] and result['http_status'] == 200
    assert network.external_attempts == network.oddspapi_requests == 0
    assert not any(spy.call_count for spy in spies)
    result.update(information_cutoff_utc=cutoff.isoformat(), checked_at_utc=body['checked_at_utc'],
                  snapshot_checks_passed=True, inference_boundary=body['inference_boundary'],
                  feature_snapshot_sha256=digest, snapshots_by_check={
                      name: dict(sha256=digest, cutoff_utc=value.information_cutoff_utc.isoformat())
                      for name, value in observed.snapshots.items()},
                  full_response_file='preparation.json', response_sha256=hashlib.sha256(exact_body).hexdigest())
    inference = verify_closed_inference(app, result['preparation_path'])
    assert network.external_attempts == network.oddspapi_requests == 0
    assert observed.preparation_reads == 1 and schedule.provider.local_reads == 1
    assert all(sha_file(path) == sha for path, sha in retained.items())
    browser.update(provider_match_id=560643, started_at_utc=started.isoformat(), completed_at_utc=completed.isoformat(),
                   local_schedule_cache_loads=schedule.provider.local_reads, external_server_requests=0,
                   oddspapi_requests=0, model_inference_calls=0, model_deserializations=0,
                   retained_files_checked={str(p): sha for p, sha in retained.items()},
                   built_assets={str(p.relative_to(dist)): sha_file(p) for p in dist.rglob('*') if p.is_file()},
                   independent_inference_check=inference)
    output.mkdir(exist_ok=False)
    replay.persist(output/'preparation.json', exact_body)
    replay.persist(output/'receipt.json', replay.encoded(browser))
    print(output/'receipt.json')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('auth_cycle', 'joint_cycle', 'dist', 'playwright'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    run(*(p.resolve() for p in vars(args).values()))
