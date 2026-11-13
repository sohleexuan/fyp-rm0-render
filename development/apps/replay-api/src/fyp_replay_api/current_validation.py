"""Bounded diagnostics from current-source validators; no acquisition or repair."""
from copy import deepcopy
import re

LIMIT = 100
FIELDS = frozenset(('record', 'inventory', 'id', 'competition', 'season', 'teams', 'status',
    'utcDate', 'lastUpdated', 'homeTeam.lastUpdated', 'awayTeam.lastUpdated', 'score.fullTime', 'score.duration',
    'home_shots', 'home_shots_on_target', 'away_shots', 'away_shots_on_target'))
CATEGORIES = frozenset(('missing_value', 'invalid_value', 'duplicate', 'team_mapping', 'invalid_timestamp', 'source_conflict'))
DECISIONS = frozenset(('accepted_result', 'excluded_result', 'excluded_status', 'rejected_acquisition'))
REASONS = frozenset('''OPTIONAL_SHOT_ABSENT OPTIONAL_SHOT_INVALID SHOT_STATISTICS_CONTAINER_INVALID SHOTS_ON_TARGET_EXCEEDS_SHOTS COMPETITION_MISMATCH RESPONSE_COUNT_INVALID
SEASON_IDENTITY_INVALID SEASON_MISMATCH DUPLICATE_MATCH_ID MATCH_IDENTITY_CONFLICT SOURCE_CONFLICT INVENTORY_REGRESSION
INVALID_FULL_TIME_SCORE UNSUPPORTED_SCORE_DURATION INVALID_RESULT_KICKOFF TEAM_MAPPING_CONFLICT TEAM_MAPPING_UNVERIFIED
STATUS_UNKNOWN INVALID_RESPONSE CACHE_OBSERVATION_INVALID'''.split())


def safe_id(value):
    return value if type(value) is int and 0 < value <= 9_007_199_254_740_991 else None


class Diagnostics:
    def __init__(self):
        self.items, self.records, self.count = [], set(), 0
        self.complete = False
        self.unlocated = False

    def add(self, reason, category, decision, position=None, match=None, field='record', side=None):
        assert reason in REASONS and category in CATEGORIES and decision in DECISIONS and field in FIELDS
        self.count += 1
        if position is not None: self.records.add(position)
        else: self.unlocated = True
        if len(self.items) >= LIMIT: return
        match = match if isinstance(match, dict) else {}
        team = match.get(side + 'Team') if side else None
        self.items.append(dict(source_position=position, provider_match_id=safe_id(match.get('id')),
            team_side=side, provider_team_id=safe_id(team.get('id')) if isinstance(team, dict) else None,
            field=field, reason_code=reason, category=category, record_decision=decision))

    def snapshot(self):
        return dict(coverage='complete' if self.complete else 'partial', warning_item_count=self.count,
            affected_record_count=None if self.unlocated else len(self.records), retained_item_count=len(self.items),
            truncated=self.count > len(self.items), detail_limit=LIMIT, items=deepcopy(self.items))


def public_diagnostics(value):
    """Never pass arbitrary retained fields, strings or unbounded details to HTTP."""
    if not isinstance(value, dict): return None
    try:
        count, records, kept = (value[k] for k in ('warning_item_count', 'affected_record_count', 'retained_item_count'))
        if any(type(v) is not int or not 0 <= v <= 10000 for v in (count, kept)): return None
        if records is not None and (type(records) is not int or not 0 <= records <= 500): return None
        if value['coverage'] not in ('complete', 'partial') or value['detail_limit'] != LIMIT: return None
        if type(value['truncated']) is not bool or value['truncated'] != (count > kept): return None
        items = value['items']
        if not isinstance(items, list) or len(items) != kept or not 0 <= kept <= min(count, LIMIT): return None
        clean = []
        for item in items:
            if not isinstance(item, dict): return None
            if item['reason_code'] not in REASONS or item['category'] not in CATEGORIES or item['record_decision'] not in DECISIONS: return None
            if item['field'] not in FIELDS or item['team_side'] not in (None, 'home', 'away'): return None
            pos = item['source_position']
            if pos is not None and (type(pos) is not int or not 1 <= pos <= 500): return None
            if any(item[k] is not None and safe_id(item[k]) is None for k in ('provider_match_id', 'provider_team_id')): return None
            clean.append({k: item[k] for k in ('source_position', 'provider_match_id', 'team_side', 'provider_team_id', 'field', 'reason_code', 'category', 'record_decision')})
        if records is not None:
            if any(i['source_position'] is None for i in clean): return None
            if records < len({i['source_position'] for i in clean}): return None
            if not value['truncated'] and records != len({i['source_position'] for i in clean}): return None
        return dict(coverage=value['coverage'], warning_item_count=count, affected_record_count=records,
            retained_item_count=kept, truncated=value['truncated'], detail_limit=LIMIT, items=clean)
    except (KeyError, TypeError): return None


def empty_status(enabled=False):
    return dict(schema_version='current-validation-warnings-v1', enabled=enabled,
        state='available' if enabled else 'disabled', source='football-data.org', competition='PL',
        current_cache=None, latest_attempt=None, predictions_available=False, strict_snapshot_passed=False, publishable=False)


def scope(diagnostics, *, outcome, response_sha256=None, fetched_at_utc=None, started_at_utc=None,
          completed_at_utc=None, reason_code=None, season_id=None, requested_season_year=None):
    from .refresh_status import safe_reason
    from .admin_data_sources import utc
    sha = response_sha256 if isinstance(response_sha256, str) and re.fullmatch('[0-9a-f]{64}', response_sha256) else None
    return dict(outcome=outcome, response_sha256=sha, season_id=safe_id(season_id),
        requested_season_year=requested_season_year if type(requested_season_year) is int and 1900 <= requested_season_year <= 9999 else None,
        fetched_at_utc=utc(fetched_at_utc), started_at_utc=utc(started_at_utc), completed_at_utc=utc(completed_at_utc),
        reason_code=safe_reason(reason_code) if reason_code else None, diagnostics=public_diagnostics(diagnostics))
