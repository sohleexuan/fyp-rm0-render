"""Retain signed league acquisitions for explicit local administrator preparation."""
from contextlib import closing
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from uuid import uuid4

from .completed_score_archive import archived_cutoff_inventory, cutoff_query_scopes
from .source_archive import SourceArchiveError, _fixture_info, _require, _utc
from .transport_proof import canonical, load_proof, read_capture, verify_proof
from .upcoming import load_aliases, project


ROLES = ('season_fixtures', 'season_results_csv', 'historical_completions', 'coverage_gap')


def _read_cycle(cycle, verifier, at):
    records = {}
    for role in ROLES:
        capture, raw = read_capture(cycle, role)
        status, reason = verify_proof(capture, load_proof(cycle, role), verifier, at)
        _require(status == 'passed', reason)
        records[role] = capture
        if role == 'season_fixtures':
            payload = json.loads(raw)
    return records, payload


def _target(payload, fixture):
    rows, _ = project(payload, load_aliases())
    matches = [r for r in rows if r.provider_match_id == fixture.provider_match_id]
    _require(len(matches) == 1 and matches[0].status == fixture.status
             and _fixture_info(matches[0]) == _fixture_info(fixture), 'SOURCE_TARGET_FIXTURE_MISMATCH')


def _import_role(source, dest, role):
    """Preserve signed HTTP observations verbatim. Do not re-admit/sign at the new time."""
    capture, raw = read_capture(source, role)
    proof = load_proof(source, role)
    _require(proof is not None, 'SOURCE_CAPTURE_PROOF_MISSING')
    target = dest / 'captures' / role
    target.mkdir(parents=True)
    with closing(sqlite3.connect(dest / 'captures.sqlite')) as db, db:
        db.execute('''CREATE TABLE IF NOT EXISTS captures (id TEXT PRIMARY KEY, role TEXT UNIQUE NOT NULL,
                    raw BLOB NOT NULL,capture BLOB,acquisition BLOB NOT NULL,peer BLOB NOT NULL)''')
        db.execute('CREATE TABLE IF NOT EXISTS tls_evidence (id TEXT PRIMARY KEY, wire BLOB, admitted BLOB)')
        with closing(sqlite3.connect((source / 'captures.sqlite').resolve().as_uri() + '?mode=ro', uri=True)) as old:
            cols = {r[1] for r in old.execute('PRAGMA table_info(captures)')}
            _require({'peer', 'acquisition'} <= cols, 'COLLECTED_CAPTURE_MISMATCH')
            original = old.execute('SELECT acquisition,peer FROM captures WHERE id=?',
                                   (capture['capture_id'],)).fetchone()
        db.execute('INSERT INTO captures VALUES (?,?,?,?,?,?)',
                   (capture['capture_id'], role, raw, canonical(capture), *original))
        db.execute('INSERT INTO tls_evidence VALUES (?,NULL,?)', (capture['capture_id'], canonical(proof)))
    for name, data in (('capture.json', canonical(capture)), ('response.raw', raw), ('proof.json', canonical(proof))):
        (target / name).write_bytes(data)


def retain_cycle(source, directory):
    for role in ROLES:
        _import_role(source, directory, role)


def _pool_path(database):
    setting = os.environ.get('FYP_STRICT_COLLECTION_DIRECTORY')
    if setting:
        path = Path(setting)
        _require(path.is_absolute(), 'STRICT_COLLECTION_DIRECTORY_INVALID')
        return path
    if hasattr(database, 'data_directory'):
        return Path(database.data_directory).parent / 'strict-collections'
    return None


def _collector(base, fixture, credentials):
    # The HTTPS observation signing key must already be enrolled under the release's
    # pinned public key. No administrator action creates/replaces a trust anchor.
    from . import collect_authenticated_sources as collector
    _require(os.name == 'nt' and fixture.season_start_date.year == int(
        collector.QUERIES['season_fixtures'][2]['season']), 'STRICT_LOCAL_COLLECTOR_UNAVAILABLE')
    try:
        authority = collector.authority_dir()
        _require((authority / 'observer-private.dpapi').is_file() and (authority / 'observer-public.pem').is_file(),
                 'STRICT_LOCAL_COLLECTOR_UNAVAILABLE')
        key = collector.observer(authority)
        _require(key.public_key().public_bytes_raw() == base.verifier.key.public_bytes_raw(),
                 'STRICT_LOCAL_COLLECTOR_PIN_MISMATCH')
        for name in credentials:
            collector.secret(name)
    except (KeyError, FileNotFoundError, OSError, ValueError) as error:
        if isinstance(error, SourceArchiveError):
            raise
        raise SourceArchiveError('STRICT_LOCAL_COLLECTOR_UNAVAILABLE') from None
    return collector, authority


def _refresh(cycle, records, payload, fixture, base, pool, at, *, refresh_schedule, on_provider_request=None):
    _require(pool is not None, 'STRICT_LOCAL_COLLECTOR_UNAVAILABLE')
    # If an archived, previously scheduled fixture has now started, re-observe both
    # the season schedule and score/shot source before deciding which games are eligible.
    boundary = fixture.kickoff_at_utc.replace(hour=0, minute=0, second=0, microsecond=0)
    refresh_schedule = refresh_schedule or any(
        _utc(row['utcDate']) < boundary and _utc(row['utcDate']) <= at and row['status'] != 'FINISHED'
        for row in payload['matches'])
    # Local refresh signs with the Windows key. Recollect all roles if the previous cycle used Muse.
    archives = getattr(base, 'accepted_season_archives', None)
    if archives is not None and archives.cycle_verifier(cycle).key.public_bytes_raw() != base.verifier.key.public_bytes_raw():
        refresh_schedule = True
    credentials = ['ODDSPAPI_API_KEY']
    if refresh_schedule:
        credentials.append('FOOTBALL_DATA_API_KEY')
    collector, authority = _collector(base, fixture, credentials)
    pool.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.collect-', dir=pool) as tmp:
        staging = Path(tmp) / 'cycle'
        staging.mkdir()
        try:
            for role in ROLES[:2]:
                if refresh_schedule:
                    collector.collect(staging, role, authority, fixture_id=fixture.provider_match_id, as_of=at,
                                      on_provider_request=on_provider_request)
                else:
                    _import_role(cycle, staging, role)
            season, raw = read_capture(staging, 'season_fixtures')
            _require(verify_proof(season, load_proof(staging, 'season_fixtures'), base.verifier,
                                  datetime.now(timezone.utc))[0] == 'passed', 'SOURCE_CAPTURE_PROOF_UNTRUSTED')
            payload = json.loads(raw)
            _target(payload, fixture)
            scope = cutoff_query_scopes(payload, fixture.provider_match_id, at)
            for role, parameters in zip(ROLES[2:], scope):
                if records[role]['parameters'] == {k:str(v) for k,v in parameters.items()} and not refresh_schedule:
                    _import_role(cycle, staging, role)
                else:
                    collector.collect(staging, role, authority, fixture_id=fixture.provider_match_id, as_of=at,
                                      on_provider_request=on_provider_request)
        except SourceArchiveError:
            raise
        except Exception:
            # Provider messages may carry a request URL containing authentication data.
            raise SourceArchiveError('STRICT_SOURCE_ACQUISITION_UNAVAILABLE') from None
        finished = datetime.now(timezone.utc)
        packets, payload = _read_cycle(staging, base.verifier, finished)
        archived_cutoff_inventory(payload, fixture, finished, packets[ROLES[2]]['parameters'],
                                  packets[ROLES[3]]['parameters'])
        # Before publishing to the shared pool, join all received rows, scores, shots,
        # completion times and the empty interval with the release's verified mapping.
        from .collected_history import _accepted, _make_document
        release, _ = _accepted(base.history_directory)
        config, mapping = Path(tmp) / 'configuration.json', Path(tmp) / 'team-mapping.json'
        config.write_bytes(canonical(release['configuration']))
        mapping.write_bytes(canonical(release['team_mapping']))
        _make_document(staging, fixture, config, mapping, eligibility_as_of=finished)
        destination = pool / str(uuid4())
        staging.rename(destination)
    return destination, packets, payload


def _candidate(base, fixture, pool, at):
    cycles = [base.cycle]
    retained = None
    accepted_archives = getattr(base, 'accepted_season_archives', None)
    if accepted_archives is not None:
        retained = accepted_archives.current()
        if retained.status['source'] == 'postgres' and retained.cycle not in cycles:
            cycles.append(retained.cycle)
    if pool is not None and pool.is_dir():
        cycles.extend(path for path in pool.iterdir() if path.is_dir() and not path.name.startswith('.'))
    candidates = []
    for cycle in cycles:
        try:
            verifier = (accepted_archives.cycle_verifier(cycle)
                        if retained is not None and cycle == retained.cycle else base.verifier)
            records, payload = _read_cycle(cycle, verifier, at)
        except (OSError, ValueError, KeyError, sqlite3.Error):
            raise SourceArchiveError('SOURCE_CAPTURE_PROOF_UNTRUSTED') from None
        if not payload.get('matches') or payload['matches'][0]['season']['id'] != fixture.season_id:
            continue
        times = [_utc(records[role]['response_received_at_utc']) for role in ROLES]
        candidates.append((times, cycle, records, payload))
    _require(candidates, 'STRICT_SEASON_CAPTURE_UNAVAILABLE')
    candidates.sort(key=lambda x: x[0], reverse=True)
    _, cycle, records, payload = candidates[0]
    try:
        _target(payload, fixture)
    except SourceArchiveError as error:
        if error.code != 'SOURCE_TARGET_FIXTURE_MISMATCH':
            raise
        return (cycle, records, payload), 'schedule'
    for _, candidate, captures, season in candidates:
        # A different query may already have a longer nonempty or empty time window.
        # Reuse an alternative only when its selected upstream season/score/completion
        # bytes agree with the latest observations.
        if any(captures[role]['raw_sha256'] != records[role]['raw_sha256'] for role in ROLES[:3]):
            continue
        try:
            archived_cutoff_inventory(season, fixture, at, captures[ROLES[2]]['parameters'],
                                      captures[ROLES[3]]['parameters'])
        except SourceArchiveError as error:
            if error.code not in ('COVERAGE_GAP_DOES_NOT_REACH_CUTOFF', 'COVERAGE_RESULT_SET_MISMATCH'):
                raise
            continue
        if retained is not None and candidate == retained.cycle:
            logging.getLogger('uvicorn.error').info(
                'EPL input selection match=%s archive=%s source=%s completed=%s accepted_at=%s',
                fixture.provider_match_id, retained.status['archive_sha256'], retained.status['source'],
                retained.status['completed_matches'], retained.status['accepted_at_utc'])
        return (candidate, captures, season), None
    return (cycle, records, payload), 'coverage'


def select_cycle(base, fixture, database, at, *, on_provider_request=None):
    """Only an explicit Prepare can acquire data, serialized across selections in the season."""
    pool = _pool_path(database)
    evidence, refresh = _candidate(base, fixture, pool, at)
    if refresh is None:
        return evidence
    if pool is None:
        code = ('STRICT_SIGNED_SCHEDULE_UPDATE_REQUIRED' if refresh == 'schedule'
                else 'STRICT_SIGNED_TIME_COVERAGE_UPDATE_REQUIRED')
        raise SourceArchiveError(code)
    with database.connect() as db:
        acquired, = db.execute('SELECT pg_try_advisory_xact_lock(hashtext(%s))',
                               ('fyp_strict_collection:' + str(fixture.season_id),)).fetchone()
        _require(acquired, 'STRICT_SEASON_COLLECTION_BUSY')
        evidence, refresh = _candidate(base, fixture, pool, datetime.now(timezone.utc))
        if refresh is None:
            return evidence
        return _refresh(*evidence, fixture, base, pool, datetime.now(timezone.utc),
                        refresh_schedule=refresh == 'schedule', on_provider_request=on_provider_request)
