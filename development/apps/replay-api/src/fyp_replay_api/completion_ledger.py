"""Offline replay of accepted OddsPapi end-time revisions for a bound fixture roster."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3

from .completed_score_archive import COMPLETION_FILTERS, read_committed_artifact, read_odds_capture
from .source_archive import _canonical, _digest, _require, _utc, utc_now


BULK = 'https://api.oddspapi.io/v4/fixtures'
DETAIL = 'https://api.oddspapi.io/v4/fixture'
SCOPE = {key: value for key, value in COMPLETION_FILTERS.items() if key != 'statusId'}
MISSING = 'NO_ACCEPTED_COMPLETION_BATCH_BY_CUTOFF'


def bound_roster(binding_directory, completion_directory):
    binding, acceptance = read_committed_artifact(Path(binding_directory).resolve(), 'bindings')
    receipt, original = read_odds_capture(Path(completion_directory).resolve(), COMPLETION_FILTERS)
    links = {link['completion_fixture_id']: link for link in binding['matches']}
    rows = {row['fixtureId']: row for row in original}
    _require(binding['schema_version'] == 'completed-score-bindings-v1'
             and binding['completion_capture_id'] == receipt['capture_id']
             and binding['completion_raw_sha256'] == receipt['raw_sha256']
             and len(links) == len(binding['matches']) and rows.keys() == links.keys() and links
             and len({link['match_id'] for link in links.values()}) == len(links)
             and len({link['provider_match_id'] for link in links.values()}) == len(links),
             'COMPLETION_LEDGER_ROSTER_MISMATCH')
    for fixture_id, row in rows.items():
        link = links[fixture_id]
        _require(link['completion_version_sha256'] == _digest(row)
                 and link['completed_at_utc'] == row['trueEndTime'] and row['statusId'] == 2,
                 'COMPLETION_LEDGER_BASELINE_MISMATCH')
    return binding['content_sha256'], links, rows, max(_utc(acceptance['ingested_at_utc']),
                                                        _utc(receipt['ingested_at_utc']))


def capture_rows(receipt, raw, *, scope=None):
    scope = SCOPE if scope is None else scope
    _require(receipt['raw_sha256'] == hashlib.sha256(raw).hexdigest()
             and _utc(receipt['request_started_at_utc']) <= _utc(receipt['received_at_utc']),
             'COMPLETION_LEDGER_HTTP_RECEIPT_INVALID')
    body = json.loads(raw)
    detail = receipt['endpoint'] == DETAIL
    _require((detail and set(receipt['parameters']) == {'fixtureId'})
             or (receipt['endpoint'] == BULK and receipt['parameters'] == scope),
             'COMPLETION_LEDGER_REQUEST_INVALID')
    if receipt['http_status'] == 404:
        _require(body['error']['code'] == 'FIXTURE_NOT_FOUND', 'COMPLETION_LEDGER_HTTP_ERROR')
        return {}
    _require(receipt['http_status'] == 200, 'COMPLETION_LEDGER_HTTP_ERROR')
    rows = [body] if detail else body
    _require(isinstance(rows, list), 'COMPLETION_LEDGER_RESPONSE_INVALID')
    indexed = {row['fixtureId']: row for row in rows}
    _require(len(rows) == len(indexed)
             and (not detail or set(indexed) == {receipt['parameters']['fixtureId']}),
             'COMPLETION_LEDGER_RESPONSE_INVALID')
    return indexed


def materialize(captures, links, original, *, scope=None):
    """A missing list member requires a direct ID receipt, independent of date and status."""
    bulk_receipt, bulk_raw = captures[0]
    _require(bulk_receipt['endpoint'] == BULK, 'COMPLETION_LEDGER_BULK_REQUIRED')
    indexed = capture_rows(bulk_receipt, bulk_raw, scope=scope)
    found = {fid: (bulk_receipt, indexed[fid]) for fid in links if fid in indexed}
    needed = links.keys() - found.keys()
    attempted = set()
    for receipt, raw in captures[1:]:
        fid = receipt['parameters']['fixtureId']
        _require(receipt['endpoint'] == DETAIL and fid in needed and fid not in attempted,
                 'COMPLETION_LEDGER_ID_LOOKUP_INVALID')
        attempted.add(fid)
        row = capture_rows(receipt, raw, scope=scope).get(fid)
        if row is not None:
            found[fid] = receipt, row
    _require(attempted == needed, 'COMPLETION_LEDGER_ID_LOOKUP_REQUIRED')
    versions = {}
    for fid, (receipt, row) in found.items():
        link = links[fid]
        _require(all(row[k] == original[fid][k] for k in ('participant1Id', 'participant2Id', 'sportId',
                                                           'seasonId', 'tournamentId'))
                 and type(row['statusId']) is int and row['statusId'] in {0, 1, 2, 3}
                 and 'trueEndTime' in row, 'COMPLETION_LEDGER_FIXTURE_INVALID')
        # ID lookups also carry the English status label. Prefer an explicit final status
        # there so numeric conventions from the list endpoint cannot turn a final into a withdrawal.
        final = row['statusId'] == 2
        if receipt['endpoint'] == DETAIL and row.get('statusName'):
            label = row['statusName'].strip().casefold()
            _require(label in {'finished', 'ended', 'cancelled', 'canceled', 'live', 'in-play',
                               'scheduled', 'not started', 'not yet started', 'pre-game'},
                     'COMPLETION_LEDGER_FIXTURE_STATUS_UNKNOWN')
            final = label in {'finished', 'ended'}
        end = row['trueEndTime'] if final else None
        if end is not None:
            start = row.get('trueStartTime') or row['startTime']
            _require(_utc(start) < _utc(end) <= _utc(receipt['received_at_utc']),
                     'COMPLETION_LEDGER_END_TIME_INVALID')
        versions[link['match_id']] = dict(
            football_data_match_id=link['provider_match_id'], score_version_sha256=link['score_version_sha256'],
            oddspapi_fixture_id=fid, trueEndTime=end, version_sha256=_digest(row),
            received_at_utc=receipt['received_at_utc'], capture_id=receipt['capture_id'],
            raw_sha256=receipt['raw_sha256'],
        )
    return versions


def read_batch(db, batch_id, digest, links, original, earliest):
    stored = db.execute('SELECT document,sha256 FROM batches WHERE id=?', (batch_id,)).fetchone()
    document = json.loads(stored[0])
    _require(stored[1] == _digest(document) and document['batch_id'] == batch_id
             and document['binding_sha256'] == digest, 'COMPLETION_LEDGER_BATCH_MISMATCH')
    captures = []
    for receipt in document['captures']:
        raw = db.execute('SELECT raw FROM responses WHERE batch_id=? AND capture_id=?',
                         (batch_id, receipt['capture_id'])).fetchone()
        _require(raw is not None and _utc(receipt['request_started_at_utc']) >= earliest
                 and _utc(receipt['received_at_utc']) <= _utc(document['ingestion_started_at_utc']),
                 'COMPLETION_LEDGER_CAPTURE_MISMATCH')
        captures.append((receipt, raw[0]))
    versions = materialize(captures, links, original)
    _require(document['versions'] == versions, 'COMPLETION_LEDGER_VERSION_LINK_INVALID')
    return document, versions


def revision_change(old, new):
    if old is None:
        return 'unchanged' if new is None else 'restored'
    if new is None:
        return 'withdrawn'
    return 'unchanged' if _utc(old) == _utc(new) else 'corrected'


def append_batch(path, binding_directory, completion_directory, captures):
    """Offline ingestion. Commit the exact bytes first, then seal acceptance under the writer lock."""
    digest, links, original, earliest = bound_roster(binding_directory, completion_directory)
    captures = tuple(captures)
    _require(captures and len({r['capture_id'] for r, _ in captures}) == len(captures),
             'COMPLETION_LEDGER_CAPTURE_SET_INVALID')
    versions = materialize(captures, links, original)
    batch_id = captures[0][0]['capture_id']
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db:
        _require(db.execute('PRAGMA journal_mode').fetchone()[0] == 'delete',
                 'COMPLETION_LEDGER_JOURNAL_MODE_INVALID')
        db.execute('PRAGMA synchronous=FULL')
        with db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE IF NOT EXISTS batches (id TEXT PRIMARY KEY, document BLOB NOT NULL, sha256 TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS responses (batch_id TEXT NOT NULL, capture_id TEXT PRIMARY KEY, raw BLOB NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS acceptances (batch_id TEXT PRIMARY KEY, accepted TEXT UNIQUE NOT NULL, proof TEXT NOT NULL)')
            row = db.execute('SELECT document FROM batches WHERE id=?', (batch_id,)).fetchone()
            if row is None:
                document = dict(batch_id=batch_id, binding_sha256=digest, versions=versions,
                                captures=[r for r, _ in captures], ingestion_started_at_utc=utc_now().isoformat())
                db.execute('INSERT INTO batches VALUES (?,?,?)', (batch_id, _canonical(document), _digest(document)))
                db.executemany('INSERT INTO responses VALUES (?,?,?)',
                               ((batch_id, r['capture_id'], raw) for r, raw in captures))
            document, saved = read_batch(db, batch_id, digest, links, original, earliest)
            _require(document['captures'] == [r for r, _ in captures] and saved == versions,
                     'COMPLETION_LEDGER_ALREADY_BOUND')
        with db:
            # Hold off concurrent as-of reads between assigning the acceptance time and commit.
            db.execute('BEGIN EXCLUSIVE')
            row = db.execute('SELECT accepted,proof FROM acceptances WHERE batch_id=?', (batch_id,)).fetchone()
            if row is None:
                # A delayed retry of an older collection cannot supersede a newer acquisition.
                latest = db.execute('SELECT accepted, document FROM acceptances JOIN batches '
                                    'ON batches.id=batch_id ORDER BY accepted DESC LIMIT 1').fetchone()
                accepted = utc_now().isoformat(timespec='microseconds')
                if latest is not None:
                    last_received = max(_utc(r['received_at_utc']) for r in json.loads(latest[1])['captures'])
                    _require(_utc(accepted) > _utc(latest[0]) and
                             min(_utc(r['received_at_utc']) for r, _ in captures) >= last_received,
                             'COMPLETION_LEDGER_OUT_OF_ORDER_BATCH')
                _require(_utc(accepted) >= _utc(document['ingestion_started_at_utc']),
                         'COMPLETION_LEDGER_ACCEPTANCE_INVALID')
                proof = _digest([_digest(document), accepted])
                db.execute('INSERT INTO acceptances VALUES (?,?,?)', (batch_id, accepted, proof))
            else:
                accepted, proof = row
                _require(proof == _digest([_digest(document), accepted]), 'COMPLETION_LEDGER_ACCEPTANCE_INVALID')
    return dict(batch_id=batch_id, accepted_at_utc=accepted, receipt_sha256=proof,
                roster_count=len(links), coverage_count=len(versions))


def read_completion_ledger(path, binding_directory, completion_directory, cutoff):
    """Read only: after a cutoff has elapsed the DB snapshot includes every earlier acceptance."""
    cutoff = _utc(cutoff)
    empty = dict(complete=False, reason=MISSING, batches=[], versions={})
    if path is None or not Path(path).is_file():
        return empty
    if cutoff > utc_now():
        return dict(empty, reason='COMPLETION_LEDGER_CUTOFF_IN_FUTURE')
    digest, links, originals, earliest = bound_roster(binding_directory, completion_directory)
    previous = {link['match_id']: link['completed_at_utc'] for link in links.values()}
    batches = []
    versions = {}
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('BEGIN')
        for batch_id, accepted, proof in db.execute(
                'SELECT batch_id,accepted,proof FROM acceptances WHERE accepted<=? ORDER BY accepted',
                (cutoff.isoformat(timespec='microseconds'),)):
            document, current = read_batch(db, batch_id, digest, links, originals, earliest)
            _require(proof == _digest([_digest(document), accepted])
                     and _utc(document['ingestion_started_at_utc']) <= _utc(accepted) <= cutoff,
                     'COMPLETION_LEDGER_ACCEPTANCE_INVALID')
            for match_id, version in current.items():
                end = version['trueEndTime']
                version.update(change=revision_change(previous[match_id], end),
                               batch_id=batch_id, accepted_at_utc=accepted)
                previous[match_id] = end
            versions.update(current)
            first = document['captures'][0]
            batches.append(dict(capture_id=batch_id, accepted_at_utc=accepted,
                                received_at_utc=max(c['received_at_utc'] for c in document['captures']),
                                coverage_count=len(current), roster_count=len(links),
                                missing_fixture_ids=sorted(links.keys() - {v['oddspapi_fixture_id'] for v in current.values()}),
                                raw_sha256=first['raw_sha256'], receipt_sha256=proof))
    if not batches:
        return empty
    complete = not batches[-1]['missing_fixture_ids']
    return dict(complete=complete, reason=None if complete else 'COMPLETION_BATCH_FIXTURE_UNRESOLVED',
                batches=batches, versions=versions)
