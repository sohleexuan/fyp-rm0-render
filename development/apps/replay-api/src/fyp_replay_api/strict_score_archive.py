"""Read the offline provider/CSV score archive at its original cutoff."""
from contextlib import closing
import csv
from dataclasses import dataclass
from datetime import datetime, timedelta
import hashlib
import io
import json
from pathlib import Path
import sqlite3

from .current_season import project_results
from .source_archive import (
    API_SOURCE, CSV_SOURCE, SourceArchiveError, _canonical, _csv_rows, _digest,
    _fixture_info, _require, _utc,
)
from .upcoming import load_aliases, project


INITIAL_API = 'initial-provider'
INITIAL_CSV = 'initial-csv'
LATE_API = 'after-cutoff-provider'
CAPTURES = {
    INITIAL_API: (API_SOURCE, 'captures/initial-provider.json'),
    INITIAL_CSV: (CSV_SOURCE, 'captures/initial-csv.csv'),
    LATE_API: (API_SOURCE, 'captures/after-cutoff-provider.json'),
}


@dataclass(frozen=True)
class ArchivedScore:
    provider_match_id: int
    match_id: str
    home_goals: int
    away_goals: int
    provider_capture_id: str
    provider_version_sha256: str
    csv_capture_id: str
    csv_position: int | None
    csv_version_sha256: str | None


@dataclass(frozen=True)
class ArchivedScoreEvidence:
    cutoff_utc: datetime
    matches: tuple[ArchivedScore, ...]
    capture_count: int


class ArchivedScoreSource:
    """Server-owned source for the existing SQLite acceptance archive."""

    def __init__(self, directory):
        self.directory = Path(directory).resolve()

    def __call__(self, fixture):
        try:
            return self._read(fixture)
        except SourceArchiveError:
            raise
        except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, OverflowError) as error:
            raise SourceArchiveError('STRICT_SCORE_ARCHIVE_INVALID') from error

    def _json(self, name):
        return json.loads((self.directory / name).read_bytes())

    def _read(self, fixture):
        report = self._json('acceptance.json')
        if report['fixture']['provider_match_id'] != fixture.provider_match_id:
            return None
        info = _fixture_info(fixture)
        _require(info == _fixture_info(report['fixture']), 'SOURCE_TARGET_FIXTURE_MISMATCH')
        cutoff = _utc(self._json('cutoff.json')['input_cutoff_utc'])
        _require(cutoff == _utc(report['input_cutoff_utc']) < _utc(info['kickoff_at_utc']),
                 'SOURCE_BINDING_CUTOFF_MISMATCH')
        year = int(info['season_label'][:4])
        receipts, bodies = self._read_captures(cutoff, year)
        matches, selected = self.select_matches(fixture, cutoff, receipts, bodies)
        _require(matches and selected == self._json('selected-versions.json'),
                 'SOURCE_BINDING_VERSIONS_MISMATCH')
        return ArchivedScoreEvidence(cutoff, tuple(matches), 2)

    @staticmethod
    def select_matches(fixture, cutoff, receipts, bodies, *, eligibility_as_of=None):
        info = _fixture_info(fixture)
        year = int(info['season_label'][:4])
        payload = bodies[INITIAL_API]
        aliases = load_aliases()
        fixtures, _ = project(payload, aliases)
        targets = [item for item in fixtures if item.provider_match_id == fixture.provider_match_id]
        _require(len(targets) == 1 and _fixture_info(targets[0]) == info,
                 'SOURCE_TARGET_FIXTURE_MISMATCH')
        api = receipts[INITIAL_API]
        csv_receipt = receipts[INITIAL_CSV]
        view, _ = project_results(
            payload, _utc(api['response_received_at_utc']), {}, aliases, fixture,
            _utc(api['request_started_at_utc']), year,
        )
        _require(view.summary.state == 'available', 'STRICT_SCORE_ARCHIVE_INVALID')
        date_limit = cutoff.date() if eligibility_as_of is None else _utc(eligibility_as_of).date() + timedelta(days=1)
        limit = min(date_limit, fixture.kickoff_at_utc.date())
        target_pair = (fixture.home_team.canonical_team_id, fixture.away_team.canonical_team_id)
        csv_rows = _csv_rows(bodies[INITIAL_CSV], aliases, year, limit)
        raw_matches = {row['id']: row for row in payload['matches']}
        selected, matches, used_csv = [], [], set()
        for row in view.rows:
            pair = (row['home_team_id'], row['away_team_id'])
            provider_id = row['provider_match_id']
            if (row['match_date'] >= limit.isoformat() or pair == target_pair
                    or provider_id == fixture.provider_match_id):
                continue
            key = (row['match_date'], *pair)
            partner = csv_rows.get(key)
            if partner is None:
                _require(eligibility_as_of is not None, f'MISSING_RESULTS_CSV_MATCH_{provider_id}')
            else:
                _require(key not in used_csv and partner['score'] == (row['home_goals'], row['away_goals']),
                         'SOURCE_RESULT_MISMATCH')
                used_csv.add(key)
            match = ArchivedScore(
                provider_id, row['match_id'], row['home_goals'], row['away_goals'], api['capture_id'],
                _digest(raw_matches[provider_id]), csv_receipt['capture_id'],
                partner['source_row'] if partner else None, partner['row_sha256'] if partner else None,
            )
            matches.append(match)
            selected.append(dict(
                row, provider_capture_id=match.provider_capture_id,
                provider_version_sha256=match.provider_version_sha256,
                csv_capture_id=match.csv_capture_id, csv_position=match.csv_position,
                csv_version_sha256=match.csv_version_sha256,
                provider_received_at_utc=api['response_received_at_utc'],
                provider_ingested_at_utc=api['ingested_at_utc'],
                csv_received_at_utc=csv_receipt['response_received_at_utc'],
                csv_ingested_at_utc=csv_receipt['ingested_at_utc'],
                actual_full_time_utc='unknown',
            ))
        _require(used_csv == {key for key in csv_rows if key[1:] != target_pair},
                 'SOURCE_COVERAGE_MISMATCH')
        return matches, selected

    def _read_captures(self, cutoff, year):
        lines = (self.directory / 'receipts.jsonl').read_bytes().splitlines()
        receipts = {row['capture_id']: row for row in map(json.loads, lines)}
        _require(len(lines) == len(receipts) and receipts.keys() == CAPTURES.keys(),
                 'SOURCE_CAPTURE_SET_MISMATCH')
        manifest = self._json('initial-archive-manifest.json')
        _require(len(manifest) == 2 and {row['capture_id'] for row in manifest} == {INITIAL_API, INITIAL_CSV},
                 'SOURCE_CAPTURE_SET_MISMATCH')
        for row in manifest:
            fields = dict(row)
            recorded_at = _utc(fields.pop('receipt_archived_at_utc'))
            receipt = receipts[fields['capture_id']]
            _require(fields == receipt and _utc(receipt['ingested_at_utc']) <= recorded_at <= cutoff,
                     'SOURCE_BINDING_RECEIPT_MISMATCH')
        _require(_utc(receipts[LATE_API]['response_received_at_utc']) > cutoff,
                 'SOURCE_BINDING_CUTOFF_MISMATCH')

        bodies = {}
        uri = (self.directory / 'archive.sqlite').as_uri() + '?mode=ro&immutable=1'
        with closing(sqlite3.connect(uri, uri=True)) as database:
            _require(database.execute('PRAGMA quick_check').fetchone() == ('ok',),
                     'SOURCE_ARCHIVE_SQLITE_INVALID')
            ids = {row[0] for row in database.execute('SELECT capture_id FROM captures')}
            _require(ids == receipts.keys(), 'SOURCE_CAPTURE_SET_MISMATCH')
            total = 0
            for capture_id, (source, raw_file) in CAPTURES.items():
                receipt = receipts[capture_id]
                bodies[capture_id] = self._read_capture(database, receipt, source, raw_file, year)
                total += receipt['record_count']
            _require(database.execute('SELECT count(*) FROM versions').fetchone() == (total,),
                     'SOURCE_BINDING_VERSIONS_MISMATCH')
        return receipts, bodies

    def _read_capture(self, database, receipt, source, raw_file, year):
        capture_id = receipt['capture_id']
        endpoint = (f'https://api.football-data.org/v4/competitions/PL/matches?season={year}'
                    if source == API_SOURCE else
                    f'https://football-data.co.uk/mmz4281/{year % 100:02d}{(year + 1) % 100:02d}/E0.csv')
        _require((receipt['source'], receipt['raw_file'], receipt['endpoint'], receipt['http_status'],
                  receipt['ingestion_store'], receipt['actual_full_time_utc'])
                 == (source, raw_file, endpoint, 200, 'archive.sqlite', 'unknown'),
                 'SOURCE_BINDING_RECEIPT_MISMATCH')
        times = [_utc(receipt[name]) for name in (
            'request_started_at_utc', 'response_received_at_utc', 'raw_persisted_at_utc',
            'ingestion_started_at_utc', 'ingested_at_utc',
        )]
        _require(times == sorted(times), 'SOURCE_CAPTURE_TIME_ORDER_INVALID')
        metadata = database.execute(
            'SELECT capture_id,source,url,request_started_at_utc,received_at_utc,raw_path,'
            'raw_sha256,response_sha256 FROM captures WHERE capture_id=?', (capture_id,),
        ).fetchone()
        _require(metadata == tuple(receipt[name] for name in (
            'capture_id', 'source', 'endpoint', 'request_started_at_utc', 'response_received_at_utc',
            'raw_file', 'raw_sha256', 'response_sha256',
        )), 'SOURCE_BINDING_RECEIPT_MISMATCH')
        raw = (self.directory / raw_file).read_bytes()
        _require(hashlib.sha256(raw).hexdigest() == receipt['raw_sha256'],
                 'SOURCE_CAPTURE_RAW_DIGEST_MISMATCH')
        response_digest = None
        if source == API_SOURCE:
            body = json.loads(raw)
            response_digest = _digest(body)
            rows = [(str(row['id']), row) for row in body['matches']]
        else:
            body = raw
            csv_rows = [row for row in csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
                        if row.get('Div') == 'E0']
            rows = [(str(position), row) for position, row in enumerate(csv_rows, 2)]
        _require(response_digest == receipt['response_sha256'] and len(rows) == receipt['record_count'],
                 'SOURCE_CAPTURE_RESPONSE_DIGEST_MISMATCH')
        versions = database.execute(
            'SELECT source_match_id,version_sha256,payload_json FROM versions '
            'WHERE capture_id=? ORDER BY source_match_id', (capture_id,),
        ).fetchall()
        expected = []
        for match_id, row in rows:
            encoded = _canonical(row)
            expected.append((match_id, hashlib.sha256(encoded).hexdigest(), encoded.decode('utf-8')))
        _require(versions == sorted(expected), 'SOURCE_BINDING_VERSIONS_MISMATCH')
        return body
