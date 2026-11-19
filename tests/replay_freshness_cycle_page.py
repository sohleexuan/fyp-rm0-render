"""Replay two server-selected information cutoffs using the real local page and a read-only cache."""
from contextlib import ExitStack
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
from unittest.mock import patch

import replay_model_preparation as replay
from fastapi.staticfiles import StaticFiles
import uvicorn

from fyp_replay_api.archive_freshness import accepted_entries
from fyp_replay_api.source_archive import API_SOURCE
from fyp_replay_api.upcoming import UpcomingService, load_aliases


class ScheduleArchive:
    """Read a preverified local payload once while populating the normal listing cache."""
    def __init__(self, payload):
        self.payload = payload
        self.local_reads = 0

    def fetch_matches(self, start, end):
        self.local_reads += 1
        return self.payload


class CacheOnlyListing(UpcomingService):
    def fixtures(self, query='', *, _refresh=False):
        return super().fixtures(query, _refresh=False)


def prepare_listing(fixture, cutoff, schedules):
    entries, covered = accepted_entries(schedules, fixture, cutoff, load_aliases())
    assert covered and entries
    order, accepted, row, captures = entries[-1]
    provider_receipt = captures[API_SOURCE][0]
    local = ScheduleArchive(row['entry']['payload'])
    schedule = CacheOnlyListing(local)
    warmed = UpcomingService.fixtures(schedule)
    assert fixture.provider_match_id in {entry.provider_match_id for entry in warmed.items}
    details = dict(acceptance_order=order, snapshot_id=row['snapshot_id'], accepted_at_utc=accepted.isoformat(),
                   api_capture_id=provider_receipt['capture_id'], raw_sha256=provider_receipt['raw_sha256'],
                   original_received_at_utc=provider_receipt['response_received_at_utc'],
                   local_cache_loaded_at_utc=warmed.retrieved_at_utc.isoformat())
    return schedule, details


def sha_file(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def browse_checks(apps, dist, playwright, check_name):
    """Serve the real apps on loopback and guard all model entry points during browser use."""
    ports, by_port = {}, {}
    with ExitStack() as stack:
        sockets = []
        for name, app in apps.items():
            app.mount('/', StaticFiles(directory=dist, html=True))
            sock = stack.enter_context(socket.socket())
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
            sockets.append(sock)
            by_port[port] = app
            ports[name] = port

        async def dispatch(scope, receive, send):
            await by_port[scope['server'][1]](scope, receive, send)

        runtime = 'fyp_replay_api.model_runtime.'
        spies = [stack.enter_context(patch(runtime + name, side_effect=AssertionError(name)))
                 for name in ('DiagnosticRuntime.run', 'predict_task', 'deserialize_captured')]
        server = uvicorn.Server(uvicorn.Config(dispatch, lifespan='off', access_log=False, log_level='error'))
        thread = threading.Thread(target=server.run, kwargs={'sockets':sockets}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 15
            while not server.started:
                assert thread.is_alive() and time.monotonic() < deadline
                time.sleep(0.05)
            proc = subprocess.run(['node', str(Path(__file__).with_name('freshness_cycle_page.cjs')),
                                   str(playwright), json.dumps(ports), check_name],
                                  check=True, stdout=subprocess.PIPE, encoding='utf-8', timeout=150)
            receipt = json.loads(proc.stdout)
        finally:
            server.should_exit = True
            thread.join(10)
    assert not any(spy.call_count for spy in spies)
    return receipt, spies


def run(cycle, ledger, dist, playwright, output):
    reports = cycle.parent
    scores = reports / 'provider-observed-acceptance-20261113-02'
    odds = reports / 'oddspapi-fixtures-20261118-01'
    bindings = reports / 'strict-completion-bindings-20261118-01'
    previous = reports / 'strict-freshness-560643-20261118-01'
    fixture = replay.UpcomingFixture.model_validate_json(json.dumps(replay.read_json(scores/'acceptance.json')['fixture']))
    prior = replay.read_json(bindings/'replay-receipt.json')['new_snapshot']
    old = replay.read_json(previous/'freshness-matched.json')
    cutoffs = {'new': replay.utc(replay.read_json(cycle/'cutoff.json')['information_cutoff_utc']),
               'old': replay.utc(prior['information_cutoff_utc'])}
    assert cutoffs['old'] < cutoffs['new'] <= datetime.now(timezone.utc) < fixture.kickoff_at_utc
    assert not output.exists()
    schedules = cycle/'accepted-schedules.json'
    retained_paths = [ledger, cycle/'policy/policy.sqlite', schedules, cycle/'export-receipt.json',
                      scores/'archive.sqlite', odds/'archive.sqlite', odds/'response.json']
    original = {path:sha_file(path) for path in retained_paths}
    source = replay.CompletedArchiveSource(scores, odds, bindings, accepted_schedules=schedules,
                                            completion_ledger=ledger, freshness_policy=cycle/'policy')
    network = replay.NetworkAudit()
    sys.addaudithook(network)
    apps, readers, listings, cache_proof = {}, {}, {}, {}
    started = datetime.now(timezone.utc)
    for name, cutoff in cutoffs.items():
        schedule, cache_proof[name] = prepare_listing(fixture, cutoff, schedules)
        listings[name] = schedule
        app = replay.create_app(schedule, strict_history_source=source, strict_input_cutoff_utc=cutoff)
        service = app.state.preparation_service
        readers[name] = replay.RecordingReader(service.evidence_reader)
        service.evidence_reader = readers[name]
        apps[name] = app
    receipt, spies = browse_checks(apps, dist, playwright, 'freshness')
    ended = datetime.now(timezone.utc)
    assert all(local.provider.local_reads == 1 for local in listings.values())
    assert not any(spy.call_count for spy in spies)
    assert network.oddspapi_requests == network.external_attempts == 0
    assert all(sha_file(path) == sha for path, sha in original.items())
    bodies = {}
    for name, case in receipt['cases'].items():
        body = bodies[name] = case.pop('body')
        declaration = readers[name].evidence.declaration
        assert declaration.snapshot.information_cutoff_utc == cutoffs[name]
        assert started <= replay.utc(body['checked_at_utc']) <= ended < fixture.kickoff_at_utc
        case.update(information_cutoff_utc=cutoffs[name].isoformat(), checked_at_utc=body['checked_at_utc'],
                    feature_snapshot_sha256=declaration.feature_snapshot_sha256, listing_cache=cache_proof[name],
                    full_response_file=name+'.json', response_file_sha256=hashlib.sha256(replay.encoded(body)).hexdigest())
    assert receipt['cases']['old']['feature_snapshot_sha256'] == prior['feature_snapshot_sha256']
    old_body = bodies['old']
    assert old_body['freshness_items'] == old['freshness_items']
    assert old_body['checks']['freshness'] == old['checks']['freshness']
    receipt.update(provider_match_id=fixture.provider_match_id, match='Manchester City FC v Fulham FC',
                   started_at_utc=started.isoformat(), completed_at_utc=ended.isoformat(),
                   old_statuses_and_snapshot_reproduced=True, baseline_response_sha256=sha_file(previous/'freshness-matched.json'),
                   external_server_requests=network.external_attempts, oddspapi_requests=network.oddspapi_requests,
                   model_inference_calls=sum(spy.call_count for spy in spies[:2]), model_deserializations=spies[2].call_count,
                   retained_files_checked={str(p.relative_to(reports)):sha for p,sha in original.items()},
                   built_assets={str(p.relative_to(dist)):sha_file(p) for p in dist.rglob('*') if p.is_file()})
    output.mkdir(parents=True, exist_ok=False)
    for name, body in bodies.items():
        replay.persist(output/(name+'.json'), replay.encoded(body))
    replay.persist(output/'receipt.json', replay.encoded(receipt))
    print(output/'receipt.json')


if __name__ == '__main__':
    run(*(Path(arg).resolve() for arg in sys.argv[1:]))
