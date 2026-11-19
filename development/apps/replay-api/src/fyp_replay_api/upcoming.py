"""Allowlisted EPL fixture adapter. No replay, database or prediction dependencies."""
import base64
import csv
import hashlib
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import json
import os
from pathlib import Path
import re
import socket
from threading import Lock
from typing import Callable, Literal, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from fastapi import APIRouter, Query, Request as AppRequest
from pydantic import BaseModel, ConfigDict, SecretStr

UTC = timezone.utc
ENDPOINT = "https://api.football-data.org/v4/competitions/PL/matches"
ATTRIBUTION = "Football data provided by the Football-Data.org API"


def utc_now():
    return datetime.now(UTC)


class ProviderFailure(Exception):
    def __init__(self, code: str, retry_after: int = 60, *, http_status: int | None = None):
        super().__init__(code)  # Never retain provider bodies, headers or credentials in errors.
        self.code, self.retry_after = code, retry_after
        self.http_status = http_status


class Provider(Protocol):
    def fetch_matches(self, start: date, end: date) -> dict: ...


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Never forward X-Auth-Token to another URL.


class FootballDataClient:
    def __init__(self, api_key: str | None = None, max_requests: int | None = None):
        self._key = SecretStr(api_key or "")
        self.request_count = 0
        self._max_requests = max_requests
        self._request_lock = Lock()
        self.halted = False
        self._halt_reason = None

    def fetch_matches(self, start: date, end: date) -> dict:
        return self._fetch({'dateFrom': start.isoformat(), 'dateTo': end.isoformat()})

    def fetch_season_matches(self, year: int | None = None) -> dict:
        if year is not None and (type(year) is not int or not 1900 <= year <= 9998):
            raise ProviderFailure('INVALID_SEASON')
        return self._fetch({} if year is None else {'season': year})

    def fetch_season_capture(self, year: int | None = None) -> dict:
        """Return the exact successful HTTP body and its actual observation times."""
        if year is not None and (type(year) is not int or not 1900 <= year <= 9998):
            raise ProviderFailure('INVALID_SEASON')
        return self._fetch({} if year is None else {'season': year}, capture=True)

    def _fetch(self, query, *, capture=False):
        with self._request_lock:
            if self.halted:
                raise ProviderFailure(self._halt_reason or 'PROVIDER_UNAVAILABLE', 300)
            return self._request(query, capture=True) if capture else self._request(query)

    def _request(self, query, *, capture=False):
        key = self._key.get_secret_value().strip()
        if not key:
            raise ProviderFailure("MISSING_CREDENTIALS", 300)
        if self._max_requests is not None and self.request_count >= self._max_requests:
            raise ProviderFailure("PROVIDER_UNAVAILABLE", 300)
        request = Request(ENDPOINT + ("?" + urlencode(query) if query else ''),
                          headers={"X-Auth-Token": key, "Accept": "application/json"})
        self.request_count += 1
        try:
            if capture:
                started = utc_now()
            with build_opener(NoRedirects()).open(request, timeout=8) as response:
                body = response.read(2_000_001)
                if capture:
                    response_headers = {name.lower(): response.headers[name] for name in
                                        ('Date', 'Content-Type', 'ETag', 'Last-Modified')
                                        if response.headers.get(name) is not None}
                    status = response.status
            if capture:
                received = utc_now()
            if len(body) > 2_000_000:
                raise ProviderFailure("INVALID_RESPONSE")
            payload = json.loads(body)
            if not capture:
                return payload
            canonical = json.dumps(payload, sort_keys=True, separators=(',', ':'),
                                   ensure_ascii=False, allow_nan=False).encode('utf-8')
            return {
                'schema_version': 'source-capture-v1',
                'source': 'football-data.org', 'endpoint': request.full_url,
                'requested_season_year': query.get('season'),
                'request_started_at_utc': started.isoformat(),
                'response_received_at_utc': received.isoformat(),
                'http_status': status, 'response_headers': response_headers,
                'raw_base64': base64.b64encode(body).decode('ascii'),
                'raw_sha256': hashlib.sha256(body).hexdigest(),
                'response_sha256': hashlib.sha256(canonical).hexdigest(),
            }
        except HTTPError as error:
            status = error.code
            if status in (401, 403, 429):
                self.halted = True
            retry = 60
            if error.code == 429:
                value = error.headers.get("Retry-After", "60")
                try:
                    retry = max(60, int(value))
                except ValueError:
                    try:
                        retry = max(60, int((parsedate_to_datetime(value) - utc_now()).total_seconds()))
                    except (ValueError, TypeError, OverflowError):
                        pass
            code = "AUTHENTICATION_FAILED" if error.code in (401, 403) else "RATE_LIMITED" if error.code == 429 else "PROVIDER_UNAVAILABLE"
            if self.halted:
                self._halt_reason = code
            retry = min(retry, 86400)  # Bound malformed headers before datetime arithmetic.
            error.close()
            raise ProviderFailure(code, retry, http_status=status) from None
        except (TimeoutError, socket.timeout):
            raise ProviderFailure("PROVIDER_TIMEOUT") from None
        except URLError as error:
            code = "PROVIDER_TIMEOUT" if isinstance(error.reason, (TimeoutError, socket.timeout)) else "PROVIDER_UNAVAILABLE"
            raise ProviderFailure(code) from None
        except (ValueError, UnicodeError):
            raise ProviderFailure("INVALID_RESPONSE") from None


class DTO(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Team(DTO):
    provider_id: int
    name: str
    short_name: str | None
    canonical_team_id: str | None
    mapping_status: Literal["mapped", "unknown", "ambiguous"]
    provider_updated_at_utc: datetime | None


class FixtureData(DTO):
    provider: Literal["football-data.org"] = "football-data.org"
    competition_id: Literal[2021] = 2021
    competition_code: Literal["PL"] = "PL"
    competition_name: str
    provider_match_id: int
    season_id: int
    season_start_date: date
    season_end_date: date
    season_label: str
    status: Literal["SCHEDULED", "TIMED", "POSTPONED", "CANCELLED"]
    provider_utc_date: datetime | None
    kickoff_at_utc: datetime | None
    provider_updated_at_utc: datetime | None
    home_team: Team
    away_team: Team
    matchday: int | None
    predictions_available: Literal[False] = False


class ConditionCheck(DTO):
    status: Literal["passed", "blocked", "unknown"]
    reason_code: Literal[
        "KICKOFF_CONFIRMED_FUTURE", "KICKOFF_NOT_FUTURE", "KICKOFF_UNCONFIRMED",
        "STATUS_PRE_MATCH_ALLOWED", "STATUS_NOT_PRE_MATCH_ALLOWED",
        "TEAM_MAPPING_VALID_DISTINCT", "TEAM_MAPPING_MISSING",
        "TEAM_MAPPING_AMBIGUOUS", "TEAM_MAPPING_SAME_CANONICAL_ID",
    ]


class MatchConditionChecks(DTO):
    checked_at_utc: datetime
    kickoff: ConditionCheck
    match_status: ConditionCheck
    team_mapping: ConditionCheck
    all_passed: bool


class UpcomingFixture(FixtureData):
    condition_checks: MatchConditionChecks


def check_match_conditions(item: FixtureData, now: datetime) -> MatchConditionChecks:
    """Pure checks on validated schedule data, never prediction/feature readiness."""
    if item.kickoff_at_utc is None or item.status != "TIMED":
        kickoff = ConditionCheck(status="unknown", reason_code="KICKOFF_UNCONFIRMED")
    elif item.kickoff_at_utc <= now:
        kickoff = ConditionCheck(status="blocked", reason_code="KICKOFF_NOT_FUTURE")
    else:
        kickoff = ConditionCheck(status="passed", reason_code="KICKOFF_CONFIRMED_FUTURE")
    allowed = item.status in {"SCHEDULED", "TIMED"}
    match_status = ConditionCheck(status="passed" if allowed else "blocked",
        reason_code="STATUS_PRE_MATCH_ALLOWED" if allowed else "STATUS_NOT_PRE_MATCH_ALLOWED")
    teams = (item.home_team, item.away_team)
    if any(t.mapping_status == "ambiguous" for t in teams):
        mapping = ConditionCheck(status="blocked", reason_code="TEAM_MAPPING_AMBIGUOUS")
    elif any(t.mapping_status != "mapped" or not t.canonical_team_id
             or re.fullmatch(r"[a-z0-9_]+", t.canonical_team_id) is None for t in teams):
        mapping = ConditionCheck(status="unknown", reason_code="TEAM_MAPPING_MISSING")
    elif item.home_team.canonical_team_id == item.away_team.canonical_team_id:
        mapping = ConditionCheck(status="blocked", reason_code="TEAM_MAPPING_SAME_CANONICAL_ID")
    else:
        mapping = ConditionCheck(status="passed", reason_code="TEAM_MAPPING_VALID_DISTINCT")
    return MatchConditionChecks(checked_at_utc=now, kickoff=kickoff, match_status=match_status,
        team_mapping=mapping, all_passed=all(c.status == "passed" for c in (kickoff, match_status, mapping)))


class UpcomingResponse(DTO):
    schema_version: Literal["upcoming-fixtures-v1"] = "upcoming-fixtures-v1"
    source: Literal["football-data.org"] = "football-data.org"
    schedule_mode: Literal["provider", "archive"] = "provider"
    state: Literal["available", "empty", "stale", "unavailable"]
    issue: str | None
    retrieved_at_utc: datetime | None
    checked_at_utc: datetime
    next_refresh_at_utc: datetime | None
    window_start_date: date
    window_end_date_exclusive: date
    cached: bool
    warnings: list[str]
    items: list[UpcomingFixture]


def schedule_allows_preparation(listing, *, strict=False):
    return listing.state in ('available', 'empty') or (
        strict and listing.state == 'stale' and listing.issue == 'CACHE_EXPIRED')


def identifier(value):
    if type(value) is not int or not 0 < value <= 9_007_199_254_740_991:
        raise ValueError("Invalid identifier")
    return value


def text(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 300 or any(ord(c) < 32 for c in value):
        raise ValueError("Invalid text")
    return value.strip()


def timestamp(value):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Invalid timestamp")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise ValueError("UTC required")
    return parsed.astimezone(UTC)


class TeamAliases(dict):
    """Local name aliases plus explicit, ID-and-name-bound provider identities."""
    def __init__(self):
        super().__init__()
        self.provider_mappings = {}


def load_aliases():
    aliases = TeamAliases()
    directory = Path(__file__).resolve().parents[2] / 'config'
    with (directory / "team_aliases.csv").open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            for name in (row["source_name"], row["canonical_name"]):
                aliases.setdefault(name.casefold(), set()).add(row["team_id"])
    known = set().union(*aliases.values())
    registry = json.loads((directory / 'local-team-identities.json').read_text(encoding='utf-8'))
    if registry['version'] != 'development-team-identities-v1':
        raise ValueError('Invalid local identity version')
    local_ids = set()
    for entry in registry['teams']:
        canonical = entry['team_id']
        if re.fullmatch('[a-z0-9_]+', canonical) is None or canonical in known | local_ids or entry['in_training_roster'] is not False:
            raise ValueError('Conflicting local identity')
        identifier(entry['provider_id'])
        local_ids.add(canonical)
    known.update(local_ids)
    with (directory / 'provider-team-mappings.csv').open(encoding='utf-8-sig', newline='') as source:
        for row in csv.DictReader(source):
            provider_id = identifier(int(row['provider_team_id']))
            canonical = row['canonical_team_id']
            if canonical not in known or provider_id in aliases.provider_mappings:
                raise ValueError('Conflicting or unknown explicit team mapping')
            if canonical in local_ids and not any(e['team_id'] == canonical and e['provider_id'] == provider_id
                    and e['provider_name'] == row['provider_name'] for e in registry['teams']):
                raise ValueError('Local provider identity mismatch')
            aliases.provider_mappings[provider_id] = (text(row['provider_name']).casefold(), canonical)
    return aliases


def mapping_digest(aliases):
    value = {'names': {k: sorted(v) for k, v in aliases.items()},
             'provider': getattr(aliases, 'provider_mappings', {}), 'version': 'development-team-map-v2'}
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def team(value, aliases):
    name = text(value["name"])
    short = text(value["shortName"]) if value.get("shortName") is not None else None
    matches = set().union(*(aliases.get(n.casefold(), set()) for n in (name, short) if n))
    provider_id = identifier(value['id'])
    provider_mappings = getattr(aliases, 'provider_mappings', {})
    explicit = provider_mappings.get(provider_id)
    if explicit is not None:
        expected_name, canonical = explicit
        # An ID alone cannot authorize an unexpected identity. Conflicting name
        # aliases remain ambiguous instead of silently replacing either source.
        if name.casefold() != expected_name:
            matches = set()
        else:
            matches.add(canonical)
    elif any(expected_name == name.casefold() for expected_name, _ in provider_mappings.values()):
        matches = set()  # A guarded full name cannot borrow another provider ID.
    return Team(provider_id=provider_id, name=name, short_name=short,
                canonical_team_id=next(iter(matches)) if len(matches) == 1 else None,
                mapping_status="mapped" if len(matches) == 1 else "ambiguous" if matches else "unknown",
                provider_updated_at_utc=timestamp(value.get("lastUpdated")))


def project(payload, aliases):
    if not isinstance(payload, dict) or not isinstance(payload.get("competition"), dict) or payload["competition"].get("id") != 2021 or payload["competition"].get("code") != "PL" or not isinstance(payload.get("matches"), list) or len(payload["matches"]) > 500:
        raise ProviderFailure("INVALID_RESPONSE")
    items, warnings, seen = [], set(), set()
    for record in payload["matches"]:
        try:
            comp = record["competition"]
            if comp["id"] != 2021 or comp["code"] != "PL":
                warnings.add("NON_EPL_RECORDS_OMITTED")
                continue
            status = record["status"]
            if status in {"IN_PLAY", "PAUSED", "EXTRA_TIME", "PENALTY_SHOOTOUT", "FINISHED", "AWARDED", "SUSPENDED"}:
                continue
            if status not in {"SCHEDULED", "TIMED", "POSTPONED", "CANCELLED"}:
                raise ValueError("Invalid status")
            season = record["season"]
            start, end = date.fromisoformat(season["startDate"]), date.fromisoformat(season["endDate"])
            if end < start:
                raise ValueError("Invalid season")
            provider_date = timestamp(record.get("utcDate"))
            matchday = record.get("matchday")
            item = FixtureData(provider_match_id=identifier(record["id"]), competition_name=text(comp["name"]),
                season_id=identifier(season["id"]), season_start_date=start, season_end_date=end,
                season_label=f"{start.year}/{str(end.year)[-2:]}", status=status,
                provider_utc_date=provider_date, kickoff_at_utc=provider_date if status == "TIMED" else None,
                provider_updated_at_utc=timestamp(record.get("lastUpdated")),
                home_team=team(record["homeTeam"], aliases), away_team=team(record["awayTeam"], aliases),
                matchday=identifier(matchday) if matchday is not None else None)
            if item.home_team.provider_id == item.away_team.provider_id:
                raise ValueError("Invalid teams")
            if item.provider_match_id in seen:
                raise ProviderFailure("INVALID_RESPONSE")
            seen.add(item.provider_match_id)
            items.append(item)
        except (ValueError, KeyError, TypeError, AttributeError):
            warnings.add("INVALID_RECORDS_OMITTED")
    if not items and "INVALID_RECORDS_OMITTED" in warnings:
        raise ProviderFailure("INVALID_RESPONSE")
    return items, sorted(warnings)


def upcoming_window(items, query, now):
    start, end = now.date(), now.date() + timedelta(days=14)
    selected = []
    search = query.strip().casefold()
    for item in items:
        when = item.provider_utc_date
        if when is not None and not (start <= when.date() < end):
            continue
        if item.status == "TIMED" and when is not None and when <= now:
            continue
        names = (item.home_team.name, item.home_team.short_name or "",
                 item.away_team.name, item.away_team.short_name or "")
        if any(search in name.casefold() for name in names):
            selected.append(UpcomingFixture(**item.model_dump(), condition_checks=check_match_conditions(item, now)))
    return sorted(selected, key=lambda item: (
        item.provider_utc_date or datetime.max.replace(tzinfo=UTC), item.provider_match_id))


class UpcomingService:
    def __init__(self, provider: Provider, clock: Callable[[], datetime] = utc_now, aliases=None):
        self.provider, self.clock = provider, clock
        self.aliases = load_aliases() if aliases is None else aliases
        self._lock = Lock()
        self._items, self._warnings = [], []
        self._retrieved = None
        self._window = None
        self._next_attempt = datetime.min.replace(tzinfo=UTC)
        self._issue = None

    def fixtures(self, query: str = "", *, _refresh=True):
        with self._lock:  # One provider fetch for concurrent requests, including different searches.
            now = self.clock()
            start, end = now.date(), now.date() + timedelta(days=14)
            cached = True
            due = now >= self._next_attempt or (self._window != (start, end) and self._issue is None)
            if due and _refresh:
                try:
                    items, warnings = project(self.provider.fetch_matches(start, end), self.aliases)
                    self._items, self._warnings = items, warnings
                    self._retrieved = self.clock()  # Retrieval is distinct from provider lastUpdated.
                    self._window = (start, end)
                    self._next_attempt = self._retrieved + timedelta(minutes=5)
                    self._issue, cached = None, False
                except ProviderFailure as error:
                    self._issue = error.code
                    self._next_attempt = self.clock() + timedelta(seconds=error.retry_after)
                except Exception:
                    self._issue = "PROVIDER_UNAVAILABLE"
                    self._next_attempt = self.clock() + timedelta(minutes=1)
            now = self.clock()
            usable = self._retrieved is not None and now - self._retrieved <= timedelta(hours=1)
            items = upcoming_window(self._items, query, now) if usable else []
            read_issue = self._issue
            if not _refresh and due and read_issue is None:
                read_issue = 'CACHE_EXPIRED' if self._retrieved else 'CACHE_EMPTY'
            state = "unavailable" if not usable else "stale" if read_issue else "available" if items else "empty"
            return UpcomingResponse(state=state, issue=read_issue, retrieved_at_utc=self._retrieved,
                checked_at_utc=now, next_refresh_at_utc=self._next_attempt, window_start_date=start,
                window_end_date_exclusive=end, cached=cached, warnings=self._warnings if usable else [], items=items)

    def cached_fixtures(self, query=''):
        return self.fixtures(query, _refresh=False)


router = APIRouter(prefix="/api/v1")


@router.get("/upcoming-fixtures", response_model=UpcomingResponse)
def upcoming_fixtures(request: AppRequest, team: str = Query("", max_length=100)):
    return request.app.state.upcoming_service.fixtures(team)


def install_upcoming(app, service=None):
    budget = os.environ.get("FOOTBALL_DATA_REQUEST_BUDGET")
    app.state.upcoming_service = service if service is not None else UpcomingService(FootballDataClient(os.environ.get("FOOTBALL_DATA_API_KEY"), max_requests=int(budget) if budget is not None else None))
    app.include_router(router)
