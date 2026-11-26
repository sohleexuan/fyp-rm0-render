"""Retain approved fixture inputs in PostgreSQL and materialize verified read caches."""
import hashlib
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from psycopg.errors import UndefinedTable
from psycopg.types.json import Jsonb

from .source_archive import _require


def _key(identity):
    return identity['bundle_sha256'], identity['match_id'], identity['fixture_revision'], identity['archive_sha256']


def _files(directory):
    for path in sorted(directory.rglob('*')):
        _require(not path.is_symlink(), 'STRICT_PREPARATION_RECEIPT_MISMATCH')
        if path.is_file():
            name = path.relative_to(directory).as_posix()
            yield name, path


def save_preparation(db, identity, directory):
    """Store the exact verified bytes and their manifest in the caller's transaction."""
    files = {}
    for name, path in _files(directory):
        data = path.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        files[name] = sha
        db.execute('''INSERT INTO fr3_preview.strict_preparation_files (sha256, body)
                      VALUES (%s,%s) ON CONFLICT (sha256) DO NOTHING''', (sha, data))
    db.execute('''INSERT INTO fr3_preview.strict_prepared_fixtures
                  (bundle_sha256,provider_match_id,fixture_revision,archive_sha256,files)
                  VALUES (%s,%s,%s,%s,%s)''', (*_key(identity), Jsonb(files)))


def _verify_files(directory, files):
    actual = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in _files(directory)}
    _require(actual == files, 'STRICT_PREPARATION_RECEIPT_MISMATCH')


def restore_preparation(database, identity, destination):
    with database.connect() as db:
        try:
            row = db.execute('''SELECT files FROM fr3_preview.strict_prepared_fixtures
                                WHERE bundle_sha256=%s AND provider_match_id=%s
                                  AND fixture_revision=%s AND archive_sha256=%s''',
                             _key(identity)).fetchone()
        except UndefinedTable:
            # Existing saved predictions remain readable while an owner installs the migration.
            return False
        if row is None:
            return False
        files, = row
        _require(isinstance(files, dict) and 'approval.json' in files and
                 all(re.fullmatch(r'(?:[a-z0-9_-]+/)*[a-z0-9_-]+\.[a-z0-9]+', name)
                     and isinstance(sha, str) and re.fullmatch(r'[a-f0-9]{64}', sha)
                     for name, sha in files.items()), 'STRICT_PREPARATION_RECEIPT_MISMATCH')
        if destination.is_dir():
            _verify_files(destination, files)
            return True
        rows = db.execute('''SELECT sha256,body FROM fr3_preview.strict_preparation_files
                             WHERE sha256 = ANY(%s)''', (list(set(files.values())),)).fetchall()
    bodies = dict(rows)
    _require(bodies.keys() == set(files.values()) and
             all(hashlib.sha256(body).hexdigest() == sha for sha, body in bodies.items()),
             'STRICT_PREPARATION_RECEIPT_MISMATCH')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent, prefix='restore-') as temp:
        staging = Path(temp) / 'receipt'
        for name, sha in files.items():
            path = staging / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(bodies[sha])
        try:
            staging.rename(destination)
        except OSError:
            if not destination.is_dir():
                raise
            _verify_files(destination, files)
    return True
