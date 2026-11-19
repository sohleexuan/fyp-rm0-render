"""Compare snapshot revisions with supplied accepted evidence at the same cutoff."""
from dataclasses import dataclass, replace
from datetime import datetime

from epl_prediction.availability import latest
from epl_prediction.contracts import FeatureError, FeatureSnapshot, Observation, RevisionRef, instant
from epl_prediction.errors import PredictionError
from epl_prediction.prospective_contracts import _validate_ref, validate_snapshot
from epl_prediction.serialization import content_sha256


ITEM_GROUPS = {
    'target_fixture': 'fixture',
    'history_inventory': 'coverage',
    'scores': 'result',
    'shots': 'shots',
    'completion_times': 'result',
}
ACCEPTED_REVISION_RULE = 'latest-accepted-revision-at-cutoff-v1'


@dataclass(frozen=True)
class FreshnessRevision:
    reference: RevisionRef
    payload_sha256: str
    observation: Observation
    accepted_at_utc: datetime
    accepted: bool = True
    withdrawn: bool = False

    @property
    def revision(self):
        return self.reference.revision


@dataclass(frozen=True)
class FreshnessItemEvidence:
    item: str
    revisions: tuple[FreshnessRevision, ...]
    complete: bool = False
    rule: str | None = None
    incomplete_reason: str = 'FRESHNESS_ACCEPTED_REVISIONS_UNVERIFIED'
    policy_reason: str = 'FRESHNESS_RULE_UNVERIFIED'


@dataclass(frozen=True)
class FreshnessEvidence:
    snapshot_sha256: str
    items: tuple[FreshnessItemEvidence, ...]


@dataclass(frozen=True)
class FreshnessResult:
    status: str
    reason_code: str
    freshness_items: dict[str, dict[str, str]]


def _item(revision_status, revision_reason, rule, policy_reason='FRESHNESS_RULE_UNVERIFIED'):
    policy_status = 'passed' if rule == ACCEPTED_REVISION_RULE else 'unknown'
    if policy_status == 'passed':
        policy_reason = 'FRESHNESS_RULE_APPLICABLE'
    status = revision_status if revision_status != 'passed' else policy_status
    reason = revision_reason if revision_status != 'passed' else (
        'FRESHNESS_ITEM_PASSED' if policy_status == 'passed' else policy_reason)
    return dict(status=status, reason_code=reason, revision_status=revision_status,
                revision_reason_code=revision_reason, policy_status=policy_status,
                policy_reason_code=policy_reason)


def _result(items):
    blocked = next((item for item in items.values() if item['status'] == 'blocked'), None)
    if blocked is not None:
        return FreshnessResult('blocked', blocked['reason_code'], items)
    unknown = next((item for item in items.values() if item['status'] == 'unknown'), None)
    if unknown is not None:
        return FreshnessResult('unknown', unknown['reason_code'], items)
    return FreshnessResult('passed', 'FEATURE_FRESHNESS_PASSED', items)


def _all_items(status, reason):
    return _result({name: _item(status, reason, None) for name in ITEM_GROUPS})


def _eligible_revisions(item, group, cutoff):
    if type(item.revisions) is not tuple or type(item.complete) is not bool:
        raise ValueError('INVALID_FRESHNESS_INDEX')
    eligible = []
    for value in item.revisions:
        if (type(value) is not FreshnessRevision or type(value.accepted) is not bool
                or type(value.withdrawn) is not bool):
            raise ValueError('INVALID_FRESHNESS_REVISION')
        if not value.accepted or instant(value.accepted_at_utc) > cutoff:
            continue
        if (type(value.reference) is not RevisionRef or value.reference.group != group
                or type(value.observation) is not Observation
                or value.reference.source_id != value.observation.source_id
                or value.reference.receipt_id != value.observation.receipt_id
                or type(value.payload_sha256) is not str or len(value.payload_sha256) != 64
                or any(character not in '0123456789abcdef' for character in value.payload_sha256)):
            raise ValueError('INVALID_FRESHNESS_REVISION')
        _validate_ref(value.reference)
        if replace(value.observation) != value.observation:
            raise ValueError('INVALID_FRESHNESS_OBSERVATION')
        accepted_at = instant(value.accepted_at_utc)
        if accepted_at < value.observation.usable_at:
            raise ValueError('INVALID_FRESHNESS_ACCEPTANCE_TIME')
        eligible.append(value)
    return tuple(eligible)


def _compare_item(snapshot, item):
    def result(status, reason):
        return _item(status, reason, item.rule, item.policy_reason)

    group = ITEM_GROUPS[item.item]
    selected = {reference.entity_id: reference for reference in snapshot.selected_revisions
                if reference.group == group}
    receipts = {receipt.reference: receipt for receipt in snapshot.audit.receipts}
    try:
        eligible = _eligible_revisions(item, group, snapshot.information_cutoff_utc)
    except FeatureError as error:
        raise ValueError('INVALID_FRESHNESS_REVISION') from error
    by_entity = {}
    for revision in eligible:
        by_entity.setdefault(revision.reference.entity_id, []).append(revision)
    unresolved_reason = None
    missing_revision = ('FRESHNESS_SELECTED_REVISION_UNACCEPTED' if item.complete
                        else item.incomplete_reason)
    for entity in sorted(set(selected) | by_entity.keys()):
        try:
            chosen = latest(by_entity.get(entity, ()), snapshot.information_cutoff_utc)
        except FeatureError:
            unresolved_reason = 'FRESHNESS_REVISION_CONFLICT'
            continue
        selected_ref = selected.get(entity)
        if chosen is None:
            unresolved_reason = missing_revision
            continue
        if selected_ref is None:
            return result('blocked', 'FRESHNESS_ACCEPTED_REVISION_OUTDATED')
        if (chosen.reference.source_id != selected_ref.source_id
                or chosen.reference.structured_identity != selected_ref.structured_identity):
            unresolved_reason = 'FRESHNESS_REVISION_CONFLICT'
            continue
        if chosen.reference.revision > selected_ref.revision:
            return result('blocked', 'FRESHNESS_ACCEPTED_REVISION_WITHDRAWN' if chosen.withdrawn
                          else 'FRESHNESS_ACCEPTED_REVISION_OUTDATED')
        if chosen.reference.revision < selected_ref.revision:
            unresolved_reason = missing_revision
            continue
        if chosen.reference != selected_ref:
            unresolved_reason = 'FRESHNESS_REVISION_CONFLICT'
            continue
        receipt = receipts[selected_ref]
        if (chosen.payload_sha256 != receipt.payload_sha256
                or chosen.observation != receipt.observation):
            unresolved_reason = 'FRESHNESS_REVISION_CONFLICT'
    if unresolved_reason is not None:
        return result('unknown', unresolved_reason)
    if not item.complete or (not selected and group != 'shots'):
        return result('unknown', item.incomplete_reason)
    return result('passed', 'FRESHNESS_REVISIONS_CURRENT')


def check_freshness(snapshot, evidence):
    """Evaluate source revision currency and declared rule applicability separately.

    Supplied indexes describe accepted revisions in each item's exact scope.
    Availability and acceptance must both precede the snapshot cutoff. A later
    accepted change is retained by the caller and cannot rewrite that boundary.
    """
    if type(snapshot) is not FeatureSnapshot:
        return _all_items('unknown', 'FRESHNESS_INPUT_UNAVAILABLE')
    try:
        validate_snapshot(snapshot)
    except (FeatureError, PredictionError, TypeError, ValueError):
        return _all_items('unknown', 'FRESHNESS_INPUT_INVALID')
    if evidence is None:
        return _all_items('unknown', 'FRESHNESS_ACCEPTED_REVISIONS_UNVERIFIED')
    if type(evidence) is not FreshnessEvidence or type(evidence.items) is not tuple:
        return _all_items('unknown', 'FRESHNESS_EVIDENCE_INVALID')
    if evidence.snapshot_sha256 != content_sha256(snapshot):
        return _all_items('unknown', 'FRESHNESS_EVIDENCE_BINDING_MISMATCH')
    if (any(type(item) is not FreshnessItemEvidence or item.item not in ITEM_GROUPS for item in evidence.items)
            or len({item.item for item in evidence.items}) != len(evidence.items)):
        return _all_items('unknown', 'FRESHNESS_EVIDENCE_INVALID')
    indexed = {item.item: item for item in evidence.items}
    results = {}
    for name in ITEM_GROUPS:
        item = indexed.get(name)
        if item is None:
            results[name] = _item('unknown', 'FRESHNESS_ACCEPTED_REVISIONS_UNVERIFIED', None)
            continue
        try:
            results[name] = _compare_item(snapshot, item)
        except FeatureError:
            results[name] = _item('unknown', 'FRESHNESS_REVISION_CONFLICT', item.rule)
        except (KeyError, TypeError, ValueError, AttributeError):
            results[name] = _item('unknown', 'FRESHNESS_EVIDENCE_INVALID', item.rule)
    return _result(results)
