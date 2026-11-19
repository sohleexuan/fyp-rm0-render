"""Read active model metadata and artifact bytes for preparation compatibility."""
from dataclasses import dataclass
import hashlib

from epl_prediction.prospective_contracts import SNAPSHOT_FEATURES

from .controlled_models import (
    TASKS, VersionError, binding_document, binding_reasons, digest,
    execution_pin_from_events,
)
from .input_snapshot_contract import InputSnapshotDeclaration
from .model_runtime import RuntimeFailure, capture_selected


@dataclass(frozen=True)
class ModelCompatibilityResult:
    status: str
    reason_code: str
    model_tasks: dict[str, dict[str, str]]


def _result(tasks):
    failure = next((tasks[task] for task in TASKS if tasks[task]['status'] == 'blocked'), None)
    if failure is None:
        failure = next((tasks[task] for task in TASKS if tasks[task]['status'] != 'passed'), None)
    if failure is None:
        return ModelCompatibilityResult('passed', 'MODEL_COMPATIBLE', tasks)
    return ModelCompatibilityResult(failure['status'], failure['reason_code'], tasks)


def _all_tasks(status, reason):
    return _result({task: {'status': status, 'reason_code': reason} for task in TASKS})


def unavailable_model_check(error):
    """Bounded setup failure for a control that could not be constructed."""
    if isinstance(error, VersionError) and error.code in (
        'VERSION_NOT_KNOWN', 'ELIGIBLE_ACTIVE_BINDING_MISSING', 'MODEL_VERSION_MISSING',
    ):
        return ModelCompatibilityResult('blocked', 'MODEL_VERSION_MISSING', {})
    if isinstance(error, VersionError) and error.code in (
        'VERSION_NOT_QUALIFIED', 'ACTIVE_BINDING_NO_LONGER_QUALIFIED',
        'MODEL_APPLICATION_DECISION_UNVERIFIED',
    ):
        return ModelCompatibilityResult('blocked', 'MODEL_VERSION_NOT_QUALIFIED', {})
    if isinstance(error, FileNotFoundError):
        if str(error.filename).endswith('.joblib'):
            return ModelCompatibilityResult('blocked', 'MODEL_ARTIFACT_UNAVAILABLE', {})
        return ModelCompatibilityResult('unknown', 'MODEL_VERSION_UNVERIFIED', {})
    return ModelCompatibilityResult('unknown', 'MODEL_VERSION_UNVERIFIED', {})


def _task_compatibility(root, declaration, task, version):
    from epl_prediction.prospective_startup import RETAINED_PINS, SELECTION_SHA256, _contained_bindings

    content = version['content']
    if 'training' in content:
        return {'status': 'unknown', 'reason_code': 'MODEL_VERSION_UNVERIFIED'}
    binding = content['binding']
    configuration = content['feature_configuration']
    if declaration.configuration_version != configuration['input_configuration_version']:
        return {'status': 'blocked', 'reason_code': 'MODEL_INPUT_CONFIGURATION_MISMATCH'}
    columns = configuration['raw_features']
    names = declaration.snapshot.feature_names
    selected = tuple(name for name in names if name in columns)
    expected = tuple(name for name in SNAPSHOT_FEATURES if name in columns)
    if (len(names) != len(set(names)) or not set(columns) <= set(names)
            or selected != expected):
        return {'status': 'blocked', 'reason_code': 'MODEL_FEATURE_ORDER_MISMATCH'}
    try:
        manifest, buffers = capture_selected(root, tasks={task})
    except FileNotFoundError as error:
        if str(error.filename).endswith('.joblib'):
            return {'status': 'blocked', 'reason_code': 'MODEL_ARTIFACT_UNAVAILABLE'}
        return {'status': 'unknown', 'reason_code': 'MODEL_VERSION_UNVERIFIED'}
    except OSError:
        return {'status': 'blocked', 'reason_code': 'MODEL_ARTIFACT_UNAVAILABLE'}
    except RuntimeFailure as error:
        reason = ('MODEL_ARTIFACT_DIGEST_MISMATCH' if str(error) == 'ARTIFACT_DIGEST_MISMATCH'
                  else 'MODEL_VERSION_UNVERIFIED')
        return {'status': 'blocked' if reason == 'MODEL_ARTIFACT_DIGEST_MISMATCH' else 'unknown',
                'reason_code': reason}
    if columns != manifest['feature_columns'][task]:
        return {'status': 'blocked', 'reason_code': 'MODEL_FEATURE_ORDER_MISMATCH'}
    artifact_sha256 = hashlib.sha256(buffers[task]).hexdigest()
    if any(pipeline['artifact']['sha256'] != artifact_sha256 for pipeline in binding['pipelines']):
        return {'status': 'blocked', 'reason_code': 'MODEL_ARTIFACT_DIGEST_MISMATCH'}
    expected_binding = _contained_bindings(
        manifest, tuple(pin for pin in RETAINED_PINS if pin.task == task),
        SELECTION_SHA256, synthetic=False,
    )[0]
    hashes = manifest['provenance']['source_and_config_hashes']
    if (binding != binding_document(expected_binding)
            or content['selection_manifest_sha256'] != SELECTION_SHA256
            or configuration['sha256'] != hashes['config/experiments/feature_sets-v1.json']
            or configuration['preprocessing_source_sha256'] != hashes['src/epl_models/preprocessing.py']
            or configuration['preprocessing_metadata_sha256'] != digest(manifest['preprocessing_metadata'][task])):
        return {'status': 'unknown', 'reason_code': 'MODEL_VERSION_UNVERIFIED'}
    return {'status': 'passed', 'reason_code': 'MODEL_COMPATIBLE'}


def check_model_compatibility(control, artifact_root, declaration):
    """Check the captured active versions against ordered input and original bytes.

    The existing status and pin validators own registry and approval validation.
    Artifact capture authenticates fixed metadata and bytes without deserializing.
    """
    if type(declaration) is not InputSnapshotDeclaration:
        return _all_tasks('unknown', 'MODEL_INPUT_UNAVAILABLE')
    if control is None:
        return _all_tasks('unknown', 'MODEL_VERSION_UNVERIFIED')
    try:
        status = control.status()
        if not status['registry_configured']:
            return _all_tasks('blocked', 'MODEL_VERSION_MISSING')
        catalogue = {item['version']['version_id']: item['version'] for item in status['candidates']}
        tasks = {}
        versions = {}
        for task in TASKS:
            active = status['active'][task]
            version = catalogue.get(active['version_id']) if active is not None else None
            if version is None:
                tasks[task] = {'status': 'blocked', 'reason_code': 'MODEL_VERSION_MISSING'}
            elif not active['qualification_current']:
                tasks[task] = {'status': 'blocked', 'reason_code': 'MODEL_VERSION_NOT_QUALIFIED'}
            elif (version['task'] != task or version['content_sha256'] != active['content_sha256']
                  or binding_reasons(version)):
                tasks[task] = {'status': 'unknown', 'reason_code': 'MODEL_VERSION_UNVERIFIED'}
            else:
                versions[task] = version
        if len(versions) == len(TASKS):
            # Status already assessed these exact events and their qualifications.
            # Restore chronological order without rereading the mutable registry.
            state = {'revision': status['revision'],
                     'events': sorted(status['events'], key=lambda event: event['sequence'])}
            pin = execution_pin_from_events(state)
            if (pin['registry_revision'] != status['revision']
                    or any(pin['tasks'][task] != versions[task] for task in TASKS)):
                return _all_tasks('unknown', 'MODEL_VERSION_UNVERIFIED')
        for task, version in versions.items():
            tasks[task] = _task_compatibility(artifact_root, declaration, task, version)
        return _result(tasks)
    except VersionError as error:
        if error.code in ('VERSION_NOT_KNOWN', 'ELIGIBLE_ACTIVE_BINDING_MISSING'):
            return _all_tasks('blocked', 'MODEL_VERSION_MISSING')
        return _all_tasks('unknown', 'MODEL_VERSION_UNVERIFIED')
    except (AttributeError, KeyError, TypeError, ValueError, OSError):
        return _all_tasks('unknown', 'MODEL_VERSION_UNVERIFIED')
