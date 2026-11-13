"""Small public projections of existing controlled acquisition, without I/O."""
from copy import deepcopy
from datetime import datetime, timedelta
import math

REASONS = frozenset('''DEVELOPMENT_MODE_DISABLED REFRESH_UNAVAILABLE REFRESH_FAILED
REFRESH_ALREADY_RUNNING DEVELOPMENT_GET_LIMIT FIXTURE_NOT_UPCOMING UNSUPPORTED_SEASON
FIXTURE_IDENTITY_CHANGED SCHEDULE_INVALID MISSING_CREDENTIALS AUTHENTICATION_FAILED
RATE_LIMITED PROVIDER_TIMEOUT PROVIDER_UNAVAILABLE INVALID_RESPONSE COMPETITION_MISMATCH
SEASON_MISMATCH SEASON_IDENTITY_INVALID RESPONSE_COUNT_INVALID DUPLICATE_MATCH_ID
MATCH_IDENTITY_CONFLICT SOURCE_CONFLICT INVENTORY_REGRESSION CACHE_WRITE_FAILED
ACQUISITION_LOG_WRITE_FAILED INVALID_ACQUISITION_TIME CACHE_INVALID CACHE_EMPTY
CACHE_EXPIRED CACHE_OBSERVATION_INVALID OPTIONAL_STATISTICS_INCOMPLETE
RESULT_RECORDS_EXCLUDED REFRESH_COOLDOWN'''.split())
COUNTS = ('fetched_records', 'accepted_completed_results', 'excluded_records',
          'persisted_inventory_records', 'shot_fields_valid', 'shot_fields_absent', 'shot_fields_invalid')


def safe_reason(code):
    return code if isinstance(code, str) and code in REASONS else 'REFRESH_FAILED'


def empty_counts():
    return dict.fromkeys(COUNTS)


def unavailable_status():
    return dict(schema_version='controlled-refresh-v1', enabled=False, state='disabled',
        reason_code='DEVELOPMENT_MODE_DISABLED', source='football-data.org', competition='PL',
        destination='local_operating_cache', scope=['fixtures', 'completed_results', 'supplied_shot_statistics'],
        unsupported_statistics=['statistics outside team.statistics.shots and team.statistics.shots_on_goal'],
        targets=[], target_season=None, last_attempt=None, last_successful=None,
        retry_after_seconds=None, provider_gets=None, request_ceiling=2,
        predictions_available=False, strict_snapshot_passed=False, publishable=False)


def public_attempt(value):
    """Allowlisted fields only; legacy acquisition counts/timings stay unknown."""
    if not isinstance(value, dict) or value.get('schema_version') != 'refresh-attempt-v1':
        return None
    if value.get('state') not in ('running', 'successful', 'partial', 'failed'):
        return None
    try:
        started = datetime.fromisoformat(value['started_at_utc'].replace('Z', '+00:00'))
        completed = datetime.fromisoformat(value['completed_at_utc'].replace('Z', '+00:00')) if value.get('completed_at_utc') else None
        duration = value.get('duration_seconds')
        if started.utcoffset() != timedelta(0) or (completed and (completed.utcoffset() != timedelta(0) or completed < started)):
            return None
        if value['state'] == 'running':
            if completed is not None or duration is not None: return None
        elif completed is None or type(duration) not in (int, float) or not math.isfinite(duration) or duration < 0:
            return None
        if value.get('season_id') is not None and (type(value['season_id']) is not int or value['season_id'] <= 0): return None
    except (KeyError, ValueError, TypeError, AttributeError):
        return None
    result = {key: deepcopy(value.get(key)) for key in
        ('schema_version', 'state', 'started_at_utc', 'completed_at_utc', 'duration_seconds', 'season_id')}
    result['reason_code'] = safe_reason(value['reason_code']) if value.get('reason_code') else None
    counts = value.get('counts') if isinstance(value.get('counts'), dict) else {}
    result['counts'] = {k: v if type(v := counts.get(k)) is int and v >= 0 else None for k in COUNTS}
    return result
