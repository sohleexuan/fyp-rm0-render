"""Strict public display contracts, independent of every modeling package."""
from datetime import date
import math
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, StrictFloat, StrictInt, field_validator, model_validator

CATALOG_ID = "synthetic-p1-v1"
ROLLBACK_CATALOG_ID = "synthetic-p2-rollback-v1"
CatalogId = Literal["synthetic-p1-v1", "synthetic-p2-rollback-v1"]
Number = StrictFloat | StrictInt
Availability = Literal["available", "unavailable"]
BASE_FEATURES = ("form_ppg_5", "goals_for_avg_5", "goals_against_avg_5", "venue_ppg_5",
    "venue_goals_for_avg_5", "venue_goals_against_avg_5", "season_ppg", "rest_days_epl", "opponent_strength_avg_5")
CORE_FEATURES = tuple(f"{side}_{name}" for side in ("home", "away") for name in BASE_FEATURES) + (
    "form_ppg_diff", "season_ppg_diff", "rest_days_epl_diff")
EXPERIMENTAL_FEATURES = ("home_shots_avg_5", "home_shots_on_target_avg_5", "home_opponent_adjusted_ppg_5",
    "away_shots_avg_5", "away_shots_on_target_avg_5", "away_opponent_adjusted_ppg_5")
SHOT_FEATURES = ("home_shots_avg_5", "away_shots_avg_5", "home_shots_on_target_avg_5", "away_shots_on_target_avg_5")
FEATURE_NAMES = CORE_FEATURES + EXPERIMENTAL_FEATURES
ROLES = ("wdl_classifier", "ou_base", "ou_calibrated", "home_goals", "away_goals")
COMPONENT_IDS = tuple("synthetic-" + role for role in ROLES)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, allow_inf_nan=False, revalidate_instances="always")


class Envelope(StrictModel):
    catalog_id: CatalogId = CATALOG_ID
    catalog_revision: CatalogId = CATALOG_ID
    evidence_mode: Literal["synthetic_demo"] = "synthetic_demo"
    final_test_authorized: Literal[False] = False

    @model_validator(mode="after")
    def matching_catalog_revision(self):
        if self.catalog_id != self.catalog_revision:
            raise ValueError("Catalog revision must match its immutable publication")
        return self

    @field_validator("final_test_authorized", mode="before")
    @classmethod
    def false_only(cls, value):
        if value is not False:
            raise ValueError("Final-test authorization is forbidden")
        return value


class Identity(StrictModel):
    competition: Literal["EPL"]
    season: str
    home_team_id: str
    away_team_id: str

    @model_validator(mode="after")
    def different_teams(self):
        if not re.fullmatch(r"[0-9]{4}/[0-9]{2}", self.season) or int(self.season[5:]) != (int(self.season[:4]) + 1) % 100:
            raise ValueError("Invalid season")
        if self.home_team_id == self.away_team_id or any(not re.fullmatch(r"[A-Za-z0-9_-]+", team) for team in (self.home_team_id, self.away_team_id)):
            raise ValueError("Teams must differ")
        return self


class FixtureSummary(StrictModel):
    fixture_key: str
    identity: Identity
    legacy_fixture_id: str
    home_team_name: str
    away_team_name: str
    match_date: str
    kickoff_at_utc: None = None
    time_precision: Literal["source_date_only"] = "source_date_only"
    evidence_mode: Literal["synthetic_demo"] = "synthetic_demo"
    saved_prediction_available: bool
    retained_inputs_available: bool
    actual_result_available: bool

    @field_validator("match_date")
    @classmethod
    def iso_date(cls, value):
        if date.fromisoformat(value).isoformat() != value:
            raise ValueError("Expected ISO source-calendar date")
        return value


class CatalogResponse(Envelope):
    schema_version: Literal["replay-catalog-v1"] = "replay-catalog-v1"
    items: tuple[FixtureSummary, ...]
    next_cursor: str | None


class Source(StrictModel):
    bundle_id: Literal["synthetic-display-bundle"]
    component_ids: tuple[str, ...]
    kind: Literal["selected_classifier_role", "poisson_derived"]
    calibration: Literal["none", "sigmoid"]

    @field_validator("bundle_id")
    @classmethod
    def synthetic_bundle(cls, value):
        if not value.startswith("synthetic-"):
            raise ValueError("Synthetic source required")
        return value

    @field_validator("component_ids")
    @classmethod
    def synthetic_components(cls, value):
        if not value or len(value) != len(set(value)) or any(not item.startswith("synthetic-") for item in value):
            raise ValueError("Unique synthetic components required")
        return value


class Wdl(StrictModel):
    labels: tuple[Literal["H"], Literal["D"], Literal["A"]]
    probabilities: tuple[Number, Number, Number]
    source: Source
    predicted_label: Literal["H", "D", "A"]

    @model_validator(mode="after")
    def valid_probabilities(self):
        _validate_probabilities(self.probabilities)
        expected_ids = COMPONENT_IDS[3:] if self.source.kind == "poisson_derived" else (COMPONENT_IDS[0],)
        if self.source.component_ids != expected_ids or self.source.calibration != "none":
            raise ValueError("Incorrect WDL source")
        expected = self.labels[max(range(3), key=lambda index: self.probabilities[index])]
        if self.predicted_label != expected:
            raise ValueError("Incorrect fixed display selection")
        return self


class Ou(StrictModel):
    labels: tuple[Literal["Under"], Literal["Over"]]
    probabilities: tuple[Number, Number]
    source: Source
    predicted_label: Literal["Under", "Over"]
    line: Literal[2.5] = 2.5
    classification_threshold: Literal[0.5] = 0.5

    @model_validator(mode="after")
    def valid_probabilities(self):
        _validate_probabilities(self.probabilities)
        goal = self.source.kind == "poisson_derived"
        if self.source.component_ids != (COMPONENT_IDS[3:] if goal else COMPONENT_IDS[1:3]) or self.source.calibration != ("none" if goal else "sigmoid"):
            raise ValueError("Incorrect O/U source")
        if self.predicted_label != ("Over" if self.probabilities[1] >= 0.5 else "Under"):
            raise ValueError("Incorrect fixed display selection")
        return self


def _validate_probabilities(values):
    if any(not math.isfinite(value) or not 0 <= value <= 1 for value in values) or not math.isclose(sum(values), 1, abs_tol=1e-12, rel_tol=0):
        raise ValueError("Invalid retained probabilities")


class Scoreline(StrictModel):
    home_goals: StrictInt
    away_goals: StrictInt
    probability: Number

    @model_validator(mode="after")
    def valid_scoreline(self):
        if self.home_goals < 0 or self.away_goals < 0 or not 0 <= self.probability <= 1:
            raise ValueError("Invalid retained scoreline")
        return self


class Poisson(StrictModel):
    source: Source
    expected_home_goals: Number
    expected_away_goals: Number
    K: StrictInt
    tail_mass: Number
    top_scorelines: tuple[Scoreline, ...]
    wdl: Wdl
    ou: Ou

    @model_validator(mode="after")
    def retained_structure(self):
        if self.source.kind != "poisson_derived" or self.wdl.source != self.source or self.ou.source != self.source:
            raise ValueError("Poisson attribution mismatch")
        if self.expected_home_goals <= 0 or self.expected_away_goals <= 0 or not 10 <= self.K <= 100 or not 0 <= self.tail_mass <= 1e-10:
            raise ValueError("Invalid retained Poisson metadata")
        if not 1 <= len(self.top_scorelines) <= 5 or any(max(score.home_goals, score.away_goals) > self.K for score in self.top_scorelines):
            raise ValueError("Invalid retained scoreline coverage")
        if len({(score.home_goals, score.away_goals) for score in self.top_scorelines}) != len(self.top_scorelines):
            raise ValueError("Duplicate retained scoreline")
        return self


class TimeMetadata(StrictModel):
    match_date: str
    history_date_exclusive: str
    availability_basis: Literal["synthetic_demonstration_no_historical_receipts"] = "synthetic_demonstration_no_historical_receipts"
    information_cutoff_utc: None = None
    generated_at_utc: None = None
    original_stored_at_utc: None = None
    fixture_revision_id: None = None
    kickoff_at_utc: None = None
    imported_at_utc: None = None

    @model_validator(mode="after")
    def prior_date_boundary(self):
        if date.fromisoformat(self.match_date).isoformat() != self.match_date or self.history_date_exclusive != self.match_date:
            raise ValueError("Invalid source-calendar boundary")
        return self


class ReplayResponse(Envelope):
    schema_version: Literal["application-replay-v1"] = "application-replay-v1"
    fixture_key: str
    replay_record_id: str
    model_version_id: str
    input_snapshot_id: str | None
    mode: Literal["synthetic_demo"] = "synthetic_demo"
    comparison: Literal["synthetic_authored"] = "synthetic_authored"
    availability: Availability
    reason_code: str | None
    content_sha256: str
    time: TimeMetadata
    wdl: Wdl | None
    ou: Ou | None
    poisson: Poisson | None
    warnings: tuple[str, ...]

    @model_validator(mode="after")
    def complete_display(self):
        if not re.fullmatch("[0-9a-f]{64}", self.content_sha256):
            raise ValueError("Invalid actual content digest")
        present = (self.wdl is not None, self.ou is not None, self.poisson is not None)
        if self.availability == "available" and (not all(present) or self.reason_code is not None):
            raise ValueError("Incomplete available prediction")
        if self.availability == "unavailable" and (any(present) or self.reason_code is None):
            raise ValueError("Unavailable prediction needs reason and absent markets")
        return self


class Feature(StrictModel):
    name: str
    value: Number | None
    missing: bool
    unit: str
    display_label: str
    used_by_component_ids: tuple[str, ...]

    @model_validator(mode="after")
    def missing_truth(self):
        if self.missing is not (self.value is None):
            raise ValueError("Missing flag differs from retained value")
        return self


class Quality(StrictModel):
    home_general_history_count: StrictInt
    away_general_history_count: StrictInt
    home_venue_history_count: StrictInt
    away_venue_history_count: StrictInt
    home_opponent_history_count: StrictInt
    away_opponent_history_count: StrictInt
    home_season_history_count: StrictInt
    away_season_history_count: StrictInt
    home_max_history_date: str | None
    away_max_history_date: str | None
    core_feature_missing_count: StrictInt
    experimental_feature_missing_count: StrictInt
    feature_missing_count: StrictInt
    core_ready: bool

    @model_validator(mode="after")
    def nonnegative_counts(self):
        for name, value in self.__dict__.items():
            if name.endswith("_count") and value < 0:
                raise ValueError("Negative diagnostic count")
        if self.feature_missing_count != self.core_feature_missing_count + self.experimental_feature_missing_count:
            raise ValueError("Missing diagnostic count mismatch")
        for side in ("home", "away"):
            season_count = getattr(self, side + "_season_history_count")
            for kind in ("general", "venue", "opponent"):
                count = getattr(self, side + "_" + kind + "_history_count")
                if count > 5 or count > season_count:
                    raise ValueError("Invalid retained history count")
        expected_ready = self.core_feature_missing_count == 0 and all(
            getattr(self, side + "_general_history_count") >= 5
            and getattr(self, side + "_venue_history_count") >= 3
            and getattr(self, side + "_opponent_history_count") >= 1 for side in ("home", "away"))
        if self.core_ready is not expected_ready:
            raise ValueError("Retained readiness differs from diagnostics")
        for value in (self.home_max_history_date, self.away_max_history_date):
            if value is not None and date.fromisoformat(value).isoformat() != value:
                raise ValueError("Invalid diagnostic history date")
        return self


class InputsResponse(Envelope):
    schema_version: Literal["replay-inputs-v1"] = "replay-inputs-v1"
    fixture_key: str
    replay_record_id: str
    input_snapshot_id: str | None
    availability: Availability
    reason_code: str | None
    features: tuple[Feature, ...]
    quality: Quality | None
    quality_origin: Literal["synthetic_authored"] | None
    warnings: tuple[str, ...]

    @model_validator(mode="after")
    def retained_inputs(self):
        if self.availability == "unavailable":
            if self.reason_code is None or self.features or self.input_snapshot_id is not None or self.quality is not None or self.quality_origin is not None:
                raise ValueError("Unavailable inputs need absent content and reason")
            return self
        if self.reason_code is not None or self.input_snapshot_id is None or tuple(row.name for row in self.features) != FEATURE_NAMES:
            raise ValueError("Invalid retained feature order")
        for feature in self.features:
            expected = COMPONENT_IDS if feature.name in CORE_FEATURES else COMPONENT_IDS[3:] if feature.name in SHOT_FEATURES else ()
            if feature.used_by_component_ids != expected:
                raise ValueError("Invalid feature component usage")
        if (self.quality is None) != (self.quality_origin is None):
            raise ValueError("Quality origin mismatch")
        if self.quality is not None:
            core_missing = sum(row.missing for row in self.features[:21])
            experimental_missing = sum(row.missing for row in self.features[21:])
            if self.quality.core_feature_missing_count != core_missing or self.quality.experimental_feature_missing_count != experimental_missing:
                raise ValueError("Retained missingness differs from diagnostics")
        return self


class ActualResult(StrictModel):
    revision_id: str
    home_goals: StrictInt
    away_goals: StrictInt
    result: Literal["H", "D", "A"]
    over_2_5: bool
    match_date: str
    completed_at_utc: None = None
    first_observed_at_utc: None = None
    source_reference: Literal["synthetic_authored"] = "synthetic_authored"

    @model_validator(mode="after")
    def retained_outcome(self):
        if self.home_goals < 0 or self.away_goals < 0:
            raise ValueError("Invalid retained goals")
        expected = "H" if self.home_goals > self.away_goals else "A" if self.home_goals < self.away_goals else "D"
        if self.result != expected or self.over_2_5 is not (self.home_goals + self.away_goals >= 3):
            raise ValueError("Retained outcome labels mismatch")
        if date.fromisoformat(self.match_date).isoformat() != self.match_date:
            raise ValueError("Invalid result source date")
        return self


class ActualResultResponse(Envelope):
    schema_version: Literal["replay-actual-result-v1"] = "replay-actual-result-v1"
    fixture_key: str
    availability: Availability
    reason_code: str | None
    result: ActualResult | None

    @model_validator(mode="after")
    def outcome_availability(self):
        if self.availability == "available" and (self.result is None or self.reason_code is not None):
            raise ValueError("Available outcome needs retained result")
        if self.availability == "unavailable" and (self.result is not None or self.reason_code is None):
            raise ValueError("Unavailable outcome needs reason")
        return self


class ExplanationMethod(StrictModel):
    method: Literal["linear_score_contributions", "shap"]
    availability: Literal["not_retained", "not_implemented"]
    reason_code: str
    implementation_status: Literal["not_implemented"] = "not_implemented"
    operand_retention: Literal["not_retained"] = "not_retained"
    artifact: None = None


class ExplanationsResponse(Envelope):
    schema_version: Literal["replay-explanations-v1"] = "replay-explanations-v1"
    replay_record_id: str
    component_id: str | None
    methods: tuple[ExplanationMethod, ...]


class ComponentMetadata(StrictModel):
    component_id: str
    role: str
    family: Literal["synthetic_display"] = "synthetic_display"
    calibration: Literal["none", "sigmoid"]
    feature_set: Literal["C", "CS"]
    raw_feature_count: StrictInt
    transformed_feature_count: StrictInt
    raw_features: tuple[str, ...]
    output_labels: tuple[str, ...]


class ModelVersionResponse(Envelope):
    schema_version: Literal["replay-model-version-v1"] = "replay-model-version-v1"
    model_version_id: str
    bundle_id: str
    artifact_verification: Literal["not_performed"] = "not_performed"
    artifact_hashes: None = None
    selection_manifest_sha256: None = None
    components: tuple[ComponentMetadata, ...]
    limitations: tuple[str, ...]

    @model_validator(mode="after")
    def component_bindings(self):
        if self.model_version_id != "synthetic-display-v1" or self.bundle_id != "synthetic-display-bundle" or tuple(component.role for component in self.components) != ROLES:
            raise ValueError("Invalid synthetic model identity")
        for component, component_id in zip(self.components, COMPONENT_IDS, strict=True):
            goal = component.role in ROLES[3:]
            expected_features = CORE_FEATURES + SHOT_FEATURES if goal else CORE_FEATURES
            labels = () if goal else ("H", "D", "A") if component.role == "wdl_classifier" else ("Under", "Over")
            if component.component_id != component_id or component.raw_features != expected_features or component.feature_set != ("CS" if goal else "C") or component.raw_feature_count != len(expected_features) or component.transformed_feature_count != len(expected_features) * 2 or component.output_labels != labels or component.calibration != ("sigmoid" if component.role == "ou_calibrated" else "none"):
                raise ValueError("Invalid synthetic component metadata")
        return self


class ErrorDetail(StrictModel):
    code: str
    message: str
    component_id: str | None
    request_id: str
    retryable: bool
    details: dict[str, str]


class ErrorResponse(StrictModel):
    error: ErrorDetail
