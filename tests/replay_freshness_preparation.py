"""Replay normal preparation GET checks with retained and explicit test freshness evidence."""
import argparse
from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys
from unittest.mock import patch

from replay_completed_score_archive import CachedSchedule, RecordingReader, ROOT, encoded, persist, require, utc
from replay_model_preparation import NetworkAudit, file_hashes, read_json

from fastapi.testclient import TestClient
from epl_prediction.contracts import Observation
from fyp_replay_api.completed_score_archive import CompletedArchiveSource
from fyp_replay_api.freshness import (
    ACCEPTED_REVISION_RULE, ITEM_GROUPS, FreshnessEvidence, FreshnessItemEvidence, FreshnessRevision,
)
from fyp_replay_api.upcoming import UpcomingFixture
from fyp_replay_api.upcoming_main import create_app


class TestFreshnessSource:
    """Use real history with an explicitly authored callback for response tests."""
    def __init__(self, original, case):
        self.original = original
        self.case = case

    def __call__(self, fixture):
        return self.original(fixture)

    def freshness_evidence(self, fixture, snapshot):
        if self.case == 'missing-evidence':
            return None
        selected = set(snapshot.selected_revisions)
        items = []
        for name, group in ITEM_GROUPS.items():
            revisions = tuple(FreshnessRevision(receipt.reference, receipt.payload_sha256,
                receipt.observation, receipt.observation.usable_at) for receipt in snapshot.audit.receipts
                if receipt.reference in selected and receipt.reference.group == group)
            rule = ACCEPTED_REVISION_RULE if self.case == 'synthetic-pass' else None
            if name == 'scores' and self.case in ('score-before-cutoff', 'score-after-cutoff'):
                old = revisions[0]
                delta = -1 if self.case == 'score-before-cutoff' else 1
                at = snapshot.information_cutoff_utc + timedelta(microseconds=delta)
                receipt_id = old.reference.receipt_id + '-synthetic-score-correction'
                observation = Observation(old.observation.source_id, receipt_id, at, at)
                newer = FreshnessRevision(replace(old.reference, revision=old.reference.revision + 1,
                    receipt_id=receipt_id), 'a' * 64, observation, at)
                revisions = (*revisions, newer)
            items.append(FreshnessItemEvidence(name, revisions, True, rule))
        return FreshnessEvidence(snapshot_sha256=snapshot_digest(snapshot), items=tuple(items))


def snapshot_digest(snapshot):
    from epl_prediction.serialization import content_sha256
    return content_sha256(snapshot)


def request_case(schedule, source, network, expected_snapshot):
    app = create_app(schedule, strict_history_source=source)
    recorder = RecordingReader(app.state.preparation_service.evidence_reader)
    app.state.preparation_service.evidence_reader = recorder
    with ExitStack() as stack:
        def guard(target):
            return stack.enter_context(patch(target, side_effect=AssertionError(target)))

        inference = guard('fyp_replay_api.model_runtime.DiagnosticRuntime.run')
        predict = guard('fyp_replay_api.model_runtime.predict_task')
        deserialize = guard('fyp_replay_api.model_runtime.deserialize_captured')
        process = guard('subprocess.Popen')
        with TestClient(app) as client:
            response = client.get('/api/v1/upcoming-fixtures/560643/preparation')
        calls = dict(model_inference_calls=inference.call_count + predict.call_count,
            model_deserializations=deserialize.call_count, worker_launches=process.call_count,
            oddspapi_requests=network.oddspapi_requests, external_attempts=network.external_attempts)
    require(response.status_code == 200, 'FRESHNESS_PREPARATION_HTTP_FAILURE')
    require(not any(calls.values()), 'FRESHNESS_PREPARATION_SIDE_EFFECT_ATTEMPTED')
    body = response.json()
    require(recorder.evidence.declaration.feature_snapshot_sha256 == expected_snapshot,
            'FRESHNESS_REPLAY_CHANGED_SNAPSHOT')
    require(body['snapshot_checks_passed'] is True and body['predictions_available'] is False
            and body['inference_boundary'] == 'disabled', 'FRESHNESS_REPLAY_INPUT_BOUNDARY_CHANGED')
    require(body['checks']['source_authentication'] == {
        'status': 'unknown', 'reason_code': 'SOURCE_AUTHENTICATION_UNVERIFIED'},
        'FRESHNESS_REPLAY_AUTHENTICITY_CHANGED')
    require(body['checks']['model'] == {'status': 'passed', 'reason_code': 'MODEL_COMPATIBLE'},
            'FRESHNESS_REPLAY_MODEL_COMPATIBILITY_FAILED')
    require(set(body['freshness_items']) == set(ITEM_GROUPS), 'FRESHNESS_ITEM_SET_INVALID')
    return body, calls


def run(score, completion, bindings, output):
    expected_files = [output / f'freshness-{name}.json' for name in (
        'matched', 'synthetic-pass', 'score-before-cutoff', 'score-after-cutoff', 'missing-evidence', 'receipt')]
    require(output.is_dir() and not any(path.exists() for path in expected_files),
            'FRESHNESS_OUTPUT_DIRECTORY_OR_FILES_INVALID')
    accepted = output / 'accepted-schedules.json'
    require(accepted.is_file(), 'ACCEPTED_SCHEDULE_EXPORT_MISSING')
    started = datetime.now(timezone.utc)
    fixture = UpcomingFixture.model_validate_json(json.dumps(read_json(score / 'acceptance.json')['fixture']))
    previous = read_json(bindings / 'replay-receipt.json')['new_snapshot']
    cutoff = utc(previous['information_cutoff_utc'])
    schedule = CachedSchedule(fixture, lambda: cutoff)
    source = CompletedArchiveSource(score, completion, bindings, accepted_schedules=accepted)
    originals = file_hashes({'scores': score, 'completion': completion, 'bindings': bindings})
    accepted_sha = hashlib.sha256(accepted.read_bytes()).hexdigest()
    network = NetworkAudit()
    sys.addaudithook(network)
    responses, counters = {}, {}
    for name in ('matched', 'synthetic-pass', 'score-before-cutoff', 'score-after-cutoff', 'missing-evidence'):
        current = source if name == 'matched' else TestFreshnessSource(source, name)
        responses[name], counters[name] = request_case(schedule, current, network, previous['feature_snapshot_sha256'])

    matched = responses['matched']
    require(matched['checks']['freshness'] == {
        'status': 'unknown', 'reason_code': 'FRESHNESS_RULE_UNVERIFIED'},
        'RETAINED_FRESHNESS_MUST_PRESERVE_MISSING_RULE')
    require(not any(item['status'] == 'blocked' for item in matched['freshness_items'].values()),
            'RETAINED_FRESHNESS_FOUND_UNEXPECTED_SUPERSESSION')
    complete = responses['synthetic-pass']
    require(complete['checks']['freshness'] == {
        'status': 'passed', 'reason_code': 'FEATURE_FRESHNESS_PASSED'},
        'EXPLICIT_SYNTHETIC_FRESHNESS_RULE_DID_NOT_PASS')
    require(all(item['status'] == 'passed' for item in complete['freshness_items'].values()),
            'EXPLICIT_SYNTHETIC_FRESHNESS_ITEMS_DID_NOT_PASS')
    before = responses['score-before-cutoff']
    require(before['status'] == 'blocked' and before['checks']['freshness'] == {
        'status': 'blocked', 'reason_code': 'FRESHNESS_ACCEPTED_REVISION_OUTDATED'},
        'BEFORE_CUTOFF_CORRECTION_DID_NOT_BLOCK')
    require(before['freshness_items']['scores']['status'] == 'blocked', 'SCORE_CORRECTION_ITEM_NOT_BLOCKED')
    for name, reason in (('score-after-cutoff', 'FRESHNESS_RULE_UNVERIFIED'),
                         ('missing-evidence', 'FRESHNESS_ACCEPTED_REVISIONS_UNVERIFIED')):
        require(responses[name]['checks']['freshness'] == {
            'status': 'unknown', 'reason_code': reason},
            'AFTER_CUTOFF_OR_MISSING_EVIDENCE_WAS_PROMOTED')
    require(not any(item['status'] == 'blocked' for item in responses['score-after-cutoff']['freshness_items'].values()),
            'AFTER_CUTOFF_CORRECTION_REWROTE_OLD_CUTOFF')
    require(file_hashes({'scores': score, 'completion': completion, 'bindings': bindings}) == originals
            and hashlib.sha256(accepted.read_bytes()).hexdigest() == accepted_sha,
            'FRESHNESS_REPLAY_MUTATED_ARCHIVED_INPUT')
    receipt = dict(schema_version='strict-freshness-preparation-replay-v1', provider_match_id=560643,
        method='GET', path='/api/v1/upcoming-fixtures/560643/preparation', started_at_utc=started.isoformat(),
        completed_at_utc=datetime.now(timezone.utc).isoformat(), replay_cutoff_utc=cutoff.isoformat(),
        feature_snapshot_sha256=previous['feature_snapshot_sha256'], accepted_schedules_sha256=accepted_sha,
        checked_files_unchanged=len(originals) + 1, calls_by_case=counters,
        case_evidence={
            'matched': 'Retained original score, completion, coverage and accepted-schedule archive receipts.',
            'synthetic-pass': 'Explicitly authored complete accepted indexes and applicable revision rule for all five items.',
            'score-before-cutoff': 'Authored correction accepted one microsecond before the original snapshot cutoff.',
            'score-after-cutoff': 'Authored correction accepted one microsecond after the original snapshot cutoff.',
            'missing-evidence': 'No freshness evidence supplied.',
        }, archive_adapter_regressions='tests/test_archive_freshness.py',
        responses={name: hashlib.sha256(encoded(body)).hexdigest() for name, body in responses.items()})
    for name, body in responses.items():
        persist(output / f'freshness-{name}.json', encoded(body))
    persist(output / 'freshness-receipt.json', encoded(receipt))
    return receipt


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('score', 'completion', 'bindings', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.score.resolve(), args.completion.resolve(), args.bindings.resolve(),
                         args.output.resolve()), indent=2))
