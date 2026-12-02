"""Build strict inputs from one accepted local collection; never fetch on a page read."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from functools import partial
import hashlib
import json
import os
from pathlib import Path
import sqlite3

from epl_prediction.features import build_feature_snapshot, partial_input_coverage
from epl_prediction.serialization import content_sha256

from .archive_authentication import bound_inventory
from .completed_score_archive import CompletedArchiveSource, ODDS_NAMES, archived_cutoff_inventory, fixture_query_scopes
from .local_history import _configuration
from .source_archive import API_SOURCE, CSV_SOURCE, UnverifiedModelInputs, _canonical, _digest, _fixture_info, _require, _utc
from .strict_score_archive import ArchivedScoreSource, ArchivedScoreEvidence, INITIAL_API, INITIAL_CSV
from .transport_proof import TransportVerifier, load_proof, read_capture
from .upcoming import UpcomingResponse, load_aliases, project, team, upcoming_window, utc_now


def _packet(cycle, role, source, endpoint, params):
    receipt, raw = read_capture(cycle, role)
    _require(receipt['source'] == source and receipt['role'] == role and receipt['endpoint'] == endpoint
             and receipt['parameters'] == {k: str(v) for k, v in params.items()}, 'COLLECTED_REQUEST_MISMATCH')
    _require(receipt['http_status'] == 200 or (role == 'coverage_gap' and receipt['http_status'] == 404),
             'COLLECTED_HTTP_STATUS_INVALID')
    return receipt, raw


def _score_packets(cycle, year):
    api, api_raw = _packet(cycle, 'season_fixtures', API_SOURCE,
                           'https://api.football-data.org/v4/competitions/PL/matches', {'season': year})
    csv, csv_raw = _packet(cycle, 'season_results_csv', CSV_SOURCE,
                           f'https://football-data.co.uk/mmz4281/{year % 100:02d}{(year + 1) % 100:02d}/E0.csv', {})
    return {INITIAL_API: api, INITIAL_CSV: csv}, {INITIAL_API: json.loads(api_raw), INITIAL_CSV: csv_raw}


def _odds_packets(cycle, *, scopes):
    endpoint = 'https://api.oddspapi.io/v4/fixtures'
    completion_filters, gap_filters = scopes
    completion, raw = _packet(cycle, 'historical_completions', 'oddspapi', endpoint, completion_filters)
    gap, gap_raw = _packet(cycle, 'coverage_gap', 'oddspapi', endpoint, gap_filters)
    empty = json.loads(gap_raw)
    if gap['http_status'] == 404:
        _require(isinstance(empty, dict) and empty.get('error', {}).get('code') == 'FIXTURE_NOT_FOUND',
                 'COVERAGE_GAP_RESPONSE_INVALID')
    else:
        _require(empty == [], 'COVERAGE_GAP_NOT_EMPTY')
    rows = json.loads(raw)
    _require(type(rows) is list and len({r['fixtureId'] for r in rows}) == len(rows),
             'COMPLETION_VERSIONS_MISMATCH')
    return completion, rows, gap


def _history_scopes(cycle, history):
    fixture = history['fixture']
    receipt, raw = _packet(cycle, 'season_fixtures', API_SOURCE,
                           'https://api.football-data.org/v4/competitions/PL/matches',
                           {'season': int(fixture['season_label'][:4])})
    _require(receipt == history['captures']['season_fixtures'], 'COLLECTED_CAPTURE_MISMATCH')
    if 'eligibility_as_of_utc' in history['coverage']:
        return tuple(history['captures'][role]['parameters'] for role in ('historical_completions', 'coverage_gap'))
    return fixture_query_scopes(json.loads(raw), fixture['provider_match_id'])


def _accepted(history_directory):
    uri = (Path(history_directory) / 'history.sqlite').resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True)) as db:
        raw, digest, accepted, seal = db.execute(
            'SELECT document,document_sha256,accepted_at_utc,receipt_sha256 FROM history WHERE id=1'
        ).fetchone()
    _require(hashlib.sha256(raw).hexdigest() == digest and seal == _digest([digest, accepted]),
             'COLLECTED_HISTORY_ACCEPTANCE_MISMATCH')
    return json.loads(raw), accepted


class _CollectedScores:
    def __init__(self, cycle, history_directory):
        self.directory = Path(cycle)
        self.history_directory = history_directory

    def _read_captures(self, cutoff, year):
        receipts, bodies = _score_packets(self.directory, year)
        _require(all(_utc(row['ingested_at_utc']) <= cutoff for row in receipts.values()),
                 'COLLECTED_SCORE_AFTER_CUTOFF')
        return receipts, bodies

    def __call__(self, fixture):
        doc, accepted = _accepted(self.history_directory)
        if doc['fixture']['provider_match_id'] != fixture.provider_match_id:
            return None
        _require(doc['fixture'] == _fixture_info(fixture), 'SOURCE_TARGET_FIXTURE_MISMATCH')
        cutoff = _utc(doc['score_cutoff_utc'])
        packets = self._read_captures(cutoff, fixture.season_start_date.year)
        matches, rows = ArchivedScoreSource.select_matches(fixture, cutoff, *packets,
            eligibility_as_of=doc['coverage'].get('eligibility_as_of_utc'))
        _require(matches and rows == doc['selected_versions'] and cutoff <= _utc(accepted),
                 'SOURCE_BINDING_VERSIONS_MISMATCH')
        return ArchivedScoreEvidence(cutoff, tuple(matches), 2)


def _make_document(cycle, fixture, configuration_path, mapping_path, *, eligibility_as_of=None):
    receipts, bodies = _score_packets(cycle, fixture.season_start_date.year)
    cutoff = max(_utc(row['ingested_at_utc']) for row in receipts.values())
    _require(cutoff < fixture.kickoff_at_utc and fixture.status == 'TIMED', 'FIXTURE_NOT_PREDICTABLE')
    matches, selected = ArchivedScoreSource.select_matches(fixture, cutoff, receipts, bodies,
                                                          eligibility_as_of=eligibility_as_of)
    if eligibility_as_of is None:
        scopes = fixture_query_scopes(bodies[INITIAL_API], fixture.provider_match_id)
    else:
        # Keep the original provider parameters, signature and response unmodified.
        scopes = tuple(read_capture(cycle, role)[0]['parameters']
                       for role in ('historical_completions', 'coverage_gap'))
        eligible, future = archived_cutoff_inventory(bodies[INITIAL_API], fixture, eligibility_as_of, *scopes)
        _require(eligible == {m.provider_match_id for m in matches}, 'COVERAGE_RESULT_SET_MISMATCH')
    completion, rows, gap = _odds_packets(cycle, scopes=scopes)
    _, gap_filters = scopes
    api = receipts[INITIAL_API]
    by_id = {m['id']: m for m in bodies[INITIAL_API]['matches']}
    by_identity = {(ODDS_NAMES[r['participant1Name']], ODDS_NAMES[r['participant2Name']], _utc(r['startTime'])): r
                   for r in rows}
    _require(len(by_identity) == len(rows) == len(matches) and matches, 'COMPLETION_MATCH_SET_MISMATCH')
    aliases = load_aliases()
    links = []
    for score in matches:
        match = by_id[score.provider_match_id]
        home, away = (team(match[side], aliases).canonical_team_id for side in ('homeTeam', 'awayTeam'))
        row = by_identity[(home, away, _utc(match['utcDate']))]
        links.append(dict(provider_match_id=score.provider_match_id, match_id=score.match_id,
                          score_version_sha256=score.provider_version_sha256, csv_version_sha256=score.csv_version_sha256,
                          completion_fixture_id=row['fixtureId'], completion_version_sha256=_digest(row),
                          completed_at_utc=row['trueEndTime']))
    bindings = dict(schema_version='completed-score-bindings-v1', target_provider_match_id=fixture.provider_match_id,
                    selected_versions_sha256=_digest(selected), completion_capture_id=completion['capture_id'],
                    completion_raw_sha256=completion['raw_sha256'], matches=links)
    bindings['content_sha256'] = _digest(bindings)
    coverage = dict(schema_version='strict-league-coverage-v1', season=fixture.season_label,
                    before_date=fixture.kickoff_at_utc.date().isoformat(), expected_match_ids=sorted(m.match_id for m in matches),
                    full_season_fixture_count=len(by_id), prior_date_match_count=len(matches),
                    football_data_capture_id=api['capture_id'], football_data_raw_sha256=api['raw_sha256'],
                    gap_from=gap_filters['from'], gap_to=gap_filters['to'], gap_capture_id=gap['capture_id'],
                    gap_raw_sha256=gap['raw_sha256'], gap_fixture_ids=[], binding_sha256=bindings['content_sha256'])
    if eligibility_as_of is not None:
        coverage.update(eligibility_as_of_utc=_utc(eligibility_as_of).isoformat(), future_prior_date_ids=sorted(future))
        _require(all(_utc(row['trueEndTime']) <= _utc(eligibility_as_of) for row in rows)
                 and max(_utc(r['ingested_at_utc']) for r in (*receipts.values(), completion, gap)) <= eligibility_as_of,
                 'COLLECTED_CAPTURE_AFTER_CUTOFF')
    coverage['content_sha256'] = _digest(coverage)
    configuration = _configuration(Path(configuration_path).read_bytes())
    mapping = json.loads(Path(mapping_path).read_bytes())
    scores = ArchivedScoreEvidence(cutoff, tuple(matches), 2)
    # Validate the entire projected input before accepting its durable binding.
    # Replay package validation at its original eligibility instant, including on a cold restore.
    validation_at = _utc(eligibility_as_of) if eligibility_as_of is not None else datetime.now(timezone.utc)
    validation_time = {'ingested_at_utc': validation_at.isoformat()}
    evidence = CompletedArchiveSource.assemble_history(fixture, configuration, scores, bindings, validation_time, coverage,
                                            validation_time, receipts, bodies, completion, rows, gap, mapping)
    doc = dict(schema_version='collected-strict-history-v1', fixture=_fixture_info(fixture),
                score_cutoff_utc=cutoff.isoformat(), configuration=configuration, team_mapping=mapping,
                selected_versions=selected, bindings=bindings, coverage=coverage,
                captures={r['role']: r for r in (*receipts.values(), completion, gap)})
    missing = {m.match_id: m.provider_match_id for m in matches if m.csv_position is None}
    if eligibility_as_of is not None:
        doc['input_coverage'] = partial_input_coverage(evidence, _utc(validation_time['ingested_at_utc']), missing)
    return doc


def _require_verified_inputs(doc):
    blocked = doc.get('input_coverage', {}).get('blocked', {})
    if blocked:
        raise UnverifiedModelInputs(blocked)


def accept_collection(cycle, fixture, configuration_path, mapping_path, *, history_directory=None,
                      eligibility_as_of=None):
    """Background-only join and acceptance of the four captures. Retries preserve the original time."""
    doc = _make_document(cycle, fixture, configuration_path, mapping_path, eligibility_as_of=eligibility_as_of)
    _require_verified_inputs(doc)
    raw = _canonical(doc)
    digest = hashlib.sha256(raw).hexdigest()
    directory = Path(history_directory if history_directory is not None else cycle).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(directory / 'history.sqlite')) as db:
        _require(db.execute('PRAGMA journal_mode').fetchone()[0] == 'delete', 'COLLECTED_JOURNAL_INVALID')
        db.execute('PRAGMA synchronous=FULL')
        with db:
            db.execute('BEGIN EXCLUSIVE')
            db.execute('CREATE TABLE IF NOT EXISTS history (id INTEGER PRIMARY KEY CHECK(id=1), '
                       'document BLOB NOT NULL, document_sha256 TEXT NOT NULL, accepted_at_utc TEXT NOT NULL, '
                       'receipt_sha256 TEXT NOT NULL)')
            row = db.execute('SELECT document FROM history WHERE id=1').fetchone()
            if row is None:
                at = datetime.now(timezone.utc)
                _require(max(_utc(r['ingested_at_utc']) for r in doc['captures'].values()) <= at < fixture.kickoff_at_utc,
                         'COLLECTED_HISTORY_TIME_INVALID')
                accepted = at.isoformat()
                db.execute('INSERT INTO history VALUES(1,?,?,?,?)',
                           (raw, digest, accepted, _digest([digest, accepted])))
            else:
                _require(row[0] == raw, 'COLLECTED_HISTORY_ALREADY_BOUND')
    saved, accepted = _accepted(directory)
    _require(saved == doc, 'COLLECTED_HISTORY_ACCEPTANCE_MISMATCH')
    return dict(accepted_at_utc=accepted, history_sha256=digest, match_count=len(doc['selected_versions']),
                binding_sha256=doc['bindings']['content_sha256'], coverage_sha256=doc['coverage']['content_sha256'])


class _ArchivedSeasonListing:
    """Immutable season capture with a newly evaluated match window on every read."""

    def __init__(self, source, clock):
        self.clock = clock
        self.provider = self
        payload, self.retrieved_at = source.season_capture()
        self.items, self.warnings = project(payload, load_aliases())
        self.local_reads = 1

    def fixtures(self, query=''):
        now = self.clock()
        start = now.date()
        usable = self.retrieved_at <= now
        items = upcoming_window(self.items, query, now) if usable else []
        return UpcomingResponse(
            schedule_mode='archive', state=('available' if items else 'empty') if usable else 'unavailable',
            issue=None if usable else 'PROVIDER_UNAVAILABLE',
            retrieved_at_utc=self.retrieved_at if usable else None, checked_at_utc=now,
            next_refresh_at_utc=None,
            window_start_date=start, window_end_date_exclusive=start + timedelta(days=14),
            cached=True, warnings=self.warnings if usable else [], items=items,
        )

    cached_fixtures = fixtures


class CollectedHistorySource(CompletedArchiveSource):
    def __init__(self, cycle, *, proof_loader=None, verifier=None, accepted_schedules=None, freshness_policy=None,
                 completion_archive=None, history_directory=None):
        self.cycle = Path(cycle).resolve()
        self.history_directory = Path(history_directory).resolve() if history_directory is not None else self.cycle
        self.completion_archive = completion_archive
        if proof_loader is None:
            proof_loader = partial(load_proof, self.cycle)
        if verifier is None and os.environ.get('LOCALAPPDATA'):
            # Trust is configured outside the collected archive and its signed documents.
            pin = Path(os.environ['LOCALAPPDATA']) / 'FYP/strict-source-collector/v1/observer-public.pem'
            try:
                verifier = TransportVerifier(pin)
            except (OSError, ValueError, ImportError):
                verifier = None
        super().__init__(self.cycle, self.cycle, self.cycle, accepted_schedules=accepted_schedules,
                         freshness_policy=freshness_policy, proof_loader=proof_loader, verifier=verifier)
        self.scores = _CollectedScores(self.cycle, self.history_directory)

    def inspect_freshness(self, fixture, snapshot):
        from .archive_freshness import inspect_archive_freshness
        _, accepted = _accepted(self.history_directory)
        return inspect_archive_freshness(self, fixture, snapshot, selected_inventory_accepted_at=_utc(accepted))

    def freshness_evidence(self, fixture, snapshot):
        evidence, _ = self.inspect_freshness(fixture, snapshot)
        return evidence

    def read_completion_freshness(self, fixture, cutoff):
        if self.completion_archive is None:
            return dict(complete=False, reason='NO_ACCEPTED_COMPLETION_BATCH_BY_CUTOFF', batches=[], versions={})
        from .collected_completion_freshness import read_collected_completion_ledger
        ledger, bindings, completions = self.completion_archive
        return read_collected_completion_ledger(self.cycle, cutoff, history_directory=self.history_directory,
                                                legacy_ledger=ledger, legacy_bindings=bindings,
                                                legacy_completion=completions)

    def offline_schedule(self, clock=utc_now):
        return _ArchivedSeasonListing(self, clock)

    def season_payload(self):
        payload, _ = self.season_capture()
        return payload

    def season_capture(self):
        record, raw = read_capture(self.cycle, 'season_fixtures')
        doc, _ = _accepted(self.history_directory)
        _require(record == doc['captures']['season_fixtures'], 'COLLECTED_CAPTURE_MISMATCH')
        return json.loads(raw), _utc(record['response_received_at_utc'])

    def _read_inputs(self, fixture):
        scores = self.scores(fixture)
        if scores is None:
            return None
        doc, accepted = _accepted(self.history_directory)
        receipts, bodies = self.scores._read_captures(scores.cutoff_utc, fixture.season_start_date.year)
        scopes = _history_scopes(self.cycle, doc)
        completion, rows, gap = _odds_packets(self.cycle, scopes=scopes)
        _require({r['role']: r for r in (*receipts.values(), completion, gap)} == doc['captures'],
                 'COLLECTED_CAPTURE_MISMATCH')
        commit = {'ingested_at_utc': accepted}
        history = self.assemble_history(fixture, doc['configuration'], scores, doc['bindings'], commit,
                                        doc['coverage'], commit, receipts, bodies, completion, rows, gap, doc['team_mapping'])
        missing = {m.match_id: m.provider_match_id for m in scores.matches if m.csv_position is None}
        if missing or 'input_coverage' in doc:
            checks = partial_input_coverage(history, _utc(accepted), missing)
            _require(checks == doc.get('input_coverage'), 'INPUT_COVERAGE_BINDING_MISMATCH')
            _require_verified_inputs(doc)
        return history, (scores, doc['bindings'], doc['coverage'], receipts[INITIAL_API], receipts[INITIAL_CSV],
                         completion, gap)

    def _read(self, fixture):
        inputs = self._read_inputs(fixture)
        return inputs[0] if inputs else None

    def selected_capture_records(self, fixture, snapshot):
        history, provenance = self._read_inputs(fixture)
        rebuilt = build_feature_snapshot(history.fixture, history.history, as_of_utc=snapshot.information_cutoff_utc)
        _require(content_sha256(snapshot) == content_sha256(rebuilt), 'AUTH_SNAPSHOT_BINDING_MISMATCH')
        return bound_inventory(fixture, snapshot, *provenance)
