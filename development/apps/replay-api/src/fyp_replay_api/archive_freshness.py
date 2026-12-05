"""Compare verified local source bytes with revisions in a server-supplied accepted inventory."""
import csv
from dataclasses import asdict, replace
import hashlib
import json
import sqlite3

from epl_prediction.availability import audit_envelope, select_inputs
from epl_prediction.contracts import Observation
from epl_prediction.serialization import content_sha256

from .current_season import validate_cache_entry
from .completion_ledger import read_completion_ledger
from .freshness import FreshnessEvidence, FreshnessItemEvidence, FreshnessRevision, ITEM_GROUPS
from .freshness_policy import review_policy
from .source_archive import (
    API_SOURCE, CSV_SOURCE, _canonical, _csv_match_rows, _csv_score, _digest, _document, _receipt_times, _require, _utc, _uuid,
    validate_capture,
)
from .schedule_export_codec import PACKED_VERSION, unpack_document
from .strict_score_archive import INITIAL_API, INITIAL_CSV
from .upcoming import ProviderFailure, load_aliases, team


def accepted_entries(path, fixture, cutoff, aliases, *, compact=False):
    """Verify the local export of accepted rows against their original paired database captures."""
    if path is None:
        return [], False
    raw_export = path.read_bytes()
    ledger = json.loads(raw_export)
    exported = json.loads(path.with_name('export-receipt.json').read_bytes())
    row_index = [{key: value for key, value in row.items() if key != 'entry'}
                 for row in ledger['snapshots']]
    packed = exported['schema_version'] == PACKED_VERSION
    _require((packed or exported['schema_version'] == 'accepted-schedule-export-receipt-v1')
             and exported['season_id'] == ledger['season_id']
             and exported['complete_through_utc'] == ledger['complete_through_utc']
             and exported['export_sha256'] == hashlib.sha256(raw_export).hexdigest()
             and exported['accepted_count'] == len(row_index)
             and exported['capture_count'] == len(ledger['captures'])
             and exported['accepted_rows'] == row_index, 'FRESHNESS_EXPORT_RECEIPT_INVALID')
    through = _utc(ledger['complete_through_utc'])
    if 'exported_at_utc' in exported:
        _require(through <= _utc(exported['verified_at_utc']) <= _utc(exported['exported_at_utc']),
                 'FRESHNESS_EXPORT_TIME_INVALID')
    _require(ledger['season_id'] == fixture.season_id, 'FRESHNESS_SEASON_MISMATCH')
    selected, orders, ids, referenced = [], set(), set(), set()
    for row in ledger['snapshots']:
        order = row['acceptance_order']
        _uuid(row['snapshot_id'])
        _require(type(order) is int and order > 0 and order not in orders
                 and row['snapshot_id'] not in ids, 'FRESHNESS_ACCEPTANCE_DUPLICATED')
        orders.add(order)
        ids.add(row['snapshot_id'])
        accepted = _utc(row['accepted_at_utc'])
        _require(accepted <= through, 'FRESHNESS_ACCEPTANCE_TIME_INVALID')
        entry = unpack_document(row['entry']) if packed else row['entry']
        referenced.update(c['capture_id'] for c in entry['source_captures'])
        if accepted > cutoff:
            continue
        _require(_digest(entry) == row['content_sha256'] and entry['record']['state'] == 'available'
                 and entry['record'].get('outcome') != 'rejected', 'FRESHNESS_ACCEPTANCE_INVALID')
        view = validate_cache_entry(entry, now=accepted, aliases=aliases, fixture=fixture)
        _require(view.summary.season_id == fixture.season_id, 'FRESHNESS_SEASON_MISMATCH')
        captures = {}
        for receipt in entry['source_captures']:
            capture_id = receipt['capture_id']
            source_name = receipt['source']
            _require(source_name in (API_SOURCE, CSV_SOURCE) and source_name not in captures,
                     'FRESHNESS_CAPTURE_RECEIPT_INVALID')
            try:
                saved = ledger['captures'][capture_id]
                document = unpack_document(saved['document']) if packed else saved['document']
                _require(_digest(document) == saved['content_sha256'] and _document(receipt) == document
                         and _utc(saved['ingested_at_utc']) == _utc(receipt['database_ingested_at_utc'])
                         and document['capture_id'] == capture_id
                         and document['requested_season_year'] == fixture.season_start_date.year,
                         'FRESHNESS_CAPTURE_RECEIPT_INVALID')
                _receipt_times(receipt, accepted)
                captures[source_name] = (receipt, validate_capture(document))
            except (ValueError, KeyError, TypeError):
                if source_name != CSV_SOURCE:
                    raise
                captures[source_name] = None
        api, raw = captures[API_SOURCE]
        _require(api['capture_id'] == row['api_capture_id'] and json.loads(raw) == entry['payload']
                 and _utc(api['response_received_at_utc']) == _utc(entry['record']['fetched_at_utc']),
                 'FRESHNESS_SCHEDULE_CAPTURE_MISMATCH')
        if compact:
            # The full entry has been verified against its snapshot digest. Retain
            # only the data used by projections and by the change report.
            row = {**row, 'entry': _canonical(entry['payload'])}
            captures = {
                name: ({k: cap[0][k] for k in ('capture_id', 'response_received_at_utc',
                                                 'database_ingested_at_utc', 'raw_sha256')},
                       cap[1] if name == CSV_SOURCE else None) if cap else None
                for name, cap in captures.items()
            }
        elif packed:
            row = {**row, 'entry': entry}
        selected.append((order, accepted, row, captures))
    _require(set(ledger['captures']) == referenced, 'FRESHNESS_CAPTURE_SET_MISMATCH')
    selected.sort(key=lambda item: item[0])
    return selected, through >= cutoff


def projections(payload, raw_csv, fixture, aliases, cutoff=None, provider_only=()):
    """Only fields used by the target or its prior-date history affect these projections."""
    matches = payload['matches']
    by_id = {m['id']: m for m in matches}
    _require(len(by_id) == len(matches), 'FRESHNESS_DUPLICATE_FIXTURE')
    target = by_id.get(fixture.provider_match_id)
    def identity(m):
        return (m['season']['id'], m['homeTeam']['id'], m['awayTeam']['id'])

    target_fields = (None if target is None else
                     (*identity(target), _utc(target['utcDate']).isoformat(), target['status']))
    before = fixture.kickoff_at_utc.date()
    prior = {mid: m for mid, m in by_id.items() if _utc(m['utcDate']).date() < before}
    inventory = {mid: (*identity(m), _utc(m['utcDate']).date().isoformat(), m['status'] == 'FINISHED')
                 for mid, m in prior.items()}
    if cutoff is not None:
        # Kickoff movement across the information cutoff changes history eligibility,
        # even when both provider timestamps have the same UTC calendar date.
        inventory = {mid: (*identity(m), _utc(m['utcDate']).isoformat(), m['status'],
                           _utc(m['utcDate']) <= cutoff) for mid, m in prior.items()}
    scores, shots = {}, {}
    result = {'target_fixture': target_fields, 'history_inventory': inventory, 'scores': scores, 'shots': shots}
    if raw_csv is None:
        return result
    try:
        keyed = {key: row for key, _, row in _csv_match_rows(raw_csv, aliases, fixture.season_start_date.year)}
    except (ValueError, csv.Error):
        return result
    for mid, m in prior.items():
        home, away = (team(m[side], aliases).canonical_team_id for side in ('homeTeam', 'awayTeam'))
        day = _utc(m['utcDate']).date().isoformat()
        data = keyed.get((day, home, away))
        if data is None and mid in provider_only and m['status'] == 'FINISHED':
            full = m['score']['fullTime']
            scores[mid] = (full['home'], full['away'])
        if data is None or m['status'] != 'FINISHED':
            continue
        try:
            full = m['score']['fullTime']
            score = _csv_score(data)
            if score == (full['home'], full['away']):
                scores[mid] = score
        except (ValueError, KeyError, TypeError):
            pass
        try:
            values = tuple(int(data[key]) for key in ('HS', 'AS', 'HST', 'AST'))
        except (ValueError, KeyError, TypeError):
            continue
        if all(v >= 0 for v in values) and values[2] <= values[0] and values[3] <= values[1]:
            shots[mid] = values
    return result


def inspect_archive_freshness(source, fixture, snapshot, *, selected_inventory_accepted_at=None):
    """Return per-item revision evidence and auditable counts of changes in each accepted capture."""
    original = source(fixture)
    _require(original is not None and audit_envelope(original.fixture, original.history) == snapshot.audit,
             'FRESHNESS_SNAPSHOT_BINDING_MISMATCH')
    cutoff = snapshot.information_cutoff_utc
    year = fixture.season_start_date.year
    scores = source.scores(fixture)
    receipts, initial = source.scores._read_captures(scores.cutoff_utc, year)
    baseline_api = initial[INITIAL_API]
    aliases = load_aliases()
    release_schedules = getattr(source, 'release_schedules', None)
    inventory_cutoff = cutoff if release_schedules is not None else None
    provider_only = {s.provider_match_id for s in scores.matches if s.csv_position is None}
    baseline = projections(baseline_api, initial[INITIAL_CSV], fixture, aliases, inventory_cutoff, provider_only)
    base_rows = {m['id']: m for m in baseline_api['matches']}
    ids = {score.provider_match_id: score.match_id for score in scores.matches}
    policy = review_policy(source.freshness_policy, fixture, snapshot, ids)
    baseline_receipts = {r.reference: r for r in snapshot.audit.receipts}
    indexed = {item: {ref.entity_id: baseline_receipts[ref] for ref in snapshot.selected_revisions
                     if ref.group == group} for item, group in ITEM_GROUPS.items()}
    _, selected_rows, selected_refs = select_inputs(original.fixture, original.history, cutoff)
    _require(selected_refs == snapshot.selected_revisions, 'FRESHNESS_SNAPSHOT_BINDING_MISMATCH')
    selected_values = {
        item: {row['match_id']: tuple(row[field] for field in fields) for row in selected_rows
               if row['match_id'] in indexed[item]}
        for item, fields in (('scores', ('home_goals', 'away_goals')),
                             ('shots', ('home_shots', 'away_shots', 'home_shots_on_target', 'away_shots_on_target')))
    }
    revisions = {item: [FreshnessRevision(r.reference, r.payload_sha256, r.observation, r.observation.usable_at)
                         for r in entries.values()] for item, entries in indexed.items()}
    schedule_items = tuple(baseline)
    reasons = dict.fromkeys(ITEM_GROUPS, 'FRESHNESS_ACCEPTED_REVISIONS_UNVERIFIED')
    try:
        entries, ledger_complete = accepted_entries(source.accepted_schedules, fixture, cutoff, aliases, compact=True)
        if release_schedules is not None:
            archived, _ = accepted_entries(release_schedules, fixture, cutoff, aliases, compact=True)
            # The bundle is an immutable baseline. The application's writable schedule
            # database records additional acceptances after that baseline is installed.
            by_id = {r[2]['snapshot_id']: r for r in archived}
            for entry in entries:
                previous = by_id.get(entry[2]['snapshot_id'])
                _require(previous is None or previous == entry, 'FRESHNESS_ACCEPTANCE_DUPLICATED')
                by_id[entry[2]['snapshot_id']] = entry
            entries = list(by_id.values())
    except (OSError, ValueError, KeyError, TypeError, ProviderFailure):
        entries, ledger_complete = [], False
        reasons.update(dict.fromkeys(baseline, 'FRESHNESS_SCHEDULE_EXPORT_INCOMPLETE'))
    if policy.rule:
        for item in schedule_items:
            reasons[item] = ('FRESHNESS_SCHEDULE_VALUES_INCOMPLETE' if ledger_complete
                             else 'FRESHNESS_SCHEDULE_EXPORT_INCOMPLETE')
    if ledger_complete:
        reasons.update(scores='FRESHNESS_SCORE_VALUES_INCOMPLETE', shots='FRESHNESS_SHOT_VALUES_INCOMPLETE')
    complete = dict.fromkeys(ITEM_GROUPS, False)
    if selected_inventory_accepted_at is not None:
        _require(max(_utc(r['ingested_at_utc']) for r in receipts.values())
                 <= selected_inventory_accepted_at <= cutoff, 'FRESHNESS_INVENTORY_ACCEPTANCE_INVALID')
        # A committed local inventory is an accepted version in its own right.
        # The separate ledger must still establish completeness through the cutoff.
        for item in schedule_items:
            if item in ('target_fixture', 'history_inventory'):
                expected = baseline[item]
                complete[item] = ledger_complete and bool(expected)
            else:
                complete[item] = (ledger_complete and
                                  {ids[mid] for mid in baseline[item]} ==
                                  selected_values[item].keys() == indexed[item].keys())
        entries.sort(key=lambda entry: (entry[1], entry[0]))
    changes = []
    latest = {item: {} for item in ITEM_GROUPS}
    for sequence, (order, accepted, row, captures) in enumerate(entries, start=1):
        payload = json.loads(row['entry'])
        csv_capture = captures.get(CSV_SOURCE)
        values = projections(payload, csv_capture[1] if csv_capture else None, fixture, aliases, inventory_cutoff, provider_only)
        current_rows = {m['id']: m for m in payload['matches']}
        changed_fields = {}
        for mid in base_rows.keys() & current_rows.keys():
            for field in base_rows[mid].keys() | current_rows[mid].keys():
                if base_rows[mid].get(field) != current_rows[mid].get(field):
                    changed_fields[field] = changed_fields.get(field, 0) + 1
        differences, completeness, dispositions = {}, {}, {}
        for item, projection in values.items():
            sources = (API_SOURCE, CSV_SOURCE) if item in ('scores','shots') else (API_SOURCE,)
            original_sources = (INITIAL_API, INITIAL_CSV) if len(sources) == 2 else (INITIAL_API,)
            original_times = [_utc(receipts[s]['response_received_at_utc']) for s in original_sources]
            source_times = [_utc(captures[s][0]['response_received_at_utc']) if captures.get(s) else None
                            for s in sources]
            if item in ('target_fixture', 'history_inventory'):
                entity, = indexed[item]
                compared = {entity: projection}
                expected = {entity: baseline[item]}
            else:
                compared = {ids[mid]: value for mid, value in projection.items() if mid in ids}
                expected = selected_values[item]
            covers = compared.keys() == expected.keys() == indexed[item].keys()
            completeness[item] = covers
            differences[item] = sum(value != expected[entity] for entity, value in compared.items())
            # Rebinding existing captures to a new fixture must not supersede a
            # later source observation committed before that target was bound.
            if (selected_inventory_accepted_at is not None and accepted < selected_inventory_accepted_at
                    and not any(t is not None and t > original
                                for t, original in zip(source_times, original_times))):
                dispositions[item] = 'earlier_acceptance'
                continue
            if CSV_SOURCE in sources and not csv_capture:
                complete[item] = False
                dispositions[item] = 'missing_csv_capture'
                continue
            if selected_inventory_accepted_at is None and any(
                    t < original for t, original in zip(source_times, original_times)):
                dispositions[item] = 'earlier_acquisition'
                continue
            # Atomic feed/CSV disagreement leaves a missing fact.
            complete[item] = ledger_complete and covers
            dispositions[item] = 'compared'
            for entity, value in compared.items():
                if value != expected[entity]:
                    # A newly supplied shots record can supersede a history that lacked one.
                    receipt = indexed[item].get(entity) or indexed['scores'][entity]
                    observation = Observation(receipt.reference.source_id, row['snapshot_id'],
                                              max(source_times), accepted)
                    reference = replace(receipt.reference, group=ITEM_GROUPS[item], revision=receipt.reference.revision + sequence,
                                        receipt_id=observation.receipt_id)
                    latest[item][entity] = FreshnessRevision(reference, _digest(value), observation, accepted)
                else:
                    latest[item].pop(entity, None)
        changes.append(dict(acceptance_order=order, snapshot_id=row['snapshot_id'],
                            accepted_at_utc=accepted.isoformat(), captures={
                                s:{k: cap[0][k] for k in ('capture_id','response_received_at_utc',
                                      'database_ingested_at_utc','raw_sha256')} for s, cap in captures.items() if cap},
                            raw_changed_fields=changed_fields, added_ids=sorted(current_rows.keys()-base_rows.keys()),
                            removed_ids=sorted(base_rows.keys()-current_rows.keys()), changed_inputs=differences,
                            inputs_complete=completeness, disposition_by_input=dispositions))
    for item, updated in latest.items():
        revisions[item].extend(updated.values())

    # Schedule captures cannot revise an actual final whistle. A newer completion
    # must also be linked to the same score version in a verified committed binding.
    originals = {m.match_id: m.results[0] for m in original.history.matches}
    latest_ends = {}
    for later_source in source.completion_revisions:
        later = later_source(fixture)
        _require(later is not None, 'FRESHNESS_COMPLETION_FIXTURE_MISMATCH')
        later_scores = later_source.scores(fixture)
        _require(later_scores.matches == scores.matches, 'FRESHNESS_COMPLETION_SCORE_MISMATCH')
        for match in later.history.matches:
            revision = match.results[0]
            previous = originals[match.match_id]
            at = revision.observation.usable_at
            if previous.observation.usable_at < at <= cutoff:
                key = (match.match_id, at)
                value = (revision.completed_at_utc, revision.observation)
                _require(key not in latest_ends or latest_ends[key] == value, 'FRESHNESS_COMPLETION_CONFLICT')
                latest_ends[key] = value
    try:
        reader = getattr(source, 'read_completion_freshness', None)
        ledger = (reader(fixture, cutoff) if callable(reader) else
                  read_completion_ledger(source.completion_ledger, source.directory, source.completion_directory, cutoff))
        scores_by_match = {score.match_id: score for score in scores.matches}
        accepted_ends = {}
        for entity, version in ledger['versions'].items():
            score = scores_by_match[entity]
            accepted = _utc(version['accepted_at_utc'])
            _require(version['football_data_match_id'] == score.provider_match_id
                     and version['score_version_sha256'] == score.provider_version_sha256
                     and accepted <= cutoff
                     and (selected_inventory_accepted_at is not None
                          or originals[entity].observation.usable_at <= accepted),
                     'FRESHNESS_COMPLETION_SCORE_MISMATCH')
            observation = Observation(indexed['completion_times'][entity].reference.source_id,
                                      version['capture_id'], _utc(version['received_at_utc']), accepted)
            end = version['trueEndTime']
            key = (entity, accepted)
            value = (None if end is None else _utc(end), observation)
            _require(key not in latest_ends or latest_ends[key] == value, 'FRESHNESS_COMPLETION_CONFLICT')
            accepted_ends[key] = value
        _require(not ledger['complete'] or set(ledger['versions']) == set(originals),
                 'FRESHNESS_COMPLETION_ROSTER_MISMATCH')
        latest_ends.update(accepted_ends)
    except (OSError, ValueError, KeyError, IndexError, TypeError, sqlite3.Error):
        ledger = dict(complete=False, reason='COMPLETION_LEDGER_INVALID', batches=[])
    complete['completion_times'] = ledger['complete']
    if policy.rule or ledger['batches']:
        reasons['completion_times'] = {
            'NO_ACCEPTED_COMPLETION_BATCH_BY_CUTOFF': 'FRESHNESS_COMPLETION_BATCH_MISSING',
            'COMPLETION_BATCH_FIXTURE_UNRESOLVED': 'FRESHNESS_COMPLETION_ROSTER_INCOMPLETE',
            'COMPLETION_LEDGER_INVALID': 'FRESHNESS_COMPLETION_LEDGER_INVALID',
        }.get(ledger['reason'], 'FRESHNESS_ACCEPTED_REVISIONS_UNVERIFIED')
    for match_id in originals:
        candidates = [v for (key, _), v in latest_ends.items() if key == match_id]
        if candidates:
            end, observation = max(candidates, key=lambda value: value[1].usable_at)
            if end != originals[match_id].completed_at_utc:
                receipt = indexed['completion_times'][match_id]
                ref = replace(receipt.reference, revision=receipt.reference.revision + 1,
                              receipt_id=observation.receipt_id)
                revisions['completion_times'].append(FreshnessRevision(
                    ref, _digest(end.isoformat() if end else None), observation, observation.usable_at,
                    withdrawn=end is None))
    policy_reason = {'expired': 'FRESHNESS_RULE_EXPIRED', 'out_of_scope': 'FRESHNESS_RULE_SCOPE_MISMATCH',
                     'invalid_record': 'FRESHNESS_RULE_RECEIPT_INVALID'}.get(policy.reason, 'FRESHNESS_RULE_UNVERIFIED')
    items = tuple(FreshnessItemEvidence(item, tuple(revisions[item]), complete[item], policy.rule,
                                        reasons[item], policy_reason) for item in ITEM_GROUPS)
    report = dict(provider_match_id=fixture.provider_match_id, cutoff_utc=cutoff.isoformat(), accepted=changes,
                  history_count=len(ids), completion_count=len(originals), complete=complete,
                  snapshot_sha256=content_sha256(snapshot),
                  selected_inventory_accepted_at_utc=selected_inventory_accepted_at.isoformat()
                  if selected_inventory_accepted_at is not None else None,
                  policy=asdict(policy) if policy.reason != 'not_yet_effective' else {'rule': None},
                  completion_batches=ledger['batches'], completion_ledger_reason=ledger['reason'],
                  completion_review=ledger.get('source_comparison'),
                  completion_revisions_changed=len(revisions['completion_times'])-len(originals))
    return FreshnessEvidence(content_sha256(snapshot), items), report
