"""Publish verified per-fixture receipts outside the release and its working cache."""
from dataclasses import replace
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Lock

from .development_preview import fixture_revision
from .prepared_fixture_db import restore_preparation, save_preparation
from .source_archive import SourceArchiveError


class PreparedFixtureStore:
    def __init__(self, directory, release_digest, source, database, *, postgres=False, archive_service=None):
        self.directory = Path(directory)
        self.release_digest = release_digest
        self.source = source
        self.database = database
        self.postgres = postgres
        self.archive_service = archive_service
        self._provider_requests = 0
        self._count_lock = Lock()

    def _count_provider_request(self):
        with self._count_lock:
            self._provider_requests += 1

    @property
    def provider_requests(self):
        with self._count_lock:
            return self._provider_requests

    def _identity(self, fixture):
        identity = dict(bundle_sha256=self.release_digest, match_id=fixture.provider_match_id,
                        fixture_revision=fixture_revision(fixture))
        if self.postgres:
            identity['archive_sha256'] = (self.archive_service.status()['archive_sha256']
                                          if self.archive_service is not None else self.release_digest)
        return identity

    def _directory(self, fixture, identity=None):
        identity = identity or self._identity(fixture)
        root = self.directory / 'pg' if self.postgres else self.directory
        revision = self.release_digest[:16] + '-' + identity['fixture_revision'][:16]
        if self.postgres:
            revision += '-' + identity['archive_sha256'][:16]
        return root / str(fixture.provider_match_id) / revision

    def read(self, fixture, *, identity=None):
        from .fixture_archive_preparation import restore_archive_fixture
        identity = identity or self._identity(fixture)
        directory = self._directory(fixture, identity)
        if self.postgres and not restore_preparation(self.database, identity, directory):
            return None
        if not directory.exists():
            return None
        receipt = json.loads((directory / 'approval.json').read_bytes())
        snapshot_digest = receipt['feature_snapshot_sha256']
        if (receipt['identity'] != identity or not isinstance(snapshot_digest, str)
                or re.fullmatch('[a-f0-9]{64}', snapshot_digest) is None):
            raise ValueError('STRICT_PREPARATION_RECEIPT_MISMATCH')
        selected = restore_archive_fixture(self.source, fixture, directory / 'inputs')
        if selected.cutoff_utc.isoformat() != receipt['information_cutoff_utc']:
            raise ValueError('STRICT_PREPARATION_RECEIPT_MISMATCH')
        return replace(selected, expected_snapshot_sha256=snapshot_digest)

    def prepare(self, fixture, validate):
        from .fixture_archive_preparation import prepare_archive_fixture
        with self.database.connect() as db:
            # One administrator can collect inputs for a match at a time, including
            # requests served by different workers sharing this release.
            locked, = db.execute('SELECT pg_try_advisory_xact_lock(hashtext(%s))',
                                 (f'fyp_strict_preparation:{fixture.provider_match_id}',)).fetchone()
            if not locked:
                raise SourceArchiveError('STRICT_PREPARATION_BUSY')
            identity = self._identity(fixture)
            retained = self.read(fixture, identity=identity)
            if retained is not None:
                return validate(retained)
            if self.postgres and db.execute(
                    "SELECT to_regclass('fr3_preview.strict_prepared_fixtures')").fetchone()[0] is None:
                raise SourceArchiveError('STRICT_PREPARATION_SCHEMA_REQUIRED')
            destination = self._directory(fixture, identity)
            destination.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=destination.parent, prefix='build-') as temp:
                staging = Path(temp) / 'receipt'
                staging.mkdir()
                selected = prepare_archive_fixture(self.source, fixture, staging / 'inputs',
                    database=self.database, on_provider_request=self._count_provider_request)
                result = validate(selected)
                if result.status != 'passed':
                    return result
                snapshot = result.strict_snapshot
                receipt = dict(identity=identity, information_cutoff_utc=selected.cutoff_utc.isoformat(),
                               feature_snapshot_sha256=snapshot.feature_snapshot_sha256,
                               history_match_count=snapshot.history_match_count,
                               checked_at_utc=result.checked_at_utc.isoformat())
                (staging / 'approval.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
                if self.postgres:
                    if self.archive_service is not None:
                        db.execute('SELECT pg_advisory_xact_lock_shared(hashtext(%s))',
                                   ('fyp_strict_collection:' + str(fixture.season_id),))
                        if self._identity(fixture) != identity:
                            raise SourceArchiveError('STRICT_SEASON_ARCHIVE_CHANGED')
                    save_preparation(db, receipt['identity'], staging)
                    return result
                try:
                    staging.rename(destination)
                except OSError:
                    # Another process may have published a complete directory first.
                    if not destination.is_dir():
                        raise
                    return validate(self.read(fixture))
                return result
