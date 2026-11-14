"""Official EPL season list cache with optional accepted-snapshot persistence.

Only an explicit FINISHED/fullTime record becomes a feature row. Observing it
now does not establish its true completion time or original publication time.
"""
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
from threading import Lock
from types import SimpleNamespace
from typing import Literal

from pydantic import Field

from .upcoming import DTO, ENDPOINT, ProviderFailure, identifier, load_aliases, team, timestamp
from .refresh_status import empty_counts, public_attempt, safe_reason
from .current_validation import Diagnostics, empty_status, scope


SHOT_FIELDS = ('home_shots', 'home_shots_on_target', 'away_shots', 'away_shots_on_target')


class ShotFieldCounts(DTO):
    valid: int = Field(default=0, ge=0)
    absent: int = Field(default=0, ge=0)
    invalid: int = Field(default=0, ge=0)


class CurrentSeasonSummary(DTO):
    source: Literal['football-data.org'] = 'football-data.org'
    endpoint: Literal['https://api.football-data.org/v4/competitions/PL/matches'] = ENDPOINT
    state: Literal['available', 'stale', 'unavailable']
    issue: str | None = None
    season_id: int | None = None
    season_label: str | None = None
    season_start_date: date | None = None
    season_end_date: date | None = None
    requested_season_year: int | None = None
    fetched_started_at_utc: datetime | None = None
    fetched_at_utc: datetime | None = None
    response_sha256: str | None = None
    response_count: int = 0
    accepted_results: int = 0
    excluded_counts: dict[str, int] = Field(default_factory=dict)
    provider_updated_at_utc: datetime | None = None
    first_finished_observed_at_utc: datetime | None = None
    latest_finished_observed_at_utc: datetime | None = None
    eligible_results: int = 0
    excluded_by_availability: int = 0
    missing_shot_statistics: int = 0
    shot_statistics_fields: ShotFieldCounts = Field(default_factory=ShotFieldCounts)
    completed_at_known: Literal[False] = False
    publication_time_known: Literal[False] = False
    independent_coverage_verified: Literal[False] = False


@dataclass
class SeasonView:
    summary: CurrentSeasonSummary
    rows: list[dict]
    payload: dict | None = None
    acquisition: dict | None = None
    diagnostics: dict | None = None
    source_captures: list[dict] | None = None


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode('utf-8')


def season_identity(value):
    try:
        sid = identifier(value['id'])
        start, end = date.fromisoformat(value['startDate']), date.fromisoformat(value['endDate'])
        if end.year != start.year + 1 or not start < end:
            raise ValueError()
        return sid, start, end
    except (ValueError, TypeError, KeyError):
        raise ProviderFailure('SEASON_IDENTITY_INVALID') from None


def shot_statistics(match, diagnostics=None, position=None):
    """Read the explicit v4 team.statistics fields; never infer shots from goals.

    Null/omitted fields are absent. Invalid supplied values stay missing. If a
    pair contradicts shots_on_goal <= shots, neither measurement is trusted.
    Other providers' spellings or match-level aggregates are not guessed.
    """
    values, states, causes = {}, {}, {}
    for side in ('home', 'away'):
        container = match[side + 'Team'].get('statistics')
        for source, suffix in (('shots', '_shots'), ('shots_on_goal', '_shots_on_target')):
            field = side + suffix
            value = container.get(source) if isinstance(container, dict) else None
            if container is not None and not isinstance(container, dict):
                state = 'invalid'
                causes[field] = 'SHOT_STATISTICS_CONTAINER_INVALID'
            elif value is None:
                state = 'absent'
            else:
                state = 'valid' if type(value) is int and value >= 0 else 'invalid'
            values[field], states[field] = (value if state == 'valid' else None), state
        shots, target = side + '_shots', side + '_shots_on_target'
        if values[shots] is not None and values[target] is not None and values[target] > values[shots]:
            for field in (shots, target):
                values[field], states[field] = None, 'invalid'
                causes[field] = 'SHOTS_ON_TARGET_EXCEEDS_SHOTS'
    if diagnostics is not None:
        for field, state in states.items():
            if state != 'valid':
                diagnostics.add(causes.get(field, 'OPTIONAL_SHOT_ABSENT' if state == 'absent' else 'OPTIONAL_SHOT_INVALID'),
                    'missing_value' if state == 'absent' else 'invalid_value', 'accepted_result', position, match,
                    field, 'home' if field.startswith('home') else 'away')
    return values, Counter(states.values())


def project_results(payload, fetched, first_finished, aliases, expected=None, started=None, requested_year=None, diagnostics=None):
    """Validate the whole inventory before accepting any part as a cache update."""
    diagnostics = Diagnostics() if diagnostics is None else diagnostics
    position, match, active_field = None, None, 'inventory'
    noted_rejection = False
    def note(reason, category='invalid_value', decision='rejected_acquisition', field=None, side=None):
        diagnostics.add(reason, category, decision, position, match, field or active_field, side)
    def reject(reason, category='invalid_value', field=None):
        nonlocal noted_rejection
        noted_rejection = True
        note(reason, category, field=field)
        raise ProviderFailure(reason)
    try:
        if not isinstance(payload, dict) or payload.get('competition', {}).get('id') != 2021 or payload['competition'].get('code') != 'PL':
            reject('COMPETITION_MISMATCH')
        matches = payload['matches']
        if not isinstance(matches, list) or not 1 <= len(matches) <= 500 or type(payload['resultSet']['count']) is not int or payload['resultSet']['count'] != len(matches):
            reject('RESPONSE_COUNT_INVALID')
        identity = season_identity(matches[0]['season'])
        if expected is not None and identity != (expected.season_id, expected.season_start_date, expected.season_end_date):
            reject('SEASON_MISMATCH')
        if str(payload.get('filters', {}).get('season', identity[1].year)) != str(identity[1].year):
            reject('SEASON_MISMATCH')
        if requested_year is not None and identity[1].year != requested_year:
            reject('SEASON_MISMATCH')
        ids, pairs, canonical_pairs, provider_teams, rows, excluded, updates = set(), set(), set(), {}, [], Counter(), []
        pair_positions, canonical_positions = {}, {}
        observations = dict(first_finished)
        shot_counts = Counter()
        for position, match in enumerate(matches, 1):
            active_field = 'id'
            mid = identifier(match['id'])
            if mid in ids:
                diagnostics.add('DUPLICATE_MATCH_ID', 'duplicate', 'rejected_acquisition', next(i for i, m in enumerate(matches[:position-1], 1) if m['id'] == mid), match, 'id')
                reject('DUPLICATE_MATCH_ID', 'duplicate')
            ids.add(mid)
            active_field = 'competition'
            if match['competition'].get('id') != 2021 or match['competition'].get('code') != 'PL':
                reject('COMPETITION_MISMATCH')
            active_field = 'season'
            if season_identity(match['season']) != identity:
                reject('SEASON_MISMATCH')
            active_field = 'teams'
            home_id, away_id = identifier(match['homeTeam']['id']), identifier(match['awayTeam']['id'])
            if home_id == away_id or (home_id, away_id) in pairs:
                prior_position = pair_positions.get((home_id, away_id))
                if prior_position:
                    diagnostics.add('MATCH_IDENTITY_CONFLICT', 'duplicate', 'rejected_acquisition',
                        prior_position, matches[prior_position - 1], 'teams')
                reject('MATCH_IDENTITY_CONFLICT', 'duplicate' if prior_position else 'invalid_value')
            pairs.add((home_id, away_id))
            pair_positions[(home_id, away_id)] = position
            active_field = 'lastUpdated'
            updated = timestamp(match.get('lastUpdated'))
            if updated is not None: updates.append(updated)
            status = match.get('status')
            if status != 'FINISHED':
                safe = status if status in ('SCHEDULED', 'TIMED', 'IN_PLAY', 'PAUSED', 'POSTPONED', 'CANCELLED', 'SUSPENDED', 'AWARDED') else 'UNKNOWN'
                if safe == 'UNKNOWN': note('STATUS_UNKNOWN', decision='excluded_status', field='status')
                excluded['STATUS_' + safe] += 1
                continue
            observations.setdefault(str(mid), fetched.isoformat())
            score = match.get('score')
            full = score.get('fullTime') if isinstance(score, dict) else None
            if not isinstance(full, dict) or any(type(full.get(k)) is not int or not 0 <= full[k] <= 100 for k in ('home', 'away')):
                note('INVALID_FULL_TIME_SCORE', decision='excluded_result', field='score.fullTime')
                excluded['INVALID_FULL_TIME_SCORE'] += 1
                continue
            if score.get('duration') != 'REGULAR':
                note('UNSUPPORTED_SCORE_DURATION', decision='excluded_result', field='score.duration')
                excluded['UNSUPPORTED_SCORE_DURATION'] += 1
                continue
            active_field = 'utcDate'
            kickoff = timestamp(match.get('utcDate'))
            if kickoff is None or not identity[1] <= kickoff.date() <= identity[2] or kickoff > fetched:
                note('INVALID_RESULT_KICKOFF', 'invalid_timestamp', 'excluded_result', 'utcDate')
                excluded['INVALID_RESULT_KICKOFF'] += 1
                continue
            active_field = 'teams'
            home = team(match['homeTeam'], aliases)
            away = team(match['awayTeam'], aliases)
            if any(t.mapping_status == 'ambiguous' for t in (home, away)):
                for side, t in (('home', home), ('away', away)):
                    if t.mapping_status == 'ambiguous': note('TEAM_MAPPING_CONFLICT', 'team_mapping', 'excluded_result', 'teams', side)
                excluded['TEAM_MAPPING_CONFLICT'] += 1
                continue
            if any(t.mapping_status != 'mapped' or not t.canonical_team_id for t in (home, away)):
                for side, t in (('home', home), ('away', away)):
                    if t.mapping_status != 'mapped' or not t.canonical_team_id: note('TEAM_MAPPING_UNVERIFIED', 'team_mapping', 'excluded_result', 'teams', side)
                excluded['TEAM_MAPPING_UNVERIFIED'] += 1
                continue
            if home.canonical_team_id == away.canonical_team_id:
                note('TEAM_MAPPING_CONFLICT', 'team_mapping', 'excluded_result', 'teams')
                excluded['TEAM_MAPPING_CONFLICT'] += 1
                continue
            pair = (home.canonical_team_id, away.canonical_team_id)
            if pair in canonical_pairs:
                prior_position = canonical_positions[pair]
                diagnostics.add('MATCH_IDENTITY_CONFLICT', 'duplicate', 'rejected_acquisition',
                    prior_position, matches[prior_position - 1], 'teams')
                reject('MATCH_IDENTITY_CONFLICT', 'duplicate')
            canonical_pairs.add(pair)
            canonical_positions[pair] = position
            for t in (home, away):
                if t.provider_id in provider_teams and provider_teams[t.provider_id] != t.canonical_team_id:
                    reject('SOURCE_CONFLICT')
                provider_teams[t.provider_id] = t.canonical_team_id
            season_label = f'{identity[1].year}/{str(identity[2].year)[-2:]}'
            statistics, counts = shot_statistics(match, diagnostics, position)
            shot_counts.update(counts)
            rows.append({'match_id': f'EPL_{season_label.replace("/", "_")}_{home.canonical_team_id}_{away.canonical_team_id}',
                'season': season_label, 'match_date': kickoff.date().isoformat(),
                'home_team_id': home.canonical_team_id, 'away_team_id': away.canonical_team_id,
                'home_goals': full['home'], 'away_goals': full['away'],
                **statistics,
                'provider_match_id': mid, 'kickoff_at_utc': kickoff.isoformat(),
                'provider_updated_at_utc': updated.isoformat() if updated else None,
                'content_observed_at_utc': fetched.isoformat(),
                'first_finished_observed_at_utc': observations[str(mid)]})
        instants = [timestamp(v) for v in observations.values()]
        if any(v is None or v > fetched for v in instants):
            reject('CACHE_OBSERVATION_INVALID')
        summary = CurrentSeasonSummary(state='available', season_id=identity[0], season_label=f'{identity[1].year}/{str(identity[2].year)[-2:]}',
            season_start_date=identity[1], season_end_date=identity[2], requested_season_year=requested_year,
            fetched_started_at_utc=started or fetched, fetched_at_utc=fetched,
            response_sha256=hashlib.sha256(canonical(payload)).hexdigest(), response_count=len(matches),
            accepted_results=len(rows), excluded_counts=dict(sorted(excluded.items())),
            provider_updated_at_utc=max(updates, default=None),
            first_finished_observed_at_utc=min(instants, default=None), latest_finished_observed_at_utc=max(instants, default=None),
            missing_shot_statistics=sum(any(row[field] is None for field in SHOT_FIELDS) for row in rows),
            shot_statistics_fields=ShotFieldCounts(**shot_counts))
        diagnostics.complete = True
        return SeasonView(summary, rows, payload, diagnostics=diagnostics.snapshot()), observations
    except ProviderFailure as error:
        if not noted_rejection:
            note(error.code if error.code in ('SEASON_IDENTITY_INVALID',) else 'INVALID_RESPONSE')
        raise
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        note('INVALID_RESPONSE', 'invalid_timestamp' if active_field in ('utcDate', 'lastUpdated', 'homeTeam.lastUpdated', 'awayTeam.lastUpdated') else 'invalid_value')
        raise ProviderFailure('INVALID_RESPONSE') from None


def validate_cache_entry(entry, now, aliases, fixture=None):
    """Validate retained bytes and observations without inventing a new fetch.

    Used by the local cache and durable accepted-snapshot reader. The original
    acquisition times and first-finished ledger remain part of the evidence.
    """
    if not isinstance(entry, dict) or not isinstance(entry.get('record'), dict) or not isinstance(entry.get('first_finished'), dict):
        raise ValueError('Invalid season cache entry')
    record = entry['record']
    if hashlib.sha256(canonical(entry['payload'])).hexdigest() != record['response_sha256']:
        raise ValueError('Invalid season response binding')
    fetched, started = timestamp(record['fetched_at_utc']), timestamp(record['fetched_started_at_utc'])
    if fetched is None or started is None or started > fetched or fetched > now:
        raise ValueError('Invalid season acquisition time')
    view, first = project_results(entry['payload'], fetched, entry['first_finished'], aliases,
        fixture, started, record['requested_season_year'])
    if first != entry['first_finished']:
        raise ValueError('Incomplete season observation ledger')
    projected = view.summary.model_dump(mode='json')
    for field in ('season_id', 'season_label', 'season_start_date', 'season_end_date', 'response_count'):
        if field in record and record[field] != projected[field]:
            raise ValueError('Invalid season cache metadata')
    view.source_captures = deepcopy(entry.get('source_captures'))
    return view


class CurrentSeasonResults:
    def __init__(self, client, directory, clock, *, aliases=None, ttl=timedelta(minutes=5), refresh_on_read=False, monotonic=time.monotonic, snapshot_store=None):
        self.client, self.directory, self.clock, self.ttl = client, Path(directory), clock, ttl
        self.snapshot_store = snapshot_store
        self.aliases = load_aliases() if aliases is None else aliases
        self.refresh_on_read = refresh_on_read
        self._lock, self._next, self._memory, self._issues = Lock(), {}, {}, {}
        self.monotonic, self._attempts = monotonic, {}
        self._warning_attempts = {}

    def _path(self, sid):
        return self.directory / f'season-{identifier(sid)}.json'

    def restore(self, entry):
        """Restore accepted evidence without fetching or accepting it again."""
        with self._lock:
            retained = deepcopy(entry)
            view = validate_cache_entry(retained, self.clock(), self.aliases)
            sid = identifier(retained['record']['season_id'])
            issue = None
            try:
                self._commit(sid, retained)
            except OSError:
                if self.snapshot_store is None:
                    raise
                issue = 'CACHE_WRITE_FAILED'
            self._memory[sid], self._next[sid], self._issues[sid] = retained, view.summary.fetched_at_utc + self.ttl, issue
            return self._view(retained, None, issue)

    def _load(self, fixture):
        sid = fixture.season_id
        if sid in self._memory: return self._memory[sid]
        path = self._path(sid)
        if not path.exists(): return None
        try:
            with path.open('rb') as stream: raw = stream.read(2_500_001)
            if len(raw) > 2_500_000: raise ValueError()
            entry = json.loads(raw)
            validate_cache_entry(entry, self.clock(), self.aliases, fixture)
            self._memory[sid] = entry
            return entry
        except (ValueError, OSError, KeyError, TypeError, ProviderFailure):
            self._issues[sid] = 'CACHE_INVALID'
            return None

    def _commit(self, sid, entry):
        self.directory.mkdir(parents=True, exist_ok=True)
        name = None
        try:
            with tempfile.NamedTemporaryFile(mode='wb', prefix='season-write-', dir=self.directory, delete=False) as stream:
                name = stream.name
                stream.write(canonical(entry))
            os.replace(name, self._path(sid))
        finally:
            if name is not None and Path(name).exists(): Path(name).unlink()

    def _log(self, record):
        # The successful cache also contains this acquisition record. Log errors
        # cannot expose response bodies, headers, keys or local exception strings.
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            with (self.directory / 'fetch-log.jsonl').open('ab') as stream:
                stream.write(canonical(record) + b'\n')
        except OSError:
            return False
        return True

    def refresh(self, fixture=None):
        """Explicit bootstrap can discover the provider's default current season."""
        with self._lock:
            return self._refresh(fixture)

    def _refresh(self, fixture):
        previous = self._load(fixture) if fixture is not None else None
        year = fixture.season_start_date.year if fixture is not None else None
        started = self.clock()
        tick = self.monotonic()
        counts = empty_counts()
        counts['persisted_inventory_records'] = 0
        diagnostics = Diagnostics()
        record = {'source': ENDPOINT, 'requested_season_year': year,
                  'request_scope': 'provider_current_season' if year is None else 'selected_fixture_season',
                  'fetched_started_at_utc': started.isoformat()}
        sid = fixture.season_id if fixture is not None else None
        try:
            payload = self.client.fetch_season_matches(year)
            fetched = self.clock()
            captures = deepcopy(getattr(self.client, 'last_captures', None))
            if captures:
                provider_capture = next(c for c in captures if c['source'] == 'football-data.org')
                if provider_capture['response_sha256'] != hashlib.sha256(canonical(payload)).hexdigest():
                    raise ProviderFailure('SOURCE_ARCHIVE_BINDING_INVALID')
                fetched = timestamp(provider_capture['response_received_at_utc'])
            record['response_received_at_utc'] = fetched.isoformat()
            if fetched < started: raise ProviderFailure('INVALID_ACQUISITION_TIME')
            try:
                record['response_sha256'] = hashlib.sha256(canonical(payload)).hexdigest()
                record['response_count'] = len(payload.get('matches', [])) if isinstance(payload, dict) else None
                counts['fetched_records'] = len(payload['matches']) if isinstance(payload, dict) and isinstance(payload.get('matches'), list) else None
            except (ValueError, TypeError):
                raise ProviderFailure('INVALID_RESPONSE') from None
            view, first = project_results(payload, fetched, previous['first_finished'] if previous else {}, self.aliases, fixture, started, year, diagnostics)
            sid = view.summary.season_id
            if fixture is None:
                previous = self._load(SimpleNamespace(season_id=sid,
                    season_start_date=view.summary.season_start_date, season_end_date=view.summary.season_end_date))
                if previous is not None:
                    view, first = project_results(payload, fetched, previous['first_finished'], self.aliases, None, started, year)
            conflict_mid, conflict_field = None, 'record'
            if previous is not None:
                if not {m['id'] for m in previous['payload']['matches']} <= {m['id'] for m in payload['matches']}:
                    raise ProviderFailure('INVENTORY_REGRESSION')
                old, _ = project_results(previous['payload'], timestamp(previous['record']['fetched_at_utc']),
                    previous['first_finished'], self.aliases, fixture)
                prior = {r['provider_match_id']: r for r in old.rows}
                if not set(prior) <= {r['provider_match_id'] for r in view.rows}:
                    conflict_mid = min(set(prior) - {r['provider_match_id'] for r in view.rows})
                    raise ProviderFailure('SOURCE_CONFLICT')
                for row in view.rows:
                    earlier = prior.get(row['provider_match_id'])
                    changed = next((k for k in ('match_id', 'match_date', 'home_goals', 'away_goals')
                        if earlier[k] != row[k]), None) if earlier else None
                    if changed:
                        conflict_mid = row['provider_match_id']
                        conflict_field = 'teams' if changed == 'match_id' else 'utcDate' if changed == 'match_date' else 'score.fullTime'
                        raise ProviderFailure('SOURCE_CONFLICT')
                    # Do not erase or replace a retained valid measurement on a
                    # later refresh. Reject the update and retain its old cache.
                    changed = next((k for k in SHOT_FIELDS if earlier[k] is not None and earlier[k] != row[k]), None) if earlier else None
                    if changed:
                        conflict_mid = row['provider_match_id']
                        conflict_field = changed
                        raise ProviderFailure('SOURCE_CONFLICT')
            record.update(view.summary.model_dump(mode='json'))
            record['validation_diagnostics'] = view.diagnostics
            counts.update(accepted_completed_results=view.summary.accepted_results,
                excluded_records=sum(view.summary.excluded_counts.values()),
                shot_fields_valid=view.summary.shot_statistics_fields.valid,
                shot_fields_absent=view.summary.shot_statistics_fields.absent,
                shot_fields_invalid=view.summary.shot_statistics_fields.invalid)
            entry = {'payload': payload, 'first_finished': first, 'record': record}
            if captures:
                entry['source_captures'] = captures
                view.source_captures = deepcopy(captures)
            if self.snapshot_store is not None:
                try:
                    self.snapshot_store.save(sid, entry)
                except Exception:
                    raise ProviderFailure('CACHE_WRITE_FAILED') from None
            cache_write_failed = False
            try:
                self._commit(sid, entry)
            except OSError:
                if self.snapshot_store is None:
                    raise ProviderFailure('CACHE_WRITE_FAILED') from None
                # The durable snapshot has already been accepted. A volatile
                # cache failure must not turn it into a rejected acquisition.
                cache_write_failed = True
            self._memory[sid], self._next[sid], self._issues[sid] = entry, fetched + self.ttl, 'CACHE_WRITE_FAILED' if cache_write_failed else None
            counts['persisted_inventory_records'] = view.summary.response_count
            incomplete = view.summary.missing_shot_statistics > 0
            rejected = any(not k.startswith('STATUS_') or k == 'STATUS_UNKNOWN' for k in view.summary.excluded_counts)
            attempt = self._attempt(sid, started, tick, counts, 'partial' if cache_write_failed or incomplete or rejected else 'successful',
                'CACHE_WRITE_FAILED' if cache_write_failed else 'OPTIONAL_STATISTICS_INCOMPLETE' if incomplete else 'RESULT_RECORDS_EXCLUDED' if rejected else None)
            warning_record = {**record, 'outcome': 'cached', 'refresh_attempt': attempt}
            if cache_write_failed:
                view.summary.state, view.summary.issue = 'stale', 'CACHE_WRITE_FAILED'
                warning_record['issue'] = 'CACHE_WRITE_FAILED'
            self._warning_attempts[sid] = warning_record
            if not self._log(warning_record) and not cache_write_failed:
                self._issues[sid] = 'ACQUISITION_LOG_WRITE_FAILED'
                view.summary.state, view.summary.issue = 'stale', 'ACQUISITION_LOG_WRITE_FAILED'
                attempt.update(state='partial', reason_code='ACQUISITION_LOG_WRITE_FAILED')
            view.acquisition = attempt
            return view
        except Exception as caught:
            error = caught if isinstance(caught, ProviderFailure) else ProviderFailure('REFRESH_FAILED')
            ended = self.clock()
            record.update(fetched_at_utc=ended.isoformat(), outcome='rejected', issue=error.code, http_status=error.http_status)
            attempt = self._attempt(sid, started, tick, counts, 'failed', safe_reason(error.code))
            if diagnostics.complete and error.code in ('SOURCE_CONFLICT', 'INVENTORY_REGRESSION'):
                # This cross-capture check rejected the acquisition, not an optional field.
                positions = {m['id']: (i, m) for i, m in enumerate(payload['matches'], 1)}
                pos, raw = positions.get(conflict_mid, (None, None))
                diagnostics.add(error.code, 'source_conflict', 'rejected_acquisition', pos, raw, conflict_field,
                    'home' if conflict_field.startswith('home_') else 'away' if conflict_field.startswith('away_') else None)
            record['validation_diagnostics'] = diagnostics.snapshot() if 'payload' in locals() else None
            warning_record = {**record, 'refresh_attempt': attempt}
            self._warning_attempts[sid] = warning_record
            self._log(warning_record)
            if sid is not None:
                self._issues[sid], self._next[sid] = error.code, ended + timedelta(seconds=max(60, error.retry_after))
            view = self._view(previous, fixture, error.code)
            view.acquisition = attempt
            return view

    def _attempt(self, sid, started, tick, counts, state, reason):
        attempt = dict(schema_version='refresh-attempt-v1', season_id=sid, state=state, reason_code=reason,
            started_at_utc=started.isoformat(), completed_at_utc=self.clock().isoformat(),
            duration_seconds=max(0, self.monotonic() - tick), counts=dict(counts))
        self._attempts[sid] = attempt
        return attempt

    def acquisition_status(self, fixture):
        """Cached metadata only; never acquire, build football features or write."""
        with self._lock:
            entry = self._load(fixture)
            attempt = self._attempts.get(fixture.season_id)
            if attempt is None:
                # Bounded tail of the existing acquisition log, not a new store.
                try:
                    with (self.directory / 'fetch-log.jsonl').open('rb') as stream:
                        stream.seek(0, os.SEEK_END); size = stream.tell()
                        stream.seek(max(0, size - 262144)); lines = stream.read().splitlines()
                    for line in reversed(lines):
                        try: candidate = json.loads(line).get('refresh_attempt')
                        except (ValueError, AttributeError): continue
                        if isinstance(candidate, dict) and candidate.get('season_id') == fixture.season_id:
                            attempt = public_attempt(candidate)
                            break
                except OSError: pass
            view = self._view(entry, fixture, self._issues.get(fixture.season_id))
            s = view.summary
            successful = None if entry is None else dict(fetched_at_utc=s.fetched_at_utc.isoformat(),
                response_sha256=s.response_sha256, state=s.state, reason_code=safe_reason(s.issue) if s.issue else None,
                inventory_records=s.response_count, accepted_completed_results=s.accepted_results,
                excluded_records=sum(s.excluded_counts.values()), missing_shot_statistics=s.missing_shot_statistics,
                shot_statistics_fields=s.shot_statistics_fields.model_dump())
            return dict(last_attempt=public_attempt(attempt), last_successful=successful)

    def validation_warnings(self, fixture):
        """Two independent bounded source scopes; cached validation only, never refresh."""
        with self._lock:
            body = empty_status(True)
            entry = self._load(fixture)
            if entry is not None:
                view = self._view(entry, fixture, self._issues.get(fixture.season_id))
                body['current_cache'] = scope(view.diagnostics, outcome='retained_cache',
                    response_sha256=entry['record'].get('response_sha256'),
                    fetched_at_utc=entry['record'].get('fetched_at_utc'),
                    started_at_utc=entry['record'].get('fetched_started_at_utc'), season_id=fixture.season_id,
                    requested_season_year=entry['record'].get('requested_season_year'))
            record = self._warning_attempts.get(fixture.season_id)
            if record is None:
                try:
                    with (self.directory / 'fetch-log.jsonl').open('rb') as stream:
                        stream.seek(0, os.SEEK_END); size = stream.tell()
                        stream.seek(max(0, size - 262144)); lines = stream.read().splitlines()
                    for line in reversed(lines):
                        try: candidate = json.loads(line)
                        except ValueError: continue
                        if isinstance(candidate, dict) and (candidate.get('season_id') == fixture.season_id or
                                candidate.get('requested_season_year') == fixture.season_start_date.year):
                            record = candidate
                            break
                except OSError: pass
            if record is not None:
                attempt = public_attempt(record.get('refresh_attempt'))
                body['latest_attempt'] = scope(record.get('validation_diagnostics'),
                    outcome='rejected_acquisition' if record.get('outcome') == 'rejected' else
                        'cached_acquisition' if record.get('outcome') == 'cached' else 'unknown_acquisition',
                    response_sha256=record.get('response_sha256'),
                    fetched_at_utc=record.get('response_received_at_utc'),
                    started_at_utc=attempt['started_at_utc'] if attempt else record.get('fetched_started_at_utc'),
                    completed_at_utc=attempt['completed_at_utc'] if attempt else None,
                    reason_code=record.get('issue') or (attempt['reason_code'] if attempt else None),
                    season_id=record.get('season_id'), requested_season_year=record.get('requested_season_year'))
            return body

    def refresh_retry_at(self, fixture):
        issue = self._issues.get(fixture.season_id)
        return self._next.get(fixture.season_id) if issue and issue != 'ACQUISITION_LOG_WRITE_FAILED' else None

    def _view(self, entry, fixture, issue=None):
        if entry is None:
            return SeasonView(CurrentSeasonSummary(state='unavailable', issue=issue or 'CACHE_EMPTY',
                season_id=fixture.season_id if fixture else None, season_label=fixture.season_label if fixture else None), [])
        view, _ = project_results(entry['payload'], timestamp(entry['record']['fetched_at_utc']), entry['first_finished'],
            self.aliases, fixture, timestamp(entry['record']['fetched_started_at_utc']), entry['record']['requested_season_year'])
        view.source_captures = deepcopy(entry.get('source_captures'))
        if issue or self.clock() >= view.summary.fetched_at_utc + self.ttl:
            view.summary.state, view.summary.issue = 'stale', issue or 'CACHE_EXPIRED'
        return view

    def read(self, fixture):
        if not self.refresh_on_read:
            return self.read_cached(fixture)
        with self._lock:
            entry = self._load(fixture)
            now = self.clock()
            due = self._next.get(fixture.season_id, timestamp(entry['record']['fetched_at_utc']) + self.ttl if entry else now)
            if now >= due: return self._refresh(fixture)
            return self._view(entry, fixture, self._issues.get(fixture.season_id))

    def read_cached(self, fixture):
        """Never refresh, acquire, write cache or invent a failed-fetch record."""
        with self._lock:
            return self._view(self._load(fixture), fixture, self._issues.get(fixture.season_id))
