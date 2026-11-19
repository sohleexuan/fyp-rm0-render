"""Metadata and byte checks for the retained model set, without numerical imports."""
import builtins
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest

from epl_prediction.contracts import (
    CoverageRevision, FixtureRevision, FixtureTimeline, HistorySnapshot, Observation, match_identity,
)
from epl_prediction.features import build_feature_snapshot
from epl_prediction.serialization import content_sha256
from fyp_replay_api.controlled_models import ControlledModelService, PinnedEvidence, VersionError
from fyp_replay_api.input_snapshot_contract import InputSnapshotDeclaration
from fyp_replay_api.model_compatibility import check_model_compatibility, unavailable_model_check
from fyp_replay_api.retained_model_control import build_retained_control


ROOT = Path(__file__).resolve().parents[1]
ORIGINAL = ROOT / 'fyp'


@pytest.fixture
def declaration():
    cutoff = datetime(2034, 8, 1, 12, tzinfo=timezone.utc)
    kickoff = cutoff + timedelta(days=3)
    observed = Observation('synthetic-schedule', 'synthetic-fixture', cutoff, cutoff)
    fixture = FixtureRevision(match_identity('2034/35', 'a', 'b'), 1, '2034/35', 'a', 'b',
        kickoff.date(), kickoff, 'scheduled', 'UTC', True, 'synthetic-utc', observed)
    coverage = CoverageRevision(1, '2034/35', kickoff.date(), (), True,
                               Observation('synthetic-coverage', 'synthetic-inventory', cutoff, cutoff))
    history = HistorySnapshot('synthetic-history', ('a', 'b'), (), (coverage,))
    snapshot = build_feature_snapshot(FixtureTimeline(fixture.fixture_id, (fixture,)), history,
                                      as_of_utc=cutoff)
    return InputSnapshotDeclaration('synthetic-snapshot', content_sha256(snapshot), snapshot,
        'synthetic-history', 'increment-1-v1', cutoff, cutoff, 'synthetic_test')


@pytest.fixture
def control():
    return build_retained_control(ROOT / 'development')


@pytest.fixture
def artifact_copy(tmp_path):
    destination = tmp_path / 'fyp'
    paths = [
        'reports/increment2-v1/published/selection_manifest-v1.json',
        'reports/increment2-v1/published/selection_review_freeze-v1.json',
        'config/experiments/feature_sets-v1.json',
        'src/epl_models/features.py',
        'src/epl_models/preprocessing.py',
        *[f'artifacts/increment2-v1/validation-selection-v1-review/{task}.joblib'
          for task in ('wdl', 'ou', 'goals')],
    ]
    for relative in paths:
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ORIGINAL / relative, target)
    return destination


def test_compatible_metadata_needs_no_numerical_import_or_execution(control, declaration, monkeypatch):
    original_import = builtins.__import__

    def metadata_import(name, *args, **kwargs):
        if name.split('.')[0] in {'numpy', 'pandas', 'scipy', 'sklearn', 'joblib', 'shap'}:
            raise AssertionError('Compatibility must remain metadata-only')
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, '__import__', metadata_import)
    result = check_model_compatibility(control, ORIGINAL, declaration)
    assert result.status == 'passed'
    assert result.reason_code == 'MODEL_COMPATIBLE'
    assert all(item == {'status': 'passed', 'reason_code': 'MODEL_COMPATIBLE'}
               for item in result.model_tasks.values())


def test_compatibility_reads_registry_once_and_supports_read_only_control(control, declaration):
    class SingleReadStore:
        calls = 0

        def read(self):
            self.calls += 1
            assert self.calls == 1, 'A second registry read could mix active versions'
            return control.store.read()

    store = SingleReadStore()
    read_only = ControlledModelService(control.catalogue, enabled=True, execution_authorized=False,
                                      store=store, evidence=control.evidence)
    result = check_model_compatibility(read_only, ORIGINAL, declaration)
    assert result.status == 'passed'
    assert store.calls == 1


@pytest.mark.parametrize('task', ('wdl', 'ou', 'goals'))
def test_corrupt_artifact_is_reported_only_for_its_task(control, declaration, artifact_copy, task):
    path = artifact_copy / f'artifacts/increment2-v1/validation-selection-v1-review/{task}.joblib'
    content = bytearray(path.read_bytes())
    content[-1] ^= 1
    path.write_bytes(content)
    result = check_model_compatibility(control, artifact_copy, declaration)
    assert result.status == 'blocked'
    assert result.reason_code == 'MODEL_ARTIFACT_DIGEST_MISMATCH'
    assert result.model_tasks[task] == {'status': 'blocked', 'reason_code': 'MODEL_ARTIFACT_DIGEST_MISMATCH'}
    assert all(value['status'] == 'passed' for name, value in result.model_tasks.items() if name != task)


def test_selected_version_missing_from_catalogue_keeps_other_tasks_reportable(control, declaration):
    versions = [version for version in control.versions() if version['task'] != 'ou']
    partial = ControlledModelService(lambda: versions, enabled=True, store=control.store,
                                     evidence=control.evidence)
    result = check_model_compatibility(partial, ORIGINAL, declaration)
    assert result.status == 'blocked'
    assert result.reason_code == 'MODEL_VERSION_MISSING'
    assert result.model_tasks['ou'] == {'status': 'blocked', 'reason_code': 'MODEL_VERSION_MISSING'}
    assert result.model_tasks['wdl']['status'] == result.model_tasks['goals']['status'] == 'passed'


def test_configuration_and_feature_order_failures_are_specific(control, declaration):
    configuration = replace(declaration, configuration_version='synthetic-other-configuration')
    result = check_model_compatibility(control, ORIGINAL, configuration)
    assert result.reason_code == 'MODEL_INPUT_CONFIGURATION_MISMATCH'
    assert all(value['status'] == 'blocked' for value in result.model_tasks.values())

    names = list(declaration.snapshot.feature_names)
    names[0], names[1] = names[1], names[0]
    reordered = replace(declaration, snapshot=replace(declaration.snapshot, feature_names=tuple(names)))
    result = check_model_compatibility(control, ORIGINAL, reordered)
    assert result.reason_code == 'MODEL_FEATURE_ORDER_MISMATCH'
    assert all(value['status'] == 'blocked' for value in result.model_tasks.values())


def test_identified_unqualified_versions_are_blocked(control, declaration):
    unqualified = ControlledModelService(control.catalogue, enabled=True, store=control.store,
                                         evidence=PinnedEvidence())
    result = check_model_compatibility(unqualified, ORIGINAL, declaration)
    assert result.status == 'blocked'
    assert result.reason_code == 'MODEL_VERSION_NOT_QUALIFIED'


def test_explicit_failure_takes_precedence_over_an_unknown_task(control, declaration):
    status = deepcopy(control.status())
    missing_id = status['active']['ou']['version_id']
    status['candidates'] = [item for item in status['candidates'] if item['version']['version_id'] != missing_id]
    status['active']['wdl']['content_sha256'] = '0' * 64
    result = check_model_compatibility(SimpleNamespace(status=lambda: status), ORIGINAL, declaration)
    assert result.status == 'blocked'
    assert result.reason_code == 'MODEL_VERSION_MISSING'
    assert result.model_tasks['wdl']['status'] == 'unknown'


def test_setup_failures_have_bounded_specific_reasons():
    missing = unavailable_model_check(VersionError('ELIGIBLE_ACTIVE_BINDING_MISSING'))
    assert (missing.status, missing.reason_code, missing.model_tasks) == (
        'blocked', 'MODEL_VERSION_MISSING', {})
    unavailable = unavailable_model_check(OSError('private path must not be returned'))
    assert (unavailable.status, unavailable.reason_code, unavailable.model_tasks) == (
        'unknown', 'MODEL_VERSION_UNVERIFIED', {})
    qualification = unavailable_model_check(VersionError('MODEL_APPLICATION_DECISION_UNVERIFIED'))
    assert (qualification.status, qualification.reason_code, qualification.model_tasks) == (
        'blocked', 'MODEL_VERSION_NOT_QUALIFIED', {})
