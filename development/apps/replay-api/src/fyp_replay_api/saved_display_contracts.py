"""Strict saved display DTOs; retained evidence is never executed."""
from datetime import date, datetime, timedelta
import math
import re
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, StrictFloat, StrictInt, field_validator, model_validator

from .saved_catalog_contracts import CATALOG_LIMITATIONS, CORE_NAMES, CS_NAMES, HISTORICAL_NAMES, HISTORICAL_REPLAY_LABEL, ROLE_IDS

SYNTHETIC_NOTICE = "Synthetic saved-catalog fixture; no real evidence"
ACCEPTED_CATALOG_ID = "cca1f8a9-9e27-4c7d-8d68-a312a79662c7"
Number = StrictFloat | StrictInt
EvidenceMode = Literal["development_validation", "synthetic_validation"]
ROLES = tuple(ROLE_IDS)
COMPONENT_IDS = tuple(ROLE_IDS.values())


def _uuid(value):
    if type(value) is not str or str(UUID(value)) != value:
        raise ValueError("Canonical UUID required")
    return value


def _digest(value):
    if type(value) is not str or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise ValueError("SHA-256 required")
    return value


def _day(value):
    if type(value) is not str or date.fromisoformat(value).isoformat() != value:
        raise ValueError("Source-calendar date required")
    return value


def _instant(value):
    if type(value) is not str or re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|\+00:00)", value) is None:
        raise ValueError("Administrative UTC instant required")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise ValueError("Administrative UTC instant required")
    return value


UuidText = Annotated[str, AfterValidator(_uuid)]
Digest = Annotated[str, AfterValidator(_digest)]
Day = Annotated[str, AfterValidator(_day)]
Instant = Annotated[str, AfterValidator(_instant)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, allow_inf_nan=False, revalidate_instances="always")


class Administration(StrictModel):
    imported_at_utc: Instant


class Envelope(StrictModel):
    catalog_id: UuidText
    catalog_revision: UuidText
    evidence_mode: EvidenceMode
    final_test_authorized: Literal[False]
    synthetic_authored: bool
    evidence_label: str
    administration: Administration

    @field_validator("final_test_authorized", mode="before")
    @classmethod
    def false_only(cls, value):
        if value is not False:
            raise ValueError("Final-test authority forbidden")
        return value

    @model_validator(mode="after")
    def context(self):
        synthetic = self.evidence_mode == "synthetic_validation"
        if self.catalog_id != self.catalog_revision or self.synthetic_authored is not synthetic:
            raise ValueError("Saved publication context mismatch")
        if synthetic and self.catalog_id==ACCEPTED_CATALOG_ID or not synthetic and self.catalog_id!=ACCEPTED_CATALOG_ID:
            raise ValueError("Production versus fictional publication mismatch")
        if self.evidence_label != (SYNTHETIC_NOTICE if synthetic else HISTORICAL_REPLAY_LABEL):
            raise ValueError("Truthful saved evidence label required")
        return self


class ResourceEnvelope(Envelope):
    original_projection_sha256: Digest


class Identity(StrictModel):
    competition: Literal["EPL"]
    season: str
    home_team_id: str
    away_team_id: str

    @model_validator(mode="after")
    def identity(self):
        if re.fullmatch(r"[0-9]{4}/[0-9]{2}", self.season) is None or int(self.season[5:]) != (int(self.season[:4])+1)%100:
            raise ValueError("Season invalid")
        if self.home_team_id == self.away_team_id or any(re.fullmatch(r"[A-Za-z0-9_-]+", item) is None for item in (self.home_team_id,self.away_team_id)):
            raise ValueError("Team identity invalid")
        return self


class SavedFixtureSummary(StrictModel):
    fixture_key: UuidText
    replay_record_id: UuidText
    input_snapshot_id: UuidText
    model_version_id: UuidText
    identity: Identity
    legacy_fixture_id: str
    home_team_name: str
    away_team_name: str
    match_date: Day
    kickoff_at_utc: None
    time_precision: Literal["source_date_only", "time_present_timezone_unverified"]
    evidence_mode: EvidenceMode
    saved_prediction_available: Literal[True]
    retained_inputs_available: Literal[True]
    actual_result_available: Literal[True]

    @field_validator("saved_prediction_available", "retained_inputs_available", "actual_result_available", mode="before")
    @classmethod
    def retained(cls, value):
        if value is not True:
            raise ValueError("Complete saved publication required")
        return value


class TeamFacet(StrictModel):
    team_id: str
    name: str


class Facets(StrictModel):
    seasons: tuple[str, ...]
    teams: tuple[TeamFacet, ...]

    @model_validator(mode="after")
    def unique(self):
        if len(self.seasons)!=len(set(self.seasons)) or len(self.teams)!=len({item.team_id for item in self.teams}):
            raise ValueError("Duplicate facet")
        return self


class SavedCatalogResponse(Envelope):
    schema_version: Literal["saved-replay-catalog-v1"]
    manifest_sha256: Digest
    items: tuple[SavedFixtureSummary, ...]
    next_cursor: str | None
    total: StrictInt
    facets: Facets

    @model_validator(mode="after")
    def page(self):
        if self.total < len(self.items) or self.total < 0 or len(self.items)>100 or len({item.fixture_key for item in self.items}) != len(self.items):
            raise ValueError("Invalid saved page")
        if any(item.evidence_mode != self.evidence_mode for item in self.items):
            raise ValueError("Fixture evidence mode mismatch")
        return self


class Source(StrictModel):
    bundle_id: str
    component_ids: tuple[str, ...]
    kind: Literal["selected_classifier_role", "poisson_derived"]
    calibration: Literal["none", "sigmoid"]

    @model_validator(mode="after")
    def unique(self):
        if not self.bundle_id.strip() or not self.component_ids or len(set(self.component_ids))!=len(self.component_ids):
            raise ValueError("Market source invalid")
        return self


def _probabilities(values):
    if any(type(value) not in (int,float) or not math.isfinite(value) or not 0<=value<=1 for value in values) or not math.isclose(math.fsum(values),1,rel_tol=0,abs_tol=1e-12):
        raise ValueError("Saved probability vector invalid")


class Wdl(StrictModel):
    labels: tuple[Literal["H"],Literal["D"],Literal["A"]]
    probabilities: tuple[Number,Number,Number]
    source: Source
    predicted_label: Literal["H","D","A"]

    @model_validator(mode="after")
    def market(self):
        _probabilities(self.probabilities)
        expected=COMPONENT_IDS[3:] if self.source.kind=="poisson_derived" else COMPONENT_IDS[:1]
        if self.source.component_ids!=expected or self.source.calibration!="none":
            raise ValueError("Saved WDL attribution invalid")
        if self.predicted_label!=self.labels[max(range(3),key=lambda index:self.probabilities[index])]:
            raise ValueError("Saved display label invalid")
        return self


class Ou(StrictModel):
    labels: tuple[Literal["Under"],Literal["Over"]]
    probabilities: tuple[Number,Number]
    source: Source
    predicted_label: Literal["Under","Over"]
    line: Literal[2.5]
    classification_threshold: Literal[0.5]

    @model_validator(mode="after")
    def market(self):
        _probabilities(self.probabilities)
        goals=self.source.kind=="poisson_derived"
        if self.source.component_ids!=(COMPONENT_IDS[3:] if goals else COMPONENT_IDS[1:3]) or self.source.calibration!=("none" if goals else "sigmoid"):
            raise ValueError("Saved OU attribution invalid")
        if self.predicted_label!=("Over" if self.probabilities[1]>=.5 else "Under"):
            raise ValueError("Saved display label invalid")
        return self


class Scoreline(StrictModel):
    home_goals: StrictInt
    away_goals: StrictInt
    probability: Number

    @model_validator(mode="after")
    def score(self):
        if min(self.home_goals,self.away_goals)<0 or not 0<=self.probability<=1:
            raise ValueError("Saved scoreline invalid")
        return self


class Poisson(StrictModel):
    source: Source
    expected_home_goals: Number
    expected_away_goals: Number
    K: StrictInt
    tail_mass: Number
    top_scorelines: tuple[Scoreline,...]
    wdl: Wdl
    ou: Ou

    @model_validator(mode="after")
    def structure(self):
        if self.source.kind!="poisson_derived" or self.source!=self.wdl.source or self.source!=self.ou.source:
            raise ValueError("Saved Poisson attribution invalid")
        if min(self.expected_home_goals,self.expected_away_goals)<=0 or not 10<=self.K<=100 or not 0<=self.tail_mass<=1e-10:
            raise ValueError("Saved Poisson metadata invalid")
        if len(self.top_scorelines)!=5 or len({(item.home_goals,item.away_goals) for item in self.top_scorelines})!=5 or any(max(item.home_goals,item.away_goals)>self.K for item in self.top_scorelines):
            raise ValueError("Saved scoreline coverage invalid")
        return self


class TimeMetadata(StrictModel):
    match_date: Day
    history_date_exclusive: Day
    availability_basis: Literal["historical_reconstruction_unverified_receipts"]
    information_cutoff_utc: None
    generated_at_utc: None
    original_stored_at_utc: None
    fixture_revision_id: None
    kickoff_at_utc: None
    imported_at_utc: None

    @model_validator(mode="after")
    def boundary(self):
        if self.match_date!=self.history_date_exclusive:
            raise ValueError("Historical calendar boundary invalid")
        return self


class SavedReplayResponse(ResourceEnvelope):
    schema_version: Literal["saved-replay-record-v1"]
    fixture_key: UuidText
    replay_record_id: UuidText
    model_version_id: UuidText
    input_snapshot_id: UuidText
    mode: Literal["historical_replay"]
    comparison: Literal["combined"]
    availability: Literal["available"]
    reason_code: None
    content_sha256: Digest
    time: TimeMetadata
    wdl: Wdl
    ou: Ou
    poisson: Poisson
    warnings: tuple[Literal["HISTORICAL_RECEIPTS_NOT_VERIFIED"],Literal["NOT_FINAL_TEST_PERFORMANCE"]]

    @model_validator(mode="after")
    def classifier(self):
        if self.wdl.source.kind!="selected_classifier_role" or self.ou.source.kind!="selected_classifier_role" or len({self.wdl.source.bundle_id,self.ou.source.bundle_id,self.poisson.source.bundle_id})!=1:
            raise ValueError("Classifier versus Poisson attribution invalid")
        return self


class Feature(StrictModel):
    name: str
    value: Number | None
    missing: bool
    unit: str
    display_label: str
    used_by_component_ids: tuple[str,...]

    @model_validator(mode="after")
    def missing_value(self):
        if self.missing is not (self.value is None):
            raise ValueError("Retained feature missingness invalid")
        unit="days" if "rest_days" in self.name else "goals" if "goals_" in self.name else "shots" if "shots" in self.name else "points_per_game"
        if self.unit!=unit or self.display_label!=self.name.replace("_"," "):
            raise ValueError("Authored feature definition invalid")
        return self


class ReferenceQuality(StrictModel):
    home_general_history_count: StrictInt
    away_general_history_count: StrictInt
    home_venue_history_count: StrictInt
    away_venue_history_count: StrictInt
    home_opponent_history_count: StrictInt
    away_opponent_history_count: StrictInt
    home_season_history_count: StrictInt
    away_season_history_count: StrictInt
    home_max_history_date: Day | None
    away_max_history_date: Day | None
    core_feature_missing_count: StrictInt
    experimental_feature_missing_count: StrictInt
    feature_missing_count: StrictInt
    core_ready: bool

    @model_validator(mode="after")
    def quality(self):
        if any(value<0 for name,value in self.__dict__.items() if name.endswith("_count")) or self.feature_missing_count!=self.core_feature_missing_count+self.experimental_feature_missing_count or self.core_feature_missing_count>21 or self.experimental_feature_missing_count>6:
            raise ValueError("Reference diagnostics invalid")
        for side in ("home","away"):
            season=getattr(self,side+"_season_history_count")
            general=getattr(self,side+"_general_history_count")
            venue=getattr(self,side+"_venue_history_count")
            opponent=getattr(self,side+"_opponent_history_count")
            if general!=min(5,season) or not 0<=venue<=general or not 0<=opponent<=general or (getattr(self,side+"_max_history_date") is None)!=(season==0):
                raise ValueError("Reference history invalid")
        ready=self.core_feature_missing_count==0 and all(getattr(self,side+"_general_history_count")>=5 and getattr(self,side+"_venue_history_count")>=3 and getattr(self,side+"_opponent_history_count")>=1 for side in ("home","away"))
        if self.core_ready is not ready:
            raise ValueError("Reference readiness invalid")
        return self


class SavedInputsResponse(ResourceEnvelope):
    schema_version: Literal["saved-replay-inputs-v1"]
    fixture_key: UuidText
    replay_record_id: UuidText
    input_snapshot_id: UuidText
    availability: Literal["available"]
    reason_code: None
    features: tuple[Feature,...]
    quality: ReferenceQuality | None
    quality_origin: Literal["reference_export"] | None
    warnings: tuple[Literal["HISTORICAL_RECEIPTS_NOT_VERIFIED","NOT_FINAL_TEST_PERFORMANCE"],...]

    @model_validator(mode="after")
    def feature_order(self):
        if tuple(item.name for item in self.features)!=HISTORICAL_NAMES or (self.quality is None)!=(self.quality_origin is None):
            raise ValueError("Saved input order or origin invalid")
        for feature in self.features:
            expected=tuple(identifier for role,identifier in ROLE_IDS.items() if feature.name in (CS_NAMES if role.endswith("goals") else CORE_NAMES))
            if feature.used_by_component_ids!=expected:
                raise ValueError("Saved feature attribution invalid")
        return self


class ActualResult(StrictModel):
    revision_id: UuidText
    home_goals: StrictInt
    away_goals: StrictInt
    result: Literal["H","D","A"]
    over_2_5: bool
    match_date: Day
    completed_at_utc: None
    first_observed_at_utc: None
    source_reference: str

    @model_validator(mode="after")
    def outcome(self):
        expected="H" if self.home_goals>self.away_goals else "A" if self.home_goals<self.away_goals else "D"
        if min(self.home_goals,self.away_goals)<0 or self.result!=expected or self.over_2_5 is not (self.home_goals+self.away_goals>=3) or not self.source_reference.startswith("saved-development-selection-label:") or not self.source_reference.removeprefix("saved-development-selection-label:"):
            raise ValueError("Retained outcome invalid")
        return self


class SavedActualResultResponse(ResourceEnvelope):
    schema_version: Literal["saved-replay-actual-result-v1"]
    fixture_key: UuidText
    availability: Literal["available"]
    reason_code: None
    result: ActualResult


class ExplanationMethod(StrictModel):
    method: Literal["linear_score_contributions","shap"]
    availability: Literal["not_implemented"]
    reason_code: Literal["EXACT_OPERANDS_NOT_RETAINED","SHAP_NOT_IMPLEMENTED"]
    implementation_status: Literal["not_implemented"]
    operand_retention: Literal["not_retained"]
    artifact: None


class SavedExplanationsResponse(Envelope):
    schema_version: Literal["saved-replay-explanations-v1"]
    replay_record_id: UuidText
    component_id: str | None
    methods: tuple[ExplanationMethod,ExplanationMethod]

    @model_validator(mode="after")
    def methods_order(self):
        if tuple((item.method,item.reason_code) for item in self.methods)!=(("linear_score_contributions","EXACT_OPERANDS_NOT_RETAINED"),("shap","SHAP_NOT_IMPLEMENTED")):
            raise ValueError("Explanation declaration invalid")
        return self


class ComponentMetadata(StrictModel):
    component_id: str
    role: Literal["wdl_classifier","ou_base","ou_calibrated","home_goals","away_goals"]
    family: Literal["lr","poisson"]
    calibration: Literal["none","sigmoid"]
    feature_set: Literal["C","CS"]
    raw_features: tuple[str,...]
    raw_feature_count: StrictInt
    transformed_feature_count: StrictInt
    output_labels: tuple[str,...]


class SavedModelVersionResponse(ResourceEnvelope):
    schema_version: Literal["saved-replay-model-version-v1"]
    model_version_id: UuidText
    bundle_id: str
    artifact_verification: Literal["pinned_local_bytes_verified","synthetic_captured_bytes_verified"]
    artifact_hashes: tuple[tuple[str,Digest],...]
    selection_manifest_sha256: Digest
    components: tuple[ComponentMetadata,...]
    limitations: tuple[str,...]

    @model_validator(mode="after")
    def model(self):
        if not self.bundle_id.strip() or tuple(component.role for component in self.components)!=ROLES or tuple(key for key,_ in self.artifact_hashes)!=("goals","ou","wdl") or self.limitations!=CATALOG_LIMITATIONS:
            raise ValueError("Recorded model declaration invalid")
        if self.artifact_verification!=("synthetic_captured_bytes_verified" if self.synthetic_authored else "pinned_local_bytes_verified"):
            raise ValueError("Recorded model origin invalid")
        for component,(role,identifier) in zip(self.components,ROLE_IDS.items(),strict=True):
            goal=role.endswith("goals"); names=CS_NAMES if goal else CORE_NAMES
            labels=() if goal else ("H","D","A") if role=="wdl_classifier" else ("Under","Over")
            if component.component_id!=identifier or component.raw_features!=names or component.raw_feature_count!=len(names) or component.transformed_feature_count!=2*len(names) or component.output_labels!=labels or component.family!=("poisson" if goal else "lr") or component.feature_set!=("CS" if goal else "C") or component.calibration!=("sigmoid" if role=="ou_calibrated" else "none"):
                raise ValueError("Recorded component binding invalid")
        return self
