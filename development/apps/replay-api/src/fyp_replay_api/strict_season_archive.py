"""Import authenticated provider captures, keep their bytes in Postgres and restore without HTTP."""
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
from io import BytesIO
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Lock
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED, ZIP_STORED

from .collected_history import _ArchivedSeasonListing, _accepted, _make_document
from .development_history_db import HistoryError
from .saved_shap_binding import strict_json
from .season_collection_pool import ROLES, _read_cycle
from .source_archive import SourceArchiveError, _canonical, _digest, _require, _utc
from .transport_proof import load_proof
from .upcoming import load_aliases, project
from cryptography.exceptions import InvalidSignature


LIMIT = 8 * 1024 * 1024
FILES = tuple(f'captures/{role}/{name}' for role in ROLES for name in ('capture.json','proof.json','response.raw'))
COVERAGE_FILE = 'results-coverage.json'
DIRECTORIES = {'captures/'} | {f'captures/{role}/' for role in ROLES}
TABLE = 'fr3_preview.strict_season_archives'


def _hash(raw):
    return hashlib.sha256(raw).hexdigest()


def _file_hash(directory):
    files = (*FILES, COVERAGE_FILE) if (directory/COVERAGE_FILE).is_file() else FILES
    return _digest({name: _hash((directory / name).read_bytes()) for name in files})


def _unpack(raw, directory):
    _require(0 < len(raw) <= LIMIT, 'STRICT_ARCHIVE_SIZE_INVALID')
    with ZipFile(BytesIO(raw)) as archive:
        entries = archive.infolist()
        _require(len(entries) <= len(FILES) + len(DIRECTORIES) + 1, 'STRICT_ARCHIVE_LAYOUT_INVALID')
        names = [i.orig_filename for i in entries]
        _require(len(set(names)) == len(names) and set(FILES) <= set(names) <= set(FILES) | DIRECTORIES | {COVERAGE_FILE},
                 'STRICT_ARCHIVE_LAYOUT_INVALID')
        _require(sum(i.file_size for i in entries) <= LIMIT, 'STRICT_ARCHIVE_SIZE_INVALID')
        for item in entries:
            _require(item.compress_type in (ZIP_DEFLATED, ZIP_STORED) and not item.flag_bits & 1,
                     'STRICT_ARCHIVE_LAYOUT_INVALID')
            if item.is_dir():
                _require(item.file_size == 0, 'STRICT_ARCHIVE_LAYOUT_INVALID')
                continue
            path = directory / item.filename
            path.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(item) as stream:
                body = stream.read(min(item.file_size + 1, LIMIT + 1))
            _require(len(body) == item.file_size, 'STRICT_ARCHIVE_SIZE_INVALID')
            path.write_bytes(body)
    # Build our own simple tables; no database schema or SQL from the uploader is executed.
    with closing(sqlite3.connect(directory / 'captures.sqlite')) as db, db:
        db.execute('''CREATE TABLE captures(id TEXT PRIMARY KEY,role TEXT UNIQUE NOT NULL,raw BLOB NOT NULL,
                       capture BLOB NOT NULL,acquisition BLOB NOT NULL,peer BLOB NOT NULL)''')
        for role in ROLES:
            folder = directory/'captures'/role
            capture = strict_json((folder/'capture.json').read_bytes())
            proof = strict_json((folder/'proof.json').read_bytes())
            observation = proof['observation']['payload']
            peer = {key: observation[key] for key in ('peer_hostname','sni','tls_protocol','peer_chain_der_b64')}
            acquisition = {key: value for key, value in capture.items() if key != 'ingested_at_utc'}
            db.execute('INSERT INTO captures VALUES (?,?,?,?,?,?)',
                       (capture['capture_id'],role,(folder/'response.raw').read_bytes(),_canonical(capture),
                        _canonical(acquisition),_canonical(peer)))


@dataclass
class Inventory:
    cycle: Path
    packets: dict
    payload: dict
    status: dict
    completed: frozenset

    def season_capture(self):
        return self.payload, _utc(self.status['observed_at_utc'])

    def succeeds(self, previous):
        """A collection advances only when all four authenticated sources move forward together."""
        if not previous.completed <= self.completed:
            return False
        def finished_identities(inventory):
            return {(row['id'], row['season']['id'], row['homeTeam']['id'], row['awayTeam']['id'])
                    for row in inventory.payload['matches'] if row['id'] in inventory.completed}
        if not finished_identities(previous) <= finished_identities(self):
            return False
        return (any(previous.packets[role] != self.packets[role] for role in ROLES)
                and all(previous.packets[role] == self.packets[role]
                        or _utc(previous.packets[role]['response_received_at_utc']) <
                        _utc(self.packets[role]['response_received_at_utc']) for role in ROLES))


class StrictSeasonArchives:
    def __init__(self, strict, database, cache, *, additional_public_key=None, muse_capture_public_key=None):
        self.database = database
        self.cache = Path(cache)
        self.lock = Lock()
        self.cached = None
        sources = {s.source.cycle: s.source for s in strict.selections.values()}
        self.base = max(sources.values(), key=lambda source: source.season_capture()[1])
        self.upload_verifiers = ((self.base.verifier, self.base.verifier),)
        self.verifiers = (self.base.verifier,)
        if muse_capture_public_key is not None and additional_public_key is None:
            raise ValueError('MUSE_UPLOAD_KEY_REQUIRED')
        if additional_public_key is not None:
            muse = self.base.verifier.with_public_key(additional_public_key)
            capture = muse
            self.verifiers += (muse,)
            if muse_capture_public_key is not None:
                capture = self.base.verifier.with_public_key(muse_capture_public_key)
                keys = {key.key.public_bytes_raw() for key in (self.base.verifier, muse, capture)}
                if len(keys) != 3:
                    raise ValueError('MUSE_CAPTURE_KEY_MUST_BE_DISTINCT')
                self.verifiers += (capture,)
            self.upload_verifiers += ((muse, capture),)
        self.original, _ = _accepted(self.base.history_directory)
        self.season_id = self.original['fixture']['season_id']
        self.release = None

    def _inventory(self, cycle, packets, payload, completed):
        status = dict(season_id=self.season_id, completed_matches=len(completed),
                      archive_sha256=_file_hash(cycle), source='release',
                      observed_at_utc=packets['season_fixtures']['response_received_at_utc'], accepted_at_utc=None)
        return Inventory(cycle, packets, payload, status, frozenset(completed))

    def _baseline(self):
        if self.release is None:
            packets, payload = _read_cycle(self.base.cycle, self.base.verifier, datetime.now(timezone.utc))
            completed = {r['provider_match_id'] for r in self.original['bindings']['matches']}
            self.release = self._inventory(self.base.cycle, packets, payload, completed)
        return self.release

    def cycle_verifier(self, directory):
        # Pick one server-enrolled signer for the entire cycle, including after a cold restore.
        proof = load_proof(directory, 'season_fixtures')
        _require(proof is not None, 'SOURCE_CAPTURE_PROOF_MISSING')
        for verifier in self.verifiers:
            try:
                verifier.verify_signature(proof['observation'], 'https-observation-v1')
                return verifier
            except InvalidSignature:
                continue
        raise SourceArchiveError('SOURCE_CAPTURE_PROOF_UNTRUSTED')

    def _verify(self, raw, directory, verifier=None):
        try:
            _unpack(raw, directory)
            now = datetime.now(timezone.utc)
            packets, payload = _read_cycle(directory, verifier or self.cycle_verifier(directory), now)
            rows = payload['matches']
            _require(rows and all(r['season']['id'] == self.season_id for r in rows), 'STRICT_ARCHIVE_SEASON_MISMATCH')
            fixtures, _ = project(payload, load_aliases())
            at = max(_utc(p['ingested_at_utc']) for p in packets.values())
            eligible = [f for f in fixtures if f.status == 'TIMED' and f.kickoff_at_utc > at]
            _require(eligible, 'STRICT_ARCHIVE_NO_PREMATCH_FIXTURE')
            fixture = min(eligible, key=lambda f: f.kickoff_at_utc)
            config, mapping = directory/'configuration.json', directory/'team-mapping.json'
            config.write_bytes(_canonical(self.original['configuration']))
            mapping.write_bytes(_canonical(self.original['team_mapping']))
            doc = _make_document(directory, fixture, config, mapping, eligibility_as_of=at)
            completed = {r['provider_match_id'] for r in doc['bindings']['matches']}
            _require(completed == {r['id'] for r in rows if r['status'] == 'FINISHED'}, 'STRICT_ARCHIVE_ROSTER_MISMATCH')
            inventory = self._inventory(directory, packets, payload, completed)
            missing = sorted(r['provider_match_id'] for r in doc['selected_versions'] if r['csv_position'] is None)
            if missing or (directory/COVERAGE_FILE).exists():
                coverage = dict(completed_matches=len(completed), matched_matches=len(completed)-len(missing),
                                missing_csv_match_ids=missing)
                _require((directory/COVERAGE_FILE).is_file()
                         and _canonical(strict_json((directory/COVERAGE_FILE).read_bytes())) == _canonical(coverage),
                         'STRICT_ARCHIVE_CSV_COVERAGE_MISMATCH')
                inventory.status.update(coverage)
            return inventory
        except SourceArchiveError:
            raise
        except (BadZipFile, OSError, KeyError, TypeError, ValueError, IndexError, sqlite3.Error,
                RuntimeError, EOFError, RecursionError, OverflowError):
            raise SourceArchiveError('STRICT_ARCHIVE_INVALID') from None

    def _latest(self, db):
        exists, = db.execute('SELECT to_regclass(%s)', (TABLE,)).fetchone()
        if exists is None:
            return None
        return db.execute('SELECT archive_sha256, package_sha256, observed_at, completed_matches, accepted_at '
                          'FROM fr3_preview.strict_season_archives WHERE season_id=%s '
                          'ORDER BY acceptance_order DESC LIMIT 1', (self.season_id,)).fetchone()

    def _restore(self, db, row):
        baseline = self._baseline()
        if row is None:
            return baseline
        identity, package_sha, observed, count, accepted = row
        with self.lock:
            if self.cached is not None and self.cached[0] == identity:
                return self.cached[1]
            raw, = db.execute('SELECT package FROM fr3_preview.strict_season_archives '
                              'WHERE season_id=%s AND archive_sha256=%s', (self.season_id, identity)).fetchone()
            _require(_hash(raw) == package_sha, 'STRICT_ARCHIVE_RESTORE_INVALID')
            self.cache.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=self.cache) as tmp:
                staging = Path(tmp)/'cycle'
                staging.mkdir()
                inventory = self._verify(raw, staging)
                _require(inventory.status['archive_sha256'] == identity and len(inventory.completed) == count
                         and _utc(inventory.status['observed_at_utc']) == observed <= accepted,
                         'STRICT_ARCHIVE_RESTORE_INVALID')
                target = self.cache / identity
                try:
                    staging.rename(target)
                except OSError:
                    if not target.is_dir() or _file_hash(target) != identity:
                        raise
                inventory.cycle = target
                inventory.status.update(source='postgres', accepted_at_utc=accepted.isoformat())
            if inventory.status['archive_sha256'] != baseline.status['archive_sha256']:
                if baseline.succeeds(inventory):
                    inventory = baseline
                else:
                    _require(inventory.succeeds(baseline), 'STRICT_ARCHIVE_REVISION_CONFLICT')
            self.cached = (identity, inventory)
            return inventory

    def current(self):
        with self.database.connect() as db:
            return self._restore(db, self._latest(db))

    def status(self):
        return self.current().status.copy()

    def import_archive(self, raw, *, verifier=None):
        with TemporaryDirectory() as tmp:
            incoming = self._verify(raw, Path(tmp), verifier)
            with self.database.connect() as db:
                db.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', ('fyp_strict_collection:'+str(self.season_id),))
                exists, = db.execute('SELECT to_regclass(%s)', (TABLE,)).fetchone()
                _require(exists is not None, 'STRICT_ARCHIVE_MIGRATION_REQUIRED')
                old = self._restore(db, self._latest(db))
                status = incoming.status
                if status['archive_sha256'] == old.status['archive_sha256']:
                    return dict(old.status, already_accepted=True)
                _require(incoming.succeeds(old), 'STRICT_ARCHIVE_STALE')
                accepted, = db.execute('''INSERT INTO fr3_preview.strict_season_archives
                    (season_id,archive_sha256,package_sha256,package,observed_at,completed_matches)
                    VALUES (%s,%s,%s,%s,%s,%s) RETURNING accepted_at''',
                    (self.season_id,status['archive_sha256'],_hash(raw),raw,_utc(status['observed_at_utc']),
                     status['completed_matches'])).fetchone()
        return dict(status, source='postgres', accepted_at_utc=accepted.isoformat(), already_accepted=False)


class SeasonArchiveSchedule:
    """Show the latest accepted schedule on the ordinary fixture page, including after a cold start."""
    def __init__(self, service, fallback):
        self.service, self.fallback, self.clock = service, fallback, fallback.clock
        self._listing = None

    def __getattr__(self, name):
        return getattr(self.fallback, name)

    def fixtures(self, query=''):
        view = self.fallback.cached_fixtures(query)
        try:
            current = self.service.current()
        except HistoryError as error:
            if error.code != 'HISTORY_DATABASE_UNAVAILABLE':
                raise
            return view.model_copy(update={
                'state': 'stale' if view.items else 'unavailable',
                'issue': 'SCHEDULE_SNAPSHOT_READ_FAILED',
            })
        observed = _utc(current.status['observed_at_utc'])
        if view.state != 'unavailable' and view.retrieved_at_utc and view.retrieved_at_utc >= observed:
            return view
        if self._listing is None or self._listing[0] != current.status['archive_sha256']:
            self._listing = (current.status['archive_sha256'], _ArchivedSeasonListing(current, self.clock))
        return self._listing[1].fixtures(query)

    cached_fixtures = fixtures
