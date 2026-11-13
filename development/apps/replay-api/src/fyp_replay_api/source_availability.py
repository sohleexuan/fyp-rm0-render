"""Explicit, once-per-source access checks. No cache, pipeline or database writes.

Historical access checks one fixed CSV sample, using the existing acquisition's
urllib/CSV mechanism without calling its snapshot-writing/retrying acquire().
The fixtures check lazily creates an independent existing FootballDataClient.
"""
from copy import deepcopy
import csv
from datetime import datetime, timezone
import io
import os
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


HISTORICAL_SAMPLE = 'https://www.football-data.co.uk/mmz4281/2526/E0.csv'
SOURCES = {'historical-csv': 'historical_csv_sample',
           'upcoming-provider': 'upcoming_fixtures_endpoint'}
REQUIRED = {'Div', 'Date', 'HomeTeam', 'AwayTeam', 'FTHG', 'FTAG', 'FTR'}
MAX_BYTES = 2_000_000


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _http_failure(status):
    reason = ('AUTHENTICATION_FAILED' if status in (401, 403) else
              'RATE_LIMITED' if status == 429 else 'HTTP_ERROR')
    return 'unavailable', reason, status


def _historical_check(requested):
    request = Request(HISTORICAL_SAMPLE, headers={'User-Agent': 'EPL-FYP-DataPipeline/0.1'})
    requested()
    try:
        with build_opener(NoRedirects()).open(request, timeout=8) as response:
            status = response.status
            if status != 200:
                return _http_failure(status)
            body = response.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            return 'unknown', 'INVALID_RESPONSE', status
        # Same encoding and required-column contract as the historical reader.
        try:
            text = body.decode('utf-8-sig')
        except UnicodeDecodeError:
            text = body.decode('cp1252')
        reader = csv.DictReader(io.StringIO(text, newline=''), strict=True)
        names = reader.fieldnames or []
        if not REQUIRED.issubset(names) or len(names) != len(set(names)):
            return 'unknown', 'INVALID_RESPONSE', status
        seen = False
        for row in reader:
            seen = True
            if None in row or any(value is None for value in row.values()):
                return 'unknown', 'INVALID_RESPONSE', status
        return ('available', 'ACCESS_CONFIRMED', status) if seen else ('unknown', 'INVALID_RESPONSE', status)
    except HTTPError as error:
        status = error.code
        error.close()
        return _http_failure(status)
    except TimeoutError:
        return 'unknown', 'TIMEOUT', None
    except URLError as error:
        return 'unknown', 'TIMEOUT' if isinstance(error.reason, TimeoutError) else 'NETWORK_ERROR', None
    except (ValueError, UnicodeError, csv.Error):
        return 'unknown', 'INVALID_RESPONSE', None
    except OSError:
        return 'unknown', 'NETWORK_ERROR', None


def _upcoming_check(requested):
    # No credentials or provider module are accessed by the passive GET/factory.
    key = os.environ.get('FOOTBALL_DATA_API_KEY', '').strip()
    if not key:
        return 'unknown', 'NOT_CONFIGURED', None
    from .upcoming import FootballDataClient, ProviderFailure
    client = FootballDataClient(key, max_requests=1)
    requested()
    try:
        body = client.fetch_season_matches()
    except ProviderFailure as error:
        if error.http_status is not None:
            return _http_failure(error.http_status)
        if error.code == 'INVALID_RESPONSE':
            return 'unknown', 'INVALID_RESPONSE', None
        return 'unknown', 'TIMEOUT' if error.code == 'PROVIDER_TIMEOUT' else 'NETWORK_ERROR', None
    if (not isinstance(body, dict) or not isinstance(body.get('competition'), dict)
            or body['competition'].get('code') != 'PL' or not isinstance(body.get('matches'), list)):
        return 'unknown', 'INVALID_RESPONSE', None
    # Existing client does not retain the successful HTTP status; do not invent it.
    return 'available', 'ACCESS_CONFIRMED', None


class SourceAvailabilityService:
    """Keep only in-memory, allowlisted check outcomes for this service process.

    Injected probes are for offline tests. Each receives a callback immediately
    before its one outbound request; no body, header, URL or exception is stored.
    """
    def __init__(self, *, probes=None, clock=None):
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._probes = probes if probes is not None else {
            'historical-csv': _historical_check, 'upcoming-provider': _upcoming_check}
        self._lock = Lock()
        self._items = {source: dict(source_id=source, state='not_checked',
            started_at_utc=None, checked_at_utc=None, scope=scope,
            reason_code='NOT_CHECKED', http_status=None, requests_made=0,
            request_budget=1, can_check=True) for source, scope in SOURCES.items()}

    def _time(self):
        return self._clock().astimezone(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')

    def _status(self):
        return dict(schema_version='source-availability-v1', sources=deepcopy(list(self._items.values())))

    def status(self):
        with self._lock:
            return self._status()

    def check(self, source_id):
        if source_id not in SOURCES:
            raise ValueError('INVALID_REQUEST')
        with self._lock:
            item = self._items[source_id]
            if not item['can_check']:
                return self._status()
            item.update(state='checking', reason_code='CHECK_IN_PROGRESS',
                        started_at_utc=self._time(), can_check=False)

        def requested():
            with self._lock:
                # A probe cannot spend a second request from this source budget.
                if item['requests_made']:
                    raise RuntimeError('CHECK_BUDGET_EXHAUSTED')
                item['requests_made'] = 1

        try:
            state, reason, status = self._probes[source_id](requested)
            if (state not in ('available', 'unavailable', 'unknown') or reason not in {
                'ACCESS_CONFIRMED', 'AUTHENTICATION_FAILED', 'RATE_LIMITED', 'TIMEOUT',
                'NETWORK_ERROR', 'HTTP_ERROR', 'INVALID_RESPONSE', 'NOT_CONFIGURED'}
                or status is not None and (type(status) is not int or not 100 <= status <= 599)):
                raise ValueError('INVALID_PROBE_RESULT')
        except Exception:
            state, reason, status = 'unknown', 'INVALID_RESPONSE', None
        with self._lock:
            item.update(state=state, reason_code=reason, http_status=status,
                        checked_at_utc=self._time())
            return self._status()
