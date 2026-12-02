"""Immutable source captures and conservative pre-match input bindings."""

from copy import deepcopy
from datetime import datetime, timezone
import base64
import binascii
import csv
import hashlib
import io
import json
import re
import time
from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import UUID, uuid4
from urllib.request import Request, build_opener


CAPTURE_SCHEMA = 'source-capture-v1'
BINDING_SCHEMA = 'prediction-source-archive-v1'
POLICY = 'provider-observed-prior-date-v1'
API_SOURCE = 'football-data.org'
CSV_SOURCE = 'football-data.co.uk'
MAX_RAW_BYTES = 4 * 1024 * 1024
ALLOWED_HEADERS = frozenset(('content-type', 'content-length', 'date', 'etag', 'last-modified'))
SERVER_FIELDS = frozenset(('database_ingested_at_utc', 'commit_confirmed_at_utc'))


class SourceArchiveError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


class UnverifiedModelInputs(SourceArchiveError):
    def __init__(self, fields):
        self.fields = fields
        details = ';'.join(f"{field}({','.join(map(str, ids)) or 'missing'})" for field, ids in fields.items())
        super().__init__('UNVERIFIED_MODEL_INPUTS:' + details)


def utc_now():
    return datetime.now(timezone.utc)


def _require(condition, code='SOURCE_ARCHIVE_INVALID'):
    if not condition:
        raise SourceArchiveError(code)


def _utc(value):
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00')) if isinstance(value, str) else value
        _require(type(result) is datetime and result.tzinfo is not None)
        _require(result.utcoffset().total_seconds() == 0)
        return result.astimezone(timezone.utc)
    except (AttributeError, TypeError, ValueError, OverflowError):
        raise SourceArchiveError('SOURCE_ARCHIVE_TIMESTAMP_INVALID') from None


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      ensure_ascii=False, allow_nan=False).encode('utf-8')


def _digest(value):
    return hashlib.sha256(_canonical(value)).hexdigest()


def _sha(value):
    return type(value) is str and re.fullmatch('[a-f0-9]{64}', value) is not None


def _uuid(value):
    try:
        _require(type(value) is str and str(UUID(value)) == value)
    except (ValueError, AttributeError):
        raise SourceArchiveError('SOURCE_CAPTURE_ID_INVALID') from None


def validate_capture(capture):
    """Validate archived HTTP bytes, metadata and their content fingerprints."""
    try:
        _require(type(capture) is dict)
        _require(capture.get('schema_version', CAPTURE_SCHEMA) == CAPTURE_SCHEMA)
        _uuid(capture['capture_id'])
        source = capture['source']
        endpoint = urlsplit(capture['endpoint'])
        _require(endpoint.scheme == 'https' and endpoint.username is None
                 and endpoint.password is None and not endpoint.fragment)
        year = capture['requested_season_year']
        _require(type(year) is int and 1900 <= year <= 9998)
        if source == API_SOURCE:
            _require(endpoint.netloc == 'api.football-data.org'
                     and endpoint.path == '/v4/competitions/PL/matches'
                     and endpoint.query in ('', 'season=' + str(year)))
        else:
            season_code = f'{year % 100:02d}{(year + 1) % 100:02d}'
            _require(source == CSV_SOURCE and endpoint.netloc in ('www.football-data.co.uk', 'football-data.co.uk')
                     and endpoint.path == '/mmz4281/' + season_code + '/E0.csv'
                     and not endpoint.query)
        _require(type(capture['http_status']) is int and capture['http_status'] == 200)
        started = _utc(capture['request_started_at_utc'])
        received = _utc(capture['response_received_at_utc'])
        _require(started <= received, 'SOURCE_CAPTURE_TIME_ORDER_INVALID')
        headers = capture['response_headers']
        _require(type(headers) is dict and set(headers) <= ALLOWED_HEADERS)
        _require(all(type(value) is str and len(value) <= 2048
                     and '\r' not in value and '\n' not in value for value in headers.values()))
        encoded = capture['raw_base64']
        _require(type(encoded) is str and len(encoded) <= (MAX_RAW_BYTES + 2) // 3 * 4)
        raw = base64.b64decode(encoded, validate=True)
        _require(0 < len(raw) <= MAX_RAW_BYTES
                 and base64.b64encode(raw).decode('ascii') == encoded)
        _require(_sha(capture['raw_sha256']) and hashlib.sha256(raw).hexdigest() == capture['raw_sha256'],
                 'SOURCE_CAPTURE_RAW_DIGEST_MISMATCH')
        if source == API_SOURCE:
            payload = json.loads(raw.decode('utf-8-sig'))
            _require(type(payload) is dict and _sha(capture['response_sha256'])
                     and _digest(payload) == capture['response_sha256'], 'SOURCE_CAPTURE_RESPONSE_DIGEST_MISMATCH')
        else:
            _require(capture.get('response_sha256') is None)
            raw.decode('utf-8-sig')
        return raw
    except SourceArchiveError:
        raise
    except (KeyError, TypeError, ValueError, UnicodeError, binascii.Error):
        raise SourceArchiveError('SOURCE_CAPTURE_INVALID') from None


def _document(capture):
    document = deepcopy(capture)
    for name in SERVER_FIELDS:
        document.pop(name, None)
    return document


def _receipt_times(capture, cutoff=None):
    received = _utc(capture['response_received_at_utc'])
    ingested = _utc(capture['database_ingested_at_utc'])
    confirmed = _utc(capture['commit_confirmed_at_utc'])
    _require(received <= ingested <= confirmed, 'SOURCE_CAPTURE_COMMIT_ORDER_INVALID')
    if cutoff is not None:
        _require(confirmed <= _utc(cutoff), 'SOURCE_CAPTURE_AFTER_CUTOFF')


class PostgresSourceArchive:
    """Insert once, then return a receipt only after the commit has completed."""

    def __init__(self, database, clock=utc_now):
        self.database = database
        self.clock = clock

    def save(self, capture):
        from psycopg.types.json import Jsonb

        document = _document(capture)
        document.setdefault('schema_version', CAPTURE_SCHEMA)
        document.setdefault('capture_id', str(uuid4()))
        validate_capture(document)
        fingerprint = _digest(document)
        try:
            with self.database.connect() as connection:
                row = connection.execute('''
                    INSERT INTO fr3_preview.source_captures
                        (capture_id,source,endpoint,requested_season_year,content_sha256,document)
                    VALUES (%s,%s,%s,%s,%s,%s)
                    ON CONFLICT(capture_id) DO NOTHING
                    RETURNING document,ingested_at,content_sha256''',
                    (document['capture_id'], document['source'], document['endpoint'],
                     document['requested_season_year'], fingerprint, Jsonb(document))).fetchone()
                if row is None:
                    row = connection.execute('''
                        SELECT document,ingested_at,content_sha256
                        FROM fr3_preview.source_captures WHERE capture_id=%s''',
                        (document['capture_id'],)).fetchone()
                _require(row is not None and row[2] == fingerprint and row[0] == document,
                         'SOURCE_CAPTURE_CONTENT_CONFLICT')
                result = deepcopy(row[0])
                result['database_ingested_at_utc'] = _utc(row[1]).isoformat()
            # A RETURNING timestamp alone precedes commit and cannot attest to it.
            confirmed = _utc(self.clock())
            ingested = _utc(result['database_ingested_at_utc'])
            # Windows clock samples can have coarser precision than PostgreSQL.
            # Wait for a real client sample instead of manufacturing a timestamp.
            deadline = time.monotonic() + 0.25
            while confirmed < ingested and time.monotonic() < deadline:
                time.sleep(0.002)
                confirmed = _utc(self.clock())
            result['commit_confirmed_at_utc'] = confirmed.isoformat()
            _receipt_times(result)
            return result
        except SourceArchiveError:
            raise
        except Exception:
            raise SourceArchiveError('SOURCE_ARCHIVE_WRITE_FAILED') from None

    def read(self, capture_id):
        _uuid(capture_id)
        try:
            with self.database.connect() as connection:
                connection.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
                row = connection.execute('''
                    SELECT document,ingested_at,content_sha256
                    FROM fr3_preview.source_captures WHERE capture_id=%s''', (capture_id,)).fetchone()
                _require(row is not None, 'SOURCE_CAPTURE_NOT_FOUND')
                document = deepcopy(row[0])
                _require(document['capture_id'] == capture_id and _digest(document) == row[2],
                         'SOURCE_CAPTURE_CONTENT_INVALID')
                validate_capture(document)
                document['database_ingested_at_utc'] = _utc(row[1]).isoformat()
            return document
        except SourceArchiveError:
            raise
        except Exception:
            raise SourceArchiveError('SOURCE_ARCHIVE_READ_FAILED') from None

    def validate_receipt(self, receipt, cutoff=None):
        validate_capture(receipt)
        _receipt_times(receipt, cutoff)
        stored = self.read(receipt['capture_id'])
        _require(_document(stored) == _document(receipt)
                 and _utc(stored['database_ingested_at_utc']) == _utc(receipt['database_ingested_at_utc']),
                 'SOURCE_CAPTURE_RECEIPT_MISMATCH')
        return True


class ArchivedSeasonClient:
    """Archive both responses before making a refreshed season eligible."""

    def __init__(self, client, archive, clock=utc_now, *, csv_capture=None):
        self.client = client
        self.archive = archive
        self.clock = clock
        self.csv_capture = csv_capture or self._fetch_csv
        self.csv_request_count = 0
        self.last_captures = None

    @property
    def request_count(self):
        return self.client.request_count

    @property
    def halted(self):
        return self.client.halted

    @property
    def _halt_reason(self):
        return getattr(self.client, '_halt_reason', None)

    def _fetch_csv(self, year):
        from .upcoming import NoRedirects

        code = f'{year % 100:02d}{(year + 1) % 100:02d}'
        endpoint = 'https://football-data.co.uk/mmz4281/' + code + '/E0.csv'
        started = self.clock()
        with build_opener(NoRedirects()).open(
                Request(endpoint, headers={'Accept': 'text/csv'}), timeout=12) as response:
            raw = response.read(MAX_RAW_BYTES + 1)
            status = response.status
            headers = {name.lower(): response.headers[name] for name in
                       ('Date', 'Content-Type', 'ETag', 'Last-Modified')
                       if response.headers.get(name) is not None}
        received = self.clock()
        _require(0 < len(raw) <= MAX_RAW_BYTES, 'SOURCE_CAPTURE_TOO_LARGE')
        return dict(schema_version=CAPTURE_SCHEMA, source=CSV_SOURCE, endpoint=endpoint,
            requested_season_year=year, request_started_at_utc=started.isoformat(),
            response_received_at_utc=received.isoformat(), http_status=status,
            response_headers=headers, raw_base64=base64.b64encode(raw).decode('ascii'),
            raw_sha256=hashlib.sha256(raw).hexdigest(), response_sha256=None)

    def fetch_season_matches(self, year=None):
        from .upcoming import ProviderFailure

        self.last_captures = None
        try:
            provider = self.client.fetch_season_capture(year)
            payload = json.loads(base64.b64decode(provider['raw_base64'], validate=True))
            resolved_year = int(payload['matches'][0]['season']['startDate'][:4])
            if year is not None:
                _require(resolved_year == year, 'SOURCE_CAPTURE_SEASON_MISMATCH')
            provider['requested_season_year'] = resolved_year
            provider_receipt = self.archive.save(provider)
            self.csv_request_count += 1
            csv_receipt = self.archive.save(self.csv_capture(resolved_year))
            self.last_captures = [provider_receipt, csv_receipt]
            return payload
        except ProviderFailure:
            raise
        except SourceArchiveError as error:
            raise ProviderFailure(error.code) from None
        except Exception:
            raise ProviderFailure('SOURCE_ARCHIVE_ACQUISITION_FAILED') from None


def _fixture_info(fixture):
    if type(fixture) is dict:
        value = fixture
        home, away = value['home_team'], value['away_team']
        kickoff = _utc(value['kickoff_at_utc'])
    else:
        value = fixture.model_dump(mode='json')
        home, away = value['home_team'], value['away_team']
        kickoff = _utc(fixture.kickoff_at_utc)
    return {
        'provider': API_SOURCE,
        'competition_id': value['competition_id'],
        'competition_code': value['competition_code'],
        'provider_match_id': value['provider_match_id'],
        'season_id': value['season_id'],
        'season_label': value['season_label'],
        'season_start_date': value['season_start_date'],
        'season_end_date': value['season_end_date'],
        'kickoff_at_utc': kickoff.isoformat(),
        'home_team': {'provider_id': home['provider_id'], 'canonical_team_id': home['canonical_team_id']},
        'away_team': {'provider_id': away['provider_id'], 'canonical_team_id': away['canonical_team_id']},
    }


def _csv_name(name, aliases):
    matches = aliases.get(name.casefold(), set())
    # CSV uses the shortened club name for the registered provider identity 1076.
    if name == 'Coventry':
        mapping = getattr(aliases, 'provider_mappings', {}).get(1076)
        _require(mapping == ('coventry city fc', 'coventry_city'), 'SOURCE_CSV_TEAM_MAPPING_INVALID')
        matches = {'coventry_city'}
    _require(len(matches) == 1, 'SOURCE_CSV_TEAM_MAPPING_INVALID')
    return next(iter(matches))


def _mapping_snapshot(aliases):
    return {
        'version': 'development-team-map-v2',
        'names': {name: sorted(values) for name, values in aliases.items()},
        'provider': {str(key): list(value) for key, value in
                     getattr(aliases, 'provider_mappings', {}).items()},
    }


def _mapping_from_snapshot(value):
    from .upcoming import TeamAliases

    _require(type(value) is dict and value['version'] == 'development-team-map-v2')
    _require(type(value['names']) is dict and len(value['names']) <= 5000)
    aliases = TeamAliases()
    for name, teams in value['names'].items():
        _require(type(name) is str and type(teams) is list
                 and all(type(team_id) is str for team_id in teams))
        aliases[name] = set(teams)
    _require(type(value['provider']) is dict and len(value['provider']) <= 5000)
    for identifier, entry in value['provider'].items():
        _require(type(entry) is list and len(entry) == 2
                 and all(type(part) is str for part in entry))
        aliases.provider_mappings[int(identifier)] = tuple(entry)
    _require(_mapping_snapshot(aliases) == value)
    return aliases


def _csv_match_rows(raw, aliases, year, *, required=()):
    """Identify each league fixture independently of its score or statistics."""
    from datetime import date

    reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig'), newline=''))
    columns = {'Div', 'Date', 'HomeTeam', 'AwayTeam', *required}
    _require(reader.fieldnames is not None and columns <= set(reader.fieldnames), 'SOURCE_CSV_COLUMNS_INVALID')
    seen = set()
    for position, row in enumerate(reader, start=2):
        if not any(value for value in row.values()):
            continue
        _require(row.get('Div') == 'E0', 'SOURCE_CSV_COMPETITION_INVALID')
        try:
            text_date = row['Date']
            pattern = '%d/%m/%Y' if len(text_date.rsplit('/', 1)[-1]) == 4 else '%d/%m/%y'
            day = datetime.strptime(text_date, pattern).date()
            _require(date(year, 7, 1) <= day < date(year + 1, 7, 1), 'SOURCE_CSV_SEASON_INVALID')
            home = _csv_name(row['HomeTeam'], aliases)
            away = _csv_name(row['AwayTeam'], aliases)
            _require(home != away, 'SOURCE_CSV_TEAM_MAPPING_INVALID')
            key = (day.isoformat(), home, away)
            _require(key not in seen, 'SOURCE_CSV_DUPLICATE_MATCH')
            seen.add(key)
        except (ValueError, TypeError, KeyError, AttributeError):
            raise SourceArchiveError('SOURCE_CSV_ROW_INVALID') from None
        yield key, position, row


def _csv_score(row):
    try:
        _require(all(re.fullmatch('[0-9]+', row[key]) for key in ('FTHG', 'FTAG')))
        score = (int(row['FTHG']), int(row['FTAG']))
        _require(max(score) <= 100)
        return score
    except (ValueError, TypeError, KeyError):
        raise SourceArchiveError('SOURCE_CSV_ROW_INVALID') from None


def _csv_rows(raw, aliases, year, limit):
    rows = {key: {'score': _csv_score(row), 'row_sha256': _digest(row), 'source_row': position}
            for key, position, row in _csv_match_rows(raw, aliases, year, required=('FTHG', 'FTAG'))}
    return {key: value for key, value in rows.items() if key[0] < limit.isoformat()}


def _selected(fixture, cutoff, captures, aliases):
    from datetime import date
    from .current_season import project_results
    from .upcoming import team

    _require(type(captures) is list and len(captures) == 2
             and {capture['source'] for capture in captures} == {API_SOURCE, CSV_SOURCE},
             'SOURCE_CAPTURE_PAIR_REQUIRED')
    _require(len({capture['capture_id'] for capture in captures}) == 2)
    sources = {}
    year = int(fixture['season_label'][:4])
    for capture in captures:
        raw = validate_capture(capture)
        _receipt_times(capture, cutoff)
        _require(capture['requested_season_year'] == year, 'SOURCE_CAPTURE_SEASON_MISMATCH')
        sources[capture['source']] = (capture, raw)
    api_capture, api_raw = sources[API_SOURCE]
    csv_capture, csv_raw = sources[CSV_SOURCE]
    payload = json.loads(api_raw.decode('utf-8-sig'))
    expected = SimpleNamespace(season_id=fixture['season_id'],
                               season_start_date=date.fromisoformat(fixture['season_start_date']),
                               season_end_date=date.fromisoformat(fixture['season_end_date']))
    view, _ = project_results(payload, _utc(api_capture['response_received_at_utc']), {}, aliases, expected,
                              _utc(api_capture['request_started_at_utc']), year)
    target = [match for match in payload['matches'] if match['id'] == fixture['provider_match_id']]
    _require(len(target) == 1, 'SOURCE_TARGET_FIXTURE_MISSING')
    target = target[0]
    _require(target['status'] == 'TIMED' and _utc(target['utcDate']) == _utc(fixture['kickoff_at_utc'])
             and target['homeTeam']['id'] == fixture['home_team']['provider_id']
             and target['awayTeam']['id'] == fixture['away_team']['provider_id'], 'SOURCE_TARGET_FIXTURE_MISMATCH')
    for side in ('home', 'away'):
        _require(team(target[side + 'Team'], aliases).canonical_team_id == fixture[side + '_team']['canonical_team_id'],
                 'SOURCE_TARGET_FIXTURE_MISMATCH')
    limit = min(_utc(fixture['kickoff_at_utc']).date(), cutoff.date())
    target_pair = (fixture['home_team']['canonical_team_id'], fixture['away_team']['canonical_team_id'])
    api_rows = {}
    projected = {row['provider_match_id']: row for row in view.rows}
    for match in payload['matches']:
        if match['status'] != 'FINISHED' or match['id'] == fixture['provider_match_id']:
            continue
        day = _utc(match['utcDate']).date()
        pair = tuple(team(match[side + 'Team'], aliases).canonical_team_id for side in ('home', 'away'))
        if day >= limit or pair == target_pair:
            continue
        _require(match['id'] in projected, 'SOURCE_API_RESULT_EXCLUDED')
        row = projected[match['id']]
        key = (day.isoformat(), *pair)
        _require(key not in api_rows, 'SOURCE_API_DUPLICATE_MATCH')
        api_rows[key] = (match, row)
    csv_rows = _csv_rows(csv_raw, aliases, year, limit)
    csv_rows = {key: row for key, row in csv_rows.items() if key[1:] != target_pair}
    _require(set(api_rows) == set(csv_rows), 'SOURCE_COVERAGE_MISMATCH')
    versions, selected_rows = [], []
    for key in sorted(api_rows):
        match, row = api_rows[key]
        csv_row = csv_rows[key]
        _require((row['home_goals'], row['away_goals']) == csv_row['score'], 'SOURCE_RESULT_MISMATCH')
        version = {'match_id': row['match_id'], 'provider_match_id': match['id'],
                   'match_date': key[0], 'home_team_id': key[1], 'away_team_id': key[2],
                   'home_goals': row['home_goals'], 'away_goals': row['away_goals'],
                   'api_capture_id': api_capture['capture_id'], 'csv_capture_id': csv_capture['capture_id'],
                   'api_object_sha256': _digest(match), 'csv_row_sha256': csv_row['row_sha256'],
                   'csv_source_row': csv_row['source_row'], 'actual_full_time_utc': 'unknown'}
        version['version_sha256'] = _digest(version)
        versions.append(version)
        selected_rows.append(row)
    return versions, selected_rows


def build_binding(fixture, view, eligible, cutoff, snapshot_sha, receipts, *, aliases=None):
    """Reconcile both archived response bodies before binding selected versions."""
    from .upcoming import load_aliases

    cutoff = _utc(cutoff)
    info = _fixture_info(fixture)
    _require(_sha(snapshot_sha) and cutoff < _utc(info['kickoff_at_utc']))
    captures = sorted(deepcopy(list(receipts)), key=lambda capture: capture['source'])
    aliases = load_aliases() if aliases is None else aliases
    versions, rows = _selected(info, cutoff, captures, aliases)
    api = next(capture for capture in captures if capture['source'] == API_SOURCE)
    _require(view.payload is not None and _digest(view.payload) == api['response_sha256']
             and _utc(view.summary.fetched_at_utc) == _utc(api['response_received_at_utc']),
             'SOURCE_VIEW_CAPTURE_MISMATCH')
    fields = ('match_id', 'provider_match_id', 'season', 'match_date', 'home_team_id', 'away_team_id',
              'home_goals', 'away_goals', 'home_shots', 'away_shots', 'home_shots_on_target',
              'away_shots_on_target', 'content_observed_at_utc')
    normalized = lambda values: sorted(({name: row.get(name) for name in fields} for row in values),
                                      key=lambda row: row['match_id'])
    _require(normalized(rows) == normalized(eligible), 'SOURCE_SELECTED_INPUT_MISMATCH')
    binding = {'schema_version': BINDING_SCHEMA, 'policy_version': POLICY,
               'input_cutoff_utc': cutoff.isoformat(), 'snapshot_sha256': snapshot_sha,
               'fixture': info, 'captures': captures, 'selected_versions': versions,
               'team_mapping': _mapping_snapshot(aliases),
               'actual_full_time_utc': 'unknown', 'original_publication_utc': 'unknown'}
    binding['content_sha256'] = _digest(binding)
    return binding


def validate_binding(binding, fixture=None, snapshot_sha=None, cutoff=None, receipts=None, *, archive=None):
    """Rebuild the cross-source selection from archived bytes for save/read checks."""
    try:
        _require(type(binding) is dict and binding.get('schema_version') == BINDING_SCHEMA
                 and binding.get('policy_version') == POLICY)
        content = deepcopy(binding)
        fingerprint = content.pop('content_sha256')
        _require(_sha(fingerprint) and _digest(content) == fingerprint, 'SOURCE_BINDING_DIGEST_MISMATCH')
        time = _utc(binding['input_cutoff_utc'])
        info = binding['fixture']
        _require(info == _fixture_info(info) and info['provider'] == API_SOURCE
                 and info['competition_id'] == 2021 and info['competition_code'] == 'PL'
                 and _sha(binding['snapshot_sha256']) and time < _utc(info['kickoff_at_utc']))
        _require(binding['actual_full_time_utc'] == binding['original_publication_utc'] == 'unknown')
        if fixture is not None:
            _require(info == _fixture_info(fixture), 'SOURCE_BINDING_FIXTURE_MISMATCH')
        if snapshot_sha is not None:
            _require(binding['snapshot_sha256'] == snapshot_sha, 'SOURCE_BINDING_SNAPSHOT_MISMATCH')
        if cutoff is not None:
            _require(time == _utc(cutoff), 'SOURCE_BINDING_CUTOFF_MISMATCH')
        captures = binding['captures']
        if receipts is not None:
            _require(sorted(captures, key=lambda capture: capture['source'])
                     == sorted(receipts, key=lambda capture: capture['source']), 'SOURCE_BINDING_RECEIPT_MISMATCH')
        if archive is not None:
            for capture in captures:
                archive.validate_receipt(capture, time)
        versions, _ = _selected(info, time, captures, _mapping_from_snapshot(binding['team_mapping']))
        _require(versions == binding['selected_versions'], 'SOURCE_BINDING_VERSIONS_MISMATCH')
        return True
    except SourceArchiveError:
        raise
    except Exception:
        raise SourceArchiveError('SOURCE_BINDING_INVALID') from None
