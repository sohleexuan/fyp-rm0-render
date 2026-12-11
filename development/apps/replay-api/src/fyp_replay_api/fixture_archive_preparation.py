"""Bind authenticated season evidence and the local acceptance ledger to a selected fixture."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

from .collected_history import CollectedHistorySource, _accepted, accept_collection
from .completed_score_archive import archived_cutoff_inventory
from .schedule_export_codec import PACKED_VERSION, pack_document
from .freshness_policy import activate_policy
from .season_collection_pool import retain_cycle, select_cycle
from .source_archive import _canonical, _digest, _fixture_info, _require, _utc
from .strict_history import StrictFixtureSelection
from .transport_proof import read_capture


def _write(path, value):
    raw = _canonical(value)
    with path.open('xb') as stream:
        stream.write(raw)
    return hashlib.sha256(raw).hexdigest()


def _release_inventory(strict, fixture, *, sha=None):
    candidates = {}
    for selection in strict.selections.values():
        source = selection.source
        if source.cycle in candidates:
            continue
        document, _ = _accepted(source.history_directory)
        if document['fixture']['season_id'] != fixture.season_id:
            continue
        receipt = document['captures']['season_fixtures']
        if sha is None or sha == receipt['raw_sha256']:
            candidates[source.cycle] = (_utc(receipt['response_received_at_utc']), source, document)
    _require(candidates, 'STRICT_SEASON_CAPTURE_UNAVAILABLE')
    _, source, document = max(candidates.values(), key=lambda item: item[0])
    return source, document


def _export_local_schedule(database, fixture, directory):
    """Sample the application schedule ledger at a real cutoff, serialized with its writers."""
    season_id = fixture.season_id
    with database.connect() as db:
        # READ COMMITTED takes a new snapshot after acquiring the same season lock
        # as PostgresScheduleSnapshots.save. No eligible pending writer is hidden by
        # an older repeatable-read snapshot while waiting for that lock.
        db.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED READ ONLY')
        db.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', ('fyp_accepted_schedule:' + str(season_id),))
        cutoff, database_name = db.execute('SELECT clock_timestamp(), current_database()').fetchone()
        rows = db.cursor(name='export_accepted_schedule')
        rows.itersize = 2
        rows.execute('''SELECT snapshot_id, acceptance_order, api_capture_id, content_sha256,
                                    accepted_at, entry FROM fr3_preview.accepted_schedule_snapshots
                             WHERE season_id=%s AND accepted_at<=%s ORDER BY acceptance_order''',
                          (season_id, cutoff))
        snapshots, captures = [], {}
        for row_id, order, api_id, sha, stamp, entry in rows:
            snapshots.append(dict(snapshot_id=str(row_id), acceptance_order=order, api_capture_id=str(api_id),
                                  content_sha256=sha, accepted_at_utc=stamp.isoformat(), entry=pack_document(entry)))
            for receipt in entry['source_captures']:
                cid = receipt['capture_id']
                if cid not in captures:
                    original = db.execute('''SELECT content_sha256, ingested_at, document
                        FROM fr3_preview.source_captures WHERE capture_id=%s''', (cid,)).fetchone()
                    _require(original is not None, 'FRESHNESS_CAPTURE_RECEIPT_INVALID')
                    digest, ingested, document = original
                    captures[cid] = dict(content_sha256=digest, ingested_at_utc=ingested.isoformat(),
                                         document=pack_document(document))
        verified, = db.execute('SELECT clock_timestamp()').fetchone()
    ledger = dict(season_id=season_id, complete_through_utc=cutoff.isoformat(), snapshots=snapshots, captures=captures)
    sha = _write(directory / 'accepted-schedules.json', ledger)
    receipt = dict(schema_version=PACKED_VERSION, season_id=season_id,
                   complete_through_utc=cutoff.isoformat(), verified_at_utc=verified.isoformat(), database=database_name,
                   transaction='read committed, read only, season writer lock', export_sha256=sha,
                   accepted_count=len(snapshots), capture_count=len(captures),
                   accepted_rows=[{k:v for k,v in row.items() if k != 'entry'} for row in snapshots])
    _write(directory / 'export-receipt.json', receipt)
    return cutoff


def _cutoff_sets(fixture, cutoff, captured, payload):
    packets = captured['captures']
    return archived_cutoff_inventory(payload, fixture, cutoff, packets['historical_completions']['parameters'],
                                     packets['coverage_gap']['parameters'])


def prepare_archive_fixture(strict, fixture, directory, *, database, on_provider_request=None):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    original, archived = _release_inventory(strict, fixture)
    eligibility = datetime.now(timezone.utc)
    _require(fixture.status == 'TIMED' and eligibility < fixture.kickoff_at_utc, 'FIXTURE_NOT_PREDICTABLE')
    cycle, packets, payload = select_cycle(original, fixture, database, eligibility,
                                         on_provider_request=on_provider_request)
    if cycle != original.cycle:
        # Keep the exact selected bytes in the receipt, independent of future pool growth.
        retain_cycle(cycle, directory / 'collection')
        cycle = directory / 'collection'
    eligibility = datetime.now(timezone.utc)
    initial = _cutoff_sets(fixture, eligibility, {'captures': packets}, payload)
    config, mapping = directory / 'configuration.json', directory / 'team-mapping.json'
    _write(config, archived['configuration'])
    _write(mapping, archived['team_mapping'])
    acceptance = accept_collection(cycle, fixture, config, mapping, history_directory=directory / 'history',
                                   eligibility_as_of=eligibility)
    doc, accepted = _accepted(directory / 'history')
    ids = {row['provider_match_id']: row['match_id'] for row in doc['bindings']['matches']}
    _, activation = activate_policy(directory / 'policy', fixture, ids)
    cutoff = _export_local_schedule(database, fixture, directory)
    _require(_utc(accepted) <= cutoff and _utc(activation['effective_from_utc']) <= cutoff
             and _cutoff_sets(fixture, cutoff, doc, payload) == initial,
             'STRICT_PREPARATION_CUTOFF_CHANGED')
    receipt = dict(schema_version='selected-fixture-archive-v1', fixture=_fixture_info(fixture),
                   information_cutoff_utc=cutoff.isoformat(), history=acceptance, policy=activation,
                   release_season_sha256=archived['captures']['season_fixtures']['raw_sha256'],
                   collection_source='release' if cycle == original.cycle else 'receipt',
                   captures={role: dict(capture_id=row['capture_id'], raw_sha256=row['raw_sha256'])
                             for role, row in doc['captures'].items()},
                   selected_provider_match_ids=sorted(ids), future_prior_date_ids=sorted(initial[1]),
                   release_schedule_export_sha256=json.loads(original.accepted_schedules.with_name(
                       'export-receipt.json').read_bytes())['export_sha256'])
    receipt['content_sha256'] = _digest(receipt)
    _write(directory / 'receipt.json', receipt)
    return restore_archive_fixture(strict, fixture, directory)


def restore_archive_fixture(strict, fixture, directory):
    directory = Path(directory)
    receipt = json.loads((directory / 'receipt.json').read_bytes())
    seal = receipt.pop('content_sha256')
    _require(seal == _digest(receipt) and receipt['schema_version'] == 'selected-fixture-archive-v1'
             and receipt['fixture'] == _fixture_info(fixture), 'STRICT_PREPARATION_RECEIPT_MISMATCH')
    cutoff = _utc(receipt['information_cutoff_utc'])
    release_sha = receipt.get('release_season_sha256', receipt['captures']['season_fixtures']['raw_sha256'])
    original, _ = _release_inventory(strict, fixture, sha=release_sha)
    location = receipt.get('collection_source', 'release')
    _require(location in ('release','receipt'), 'STRICT_PREPARATION_RECEIPT_MISMATCH')
    cycle = original.cycle if location == 'release' else directory / 'collection'
    season, raw = read_capture(cycle, 'season_fixtures')
    payload = json.loads(raw)
    doc, accepted = _accepted(directory / 'history')
    captured = {role: dict(capture_id=row['capture_id'], raw_sha256=row['raw_sha256'])
                for role, row in doc['captures'].items()}
    eligible, future = _cutoff_sets(fixture, cutoff, doc, payload)
    release_export = json.loads(original.accepted_schedules.with_name('export-receipt.json').read_bytes())
    _require(season == doc['captures']['season_fixtures'] and captured == receipt['captures'] and doc['fixture'] == receipt['fixture']
             and _digest(doc) == receipt['history']['history_sha256']
             and _utc(accepted) == _utc(receipt['history']['accepted_at_utc']) <= cutoff
             and receipt['release_schedule_export_sha256'] == release_export['export_sha256']
             and sorted(eligible) == receipt['selected_provider_match_ids']
             and sorted(future) == receipt['future_prior_date_ids'], 'STRICT_PREPARATION_RECEIPT_MISMATCH')
    verifier = original.verifier
    archives = getattr(original, 'accepted_season_archives', None)
    if location == 'receipt' and archives is not None:
        verifier = archives.cycle_verifier(cycle)
    source = CollectedHistorySource(cycle, history_directory=directory / 'history',
        freshness_policy=directory / 'policy', accepted_schedules=directory / 'accepted-schedules.json',
        completion_archive=original.completion_archive, verifier=verifier)
    source.release_schedules = original.accepted_schedules
    return StrictFixtureSelection(source, cutoff)
