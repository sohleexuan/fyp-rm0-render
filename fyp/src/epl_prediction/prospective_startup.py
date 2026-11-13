"""Closed startup stages; import performs no loading, acquisition or inference.

Retained artifact pins and fixed component locations are independent of requests.
Real execution remains unauthorized and its runtime hooks remain unverified.
Synthetic policies/types/loaders are trusted test code and can only
issue synthetic evidence. Private tickets are an ownership boundary, not a Python
sandbox. No historical acquisition approval is reused for prospective execution.
"""
from dataclasses import dataclass, field
import hashlib
import json
import math
import weakref

from .errors import PredictionError, require
from .prospective_adapter import BoundTaskExecutor
from .prospective_contracts import (ArtifactContainedStateReference, ArtifactReference,
                                    CALIBRATION_SELECTOR, C_FEATURES, CS_FEATURES,
                                    ExecutorResult, FittedCalibrationReference,
                                    FittedPipelineReference, PREPROCESSING_SELECTORS,
                                    SELECTED, TASKS, TaskBinding, TaskInput,
                                    validate_binding, validate_request)
from .serialization import content_sha256


# Exact retained authority: inputs.py::_SPECS/_METADATA, selection manifest and
# review freeze at selection commit f69a3f2cf4f6569765507dfba7ff9c2955443f49.
SELECTION_SHA256 = 'ab5965ecca7c2db7f4e807a76e7b412f7c0dc9ea0d40b91a882f08701f082973'
FREEZE_SHA256 = '6db030f610a8d20d5e3b7735c641be6f7287fcd24a9d7fd78ebaa1442fb5e275'
VERSIONS = (('python', '3.12.2'), ('numpy', '2.2.6'), ('pandas', '2.2.3'),
            ('scipy', '1.15.3'), ('scikit-learn', '1.7.2'), ('joblib', '1.5.2'),
            ('threadpoolctl', '3.6.0'))
LR_PARAMETERS = dict(C=.01, class_weight=None, max_iter=2000, penalty='l2',
                     random_state=42, solver='lbfgs', tol=1e-8)
GOAL_PARAMETERS = dict(alpha=1, fit_intercept=True, max_iter=2000, solver='lbfgs', tol=1e-8)
_SELECTED = dict(zip(TASKS, SELECTED))


@dataclass(frozen=True)
class ArtifactPin:
    task: str
    path: str
    sha256: str
    size: int


RETAINED_PINS = (
    ArtifactPin('wdl', 'artifacts/increment2-v1/validation-selection-v1-review/wdl.joblib',
        '9f649f2102727bf7ce6d3df7e79df2ea1e580e8c47abc240ac7dc67c87b274a2', 4772),
    ArtifactPin('goals', 'artifacts/increment2-v1/validation-selection-v1-review/goals.joblib',
        'e4b7ebc2e69931867a8bc6fefe1a06cf6b881098f2f15d55c1646bc3765ffca7', 6990),
    ArtifactPin('ou', 'artifacts/increment2-v1/validation-selection-v1-review/ou.joblib',
        '3b6de29f29c7ec74dbea7c2da5957f9e1b75061738ce0e3ba31c172e387ba7e9', 5245),
)
_ISSUED = {}


class _Ticket:
    def __post_init__(self):
        raise PredictionError('UNTRUSTED_STARTUP_BINDING')


def _issue(cls, **values):
    value = object.__new__(cls)
    for name, item in values.items():
        object.__setattr__(value, name, item)
    key = id(value)
    _ISSUED[key] = weakref.ref(value, lambda ref: _ISSUED.pop(key, None))
    return value


def _ticket(value, cls):
    ref = _ISSUED.get(id(value))
    require(type(value) is cls and ref is not None and ref() is value,
            'UNTRUSTED_STARTUP_BINDING')


@dataclass(frozen=True)
class StartupPolicy(_Ticket):
    manifest_bytes: bytes
    pins: tuple[ArtifactPin, ...]
    bindings: tuple | None
    evidence_mode: str
    digest_semantics: str | None
    execution_authorized: bool = False


@dataclass(frozen=True)
class CapturedArtifacts(_Ticket):
    policy: StartupPolicy
    buffers: tuple[tuple[str, bytes], ...]


@dataclass(frozen=True)
class LoadedArtifacts(_Ticket):
    captured: CapturedArtifacts
    graphs: dict


@dataclass(frozen=True)
class InspectionRuntime:
    """Trusted startup hooks, never request-supplied type names or validators.

    Concrete types/check_fitted adapt the existing structural rules. state_witness
    is a newly measured same-process mutation witness, not historical evidence.
    Synthetic state_digest semantics apply solely to generated fixture documents.
    """
    pipeline_type: type
    preprocessor_type: type
    scaler_type: type
    classifier_type: type
    goals_type: type
    calibration_type: type
    frozen_type: type
    check_fitted: object
    state_digest: object
    state_witness: object
    predict_classifier: object
    predict_goals: object
    versions: tuple
    digest_semantics: str = 'synthetic_fixture_state_v1'


@dataclass(frozen=True)
class InspectedArtifacts(_Ticket):
    loaded: LoadedArtifacts
    runtime: InspectionRuntime
    witness: object


@dataclass(frozen=True)
class PreparedStartup(_Ticket):
    inspected: InspectedArtifacts
    executors: tuple[BoundTaskExecutor, ...]
    artifact_verification: str
    fitted_verification: str
    input_authentication: str


@dataclass(frozen=True)
class StartupForecast:
    forecast: object
    artifact_verification: str
    fitted_verification: str
    input_authentication: str = field(init=False, default='not_established')
    completion_time_basis: str = field(init=False, default='injected_completion_clock')
    final_test_authorized: bool = field(init=False, default=False)


def _sha(raw):
    require(type(raw) is bytes, 'INVALID_ARTIFACT_BYTES')
    return hashlib.sha256(raw).hexdigest()


def _manifest(policy):
    _ticket(policy, StartupPolicy)
    return json.loads(policy.manifest_bytes)


def _check_manifest(manifest, pins):
    require(type(manifest) is dict and manifest.get('final_test_authorized') is False,
            'INVALID_STARTUP_MANIFEST')
    require(manifest.get('artifact_hashes') == {p.task: p.sha256 for p in pins},
            'ARTIFACT_BINDING_MISMATCH')
    selected = manifest.get('selected_components', {})
    require(type(selected) is dict and set(selected) == set(TASKS), 'MISSING_TASK_BINDING')
    require(all(type(manifest.get(name)) is dict and set(manifest[name]) == set(TASKS)
                for name in ('feature_columns', 'output_orders', 'preprocessing_metadata')),
            'INVALID_STARTUP_MANIFEST')
    for task in TASKS:
        raw = CS_FEATURES if task == 'goals' else C_FEATURES
        expected = dict(id=_SELECTED[task], family='poisson' if task == 'goals' else 'lr',
                        task=task, feature_set='CS' if task == 'goals' else 'C',
                        feature_count=len(raw), variant='sigmoid' if task == 'ou' else 'raw',
                        parameters=GOAL_PARAMETERS if task == 'goals' else LR_PARAMETERS)
        require(type(selected[task]) is dict
                and all(selected[task].get(k) == v for k, v in expected.items()),
                'INVALID_COMPONENT')
        require(manifest['feature_columns'][task] == list(raw)
                and manifest['output_orders'][task] ==
                (['home_goals', 'away_goals'] if task == 'goals' else [0, 1] if task == 'ou' else ['H', 'D', 'A']),
                'INVALID_FEATURE_MAPPING')


def _check_freeze(freeze, manifest, selection_sha256):
    require(type(freeze) is dict and freeze.get('artifact_hashes') == manifest['artifact_hashes']
            and freeze.get('selected_components') == _SELECTED
            and freeze.get('selection_manifest_sha256') == selection_sha256
            and freeze.get('final_test_authorized') is False, 'INVALID_STARTUP_MANIFEST')


def _contained_bindings(manifest, pins, selection_sha256, *, synthetic):
    """Build declarations from startup authority and fixed locations, never a request."""
    prefix = 'synthetic-retained' if synthetic else 'retained'
    version = prefix + '-validation-selection-v1-' + selection_sha256
    bindings = []
    for pin in pins:
        task = pin.task
        artifact = ArtifactReference(prefix + '-' + task, pin.sha256,
            prefix + '-selection-' + selection_sha256,
            'synthetic_test_double' if synthetic else 'external_reference')
        raw = CS_FEATURES if task == 'goals' else C_FEATURES
        component_ids = {'wdl': ('lr_wdl_C_raw',), 'ou': ('lr_ou_C_raw',),
                         'goals': ('poisson_goals_CS_raw/home_goals',
                                   'poisson_goals_CS_raw/away_goals')}[task]
        pipelines = tuple(FittedPipelineReference(component_id, prefix + '-' + component_id,
            artifact, prefix + '-preprocessing-' + component_id, None,
            'CS' if task == 'goals' else 'C', raw,
            raw + tuple(name + '__missing' for name in raw),
            fitted_state_binding=ArtifactContainedStateReference('artifact_contained', artifact,
                'preprocessing', PREPROCESSING_SELECTORS[component_id])) for component_id in component_ids)
        calibration = None
        if task == 'ou':
            base = pipelines[0]
            calibration = FittedCalibrationReference('lr_ou_C_sigmoid', base.component_id,
                base.pipeline_id, base.preprocessing_id, prefix + '-calibration-lr_ou_C_sigmoid',
                None, artifact, fitted_state_binding=ArtifactContainedStateReference(
                    'artifact_contained', artifact, 'calibration', CALIBRATION_SELECTOR))
        mapping = {'wdl': ((0, 'H'), (1, 'D'), (2, 'A')),
                   'ou': ((0, 'Under'), (1, 'Over')), 'goals': ()}[task]
        bindings.append(TaskBinding(task, _SELECTED[task],
            content_sha256(manifest['selected_components'][task]), version, pipelines, mapping, calibration))
    return tuple(bindings)


def retained_policy(selection_bytes, freeze_bytes):
    """Authenticate retained records and declare fixed state locations only.

    No historical component digest is invented. Execution authorization and real
    runtime acceptance are separate prerequisites and are not granted here.
    """
    require(_sha(selection_bytes) == SELECTION_SHA256 and _sha(freeze_bytes) == FREEZE_SHA256,
            'UNTRUSTED_RETAINED_EVIDENCE')
    manifest, freeze = json.loads(selection_bytes), json.loads(freeze_bytes)
    _check_manifest(manifest, RETAINED_PINS)
    _check_freeze(freeze, manifest, SELECTION_SHA256)
    return _issue(StartupPolicy, manifest_bytes=selection_bytes, pins=RETAINED_PINS,
                  bindings=_contained_bindings(manifest, RETAINED_PINS, SELECTION_SHA256, synthetic=False),
                  evidence_mode='prospective_unverified', digest_semantics=None,
                  execution_authorized=False)


def _check_synthetic_authority(manifest_bytes, artifact_pins):
    require(type(manifest_bytes) is bytes and _sha(manifest_bytes) != SELECTION_SHA256
            and type(artifact_pins) is tuple and len(artifact_pins) == 3
            and all(type(p) is ArtifactPin for p in artifact_pins)
            and tuple(p.task for p in artifact_pins) == TASKS, 'INVALID_SYNTHETIC_POLICY')
    for pin in artifact_pins:
        require(type(pin.sha256) is str and len(pin.sha256) == 64
                and all(c in '0123456789abcdef' for c in pin.sha256)
                and type(pin.size) is int and pin.size > 0
                and type(pin.path) is str and pin.path.startswith('synthetic-')
                and pin.sha256 not in {p.sha256 for p in RETAINED_PINS}, 'INVALID_SYNTHETIC_POLICY')
    manifest = json.loads(manifest_bytes)
    _check_manifest(manifest, artifact_pins)
    return manifest


def _check_policy_bindings(bindings, pins, evidence_mode):
    require(type(bindings) is tuple and tuple(b.task for b in bindings) == TASKS,
            'MISSING_TASK_BINDING')
    origin = 'synthetic_test_double' if evidence_mode == 'synthetic_test' else 'external_reference'
    for binding, pin in zip(bindings, pins):
        validate_binding(binding)
        require(all(p.artifact.origin == origin
                    and p.artifact.sha256 == pin.sha256 for p in binding.pipelines), 'EVIDENCE_MODE_MISMATCH')


def _needs_component_digest(bindings):
    return any(p.fitted_preprocessing_sha256 is not None for b in bindings for p in b.pipelines) or any(
        b.calibration is not None and b.calibration.fitted_calibration_sha256 is not None for b in bindings)


def synthetic_policy(manifest_bytes, bindings, artifact_pins):
    """Independently configured synthetic authority; public declarations cannot issue tickets."""
    _check_synthetic_authority(manifest_bytes, artifact_pins)
    _check_policy_bindings(bindings, artifact_pins, 'synthetic_test')
    return _issue(StartupPolicy, manifest_bytes=manifest_bytes, pins=artifact_pins,
                  bindings=bindings, evidence_mode='synthetic_test',
                  digest_semantics='synthetic_fixture_state_v1' if _needs_component_digest(bindings) else None,
                  execution_authorized=True)


def synthetic_retained_policy(selection_bytes, freeze_bytes, artifact_pins):
    """Generated retained-record doubles exercise fixed binding rules, with synthetic evidence only."""
    manifest = _check_synthetic_authority(selection_bytes, artifact_pins)
    require(type(freeze_bytes) is bytes and _sha(freeze_bytes) != FREEZE_SHA256,
            'INVALID_SYNTHETIC_POLICY')
    selection_sha256 = _sha(selection_bytes)
    _check_freeze(json.loads(freeze_bytes), manifest, selection_sha256)
    bindings = _contained_bindings(manifest, artifact_pins, selection_sha256, synthetic=True)
    _check_policy_bindings(bindings, artifact_pins, 'synthetic_test')
    return _issue(StartupPolicy, manifest_bytes=selection_bytes, pins=artifact_pins,
                  bindings=bindings, evidence_mode='synthetic_test', digest_semantics=None,
                  execution_authorized=True)


def authenticate_artifacts(policy, buffers):
    """Verify all independently pinned immutable buffers before any loader call."""
    _ticket(policy, StartupPolicy)
    require(type(buffers) is dict and set(buffers) == set(TASKS), 'MISSING_ARTIFACT')
    captured = []
    for pin in policy.pins:
        raw = buffers[pin.task]
        require(type(raw) is bytes and len(raw) == pin.size and _sha(raw) == pin.sha256,
                'ARTIFACT_DIGEST_MISMATCH')
        captured.append((pin.task, raw))
    return _issue(CapturedArtifacts, policy=policy, buffers=tuple(captured))


def load_authenticated(captured, *, loader):
    """Load the exact authenticated buffers, never a path or an unchecked reread."""
    _ticket(captured, CapturedArtifacts)
    policy = captured.policy
    _ticket(policy, StartupPolicy)
    require(policy.execution_authorized is True, 'PROSPECTIVE_STARTUP_NOT_AUTHORIZED')
    _check_policy_bindings(policy.bindings, policy.pins, policy.evidence_mode)
    require(callable(loader), 'MISSING_LOADER')
    graphs = {}
    for task, raw in captured.buffers:
        pin = next(p for p in policy.pins if p.task == task)
        require(len(raw) == pin.size and _sha(raw) == pin.sha256, 'ARTIFACT_DIGEST_MISMATCH')
        try:
            graphs[task] = loader(raw)
        except Exception:
            raise PredictionError('ARTIFACT_LOAD_FAILURE', component_id=_SELECTED[task]) from None
    return _issue(LoadedArtifacts, captured=captured, graphs=graphs)


def _values(value):
    return value.tolist() if hasattr(value, 'tolist') else value


def _vector(value, size, *, numeric=False):
    values = _values(value)
    require(type(values) in (list, tuple) and len(values) == size, 'INVALID_PREPROCESSOR')
    if numeric:
        require(all(type(v) in (int, float) and math.isfinite(v) for v in values), 'INVALID_PREPROCESSOR')
    return tuple(values)


def _classes(model, task):
    values = _values(model.classes_)
    require(type(values) in (list, tuple) and all(type(v) is int for v in values)
            and len(values) == (3 if task == 'wdl' else 2)
            and set(values) == set(range(len(values))), 'INVALID_CLASSES')
    return tuple(values)


def _contained_component(artifact, selector):
    """Resolve only the enumerated graph locations; no expression or generic traversal."""
    if selector == PREPROCESSING_SELECTORS['lr_wdl_C_raw']:
        return artifact['model'].named_steps['preprocess']
    if selector == PREPROCESSING_SELECTORS['poisson_goals_CS_raw/home_goals']:
        return artifact['models']['home_goals'].named_steps['preprocess']
    if selector == PREPROCESSING_SELECTORS['poisson_goals_CS_raw/away_goals']:
        return artifact['models']['away_goals'].named_steps['preprocess']
    if selector == PREPROCESSING_SELECTORS['lr_ou_C_raw']:
        return artifact['base_pipeline'].named_steps['preprocess']
    if selector == CALIBRATION_SELECTOR:
        return artifact['model']
    raise PredictionError('FITTED_STATE_BINDING_MISMATCH')


def _check_state_binding(reference, component, kind, artifact, captured, task, runtime):
    digest = (reference.fitted_preprocessing_sha256 if kind == 'preprocessing'
              else reference.fitted_calibration_sha256)
    if digest is not None:
        require(runtime.state_digest(component, kind) == digest, 'FITTED_STATE_BINDING_MISMATCH')
        return
    state = reference.fitted_state_binding
    pin = next(pin for pin in captured.policy.pins if pin.task == task)
    raw = dict(captured.buffers)[task]
    require(type(state) is ArtifactContainedStateReference
            and state.binding_kind == 'artifact_contained'
            and state.component_kind == kind and state.parent_artifact == reference.artifact
            and state.parent_artifact.sha256 == pin.sha256
            and len(raw) == pin.size and _sha(raw) == pin.sha256
            and _contained_component(artifact, state.selector) is component,
            'FITTED_STATE_BINDING_MISMATCH')


def _pipeline(pipeline, reference, record, parameters, runtime, task, artifact, captured):
    raw, transformed = reference.raw_features, reference.transformed_features
    require(type(pipeline) is runtime.pipeline_type
            and tuple(name for name, _ in pipeline.steps) == ('preprocess', 'estimator')
            and pipeline.memory is None, 'INVALID_COMPONENT')
    prep, estimator = pipeline.named_steps['preprocess'], pipeline.named_steps['estimator']
    require(pipeline.steps[0][1] is prep and pipeline.steps[1][1] is estimator,
            'INVALID_COMPONENT')
    require(type(prep) is runtime.preprocessor_type and prep.feature_set == reference.feature_set
            and prep.scale is True, 'INVALID_PREPROCESSOR')
    runtime.check_fitted(prep, ('medians_', 'scaler_', 'feature_names_in_',
                               'fit_rows_', 'fallback_columns_'))
    require(_vector(prep.feature_names_in_, len(raw)) == raw
            and prep.n_features_in_ == len(raw)
            and tuple(_values(prep.get_feature_names_out())) == transformed
            and type(prep.fit_rows_) is int and prep.fit_rows_ > 0
            and len(set(prep.fallback_columns_)) == len(prep.fallback_columns_)
            and set(prep.fallback_columns_) <= set(raw), 'INVALID_PREPROCESSOR')
    _vector(prep.medians_, len(raw), numeric=True)
    scaler = prep.scaler_
    require(type(scaler) is runtime.scaler_type and scaler.n_features_in_ == len(raw)
            and scaler.with_mean is True and scaler.with_std is True, 'INVALID_PREPROCESSOR')
    _vector(scaler.mean_, len(raw), numeric=True)
    require(all(v > 0 for v in _vector(scaler.scale_, len(raw), numeric=True)), 'INVALID_PREPROCESSOR')
    require(prep.summary() == record, 'PREPROCESSING_SUMMARY_MISMATCH')
    _check_state_binding(reference, prep, 'preprocessing', artifact, captured, task, runtime)
    require(type(estimator) is (runtime.goals_type if task == 'goals' else runtime.classifier_type)
            and all(estimator.get_params()[k] == v for k, v in parameters.items()), 'INVALID_COMPONENT')
    runtime.check_fitted(estimator)
    require(estimator.n_features_in_ == len(transformed)
            and callable(getattr(estimator, 'predict' if task == 'goals' else 'predict_proba', None)),
            'INVALID_COMPONENT')
    if task != 'goals':
        require(_classes(pipeline, task) == _classes(estimator, task), 'INVALID_CLASSES')


def _calibration(model, base, reference, runtime, artifact, captured):
    require(type(model) is runtime.calibration_type and model.method == 'sigmoid'
            and model.ensemble is False and model.n_jobs == 1
            and type(model.estimator) is runtime.frozen_type and model.estimator.estimator is base
            and len(model.calibrated_classifiers_) == 1, 'INVALID_CALIBRATION')
    fitted = model.calibrated_classifiers_[0]
    require(fitted.estimator is model.estimator and fitted.method == 'sigmoid'
            and tuple(_values(fitted.classes)) == _classes(model, 'ou')
            and set(_classes(base, 'ou')) == set(_classes(model, 'ou'))
            and len(fitted.calibrators) == 1, 'INVALID_CALIBRATION')
    calibrator = fitted.calibrators[0]
    values = (v.item() if hasattr(v, 'item') else v for v in (calibrator.a_, calibrator.b_))
    require(all(type(v) in (float, int) and math.isfinite(v) for v in values),
            'INVALID_CALIBRATION')
    runtime.check_fitted(model, ('calibrated_classifiers_', 'classes_'))
    require(callable(model.predict_proba), 'INVALID_CALIBRATION')
    _check_state_binding(reference, model, 'calibration', artifact, captured, 'ou', runtime)


def inspect_fitted(loaded, runtime):
    """Inspect actual graphs using retained summaries and trusted concrete types.

    These rules follow inputs.py::_check_artifact and bundle.py fitted checks.
    Artifact-contained references verify parent bytes and object identity at fixed
    locations; the digest route still verifies its declared component semantics.
    Real use remains unauthorized; synthetic types/version declarations establish
    no acceptance of the installed real runtime.
    """
    _ticket(loaded, LoadedArtifacts)
    _ticket(loaded.captured, CapturedArtifacts)
    policy = loaded.captured.policy
    _ticket(policy, StartupPolicy)
    require(policy.execution_authorized is True, 'PROSPECTIVE_STARTUP_NOT_AUTHORIZED')
    _check_policy_bindings(policy.bindings, policy.pins, policy.evidence_mode)
    require(type(runtime) is InspectionRuntime and runtime.versions == VERSIONS, 'DEPENDENCY_MISMATCH')
    require(all(isinstance(t, type) for t in (runtime.pipeline_type, runtime.preprocessor_type,
            runtime.scaler_type, runtime.classifier_type, runtime.goals_type, runtime.calibration_type,
            runtime.frozen_type)), 'MISSING_FITTED_VERIFIER')
    require(all(callable(hook) for hook in (runtime.check_fitted,
            runtime.state_witness, runtime.predict_classifier, runtime.predict_goals)),
            'MISSING_FITTED_VERIFIER')
    if _needs_component_digest(policy.bindings):
        require(callable(runtime.state_digest) and policy.digest_semantics is not None
                and runtime.digest_semantics == policy.digest_semantics, 'MISSING_FITTED_VERIFIER')
    manifest = _manifest(policy)
    try:
        witness = runtime.state_witness(loaded.graphs)
        require(set(loaded.graphs) == set(TASKS), 'MISSING_ARTIFACT')
        for binding in policy.bindings:
            task, artifact = binding.task, loaded.graphs[binding.task]
            require(type(artifact) is dict, 'INVALID_COMPONENT')
            candidate, selected = artifact['candidate'], manifest['selected_components'][task]
            require(candidate['id'] + '_' + artifact['variant'] == binding.configuration_id
                    and all(candidate[k] == selected[k] for k in
                            ('family', 'task', 'feature_set', 'parameters', 'feature_count'))
                    and artifact['kind'] == ('goals' if task == 'goals' else 'classifier'), 'INVALID_COMPONENT')
            require(artifact['feature_columns'] == manifest['feature_columns'][task]
                    and artifact['output_order'] == manifest['output_orders'][task], 'INVALID_FEATURE_MAPPING')
            pipelines = artifact['models'] if task == 'goals' else {
                task: artifact['base_pipeline'] if task == 'ou' else artifact['model']}
            names = ('home_goals', 'away_goals') if task == 'goals' else (task,)
            require(set(pipelines) == set(names), 'INVALID_COMPONENT')
            if task == 'goals':
                require(pipelines['home_goals'] is not pipelines['away_goals']
                        and pipelines['home_goals'].named_steps['preprocess'] is not
                        pipelines['away_goals'].named_steps['preprocess'], 'INVALID_COMPONENT')
            for name, reference in zip(names, binding.pipelines):
                _pipeline(pipelines[name], reference, manifest['preprocessing_metadata'][task][name],
                          selected['parameters'], runtime, task, artifact, loaded.captured)
            if task == 'ou':
                _calibration(artifact['model'], artifact['base_pipeline'], binding.calibration,
                             runtime, artifact, loaded.captured)
        require(runtime.state_witness(loaded.graphs) == witness, 'ARTIFACT_STATE_MUTATION')
    except PredictionError:
        raise
    except Exception:
        raise PredictionError('FITTED_INSPECTION_FAILURE') from None
    return _issue(InspectedArtifacts, loaded=loaded, runtime=runtime, witness=witness)


def construct_executors(inspected):
    """Construct callables only from inspected graphs; there is no fallback."""
    _ticket(inspected, InspectedArtifacts)
    loaded, runtime = inspected.loaded, inspected.runtime
    policy = loaded.captured.policy
    _ticket(policy, StartupPolicy)
    require(policy.execution_authorized is True, 'PROSPECTIVE_STARTUP_NOT_AUTHORIZED')
    _check_policy_bindings(policy.bindings, policy.pins, policy.evidence_mode)
    require(runtime.state_witness(loaded.graphs) == inspected.witness, 'ARTIFACT_STATE_MUTATION')

    def bind(binding):
        def execute(task_input):
            require(type(task_input) is TaskInput and task_input.binding == binding, 'EXECUTOR_BINDING_MISMATCH')
            task_input.__post_init__()
            require(runtime.state_witness(loaded.graphs) == inspected.witness, 'ARTIFACT_STATE_MUTATION')
            artifact = loaded.graphs[binding.task]
            try:
                if binding.task == 'goals':
                    output = runtime.predict_goals(artifact['models']['home_goals'],
                                                   artifact['models']['away_goals'], task_input)
                else:
                    output = runtime.predict_classifier(artifact['model'], task_input)
            finally:
                require(runtime.state_witness(loaded.graphs) == inspected.witness, 'ARTIFACT_STATE_MUTATION')
            return ExecutorResult(binding, task_input.feature_snapshot_sha256, policy.evidence_mode, output)
        return BoundTaskExecutor(binding, execute)

    synthetic = policy.evidence_mode == 'synthetic_test'
    return _issue(PreparedStartup, inspected=inspected,
                  executors=tuple(bind(binding) for binding in policy.bindings),
                  artifact_verification=('synthetic_captured_bytes_verified' if synthetic
                                         else 'retained_captured_bytes_verified'),
                  fitted_verification=('synthetic_state_verified' if synthetic
                                       else 'artifact_contained_state_verified'),
                  input_authentication='not_established')


def forecast_with_startup(request, prepared, *, clock):
    """Combine the issued startup set and completion orchestration, without I/O."""
    from .prospective_execution import execute_to_completion
    _ticket(prepared, PreparedStartup)
    validate_request(request)
    policy = prepared.inspected.loaded.captured.policy
    require(request.task_bindings == policy.bindings
            and request.selection_manifest_sha256 == _sha(policy.manifest_bytes), 'STARTUP_BINDING_MISMATCH')
    require(request.evidence_mode == policy.evidence_mode, 'EVIDENCE_MODE_MISMATCH')
    forecast = execute_to_completion(request, prepared.executors, clock=clock)
    return StartupForecast(forecast, prepared.artifact_verification, prepared.fitted_verification)


def start_retained(selection_bytes, freeze_bytes, buffers):
    """Authenticate retained inputs, then fail before loading: execution is unauthorized.

    Fixed fitted-state declarations are complete. Separately authorized prospective
    execution, trusted real hooks/code and measured dependency acceptance are still
    required. The historical acquisition approval is insufficient.
    """
    captured = authenticate_artifacts(retained_policy(selection_bytes, freeze_bytes), buffers)
    require(captured.policy.execution_authorized is True, 'PROSPECTIVE_STARTUP_NOT_AUTHORIZED')
    raise PredictionError('PROSPECTIVE_STARTUP_NOT_AUTHORIZED')
