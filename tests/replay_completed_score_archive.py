"""Verify a completed local score archive at the current and original cutoffs."""
import argparse
from datetime import datetime, timedelta, timezone
import hashlib
from ipaddress import ip_address
import json
import os
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'development/apps/replay-api/src'), str(ROOT / 'fyp/src')]

from fastapi.testclient import TestClient

from fyp_replay_api.completed_score_archive import CompletedArchiveSource
from fyp_replay_api.upcoming import UpcomingFixture, UpcomingResponse, check_match_conditions
from fyp_replay_api.upcoming_main import create_app


def require(condition, message):
    if not condition:
        raise ValueError(message)


def utc(value):
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    require(parsed.utcoffset() is not None, 'ARCHIVE_TIMESTAMP_LACKS_TIMEZONE')
    return parsed.astimezone(timezone.utc)


def encoded(value):
    return (json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False,
                       allow_nan=False) + '\n').encode('utf-8')


def offline_guard(event, args):
    if event == 'socket.connect':
        address = args[1]
        host = address[0] if isinstance(address, tuple) else None
    elif event == 'socket.getaddrinfo':
        host = args[0]
    else:
        return
    try:
        if ip_address(host).is_loopback:
            return
    except (TypeError, ValueError):
        pass
    raise RuntimeError('OFFLINE_COMPLETED_ARCHIVE_REPLAY_NETWORK_BLOCKED')


class CurrentClock:
    def __init__(self):
        self.samples = []

    def __call__(self):
        value = datetime.now(timezone.utc)
        self.samples.append(value.isoformat())
        return value


class CachedSchedule:
    provider = None

    def __init__(self, fixture, clock):
        self.fixture = fixture
        self.clock = clock

    def cached_fixtures(self):
        now = self.clock()
        fixture = self.fixture.model_copy(update={
            'condition_checks': check_match_conditions(self.fixture, now),
        })
        return UpcomingResponse(
            state='available', issue=None, retrieved_at_utc=now, checked_at_utc=now,
            next_refresh_at_utc=now + timedelta(minutes=5),
            window_start_date=now.date(), window_end_date_exclusive=now.date() + timedelta(days=14),
            cached=True, warnings=[], items=[fixture],
        )


class RecordingReader:
    def __init__(self, reader):
        self.reader = reader
        self.evidence = None

    def read(self, fixture):
        self.evidence = self.reader.read(fixture)
        return self.evidence


def preparation(fixture, source, clock):
    app = create_app(CachedSchedule(fixture, clock), strict_history_source=source)
    service = app.state.preparation_service
    recorder = RecordingReader(service.evidence_reader)
    service.evidence_reader = recorder
    with TestClient(app) as client:
        response = client.get(f'/api/v1/upcoming-fixtures/{fixture.provider_match_id}/preparation')
    require(response.status_code == 200, 'PREPARATION_HTTP_STATUS_INVALID')
    return response.json(), recorder.evidence


def persist(path, raw):
    with path.open('xb') as output:
        output.write(raw)
        output.flush()
        os.fsync(output.fileno())


def replay(score_directory, completion_directory, binding_directory):
    for directory in (score_directory, completion_directory, binding_directory):
        require(directory.is_dir(), 'ARCHIVE_DIRECTORY_MISSING')
    outputs = {name: binding_directory / f'replay-{name}.json' for name in ('new', 'old', 'receipt')}
    require(not any(path.exists() for path in outputs.values()), 'REPLAY_OUTPUT_ALREADY_EXISTS')
    started = datetime.now(timezone.utc)
    acceptance = json.loads((score_directory / 'acceptance.json').read_bytes())
    original_times = json.loads((score_directory / 'cutoff.json').read_bytes())
    fixture = UpcomingFixture.model_validate_json(json.dumps(acceptance['fixture']))
    original_checked_at = utc(original_times['checked_at_utc'])
    original_cutoff = utc(original_times['input_cutoff_utc'])
    source = CompletedArchiveSource(score_directory, completion_directory, binding_directory)

    current_clock = CurrentClock()
    new_response, new_evidence = preparation(fixture, source, current_clock)
    checked = datetime.now(timezone.utc)
    require(new_response['snapshot_checks_passed'] is True, 'CURRENT_SNAPSHOT_CHECKS_DID_NOT_PASS')
    require(started <= utc(new_response['checked_at_utc']) <= checked,
            'CURRENT_CHECK_TIME_OUTSIDE_EXECUTION')
    require(new_evidence is not None and new_evidence.declaration is not None,
            'CURRENT_SNAPSHOT_DECLARATION_MISSING')
    declaration = new_evidence.declaration
    snapshot = declaration.snapshot
    require(started <= snapshot.information_cutoff_utc <= declaration.built_at_utc
            <= utc(new_response['checked_at_utc']), 'CURRENT_SNAPSHOT_TIME_ORDER_INVALID')
    require(new_response['predictions_available'] is False, 'INFERENCE_BOUNDARY_CHANGED')

    old_response, old_evidence = preparation(fixture, source, lambda: original_cutoff)
    require(old_response['snapshot_checks_passed'] is False, 'ORIGINAL_CUTOFF_ACCEPTED_NEW_EVIDENCE')
    require(old_response['checks']['snapshot'] == {
        'status': 'blocked', 'reason_code': 'CORE_HISTORY_INCOMPLETE',
    }, 'ORIGINAL_CUTOFF_BLOCK_REASON_INVALID')
    require(utc(old_response['checked_at_utc']) == original_cutoff,
            'ORIGINAL_CUTOFF_REPLAY_CLOCK_INVALID')
    require(old_evidence is not None and old_evidence.declaration is None,
            'ORIGINAL_CUTOFF_PRODUCED_A_DECLARATION')
    require(old_response['predictions_available'] is False, 'INFERENCE_BOUNDARY_CHANGED')

    payloads = {'new': encoded(new_response), 'old': encoded(old_response)}
    receipt = {
        'schema_version': 'completed-score-archive-replay-v1',
        'provider_match_id': fixture.provider_match_id,
        'run_started_at_utc': started.isoformat(),
        'checks_completed_at_utc': datetime.now(timezone.utc).isoformat(),
        'network': 'blocked_except_numeric_loopback',
        'current_clock': 'datetime.now(timezone.utc) on every clock call',
        'current_clock_samples_utc': current_clock.samples,
        'original_checked_at_utc': original_checked_at.isoformat(),
        'original_input_cutoff_utc': original_times['input_cutoff_utc'],
        'old_replay_clock_utc': original_cutoff.isoformat(),
        'new_snapshot': {
            'feature_snapshot_id': declaration.feature_snapshot_id,
            'feature_snapshot_sha256': declaration.feature_snapshot_sha256,
            'information_cutoff_utc': snapshot.information_cutoff_utc.isoformat(),
            'built_at_utc': declaration.built_at_utc.isoformat(),
            'retrieved_at_utc': declaration.retrieved_at_utc.isoformat(),
            'dataset_version': declaration.dataset_version,
            'configuration_version': declaration.configuration_version,
        },
        'responses': {
            name: {'file': outputs[name].name, 'sha256': hashlib.sha256(raw).hexdigest()}
            for name, raw in payloads.items()
        },
        'current_snapshot_checks_passed': True,
        'original_snapshot_checks_passed': False,
        'original_snapshot_reason': 'CORE_HISTORY_INCOMPLETE',
    }
    for name, raw in payloads.items():
        persist(outputs[name], raw)
    persist(outputs['receipt'], encoded(receipt))
    return {
        'provider_match_id': fixture.provider_match_id,
        'new_snapshot_checks_passed': True,
        'new_cutoff_utc': snapshot.information_cutoff_utc.isoformat(),
        'old_snapshot_checks_passed': False,
        'old_snapshot_reason': 'CORE_HISTORY_INCOMPLETE',
        'receipt': str(outputs['receipt']),
    }


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('score_directory', type=Path)
    parser.add_argument('completion_directory', type=Path)
    parser.add_argument('binding_directory', type=Path)
    args = parser.parse_args()
    sys.addaudithook(offline_guard)
    print(json.dumps(replay(args.score_directory.resolve(), args.completion_directory.resolve(),
                            args.binding_directory.resolve()), indent=2))
