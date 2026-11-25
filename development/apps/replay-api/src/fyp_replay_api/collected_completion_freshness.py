"""Compare a collected strict history with its accepted OddsPapi revision ledger."""
from datetime import datetime, timezone

from .collected_history import _accepted, _history_scopes, _odds_packets, _packet
from .completion_ledger import BULK, MISSING, bound_roster, materialize, read_completion_ledger
from .source_archive import _digest, _require, _utc


def _matches(links):
    return {link['match_id']: (link['provider_match_id'], link['completion_fixture_id'])
            for link in links}


def _different_end(left, right):
    return (None if left is None else _utc(left)) != (None if right is None else _utc(right))


def _observe_unaccepted_review(cycle, selected, links, original, cutoff, *, scope):
    """Report a retained comparison without advancing the accepted revision ledger."""
    try:
        receipt, raw = _packet(cycle, 'completion_review', 'oddspapi', BULK, scope)
    except FileNotFoundError:
        return None
    observed = _utc(receipt['ingested_at_utc'])
    if observed > cutoff:
        return None
    _require(receipt['capture_id'] != selected['capture_id'], 'COMPLETION_REVIEW_CAPTURE_REUSED')
    capture = dict(receipt, parameters=scope, received_at_utc=receipt['response_received_at_utc'])
    versions = materialize(((capture, raw),), links, original, scope=scope)
    return dict(
        capture_id=receipt['capture_id'], received_at_utc=receipt['response_received_at_utc'],
        ingested_at_utc=receipt['ingested_at_utc'], raw_sha256=receipt['raw_sha256'],
        coverage_count=len(versions), revision_accepted=False,
        differing_end_times=sorted(links[v['oddspapi_fixture_id']]['provider_match_id']
                                   for v in versions.values()
                                   if _different_end(v['trueEndTime'], original[v['oddspapi_fixture_id']]['trueEndTime'])),
    )


def read_collected_completion_ledger(cycle, cutoff, *, legacy_ledger, legacy_bindings, legacy_completion,
                                     history_directory=None):
    """Compare this fixture's accepted bindings with the retained league completion ledger."""
    cutoff = _utc(cutoff)
    history, stamp = _accepted(history_directory if history_directory is not None else cycle)
    accepted = _utc(stamp)
    if accepted > cutoff:
        return dict(complete=False, reason=MISSING, batches=[], versions={})
    scopes = _history_scopes(cycle, history)
    completion, rows, _ = _odds_packets(cycle, scopes=scopes)
    binding = history['bindings']
    links = {link['completion_fixture_id']: link for link in binding['matches']}
    original = {row['fixtureId']: row for row in rows}
    _require(links and links.keys() == original.keys() and len(links) == len(binding['matches'])
             and len(links) == len(_matches(links.values()))
             and binding['completion_capture_id'] == completion['capture_id']
             and binding['completion_raw_sha256'] == completion['raw_sha256']
             and history['captures']['historical_completions'] == completion
             and _utc(completion['ingested_at_utc']) <= accepted,
             'COMPLETION_LEDGER_BASELINE_MISMATCH')
    versions = {}
    for fixture_id, row in original.items():
        link = links[fixture_id]
        _require(link['completion_version_sha256'] == _digest(row) and row['statusId'] == 2
                 and not _different_end(link['completed_at_utc'], row['trueEndTime']),
                 'COMPLETION_LEDGER_BASELINE_MISMATCH')
        versions[link['match_id']] = dict(
            football_data_match_id=link['provider_match_id'], score_version_sha256=link['score_version_sha256'],
            oddspapi_fixture_id=fixture_id, trueEndTime=link['completed_at_utc'],
            version_sha256=link['completion_version_sha256'], received_at_utc=completion['response_received_at_utc'],
            capture_id=completion['capture_id'], batch_id=completion['capture_id'],
            raw_sha256=completion['raw_sha256'], accepted_at_utc=stamp,
        )

    ledger = read_completion_ledger(legacy_ledger, legacy_bindings, legacy_completion, cutoff)
    if not ledger['batches']:
        return ledger
    _, legacy_links, _, _ = bound_roster(legacy_bindings, legacy_completion)
    # A later fixture can have additional completed matches. Their accepted
    # collection is its full baseline; the older ledger only revises its own
    # independently bound subset, preserving every existing fixture identity.
    _require(_matches(legacy_links.values()).items() <= _matches(links.values()).items()
             and completion['capture_id'] not in {b['capture_id'] for b in ledger['batches']},
             'COMPLETION_LEDGER_ROSTER_MISMATCH')
    previous_changes = []
    selected_received = _utc(completion['response_received_at_utc'])
    for match_id, version in ledger['versions'].items():
        selected = versions[match_id]
        _require((version['football_data_match_id'], version['oddspapi_fixture_id'])
                 == (selected['football_data_match_id'], selected['oddspapi_fixture_id']),
                 'COMPLETION_LEDGER_SCORE_LINK_INVALID')
        version_accepted = _utc(version['accepted_at_utc'])
        version_received = _utc(version['received_at_utc'])
        if _different_end(version['trueEndTime'], selected['trueEndTime']):
            _require(version_accepted != accepted, 'COMPLETION_LEDGER_ACCEPTANCE_ORDER_CONFLICT')
            previous_changes.append(selected['football_data_match_id'])
        if version_accepted > accepted or version_received > selected_received:
            _require(version_received >= selected_received,
                     'COMPLETION_LEDGER_ACCEPTANCE_ORDER_CONFLICT')
            # Link the accepted revision to the new score by the verified fixture identity.
            # A later provider acquisition can supersede old bytes even if the target
            # was first bound to those bytes after that correction was accepted.
            # Preserve its original score association for audit; a raw provider record can
            # gain metadata without changing either the fixture or the final whistle.
            versions[match_id] = dict(version, prior_score_version_sha256=version['score_version_sha256'],
                                      score_version_sha256=selected['score_version_sha256'])
    latest = ledger['batches'][-1]
    batch = dict(capture_id=completion['capture_id'], accepted_at_utc=stamp,
                 received_at_utc=completion['response_received_at_utc'], coverage_count=len(versions),
                 roster_count=len(links), missing_fixture_ids=[], raw_sha256=completion['raw_sha256'],
                 acceptance_source='collected-strict-history-v1', binding_sha256=binding['content_sha256'])
    try:
        review_scope = {key: value for key, value in scopes[0].items() if key != 'statusId'}
        review = _observe_unaccepted_review(cycle, completion, links, original, cutoff, scope=review_scope)
    except (OSError, ValueError, KeyError, TypeError):
        # This capture has no revision acceptance and cannot supersede the ledger.
        review = dict(revision_accepted=False, reason='COMPLETION_REVIEW_INVALID')
    return dict(
        complete=ledger['complete'], reason=ledger['reason'], versions=versions,
        batches=sorted((*ledger['batches'], batch), key=lambda b: _utc(b['accepted_at_utc'])),
        source_comparison=dict(
            checked_at_utc=datetime.now(timezone.utc).isoformat(), bound_capture=batch,
            accepted_ledger_latest_capture_id=latest['capture_id'], accepted_ledger_matches=len(ledger['versions']),
            differing_end_times=sorted(previous_changes), unaccepted_review=review,
        ),
    )
