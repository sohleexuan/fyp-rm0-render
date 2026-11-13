"""Historical development inference. Acquisition belongs to trusted offline startup.

The private seal is an in-process ownership boundary, not protection against
arbitrary Python/module rewriting. Public metadata cannot issue a seal.
"""
from dataclasses import dataclass, field
from datetime import date
import math
import weakref

import joblib
import numpy as np

from epl_models.features import feature_columns
from epl_models.metrics import ORDERS
from epl_pipeline.features import CORE_COLUMNS, EXPERIMENTAL_COLUMNS

from .bundle import Component, ComponentMetadata, _digest, _validate_fitted_binding, component_classes
from .contracts import MatchIdentity, match_identity, season_date
from .errors import PredictionError, require
from .prediction import MAX_TOP_SCORELINES, PoissonOutput, Probabilities, _predict_components
from .serialization import content_sha256


SELECTED = (('goals', 'poisson_goals_CS_raw'), ('ou', 'lr_ou_C_sigmoid'), ('wdl', 'lr_wdl_C_raw'))
ROLE_IDS = {
    'wdl_classifier': 'lr_wdl_C_raw',
    'ou_base': 'lr_ou_C_raw',
    'ou_calibrated': 'lr_ou_C_sigmoid',
    'home_goals': 'poisson_goals_CS_raw/home_goals',
    'away_goals': 'poisson_goals_CS_raw/away_goals',
}
_BINDINGS = {}


@dataclass(frozen=True)
class DevelopmentBundleMetadata:
    bundle_id: str
    artifact_hashes: tuple[tuple[str, str], ...]
    selection_manifest_sha256: str
    original_provenance_json: str
    runtime_versions: tuple[tuple[str, str], ...]
    evidence_mode: str
    adapter_base_commit: str = '3ebf0fe67abcaa03f52cf7e5142e33e1cd3f4d37'
    selected_components: tuple[tuple[str, str], ...] = SELECTED
    schema_version: str = 'development-inference-bundle-v1'
    final_test_authorized: bool = False


@dataclass(frozen=True)
class DevelopmentBundle:
    metadata: DevelopmentBundleMetadata
    components: tuple[Component, ...]

    def __post_init__(self):
        # Ordinary callers cannot bless an arbitrary object graph with declared hashes.
        raise PredictionError('UNVERIFIED_ARTIFACTS')


def fitted_state(objects):
    """Exact same-process witness, distinct from historical JSON summaries.

    Whole-object hashing covers values/dtypes; references also catch replacement
    by equal objects. No historical claim about those identities is made.
    """
    bindings = []
    seen = set()

    def visit(value, path):
        if isinstance(value, (str, bytes, int, float, bool, type(None), np.generic)):
            return
        bindings.append((path, id(value)))
        if id(value) in seen:
            return
        seen.add(id(value))
        if isinstance(value, dict):
            for key in sorted(value):
                visit(value[key], path + '/' + str(key))
        elif isinstance(value, (tuple, list)):
            for i, item in enumerate(value):
                visit(item, path + '/' + str(i))
        elif isinstance(value, np.ndarray):
            # joblib's whole-object hash below binds shape, dtype and contents.
            return
        elif hasattr(value, '__dict__'):
            visit(vars(value), path + '/state')
    visit(objects, 'root')
    return dict(object_hash=joblib.hash(objects, hash_name='sha1'), identities=tuple(bindings))


def _seal_acquisition(metadata, components):
    """Private trusted-startup sink; inputs invokes this immediately after verified load.

    Never exposed as an authentication API. Same-process arbitrary Python can
    bypass private ownership just as it can replace inference code.
    """
    bundle = object.__new__(DevelopmentBundle)
    object.__setattr__(bundle, 'metadata', metadata)
    object.__setattr__(bundle, 'components', components)
    bid = id(bundle)
    state = fitted_state(components)
    _BINDINGS[bid] = (weakref.ref(bundle, lambda ref: _BINDINGS.pop(bid, None)),
                     metadata, components, content_sha256(metadata), state)
    _validate_development_bundle(bundle)
    return bundle


def _validate_development_bundle(bundle):
    require(type(bundle) is DevelopmentBundle, 'UNVERIFIED_ARTIFACTS')
    record = _BINDINGS.get(id(bundle))
    require(record is not None and record[0]() is bundle
            and bundle.metadata is record[1] and bundle.components is record[2],
            'UNVERIFIED_ARTIFACTS')
    require(content_sha256(bundle.metadata) == record[3]
            and fitted_state(bundle.components) == record[4], 'ARTIFACT_STATE_MUTATION')
    m = bundle.metadata
    require(type(m) is DevelopmentBundleMetadata and m.final_test_authorized is False
            and m.schema_version == 'development-inference-bundle-v1'
            and m.selected_components == SELECTED
            and m.evidence_mode in ('development_validation', 'synthetic_validation')
            and _digest(m.selection_manifest_sha256)
            and tuple(k for k, _ in m.artifact_hashes) == ('goals', 'ou', 'wdl')
            and all(_digest(v) for _, v in m.artifact_hashes), 'INVALID_DEVELOPMENT_METADATA')
    require(type(bundle.components) is tuple and len(bundle.components) == 5
            and all(type(c) is Component and type(c.metadata) is ComponentMetadata
                    for c in bundle.components), 'INVALID_COMPONENT')
    roles = {c.metadata.role: c for c in bundle.components}
    require(set(roles) == set(ROLE_IDS), 'INVALID_COMPONENT')
    for role, component in roles.items():
        cm = component.metadata
        fs = 'CS' if role.endswith('goals') else 'C'
        raw = tuple(feature_columns(fs))
        transformed = raw + tuple(c + '__missing' for c in raw)
        task = 'wdl' if role == 'wdl_classifier' else 'ou'
        mapping = () if role.endswith('goals') else tuple(enumerate(ORDERS[task]))
        require(cm.component_id == ROLE_IDS[role] and cm.feature_set == fs
                and cm.raw_features == raw and cm.transformed_features == transformed
                and cm.class_mapping == mapping and cm.scale is True,
                'INVALID_COMPONENT', component_id=cm.component_id)
        _validate_fitted_binding(component, roles['ou_base'], raw, transformed)
        if not role.endswith('goals'):
            component_classes(component.model, task, cm.component_id)


@dataclass(frozen=True)
class HistoricalFeatureCase:
    structured_identity: MatchIdentity
    match_date: date
    partition: str
    feature_names: tuple[str, ...]
    feature_values: tuple[float | int | None, ...]
    source_data_sha256: str
    schema_version: str = 'historical-feature-case-v1'
    availability_basis: str = 'historical_reconstruction_unverified_receipts'
    final_test_authorized: bool = False
    history_date_exclusive: date = field(init=False)

    def __post_init__(self):
        require(type(self.structured_identity) is MatchIdentity
                and self.structured_identity.season == '2023/24'
                and type(self.match_date) is date, 'INVALID_HISTORICAL_CASE')
        season_date(self.match_date, '2023/24')
        expected = ('validation_calibration' if self.match_date < date(2024, 1, 1)
                    else 'validation_selection')
        require(self.partition == expected and self.final_test_authorized is False
                and self.schema_version == 'historical-feature-case-v1'
                and self.availability_basis == 'historical_reconstruction_unverified_receipts'
                and _digest(self.source_data_sha256), 'INVALID_HISTORICAL_CASE')
        require(self.feature_names == tuple(CORE_COLUMNS + EXPERIMENTAL_COLUMNS)
                and type(self.feature_names) is tuple and type(self.feature_values) is tuple
                and len(self.feature_values) == len(self.feature_names)
                and all(v is None or type(v) in (float, int) and math.isfinite(v)
                        for v in self.feature_values), 'INVALID_HISTORICAL_CASE')
        object.__setattr__(self, 'history_date_exclusive', self.match_date)

    @property
    def fixture_id(self):
        i = self.structured_identity
        return match_identity(i.season, i.home_team_id, i.away_team_id)

    @property
    def feature_map(self):
        return dict(zip(self.feature_names, self.feature_values, strict=True))


@dataclass(frozen=True)
class DevelopmentPredictionResult:
    bundle_metadata: DevelopmentBundleMetadata
    component_metadata: tuple[ComponentMetadata, ...]
    historical_case: HistoricalFeatureCase
    case_sha256: str
    wdl: Probabilities
    ou: Probabilities
    poisson: PoissonOutput
    evidence_mode: str
    artifact_verification: str
    schema_version: str = 'development-prediction-output-v1'
    source_authenticity: str = 'not_established'
    warnings: tuple[str, ...] = ('HISTORICAL_RECEIPTS_NOT_VERIFIED', 'NOT_FINAL_TEST_PERFORMANCE')
    final_test_authorized: bool = False


def predict_development(case, bundle, *, top_scorelines=5):
    require(type(top_scorelines) is int and 1 <= top_scorelines <= MAX_TOP_SCORELINES, 'INVALID_REQUEST')
    _validate_development_bundle(bundle)
    require(type(case) is HistoricalFeatureCase, 'INVALID_HISTORICAL_CASE')
    case.__post_init__()
    require(case.partition == 'validation_selection', 'SELECTION_ONLY')
    try:
        wdl, ou, goals = _predict_components(case, bundle, top_scorelines)
    finally:
        _validate_development_bundle(bundle)
    mode = bundle.metadata.evidence_mode
    return DevelopmentPredictionResult(bundle.metadata, tuple(c.metadata for c in bundle.components),
        case, content_sha256(case), wdl, ou, goals, mode,
        'pinned_local_bytes_verified' if mode == 'development_validation' else 'synthetic_captured_bytes_verified')
