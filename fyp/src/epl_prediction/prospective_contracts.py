"""Resource-free prospective declarations; references do not authenticate artifacts.

These contracts validate schema, temporal and receipt-reference consistency. They
do not reacquire source payloads, recompute historical features, or approve real
dispatch. The existing historical and synthetic inference contracts are separate.
"""
from dataclasses import dataclass, field, replace
from datetime import date, datetime
import math
import re
from types import MappingProxyType

from epl_pipeline.features import CORE_COLUMNS, EXPERIMENTAL_COLUMNS, QUALITY

from .contracts import (AuditEnvelope, FeatureError, FeatureSnapshot, FixtureRevision,
                        MatchIdentity, Observation, Receipt, RevisionRef, instant,
                        match_identity, team, text)
from .errors import PredictionError, require
from .serialization import content_sha256


C_FEATURES = tuple(CORE_COLUMNS)
CS_FEATURES = C_FEATURES + ('home_shots_avg_5', 'away_shots_avg_5',
                          'home_shots_on_target_avg_5', 'away_shots_on_target_avg_5')
SNAPSHOT_FEATURES = C_FEATURES + tuple(EXPERIMENTAL_COLUMNS)
TASKS = ('wdl', 'goals', 'ou')
SELECTED = ('lr_wdl_C_raw', 'poisson_goals_CS_raw', 'lr_ou_C_sigmoid')
FEATURE_SCHEMA = 'prospective-feature-snapshot-v1'
FEATURE_POLICY = 'prior-date-receipt-cutoff-v1'
EVIDENCE_MODES = ('synthetic_test', 'prospective_unverified')


def _text(value, code):
    require(type(value) is str and bool(value.strip())
            and not any(ord(c) < 32 for c in value), code)


def _digest(value, code):
    require(type(value) is str and re.fullmatch('[0-9a-f]{64}', value) is not None, code)


def _number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except (OverflowError, TypeError):
        return False


def _utc(value, code):
    try:
        return instant(value)
    except (FeatureError, ValueError, TypeError, OverflowError):
        raise PredictionError(code) from None


@dataclass(frozen=True)
class ArtifactReference:
    reference_id: str
    sha256: str
    provenance_reference: str
    origin: str  # synthetic_test_double or external_reference; neither is a seal

    def __post_init__(self):
        for value in (self.reference_id, self.provenance_reference):
            _text(value, 'INVALID_ARTIFACT_REFERENCE')
        _digest(self.sha256, 'INVALID_ARTIFACT_REFERENCE')
        require(self.origin in ('synthetic_test_double', 'external_reference'),
                'INVALID_ARTIFACT_REFERENCE')
        if self.origin == 'synthetic_test_double':
            require(self.reference_id.startswith('synthetic-')
                    and self.provenance_reference.startswith('synthetic-'),
                    'INVALID_ARTIFACT_REFERENCE')


@dataclass(frozen=True)
class GraphSelectorStep:
    """One fixed dictionary key or named attribute; never an expression."""
    kind: str
    name: str

    def __post_init__(self):
        names = {'key': ('model', 'models', 'home_goals', 'away_goals',
                         'preprocess', 'base_pipeline'),
                 'attribute': ('named_steps',)}
        require(type(self.kind) is str and self.kind in names
                and type(self.name) is str and self.name in names[self.kind],
                'INVALID_FITTED_STATE_BINDING')


PREPROCESSING_SELECTORS = MappingProxyType({
    'lr_wdl_C_raw': (GraphSelectorStep('key', 'model'),
                     GraphSelectorStep('attribute', 'named_steps'),
                     GraphSelectorStep('key', 'preprocess')),
    'poisson_goals_CS_raw/home_goals': (GraphSelectorStep('key', 'models'),
                                      GraphSelectorStep('key', 'home_goals'),
                                      GraphSelectorStep('attribute', 'named_steps'),
                                      GraphSelectorStep('key', 'preprocess')),
    'poisson_goals_CS_raw/away_goals': (GraphSelectorStep('key', 'models'),
                                      GraphSelectorStep('key', 'away_goals'),
                                      GraphSelectorStep('attribute', 'named_steps'),
                                      GraphSelectorStep('key', 'preprocess')),
    'lr_ou_C_raw': (GraphSelectorStep('key', 'base_pipeline'),
                    GraphSelectorStep('attribute', 'named_steps'),
                    GraphSelectorStep('key', 'preprocess')),
})
CALIBRATION_SELECTOR = (GraphSelectorStep('key', 'model'),)


@dataclass(frozen=True)
class ArtifactContainedStateReference:
    """Declare a fixed fitted-state location within a parent artifact.

    The declaration supplies no authentication authority. Trusted startup must
    authenticate the parent's immutable bytes and inspect the actual loaded
    graph at this location; no individual component digest is asserted here.
    """
    binding_kind: str
    parent_artifact: ArtifactReference
    component_kind: str
    selector: tuple[GraphSelectorStep, ...]

    def __post_init__(self):
        code = 'INVALID_FITTED_STATE_BINDING'
        require(type(self.binding_kind) is str and self.binding_kind == 'artifact_contained'
                and type(self.parent_artifact) is ArtifactReference
                and type(self.component_kind) is str
                and self.component_kind in ('preprocessing', 'calibration')
                and type(self.selector) is tuple
                and all(type(step) is GraphSelectorStep for step in self.selector), code)
        self.parent_artifact.__post_init__()
        for step in self.selector:
            step.__post_init__()
        allowed = tuple(PREPROCESSING_SELECTORS.values()) if self.component_kind == 'preprocessing' else (
            CALIBRATION_SELECTOR,)
        require(self.selector in allowed, code)


def _validate_fitted_state_route(digest, binding, artifact, component_kind, selector, code):
    if binding is None:
        _digest(digest, code)
        return
    require(digest is None and type(binding) is ArtifactContainedStateReference, code)
    try:
        binding.__post_init__()
    except PredictionError:
        raise PredictionError(code) from None
    require(binding.parent_artifact == artifact and binding.component_kind == component_kind
            and selector is not None and binding.selector == selector, code)


@dataclass(frozen=True)
class FittedPipelineReference:
    component_id: str
    pipeline_id: str
    artifact: ArtifactReference
    preprocessing_id: str
    fitted_preprocessing_sha256: str | None
    feature_set: str
    raw_features: tuple[str, ...]
    transformed_features: tuple[str, ...]
    scale: bool = True
    missing_indicators: bool = True
    input_interface: str = 'fitted_pipeline_raw_features'
    fitted_state_binding: ArtifactContainedStateReference | None = None

    def __post_init__(self):
        for value in (self.component_id, self.pipeline_id, self.preprocessing_id):
            _text(value, 'INVALID_PIPELINE_BINDING')
        require(type(self.artifact) is ArtifactReference, 'INVALID_PIPELINE_BINDING')
        self.artifact.__post_init__()
        _validate_fitted_state_route(self.fitted_preprocessing_sha256, self.fitted_state_binding,
                                    self.artifact, 'preprocessing',
                                    PREPROCESSING_SELECTORS.get(self.component_id),
                                    'INVALID_PIPELINE_BINDING')
        expected = C_FEATURES if self.feature_set == 'C' else CS_FEATURES
        require(self.feature_set in ('C', 'CS') and type(self.raw_features) is tuple
                and self.raw_features == expected
                and type(self.transformed_features) is tuple
                and self.transformed_features == expected + tuple(n + '__missing' for n in expected)
                and self.scale is True and self.missing_indicators is True
                and self.input_interface == 'fitted_pipeline_raw_features',
                'INVALID_PIPELINE_BINDING')


@dataclass(frozen=True)
class FittedCalibrationReference:
    component_id: str
    base_component_id: str
    base_pipeline_id: str
    preprocessing_id: str
    calibration_id: str
    fitted_calibration_sha256: str | None
    artifact: ArtifactReference
    method: str = 'sigmoid'
    fitted_state_binding: ArtifactContainedStateReference | None = None

    def __post_init__(self):
        for value in (self.component_id, self.base_component_id, self.base_pipeline_id,
                      self.preprocessing_id, self.calibration_id):
            _text(value, 'INVALID_CALIBRATION_BINDING')
        require(type(self.artifact) is ArtifactReference and self.method == 'sigmoid',
                'INVALID_CALIBRATION_BINDING')
        self.artifact.__post_init__()
        _validate_fitted_state_route(self.fitted_calibration_sha256, self.fitted_state_binding,
                                    self.artifact, 'calibration',
                                    CALIBRATION_SELECTOR if self.component_id == 'lr_ou_C_sigmoid' else None,
                                    'INVALID_CALIBRATION_BINDING')


@dataclass(frozen=True)
class TaskBinding:
    task: str
    configuration_id: str
    configuration_sha256: str
    model_version_id: str
    pipelines: tuple[FittedPipelineReference, ...]
    class_mapping: tuple[tuple[int, str], ...]
    calibration: FittedCalibrationReference | None = None

    def __post_init__(self):
        validate_binding(self)


def validate_binding(binding):
    require(type(binding) is TaskBinding and type(binding.task) is str
            and binding.task in TASKS, 'INVALID_TASK_BINDING')
    task = binding.task
    _text(binding.configuration_id, 'INVALID_TASK_BINDING')
    require(binding.configuration_id == SELECTED[TASKS.index(task)], 'INVALID_TASK_BINDING')
    _text(binding.model_version_id, 'INVALID_TASK_BINDING')
    _digest(binding.configuration_sha256, 'INVALID_TASK_BINDING')
    require(type(binding.pipelines) is tuple
            and all(type(p) is FittedPipelineReference for p in binding.pipelines),
            'INVALID_PIPELINE_BINDING')
    expected_ids = {'wdl': ('lr_wdl_C_raw',), 'ou': ('lr_ou_C_raw',),
                    'goals': ('poisson_goals_CS_raw/home_goals',
                              'poisson_goals_CS_raw/away_goals')}[task]
    require(tuple(p.component_id for p in binding.pipelines) == expected_ids,
            'INVALID_PIPELINE_BINDING')
    for pipeline in binding.pipelines:
        pipeline.__post_init__()
        require(pipeline.feature_set == ('CS' if task == 'goals' else 'C'),
                'INVALID_PIPELINE_BINDING')
    require(len({p.pipeline_id for p in binding.pipelines}) == len(binding.pipelines),
            'INVALID_PIPELINE_BINDING')
    if task == 'goals':
        require(binding.pipelines[0].artifact == binding.pipelines[1].artifact,
                'INVALID_ARTIFACT_REFERENCE')
    mapping = {'wdl': ((0, 'H'), (1, 'D'), (2, 'A')),
               'ou': ((0, 'Under'), (1, 'Over')), 'goals': ()}[task]
    require(type(binding.class_mapping) is tuple and binding.class_mapping == mapping
            and all(type(pair) is tuple and type(pair[0]) is int and type(pair[1]) is str
                    for pair in binding.class_mapping), 'INVALID_CLASS_MAPPING')
    if task == 'ou':
        calibration = binding.calibration
        require(type(calibration) is FittedCalibrationReference, 'INVALID_CALIBRATION_BINDING')
        calibration.__post_init__()
        base = binding.pipelines[0]
        require(calibration.component_id == 'lr_ou_C_sigmoid'
                and calibration.base_component_id == base.component_id
                and calibration.base_pipeline_id == base.pipeline_id
                and calibration.preprocessing_id == base.preprocessing_id
                and calibration.artifact == base.artifact, 'INVALID_CALIBRATION_BINDING')
    else:
        require(binding.calibration is None, 'INVALID_CALIBRATION_BINDING')


@dataclass(frozen=True)
class InputStatus:
    state: str
    core_ready: bool
    core_missing_count: int
    experimental_missing_count: int
    warnings: tuple[str, ...]
    validation_basis: str = field(init=False, default='schema_temporal_receipt_reference_closure')
    source_authentication: str = field(init=False, default='caller_supplied_not_authenticated')


def _validate_ref(ref):
    require(type(ref) is RevisionRef and type(ref.revision) is int and ref.revision > 0
            and ref.group in ('fixture', 'coverage', 'result', 'shots'), 'INVALID_SNAPSHOT')
    for value in (ref.entity_id, ref.source_id, ref.receipt_id):
        text(value)
    if ref.group == 'coverage':
        require(ref.structured_identity is None, 'INVALID_SNAPSHOT')
    else:
        identity = ref.structured_identity
        require(type(identity) is MatchIdentity, 'INVALID_SNAPSHOT')
        identity.__post_init__()
        require(ref.entity_id == match_identity(identity.season, identity.home_team_id,
                                              identity.away_team_id), 'INVALID_SNAPSHOT')


def validate_snapshot(snapshot):
    """Validate the existing snapshot without asserting authenticated source history."""
    try:
        require(type(snapshot) is FeatureSnapshot and snapshot.final_test_authorized is False
                and snapshot.schema_version == FEATURE_SCHEMA
                and snapshot.policy_version == FEATURE_POLICY, 'INVALID_SNAPSHOT')
        require(type(snapshot.feature_names) is tuple and snapshot.feature_names == SNAPSHOT_FEATURES
                and type(snapshot.feature_values) is tuple
                and len(snapshot.feature_values) == len(SNAPSHOT_FEATURES)
                and all(v is None or _number(v) for v in snapshot.feature_values), 'INVALID_SNAPSHOT')
        fixture = snapshot.fixture
        require(type(fixture) is FixtureRevision and type(fixture.observation) is Observation,
                'INVALID_SNAPSHOT')
        # Validate fresh copies; don't normalize or otherwise mutate the input graph.
        observation = replace(fixture.observation)
        require(replace(fixture, observation=observation) == fixture, 'INVALID_SNAPSHOT')
        cutoff = instant(snapshot.information_cutoff_utc)
        require(snapshot.fixture_id == fixture.fixture_id
                and type(snapshot.fixture_revision) is int
                and snapshot.fixture_revision == fixture.revision
                and type(snapshot.history_date_exclusive) is date
                and snapshot.history_date_exclusive == fixture.match_date
                and fixture.status == 'scheduled' and fixture.timezone_verified is True
                and fixture.kickoff_at_utc is not None and cutoff < fixture.kickoff_at_utc
                and fixture.observation.usable_at <= cutoff, 'INVALID_SNAPSHOT')
        audit = snapshot.audit
        require(type(audit) is AuditEnvelope and type(audit.known_team_ids) is tuple
                and len(set(audit.known_team_ids)) == len(audit.known_team_ids), 'INVALID_SNAPSHOT')
        text(audit.source_snapshot_id)
        for name in audit.known_team_ids:
            team(name)
        require({fixture.home_team_id, fixture.away_team_id} <= set(audit.known_team_ids),
                'INVALID_SNAPSHOT')
        refs = snapshot.selected_revisions
        require(type(refs) is tuple and all(type(r) is RevisionRef for r in refs)
                and len(set(refs)) == len(refs), 'INVALID_SNAPSHOT')
        for ref in refs:
            _validate_ref(ref)
            if ref.structured_identity is not None:
                require(ref.structured_identity.season == fixture.season
                        and {ref.structured_identity.home_team_id,
                             ref.structured_identity.away_team_id} <= set(audit.known_team_ids),
                        'INVALID_SNAPSHOT')
                if ref.group in ('result', 'shots'):
                    require(ref.structured_identity != fixture.structured_identity, 'INVALID_SNAPSHOT')
            if ref.group == 'shots':
                require(any(r.group == 'result' and r.entity_id == ref.entity_id
                            and r.structured_identity == ref.structured_identity for r in refs),
                        'INVALID_SNAPSHOT')
        fixture_ref = RevisionRef(fixture.fixture_id, 'fixture', fixture.revision,
                                  observation.source_id, observation.receipt_id,
                                  fixture.structured_identity)
        require(tuple(r for r in refs if r.group == 'fixture') == (fixture_ref,), 'INVALID_SNAPSHOT')
        coverage = tuple(r for r in refs if r.group == 'coverage')
        require(len(coverage) == 1
                and coverage[0].entity_id == fixture.season + '/' + fixture.match_date.isoformat(),
                'INVALID_SNAPSHOT')
        require(type(audit.receipts) is tuple and all(type(r) is Receipt for r in audit.receipts),
                'INVALID_SNAPSHOT')
        for receipt in audit.receipts:
            _validate_ref(receipt.reference)
            require(type(receipt.observation) is Observation, 'INVALID_SNAPSHOT')
            require(replace(receipt.observation) == receipt.observation, 'INVALID_SNAPSHOT')
            require(receipt.reference.source_id == receipt.observation.source_id
                    and receipt.reference.receipt_id == receipt.observation.receipt_id,
                    'INVALID_SNAPSHOT')
            _digest(receipt.payload_sha256, 'INVALID_SNAPSHOT')
        # Audit metadata can establish latest fixture/coverage revision selection.
        # Opaque result receipts cannot establish result-date eligibility; do not
        # claim to reconstruct that missing source payload here.
        for expected_ref in (fixture_ref, coverage[0]):
            candidates = tuple(r for r in audit.receipts
                               if r.reference.group == expected_ref.group
                               and r.reference.entity_id == expected_ref.entity_id
                               and r.observation.usable_at <= cutoff)
            require(candidates and all(r.reference.structured_identity == expected_ref.structured_identity
                                       for r in candidates)
                    and {r.reference.source_id for r in candidates} == {expected_ref.source_id}
                    and len({r.reference.revision for r in candidates}) == len(candidates)
                    and expected_ref.revision == max(r.reference.revision for r in candidates),
                    'INVALID_SNAPSHOT')
        for ref in refs:
            eligible = tuple(r for r in audit.receipts if r.reference == ref
                             and r.observation.usable_at <= cutoff)
            require(len(eligible) == 1, 'INVALID_SNAPSHOT')
            if ref == fixture_ref:
                require(eligible[0].observation == fixture.observation
                        and eligible[0].payload_sha256 == content_sha256(
                            {'identity': fixture.structured_identity, 'revision': fixture}),
                        'INVALID_SNAPSHOT')
        return _input_status(snapshot)
    except PredictionError as error:
        if error.code == 'INVALID_SNAPSHOT':
            raise
        raise PredictionError('INVALID_SNAPSHOT') from None
    except Exception:
        raise PredictionError('INVALID_SNAPSHOT') from None


def _input_status(snapshot):
    require(type(snapshot.diagnostics) is tuple
            and all(type(pair) is tuple and len(pair) == 2 and type(pair[0]) is str
                    for pair in snapshot.diagnostics), 'INVALID_SNAPSHOT')
    diagnostics = dict(snapshot.diagnostics)
    names = tuple(f'{side}_{name}' for side in ('home', 'away') for name in QUALITY) + (
        'core_feature_missing_count', 'experimental_feature_missing_count',
        'feature_missing_count', 'core_ready')
    require(len(diagnostics) == len(snapshot.diagnostics) and set(diagnostics) == set(names),
            'INVALID_SNAPSHOT')
    for name, value in diagnostics.items():
        if name.endswith('_count'):
            require(type(value) is int and value >= 0, 'INVALID_SNAPSHOT')
    for side in ('home', 'away'):
        total = diagnostics[side + '_season_history_count']
        general = diagnostics[side + '_general_history_count']
        require(general == min(5, total)
                and diagnostics[side + '_venue_history_count'] <= general
                and diagnostics[side + '_opponent_history_count'] <= general, 'INVALID_SNAPSHOT')
        last = diagnostics[side + '_max_history_date']
        require((last is None) == (total == 0), 'INVALID_SNAPSHOT')
        if last is not None:
            require(type(last) is str and date.fromisoformat(last).isoformat() == last
                    and date.fromisoformat(last) < snapshot.history_date_exclusive, 'INVALID_SNAPSHOT')
    core_missing = sum(v is None for v in snapshot.feature_values[:len(C_FEATURES)])
    extra_missing = sum(v is None for v in snapshot.feature_values[len(C_FEATURES):])
    require(diagnostics['core_feature_missing_count'] == core_missing
            and diagnostics['experimental_feature_missing_count'] == extra_missing
            and diagnostics['feature_missing_count'] == core_missing + extra_missing, 'INVALID_SNAPSHOT')
    # These are the existing v1 feature-policy diagnostics, not new acceptance criteria.
    ready = core_missing == 0 and all(
        diagnostics[side + '_general_history_count'] >= 5
        and diagnostics[side + '_venue_history_count'] >= 3
        and diagnostics[side + '_opponent_history_count'] >= 1 for side in ('home', 'away'))
    require(type(diagnostics['core_ready']) is bool and diagnostics['core_ready'] is ready,
            'INVALID_SNAPSHOT')
    expected_warnings = []
    if any(diagnostics[side + '_season_history_count'] == 0 for side in ('home', 'away')):
        expected_warnings.append('COLD_START')
    if not ready:
        expected_warnings.append('SHORT_OR_MISSING_CORE_HISTORY')
    values = snapshot.feature_map
    if any(values[side + '_' + name] is None for side in ('home', 'away')
           for name in ('shots_avg_5', 'shots_on_target_avg_5')):
        expected_warnings.append('HISTORICAL_SHOTS_MISSING')
    require(type(snapshot.warnings) is tuple and snapshot.warnings == tuple(expected_warnings),
            'INVALID_SNAPSHOT')
    return InputStatus('available' if not expected_warnings else 'available_with_warnings',
                       ready, core_missing, extra_missing, snapshot.warnings)


@dataclass(frozen=True)
class PredictionRequest:
    request_id: str
    feature_snapshot_id: str
    feature_snapshot_sha256: str
    snapshot: FeatureSnapshot
    model_version_id: str
    selection_manifest_sha256: str
    task_bindings: tuple[TaskBinding, ...]
    evidence_mode: str
    top_scorelines: int = 5
    input_status: InputStatus = field(init=False)
    final_test_authorized: bool = field(init=False, default=False)

    def __post_init__(self):
        validate_request(self)
        object.__setattr__(self, 'input_status', validate_snapshot(self.snapshot))


def validate_request(request):
    require(type(request) is PredictionRequest, 'INVALID_REQUEST')
    for value in (request.request_id, request.feature_snapshot_id, request.model_version_id):
        _text(value, 'INVALID_REQUEST')
    for value in (request.feature_snapshot_sha256, request.selection_manifest_sha256):
        _digest(value, 'INVALID_REQUEST')
    require(request.evidence_mode in EVIDENCE_MODES and request.final_test_authorized is False
            and type(request.top_scorelines) is int and 1 <= request.top_scorelines <= 10,
            'INVALID_REQUEST')
    status = validate_snapshot(request.snapshot)
    require(request.feature_snapshot_sha256 == content_sha256(request.snapshot), 'SNAPSHOT_BINDING_MISMATCH')
    if hasattr(request, 'input_status'):
        require(request.input_status == status, 'SNAPSHOT_BINDING_MISMATCH')
    require(type(request.task_bindings) is tuple
            and all(type(b) is TaskBinding for b in request.task_bindings)
            and tuple(b.task for b in request.task_bindings) == TASKS, 'MISSING_TASK_BINDING')
    artifacts = []
    pipeline_ids, preprocessing_ids, artifact_ids = {}, {}, {}
    for binding in request.task_bindings:
        validate_binding(binding)
        require(binding.model_version_id == request.model_version_id, 'MODEL_VERSION_MISMATCH')
        artifacts.extend(p.artifact for p in binding.pipelines)
        for pipeline in binding.pipelines:
            previous = pipeline_ids.setdefault(pipeline.pipeline_id, pipeline)
            require(previous == pipeline, 'INVALID_PIPELINE_BINDING')
            preprocessing = (pipeline.artifact, pipeline.fitted_preprocessing_sha256,
                             pipeline.fitted_state_binding,
                             pipeline.raw_features, pipeline.transformed_features,
                             pipeline.scale, pipeline.missing_indicators)
            previous = preprocessing_ids.setdefault(pipeline.preprocessing_id, preprocessing)
            require(previous == preprocessing, 'INVALID_PIPELINE_BINDING')
            previous = artifact_ids.setdefault(pipeline.artifact.reference_id, pipeline.artifact)
            require(previous == pipeline.artifact, 'INVALID_ARTIFACT_REFERENCE')
    expected_origin = 'synthetic_test_double' if request.evidence_mode == 'synthetic_test' else 'external_reference'
    require(all(a.origin == expected_origin for a in artifacts), 'EVIDENCE_MODE_MISMATCH')
    if request.evidence_mode == 'synthetic_test':
        require(request.request_id.startswith('synthetic-')
                and request.feature_snapshot_id.startswith('synthetic-')
                and request.snapshot.audit.source_snapshot_id.startswith('synthetic-')
                and all(r.source_id.startswith('synthetic-') for r in request.snapshot.selected_revisions),
                'EVIDENCE_MODE_MISMATCH')
    else:
        require(not request.request_id.startswith('synthetic-')
                and not request.feature_snapshot_id.startswith('synthetic-')
                and not request.snapshot.audit.source_snapshot_id.startswith('synthetic-')
                and all(not r.source_id.startswith('synthetic-') for r in request.snapshot.selected_revisions),
                'EVIDENCE_MODE_MISMATCH')


@dataclass(frozen=True)
class TaskInput:
    binding: TaskBinding
    feature_snapshot_sha256: str
    raw_features: tuple[str, ...]
    raw_values: tuple[float | int | None, ...]
    top_scorelines: int | None = None

    def __post_init__(self):
        validate_binding(self.binding)
        _digest(self.feature_snapshot_sha256, 'INVALID_TASK_INPUT')
        require(type(self.raw_features) is tuple
                and self.raw_features == self.binding.pipelines[0].raw_features
                and type(self.raw_values) is tuple and len(self.raw_values) == len(self.raw_features)
                and all(v is None or _number(v) for v in self.raw_values), 'INVALID_TASK_INPUT')
        if self.binding.task == 'goals':
            require(type(self.top_scorelines) is int and 1 <= self.top_scorelines <= 10,
                    'INVALID_TASK_INPUT')
        else:
            require(self.top_scorelines is None, 'INVALID_TASK_INPUT')


@dataclass(frozen=True)
class ClassifierValues:
    classes: tuple[int, ...]
    probabilities: tuple[float, ...]
    processing: str  # raw or fitted_sigmoid


@dataclass(frozen=True)
class Scoreline:
    home_goals: int
    away_goals: int
    probability: float


@dataclass(frozen=True)
class PoissonValues:
    expected_home_goals: float
    expected_away_goals: float
    K: int
    tail_mass: float
    raw_matrix: tuple[tuple[float, ...], ...]
    matrix: tuple[tuple[float, ...], ...]
    home_goal_distribution: tuple[float, ...]
    away_goal_distribution: tuple[float, ...]
    wdl_probabilities: tuple[float, ...]
    ou_probabilities: tuple[float, ...]
    top_scorelines: tuple[Scoreline, ...]


@dataclass(frozen=True)
class ExecutorResult:
    binding: TaskBinding
    feature_snapshot_sha256: str
    evidence_mode: str
    output: ClassifierValues | PoissonValues


@dataclass(frozen=True)
class MarketProbabilities:
    task: str
    labels: tuple[str, ...]
    probabilities: tuple[float, ...]
    origin: str
    component_ids: tuple[str, ...]
    calibration: str


@dataclass(frozen=True)
class TaskForecast:
    binding: TaskBinding
    output: MarketProbabilities | PoissonValues
    derived_wdl: MarketProbabilities | None = None
    derived_ou: MarketProbabilities | None = None

    def __post_init__(self):
        validate_binding(self.binding)
        task = self.binding.task
        if task == 'goals':
            validate_poisson(self.output)
            ids = tuple(p.component_id for p in self.binding.pipelines)
            validate_market(self.derived_wdl, 'wdl', 'poisson_derived', ids, 'none')
            validate_market(self.derived_ou, 'ou', 'poisson_derived', ids, 'none')
            require(self.derived_wdl.probabilities == self.output.wdl_probabilities
                    and self.derived_ou.probabilities == self.output.ou_probabilities,
                    'INVALID_POISSON_OUTPUT')
        else:
            ids = ('lr_wdl_C_raw',) if task == 'wdl' else ('lr_ou_C_raw', 'lr_ou_C_sigmoid')
            validate_market(self.output, task, 'selected_classifier_role', ids,
                            'none' if task == 'wdl' else 'sigmoid')
            require(self.derived_wdl is None and self.derived_ou is None, 'INVALID_TASK_OUTPUT')


def _probabilities(values, count, code):
    require(type(values) is tuple and len(values) == count
            and all(_number(v) and 0 <= v <= 1 for v in values)
            and math.isclose(math.fsum(values), 1.0, rel_tol=0, abs_tol=1e-12), code)


def validate_market(market, task, origin, component_ids, calibration):
    require(type(market) is MarketProbabilities and market.task == task
            and market.labels == (('H', 'D', 'A') if task == 'wdl' else ('Under', 'Over'))
            and type(market.labels) is tuple and market.origin == origin
            and type(market.component_ids) is tuple and market.component_ids == component_ids
            and market.calibration == calibration, 'INVALID_TASK_OUTPUT')
    _probabilities(market.probabilities, 3 if task == 'wdl' else 2, 'INVALID_PROBABILITIES')
    if task == 'ou':
        require(math.isclose(market.probabilities[0], 1 - market.probabilities[1],
                             rel_tol=0, abs_tol=1e-12), 'INVALID_PROBABILITIES')


def validate_poisson(output):
    """Check complete supplied distributions; never fill missing executor outputs.

    K/tail bounds and floating-point tolerances retain the existing distribution
    contract. No model-performance acceptance threshold is introduced.
    """
    try:
        _validate_poisson(output)
    except PredictionError:
        raise
    except Exception:
        raise PredictionError('INVALID_POISSON_OUTPUT') from None


def _validate_poisson(output):
    code = 'INVALID_POISSON_OUTPUT'
    require(type(output) is PoissonValues and _number(output.expected_home_goals)
            and _number(output.expected_away_goals)
            and min(output.expected_home_goals, output.expected_away_goals) > 0
            and type(output.K) is int and 10 <= output.K <= 100
            and _number(output.tail_mass) and 0 <= output.tail_mass <= 1e-10, code)
    size = output.K + 1
    for matrix in (output.raw_matrix, output.matrix):
        require(type(matrix) is tuple and len(matrix) == size
                and all(type(row) is tuple and len(row) == size
                        and all(_number(v) and 0 <= v <= 1 for v in row) for row in matrix), code)
    lh, la = output.expected_home_goals, output.expected_away_goals
    home, away = [math.exp(-lh)], [math.exp(-la)]
    for k in range(1, size):
        home.append(home[-1] * lh / k)
        away.append(away[-1] * la / k)
    raw_mass = math.fsum(v for row in output.raw_matrix for v in row)
    require(raw_mass > 0 and math.isclose(raw_mass, 1 - output.tail_mass,
                                         rel_tol=0, abs_tol=1e-12), code)
    for h in range(size):
        for a in range(size):
            require(math.isclose(output.raw_matrix[h][a], home[h] * away[a],
                                 rel_tol=1e-9, abs_tol=1e-12)
                    and math.isclose(output.matrix[h][a], output.raw_matrix[h][a] / raw_mass,
                                     rel_tol=0, abs_tol=1e-12), code)
    _probabilities(tuple(v for row in output.matrix for v in row), size * size, code)
    _probabilities(output.home_goal_distribution, size, code)
    _probabilities(output.away_goal_distribution, size, code)
    for k in range(size):
        require(math.isclose(output.home_goal_distribution[k], math.fsum(output.matrix[k]),
                             rel_tol=0, abs_tol=1e-12)
                and math.isclose(output.away_goal_distribution[k],
                                 math.fsum(output.matrix[h][k] for h in range(size)),
                                 rel_tol=0, abs_tol=1e-12), code)
    _probabilities(output.wdl_probabilities, 3, code)
    _probabilities(output.ou_probabilities, 2, code)
    expected_wdl = (math.fsum(output.matrix[h][a] for h in range(size) for a in range(h)),
                    math.fsum(output.matrix[k][k] for k in range(size)),
                    math.fsum(output.matrix[h][a] for h in range(size) for a in range(h + 1, size)))
    under = math.exp(-(lh + la)) * (1 + lh + la + (lh + la) ** 2 / 2)
    require(all(math.isclose(v, expected, rel_tol=0, abs_tol=1e-12)
                for v, expected in zip(output.wdl_probabilities, expected_wdl))
            and math.isclose(output.ou_probabilities[0], under, rel_tol=0, abs_tol=1e-12)
            and math.isclose(output.ou_probabilities[1], 1 - under, rel_tol=0, abs_tol=1e-12), code)
    scores = output.top_scorelines
    require(type(scores) is tuple and 1 <= len(scores) <= 10
            and all(type(s) is Scoreline and type(s.home_goals) is int
                    and type(s.away_goals) is int and 0 <= s.home_goals < size
                    and 0 <= s.away_goals < size and _number(s.probability) for s in scores), code)
    # Verify the existing log-PMF tolerant tie rule rather than invent scorelines.
    log_cells = {(h, a): h * math.log(lh) - math.lgamma(h + 1) - lh
                         + a * math.log(la) - math.lgamma(a + 1) - la
                 for h in range(size) for a in range(size)}
    for score in scores:
        maximum = max(log_cells.values())
        expected = min((cell for cell, logp in log_cells.items() if logp >= maximum - 1e-12),
                       key=lambda cell: (sum(cell), cell[0], cell[1]))
        require((score.home_goals, score.away_goals) == expected
                and math.isclose(score.probability, output.matrix[expected[0]][expected[1]],
                                 rel_tol=0, abs_tol=1e-12), code)
        del log_cells[expected]


@dataclass(frozen=True)
class ForecastRecord:
    request: PredictionRequest
    generated_at_utc: datetime
    tasks: tuple[TaskForecast, ...]
    schema_version: str = field(init=False, default='prospective-forecast-record-v1')
    stored_at_utc: None = field(init=False, default=None)
    persistence_status: str = field(init=False, default='not_persisted')
    artifact_authentication: str = field(init=False, default='outside_adapter_not_performed')
    time_basis: str = field(init=False, default='explicit_caller_supplied')
    final_test_authorized: bool = field(init=False, default=False)

    def __post_init__(self):
        validate_request(self.request)
        generated = _utc(self.generated_at_utc, 'INVALID_GENERATION_TIME')
        require(self.request.snapshot.information_cutoff_utc <= generated
                < self.request.snapshot.fixture.kickoff_at_utc, 'INVALID_TEMPORAL_ORDER')
        object.__setattr__(self, 'generated_at_utc', generated)
        require(type(self.tasks) is tuple and all(type(t) is TaskForecast for t in self.tasks)
                and tuple(t.binding for t in self.tasks) == self.request.task_bindings,
                'OUTPUT_BINDING_MISMATCH')
        for task in self.tasks:
            task.__post_init__()
            if task.binding.task == 'goals':
                require(len(task.output.top_scorelines) == self.request.top_scorelines,
                        'INVALID_POISSON_OUTPUT')
