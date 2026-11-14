"""Read-only FR3 orchestration. No acquisition, feature build, inference or storage.

The application factory injects the server-owned local history adapter. Other
callers can inject an evidence reader or retain explicit missing evidence.
The browser supplies only a provider match ID, never evidence or feature values.
"""
from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING, Literal, Protocol

from fastapi import APIRouter, HTTPException, Path, Request
from fastapi.responses import JSONResponse

from pydantic import Field

from .upcoming import DTO, MatchConditionChecks, UpcomingFixture, check_match_conditions
from .current_season import CurrentSeasonSummary
from .provider_input import ProviderObservedChecks
from .prepared_comparison import PreparedInput,project_prepared_input

if TYPE_CHECKING:
    from .input_snapshot_contract import InputSnapshotDeclaration, InputSnapshotExpectation


class LocalDataSummary(DTO):
    """Public projection only: no paths, raw rows, receipts or feature vector."""
    target_season: str
    issues: list[str]
    matches_read_at_utc: datetime | None = None
    configuration_read_at_utc: datetime | None = None
    matches_sha256: str | None = None
    configuration_sha256: str | None = None
    row_count: int | None = None
    seasons: list[str] = Field(default_factory=list)
    first_match_date: date | None = None
    latest_match_date: date | None = None
    eligible_match_count: int | None = None
    excluded_target_count: int | None = None
    excluded_date_count: int | None = None
    home_history_count: int | None = None
    away_history_count: int | None = None
    home_venue_history_count: int | None = None
    away_venue_history_count: int | None = None
    home_opponent_history_count: int | None = None
    away_opponent_history_count: int | None = None
    home_latest_match_date: date | None = None
    away_latest_match_date: date | None = None
    latest_eligible_match_date: date | None = None
    history_gap_days: int | None = None
    max_history_gap_days: int | None = None
    dataset_version: str | None = None
    configuration_version: str | None = None
    input_cutoff_utc: datetime | None = None
    built_at_utc: datetime | None = None
    feature_count: int | None = None
    core_missing_count: int | None = None
    experimental_missing_count: int | None = None
    core_ready: bool | None = None
    candidate_built: bool = False
    historical_publication_known: Literal[False] = False
    coverage_verified: Literal[False] = False
    source_authenticated: Literal[False] = False
    current_season: CurrentSeasonSummary | None = None
    provider_observed: ProviderObservedChecks | None = None


@dataclass(frozen=True)
class PreparationEvidence:
    provider_match_id: int
    provider_season_id: int
    expectation: 'InputSnapshotExpectation | None' = None
    declaration: 'InputSnapshotDeclaration | None' = None
    local_data: LocalDataSummary | None = None
    source_archive: dict | None = None


class EvidenceReader(Protocol):
    def read(self, fixture: UpcomingFixture) -> PreparationEvidence | None: ...


class MissingEvidenceReader:
    def read(self, fixture):
        return None


class PreparationCheck(DTO):
    status: Literal['passed', 'blocked', 'missing', 'unknown']
    reason_code: str


class PreparationResponse(DTO):
    schema_version: Literal['prediction-preparation-v1'] = 'prediction-preparation-v1'
    provider_match_id: int
    checked_at_utc: datetime
    status: Literal['blocked', 'incomplete']
    fixture: UpcomingFixture | None
    match_conditions: MatchConditionChecks | None
    evidence_mode: Literal['synthetic_test', 'prospective_unverified'] | None
    snapshot_checks_passed: bool
    checks: dict[str, PreparationCheck]
    local_data: LocalDataSummary | None = None
    predictions_available: Literal[False] = False
    prediction_reason: Literal['PREDICTION_DISPATCH_DISABLED'] = 'PREDICTION_DISPATCH_DISABLED'
    inference_boundary: Literal['disabled'] = 'disabled'
    prepared_input: PreparedInput | None = None


def check(status, reason):
    return PreparationCheck(status=status, reason_code=reason)


INPUT_FIELDS = ('contract', 'fixture_association', 'configuration_association',
                'input_availability', 'time_order', 'retrieval_time')


class PreparationService:
    def __init__(self, upcoming, evidence_reader=None,*,prepared_input_enabled=False):
        if type(prepared_input_enabled)is not bool:raise ValueError('INVALID_PREPARED_INPUT_MODE')
        self.upcoming = upcoming
        self.evidence_reader = MissingEvidenceReader() if evidence_reader is None else evidence_reader
        self.prepared_input_enabled=prepared_input_enabled

    def inspect(self, match_id,*,include_prepared_input=False):
        schedule = self.upcoming.cached_fixtures()
        fixture = next((f for f in schedule.items if f.provider_match_id == match_id), None)
        checks = {
            'schedule': check('passed', 'SCHEDULE_CURRENT') if schedule.state in ('available', 'empty')
                        else check('unknown', 'SCHEDULE_STALE' if schedule.state == 'stale' else 'SCHEDULE_UNAVAILABLE'),
            'fixture_link': check('unknown', 'FIXTURE_LINK_MISSING'),
            'snapshot': check('missing', 'SNAPSHOT_MISSING'),
            **{name: check('unknown', 'SNAPSHOT_CHECK_UNAVAILABLE') for name in INPUT_FIELDS},
            'core_features': check('unknown', 'CORE_FEATURES_UNVERIFIED'),
            'freshness': check('unknown', 'FEATURE_FRESHNESS_UNVERIFIED'),
            'source_authentication': check('unknown', 'SOURCE_AUTHENTICATION_UNVERIFIED'),
            'model': check('unknown', 'MODEL_EVIDENCE_UNVERIFIED'),
        }
        mode, snapshot_passed, local_data = None, False, None
        evidence = None
        # Stale listings remain useful for display, but do not confer preparation passes.
        if fixture is not None and checks['schedule'].status == 'passed':
            try:
                evidence = self.evidence_reader.read(fixture.model_copy(deep=True))
            except Exception:
                checks['snapshot'] = check('unknown', 'EVIDENCE_READ_FAILED')
        # Evidence retrieval can take time; recheck kickoff after it completes.
        now = self.upcoming.clock()
        conditions = check_match_conditions(fixture, now) if fixture is not None else None
        if fixture is None:
            checks['fixture_link'] = check('blocked', 'FIXTURE_NOT_IN_UPCOMING_WINDOW')
        elif evidence is not None:
            try:
                if type(evidence) is PreparationEvidence and evidence.local_data is not None:
                    if type(evidence.local_data) is not LocalDataSummary:
                        raise ValueError('INVALID_SERVER_EVIDENCE')
                    local_data = evidence.local_data
                mode, snapshot_passed = self._inspect_evidence(fixture, evidence, now, checks)
            except ImportError:
                checks['snapshot'] = check('unknown', 'SNAPSHOT_CHECK_UNAVAILABLE')
                checks['contract'] = check('unknown', 'SNAPSHOT_VALIDATOR_UNAVAILABLE')
            except Exception:
                # Never include provider payloads, resource paths or exception text.
                checks['snapshot'] = check('unknown', 'SNAPSHOT_CHECK_UNAVAILABLE')
                checks['contract'] = check('blocked', 'INVALID_SERVER_EVIDENCE')
        if local_data is not None:
            checks['local_history'] = check('missing' if local_data.issues else 'unknown',
                local_data.issues[0] if local_data.issues else 'LOCAL_HISTORY_COVERAGE_UNVERIFIED')
            checks['historical_publication'] = check('unknown', 'HISTORICAL_PUBLICATION_UNVERIFIED')
            if local_data.candidate_built:
                checks['snapshot'] = check('unknown', 'LOCAL_SNAPSHOT_CANDIDATE')
                checks['fixture_link'] = check('unknown', 'LOCAL_FIXTURE_LINK_UNVERIFIED')
                # A CSV file inventory cannot supply the domain's attested league
                # coverage or original completion/publication receipts.
                snapshot_passed = False
                if not local_data.core_ready:
                    checks['core_features'] = check('missing', 'CORE_FEATURES_MISSING')
        if fixture is not None:
            fixture = fixture.model_copy(update={'condition_checks': conditions})
        blocked = any(c.status == 'blocked' for c in checks.values()) or (
            conditions is not None and any(c.status == 'blocked' for c in
                (conditions.kickoff, conditions.match_status, conditions.team_mapping)))
        prepared_input=None
        if self.prepared_input_enabled and include_prepared_input and fixture is not None and evidence is not None and checks['schedule'].status=='passed':
            try:prepared_input=project_prepared_input(fixture,evidence,now)
            except Exception:pass  # Never expose malformed candidates or raw errors.
        return PreparationResponse(provider_match_id=match_id, checked_at_utc=now,
            status='blocked' if blocked else 'incomplete', fixture=fixture, match_conditions=conditions,
            evidence_mode=mode, snapshot_checks_passed=bool(snapshot_passed and conditions and
                conditions.all_passed and checks['schedule'].status == 'passed'), checks=checks, local_data=local_data,prepared_input=prepared_input)

    @staticmethod
    def _inspect_evidence(fixture, evidence, now, checks):
        if type(evidence) is PreparationEvidence and evidence.expectation is None and evidence.declaration is None:
            return None, False
        # Lazy import: a schedule-only deployment reports missing evidence without
        # requiring a domain checkout. No runtime path discovery or sys.path changes.
        from .input_snapshot_contract import (
            InputSnapshotDeclaration, InputSnapshotExpectation, check_input_snapshot,
        )
        if type(evidence) is not PreparationEvidence:
            raise ValueError('INVALID_SERVER_EVIDENCE')
        expected, declaration = evidence.expectation, evidence.declaration
        if declaration is not None:
            if type(declaration) is not InputSnapshotDeclaration:
                raise ValueError('INVALID_SERVER_EVIDENCE')
            checks['snapshot'] = check('passed', 'SNAPSHOT_PRESENT')
        if expected is None:
            checks['configuration_association'] = check('unknown', 'INPUT_EXPECTATION_MISSING')
            return declaration.evidence_mode if declaration else None, False
        if type(expected) is not InputSnapshotExpectation:
            raise ValueError('INVALID_SERVER_EVIDENCE')
        target = expected.fixture
        # This link is supplied independently by trusted server code. Do not build
        # a domain ID/revision or fabricate an Observation from a provider timestamp.
        linked = (type(evidence.provider_match_id) is int and type(evidence.provider_season_id) is int
            and evidence.provider_match_id == fixture.provider_match_id
            and evidence.provider_season_id == fixture.season_id
            and (target.season, target.home_team_id, target.away_team_id, target.kickoff_at_utc) ==
                (fixture.season_label, fixture.home_team.canonical_team_id,
                 fixture.away_team.canonical_team_id, fixture.kickoff_at_utc)
            and target.status == {'TIMED': 'scheduled', 'SCHEDULED': 'scheduled',
                                  'POSTPONED': 'postponed', 'CANCELLED': 'cancelled'}[fixture.status]
            and (fixture.kickoff_at_utc is None or target.timezone_verified))
        checks['fixture_link'] = check('passed' if linked else 'blocked',
            'FIXTURE_LINK_MATCHED' if linked else 'FIXTURE_LINK_MISMATCH')
        if declaration is None:
            return None, False
        result = check_input_snapshot(declaration, expected, clock=lambda: now)
        for name in INPUT_FIELDS:
            value = getattr(result, name)
            checks[name] = check(value.status, value.reason_code)
        if result.input_status is not None:
            ready = result.input_status.core_ready
            checks['core_features'] = check('passed' if ready else 'missing',
                'CORE_FEATURES_READY' if ready else 'CORE_FEATURES_MISSING')
        return declaration.evidence_mode, linked and all(checks[n].status == 'passed' for n in INPUT_FIELDS)


router = APIRouter(prefix='/api/v1/upcoming-fixtures')


@router.get('/{provider_match_id}/preparation', response_model=PreparationResponse)
async def prediction_preparation(request: Request,
        provider_match_id: int = Path(gt=0, le=9_007_199_254_740_991)):
    if request.query_params:
        raise HTTPException(400, 'PREPARATION_ACCEPTS_MATCH_ID_ONLY')
    async for chunk in request.stream():
        if chunk:
            raise HTTPException(400, 'PREPARATION_ACCEPTS_MATCH_ID_ONLY')
    # Keep synchronous schedule/evidence I/O off the event loop.
    from starlette.concurrency import run_in_threadpool
    try:
        service=request.app.state.preparation_service
        include=False
        if service.prepared_input_enabled:
            from .admin_auth import require_admin
            try:require_admin(request);include=True
            except HTTPException as error:
                if error.status_code not in (401,403):raise
        # Public summary access is unchanged; only an explicit local mode and an
        # administrator session can receive the additional candidate projection.
        return await run_in_threadpool(service.inspect,provider_match_id,include_prepared_input=include)
    except Exception:
        return JSONResponse({'error': 'PREPARATION_SERVICE_UNAVAILABLE'}, status_code=503)
