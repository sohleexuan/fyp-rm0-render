"""Durable, accepted season inventories; raw response archives are not caches."""
from copy import deepcopy
import hashlib
import json
from uuid import uuid4

from fyp_replay_api.current_season import canonical, validate_cache_entry
from fyp_replay_api.source_archive import (
    API_SOURCE, CSV_SOURCE, PostgresSourceArchive, SourceArchiveError,
    utc_now, validate_capture,
)
from fyp_replay_api.upcoming import ProviderFailure, identifier, timestamp


class ScheduleSnapshotError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _require(condition):
    if not condition:
        raise ScheduleSnapshotError('SCHEDULE_SNAPSHOT_INVALID')


def _digest(entry):
    return hashlib.sha256(canonical(entry)).hexdigest()


def _instant(value):
    result = timestamp(value)
    _require(result is not None)
    return result


class PostgresScheduleSnapshots:
    """Append only after the caller accepts a complete, validated acquisition.

    The original entry remains unchanged, including fetched timestamps, the
    first-FINISHED ledger, and source receipts. Database acceptance time and
    order are separate metadata and never become observation timestamps.
    """

    def __init__(self, database, clock=utc_now):
        self.database = database
        self.clock = clock
        self.archive = PostgresSourceArchive(database, clock)

    def _sources(self, season_id, entry, *, cutoff):
        """Use the existing receipt verifier, then bind its API bytes to entry."""
        _require(type(entry) is dict and type(entry.get('record')) is dict)
        record = entry['record']
        _require(record.get('state') == 'available' and record.get('outcome') != 'rejected')
        _require(type(record.get('season_id')) is int and record['season_id'] == season_id)
        _require(type(entry.get('payload')) is dict and type(entry.get('first_finished')) is dict)
        _require(_digest(entry['payload']) == record.get('response_sha256'))
        captures = entry.get('source_captures')
        _require(type(captures) is list and len(captures) == 2)
        _require(all(type(capture) is dict for capture in captures))
        _require({capture.get('source') for capture in captures} == {API_SOURCE, CSV_SOURCE})
        _require(len({capture.get('capture_id') for capture in captures}) == 2)
        for receipt in captures:
            self.archive.validate_receipt(receipt, cutoff=cutoff)
        provider = next(capture for capture in captures if capture['source'] == API_SOURCE)
        _require(provider['response_sha256'] == record['response_sha256'])
        _require(json.loads(validate_capture(provider).decode('utf-8-sig')) == entry['payload'])
        _require(_instant(record['fetched_at_utc']) == _instant(provider['response_received_at_utc']))
        _require(_instant(record['fetched_started_at_utc']) <= _instant(provider['request_started_at_utc']))
        year = provider['requested_season_year']
        _require(all(capture['requested_season_year'] == year for capture in captures))
        _require(record.get('requested_season_year') in (None, year))
        _require(int(record['season_start_date'][:4]) == year)
        return provider['capture_id']

    def save(self, season_id, entry):
        """Commit accepted entry once, without updating an existing snapshot.

        This is the final persistence step after CurrentSeasonResults' complete
        inventory and previous-acquisition checks. Any error is raised so the
        caller can keep its previous accepted memory/file state.
        """
        from psycopg.types.json import Jsonb

        try:
            sid = identifier(season_id)
            document = deepcopy(entry)
            provider_id = self._sources(sid, document, cutoff=self.clock())
            fingerprint = _digest(document)
            with self.database.connect() as connection:
                # Assign DB identity order only after prior saves for this
                # season have committed or rolled back, across app processes.
                connection.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',
                                   ('fyp_accepted_schedule:' + str(sid),))
                row = connection.execute('''
                    INSERT INTO fr3_preview.accepted_schedule_snapshots
                        (snapshot_id,season_id,api_capture_id,content_sha256,entry)
                    VALUES (%s,%s,%s,%s,%s)
                    ON CONFLICT(season_id,content_sha256) DO NOTHING
                    RETURNING entry,api_capture_id,content_sha256''',
                    (str(uuid4()), sid, provider_id, fingerprint, Jsonb(document))).fetchone()
                if row is None:
                    row = connection.execute('''
                        SELECT entry,api_capture_id,content_sha256
                        FROM fr3_preview.accepted_schedule_snapshots
                        WHERE season_id=%s AND content_sha256=%s''', (sid, fingerprint)).fetchone()
                _require(row is not None and row[0] == document and str(row[1]) == provider_id
                         and row[2] == fingerprint)
            # The connection context has committed before a successful return.
            return deepcopy(document)
        except ScheduleSnapshotError:
            raise
        except SourceArchiveError as error:
            code = ('SCHEDULE_SNAPSHOT_WRITE_FAILED' if error.code == 'SOURCE_ARCHIVE_READ_FAILED'
                    else 'SCHEDULE_SNAPSHOT_INVALID')
            raise ScheduleSnapshotError(code) from None
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            raise ScheduleSnapshotError('SCHEDULE_SNAPSHOT_INVALID') from None
        except Exception:
            raise ScheduleSnapshotError('SCHEDULE_SNAPSHOT_WRITE_FAILED') from None

    def latest(self, season_id, *, now, aliases):
        """Read the latest verifiable accepted entry; never reconstruct a raw one.

        A corrupt newer row can be skipped in favour of a prior accepted row.
        Database errors are distinct from an empty or invalid accepted history.
        """
        try:
            sid = identifier(season_id)
            with self.database.connect() as connection:
                connection.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
                # Stream candidates so normal startup reads just the newest row.
                cursor = connection.cursor(name='accepted_schedule_startup')
                cursor.execute('''
                    SELECT entry,content_sha256,api_capture_id,accepted_at
                    FROM fr3_preview.accepted_schedule_snapshots
                    WHERE season_id=%s ORDER BY acceptance_order DESC''', (sid,))
                while True:
                    row = cursor.fetchone()
                    if row is None:
                        return None
                    document, fingerprint, provider_id, accepted_at = row
                    try:
                        _require(_digest(document) == fingerprint)
                        view = validate_cache_entry(document, now=now, aliases=aliases)
                        _require(view.summary.season_id == sid)
                        capture_id = self._sources(sid, document, cutoff=accepted_at)
                        _require(capture_id == str(provider_id))
                        return document
                    except SourceArchiveError as error:
                        if error.code == 'SOURCE_ARCHIVE_READ_FAILED':
                            raise ScheduleSnapshotError('SCHEDULE_SNAPSHOT_READ_FAILED') from None
                        # An absent/mismatched capture invalidates this row.
                    except (KeyError, TypeError, ValueError, AttributeError, OverflowError, ProviderFailure):
                        continue
        except ScheduleSnapshotError:
            raise
        except Exception:
            raise ScheduleSnapshotError('SCHEDULE_SNAPSHOT_READ_FAILED') from None
