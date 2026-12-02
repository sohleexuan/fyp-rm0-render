"""FR3 input inspection and administrator-initiated strict receipt preparation.

The application factory injects the server-owned local history adapter. Other
callers can inject an evidence reader or retain explicit missing evidence.
The browser supplies only a provider match ID, never evidence or feature values.
"""
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path as FilePath
import re
from typing import TYPE_CHECKING, Callable, Literal, Protocol

from fastapi import APIRouter, Depends, HTTPException, Path, Request
from fastapi.responses import JSONResponse

from pydantic import Field
from .admin_auth import require_admin
from .source_archive import SourceArchiveError

from .upcoming import DTO, MatchConditionChecks, UpcomingFixture, check_match_conditions, schedule_allows_preparation
from .current_season import CurrentSeasonSummary
from .provider_input import ProviderObservedChecks
from .prepared_comparison import PreparedInput,project_prepared_input

if TYPE_CHECKING:
    from epl_prediction.contracts import FeatureSnapshot
    from .freshness import FreshnessEvidence
    from .source_authentication import AuthenticationResult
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


class ScoreArchiveSummary(DTO):
    """Read-back status without raw captures, match rows or version identifiers."""
    cutoff_utc: datetime
    matches_verified: int
    capture_count: int
    missing_actual_full_time_utc: int
    independent_coverage_verified: Literal[False] = False


@dataclass(frozen=True)
class PreparationEvidence:
    provider_match_id: int
    provider_season_id: int
    expectation: 'InputSnapshotExpectation | None' = None
    declaration: 'InputSnapshotDeclaration | None' = None
    local_data: LocalDataSummary | None = None
    source_archive: dict | None = None
    failure_reason: str | None = None
    score_archive: ScoreArchiveSummary | None = None
    freshness_reader: 'Callable[[FeatureSnapshot], FreshnessEvidence | None] | None' = None
    authentication_reader: 'Callable[[FeatureSnapshot], AuthenticationResult] | None' = None


class EvidenceReader(Protocol):
    def read(self, fixture: UpcomingFixture) -> PreparationEvidence | None: ...


class MissingEvidenceReader:
    def read(self, fixture):
        return None


class PreparationCheck(DTO):
    status: Literal['passed', 'blocked', 'missing', 'unknown']
    reason_code: str


class FreshnessItemCheck(PreparationCheck):
    revision_status: Literal['passed', 'blocked', 'unknown']
    revision_reason_code: str
    policy_status: Literal['passed', 'unknown']
    policy_reason_code: str


class CaptureCheck(PreparationCheck):
    role: Literal['season_fixtures', 'season_results_csv', 'historical_completions', 'coverage_gap']
    capture_id: str = Field(pattern=r'^[A-Za-z0-9_-]{1,128}$')


class SourceCheck(PreparationCheck):
    evidence: list[CaptureCheck]


class StrictSnapshotIdentity(DTO):
    information_cutoff_utc: datetime
    feature_snapshot_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    history_match_count: int = Field(ge=0)
    home_form_ppg_5: float | None = Field(default=None, ge=0, le=3)
    away_form_ppg_5: float | None = Field(default=None, ge=0, le=3)


class PreparationResponse(DTO):
    schema_version: Literal['prediction-preparation-v1'] = 'prediction-preparation-v1'
    provider_match_id: int
    checked_at_utc: datetime
    status: Literal['passed', 'blocked', 'incomplete']
    fixture: UpcomingFixture | None
    match_conditions: MatchConditionChecks | None
    evidence_mode: Literal['synthetic_test', 'prospective_unverified'] | None
    snapshot_checks_passed: bool
    strict_snapshot: StrictSnapshotIdentity | None = None
    checks: dict[str, PreparationCheck]
    model_tasks: dict[Literal['wdl', 'ou', 'goals'], PreparationCheck] = Field(default_factory=dict)
    source_authentication_items: dict[Literal['football-data.org', 'football-data.co.uk', 'oddspapi'],
                                      SourceCheck] = Field(default_factory=dict)
    freshness_items: dict[Literal['target_fixture', 'history_inventory', 'scores', 'shots', 'completion_times'],
                          FreshnessItemCheck] = Field(default_factory=dict)
    local_data: LocalDataSummary | None = None
    score_archive: ScoreArchiveSummary | None = None
    predictions_available: Literal[False] = False
    prediction_reason: Literal['PREDICTION_DISPATCH_DISABLED'] = 'PREDICTION_DISPATCH_DISABLED'
    inference_boundary: Literal['disabled'] = 'disabled'
    prepared_input: PreparedInput | None = None
    can_prepare_strict_inputs: bool = False


def check(status, reason):
    return PreparationCheck(status=status, reason_code=reason)


INPUT_FIELDS = ('contract', 'fixture_association', 'configuration_association',
                'input_availability', 'time_order', 'retrieval_time')


def registered_model_check(control=None, artifact_root=None):
    """Use this host's selected registry, lazily opening the packaged one in the standalone app."""
    development_root = FilePath(__file__).resolve().parents[4]
    root = development_root.parent / 'fyp' if artifact_root is None else artifact_root

    def inspect(declaration):
        from .model_compatibility import check_model_compatibility, unavailable_model_check
        current = control
        if current is None:
            from .retained_model_control import build_retained_control
            try:
                current = build_retained_control(development_root)
            except (OSError, ValueError, KeyError) as error:
                return unavailable_model_check(error)
        return check_model_compatibility(current, root, declaration)

    return inspect


class PreparationService:
    def __init__(self, upcoming, evidence_reader=None, *, prepared_input_enabled=False, model_check=None,
                 strict_schedule=False):
        if type(prepared_input_enabled)is not bool:raise ValueError('INVALID_PREPARED_INPUT_MODE')
        self.upcoming = upcoming
        self.evidence_reader = MissingEvidenceReader() if evidence_reader is None else evidence_reader
        self.prepared_input_enabled=prepared_input_enabled
        self.model_check = model_check
        self.strict_schedule = strict_schedule

    def inspect(self, match_id,*,include_prepared_input=False):
        response, _ = self.inspect_with_evidence(match_id, include_prepared_input=include_prepared_input)
        return response

    def prepare(self, match_id):
        from .strict_history import StrictFixtureSource, StrictHistoryReader

        store = getattr(self.evidence_reader, 'prepared_store', None)
        if store is None:
            raise SourceArchiveError('STRICT_PREPARATION_NOT_CONFIGURED')
        before = self.inspect(match_id)
        if not self.needs_preparation(before):
            return before

        def validate(selection):
            reader = StrictHistoryReader(self.upcoming.clock, StrictFixtureSource({match_id: selection}))
            inspector = PreparationService(self.upcoming, reader, model_check=self.model_check,
                                           strict_schedule=True)
            result = inspector.inspect(match_id)
            if (result.fixture is None or result.fixture.model_dump(exclude={'condition_checks'})
                    != before.fixture.model_dump(exclude={'condition_checks'})):
                raise SourceArchiveError('FIXTURE_IDENTITY_CHANGED')
            return result

        return store.prepare(before.fixture, validate)

    @staticmethod
    def needs_preparation(response):
        return bool(response.match_conditions and response.match_conditions.all_passed
                    and response.checks['schedule'].status == 'passed'
                    and response.checks['snapshot'].reason_code == 'STRICT_HISTORY_EVIDENCE_MISSING')

    def inspect_with_evidence(self, match_id, *, include_prepared_input=False):
        """Return the checked declaration to trusted callers in the same process."""
        schedule = self.upcoming.cached_fixtures()
        fixture = next((f for f in schedule.items if f.provider_match_id == match_id), None)
        checks = {
            'schedule': check('passed', 'SCHEDULE_ACCEPTED_FIXTURE' if schedule.state == 'stale' else 'SCHEDULE_CURRENT')
                        if schedule_allows_preparation(schedule, strict=self.strict_schedule)
                        else check('unknown', 'SCHEDULE_STALE' if schedule.state == 'stale' else 'SCHEDULE_UNAVAILABLE'),
            'fixture_link': check('unknown', 'FIXTURE_LINK_MISSING'),
            'snapshot': check('missing', 'SNAPSHOT_MISSING'),
            **{name: check('unknown', 'SNAPSHOT_CHECK_UNAVAILABLE') for name in INPUT_FIELDS},
            'core_features': check('unknown', 'CORE_FEATURES_UNVERIFIED'),
            'freshness': check('unknown', 'FRESHNESS_INPUT_UNAVAILABLE'),
            'source_authentication': check('unknown', 'SOURCE_AUTHENTICATION_UNVERIFIED'),
            'model': check('unknown', 'MODEL_EVIDENCE_UNVERIFIED'),
        }
        mode, snapshot_passed, local_data, score_archive = None, False, None, None
        evidence = None
        # A strict snapshot has its own freshness check. The accepted listing supplies the fixture identity.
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
                if type(evidence) is PreparationEvidence:
                    score_archive = evidence.score_archive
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
        model_tasks, freshness_items, authentication_items = {}, {}, {}
        if snapshot_passed and conditions.all_passed:
            declaration = evidence.declaration
            from .freshness import check_freshness
            try:
                revisions = (evidence.freshness_reader(declaration.snapshot)
                             if evidence.freshness_reader is not None else None)
                freshness = check_freshness(declaration.snapshot, revisions)
                checks['freshness'] = check(freshness.status, freshness.reason_code)
                freshness_items = freshness.freshness_items
            except Exception:
                checks['freshness'] = check('unknown', 'FRESHNESS_EVIDENCE_INVALID')
            if evidence.authentication_reader is not None:
                try:
                    authentication = evidence.authentication_reader(declaration.snapshot)
                    authentication_items = {name: SourceCheck.model_validate(item)
                                            for name, item in authentication.items.items()}
                    checks['source_authentication'] = check(authentication.status, authentication.reason_code)
                except Exception:
                    checks['source_authentication'] = check('unknown', 'SOURCE_AUTHENTICATION_UNVERIFIED')
            if self.model_check is not None:
                try:
                    result = self.model_check(declaration)
                    checks['model'] = check(result.status, result.reason_code)
                    model_tasks = result.model_tasks
                except Exception:
                    checks['model'] = check('unknown', 'MODEL_VERSION_UNVERIFIED')
            finished = self.upcoming.clock()
            conditions = check_match_conditions(fixture, finished)
            if finished < now or not conditions.all_passed:
                mode, snapshot_passed = self._inspect_evidence(fixture, evidence, finished, checks)
                if not snapshot_passed or not conditions.all_passed:
                    checks['model'] = check('unknown', 'MODEL_EVIDENCE_UNVERIFIED')
                    model_tasks, freshness_items, authentication_items = {}, {}, {}
            now = finished
        if not snapshot_passed or not conditions or not conditions.all_passed:
            checks['freshness'] = check('unknown', 'FRESHNESS_INPUT_UNAVAILABLE')
            checks['source_authentication'] = check('unknown', 'SOURCE_AUTHENTICATION_UNVERIFIED')
        if fixture is not None:
            fixture = fixture.model_copy(update={'condition_checks': conditions})
        blocked = any(c.status == 'blocked' for c in checks.values()) or (
            conditions is not None and any(c.status == 'blocked' for c in
                (conditions.kickoff, conditions.match_status, conditions.team_mapping)))
        prepared_input=None
        if self.prepared_input_enabled and include_prepared_input and fixture is not None and evidence is not None and checks['schedule'].status=='passed':
            try:prepared_input=project_prepared_input(fixture,evidence,now)
            except Exception:pass  # Never expose malformed candidates or raw errors.
        admitted = bool(snapshot_passed and conditions and conditions.all_passed and checks['schedule'].status == 'passed')
        identity = None
        if admitted:
            snapshot = evidence.declaration.snapshot
            features = snapshot.feature_map
            identity = StrictSnapshotIdentity(
                information_cutoff_utc=snapshot.information_cutoff_utc,
                feature_snapshot_sha256=evidence.declaration.feature_snapshot_sha256,
                history_match_count=sum(ref.group == 'result' for ref in snapshot.selected_revisions),
                home_form_ppg_5=features.get('home_form_ppg_5'),
                away_form_ppg_5=features.get('away_form_ppg_5'),
            )
        state = 'blocked' if blocked else 'incomplete'
        if admitted and all(item.status == 'passed' for item in checks.values()):
            state = 'passed'
        response = PreparationResponse(provider_match_id=match_id, checked_at_utc=now,
            status=state, fixture=fixture, match_conditions=conditions,
            evidence_mode=mode, snapshot_checks_passed=admitted, strict_snapshot=identity, checks=checks,
            model_tasks=model_tasks, freshness_items=freshness_items, source_authentication_items=authentication_items,
            local_data=local_data, score_archive=score_archive, prepared_input=prepared_input)
        return response, evidence

    def admit_local_strict(self, match_id, fixture):
        response, evidence = self.inspect_with_evidence(match_id)
        if response.fixture is None or response.fixture.model_dump(exclude={'condition_checks'}) != fixture.model_dump(
                exclude={'condition_checks'}):
            return None, 'FIXTURE_IDENTITY_CHANGED'
        if response.status != 'passed':
            failed = next((item for item in response.checks.values() if item.status == 'blocked'), None)
            if failed is None:
                failed = next((item for item in response.checks.values() if item.status != 'passed'), None)
            if failed is not None:
                return None, failed.reason_code
            return None, 'MATCH_CONDITIONS_BLOCKED'
        if response.evidence_mode != 'prospective_unverified':
            return None, 'STRICT_REAL_INPUT_REQUIRED'
        return evidence, None

    @staticmethod
    def _inspect_evidence(fixture, evidence, now, checks):
        if type(evidence) is PreparationEvidence and evidence.expectation is None and evidence.declaration is None:
            if evidence.failure_reason is not None:
                checks['snapshot'] = check('blocked', evidence.failure_reason)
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
        for name in (*INPUT_FIELDS, 'freshness', 'source_authentication'):
            value = getattr(result, name)
            checks[name] = check(value.status, value.reason_code)
        if result.input_status is not None:
            ready = result.input_status.core_ready
            checks['core_features'] = check('passed' if ready else 'missing',
                'CORE_FEATURES_READY' if ready else 'CORE_FEATURES_MISSING')
        return declaration.evidence_mode, linked and all(checks[n].status == 'passed' for n in INPUT_FIELDS)


router = APIRouter(prefix='/api/v1/upcoming-fixtures')
strict_admin_router = APIRouter(prefix='/api/v1/upcoming-fixtures')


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
        has_store = getattr(getattr(service, 'evidence_reader', None), 'prepared_store', None) is not None
        if service.prepared_input_enabled or has_store:
            try:require_admin(request);include=True
            except HTTPException as error:
                if error.status_code not in (401,403):raise
        # Public summary access is unchanged; only an explicit local mode and an
        # administrator session can receive the additional candidate projection.
        response = await run_in_threadpool(service.inspect,provider_match_id,include_prepared_input=include)
        response.can_prepare_strict_inputs = include and has_store and service.needs_preparation(response)
        return response
    except Exception:
        return JSONResponse({'error': 'PREPARATION_SERVICE_UNAVAILABLE'}, status_code=503)


@strict_admin_router.post('/{provider_match_id}/preparation', response_model=PreparationResponse,
             dependencies=[Depends(require_admin)])
async def prepare_strict_forecast(request: Request,
        provider_match_id: int = Path(gt=0, le=9_007_199_254_740_991)):
    from starlette.concurrency import run_in_threadpool
    from .development_preview import empty_body
    await empty_body(request)
    try:
        return await run_in_threadpool(request.app.state.preparation_service.prepare, provider_match_id)
    except SourceArchiveError as error:
        from .source_archive import UnverifiedModelInputs
        if isinstance(error, UnverifiedModelInputs):
            return JSONResponse({'error': error.code, 'missing_inputs': error.fields}, status_code=409)
        code = error.code
        if not isinstance(code, str) or re.fullmatch(r'[A-Z][A-Z0-9_]{0,79}', code) is None:
            code = 'STRICT_PREPARATION_FAILED'
        return JSONResponse({'error': code}, status_code=409)
