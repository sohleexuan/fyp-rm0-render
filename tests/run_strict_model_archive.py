"""Run the retained models against the previously verified strict local snapshot."""
import argparse
from datetime import datetime, timezone
import hashlib
from ipaddress import ip_address
import json
import os
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'development/apps/replay-api/src'), str(ROOT / 'fyp/src'),
               str(ROOT / 'cloud_src')]

from cloud_workers import build_retained_control
from epl_prediction.features import build_feature_snapshot
from epl_prediction.serialization import content_sha256, to_json, to_primitive
from fyp_replay_api.completed_score_archive import CompletedArchiveSource
from fyp_replay_api.input_snapshot_contract import InputSnapshotDeclaration, InputSnapshotExpectation
from fyp_replay_api.prediction_preparation import PreparationEvidence
from fyp_replay_api.strict_history import StrictHistoryReader
from fyp_replay_api.strict_model_execution import run_strict_models
from fyp_replay_api.upcoming import UpcomingFixture, check_match_conditions


def require(condition, message):
    if not condition:
        raise ValueError(message)


def utc(value):
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    require(parsed.utcoffset() is not None, 'ARCHIVE_TIMESTAMP_LACKS_TIMEZONE')
    return parsed.astimezone(timezone.utc)


def encoded(value):
    return (json.dumps(to_primitive(value), ensure_ascii=False, sort_keys=True,
                       indent=2, allow_nan=False) + '\n').encode('utf-8')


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
    raise RuntimeError('OFFLINE_STRICT_MODEL_REPLAY_NETWORK_BLOCKED')


class ActualClock:
    def __init__(self):
        self.samples = []

    def __call__(self):
        value = datetime.now(timezone.utc)
        self.samples.append(value.isoformat())
        return value


class RejectedControlLoader:
    def __init__(self):
        self.calls = 0

    def __call__(self):
        self.calls += 1
        raise AssertionError('REJECTED_INPUT_ATTEMPTED_TO_LOAD_MODELS')


def file_metadata():
    code = [
        'tests/run_strict_model_archive.py',
        'cloud_src/cloud_workers.py',
        'development/apps/replay-api/src/fyp_replay_api/retained_model_control.py',
        'development/apps/replay-api/src/fyp_replay_api/completed_score_archive.py',
        'development/apps/replay-api/src/fyp_replay_api/strict_score_archive.py',
        'development/apps/replay-api/src/fyp_replay_api/strict_history.py',
        'development/apps/replay-api/src/fyp_replay_api/strict_model_execution.py',
        'development/apps/replay-api/src/fyp_replay_api/input_snapshot_contract.py',
        'development/apps/replay-api/src/fyp_replay_api/model_runtime.py',
        'development/apps/replay-api/src/fyp_replay_api/controlled_models.py',
        'development/apps/replay-api/src/fyp_replay_api/upcoming.py',
        'development/apps/replay-api/src/fyp_replay_api/current_season.py',
        'fyp/src/epl_pipeline/features.py',
        'fyp/src/epl_models/features.py',
        'fyp/src/epl_models/preprocessing.py',
    ]
    code.extend(str(path.relative_to(ROOT)).replace('\\', '/')
                for path in sorted((ROOT / 'fyp/src/epl_prediction').glob('*.py')))
    models = [
        'development/apps/replay-api/config/model-control-application.json',
        'fyp/config/experiments/feature_sets-v1.json',
        'fyp/reports/increment2-v1/published/selection_manifest-v1.json',
        'fyp/reports/increment2-v1/published/selection_review_freeze-v1.json',
    ]
    models.extend(str(path.relative_to(ROOT)).replace('\\', '/') for path in sorted(
        (ROOT / 'development/.runtime/fr42-application-model-control-01').glob('*.json')))
    models.extend(f'fyp/artifacts/increment2-v1/validation-selection-v1-review/{task}.joblib'
                  for task in ('wdl', 'ou', 'goals'))
    result = {}
    for group, paths in (('code', code), ('model_metadata_and_artifacts', models)):
        result[group] = {}
        for name in paths:
            raw = (ROOT / name).read_bytes()
            result[group][name] = {'length': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}
    return result


def persist(path, raw):
    with path.open('xb') as output:
        output.write(raw)
        output.flush()
        os.fsync(output.fileno())


def run(score_directory, completion_directory, binding_directory, output_directory):
    require(not output_directory.exists(), 'STRICT_MODEL_OUTPUT_DIRECTORY_ALREADY_EXISTS')
    source = CompletedArchiveSource(score_directory, completion_directory, binding_directory)
    acceptance = json.loads((score_directory / 'acceptance.json').read_bytes())
    original_times = json.loads((score_directory / 'cutoff.json').read_bytes())
    replay_receipt = json.loads((binding_directory / 'replay-receipt.json').read_bytes())
    previous = replay_receipt['new_snapshot']
    actual = ActualClock()
    started = actual()
    fixture = UpcomingFixture.model_validate_json(json.dumps(acceptance['fixture']))
    fixture = fixture.model_copy(update={'condition_checks': check_match_conditions(fixture, started)})
    history_evidence = source(fixture)
    require(history_evidence is not None, 'COMPLETED_HISTORY_EVIDENCE_MISSING')
    snapshot = build_feature_snapshot(
        history_evidence.fixture, history_evidence.history,
        as_of_utc=utc(previous['information_cutoff_utc']),
    )
    snapshot_digest = content_sha256(snapshot)
    require(snapshot_digest == previous['feature_snapshot_sha256'], 'PREVIOUS_SNAPSHOT_DIGEST_MISMATCH')
    require(snapshot.audit.source_snapshot_id == previous['dataset_version'],
            'PREVIOUS_SNAPSHOT_DATASET_MISMATCH')
    retrieved = actual()
    built = actual()
    declaration = InputSnapshotDeclaration(
        previous['feature_snapshot_id'], snapshot_digest, snapshot,
        snapshot.audit.source_snapshot_id, history_evidence.configuration_version,
        built, retrieved, history_evidence.evidence_mode,
    )
    expectation = InputSnapshotExpectation(
        snapshot.fixture, snapshot.audit.source_snapshot_id, history_evidence.configuration_version,
    )
    evidence = PreparationEvidence(fixture.provider_match_id, fixture.season_id, expectation, declaration)
    before = file_metadata()

    old_cutoff = utc(original_times['input_cutoff_utc'])
    old_clock = lambda: old_cutoff
    old_evidence = StrictHistoryReader(old_clock, source).read(fixture)
    require(old_evidence.failure_reason == 'CORE_HISTORY_INCOMPLETE'
            and old_evidence.declaration is None, 'ORIGINAL_CUTOFF_READER_DID_NOT_REJECT')
    old_loader = RejectedControlLoader()
    rejected_history = run_strict_models(fixture, old_evidence, clock=old_clock, control_loader=old_loader)
    require(rejected_history['status'] == 'blocked' and old_loader.calls == 0
            and rejected_history['model_loads'] == rejected_history['model_calls'] == 0,
            'ORIGINAL_CUTOFF_HISTORY_GATE_FAILED')
    rejected_snapshot = run_strict_models(fixture, evidence, clock=old_clock, control_loader=old_loader)
    require(rejected_snapshot['status'] == 'blocked' and old_loader.calls == 0
            and rejected_snapshot['model_loads'] == rejected_snapshot['model_calls'] == 0,
            'ORIGINAL_CUTOFF_SNAPSHOT_GATE_FAILED')
    require(content_sha256(snapshot) == snapshot_digest, 'REJECTED_EXECUTION_MUTATED_SNAPSHOT')

    execution = run_strict_models(
        fixture, evidence, clock=actual,
        control_loader=lambda: build_retained_control(ROOT / 'development'),
    )
    require(execution['status'] == 'computed' and execution['snapshot_checks_passed'] is True,
            'CURRENT_STRICT_MODEL_EXECUTION_DID_NOT_COMPLETE')
    require(execution['feature_snapshot_sha256'] == snapshot_digest
            and execution['feature_snapshot_id'] == declaration.feature_snapshot_id,
            'EXECUTED_SNAPSHOT_BINDING_MISMATCH')
    require(execution['model_loads'] == 1 and execution['model_calls'] == 3,
            'MODEL_EXECUTION_COUNT_INVALID')
    require(set(execution['tasks']) == {'wdl', 'ou', 'goals'} and all(
        task['status'] == 'computed' for task in execution['tasks'].values()),
        'STRICT_MODEL_TASKS_DID_NOT_COMPUTE')
    require(content_sha256(snapshot) == snapshot_digest, 'MODEL_EXECUTION_MUTATED_SNAPSHOT')
    require(file_metadata() == before, 'MODEL_CODE_OR_METADATA_CHANGED_DURING_EXECUTION')
    completed = actual()

    payloads = {
        'execution-new.json': encoded(execution),
        'input-snapshot.json': to_json(snapshot).encode('utf-8'),
        'old-rejections.json': encoded({
            'replay_clock_utc': old_cutoff.isoformat(),
            'original_history': rejected_history,
            'newer_snapshot': rejected_snapshot,
            'control_loader_calls': old_loader.calls,
        }),
        'metadata-hashes.json': encoded(before),
    }
    receipt = {
        'schema_version': 'strict-model-archive-execution-v1',
        'provider_match_id': fixture.provider_match_id,
        'run_started_at_utc': started.isoformat(),
        'completed_at_utc': completed.isoformat(),
        'network': 'blocked_except_numeric_loopback',
        'actual_clock_samples_utc': actual.samples,
        'previous_replay_receipt_sha256': hashlib.sha256(
            (binding_directory / 'replay-receipt.json').read_bytes()).hexdigest(),
        'snapshot': {
            'feature_snapshot_id': declaration.feature_snapshot_id,
            'feature_snapshot_sha256': snapshot_digest,
            'information_cutoff_utc': snapshot.information_cutoff_utc.isoformat(),
            'dataset_version': declaration.dataset_version,
            'configuration_version': declaration.configuration_version,
            'previous_declaration_configuration_version': previous['configuration_version'],
            'declaration_built_at_utc': built.isoformat(),
            'declaration_retrieved_at_utc': retrieved.isoformat(),
            'declaration_sha256': content_sha256(declaration),
        },
        'old_control_loader_calls': old_loader.calls,
        'files': {name: {'length': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}
                  for name, raw in payloads.items()},
    }
    output_directory.mkdir(parents=True, exist_ok=False)
    for name, raw in payloads.items():
        persist(output_directory / name, raw)
    persist(output_directory / 'receipt.json', encoded(receipt))
    return {'provider_match_id': fixture.provider_match_id,
            'feature_snapshot_sha256': snapshot_digest,
            'task_statuses': {task: result['status'] for task, result in execution['tasks'].items()},
            'old_control_loader_calls': old_loader.calls,
            'receipt': str(output_directory / 'receipt.json')}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('score_directory', type=Path)
    parser.add_argument('completion_directory', type=Path)
    parser.add_argument('binding_directory', type=Path)
    parser.add_argument('output_directory', type=Path)
    args = parser.parse_args()
    sys.addaudithook(offline_guard)
    print(json.dumps(run(args.score_directory.resolve(), args.completion_directory.resolve(),
                         args.binding_directory.resolve(), args.output_directory.resolve()), indent=2))
