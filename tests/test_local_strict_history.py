"""Save and reopen a test-only record with the same output structure as the local executor."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from fyp_replay_api.controlled_models import digest, pin_result_association
from fyp_replay_api.development_history import build_document
from fyp_replay_api.development_history_db import HistoryError, PreviewStore
from fyp_replay_api.execution_processing import public_task
from fyp_replay_api.public_predictions import PublicPredictionService, PublicReadError
from fyp_replay_api.retained_model_control import build_retained_control
from fyp_replay_api.saved_shap_binding import TASKS, Unavailable, record_binding


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def document():
    # Reuse retained example probabilities in this isolated storage test. The model
    # lifecycle and actual strict snapshot are exercised by the administrator replay.
    old = json.loads((ROOT/'tests/fixtures/saved-prediction-560614.json').read_bytes())['document']
    completed = datetime.now(timezone.utc)
    started = completed - timedelta(seconds=1)
    cutoff = started - timedelta(minutes=1)
    kickoff = completed + timedelta(hours=2)
    fixture = dict(old['fixture'], kickoff_at_utc=kickoff.isoformat())
    input_data = old['input']
    names, values = input_data['feature_names'], input_data['feature_values']
    configuration = input_data['configuration_version']
    control = build_retained_control(ROOT/'development')
    pin = control.resolve(names, configuration)
    snapshot_sha = 'a'*64
    snapshot = SimpleNamespace(feature_names=names, feature_values=values, information_cutoff_utc=cutoff)
    declaration = SimpleNamespace(snapshot=snapshot, feature_snapshot_sha256=snapshot_sha,
                                  dataset_version=input_data['dataset_version'], configuration_version=configuration,
                                  evidence_mode='prospective_unverified')
    rows = deepcopy(old['preview']['tasks'])
    goals = rows['goals']['output']
    goals.update(matrix=[[0.25]], raw_matrix=[[0.25]])  # Distinguish the exact and display projections.
    artifacts, captures = {}, {}
    for task, version in pin['tasks'].items():
        binding = version['content']['binding']
        sha = binding['pipelines'][0]['artifact']['sha256']
        artifacts[task] = {'sha256':sha, 'loaded':True}
        captures[task] = dict(model_configuration_sha256=binding['configuration_sha256'],
                              model_version_id=binding['model_version_id'], model_id=binding['configuration_id'],
                              artifact_sha256=sha, output_sha256=digest(public_task(rows[task], task)),
                              calibration_link_verified=task=='ou')
    result = dict(pin_result_association(pin), started_at_utc=started.isoformat(), completed_at_utc=completed.isoformat(),
                  tasks=rows, loading=dict(artifacts=artifacts, ou_base_link_verified=True),
                  processing_capture=dict(tasks=captures))
    public = dict(execution_scope='local_strict_forecast', snapshot_checks_passed=True, input_cutoff_utc=cutoff.isoformat(),
                  started_at_utc=result['started_at_utc'], completed_at_utc=result['completed_at_utc'],
                  feature_snapshot_sha256=snapshot_sha, tasks={task:public_task(row,task) for task,row in rows.items()})
    job = dict(strict=True, state='complete', fixture=fixture, execution_id=str(uuid4()),
               revision='b'*64, version_pin=pin)
    return build_document(job, SimpleNamespace(declaration=declaration), public, result, completed)


def test_local_strict_storage_reuses_execution_id_and_reopens_identical_record(pg_database, document):
    first = PreviewStore(pg_database).save(document, lambda: None)
    reopened = PreviewStore(pg_database)
    duplicate = reopened.save(document, lambda: pytest.fail('Duplicate insert reached the commit hook'))
    record = reopened.detail(first['record_id'])
    assert first['state'] == 'saved' and duplicate['state'] == 'already_saved'
    assert duplicate['record_id'] == first['record_id']
    assert record['document'] == document and record['content_sha256'] == digest(document)
    for task in TASKS:
        binding = record_binding(record, task, 'c'*64)
        assert binding['saved_document_sha256'] == record['content_sha256']
        assert binding['feature_snapshot_sha256'] == document['input']['feature_snapshot_sha256']
        assert binding['execution_id'] == record['execution_id']
        assert binding['version_id'] == document['models'][task]['version_id']
    assert record['document']['local_strict_prediction']['complete_outputs']['goals']['matrix'] == [[0.25]]
    listing = reopened.listing(1,10)
    assert listing['total'] == 1
    assert listing['items'][0]['evidence_kind'] == 'local_strict_prediction'
    contradictory = deepcopy(document)
    contradictory['local_strict_prediction']['complete_outputs']['wdl']['probabilities'][0] = 0
    with pytest.raises(HistoryError) as error:
        reopened.save(contradictory, lambda: None)
    assert error.value.code == 'HISTORY_STRICT_RECORD_INVALID'


def test_guest_only_sees_explicitly_admitted_strict_record_after_restart(pg_database, document):
    from fyp_replay_api.development_history import HistoryService

    store = PreviewStore(pg_database)
    history = HistoryService(True, store)
    record_id = store.save(document, lambda: None)['record_id']
    service = PublicPredictionService(admission_store=store)
    assert service.listing(history)['items'] == []
    with pytest.raises(PublicReadError, match='PUBLIC_RECORD_NOT_FOUND'):
        service.detail(record_id, history)
    admission = service.allow_general_view(record_id, history)
    assert service.allow_general_view(record_id, history) == admission
    reopened = PreviewStore(pg_database)
    guest = PublicPredictionService(admission_store=reopened)
    reader = HistoryService(False, reopened, read_enabled=True)
    summary, = guest.listing(reader)['items']
    detail = guest.detail(record_id, reader)
    assert detail['snapshot_checks_passed'] is True
    assert summary['content_sha256'] == detail['content_sha256'] == digest(document)
    expected = document['preview']['tasks']['wdl']['output']
    assert detail['tasks']['wdl']['output'] == {key: expected[key] for key in ('labels', 'probabilities')}
    assert detail['record_id'] == record_id
    assert 'document' not in detail


@pytest.mark.parametrize('path,changed', [
    (('local_strict_prediction', 'input_cutoff_utc'), '2020-01-01T00:00:00Z'),
    (('local_strict_prediction', 'feature_snapshot_sha256'), 'd'*64),
    (('local_strict_prediction', 'snapshot_checks_passed'), False),
    (('models', 'ou', 'version_id'), 'other-version'),
    (('local_strict_prediction', 'complete_outputs', 'goals', 'expected_home_goals'), -1),
    (('preview', 'execution_id'), 'another-execution'),
    (('preview', 'fixture', 'kickoff_at_utc'), '2020-01-01T00:00:00Z'),
    (('evidence_kind',), 'selected_model_execution'),
])
def test_saved_shap_rejects_a_contradictory_strict_projection_even_with_a_resealed_digest(document, path, changed):
    value = document
    for key in path[:-1]:
        value = value[key]
    value[path[-1]] = changed
    record = dict(record_id=str(uuid4()), execution_id=document['execution_id'],
                  provider_match_id=document['fixture']['provider_match_id'], document=document,
                  content_sha256=digest(document), saved_at_utc=document['fixture']['kickoff_at_utc'])
    with pytest.raises(Unavailable, match='SAVED_RECORD_BINDING_MISMATCH'):
        record_binding(record, 'wdl', 'c'*64)
