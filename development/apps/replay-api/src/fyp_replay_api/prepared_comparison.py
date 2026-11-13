"""Projection of an already-held preparation candidate. No resource/runtime I/O."""
from datetime import date,datetime
import math
from typing import Literal

from .upcoming import DTO,UpcomingFixture


class PreparedInput(DTO):
    schema_version: Literal['prepared-comparison-input-v1']='prepared-comparison-input-v1'
    selection: UpcomingFixture
    feature_snapshot_id: str
    feature_snapshot_sha256: str
    fixture_id: str
    fixture_revision: int
    match_date: date
    dataset_version: str
    configuration_version: str
    information_cutoff_utc: datetime
    built_at_utc: datetime|None
    retrieved_at_utc: datetime|None
    feature_names: list[str]
    feature_values: list[float|int|None]
    missing_features: list[str]
    evidence_mode: Literal['synthetic_test','prospective_unverified']
    strict_snapshot_passed: Literal[False]=False
    predictions_available: Literal[False]=False
    publishable: Literal[False]=False


def project_prepared_input(fixture,evidence,checked_at):
    # Reuse the existing immutable declaration and serialization. This validates
    # display bindings only; it never changes the original receipt checks.
    from .input_snapshot_contract import InputSnapshotDeclaration,InputSnapshotExpectation,_aware_utc
    from epl_prediction.prospective_contracts import SNAPSHOT_FEATURES,FEATURE_SCHEMA,FEATURE_POLICY
    from epl_prediction.serialization import content_sha256
    declaration,expected=evidence.declaration,evidence.expectation
    if type(declaration)is not InputSnapshotDeclaration or type(expected)is not InputSnapshotExpectation:raise ValueError()
    snapshot=declaration.snapshot;target=expected.fixture
    if (evidence.provider_match_id,evidence.provider_season_id)!=(fixture.provider_match_id,fixture.season_id):raise ValueError()
    if (target.season,target.home_team_id,target.away_team_id,target.kickoff_at_utc)!=(fixture.season_label,fixture.home_team.canonical_team_id,fixture.away_team.canonical_team_id,fixture.kickoff_at_utc):raise ValueError()
    if target.status!='scheduled' or not target.timezone_verified or fixture.kickoff_at_utc is None or target.match_date!=fixture.kickoff_at_utc.date():raise ValueError()
    if snapshot.fixture!=target or snapshot.fixture_id!=target.fixture_id or type(snapshot.fixture_revision)is not int or snapshot.fixture_revision!=target.revision or snapshot.history_date_exclusive!=target.match_date:raise ValueError()
    if (snapshot.schema_version,snapshot.policy_version)!=(FEATURE_SCHEMA,FEATURE_POLICY):raise ValueError()
    if snapshot.feature_names!=SNAPSHOT_FEATURES or len(snapshot.feature_values)!=27 or any(v is not None and (type(v)not in (float,int) or not math.isfinite(v)) for v in snapshot.feature_values):raise ValueError()
    if declaration.feature_snapshot_sha256!=content_sha256(snapshot):raise ValueError()
    if not declaration.feature_snapshot_id or not declaration.dataset_version or not declaration.configuration_version:raise ValueError()
    if (declaration.dataset_version,declaration.configuration_version)!=(expected.dataset_version,expected.configuration_version):raise ValueError()
    now=_aware_utc(checked_at,'INVALID_CHECK_TIME');cutoff=_aware_utc(snapshot.information_cutoff_utc,'INVALID_INPUT_TIMESTAMP')
    if not fixture.condition_checks.all_passed or fixture.kickoff_at_utc is None or not cutoff<=now<fixture.kickoff_at_utc:raise ValueError()
    built,retrieved=declaration.built_at_utc,declaration.retrieved_at_utc
    if built is not None and not cutoff<=built<=now:raise ValueError()
    if retrieved is not None and (retrieved>now or built is not None and retrieved>built):raise ValueError()
    local=evidence.local_data
    if local is not None:
        if not local.candidate_built or (local.dataset_version,local.configuration_version,local.input_cutoff_utc,local.built_at_utc)!=(declaration.dataset_version,declaration.configuration_version,cutoff,built):raise ValueError()
        if local.provider_observed is not None and (not local.provider_observed.checks.get('binding') or local.provider_observed.snapshot_sha256!=declaration.feature_snapshot_sha256):raise ValueError()
    return PreparedInput(selection=fixture,feature_snapshot_id=declaration.feature_snapshot_id,
        feature_snapshot_sha256=declaration.feature_snapshot_sha256,fixture_id=snapshot.fixture_id,
        fixture_revision=snapshot.fixture_revision,match_date=snapshot.history_date_exclusive,
        dataset_version=declaration.dataset_version,configuration_version=declaration.configuration_version,
        information_cutoff_utc=cutoff,built_at_utc=built,retrieved_at_utc=retrieved,
        feature_names=list(snapshot.feature_names),feature_values=list(snapshot.feature_values),
        missing_features=[n for n,v in zip(snapshot.feature_names,snapshot.feature_values,strict=True) if v is None],
        evidence_mode=declaration.evidence_mode)
