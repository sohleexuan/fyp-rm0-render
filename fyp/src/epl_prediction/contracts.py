"""Immutable, validated in-memory inputs. No source or model acquisition.

Timezone rules come from the installed standard-library ZoneInfo provider.
Provenance records are caller-supplied evidence, not independently authenticated.
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class FeatureError(ValueError):
    """Stable error code without embedding source payloads or resource paths."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def require(condition, code):
    if not condition:
        raise FeatureError(code)


def text(value):
    require(type(value) is str and bool(value.strip()) and not any(ord(c) < 32 for c in value), 'INVALID_TEXT')


def instant(value):
    """Capture a validated zero-offset instant without retaining its timezone.

    Read the caller's offset once, then use only the captured built-in UTC value.
    Source-calendar dates and separately supplied timezone evidence are unchanged.
    """
    require(type(value) is datetime and value.tzinfo is not None and value.utcoffset() == timedelta(0),
            'INVALID_TIMESTAMP')
    return value.replace(tzinfo=timezone.utc, fold=0)


def calendar_date(value):
    require(type(value) is date, 'INVALID_DATE')


def season(value):
    require(type(value) is str and re.fullmatch(r'[0-9]{4}/[0-9]{2}', value) is not None, 'INVALID_SEASON')
    require(1900 <= int(value[:4]) <= 9998 and int(value[5:]) == (int(value[:4]) + 1) % 100, 'INVALID_SEASON')


def season_date(value, season_name):
    calendar_date(value)
    year = int(season_name[:4])
    require(date(year, 7, 1) <= value <= date(year + 1, 8, 31), 'DATE_OUTSIDE_SEASON')


def team(value):
    require(type(value) is str and re.fullmatch(r'[A-Za-z0-9_-]+', value) is not None, 'INVALID_IDENTITY')


def match_identity(season_name, home, away):
    season(season_name)
    team(home)
    team(away)
    require(home != away, 'INVALID_IDENTITY')
    return f'EPL_{season_name.replace("/", "_")}_{home}_{away}'


def identity(value, season_name, home, away):
    require(value == match_identity(season_name, home, away), 'INVALID_IDENTITY')


@dataclass(frozen=True, order=True)
class MatchIdentity:
    """Authoritative match identity; the legacy display ID is not injective."""
    competition: str
    season: str
    home_team_id: str
    away_team_id: str

    def __post_init__(self):
        require(self.competition == 'EPL', 'INVALID_IDENTITY')
        match_identity(self.season, self.home_team_id, self.away_team_id)


def revision(value):
    require(type(value) is int and value > 0, 'INVALID_REVISION')


def count(value, *, nullable=False):
    require((nullable and value is None) or (type(value) is int and value >= 0), 'INVALID_COUNT')


def collection(value, item_type):
    require(type(value) is tuple and all(type(v) is item_type for v in value), 'INVALID_COLLECTION')


def boolean(value):
    require(type(value) is bool, 'INVALID_BOOLEAN')


@dataclass(frozen=True)
class Observation:
    source_id: str
    receipt_id: str
    first_observed_at: datetime
    ingested_at: datetime
    provider_published_at: datetime | None = None

    def __post_init__(self):
        text(self.source_id)
        text(self.receipt_id)
        object.__setattr__(self, 'first_observed_at', instant(self.first_observed_at))
        object.__setattr__(self, 'ingested_at', instant(self.ingested_at))
        require(self.ingested_at >= self.first_observed_at, 'INVALID_TIMESTAMP_ORDER')
        if self.provider_published_at is not None:
            object.__setattr__(self, 'provider_published_at', instant(self.provider_published_at))

    @property
    def usable_at(self):
        # A provider timestamp can delay eligibility, never backdate system knowledge.
        return max(self.first_observed_at, self.ingested_at,
                   self.provider_published_at or self.first_observed_at)


def observed(value):
    require(type(value) is Observation, 'INVALID_OBSERVATION')


@dataclass(frozen=True)
class FixtureRevision:
    fixture_id: str
    revision: int
    season: str
    home_team_id: str
    away_team_id: str
    match_date: date
    kickoff_at_utc: datetime | None
    status: str
    source_timezone: str | None
    timezone_verified: bool
    timezone_evidence: str | None
    observation: Observation

    def __post_init__(self):
        identity(self.fixture_id, self.season, self.home_team_id, self.away_team_id)
        revision(self.revision)
        season_date(self.match_date, self.season)
        require(self.status in ('scheduled', 'postponed', 'cancelled', 'in_progress', 'completed'), 'INVALID_STATUS')
        boolean(self.timezone_verified)
        observed(self.observation)
        if self.kickoff_at_utc is not None:
            object.__setattr__(self, 'kickoff_at_utc', instant(self.kickoff_at_utc))
        if self.timezone_evidence is not None:
            text(self.timezone_evidence)
        if self.timezone_verified:
            require(self.source_timezone is not None and self.timezone_evidence is not None, 'TIME_PROVENANCE_UNVERIFIED')
        if self.source_timezone is not None:
            text(self.source_timezone)
            try:
                zone = ZoneInfo(self.source_timezone)
            except (ZoneInfoNotFoundError, ValueError):
                raise FeatureError('INVALID_TIMEZONE') from None
            if self.kickoff_at_utc is not None:
                require(self.kickoff_at_utc.astimezone(zone).date() == self.match_date, 'TIME_DATE_CONFLICT')

    @property
    def structured_identity(self):
        return MatchIdentity('EPL', self.season, self.home_team_id, self.away_team_id)


@dataclass(frozen=True)
class FixtureTimeline:
    fixture_id: str
    revisions: tuple[FixtureRevision, ...]

    def __post_init__(self):
        text(self.fixture_id)
        collection(self.revisions, FixtureRevision)
        require(all(r.fixture_id == self.fixture_id for r in self.revisions), 'INVALID_IDENTITY')
        require(len({r.structured_identity for r in self.revisions}) <= 1,
                'REVISION_IDENTITY_CONFLICT')


@dataclass(frozen=True)
class ResultRevision:
    revision: int
    match_date: date
    completed_at_utc: datetime
    home_goals: int
    away_goals: int
    observation: Observation

    def __post_init__(self):
        revision(self.revision)
        calendar_date(self.match_date)
        object.__setattr__(self, 'completed_at_utc', instant(self.completed_at_utc))
        count(self.home_goals)
        count(self.away_goals)
        observed(self.observation)
        require(self.observation.first_observed_at >= self.completed_at_utc, 'RESULT_BEFORE_COMPLETION')


@dataclass(frozen=True)
class ShotsRevision:
    revision: int
    home_shots: int | None
    away_shots: int | None
    home_shots_on_target: int | None
    away_shots_on_target: int | None
    observation: Observation

    def __post_init__(self):
        revision(self.revision)
        observed(self.observation)
        for side in ('home', 'away'):
            shots, target = getattr(self, side + '_shots'), getattr(self, side + '_shots_on_target')
            count(shots, nullable=True)
            count(target, nullable=True)
            require(shots is None or target is None or target <= shots, 'SHOTS_CONFLICT')


@dataclass(frozen=True)
class HistoricalMatch:
    match_id: str
    season: str
    home_team_id: str
    away_team_id: str
    results: tuple[ResultRevision, ...]
    shots: tuple[ShotsRevision, ...]

    def __post_init__(self):
        identity(self.match_id, self.season, self.home_team_id, self.away_team_id)
        collection(self.results, ResultRevision)
        collection(self.shots, ShotsRevision)
        for result in self.results:
            season_date(result.match_date, self.season)

    @property
    def structured_identity(self):
        return MatchIdentity('EPL', self.season, self.home_team_id, self.away_team_id)


@dataclass(frozen=True)
class CoverageRevision:
    """Attested complete prior-date match inventory, as known at this receipt.

    This is a necessary input assertion, not proof supplied by Stage 1a. It
    distinguishes a truly empty season from unavailable/incomplete result data.
    """
    revision: int
    season: str
    before_date: date
    expected_match_ids: tuple[str, ...]
    complete: bool
    observation: Observation

    def __post_init__(self):
        revision(self.revision)
        season(self.season)
        season_date(self.before_date, self.season)
        collection(self.expected_match_ids, str)
        for match_id in self.expected_match_ids:
            text(match_id)
            require(match_id.startswith(f'EPL_{self.season.replace("/", "_")}_'), 'INVALID_IDENTITY')
        require(len(set(self.expected_match_ids)) == len(self.expected_match_ids), 'DUPLICATE_MATCH')
        boolean(self.complete)
        observed(self.observation)


@dataclass(frozen=True)
class HistorySnapshot:
    snapshot_id: str
    known_team_ids: tuple[str, ...]
    matches: tuple[HistoricalMatch, ...]
    coverage: tuple[CoverageRevision, ...]

    def __post_init__(self):
        text(self.snapshot_id)
        collection(self.known_team_ids, str)
        for value in self.known_team_ids:
            team(value)
        require(len(set(self.known_team_ids)) == len(self.known_team_ids), 'DUPLICATE_TEAM')
        collection(self.matches, HistoricalMatch)
        collection(self.coverage, CoverageRevision)


@dataclass(frozen=True, order=True)
class RevisionRef:
    entity_id: str
    group: str
    revision: int
    source_id: str
    receipt_id: str
    structured_identity: MatchIdentity | None = None


@dataclass(frozen=True)
class Receipt:
    reference: RevisionRef
    observation: Observation
    payload_sha256: str


@dataclass(frozen=True)
class AuditEnvelope:
    source_snapshot_id: str
    known_team_ids: tuple[str, ...]
    receipts: tuple[Receipt, ...]


@dataclass(frozen=True)
class FeatureSnapshot:
    schema_version: str
    policy_version: str
    fixture_id: str
    fixture_revision: int
    history_date_exclusive: date
    information_cutoff_utc: datetime
    feature_names: tuple[str, ...]
    feature_values: tuple[float | int | None, ...]
    diagnostics: tuple[tuple[str, object], ...]
    selected_revisions: tuple[RevisionRef, ...]
    warnings: tuple[str, ...]
    audit: AuditEnvelope
    fixture: FixtureRevision
    final_test_authorized: bool = False

    def __post_init__(self):
        require(self.final_test_authorized is False, 'NON_AUTHORIZING_CONTRACT')
        object.__setattr__(self, 'information_cutoff_utc', instant(self.information_cutoff_utc))

    @property
    def feature_map(self):
        return dict(zip(self.feature_names, self.feature_values, strict=True))
