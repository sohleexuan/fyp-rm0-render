"""Build prospective preparation evidence from a server-supplied history source."""
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from types import MappingProxyType

from epl_prediction.contracts import FeatureError, FixtureTimeline, HistorySnapshot, instant
from epl_prediction.errors import PredictionError
from epl_prediction.features import build_feature_snapshot
from epl_prediction.prospective_contracts import EVIDENCE_MODES
from epl_prediction.serialization import content_sha256

from .input_snapshot_contract import InputSnapshotDeclaration, InputSnapshotExpectation
from .prediction_preparation import PreparationEvidence, ScoreArchiveSummary
from .source_archive import SourceArchiveError
from .strict_score_archive import ArchivedScoreEvidence
from .upcoming import utc_now


@dataclass(frozen=True)
class StrictHistoryEvidence:
    """Normalized revisions and their observations supplied by local server code."""

    fixture: FixtureTimeline
    history: HistorySnapshot
    configuration_version: str
    evidence_mode: str = 'prospective_unverified'


@dataclass(frozen=True)
class StrictFixtureSelection:
    source: object
    cutoff_utc: datetime
    expected_snapshot_sha256: str | None = None

    def __post_init__(self):
        if not callable(self.source):
            raise ValueError('INVALID_STRICT_HISTORY_SOURCE')
        object.__setattr__(self, 'cutoff_utc', instant(self.cutoff_utc))


class StrictFixtureSource:
    """Server-owned bindings selected by the fixture in the verified listing."""

    def __init__(self, selections, *, schedule_source=None):
        bindings = dict(selections)
        if not bindings or any(type(match_id) is not int or match_id <= 0
                               or type(selection) is not StrictFixtureSelection
                               for match_id, selection in bindings.items()):
            raise ValueError('INVALID_STRICT_FIXTURE_BINDINGS')
        self.selections = MappingProxyType(bindings)
        listing = schedule_source if schedule_source is not None else next(iter(bindings.values())).source
        self._offline_schedule = getattr(listing, 'offline_schedule', None)

    def offline_schedule(self, clock=utc_now):
        if not callable(self._offline_schedule):
            raise ValueError('STRICT_ARCHIVE_SCHEDULE_REQUIRED')
        return self._offline_schedule(clock=clock)


class StrictHistoryReader:
    """Receive a fixture timeline and league history without filling missing evidence."""

    def __init__(self, clock, source, *, input_cutoff_utc=None, prepared_store=None):
        if not callable(source) and not isinstance(source, StrictFixtureSource):
            raise ValueError('INVALID_STRICT_HISTORY_SOURCE')
        if isinstance(source, StrictFixtureSource) and input_cutoff_utc is not None:
            raise ValueError('FIXTURE_CUTOFF_ALREADY_BOUND')
        self.clock = clock
        self.source = source
        self.prepared_store = prepared_store
        self.input_cutoff = instant(input_cutoff_utc) if input_cutoff_utc is not None else None

    def read(self, fixture):
        def failure(reason, score_archive=None):
            return PreparationEvidence(fixture.provider_match_id, fixture.season_id,
                                       failure_reason=reason, score_archive=score_archive)

        kickoff = fixture.kickoff_at_utc
        if fixture.status in ('POSTPONED', 'CANCELLED'):
            return failure('FIXTURE_NOT_PREDICTABLE')
        if kickoff is not None and kickoff <= instant(self.clock()):
            return failure('FIXTURE_NOT_PREDICTABLE')

        source, fixed_cutoff = self.source, self.input_cutoff
        retained_digest = None
        if isinstance(source, StrictFixtureSource):
            selected = source.selections.get(fixture.provider_match_id)
            if selected is None and self.prepared_store is not None:
                selected = self.prepared_store.read(fixture)
            if selected is None:
                return failure('STRICT_HISTORY_EVIDENCE_MISSING')
            source, fixed_cutoff = selected.source, selected.cutoff_utc
            retained_digest = selected.expected_snapshot_sha256

        try:
            evidence = source(fixture)
        except SourceArchiveError as error:
            return failure('STRICT_FIXTURE_REVISION_MISMATCH' if error.code == 'SOURCE_TARGET_FIXTURE_MISMATCH'
                           else 'STRICT_SCORE_ARCHIVE_INVALID')
        except (FeatureError, PredictionError):
            return failure('STRICT_HISTORY_EVIDENCE_INVALID')
        if evidence is None:
            return failure('STRICT_HISTORY_EVIDENCE_MISSING')
        retrieved = instant(self.clock())
        cutoff = fixed_cutoff if fixed_cutoff is not None else retrieved
        if cutoff > retrieved:
            return failure('INPUT_CUTOFF_AFTER_CHECK')
        if type(evidence) is ArchivedScoreEvidence:
            if evidence.cutoff_utc > cutoff:
                return failure('STRICT_SCORE_ARCHIVE_INVALID')
            return failure('STRICT_ARCHIVE_FACTS_MISSING', ScoreArchiveSummary(
                cutoff_utc=evidence.cutoff_utc, matches_verified=len(evidence.matches),
                capture_count=evidence.capture_count, missing_actual_full_time_utc=len(evidence.matches),
            ))
        if type(evidence) is not StrictHistoryEvidence or evidence.evidence_mode not in EVIDENCE_MODES:
            return failure('STRICT_HISTORY_EVIDENCE_INVALID')

        try:
            snapshot = build_feature_snapshot(evidence.fixture, evidence.history, as_of_utc=cutoff)
        except FeatureError as error:
            if error.code in ('CORE_HISTORY_INCOMPLETE', 'FIXTURE_NOT_PREDICTABLE'):
                return failure(error.code)
            return failure('STRICT_HISTORY_EVIDENCE_INVALID')

        synthetic = evidence.evidence_mode == 'synthetic_test'
        dataset_version = snapshot.audit.source_snapshot_id
        source_ids = (ref.source_id for ref in snapshot.selected_revisions)
        if dataset_version.startswith('synthetic-') != synthetic or any(
            source_id.startswith('synthetic-') != synthetic for source_id in source_ids
        ):
            return failure('EVIDENCE_MODE_MISMATCH')

        digest = content_sha256(snapshot)
        if retained_digest is not None and digest != retained_digest:
            return failure('STRICT_HISTORY_EVIDENCE_INVALID')
        snapshot_id = ('synthetic-strict-' if synthetic else 'strict-') + digest
        try:
            declaration = InputSnapshotDeclaration(
                snapshot_id, digest, snapshot, dataset_version, evidence.configuration_version,
                instant(self.clock()), retrieved, evidence.evidence_mode,
            )
            expected = InputSnapshotExpectation(snapshot.fixture, dataset_version, evidence.configuration_version)
        except (FeatureError, PredictionError):
            return failure('STRICT_HISTORY_EVIDENCE_INVALID')
        reader = getattr(source, 'freshness_evidence', None)
        authentication = getattr(source, 'authentication_evidence', None)
        return PreparationEvidence(fixture.provider_match_id, fixture.season_id, expected, declaration,
                                   freshness_reader=partial(reader, fixture) if callable(reader) else None,
                                   authentication_reader=partial(authentication, fixture)
                                   if callable(authentication) else None)
