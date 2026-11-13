"""Prospective input declarations/checks only; no routes, acquisition or execution.

Reuse epl_prediction's immutable FeatureSnapshot and receipt validator. The caller
supplies the installed domain package, trusted target/configuration and server
clock. Nothing discovers a checkout, dataset, provider, model or database here.
"""
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Callable, Literal

from epl_prediction.contracts import FeatureSnapshot, FixtureRevision
from epl_prediction.errors import PredictionError, require
from epl_prediction.prospective_contracts import (
    EVIDENCE_MODES, InputStatus, _digest, _text, validate_snapshot,
)
from epl_prediction.serialization import content_sha256


def _aware_utc(value: datetime, code: str) -> datetime:
    """Capture one offset; normalize aware boundary times to existing UTC form.

    The inner domain snapshot retains its existing zero-offset-only contract.
    Naive datetimes never acquire an assumed timezone.
    """
    try:
        require(type(value) is datetime and value.tzinfo is not None, code)
        offset = value.utcoffset()
        require(offset is not None, code)
        return (value.replace(tzinfo=None, fold=0) - offset).replace(tzinfo=timezone.utc)
    except (TypeError, ValueError, OverflowError):
        raise PredictionError(code) from None


@dataclass(frozen=True)
class InputSnapshotDeclaration:
    """Metadata around the SAME snapshot consumed by existing PredictionRequest.

    dataset/configuration identities are declarations, not discovered resources.
    Missing metadata remains None. Retrieval is informational, never availability.
    The inner snapshot owns schema_version/policy_version and the ordered values.
    """
    feature_snapshot_id: str
    feature_snapshot_sha256: str
    snapshot: FeatureSnapshot
    dataset_version: str | None = None
    configuration_version: str | None = None
    built_at_utc: datetime | None = None
    retrieved_at_utc: datetime | None = None
    evidence_mode: str = 'prospective_unverified'

    def __post_init__(self):
        _text(self.feature_snapshot_id, 'INVALID_INPUT_SNAPSHOT_DECLARATION')
        _digest(self.feature_snapshot_sha256, 'INVALID_INPUT_SNAPSHOT_DECLARATION')
        require(type(self.snapshot) is FeatureSnapshot and self.evidence_mode in EVIDENCE_MODES,
                'INVALID_INPUT_SNAPSHOT_DECLARATION')
        for name in ('dataset_version', 'configuration_version'):
            if getattr(self, name) is not None:
                _text(getattr(self, name), 'INVALID_INPUT_CONFIGURATION')
        for name in ('built_at_utc', 'retrieved_at_utc'):
            if getattr(self, name) is not None:
                object.__setattr__(self, name, _aware_utc(getattr(self, name), 'INVALID_INPUT_TIMESTAMP'))


@dataclass(frozen=True)
class InputSnapshotExpectation:
    """Trusted server target; no provider/legacy identity linkage is inferred."""
    fixture: FixtureRevision
    dataset_version: str
    configuration_version: str

    def __post_init__(self):
        require(type(self.fixture) is FixtureRevision, 'INVALID_INPUT_EXPECTATION')
        # Validate fresh copies, preserving the caller's object graph.
        require(replace(self.fixture, observation=replace(self.fixture.observation)) == self.fixture,
                'INVALID_INPUT_EXPECTATION')
        for value in (self.dataset_version, self.configuration_version):
            _text(value, 'INVALID_INPUT_EXPECTATION')


Reason = Literal[
    'SNAPSHOT_CONTRACT_VALID', 'INVALID_SNAPSHOT', 'SNAPSHOT_BINDING_MISMATCH',
    'TARGET_FIXTURE_MATCHED', 'TARGET_FIXTURE_MISMATCH',
    'INPUT_CONFIGURATION_MATCHED', 'INPUT_CONFIGURATION_UNVERIFIED', 'INPUT_CONFIGURATION_MISMATCH',
    'INPUT_AVAILABLE_BY_CUTOFF', 'INPUT_AVAILABILITY_UNVERIFIED',
    'INPUT_AVAILABLE_AFTER_CUTOFF', 'INPUT_RECEIPT_CONFLICT',
    'INPUT_TIME_ORDER_VALID', 'INPUT_TIME_UNVERIFIED', 'INPUT_CUTOFF_AFTER_CHECK',
    'SNAPSHOT_BUILD_TIME_UNVERIFIED', 'SNAPSHOT_BUILT_BEFORE_CUTOFF', 'SNAPSHOT_BUILT_AFTER_CHECK',
    'RETRIEVED_AFTER_BUILD', 'RETRIEVAL_TIME_RECORDED', 'RETRIEVAL_TIME_UNVERIFIED',
    'RETRIEVAL_AFTER_CHECK', 'KICKOFF_UNCONFIRMED', 'KICKOFF_NOT_FUTURE',
    'FIXTURE_NOT_PREDICTABLE', 'INVALID_CLOCK', 'SERVER_CLOCK_UNAVAILABLE', 'INVALID_CHECK_TIME',
    'FEATURE_FRESHNESS_UNVERIFIED', 'SOURCE_AUTHENTICATION_UNVERIFIED',
]


@dataclass(frozen=True)
class InputCheck:
    status: Literal['passed', 'blocked', 'unknown']
    reason_code: Reason


@dataclass(frozen=True)
class InputSnapshotChecks:
    checked_at_utc: datetime | None
    contract: InputCheck
    fixture_association: InputCheck
    configuration_association: InputCheck
    input_availability: InputCheck
    time_order: InputCheck
    retrieval_time: InputCheck
    input_status: InputStatus | None
    # These independent unknowns cannot be promoted by successful time checks.
    freshness: InputCheck = field(init=False, default=InputCheck('unknown', 'FEATURE_FRESHNESS_UNVERIFIED'))
    source_authentication: InputCheck = field(init=False, default=InputCheck('unknown', 'SOURCE_AUTHENTICATION_UNVERIFIED'))
    predictions_available: Literal[False] = field(init=False, default=False)


def _contract(declaration):
    try:
        status = validate_snapshot(declaration.snapshot)
        if content_sha256(declaration.snapshot) != declaration.feature_snapshot_sha256:
            return InputCheck('blocked', 'SNAPSHOT_BINDING_MISMATCH'), None
        return InputCheck('passed', 'SNAPSHOT_CONTRACT_VALID'), status
    except PredictionError:
        return InputCheck('blocked', 'INVALID_SNAPSHOT'), None


def _availability(snapshot, contract):
    if contract.status == 'passed':
        # Existing validator established unique selected receipts usable <= cutoff.
        return InputCheck('passed', 'INPUT_AVAILABLE_BY_CUTOFF')
    try:
        if not snapshot.selected_revisions or not snapshot.audit.receipts:
            return InputCheck('unknown', 'INPUT_AVAILABILITY_UNVERIFIED')
        for ref in snapshot.selected_revisions:
            matches = tuple(r for r in snapshot.audit.receipts if r.reference == ref)
            if not matches:
                return InputCheck('unknown', 'INPUT_AVAILABILITY_UNVERIFIED')
            if len(matches) != 1:
                return InputCheck('blocked', 'INPUT_RECEIPT_CONFLICT')
            if matches[0].observation.usable_at > snapshot.information_cutoff_utc:
                return InputCheck('blocked', 'INPUT_AVAILABLE_AFTER_CUTOFF')
    except (AttributeError, TypeError, ValueError, OverflowError):
        pass
    return InputCheck('unknown', 'INPUT_AVAILABILITY_UNVERIFIED')


def _configuration(declaration, expected):
    if declaration.dataset_version is None or declaration.configuration_version is None:
        return InputCheck('unknown', 'INPUT_CONFIGURATION_UNVERIFIED')
    matched = (declaration.dataset_version, declaration.configuration_version) == (
        expected.dataset_version, expected.configuration_version)
    return InputCheck('passed' if matched else 'blocked',
                      'INPUT_CONFIGURATION_MATCHED' if matched else 'INPUT_CONFIGURATION_MISMATCH')


def _fixture(snapshot, expected):
    try:
        actual, target = snapshot.fixture, expected.fixture
        matched = (snapshot.fixture_id, snapshot.fixture_revision, snapshot.history_date_exclusive,
                   actual.structured_identity, actual.kickoff_at_utc) == (
            target.fixture_id, target.revision, target.match_date,
            target.structured_identity, target.kickoff_at_utc)
    except (AttributeError, TypeError, ValueError):
        matched = False
    return InputCheck('passed' if matched else 'blocked',
                      'TARGET_FIXTURE_MATCHED' if matched else 'TARGET_FIXTURE_MISMATCH')


def _timing(declaration, expected, now, clock_issue):
    if clock_issue is not None:
        return clock_issue
    fixture = expected.fixture
    if fixture.kickoff_at_utc is None or not fixture.timezone_verified:
        return InputCheck('unknown', 'KICKOFF_UNCONFIRMED')
    if fixture.status != 'scheduled':
        return InputCheck('blocked', 'FIXTURE_NOT_PREDICTABLE')
    kickoff = _aware_utc(fixture.kickoff_at_utc, 'INVALID_INPUT_TIMESTAMP')
    if now >= kickoff:
        return InputCheck('blocked', 'KICKOFF_NOT_FUTURE')
    try:
        cutoff = _aware_utc(declaration.snapshot.information_cutoff_utc, 'INVALID_INPUT_TIMESTAMP')
    except PredictionError:
        return InputCheck('unknown', 'INPUT_TIME_UNVERIFIED')
    if cutoff > now:
        return InputCheck('blocked', 'INPUT_CUTOFF_AFTER_CHECK')
    built = declaration.built_at_utc
    if built is None:
        return InputCheck('unknown', 'SNAPSHOT_BUILD_TIME_UNVERIFIED')
    if built < cutoff:
        return InputCheck('blocked', 'SNAPSHOT_BUILT_BEFORE_CUTOFF')
    if built > now:
        return InputCheck('blocked', 'SNAPSHOT_BUILT_AFTER_CHECK')
    if declaration.retrieved_at_utc is not None and declaration.retrieved_at_utc > built:
        return InputCheck('blocked', 'RETRIEVED_AFTER_BUILD')
    return InputCheck('passed', 'INPUT_TIME_ORDER_VALID')


def check_input_snapshot(declaration: InputSnapshotDeclaration, expected: InputSnapshotExpectation,
                         *, clock: Callable[[], datetime]) -> InputSnapshotChecks:
    """Read the injected SERVER clock once; no overall prediction-readiness result.

    Availability <= cutoff is delegated to validate_snapshot. Additional ordering:
    cutoff <= built <= checked < confirmed kickoff; retrieval <= built if supplied.
    A prospective check never validates/rejects the historical replay DTOs.
    """
    require(type(declaration) is InputSnapshotDeclaration and type(expected) is InputSnapshotExpectation,
            'INVALID_INPUT_SNAPSHOT_DECLARATION')
    now, issue = None, None
    if not callable(clock):
        issue = InputCheck('blocked', 'INVALID_CLOCK')
    else:
        try:
            measured = clock()
        except Exception:
            issue = InputCheck('unknown', 'SERVER_CLOCK_UNAVAILABLE')
        else:
            try:
                now = _aware_utc(measured, 'INVALID_CHECK_TIME')
            except PredictionError:
                issue = InputCheck('blocked', 'INVALID_CHECK_TIME')
    contract, status = _contract(declaration)
    if declaration.retrieved_at_utc is None:
        retrieval = InputCheck('unknown', 'RETRIEVAL_TIME_UNVERIFIED')
    elif now is None:
        retrieval = issue
    elif declaration.retrieved_at_utc > now:
        retrieval = InputCheck('blocked', 'RETRIEVAL_AFTER_CHECK')
    else:
        retrieval = InputCheck('passed', 'RETRIEVAL_TIME_RECORDED')
    return InputSnapshotChecks(now, contract, _fixture(declaration.snapshot, expected),
        _configuration(declaration, expected), _availability(declaration.snapshot, contract),
        _timing(declaration, expected, now, issue), retrieval, status)
