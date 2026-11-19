"""Pure cutoff revision checks with explicitly authored evidence."""
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest

from epl_prediction.contracts import (
    CoverageRevision, FixtureRevision, FixtureTimeline, HistoricalMatch, HistorySnapshot,
    Observation, ResultRevision, ShotsRevision, match_identity,
)
from epl_prediction.features import build_feature_snapshot
from epl_prediction.serialization import content_sha256
from fyp_replay_api.freshness import (
    ACCEPTED_REVISION_RULE, ITEM_GROUPS, FreshnessEvidence, FreshnessItemEvidence,
    FreshnessRevision, check_freshness,
)


CUTOFF = datetime(2034, 8, 15, 12, tzinfo=timezone.utc)


@pytest.fixture
def snapshot():
    observed = Observation('synthetic-schedule', 'synthetic-fixture', CUTOFF - timedelta(days=2),
                           CUTOFF - timedelta(days=2))
    fixture = FixtureRevision(match_identity('2034/35', 'a', 'b'), 1, '2034/35', 'a', 'b',
        date(2034, 8, 20), datetime(2034, 8, 20, 12, tzinfo=timezone.utc), 'scheduled',
        'UTC', True, 'synthetic-utc', observed)
    completed = datetime(2034, 8, 10, 18, tzinfo=timezone.utc)
    result = ResultRevision(1, completed.date(), completed, 1, 0,
        Observation('synthetic-results', 'synthetic-score', completed + timedelta(minutes=1),
                    completed + timedelta(minutes=2)))
    shots = ShotsRevision(1, 8, 4, 3, 1,
        Observation('synthetic-shots', 'synthetic-shots', completed + timedelta(minutes=1),
                    completed + timedelta(minutes=2)))
    match = HistoricalMatch(match_identity('2034/35', 'b', 'a'), '2034/35', 'b', 'a',
                            (result,), (shots,))
    coverage = CoverageRevision(1, '2034/35', fixture.match_date, (match.match_id,), True,
        Observation('synthetic-coverage', 'synthetic-inventory', CUTOFF - timedelta(days=1),
                    CUTOFF - timedelta(days=1)))
    history = HistorySnapshot('synthetic-history', ('a', 'b'), (match,), (coverage,))
    return build_feature_snapshot(FixtureTimeline(fixture.fixture_id, (fixture,)), history,
                                  as_of_utc=CUTOFF)


@pytest.fixture
def evidence(snapshot):
    items = []
    for name, group in ITEM_GROUPS.items():
        selected = set(snapshot.selected_revisions)
        revisions = tuple(FreshnessRevision(receipt.reference, receipt.payload_sha256,
            receipt.observation, receipt.observation.usable_at) for receipt in snapshot.audit.receipts
            if receipt.reference in selected and receipt.reference.group == group)
        items.append(FreshnessItemEvidence(name, revisions, True, ACCEPTED_REVISION_RULE))
    return FreshnessEvidence(content_sha256(snapshot), tuple(items))


def change_item(evidence, name, update):
    return replace(evidence, items=tuple(update(item) if item.item == name else item
                                         for item in evidence.items))


def next_revision(revision, *, at=CUTOFF - timedelta(seconds=1), accepted=True):
    receipt = revision.reference.receipt_id + '-new'
    observation = Observation(revision.observation.source_id, receipt, at, at)
    ref = replace(revision.reference, revision=revision.reference.revision + 1, receipt_id=receipt)
    return FreshnessRevision(ref, 'a' * 64, observation, at, accepted)


def test_explicit_applicable_rule_and_complete_current_indexes_pass(snapshot, evidence):
    original = content_sha256(snapshot)
    result = check_freshness(snapshot, evidence)
    assert result.status == 'passed'
    assert result.reason_code == 'FEATURE_FRESHNESS_PASSED'
    assert all(item['revision_status'] == item['policy_status'] == item['status'] == 'passed'
               for item in result.freshness_items.values())
    assert content_sha256(snapshot) == original


def test_matching_versions_do_not_supply_a_missing_rule(snapshot, evidence):
    missing_rules = replace(evidence, items=tuple(replace(item, rule=None) for item in evidence.items))
    result = check_freshness(snapshot, missing_rules)
    assert result.status == 'unknown'
    assert result.reason_code == 'FRESHNESS_RULE_UNVERIFIED'
    assert all(item['revision_status'] == 'passed' and item['policy_status'] == 'unknown'
               for item in result.freshness_items.values())


@pytest.mark.parametrize('item_name', tuple(ITEM_GROUPS))
def test_a_known_accepted_newer_revision_blocks_even_without_a_rule(snapshot, evidence, item_name):
    changed = change_item(evidence, item_name, lambda item: replace(item,
        revisions=(*item.revisions, next_revision(item.revisions[0])), rule=None, complete=False))
    result = check_freshness(snapshot, changed)
    assert result.status == 'blocked'
    assert result.reason_code == 'FRESHNESS_ACCEPTED_REVISION_OUTDATED'
    assert result.freshness_items[item_name]['revision_status'] == 'blocked'
    assert result.freshness_items[item_name]['policy_status'] == 'unknown'


@pytest.mark.parametrize('accepted_at', (CUTOFF, CUTOFF + timedelta(microseconds=1)), ids=('at-cutoff', 'after-cutoff'))
def test_acceptance_cutoff_is_inclusive_and_cannot_be_backdated(snapshot, evidence, accepted_at):
    def updated(item):
        revision = next_revision(item.revisions[0], at=CUTOFF)
        revision = replace(revision, accepted_at_utc=accepted_at)
        return replace(item, revisions=(*item.revisions, revision))

    result = check_freshness(snapshot, change_item(evidence, 'scores', updated))
    assert result.status == ('blocked' if accepted_at == CUTOFF else 'passed')


def test_rejected_and_after_cutoff_revisions_do_not_replace_the_accepted_version(snapshot, evidence):
    def updated(item):
        rejected = next_revision(item.revisions[0], accepted=False)
        later = next_revision(item.revisions[0], at=CUTOFF + timedelta(seconds=1))
        return replace(item, revisions=(*item.revisions, rejected, later))

    assert check_freshness(snapshot, change_item(evidence, 'scores', updated)).status == 'passed'


def test_incomplete_accepted_index_cannot_prove_currency(snapshot, evidence):
    changed = change_item(evidence, 'shots', lambda item: replace(item, revisions=(), complete=False))
    result = check_freshness(snapshot, changed)
    assert result.status == 'unknown'
    assert result.freshness_items['shots']['reason_code'] == 'FRESHNESS_ACCEPTED_REVISIONS_UNVERIFIED'


def test_an_unconfirmed_selected_version_lacks_proof_of_replacement(snapshot, evidence):
    changed = change_item(evidence, 'scores', lambda item: replace(item, revisions=()))
    result = check_freshness(snapshot, changed)
    assert result.status == 'unknown'
    assert result.freshness_items['scores']['reason_code'] == 'FRESHNESS_SELECTED_REVISION_UNACCEPTED'


def test_conflicting_accepted_revisions_cannot_establish_a_replacement(snapshot, evidence):
    changed = change_item(evidence, 'completion_times', lambda item: replace(item,
        revisions=(*item.revisions, replace(item.revisions[0], payload_sha256='b' * 64))))
    result = check_freshness(snapshot, changed)
    assert result.status == 'unknown'
    assert result.reason_code == 'FRESHNESS_REVISION_CONFLICT'


def test_selected_reference_cannot_acquire_a_different_observation(snapshot, evidence):
    def updated(item):
        original = item.revisions[0]
        observation = replace(original.observation,
                              ingested_at=original.observation.ingested_at + timedelta(seconds=1))
        revision = replace(original, observation=observation, accepted_at_utc=observation.usable_at)
        return replace(item, revisions=(revision,))

    result = check_freshness(snapshot, change_item(evidence, 'scores', updated))
    assert result.reason_code == 'FRESHNESS_REVISION_CONFLICT'


def test_invalid_acceptance_timestamp_stays_unverified(snapshot, evidence):
    changed = change_item(evidence, 'scores', lambda item: replace(item,
        revisions=(replace(item.revisions[0], accepted_at_utc=CUTOFF.replace(tzinfo=None)),)))
    result = check_freshness(snapshot, changed)
    assert result.status == 'unknown'
    assert result.freshness_items['scores']['reason_code'] == 'FRESHNESS_EVIDENCE_INVALID'


def test_snapshot_binding_and_unavailable_evidence_are_distinct(snapshot, evidence):
    assert check_freshness(snapshot, replace(evidence, snapshot_sha256='0' * 64)).reason_code == 'FRESHNESS_EVIDENCE_BINDING_MISMATCH'
    assert check_freshness(snapshot, None).status == 'unknown'


def test_an_explicit_block_wins_over_other_unknown_items(snapshot, evidence):
    unknown = change_item(evidence, 'target_fixture', lambda item: replace(item, rule=None))
    blocked = change_item(unknown, 'shots', lambda item: replace(item,
        revisions=(*item.revisions, next_revision(item.revisions[0]))))
    assert check_freshness(snapshot, blocked).status == 'blocked'


def test_source_revision_order_is_used_instead_of_receipt_order(snapshot, evidence):
    def updated(item):
        newest = next_revision(item.revisions[0], at=CUTOFF - timedelta(days=1))
        rereceived_old = replace(item.revisions[0], accepted_at_utc=CUTOFF)
        return replace(item, revisions=(newest, rereceived_old))

    result = check_freshness(snapshot, change_item(evidence, 'scores', updated))
    assert result.reason_code == 'FRESHNESS_ACCEPTED_REVISION_OUTDATED'
