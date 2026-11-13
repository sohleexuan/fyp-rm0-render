"""Transform/predict-only adaptation of trusted, synthetic in-memory components."""
from dataclasses import dataclass
from datetime import date, datetime
import math

import numpy as np
import pandas as pd
from scipy.stats import poisson

from epl_models.metrics import _probabilities
from epl_models.poisson import most_likely_scoreline, score_distribution
from epl_pipeline.features import CORE_COLUMNS, EXPERIMENTAL_COLUMNS

from .bundle import BundleMetadata, ComponentMetadata, _validate_bundle, component_classes
from .contracts import (AuditEnvelope, FeatureSnapshot, FixtureRevision, MatchIdentity,
                        Observation, Receipt, RevisionRef, instant, match_identity, text)
from .errors import PredictionError, require
from .serialization import content_sha256


MAX_TOP_SCORELINES = 10


@dataclass(frozen=True)
class Source:
    bundle_id: str
    component_ids: tuple[str, ...]
    kind: str
    calibration: str


@dataclass(frozen=True)
class Probabilities:
    labels: tuple[str, ...]
    probabilities: tuple[float, ...]
    source: Source


@dataclass(frozen=True)
class Scoreline:
    home_goals: int
    away_goals: int
    probability: float


@dataclass(frozen=True)
class PoissonOutput:
    source: Source
    expected_home_goals: float
    expected_away_goals: float
    K: int
    tail_mass: float
    raw_matrix: tuple[tuple[float, ...], ...]
    matrix: tuple[tuple[float, ...], ...]
    home_goal_distribution: tuple[float, ...]
    away_goal_distribution: tuple[float, ...]
    wdl: Probabilities
    ou: Probabilities
    top_scorelines: tuple[Scoreline, ...]


@dataclass(frozen=True)
class SnapshotReference:
    schema_version: str
    policy_version: str
    content_sha256: str
    source_snapshot_id: str
    structured_identity: MatchIdentity
    fixture: FixtureRevision
    history_date_exclusive: date
    information_cutoff_utc: datetime
    selected_revisions: tuple[RevisionRef, ...]


@dataclass(frozen=True)
class PredictionResult:
    schema_version: str
    bundle_id: str
    bundle_metadata: BundleMetadata
    component_metadata: tuple[ComponentMetadata, ...]
    feature_snapshot: SnapshotReference
    wdl: Probabilities
    ou: Probabilities
    poisson: PoissonOutput
    warnings: tuple[str, ...]
    evidence_mode: str = 'synthetic'
    artifact_authentication: str = 'not_performed'
    final_test_authorized: bool = False


def _snapshot_reference(snapshot, metadata):
    try:
        require(type(snapshot) is FeatureSnapshot and snapshot.final_test_authorized is False,
                'INVALID_SNAPSHOT')
        require(snapshot.schema_version == metadata.feature_schema_version
                and snapshot.policy_version == metadata.feature_policy_version, 'INVALID_SNAPSHOT')
        names = tuple(CORE_COLUMNS + EXPERIMENTAL_COLUMNS)
        require(type(snapshot.feature_names) is tuple and snapshot.feature_names == names
                and type(snapshot.feature_values) is tuple and len(snapshot.feature_values) == len(names)
                and all(v is None or (type(v) in (int, float) and math.isfinite(v))
                        for v in snapshot.feature_values), 'INVALID_SNAPSHOT')
        fixture = snapshot.fixture
        cutoff = instant(snapshot.information_cutoff_utc)
        require(type(fixture) is FixtureRevision and snapshot.fixture_id == fixture.fixture_id
                and type(snapshot.fixture_revision) is int and snapshot.fixture_revision == fixture.revision
                and snapshot.history_date_exclusive == fixture.match_date
                and fixture.status == 'scheduled' and fixture.timezone_verified
                and fixture.kickoff_at_utc is not None and cutoff < fixture.kickoff_at_utc
                and fixture.observation.usable_at <= cutoff, 'INVALID_SNAPSHOT')
        require(type(snapshot.audit) is AuditEnvelope and type(snapshot.audit.source_snapshot_id) is str
                and bool(snapshot.audit.source_snapshot_id.strip())
                and type(snapshot.selected_revisions) is tuple
                and all(type(ref) is RevisionRef for ref in snapshot.selected_revisions)
                and type(snapshot.warnings) is tuple
                and all(type(w) is str for w in snapshot.warnings), 'INVALID_SNAPSHOT')
        _snapshot_references(snapshot, cutoff)
        return SnapshotReference(snapshot.schema_version, snapshot.policy_version, content_sha256(snapshot),
            snapshot.audit.source_snapshot_id, fixture.structured_identity, fixture,
            snapshot.history_date_exclusive, cutoff, snapshot.selected_revisions)
    except PredictionError as error:
        if error.code == 'INVALID_SNAPSHOT':
            raise
        raise PredictionError('INVALID_SNAPSHOT') from None
    except Exception:
        raise PredictionError('INVALID_SNAPSHOT') from None


def _snapshot_references(snapshot, cutoff):
    fixture = snapshot.fixture
    refs = snapshot.selected_revisions
    expected = RevisionRef(fixture.fixture_id, 'fixture', fixture.revision,
        fixture.observation.source_id, fixture.observation.receipt_id, fixture.structured_identity)
    require(tuple(r for r in refs if r.group == 'fixture') == (expected,)
            and len(set(refs)) == len(refs), 'INVALID_SNAPSHOT')
    require(type(snapshot.audit.receipts) is tuple and all(type(r) is Receipt
            and type(r.reference) is RevisionRef and type(r.observation) is Observation
            for r in snapshot.audit.receipts), 'INVALID_SNAPSHOT')
    for ref in refs:
        require(ref.group in ('fixture', 'result', 'shots', 'coverage')
                and type(ref.revision) is int and ref.revision > 0, 'INVALID_SNAPSHOT')
        for value in (ref.entity_id, ref.source_id, ref.receipt_id):
            text(value)
        if ref.group == 'coverage':
            require(ref.structured_identity is None
                    and ref.entity_id == fixture.season + '/' + fixture.match_date.isoformat(), 'INVALID_SNAPSHOT')
        else:
            identity = ref.structured_identity
            require(type(identity) is MatchIdentity and identity.season == fixture.season
                    and ref.entity_id == match_identity(identity.season, identity.home_team_id, identity.away_team_id),
                    'INVALID_SNAPSHOT')
        require(any(receipt.reference == ref and receipt.observation.usable_at <= cutoff
                    and receipt.observation.source_id == ref.source_id
                    and receipt.observation.receipt_id == ref.receipt_id
                    for receipt in snapshot.audit.receipts), 'INVALID_SNAPSHOT')
    require(len([ref for ref in refs if ref.group == 'coverage']) == 1, 'INVALID_SNAPSHOT')


def _frame(snapshot, component):
    names = component.metadata.raw_features
    values = snapshot.feature_map
    return pd.DataFrame([[values[c] for c in names]], columns=list(names), dtype=float,
                        index=pd.Index([snapshot.fixture_id], name='match_id'))


def _call(component, method, frame):
    try:
        return getattr(component.model, method)(frame)
    except Exception:
        # Source payloads, model paths and estimator exception messages stay out of the API.
        raise PredictionError('COMPONENT_FAILURE', component_id=component.metadata.component_id) from None


def _classifier(snapshot, component, task, source):
    cid = component.metadata.component_id
    classes = component_classes(component.model, task, cid)
    raw = _call(component, 'predict_proba', _frame(snapshot, component))
    try:
        array = np.asarray(raw)
        if array.dtype.kind not in 'fiu':
            raise ValueError
        validated = _probabilities(array, 1, len(classes))
    except Exception:
        raise PredictionError('INVALID_PROBABILITIES', component_id=cid) from None
    values = tuple(float(validated[0, classes.index(code)]) for code, _ in component.metadata.class_mapping)
    labels = ('H', 'D', 'A') if task == 'wdl' else ('Under', 'Over')
    return Probabilities(labels, values, source)


def _rate(snapshot, component):
    raw = _call(component, 'predict', _frame(snapshot, component))
    try:
        array = np.asarray(raw)
        if (array.dtype.kind not in 'fiu' or array.shape != (1,)
                or not np.isfinite(array).all() or array[0] <= 0):
            raise ValueError
        return float(array[0])
    except Exception:
        raise PredictionError('INVALID_RATES', component_id=component.metadata.component_id) from None


def _poisson_output(home, away, count, source):
    try:
        distribution = score_distribution(home, away)
        goals = np.arange(distribution['K'] + 1)
        # Use the same log PMFs and existing tolerant tie selector on each remaining cell.
        logs = poisson.logpmf(goals, home)[:, None] + poisson.logpmf(goals, away)[None, :]
        scores = []
        for _ in range(count):
            h, a = most_likely_scoreline(logs)
            scores.append(Scoreline(h, a, float(distribution['matrix'][h, a])))
            logs[h, a] = -np.inf
        return PoissonOutput(source, distribution['expected_home_goals'], distribution['expected_away_goals'],
            distribution['K'], distribution['tail_mass'],
            tuple(tuple(float(v) for v in row) for row in distribution['raw_matrix']),
            tuple(tuple(float(v) for v in row) for row in distribution['matrix']),
            tuple(float(v) for v in distribution['home_goal_distribution']),
            tuple(float(v) for v in distribution['away_goal_distribution']),
            Probabilities(('H', 'D', 'A'), tuple(float(v) for v in distribution['wdl']), source),
            Probabilities(('Under', 'Over'), tuple(float(v) for v in distribution['ou']), source), tuple(scores))
    except Exception:
        raise PredictionError('POISSON_DISTRIBUTION_ERROR') from None


def predict(snapshot, bundle, *, top_scorelines=5):
    """Return a synthetic prediction; startup supplies the bundle, never a request path.

    Metadata and fitted relationships are rechecked, without dependency acquisition.
    ModelPreprocessor's existing frozen-allowlist read is retained. There is no
    fitting, recalibration, loading, implicit clock, forecast ID or persistent write.
    """
    require(type(top_scorelines) is int and 1 <= top_scorelines <= MAX_TOP_SCORELINES, 'INVALID_REQUEST')
    _validate_bundle(bundle, dependencies=False)
    reference = _snapshot_reference(snapshot, bundle.metadata)
    components = {c.metadata.role: c for c in bundle.components}
    bid = bundle.metadata.bundle_id
    wdl, ou, goals = _predict_components(snapshot, bundle, top_scorelines)
    return PredictionResult('prediction-output-v1', bid, bundle.metadata,
        tuple(components[name].metadata for name in sorted(components)), reference, wdl, ou, goals,
        tuple(dict.fromkeys((*snapshot.warnings, 'SYNTHETIC_COMPONENTS', 'ARTIFACT_BYTES_NOT_AUTHENTICATED'))))


def _predict_components(snapshot, bundle, top_scorelines):
    """Shared arithmetic; callers must first validate their distinct input/evidence types."""
    components = {c.metadata.role: c for c in bundle.components}
    bid = bundle.metadata.bundle_id
    def source(roles, kind, calibration='none'):
        return Source(bid, tuple(components[role].metadata.component_id for role in roles), kind, calibration)
    wdl = _classifier(snapshot, components['wdl_classifier'], 'wdl',
                      source(('wdl_classifier',), 'selected_classifier_role'))
    ou = _classifier(snapshot, components['ou_calibrated'], 'ou',
                     source(('ou_base', 'ou_calibrated'), 'selected_classifier_role', 'sigmoid'))
    home = _rate(snapshot, components['home_goals'])
    away = _rate(snapshot, components['away_goals'])
    goals = _poisson_output(home, away, top_scorelines,
                           source(('home_goals', 'away_goals'), 'poisson_derived'))
    return wdl, ou, goals
