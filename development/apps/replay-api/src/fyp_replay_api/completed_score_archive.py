"""Strict prospective history from committed score, completion and schedule evidence."""
from contextlib import closing
import csv
from datetime import timedelta
import hashlib
import io
import json
from pathlib import Path
import sqlite3

from epl_prediction.contracts import (
    CoverageRevision, FixtureRevision, FixtureTimeline, HistoricalMatch, HistorySnapshot,
    Observation, ResultRevision, ShotsRevision, match_identity,
)

from .source_archive import SourceArchiveError, _canonical, _digest, _require, _utc
from .local_history import _configuration
from .strict_history import StrictHistoryEvidence
from .strict_score_archive import ArchivedScoreSource, INITIAL_API, INITIAL_CSV
from .upcoming import load_aliases, team


COMPLETION_FILTERS = {
    'tournamentId': 17, 'statusId': 2,
    'from': '2026-08-21T00:00:00Z', 'to': '2026-11-09T00:00:00Z',
}
GAP_FILTERS = {
    'tournamentId': 17, 'from': '2026-11-09T00:00:00Z', 'to': '2026-11-21T00:00:00Z',
}
ODDS_NAMES = {
    'Arsenal FC': 'arsenal', 'Aston Villa': 'aston_villa', 'AFC Bournemouth': 'bournemouth',
    'Brentford FC': 'brentford', 'Brighton & Hove Albion': 'brighton', 'Chelsea FC': 'chelsea',
    'Coventry City': 'coventry_city', 'Crystal Palace': 'crystal_palace', 'Everton FC': 'everton',
    'Fulham FC': 'fulham', 'Hull City': 'hull', 'Ipswich Town': 'ipswich', 'Leeds United': 'leeds',
    'Liverpool FC': 'liverpool', 'Manchester City': 'manchester_city',
    'Manchester United': 'manchester_united', 'Newcastle United': 'newcastle',
    'Nottingham Forest': 'nottingham_forest', 'Sunderland AFC': 'sunderland',
    'Tottenham Hotspur': 'tottenham',
}


def _read_json(directory, name):
    return json.loads((directory / name).read_bytes())


def fixture_query_scopes(season_payload, provider_match_id):
    """Derive both OddsPapi queries from the independent full EPL season inventory."""
    matches = season_payload['matches']
    league = season_payload['competition']
    by_id = {row['id']: row for row in matches}
    pairs = {(row['homeTeam']['id'], row['awayTeam']['id']) for row in matches}
    teams = {team_id for pair in pairs for team_id in pair}
    _require(league['id'] == 2021 and league['code'] == 'PL'
             and len(matches) == len(by_id) == len(pairs) == 380 and len(teams) == 20
             and all(home != away for home, away in pairs), 'COVERAGE_SEASON_INCOMPLETE')
    _require(provider_match_id in by_id, 'SOURCE_TARGET_FIXTURE_MISMATCH')
    season = by_id[provider_match_id]['season']
    _require(all(row['competition']['id'] == 2021 and row['competition']['code'] == 'PL'
                 and row['season']['id'] == season['id']
                 and row['season']['startDate'] == season['startDate'] for row in matches),
             'COVERAGE_SEASON_INCOMPLETE')
    start = _utc(season['startDate'] + 'T00:00:00Z')
    boundary = _utc(by_id[provider_match_id]['utcDate']).replace(hour=0, minute=0, second=0, microsecond=0)
    kickoffs = [_utc(row['utcDate']) for row in matches]
    prior = [kickoff for kickoff in kickoffs if kickoff < boundary]
    _require(prior and min(kickoffs) >= start, 'COVERAGE_RESULT_SET_MISMATCH')
    latest = max(prior)
    split = latest.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    if split == boundary:
        # On consecutive matchdays leave a nonempty, independently checked tail.
        split = latest + timedelta(seconds=1)
    _require(start < split < boundary, 'COVERAGE_GAP_DOES_NOT_REACH_TARGET')
    def utc_text(value):
        return value.isoformat().replace('+00:00', 'Z')
    return ({'tournamentId': 17, 'statusId': 2, 'from': utc_text(start), 'to': utc_text(split)},
            {'tournamentId': 17, 'from': utc_text(split), 'to': utc_text(boundary)})


def archived_cutoff_inventory(payload, fixture, as_of, completion_parameters, gap_parameters):
    """Bound a selected target to the actual intervals of an existing signed collection."""
    # Reuse the independent full-season schedule checks, including target identity.
    full_scope, _ = fixture_query_scopes(payload, fixture.provider_match_id)
    boundary = fixture.kickoff_at_utc.replace(hour=0, minute=0, second=0, microsecond=0)
    as_of = _utc(as_of)
    _require(as_of < fixture.kickoff_at_utc, 'FIXTURE_NOT_PREDICTABLE')
    completed = {k: str(v) for k, v in completion_parameters.items()}
    gap = {k: str(v) for k, v in gap_parameters.items()}
    _require(set(completed) == {'from','to','tournamentId','statusId'}
             and set(gap) == {'from','to','tournamentId'}
             and completed['from'] == full_scope['from'] and completed['statusId'] == '2'
             and completed['tournamentId'] == gap['tournamentId'] == '17'
             and completed['to'] == gap['from']
             and _utc(completed['from']) < _utc(gap['from']) < _utc(gap['to'])
             and _utc(gap['to']) >= min(boundary, as_of), 'COVERAGE_GAP_DOES_NOT_REACH_CUTOFF')
    eligible, future = set(), set()
    for row in payload['matches']:
        kickoff = _utc(row['utcDate'])
        if kickoff >= boundary:
            continue
        if kickoff > as_of:
            _require(row['status'] in ('SCHEDULED','TIMED'), 'COVERAGE_FUTURE_FIXTURE_UNVERIFIED')
            future.add(row['id'])
        else:
            # An elapsed kickoff without a certified full-time result is a gap, even when
            # the older football-data capture still describes the game as scheduled.
            _require(row['status'] == 'FINISHED' and kickoff < _utc(completed['to']),
                     'COVERAGE_RESULT_SET_MISMATCH')
            eligible.add(row['id'])
    return eligible, future


def cutoff_query_scopes(payload, match_id, as_of):
    """Request actual prior completions and a non-overlapping gap for the present selection."""
    completion, gap = fixture_query_scopes(payload, match_id)
    rows = payload['matches']
    target = next(r for r in rows if r['id'] == match_id)
    end = _utc(target['utcDate']).replace(hour=0, minute=0, second=0, microsecond=0)
    cutoff = _utc(as_of)
    prior = [r for r in rows if _utc(r['utcDate']) < end]
    elapsed = [r for r in prior if _utc(r['utcDate']) <= cutoff]
    _require(elapsed and all(r['status'] == 'FINISHED' for r in elapsed),
             'COVERAGE_RESULT_SET_MISMATCH')
    future = [_utc(r['utcDate']) for r in prior if _utc(r['utcDate']) > cutoff]
    if future:
        # Avoid a provider's inclusive upper bound also returning the next game.
        end = min(end, min(future) - timedelta(seconds=1))
    latest = max(_utc(r['utcDate']) for r in elapsed)
    split = min(latest.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1), end)
    if split == end:
        split = latest + timedelta(seconds=1)
    _require(latest < split < end and min(cutoff, _utc(target['utcDate']).replace(
        hour=0, minute=0, second=0, microsecond=0)) <= end, 'COVERAGE_GAP_DOES_NOT_REACH_CUTOFF')
    completion['to'] = gap['from'] = split.isoformat().replace('+00:00', 'Z')
    gap['to'] = end.isoformat().replace('+00:00', 'Z')
    return completion, gap


def read_odds_capture(directory, filters, *, empty=False):
    """Verify original response bytes, provider versions and the post-commit receipt."""
    directory = Path(directory)
    receipt = _read_json(directory, 'receipt.json')
    raw = (directory / 'response.json').read_bytes()
    body = json.loads(raw)
    _require(receipt['endpoint'] == 'https://api.oddspapi.io/v4/fixtures'
             and receipt['request_parameters'] == filters
             and hashlib.sha256(raw).hexdigest() == receipt['raw_sha256']
             and _digest(body) == receipt['response_sha256'], 'COMPLETION_CAPTURE_MISMATCH')
    times = [_utc(receipt[name]) for name in (
        'request_started_at_utc', 'response_received_at_utc', 'raw_persisted_at_utc',
        'ingestion_started_at_utc', 'ingested_at_utc',
    )]
    _require(times == sorted(times), 'COMPLETION_CAPTURE_TIME_ORDER_INVALID')
    rows = body
    if empty and receipt['http_status'] == 404:
        _require(body == {'error': {
            'message': 'No fixtures found for the specified criteria.',
            'code': 'FIXTURE_NOT_FOUND', 'details': 'Please check your filters and try again.',
        }}, 'COVERAGE_GAP_RESPONSE_INVALID')
        rows = []
    else:
        _require(receipt['http_status'] == 200 and type(rows) is list, 'COMPLETION_RESPONSE_INVALID')
    _require(receipt['fixture_count'] == len(rows), 'COMPLETION_CAPTURE_MISMATCH')
    if empty:
        _require(not rows, 'COVERAGE_GAP_NOT_EMPTY')
    with closing(sqlite3.connect((directory / 'archive.sqlite').as_uri() + '?mode=ro', uri=True)) as db:
        _require(db.execute('PRAGMA quick_check').fetchone() == ('ok',), 'COMPLETION_ARCHIVE_INVALID')
        stored = db.execute(
            'SELECT capture_id,raw_sha256,response_sha256,metadata_json,raw_response FROM captures',
        ).fetchall()
        _require(len(stored) == 1, 'COMPLETION_CAPTURE_MISMATCH')
        capture_id, raw_sha, response_sha, metadata, archived_raw = stored[0]
        expected_metadata = dict(receipt)
        expected_metadata.pop('ingested_at_utc')
        _require((capture_id, raw_sha, response_sha, archived_raw)
                 == (receipt['capture_id'], receipt['raw_sha256'], receipt['response_sha256'], raw)
                 and json.loads(metadata) == expected_metadata, 'COMPLETION_CAPTURE_MISMATCH')
        versions = db.execute(
            'SELECT capture_id,fixture_id,version_sha256,payload_json FROM versions ORDER BY fixture_id',
        ).fetchall()
        expected = sorted((capture_id, row['fixtureId'], _digest(row), _canonical(row).decode())
                          for row in rows)
        _require(versions == expected and len({row['fixtureId'] for row in rows}) == len(rows),
                 'COMPLETION_VERSIONS_MISMATCH')
    return receipt, rows


def read_committed_artifact(directory, kind):
    """Check the disk artifact against the committed SQLite copy and its receipt."""
    raw = (directory / f'{kind}.json').read_bytes()
    value = json.loads(raw)
    content = dict(value)
    _require(content.pop('content_sha256') == _digest(content), 'COMPLETION_BINDING_DIGEST_MISMATCH')
    receipt_name = 'binding-receipt.json' if kind == 'bindings' else 'coverage-receipt.json'
    receipt = _read_json(directory, receipt_name)
    sha = hashlib.sha256(raw).hexdigest()
    _require(receipt['artifact_kind'] == kind and receipt['artifact_sha256'] == sha
             and _utc(receipt['ingestion_started_at_utc']) <= _utc(receipt['ingested_at_utc']),
             'COMPLETION_BINDING_RECEIPT_MISMATCH')
    with closing(sqlite3.connect((directory / 'evidence.sqlite').as_uri() + '?mode=ro', uri=True)) as db:
        stored = db.execute('SELECT content_sha256,payload_json FROM artifacts WHERE kind=?', (kind,)).fetchone()
        _require(stored == (sha, raw.decode()), 'COMPLETION_BINDING_ARCHIVE_MISMATCH')
    return value, receipt


class CompletedArchiveSource:
    """Join already archived score versions with their timed completion observations."""

    def __init__(self, score_directory, completion_directory, binding_directory, *,
                 accepted_schedules=None, completion_revisions=(), completion_ledger=None, freshness_policy=None,
                 proof_loader=None, verifier=None):
        self.scores = ArchivedScoreSource(score_directory)
        self.completion_directory = Path(completion_directory).resolve()
        self.directory = Path(binding_directory).resolve()
        self.accepted_schedules = Path(accepted_schedules) if accepted_schedules is not None else None
        self.completion_revisions = tuple(completion_revisions)
        self.completion_ledger = Path(completion_ledger) if completion_ledger is not None else None
        self.freshness_policy = Path(freshness_policy) if freshness_policy is not None else None
        self.proof_loader = proof_loader
        self.verifier = verifier

    def selected_capture_records(self, fixture, snapshot):
        from .archive_authentication import trace_snapshot_captures
        return trace_snapshot_captures(self, fixture, snapshot)

    def authentication_evidence(self, fixture, snapshot):
        from .source_authentication import check_source_authentication
        inventory = self.selected_capture_records(fixture, snapshot)
        return check_source_authentication(snapshot, inventory, self.proof_loader, self.verifier)

    def freshness_evidence(self, fixture, snapshot):
        from .archive_freshness import inspect_archive_freshness
        evidence, _ = inspect_archive_freshness(self, fixture, snapshot)
        return evidence

    def __call__(self, fixture):
        try:
            return self._read(fixture)
        except SourceArchiveError:
            raise
        except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as error:
            raise SourceArchiveError('COMPLETED_HISTORY_INVALID') from error

    def _read(self, fixture):
        scores = self.scores(fixture)
        if scores is None:
            return None
        configuration_raw = (self.scores.directory / 'inputs/configuration.json').read_bytes()
        configuration_sha = self.scores._json('acceptance.json')['local_summary']['configuration_sha256']
        _require(hashlib.sha256(configuration_raw).hexdigest() == configuration_sha,
                 'COMPLETION_CONFIGURATION_MISMATCH')
        configuration = _configuration(configuration_raw)
        bindings, binding_receipt = read_committed_artifact(self.directory, 'bindings')
        coverage, coverage_receipt = read_committed_artifact(self.directory, 'coverage')
        completion, rows = read_odds_capture(self.completion_directory, COMPLETION_FILTERS)
        gap, _ = read_odds_capture(self.directory / 'gap', GAP_FILTERS, empty=True)
        for kind in ('selected-versions.json', 'archive.sqlite'):
            _require(bindings['score_archive_sha256'][kind]
                     == hashlib.sha256((self.scores.directory / kind).read_bytes()).hexdigest(),
                     'COMPLETION_SCORE_VERSION_MISMATCH')
        receipts, bodies = self.scores._read_captures(scores.cutoff_utc, int(fixture.season_label[:4]))
        mapping = _read_json(self.completion_directory, 'team-mapping.json')
        return self.assemble_history(fixture, configuration, scores, bindings, binding_receipt,
                                     coverage, coverage_receipt, receipts, bodies, completion, rows, gap, mapping)

    @staticmethod
    def assemble_history(fixture, configuration, scores, bindings, binding_receipt, coverage,
                         coverage_receipt, receipts, bodies, completion, rows, gap, mapping):
        # Match-day results are outside strict history. The checked empty interval
        # must cover the start of the target's UTC date.
        boundary = _utc(fixture.kickoff_at_utc).replace(hour=0, minute=0, second=0, microsecond=0)
        payload = bodies[INITIAL_API]
        cutoff_scope = coverage.get('eligibility_as_of_utc') if isinstance(coverage, dict) else None
        if cutoff_scope is None:
            _, gap_filters = fixture_query_scopes(payload, fixture.provider_match_id)
            _require(_utc(gap_filters['to']) == boundary and
                     (gap.get('parameters') == {k: str(v) for k, v in gap_filters.items()}
                      or gap.get('request_parameters') == gap_filters),
                     'COVERAGE_GAP_DOES_NOT_REACH_TARGET')
            prior = {row['id'] for row in payload['matches'] if _utc(row['utcDate']) < boundary}
        else:
            gap_filters = gap['parameters']
            prior, future = archived_cutoff_inventory(payload, fixture, cutoff_scope,
                                                      completion['parameters'], gap_filters)
        _require(bindings['schema_version'] == 'completed-score-bindings-v1'
                 and bindings['target_provider_match_id'] == fixture.provider_match_id
                 and bindings['completion_capture_id'] == completion['capture_id']
                 and bindings['completion_raw_sha256'] == completion['raw_sha256'],
                 'COMPLETION_BINDING_MISMATCH')
        api, csv_receipt = receipts[INITIAL_API], receipts[INITIAL_CSV]
        aliases = load_aliases()
        all_rows = payload['matches']
        known = {team(row[side], aliases).canonical_team_id for row in all_rows
                 for side in ('homeTeam', 'awayTeam')}
        pairs = {(team(row['homeTeam'], aliases).canonical_team_id,
                  team(row['awayTeam'], aliases).canonical_team_id) for row in all_rows}
        _require(None not in known and len(known) == 20 and len(all_rows) == len(pairs) == 380
                 and all(home != away for home, away in pairs), 'COVERAGE_SEASON_INCOMPLETE')
        _require(prior == {row.provider_match_id for row in scores.matches}
                 and all(row['status'] == 'FINISHED' for row in all_rows if row['id'] in prior),
                 'COVERAGE_RESULT_SET_MISMATCH')
        expected_ids = sorted(row.match_id for row in scores.matches)
        expected_coverage = dict(
            schema_version='strict-league-coverage-v1', season=fixture.season_label,
            before_date=fixture.kickoff_at_utc.date().isoformat(), expected_match_ids=expected_ids,
            full_season_fixture_count=380, prior_date_match_count=len(prior),
            football_data_capture_id=api['capture_id'], football_data_raw_sha256=api['raw_sha256'],
            gap_from=gap_filters['from'], gap_to=gap_filters['to'],
            gap_capture_id=gap['capture_id'], gap_raw_sha256=gap['raw_sha256'],
            gap_fixture_ids=[], binding_sha256=bindings['content_sha256'],
        )
        if cutoff_scope is not None:
            expected_coverage.update(eligibility_as_of_utc=cutoff_scope, future_prior_date_ids=sorted(future))
        _require(coverage == dict(expected_coverage, content_sha256=_digest(expected_coverage)),
                 'COVERAGE_BINDING_MISMATCH')

        rows_by_id = {row['fixtureId']: row for row in rows}
        team_map = {row['oddspapi_participant_id']: row for row in mapping}
        _require(len(team_map) == len(mapping) == 20, 'COMPLETION_TEAM_MAPPING_INVALID')
        links = {row['provider_match_id']: row for row in bindings['matches']}
        _require(len(links) == len(bindings['matches']) == len(scores.matches)
                 and set(links) == prior and len(rows) == len(prior), 'COMPLETION_MATCH_SET_MISMATCH')
        legacy_rows = {row['id']: row for row in all_rows}
        csv_rows = list(csv.DictReader(io.StringIO(bodies[INITIAL_CSV].decode('utf-8-sig'))))
        matches, used = [], set()
        score_observed = max(_utc(api['response_received_at_utc']),
                             _utc(csv_receipt['response_received_at_utc']),
                             _utc(completion['response_received_at_utc']))
        result_ingested = max(_utc(binding_receipt['ingested_at_utc']),
                              _utc(completion['ingested_at_utc']), _utc(api['ingested_at_utc']),
                              _utc(csv_receipt['ingested_at_utc']))
        _require(result_ingested >= score_observed, 'COMPLETION_CAPTURE_TIME_ORDER_INVALID')
        for score in scores.matches:
            link = links[score.provider_match_id]
            row = rows_by_id[link['completion_fixture_id']]
            legacy = legacy_rows[score.provider_match_id]
            canonical = []
            for side in (1, 2):
                identity = team_map[row[f'participant{side}Id']]
                _require(identity['oddspapi_name'] == row[f'participant{side}Name']
                         and identity['canonical_team_id'] == ODDS_NAMES[row[f'participant{side}Name']],
                         'COMPLETION_TEAM_MAPPING_INVALID')
                canonical.append(identity['canonical_team_id'])
            _require(canonical == [team(legacy[side], aliases).canonical_team_id
                                   for side in ('homeTeam', 'awayTeam')]
                     and _utc(row['startTime']) == _utc(legacy['utcDate'])
                     and row['statusId'] == 2 and row['sportId'] == 10 and row['tournamentId'] == 17
                     and row['fixtureId'] not in used, 'COMPLETION_FIXTURE_MISMATCH')
            used.add(row['fixtureId'])
            expected_link = dict(
                provider_match_id=score.provider_match_id, match_id=score.match_id,
                score_version_sha256=score.provider_version_sha256,
                csv_version_sha256=score.csv_version_sha256,
                completion_fixture_id=row['fixtureId'], completion_version_sha256=_digest(row),
                completed_at_utc=row['trueEndTime'],
            )
            _require(link == expected_link, 'COMPLETION_SCORE_VERSION_MISMATCH')
            completed = _utc(row['trueEndTime'])
            first_receipt = min(_utc(api['response_received_at_utc']),
                                _utc(csv_receipt['response_received_at_utc']),
                                _utc(completion['response_received_at_utc']))
            _require(_utc(row['trueStartTime']) < completed <= first_receipt, 'COMPLETION_TIME_INVALID')
            observation = Observation('football-data-oddspapi-result-v1', 'bound-result-' + _digest(link),
                                      score_observed, result_ingested)
            result = ResultRevision(1, _utc(legacy['utcDate']).date(), completed,
                                    score.home_goals, score.away_goals, observation)
            shot_revisions = ()
            if score.csv_position is not None:
                csv_row = csv_rows[score.csv_position - 2]
                _require(_digest(csv_row) == score.csv_version_sha256, 'COMPLETION_SCORE_VERSION_MISMATCH')
                measurements = [int(csv_row[name]) if csv_row.get(name) else None
                                for name in ('HS', 'AS', 'HST', 'AST')]
                shot_revisions = (ShotsRevision(1, *measurements, observation),)
            matches.append(HistoricalMatch(score.match_id, fixture.season_label, *canonical, (result,), shot_revisions))

        coverage_ingested = _utc(coverage_receipt['ingested_at_utc'])
        _require(coverage_ingested >= max(result_ingested, _utc(gap['ingested_at_utc'])),
                 'COVERAGE_RECEIPT_TIME_INVALID')
        coverage_observation = Observation(
            'football-data-oddspapi-coverage-v1', 'coverage-' + coverage['content_sha256'],
            max(score_observed, _utc(gap['response_received_at_utc'])), coverage_ingested,
        )
        league = CoverageRevision(1, fixture.season_label, fixture.kickoff_at_utc.date(),
                                  tuple(expected_ids), True, coverage_observation)
        domain_id = match_identity(fixture.season_label, fixture.home_team.canonical_team_id,
                                   fixture.away_team.canonical_team_id)
        schedule_observation = Observation('football-data-season-schedule-v1', api['capture_id'],
            _utc(api['response_received_at_utc']), _utc(api['ingested_at_utc']))
        target = FixtureRevision(domain_id, 1, fixture.season_label, fixture.home_team.canonical_team_id,
            fixture.away_team.canonical_team_id, fixture.kickoff_at_utc.date(), fixture.kickoff_at_utc,
            'scheduled', 'UTC', True, 'football-data-v4-utcDate', schedule_observation)
        history = HistorySnapshot('completed-history-' + coverage['content_sha256'],
                                   tuple(sorted(known)), tuple(matches), (league,))
        return StrictHistoryEvidence(FixtureTimeline(domain_id, (target,)), history,
                                     configuration['configuration_version'], 'prospective_unverified')
