"""Exercise the genuine accepted inventory and a separate corrected ledger replay."""
from datetime import timedelta
import hashlib
import json
import os
from pathlib import Path
from unittest.mock import Mock

from fastapi.testclient import TestClient
import pytest

from fyp_replay_api.collected_history import CollectedHistorySource
from fyp_replay_api.development_preview import PreviewService
from fyp_replay_api.retained_model_control import build_retained_control
from fyp_replay_api.source_archive import _canonical, _utc
from fyp_replay_api.upcoming_main import create_app

from test_archive_freshness import correct_score


@pytest.fixture
def replay():
    path = os.environ.get('FYP_TEST_JOINT_PREPARATION')
    if not path:
        pytest.skip('Set FYP_TEST_JOINT_PREPARATION to the read-only cutoff export')
    joint = Path(path)
    reports = joint.parent
    cycle = reports/'strict-source-authentication-560643-20261118-01'
    cutoff = _utc(json.loads((cycle/'cutoff.json').read_bytes())['information_cutoff_utc'])
    return dict(
        cycle=cycle, cutoff=cutoff, archive=joint/'accepted-schedules.json',
        policy=reports/'strict-freshness-cycle-560643-20261118-01/policy',
        completion=(reports/'strict-completion-ledger-20261118-01/ledger.sqlite3',
                    reports/'strict-completion-bindings-20261118-01',
                    reports/'oddspapi-fixtures-20261118-01'),
    )


def prepare(replay, archive):
    source = CollectedHistorySource(replay['cycle'], accepted_schedules=archive,
                                    freshness_policy=replay['policy'], completion_archive=replay['completion'])
    schedule = source.offline_schedule(clock=lambda: replay['cutoff'])
    app = create_app(schedule, strict_history_source=source, strict_input_cutoff_utc=replay['cutoff'])
    with TestClient(app) as client:
        response = client.get('/api/v1/upcoming-fixtures/560643/preparation')
    assert response.status_code == 200
    body = response.json()
    assert body['snapshot_checks_passed'] and body['inference_boundary'] == 'disabled'
    assert _utc(body['strict_snapshot']['information_cutoff_utc']) == replay['cutoff']
    expected_sha = 'c248b5393078070f28ee4730f6914d2a2bbcf883262bbf4d6baf0e3e233a8e24'
    assert body['strict_snapshot']['feature_snapshot_sha256'] == expected_sha
    assert body['checks']['source_authentication']['status'] == 'passed'
    assert all(item['status'] == 'passed' for item in body['source_authentication_items'].values())
    return body


def test_complete_cutoff_export_composes_with_original_authenticated_snapshot(replay):
    body = prepare(replay, replay['archive'])
    assert body['status'] == 'passed' and len(body['checks']) == 13
    assert all(check['status'] == 'passed' for check in body['checks'].values())
    assert body['predictions_available'] is False
    assert body['checks']['freshness']['status'] == 'passed'
    assert len(body['freshness_items']) == 5
    assert all(item['status'] == item['policy_status'] == item['revision_status'] == 'passed'
               for item in body['freshness_items'].values())
    missing = prepare(replay, None)
    assert missing['status'] == 'incomplete'
    assert missing['checks']['freshness']['reason_code'] == 'FRESHNESS_SCHEDULE_EXPORT_INCOMPLETE'
    assert missing['freshness_items']['completion_times']['revision_status'] == 'passed'


def test_newly_accepted_score_correction_blocks_the_same_snapshot(replay, tmp_path):
    path = replay['archive']
    ledger = json.loads(path.read_bytes())
    receipt = json.loads(path.with_name('export-receipt.json').read_bytes())
    # A test-only corrected version is accepted after the selected inventory.
    correct_score(ledger, replay['cutoff'] - timedelta(microseconds=1))
    data = _canonical(ledger)
    receipt.update(export_sha256=hashlib.sha256(data).hexdigest(),
                   accepted_rows=[{k: v for k, v in row.items() if k != 'entry'} for row in ledger['snapshots']])
    export = tmp_path/path.name
    export.write_bytes(data)
    export.with_name('export-receipt.json').write_bytes(_canonical(receipt))
    body = prepare(replay, export)
    assert body['checks']['freshness']['status'] == 'blocked'
    assert body['freshness_items']['scores']['revision_reason_code'] == 'FRESHNESS_ACCEPTED_REVISION_OUTDATED'
    assert body['freshness_items']['completion_times']['revision_status'] == 'passed'


def test_execution_permission_is_independent_of_passed_preparation(replay):
    control = build_retained_control(Path(__file__).resolve().parents[1]/'development')
    control.execution_authorized = False
    source = CollectedHistorySource(replay['cycle'], accepted_schedules=replay['archive'],
                                    freshness_policy=replay['policy'], completion_archive=replay['completion'])
    schedule = source.offline_schedule(clock=lambda: replay['cutoff'])
    app = create_app(schedule, strict_history_source=source, strict_input_cutoff_utc=replay['cutoff'],
                     controlled_model_service=control)
    preparation = app.state.preparation_service
    assert preparation.inspect(560643).status == 'passed'
    runner = Mock()
    preview = PreviewService(app.state.upcoming_service, None, enabled=True, runner=runner,
                             model_control=control, strict_preflight=preparation.admit_local_strict)
    try:
        result = preview.generate(560643)
        assert result['state'] == 'blocked' and result['reason_code'] == 'CONTROLLED_EXECUTION_NOT_AUTHORIZED'
        assert not runner.mock_calls and not preview.executions
    finally:
        preview.close()
