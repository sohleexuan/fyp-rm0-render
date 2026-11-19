"""Replay the real completion batches without reading provider credentials."""
from datetime import timedelta
import json
import os
from pathlib import Path

import pytest

from fyp_replay_api import collected_completion_freshness as completion
from fyp_replay_api.source_archive import _utc


@pytest.fixture
def accepted_batches():
    value = os.environ.get('FYP_TEST_AUTHENTICATED_COLLECTION')
    if not value:
        pytest.skip('Set FYP_TEST_AUTHENTICATED_COLLECTION to the retained authenticated collection')
    cycle = Path(value)
    root = cycle.parent
    cutoff = _utc(json.loads((cycle / 'cutoff.json').read_bytes())['information_cutoff_utc'])
    archives = dict(
        legacy_ledger=root / 'strict-completion-ledger-20261118-01' / 'ledger.sqlite3',
        legacy_bindings=root / 'strict-completion-bindings-20261118-01',
        legacy_completion=root / 'oddspapi-fixtures-20261118-01',
    )
    return cycle, cutoff, archives


def test_joint_as_of_holds_three_distinct_receipts_with_the_same_payload(accepted_batches):
    cycle, cutoff, archives = accepted_batches
    ledger = completion.read_collected_completion_ledger(cycle, cutoff, **archives)
    assert ledger['complete'] and ledger['reason'] is None
    comparison = ledger['source_comparison']
    old, bound = ledger['batches']
    review = comparison['unaccepted_review']
    assert len({receipt['capture_id'] for receipt in (old, bound, review)}) == 3
    assert len({receipt['raw_sha256'] for receipt in (old, bound, review)}) == 1
    assert {_capture['capture_id'] for _capture in ledger['versions'].values()} == {bound['capture_id']}
    assert _utc(old['accepted_at_utc']) < _utc(bound['accepted_at_utc']) < _utc(review['ingested_at_utc']) <= cutoff
    assert comparison['accepted_ledger_matches'] == len(ledger['versions']) == review['coverage_count'] == 100
    assert comparison['differing_end_times'] == review['differing_end_times'] == []
    assert review['revision_accepted'] is False
    assert all(v['trueEndTime'] is not None for v in ledger['versions'].values())


def test_cutoff_excludes_later_collection_binding(accepted_batches):
    cycle, _, archives = accepted_batches
    _, timestamp = completion._accepted(cycle)
    ledger = completion.read_collected_completion_ledger(cycle, _utc(timestamp) - timedelta(microseconds=1), **archives)
    assert ledger == dict(complete=False, reason=completion.MISSING, batches=[], versions={})


def test_later_accepted_correction_keeps_both_score_associations(accepted_batches, monkeypatch):
    cycle, cutoff, archives = accepted_batches
    original_read = completion.read_completion_ledger
    baseline = completion.read_collected_completion_ledger(cycle, cutoff, **archives)
    match_id = next(iter(baseline['versions']))
    selected = baseline['versions'][match_id]
    late_at = cutoff - timedelta(seconds=1)
    end = (_utc(selected['trueEndTime']) + timedelta(seconds=15)).isoformat()

    def corrected(path, bindings, completions, as_of):
        ledger = original_read(path, bindings, completions, as_of)
        if as_of >= late_at:
            identifier = 'synthetic-accepted-correction'
            ledger['batches'].append(dict(ledger['batches'][-1], capture_id=identifier,
                                           accepted_at_utc=late_at.isoformat()))
            ledger['versions'][match_id].update(
                capture_id=identifier, batch_id=identifier, trueEndTime=end,
                received_at_utc=(late_at - timedelta(seconds=1)).isoformat(), accepted_at_utc=late_at.isoformat(),
            )
        return ledger

    monkeypatch.setattr(completion, 'read_completion_ledger', corrected)
    earlier = completion.read_collected_completion_ledger(cycle, late_at - timedelta(microseconds=1), **archives)
    assert earlier['versions'][match_id] == selected
    newer = completion.read_collected_completion_ledger(cycle, cutoff, **archives)
    version = newer['versions'][match_id]
    assert version['capture_id'] == 'synthetic-accepted-correction'
    assert version['trueEndTime'] == end
    assert version['score_version_sha256'] == selected['score_version_sha256']
    assert version['prior_score_version_sha256'] != selected['score_version_sha256']
