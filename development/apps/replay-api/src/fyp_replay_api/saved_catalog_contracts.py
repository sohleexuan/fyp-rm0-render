"""Offline saved-evidence contracts; importing this module acquires no sources.

These checks validate retained JSON/CSV structure and declared bindings. They
neither authenticate upstream evidence nor load, run, or reconstruct a model.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
import hashlib
import json
import math
from pathlib import Path
import re
from uuid import UUID


BASELINE_COMMIT = "954ab4a47dabfce1fbc7af29040cbf96f2354269"
ADAPTER_BASE_COMMIT = "3ebf0fe67abcaa03f52cf7e5142e33e1cd3f4d37"
SOURCE_NAMES = (
    "application-results.jsonl", "case-manifest.json", "input-manifest.json",
    "matches.csv", "features-reference.csv", "labels.csv", "partitions.csv",
    "provenance.json", "selection_manifest-v1.json", "selection_review_freeze-v1.json",
    "feature_sets-v1.json", "validation_selection-v1.json",
)
PAYLOAD_MEMBERS = (
    "fixtures.jsonl", "input-snapshots.jsonl", "predictions.jsonl", "actual-results.jsonl",
    "model-versions.json", "feature-definitions.json", "source-records.jsonl",
)
MAX_SOURCE_RECORD_BYTES = 256 * 1024
MAX_JSON_DEPTH = 64
MAX_CONFIGURATION_BYTES = 64 * 1024
MAX_MANIFEST_BYTES = 2 * 1024 * 1024
MAX_GENERATED_MEMBER_BYTES = 4 * 1024 * 1024
MAX_CANDIDATE_BYTES = 32 * 1024 * 1024
REAL_SELECTION_ROSTER_SHA256 = "2e7ee0fc24f1f475aaec7670c8ebfc1f367286eaaba4479dd52ca71e17c22d8f"
REAL_CALIBRATION_ROSTER_SHA256 = "bf369718c0d7c4631a2d5392f1674fc44428ca87f56d10b75429c7c0b81c43cb"
REAL_SOURCE_DATA_SHA256 = "b2e057b0ed959f198b0f63d2391c01239f3608e6de5db68edab3f88e04d07ff3"
HISTORICAL_REPLAY_LABEL = (
    "Historical replay — reconstructed inputs; historical receipts unverified; "
    "reused development-selection evidence."
)
CATALOG_LIMITATIONS = (
    "Original generation, storage, cutoff, kickoff, timezone and receipt provenance not retained.",
    "Quality is separately retained reference-export evidence, not an application feature table.",
    "No explanation artifacts, transformed per-row operands or training SHAP background retained.",
    "Model hashes and verification status are reused recorded metadata, not freshly authenticated artifacts.",
    "Selected CSV spans cannot independently prove membership in omitted source bytes without the approved capture receipt.",
    "Within-capture stability does not attest continuous historical filesystem identity.",
    "P2 historical lock-wait schedule, per-run bindings and old-default reporter contents remain qualified.",
    "Native DLL/transitive loading and between-checkpoint residual risks remain unresolved.",
)
CATALOG_DISPLAY_RULES = {
    "wdl_argmax_order": ["H", "D", "A"], "ou_line": 2.5, "ou_threshold": 0.5,
    "derived_prediction_labels_persisted_as_source_evidence": False,
}
CATALOG_EXPLANATIONS = {
    "linear_score_contributions": {"availability": "not_implemented", "operand_retention": "not_retained", "artifact": None},
    "shap": {"availability": "not_implemented", "operand_retention": "not_retained", "artifact": None},
}
CATALOG_DIGEST_BASES = {
    "canonical": "UTF-8;ensure_ascii=False;sort_keys=True;separators=(',',':');allow_nan=False;no final newline",
    "roster": "ordered compact JSON array UTF-8 ensure_ascii=False plus one LF",
    "case": "canonical exact original historical_case object",
    "prediction_content": "canonical exact14-key original selected source object, all nested fields retained",
    "model_identity": "canonical5-key identity object retained inside model-versions.json",
    "projection": "canonical complete projection object without final newline",
    "member": "exact member bytes; generated JSON/JSONL ends LF; source-records original terminators",
    "manifest": "exact canonical manifest object plus one LF; excludes itself from members",
    "source_line": "exact full byte span including original terminator; record_text excludes only declared terminal CRLF/LF",
}
CATALOG_MANIFEST_KEYS = (
    "schema_version", "catalog_id", "catalog_revision", "evidence_mode", "final_test_authorized",
    "exported_at_utc", "comparison", "evidence_label", "synthetic_authored", "source_commit",
    "exporter_source_bindings", "approval_sha256", "approved_output_root", "selection_roster",
    "selection_roster_sha256", "calibration_roster_sha256", "source_data_sha256", "sources",
    "capture_observations", "members", "counts", "projections", "limitations", "validation_status",
    "display_rules", "explanations", "digest_bases",
)
CATALOG_COUNT_KEYS = ("fixtures", "input_snapshots", "predictions", "actual_results", "model_versions")
EXPORTER_SOURCE_NAMES = ("saved_catalog_contracts.py", "saved_catalog_export.py")
CAPTURE_OBSERVATION_KEYS = (
    "name", "path", "length", "sha256", "device", "file_id", "mtime_ns", "lstat_ctime_ns",
    "fstat_ctime_ns", "within_capture_stable",
)

CORE = (
    "form_ppg_5", "goals_for_avg_5", "goals_against_avg_5", "venue_ppg_5",
    "venue_goals_for_avg_5", "venue_goals_against_avg_5", "season_ppg", "rest_days_epl",
    "opponent_strength_avg_5",
)
DIFFERENCE_NAMES = ("form_ppg_diff", "season_ppg_diff", "rest_days_epl_diff")
CORE_NAMES = tuple(f"{side}_{name}" for side in ("home", "away") for name in CORE) + DIFFERENCE_NAMES
EXPERIMENTAL_NAMES = tuple(
    f"{side}_{name}" for side in ("home", "away")
    for name in ("shots_avg_5", "shots_on_target_avg_5", "opponent_adjusted_ppg_5")
)
HISTORICAL_NAMES = CORE_NAMES + EXPERIMENTAL_NAMES
FEATURE_NAMES = HISTORICAL_NAMES
SHOTS_NAMES = ("home_shots_avg_5", "away_shots_avg_5", "home_shots_on_target_avg_5", "away_shots_on_target_avg_5")
OPPONENT_NAMES = ("home_opponent_adjusted_ppg_5", "away_opponent_adjusted_ppg_5")
CS_NAMES = CORE_NAMES + SHOTS_NAMES
QUALITY_NAMES = tuple(
    f"{side}_{name}" for side in ("home", "away")
    for name in ("general_history_count", "venue_history_count", "opponent_history_count", "season_history_count", "max_history_date")
) + ("core_feature_missing_count", "experimental_feature_missing_count", "feature_missing_count", "core_ready")
QUALITY_FIELDS = QUALITY_NAMES

# The development CLI writes list(rows[0]), not the pipeline *_FIELDS order.
MATCH_FIELDS = (
    "match_id", "competition_id", "season", "match_date", "kickoff_time_source", "kickoff_at_utc",
    "time_precision", "home_team_id", "away_team_id", "home_team_name", "away_team_name", "home_goals",
    "away_goals", "result", "result_derived", "source_file", "source_row", "home_shots", "away_shots",
    "home_shots_on_target", "away_shots_on_target",
)
_REFERENCE_SIDE_FIELDS = (
    *CORE[:8], "shots_avg_5", "shots_on_target_avg_5", "opponent_strength_avg_5", "opponent_adjusted_ppg_5",
    "general_history_count", "venue_history_count", "opponent_history_count", "season_history_count", "max_history_date",
)
REFERENCE_FIELDS = (
    "match_id", "season", "match_date", "home_team_id", "away_team_id", "feature_as_of", "availability_basis",
) + tuple(f"{side}_{name}" for side in ("home", "away") for name in _REFERENCE_SIDE_FIELDS) + DIFFERENCE_NAMES + QUALITY_NAMES[-4:]
LABEL_FIELDS = ("match_id", "home_goals", "away_goals", "result", "over_2_5")
PARTITION_FIELDS = ("match_id", "season", "match_date", "split", "split_status", "partition")
SELECTED = (("goals", "poisson_goals_CS_raw"), ("ou", "lr_ou_C_sigmoid"), ("wdl", "lr_wdl_C_raw"))
ROLE_IDS = {
    "wdl_classifier": "lr_wdl_C_raw", "ou_base": "lr_ou_C_raw", "ou_calibrated": "lr_ou_C_sigmoid",
    "home_goals": "poisson_goals_CS_raw/home_goals", "away_goals": "poisson_goals_CS_raw/away_goals",
}
SOURCE_RECORD_KEYS = (
    "schema_version", "comparison", "bundle_metadata", "component_metadata", "historical_case", "case_sha256",
    "wdl", "ou", "poisson", "evidence_mode", "artifact_verification", "source_authenticity", "warnings", "final_test_authorized",
)
MODEL_IDENTITY_KEYS = (
    "bundle_metadata", "component_metadata", "selection_review_freeze_sha256", "feature_sets_sha256", "validation_selection_sha256",
)
_BUNDLE_KEYS = (
    "bundle_id", "artifact_hashes", "selection_manifest_sha256", "original_provenance_json", "runtime_versions",
    "evidence_mode", "adapter_base_commit", "selected_components", "schema_version", "final_test_authorized",
)
_COMPONENT_KEYS = (
    "component_id", "role", "feature_set", "raw_features", "transformed_features", "preprocessing_id", "scale",
    "class_mapping", "estimator_type", "configuration_sha256", "code_sha256", "provenance", "base_component_id",
    "calibration", "schema_version",
)
_CASE_KEYS = (
    "structured_identity", "match_date", "partition", "feature_names", "feature_values", "source_data_sha256",
    "schema_version", "availability_basis", "final_test_authorized", "history_date_exclusive",
)
_SOURCE_KEYS = ("bundle_id", "component_ids", "kind", "calibration")
_POISSON_KEYS = (
    "source", "expected_home_goals", "expected_away_goals", "K", "tail_mass", "raw_matrix", "matrix",
    "home_goal_distribution", "away_goal_distribution", "wdl", "ou", "top_scorelines",
)
_RUNTIME_NAMES = ("joblib", "numpy", "pandas", "python", "scikit-learn", "scipy", "threadpoolctl")
_COUNTS_KEYS = ("original_row_count", "accepted_row_count", "quarantined_row_count", "duplicate_row_count", "warning_count", "quarantine_reasons")
_SELECTION_KEYS = {
    "artifact_hashes", "artifact_prediction_tolerance", "artifact_reload_verified", "artifact_roles", "canonical_goal_component",
    "feature_columns", "final_test_authorized", "final_test_unopened", "output_orders", "partitions", "preprocessing_metadata",
    "provenance", "schema_version", "selected_components", "selection_rationale", "status", "validation_selection_completed",
}
_VALIDATION_CONFIG_KEYS = {
    "checkpoint", "base_commit", "starting_working_tree_verified_clean", "frozen_inputs_compared_to_base_commit", "train_rows",
    "calibration_rows", "selection_rows", "cutoff", "classifier_configurations", "sigmoid_calibrations", "poisson_pairs",
    "mean_goal_reference", "frequency_references", "base_estimator_fits_including_references", "minimum_calibration_class_count",
    "calibration_api", "experimental_support", "goals_selected_first", "goal_simplicity", "classification_simplicity",
    "classification_family_rank", "classification_frequency_reference_eligible", "practical_tolerance", "reliability_bins",
    "reliability_binning", "diagnostics_scope", "authority", "manifest_status", "final_test_authorized", "base_refit_on_validation",
    "calibration_performance_reported",
}


class ExportError(ValueError):
    """A stable error code, never a source payload or referenced resource path."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def require(condition: bool, code: str) -> None:
    if not condition:
        raise ExportError(code)


def _keys(value, keys, code="SOURCE_SCHEMA_MISMATCH"):
    require(type(value) is dict and set(value) == set(keys), code)


def _allowed_keys(value, required, allowed, code="SOURCE_SCHEMA_MISMATCH"):
    require(type(value) is dict and set(required) <= set(value) <= set(allowed), code)


def _text(value):
    return _utf8_string(value) and bool(value.strip()) and not any(ord(c) < 32 for c in value)


def _utf8_string(value):
    if type(value) is not str:
        return False
    try:
        value.encode("utf-8")
        return True
    except UnicodeError:
        return False


def _digest(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _commit(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{40}", value) is not None


def _number(value):
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except (OverflowError, ValueError):
        return False


def _count(value):
    return type(value) is int and value >= 0


def validate_path_spelling(value: Path | str) -> Path:
    """Lexical Windows path policy: reject aliases before any filesystem probe.

    Short-name-looking components are excluded, rather than resolving a possibly
    denied object to learn its long spelling. This is not filesystem authentication.
    """
    require(isinstance(value, Path) or type(value) is str, "INVALID_PATH")
    path = Path(value)
    require(path.is_absolute() and ".." not in path.parts
            and not str(path).startswith(("\\\\", "//")), "INVALID_PATH")
    for part in path.parts[1:]:
        require(bool(part) and not part.endswith((".", " "))
                and not any(ord(char) < 32 or char in '<>:"|?*' for char in part)
                and re.search(r"~[0-9]", part) is None, "INVALID_PATH")
        stem = part.split(".", 1)[0].rstrip(" ").upper()
        require(re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³]|CLOCK\$|CONIN\$|CONOUT\$", stem) is None,
                "INVALID_PATH")
    return path


def _day(value):
    try:
        require(type(value) is str, "INVALID_DATE")
        parsed = date.fromisoformat(value)
        require(parsed.isoformat() == value, "INVALID_DATE")
        return parsed
    except (TypeError, ValueError):
        raise ExportError("INVALID_DATE") from None


def _instant(value):
    try:
        require(type(value) is str and re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:\+00:00|Z)", value
        ) is not None, "INVALID_TIMESTAMP")
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        require(parsed.tzinfo is not None and parsed.utcoffset() == timedelta(0), "INVALID_TIMESTAMP")
        return parsed
    except (TypeError, ValueError):
        raise ExportError("INVALID_TIMESTAMP") from None


def _json_tree(value, max_depth):
    stack = [(value, 0)]
    while stack:
        item, depth = stack.pop()
        require(depth <= max_depth, "JSON_DEPTH_EXCEEDED")
        if type(item) is dict:
            require(all(_utf8_string(key) for key in item), "INVALID_JSON")
            stack.extend((child, depth + 1) for child in item.values())
        elif type(item) in (list, tuple):
            stack.extend((child, depth + 1) for child in item)
        else:
            if type(item) is str:
                require(_utf8_string(item), "INVALID_JSON_STRING")
            else:
                require(item is None or type(item) is bool or _number(item), "INVALID_JSON_NUMBER")


def canonical_bytes(value) -> bytes:
    """Sorted compact UTF-8 JSON, full retained precision, without a final LF."""
    try:
        _json_tree(value, MAX_JSON_DEPTH)
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise ExportError("INVALID_CANONICAL_JSON") from None


def sha256(data: bytes) -> str:
    require(type(data) is bytes, "INVALID_BYTES")
    return hashlib.sha256(data).hexdigest()


def content_sha256(value) -> str:
    return sha256(canonical_bytes(value))


def roster_sha256(ids) -> str:
    require(type(ids) in (list, tuple) and all(_text(item) for item in ids), "INVALID_ROSTER")
    raw = (json.dumps(list(ids), ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    return sha256(raw)


def strict_json(data: bytes, max_depth: int = MAX_JSON_DEPTH):
    require(type(data) is bytes and type(max_depth) is int and max_depth >= 0, "INVALID_JSON")

    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result, "DUPLICATE_JSON_KEY")
            result[key] = value
        return result

    def constant(_):
        raise ExportError("INVALID_JSON_NUMBER")

    try:
        result = json.loads(data.decode("utf-8"), object_pairs_hook=pairs, parse_constant=constant)
        _json_tree(result, max_depth)
        return result
    except ExportError:
        raise
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise ExportError("INVALID_JSON") from None


parse_json = strict_json


@dataclass(frozen=True)
class SourcePin:
    name: str
    path: Path
    length: int
    sha256: str

    def __post_init__(self):
        require(self.name in SOURCE_NAMES and isinstance(self.path, Path) and _count(self.length)
                and _digest(self.sha256), "INVALID_SOURCE_PIN")


@dataclass(frozen=True)
class ExportPlan:
    sources: tuple[SourcePin, ...]
    selection_ids: tuple[str, ...]
    calibration_ids: tuple[str, ...]
    source_data_sha256: str
    export_id: str
    exported_at_utc: str
    evidence_mode: str = "synthetic_validation"
    source_commit: str = BASELINE_COMMIT
    authorization_scope: str = "synthetic_only"
    code_bindings: tuple[tuple[str, str], ...] = ()
    approved_output_root: str | None = None
    approval_sha256: str | None = None

    def __post_init__(self):
        require(type(self.sources) is tuple and len(self.sources) == len(SOURCE_NAMES)
                and all(type(pin) is SourcePin for pin in self.sources)
                and tuple(pin.name for pin in self.sources) == SOURCE_NAMES, "INVALID_SOURCE_ALLOWLIST")
        for ids in (self.selection_ids, self.calibration_ids):
            require(type(ids) is tuple and bool(ids) and all(_text(item) for item in ids)
                    and len(ids) == len(set(ids)), "INVALID_ROSTER")
        require(not set(self.selection_ids) & set(self.calibration_ids) and _digest(self.source_data_sha256)
                and _commit(self.source_commit), "INVALID_EXPORT_PLAN")
        try:
            require(type(self.export_id) is str and str(UUID(self.export_id)) == self.export_id, "INVALID_EXPORT_ID")
        except (ValueError, TypeError, AttributeError):
            raise ExportError("INVALID_EXPORT_ID") from None
        _instant(self.exported_at_utc)
        require(self.evidence_mode in ("synthetic_validation", "development_validation"), "INVALID_EVIDENCE_MODE")
        require(type(self.code_bindings) is tuple and all(type(pair) is tuple and len(pair) == 2
                and _text(pair[0]) and _digest(pair[1]) for pair in self.code_bindings)
                and len({pair[0] for pair in self.code_bindings}) == len(self.code_bindings), "INVALID_CODE_BINDINGS")
        require(self.approved_output_root is None or _text(self.approved_output_root), "INVALID_OUTPUT_APPROVAL")
        require(self.approval_sha256 is None or _digest(self.approval_sha256), "INVALID_OUTPUT_APPROVAL")
        if self.evidence_mode == "synthetic_validation":
            require(self.authorization_scope == "synthetic_only", "INVALID_AUTHORIZATION_SCOPE")
        else:
            require(self.authorization_scope == "bounded_p3_saved_export_v1" and self.sources == REAL_SOURCE_PINS
                    and len(self.selection_ids) == 184 and len(self.calibration_ids) == 196
                    and roster_sha256(self.selection_ids) == REAL_SELECTION_ROSTER_SHA256
                    and roster_sha256(self.calibration_ids) == REAL_CALIBRATION_ROSTER_SHA256
                    and self.source_data_sha256 == REAL_SOURCE_DATA_SHA256
                    and self.source_commit == BASELINE_COMMIT and self.approved_output_root is not None
                    and self.approval_sha256 is not None, "UNAPPROVED_REAL_EXPORT_PLAN")


@dataclass(frozen=True)
class CapturedSources:
    buffers: tuple[tuple[str, bytes], ...]
    observations: tuple[dict, ...] = ()

    def __post_init__(self):
        require(type(self.buffers) is tuple and all(type(pair) is tuple and len(pair) == 2
                and pair[0] in SOURCE_NAMES and type(pair[1]) is bytes for pair in self.buffers)
                and len({pair[0] for pair in self.buffers}) == len(self.buffers), "INVALID_CAPTURE")
        require(type(self.observations) is tuple and all(type(item) is dict for item in self.observations), "INVALID_CAPTURE")


@dataclass(frozen=True)
class CandidateCatalog:
    manifest_bytes: bytes
    members: tuple[tuple[str, bytes], ...]

    @property
    def manifest_sha256(self):
        return sha256(self.manifest_bytes)


@dataclass(frozen=True)
class ExportReceipt:
    output_root: str
    manifest_sha256: str
    member_count: int
    verified: bool
    final_test_authorized: bool = False

    def __post_init__(self):
        require(_text(self.output_root) and _digest(self.manifest_sha256) and _count(self.member_count)
                and type(self.verified) is bool and self.final_test_authorized is False, "INVALID_EXPORT_RECEIPT")


def validate_capture_observations(observations, sources, *, evidence_mode) -> None:
    """Validate receipt shape and pin ties, without claiming historical authenticity."""
    require(type(observations) is list, "INVALID_CAPTURE_DECLARATION")
    if not observations:
        require(evidence_mode == "synthetic_validation", "MISSING_CAPTURE_DECLARATION")
        return
    require(len(observations) == len(sources), "INVALID_CAPTURE_DECLARATION")
    for observation, source in zip(observations, sources, strict=True):
        _keys(observation, CAPTURE_OBSERVATION_KEYS, "INVALID_CAPTURE_DECLARATION")
        require(all(type(observation[key]) is type(source[key]) and observation[key] == source[key]
                    for key in ("name", "path", "length", "sha256")), "CAPTURE_SOURCE_BINDING_MISMATCH")
        require(all(_count(observation[key]) for key in ("device", "file_id", "mtime_ns", "lstat_ctime_ns", "fstat_ctime_ns"))
                and observation["within_capture_stable"] is True, "INVALID_CAPTURE_DECLARATION")


def validate_catalog_manifest(value, *, plan=None, captured=None, output_root=None) -> None:
    """Exact supported archive declarations and optional trusted plan/receipt ties.

    A standalone trusted manifest hash binds well-formed receipt claims. Supplied
    contemporaneous plan/capture expectations bind those claims to that invocation;
    neither mode authenticates omitted historical files or upstream provenance.
    """
    code = "INVALID_CANDIDATE_MANIFEST"
    _keys(value, CATALOG_MANIFEST_KEYS, code)
    require(value["schema_version"] == "saved-evidence-catalog-v1"
            and value["comparison"] == "combined" and value["validation_status"] == "valid"
            and value["evidence_mode"] in ("synthetic_validation", "development_validation")
            and type(value["evidence_mode"]) is str and value["final_test_authorized"] is False
            and type(value["synthetic_authored"]) is bool
            and value["synthetic_authored"] == (value["evidence_mode"] == "synthetic_validation")
            and value["source_commit"] == BASELINE_COMMIT, code)
    try:
        require(type(value["catalog_id"]) is str and str(UUID(value["catalog_id"])) == value["catalog_id"]
                and type(value["catalog_revision"]) is str and value["catalog_revision"] == value["catalog_id"], code)
    except (ValueError, TypeError, AttributeError):
        raise ExportError(code) from None
    _instant(value["exported_at_utc"])
    declarations = (("evidence_label", HISTORICAL_REPLAY_LABEL), ("limitations", list(CATALOG_LIMITATIONS)),
                    ("digest_bases", CATALOG_DIGEST_BASES), ("display_rules", CATALOG_DISPLAY_RULES),
                    ("explanations", CATALOG_EXPLANATIONS))
    for key, expected in declarations:
        # Canonical equality preserves both JSON shape and scalar types.
        require(canonical_bytes(value[key]) == canonical_bytes(expected), "UNSUPPORTED_CATALOG_DECLARATION")
    bindings = value["exporter_source_bindings"]
    require(type(bindings) is dict, "INVALID_CODE_BINDINGS")
    require(not bindings or (set(bindings) == set(EXPORTER_SOURCE_NAMES)
                            and all(_digest(item) for item in bindings.values())), "INVALID_CODE_BINDINGS")
    synthetic = value["evidence_mode"] == "synthetic_validation"
    if synthetic:
        require(value["approval_sha256"] is None and value["approved_output_root"] is None, "INVALID_OUTPUT_APPROVAL")
    else:
        require(bool(bindings) and _digest(value["approval_sha256"])
                and _text(value["approved_output_root"]), "INVALID_OUTPUT_APPROVAL")
        root = validate_path_spelling(value["approved_output_root"])
        require(str(root) == value["approved_output_root"], "INVALID_OUTPUT_APPROVAL")
        if output_root is not None:
            require(str(output_root) == value["approved_output_root"], "OUTPUT_AUTHORIZATION_MISMATCH")
    roster = value["selection_roster"]
    require(type(roster) is list and bool(roster) and len(roster) <= 184
            and all(_text(item) for item in roster), "CANDIDATE_ROSTER_MISMATCH")
    require(len(set(roster)) == len(roster) and roster_sha256(roster) == value["selection_roster_sha256"]
            and all(_digest(value[key]) for key in ("selection_roster_sha256", "calibration_roster_sha256", "source_data_sha256")),
            "CANDIDATE_ROSTER_MISMATCH")
    sources = value["sources"]
    require(type(sources) is list and len(sources) == len(SOURCE_NAMES), "SOURCE_SET_MISMATCH")
    paths = []
    for name, source in zip(SOURCE_NAMES, sources, strict=True):
        _keys(source, ("name", "path", "length", "sha256"), "SOURCE_SET_MISMATCH")
        cap = 13079670 if name.endswith(".jsonl") else MAX_CONFIGURATION_BYTES if name.endswith(".json") else MAX_GENERATED_MEMBER_BYTES
        require(source["name"] == name and _text(source["path"]) and _count(source["length"])
                and 0 < source["length"] <= cap and _digest(source["sha256"]), "INVALID_SOURCE_PIN")
        path = validate_path_spelling(source["path"])
        require(str(path) == source["path"], "INVALID_SOURCE_PIN")
        paths.append(str(path).casefold())
    require(len(set(paths)) == len(paths) and sum(source["length"] for source in sources) <= 16 * 1024 * 1024,
            "SOURCE_SIZE_LIMIT")
    if not synthetic:
        expected_sources = [{"name": pin.name, "path": str(pin.path), "length": pin.length, "sha256": pin.sha256} for pin in REAL_SOURCE_PINS]
        require(canonical_bytes(sources) == canonical_bytes(expected_sources) and len(roster) == 184
                and value["selection_roster_sha256"] == REAL_SELECTION_ROSTER_SHA256
                and value["calibration_roster_sha256"] == REAL_CALIBRATION_ROSTER_SHA256
                and value["source_data_sha256"] == REAL_SOURCE_DATA_SHA256, "UNAPPROVED_REAL_EXPORT_PLAN")
    validate_capture_observations(value["capture_observations"], sources, evidence_mode=value["evidence_mode"])
    _keys(value["members"], PAYLOAD_MEMBERS, code)
    for name, member in value["members"].items():
        _keys(member, ("length", "sha256"), code)
        cap = 13079670 if name == "source-records.jsonl" else MAX_GENERATED_MEMBER_BYTES
        require(_count(member["length"]) and 0 < member["length"] <= cap and _digest(member["sha256"]), code)
    require(sum(member["length"] for member in value["members"].values()) <= MAX_CANDIDATE_BYTES, "CANDIDATE_SIZE_LIMIT")
    _keys(value["counts"], CATALOG_COUNT_KEYS, "CANDIDATE_COUNT_MISMATCH")
    require(all(_count(count) and count > 0 for count in value["counts"].values()), "CANDIDATE_COUNT_MISMATCH")
    projection_names = set(PAYLOAD_MEMBERS) - {"source-records.jsonl"}
    _keys(value["projections"], projection_names, "CANDIDATE_PROJECTION_SET_MISMATCH")
    projection_counts = dict(zip(PAYLOAD_MEMBERS[:4], CATALOG_COUNT_KEYS[:4], strict=True))
    projection_counts["model-versions.json"] = "model_versions"
    for name, projections in value["projections"].items():
        require(type(projections) is list and len(projections) == (1 if name == "feature-definitions.json" else value["counts"][projection_counts[name]]),
                "CANDIDATE_PROJECTION_SET_MISMATCH")
        ids = []
        for projection in projections:
            _keys(projection, ("id", "sha256"), "CANDIDATE_PROJECTION_SET_MISMATCH")
            require(_text(projection["id"]) and _digest(projection["sha256"]), "CANDIDATE_PROJECTION_SET_MISMATCH")
            if name == "feature-definitions.json":
                require(projection["id"] == "definitions", "CANDIDATE_PROJECTION_SET_MISMATCH")
            else:
                try:
                    require(str(UUID(projection["id"])) == projection["id"], "CANDIDATE_PROJECTION_SET_MISMATCH")
                except (ValueError, TypeError, AttributeError):
                    raise ExportError("CANDIDATE_PROJECTION_SET_MISMATCH") from None
            ids.append(projection["id"])
        require(len(set(ids)) == len(ids), "CANDIDATE_DUPLICATE_ID")
    if plan is not None:
        expected = {"catalog_id": plan.export_id, "catalog_revision": plan.export_id, "evidence_mode": plan.evidence_mode,
                    "exported_at_utc": plan.exported_at_utc, "source_commit": plan.source_commit,
                    "exporter_source_bindings": dict(plan.code_bindings), "approval_sha256": plan.approval_sha256,
                    "approved_output_root": plan.approved_output_root, "selection_roster": list(plan.selection_ids),
                    "selection_roster_sha256": roster_sha256(plan.selection_ids), "calibration_roster_sha256": roster_sha256(plan.calibration_ids),
                    "source_data_sha256": plan.source_data_sha256,
                    "sources": [{"name": pin.name, "path": str(pin.path), "length": pin.length, "sha256": pin.sha256} for pin in plan.sources]}
        require(all(canonical_bytes(value[key]) == canonical_bytes(item) for key, item in expected.items()), "MANIFEST_PLAN_BINDING_MISMATCH")
    if captured is not None:
        require(canonical_bytes(value["capture_observations"]) == canonical_bytes(list(captured.observations)), "MANIFEST_CAPTURE_BINDING_MISMATCH")


def _identity(value):
    _keys(value, ("competition", "season", "home_team_id", "away_team_id"), "INVALID_IDENTITY")
    require(value["competition"] == "EPL" and value["season"] == "2023/24"
            and all(type(value[key]) is str and re.fullmatch(r"[A-Za-z0-9_-]+", value[key])
                    for key in ("home_team_id", "away_team_id"))
            and value["home_team_id"] != value["away_team_id"], "INVALID_IDENTITY")
    return f'EPL_2023_24_{value["home_team_id"]}_{value["away_team_id"]}'


def _season_day(value):
    parsed = _day(value)
    require(date(2023, 7, 1) <= parsed <= date(2024, 8, 31), "DATE_OUTSIDE_SEASON")
    return parsed


def _partition(value):
    return "validation_calibration" if _season_day(value) < date(2024, 1, 1) else "validation_selection"


def _pairs(value, expected_names, *, digests=False):
    require(type(value) is list and len(value) == len(expected_names)
            and all(type(pair) is list and len(pair) == 2 and _text(pair[0])
                    and (_digest(pair[1]) if digests else _text(pair[1])) for pair in value)
            and [pair[0] for pair in value] == list(expected_names), "INVALID_METADATA_PAIRS")
    return dict(value)


def _source(value, bundle_id, component_ids, kind, calibration):
    _keys(value, _SOURCE_KEYS)
    require(value == {"bundle_id": bundle_id, "component_ids": list(component_ids), "kind": kind, "calibration": calibration},
            "INVALID_MARKET_ATTRIBUTION")


def _probability_vector(value, length, *, normalized=True):
    require(type(value) is list and len(value) == length and all(_number(item) and 0 <= item <= 1 for item in value),
            "INVALID_PROBABILITIES")
    if normalized:
        require(math.isclose(math.fsum(value), 1.0, rel_tol=0.0, abs_tol=1e-12), "INVALID_PROBABILITY_SUM")


def _market(value, labels, bundle_id, components, kind, calibration):
    _keys(value, ("labels", "probabilities", "source"))
    require(type(value["labels"]) is list and value["labels"] == list(labels), "INVALID_LABEL_ORDER")
    _probability_vector(value["probabilities"], len(labels))
    _source(value["source"], bundle_id, components, kind, calibration)


def validate_prediction(record, plan: ExportPlan) -> None:
    """Validate saved values and attribution, without computing any distribution."""
    _keys(record, SOURCE_RECORD_KEYS)
    require(record["schema_version"] == "development-prediction-output-v1"
            and record["comparison"] in ("identical", "combined") and record["final_test_authorized"] is False
            and record["evidence_mode"] == plan.evidence_mode and record["source_authenticity"] == "not_established"
            and record["artifact_verification"] == ("pinned_local_bytes_verified" if plan.evidence_mode == "development_validation"
                                                    else "synthetic_captured_bytes_verified")
            and record["warnings"] == ["HISTORICAL_RECEIPTS_NOT_VERIFIED", "NOT_FINAL_TEST_PERFORMANCE"], "INVALID_SAVED_PREDICTION")
    bundle = record["bundle_metadata"]
    _keys(bundle, _BUNDLE_KEYS)
    require(_text(bundle["bundle_id"]) and _digest(bundle["selection_manifest_sha256"])
            and _utf8_string(bundle["original_provenance_json"]) and bundle["schema_version"] == "development-inference-bundle-v1"
            and bundle["evidence_mode"] == plan.evidence_mode and bundle["adapter_base_commit"] == ADAPTER_BASE_COMMIT
            and bundle["selected_components"] == [list(pair) for pair in SELECTED]
            and bundle["final_test_authorized"] is False, "INVALID_BUNDLE_METADATA")
    strict_json(bundle["original_provenance_json"].encode("utf-8"))
    artifacts = _pairs(bundle["artifact_hashes"], ("goals", "ou", "wdl"), digests=True)
    _pairs(bundle["runtime_versions"], _RUNTIME_NAMES)
    components = record["component_metadata"]
    require(type(components) is list and len(components) == len(ROLE_IDS), "INVALID_COMPONENT_METADATA")
    for component, (role, component_id) in zip(components, ROLE_IDS.items()):
        _keys(component, _COMPONENT_KEYS)
        parent = "goals" if role.endswith("goals") else "wdl" if role == "wdl_classifier" else "ou"
        names = CS_NAMES if parent == "goals" else CORE_NAMES
        mapping = [] if parent == "goals" else [[0, "H"], [1, "D"], [2, "A"]] if parent == "wdl" else [[0, 0], [1, 1]]
        require(component["component_id"] == component_id and component["role"] == role
                and component["schema_version"] == "inference-component-v1"
                and component["feature_set"] == ("CS" if parent == "goals" else "C")
                and component["raw_features"] == list(names)
                and component["transformed_features"] == [*names, *(name + "__missing" for name in names)]
                and component["scale"] is True and component["class_mapping"] == mapping
                and type(component["class_mapping"]) is list
                and all(type(pair) is list and len(pair) == 2 and type(pair[0]) is int
                        and type(pair[1]) is type(mapping[index][1]) for index, pair in enumerate(component["class_mapping"]))
                and component["preprocessing_id"] == (ROLE_IDS["ou_base"] if parent == "ou" else component_id) + "/preprocess"
                and component["estimator_type"] == ("sklearn.linear_model._glm.glm.PoissonRegressor" if parent == "goals"
                                                      else "sklearn.linear_model._logistic.LogisticRegression")
                and _digest(component["configuration_sha256"]) and _digest(component["code_sha256"])
                and component["base_component_id"] == (ROLE_IDS["ou_base"] if role == "ou_calibrated" else None)
                and component["calibration"] == ("sigmoid" if role == "ou_calibrated" else "none"), "INVALID_COMPONENT_METADATA")
        _keys(component["provenance"], ("source_id", "description", "declared_artifact_sha256"))
        require(component["provenance"] == {"source_id": "selected-artifact/" + parent,
                "description": "Verified capture; historical training provenance retained", "declared_artifact_sha256": artifacts[parent]},
                "INVALID_COMPONENT_PROVENANCE")
    case = record["historical_case"]
    _keys(case, _CASE_KEYS)
    match_id = _identity(case["structured_identity"])
    require(match_id in plan.selection_ids and _partition(case["match_date"]) == "validation_selection"
            and case["partition"] == "validation_selection" and case["history_date_exclusive"] == case["match_date"]
            and case["schema_version"] == "historical-feature-case-v1" and case["final_test_authorized"] is False
            and case["source_data_sha256"] == plan.source_data_sha256
            and case["availability_basis"] == "historical_reconstruction_unverified_receipts"
            and case["feature_names"] == list(HISTORICAL_NAMES)
            and type(case["feature_values"]) is list and len(case["feature_values"]) == len(HISTORICAL_NAMES)
            and all(value is None or _number(value) for value in case["feature_values"]), "INVALID_HISTORICAL_CASE")
    require(_digest(record["case_sha256"]) and record["case_sha256"] == content_sha256(case), "CASE_DIGEST_MISMATCH")
    bid = bundle["bundle_id"]
    _market(record["wdl"], ("H", "D", "A"), bid, (ROLE_IDS["wdl_classifier"],), "selected_classifier_role", "none")
    _market(record["ou"], ("Under", "Over"), bid, (ROLE_IDS["ou_base"], ROLE_IDS["ou_calibrated"]), "selected_classifier_role", "sigmoid")
    poisson = record["poisson"]
    _keys(poisson, _POISSON_KEYS)
    goal_ids = (ROLE_IDS["home_goals"], ROLE_IDS["away_goals"])
    _source(poisson["source"], bid, goal_ids, "poisson_derived", "none")
    require(all(_number(poisson[key]) and poisson[key] > 0 for key in ("expected_home_goals", "expected_away_goals"))
            and type(poisson["K"]) is int and 10 <= poisson["K"] <= 100
            and _number(poisson["tail_mass"]) and 0 <= poisson["tail_mass"] <= 1e-10, "INVALID_POISSON_OUTPUT")
    side = poisson["K"] + 1
    for name in ("raw_matrix", "matrix"):
        require(type(poisson[name]) is list and len(poisson[name]) == side, "INVALID_POISSON_SHAPE")
        for row in poisson[name]:
            _probability_vector(row, side, normalized=False)
    for name in ("home_goal_distribution", "away_goal_distribution"):
        _probability_vector(poisson[name], side)
    _market(poisson["wdl"], ("H", "D", "A"), bid, goal_ids, "poisson_derived", "none")
    _market(poisson["ou"], ("Under", "Over"), bid, goal_ids, "poisson_derived", "none")
    require(type(poisson["top_scorelines"]) is list and len(poisson["top_scorelines"]) == 5, "INVALID_SCORELINES")
    scores = set()
    for score in poisson["top_scorelines"]:
        _keys(score, ("home_goals", "away_goals", "probability"))
        require(all(type(score[key]) is int and 0 <= score[key] <= poisson["K"] for key in ("home_goals", "away_goals"))
                and _number(score["probability"]) and 0 <= score["probability"] <= 1, "INVALID_SCORELINES")
        key = (score["home_goals"], score["away_goals"])
        require(key not in scores, "DUPLICATE_SCORELINE")
        scores.add(key)


def _csv_number(value, *, integer=False, nullable=False):
    require(type(value) is str, "INVALID_CSV_VALUE")
    if nullable and value == "":
        return None
    if integer:
        require(re.fullmatch(r"[0-9]+", value) is not None, "INVALID_CSV_COUNT")
        try:
            return int(value)
        except ValueError:
            raise ExportError("INVALID_CSV_COUNT") from None
    require(re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", value) is not None, "INVALID_CSV_NUMBER")
    try:
        parsed = int(value) if re.fullmatch(r"[+-]?[0-9]+", value) else float(value)
    except (ValueError, OverflowError):
        raise ExportError("INVALID_CSV_NUMBER") from None
    require(_number(parsed), "INVALID_CSV_NUMBER")
    return parsed


def _csv_bool(value):
    require(value in ("True", "False") and type(value) is str, "INVALID_CSV_BOOLEAN")
    return value == "True"


def validate_quality(quality, origin, fixture_date) -> None:
    if quality is None:
        require(origin is None, "INVALID_QUALITY_ORIGIN")
        return
    require(origin == "reference_export", "INVALID_QUALITY_ORIGIN")
    _keys(quality, QUALITY_NAMES, "INVALID_QUALITY")
    day = _season_day(fixture_date)
    for side in ("home", "away"):
        for name in ("general_history_count", "venue_history_count", "opponent_history_count", "season_history_count"):
            require(_count(quality[f"{side}_{name}"]), "INVALID_QUALITY")
        require(quality[f"{side}_general_history_count"] == min(5, quality[f"{side}_season_history_count"])
                and quality[f"{side}_venue_history_count"] <= quality[f"{side}_general_history_count"]
                and quality[f"{side}_opponent_history_count"] <= quality[f"{side}_general_history_count"]
                and quality[f"{side}_general_history_count"] <= quality[f"{side}_season_history_count"], "INVALID_QUALITY")
        latest = quality[f"{side}_max_history_date"]
        require((latest is None and quality[f"{side}_season_history_count"] == 0)
                or (latest is not None and quality[f"{side}_season_history_count"] > 0 and _season_day(latest) < day), "INVALID_QUALITY_DATE")
    require(all(_count(quality[name]) for name in QUALITY_NAMES[-4:-1])
            and quality["core_feature_missing_count"] <= len(CORE_NAMES)
            and quality["experimental_feature_missing_count"] <= len(EXPERIMENTAL_NAMES)
            and quality["feature_missing_count"] == quality["core_feature_missing_count"] + quality["experimental_feature_missing_count"]
            and type(quality["core_ready"]) is bool, "INVALID_QUALITY")
    ready = quality["core_feature_missing_count"] == 0 and all(
        quality[f"{side}_general_history_count"] >= 5 and quality[f"{side}_venue_history_count"] >= 3
        and quality[f"{side}_opponent_history_count"] >= 1 for side in ("home", "away")
    )
    require(quality["core_ready"] == ready, "INVALID_QUALITY_READINESS")


def validate_csv_row(kind, row):
    """Decode only documented columns, preserving nullable features and times."""
    aliases = {"matches": "matches.csv", "features": "features-reference.csv", "features_reference": "features-reference.csv",
               "labels": "labels.csv", "partitions": "partitions.csv"}
    name = aliases.get(kind, kind)
    schemas = {"matches.csv": MATCH_FIELDS, "features-reference.csv": REFERENCE_FIELDS, "labels.csv": LABEL_FIELDS, "partitions.csv": PARTITION_FIELDS}
    require(name in schemas, "INVALID_CSV_KIND")
    _keys(row, schemas[name], "CSV_SCHEMA_MISMATCH")
    require(all(_utf8_string(value) for value in row.values()) and _text(row["match_id"]), "INVALID_CSV_VALUE")
    decoded = dict(row)
    if name != "labels.csv":
        require(row["season"] == "2023/24", "INVALID_IDENTITY")
        _season_day(row["match_date"])
    if name in ("matches.csv", "features-reference.csv"):
        match_id = _identity({"competition": row.get("competition_id", "EPL"), "season": row["season"],
                              "home_team_id": row["home_team_id"], "away_team_id": row["away_team_id"]})
        require(row["match_id"] == match_id, "INVALID_IDENTITY")
    if name in ("matches.csv", "labels.csv"):
        for key in ("home_goals", "away_goals"):
            decoded[key] = _csv_number(row[key], integer=True)
        expected = "H" if decoded["home_goals"] > decoded["away_goals"] else "A" if decoded["home_goals"] < decoded["away_goals"] else "D"
        require(row["result"] == expected, "OUTCOME_SCORE_CONFLICT")
    if name == "matches.csv":
        require(_text(row["source_file"]) and all(bool(row[key].strip())
                and all(ord(char) >= 32 or char in "\r\n" for char in row[key])
                for key in ("home_team_name", "away_team_name")), "INVALID_CSV_TEXT")
        decoded["source_row"] = _csv_number(row["source_row"], integer=True)
        require(decoded["source_row"] >= 2, "INVALID_SOURCE_ROW")
        decoded["result_derived"] = _csv_bool(row["result_derived"])
        require(row["kickoff_at_utc"] == "", "UNSUPPORTED_HISTORICAL_TIMESTAMP")
        decoded["kickoff_at_utc"] = None
        source_time = row["kickoff_time_source"]
        require((source_time == "" and row["time_precision"] == "date_only")
                or (re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", source_time) is not None
                    and row["time_precision"] == "time_present_timezone_unverified"), "INVALID_TIME_PRECISION")
        decoded["kickoff_time_source"] = source_time or None
        for side in ("home", "away"):
            for suffix in ("shots", "shots_on_target"):
                decoded[f"{side}_{suffix}"] = _csv_number(row[f"{side}_{suffix}"], integer=True, nullable=True)
            shots, target = decoded[f"{side}_shots"], decoded[f"{side}_shots_on_target"]
            require(shots is None or target is None or target <= shots, "INVALID_SHOTS")
    elif name == "labels.csv":
        decoded["over_2_5"] = _csv_number(row["over_2_5"], integer=True)
        require(decoded["over_2_5"] in (0, 1) and decoded["over_2_5"] == int(decoded["home_goals"] + decoded["away_goals"] > 2), "OUTCOME_LABEL_CONFLICT")
    elif name == "partitions.csv":
        require(row["split"] == "validation" and _text(row["split_status"])
                and row["partition"] == _partition(row["match_date"]), "INVALID_PARTITION")
    else:
        require(row["feature_as_of"] == row["match_date"] + " start-of-date; source calendar"
                and row["availability_basis"] == "reconstructed_prior_date_not_publication_verified", "INVALID_REFERENCE_AVAILABILITY")
        for key in HISTORICAL_NAMES:
            decoded[key] = _csv_number(row[key], nullable=True)
        missing_quality = all(row[key] == "" for key in QUALITY_NAMES)
        for key in QUALITY_NAMES:
            if missing_quality:
                decoded[key] = None
            elif key.endswith("max_history_date"):
                decoded[key] = row[key] or None
            elif key == "core_ready":
                decoded[key] = _csv_bool(row[key])
            else:
                decoded[key] = _csv_number(row[key], integer=True)
        if not missing_quality:
            quality = {key: decoded[key] for key in QUALITY_NAMES}
            validate_quality(quality, "reference_export", row["match_date"])
            require(quality["core_feature_missing_count"] == sum(decoded[key] is None for key in CORE_NAMES)
                    and quality["experimental_feature_missing_count"] == sum(decoded[key] is None for key in EXPERIMENTAL_NAMES), "QUALITY_FEATURE_CONFLICT")
    return decoded


def _preprocessing(value, names, expected_rows):
    _keys(value, ("fallback_columns", "fit_rows", "medians", "scale", "scaler_mean", "scaler_scale", "transformed_columns"))
    require(type(value["fallback_columns"]) is list and all(type(item) is str for item in value["fallback_columns"])
            and len(value["fallback_columns"]) == len(set(value["fallback_columns"]))
            and set(value["fallback_columns"]) <= set(names) and type(value["fit_rows"]) is int
            and value["fit_rows"] == expected_rows and value["fit_rows"] > 0 and value["scale"] is True
            and value["transformed_columns"] == [*names, *(name + "__missing" for name in names)], "INVALID_PREPROCESSING_METADATA")
    for key in ("medians", "scaler_mean", "scaler_scale"):
        require(type(value[key]) is list and len(value[key]) == len(names) and all(_number(item) for item in value[key]), "INVALID_PREPROCESSING_METADATA")
    require(all(item > 0 for item in value["scaler_scale"]), "INVALID_PREPROCESSING_METADATA")


def validate_metadata(inputs, plan: ExportPlan) -> None:
    """Validate pinned metadata by value; referenced paths are never opened."""
    required = ("case-manifest.json", "input-manifest.json", "provenance.json", "selection_manifest-v1.json",
                "selection_review_freeze-v1.json", "feature_sets-v1.json", "validation_selection-v1.json")
    require(type(inputs) is dict and set(required) <= set(inputs), "MISSING_SOURCE_METADATA")
    pins = {pin.name: pin for pin in plan.sources}
    roster = {"validation_selection": list(plan.selection_ids), "validation_calibration": list(plan.calibration_ids)}
    roster_hashes = {key: roster_sha256(ids) for key, ids in roster.items()}
    counts = {key: len(ids) for key, ids in roster.items()}
    case = inputs["case-manifest.json"]
    _keys(case, ("schema_version", "selection_rule", "counts", "ids", "ordered_id_sha256", "final_test_authorized", "evidence_mode"))
    require(case["schema_version"] == "stage1c-case-manifest-v1" and case["selection_rule"] == "all_ordered_by_date_then_id"
            and case["ids"] == roster and case["ordered_id_sha256"] == roster_hashes and case["counts"] == counts
            and all(type(value) is int for value in case["counts"].values())
            and case["evidence_mode"] == plan.evidence_mode and case["final_test_authorized"] is False, "CASE_ROSTER_MISMATCH")
    manifest = inputs["input-manifest.json"]
    _keys(manifest, ("schema_version", "base_commit", "final_test_authorized", "input_origin", "selected_components", "payloads",
                     "metadata", "runtime_versions", "partition_counts", "ordered_id_sha256", "limitations"))
    require(manifest["schema_version"] == "stage1c-input-manifest-v2" and manifest["base_commit"] == ADAPTER_BASE_COMMIT
            and manifest["final_test_authorized"] is False and manifest["selected_components"] == dict(SELECTED)
            and manifest["input_origin"] == ("frozen_development_inputs" if plan.evidence_mode == "development_validation" else "synthetic_fixture")
            and manifest["partition_counts"] == {"calibration": len(plan.calibration_ids), "selection": len(plan.selection_ids)}
            and all(type(value) is int for value in manifest["partition_counts"].values())
            and manifest["ordered_id_sha256"] == roster_hashes and type(manifest["limitations"]) is list
            and all(_text(item) for item in manifest["limitations"]), "INVALID_INPUT_MANIFEST")
    _keys(manifest["runtime_versions"], _RUNTIME_NAMES)
    require(all(_text(value) for value in manifest["runtime_versions"].values()), "INVALID_RUNTIME_METADATA")
    metadata_names = ("aliases", "config", "features", "freeze", "selection", "source", "splits", "validation_config", "validation_metrics")
    _keys(manifest["metadata"], metadata_names)
    companions = {"features": "feature_sets-v1.json", "freeze": "selection_review_freeze-v1.json", "selection": "selection_manifest-v1.json", "validation_config": "validation_selection-v1.json"}
    for key, binding in manifest["metadata"].items():
        _keys(binding, ("path", "sha256"))
        require(_text(binding["path"]) and _digest(binding["sha256"]), "INVALID_METADATA_BINDING")
        if key in companions:
            require(binding["sha256"] == pins[companions[key]].sha256, "COMPANION_DIGEST_BINDING_MISMATCH")
    payloads = manifest["payloads"]
    require(type(payloads) is list and len(payloads) == 4, "INVALID_RECORDED_PAYLOAD_BINDINGS")
    payload_map = {}
    for payload in payloads:
        _keys(payload, ("identifier", "path", "sha256", "size"))
        require(payload["identifier"] in ("season_2023_24", "goals", "ou", "wdl")
                and payload["identifier"] not in payload_map and _text(payload["path"])
                and _digest(payload["sha256"]) and type(payload["size"]) is int and payload["size"] > 0, "INVALID_RECORDED_PAYLOAD_BINDINGS")
        payload_map[payload["identifier"]] = payload
    require(payload_map["season_2023_24"]["sha256"] == plan.source_data_sha256, "SOURCE_DATA_BINDING_MISMATCH")
    provenance = inputs["provenance.json"]
    _keys(provenance, ("availability_basis", "cleaning", "reference", "source", "evidence_mode", "final_test_authorized"))
    require(provenance["availability_basis"] == "historical_reconstruction_unverified_receipts"
            and provenance["evidence_mode"] == plan.evidence_mode and provenance["final_test_authorized"] is False, "INVALID_SOURCE_PROVENANCE")
    _keys(provenance["cleaning"], ("counts", "warnings"))
    _keys(provenance["cleaning"]["counts"], _COUNTS_KEYS)
    clean_counts = provenance["cleaning"]["counts"]
    expected_rows = len(plan.selection_ids) + len(plan.calibration_ids)
    require(all(_count(clean_counts[key]) for key in _COUNTS_KEYS[:-1])
            and clean_counts["original_row_count"] == clean_counts["accepted_row_count"] == expected_rows
            and clean_counts["quarantined_row_count"] == clean_counts["duplicate_row_count"] == 0
            and type(clean_counts["quarantine_reasons"]) is dict and not clean_counts["quarantine_reasons"]
            and type(provenance["cleaning"]["warnings"]) is list
            and len(provenance["cleaning"]["warnings"]) == clean_counts["warning_count"], "INVALID_CLEANING_PROVENANCE")
    for warning in provenance["cleaning"]["warnings"]:
        _keys(warning, ("season", "source_file", "source_row", "reason", "detail"))
        require(warning["season"] == "2023/24" and _text(warning["source_file"]) and _count(warning["source_row"])
                and _text(warning["reason"]) and type(warning["detail"]) is str, "INVALID_SOURCE_WARNING")
    _keys(provenance["reference"], ("commit", "sha256", "dependencies"))
    reference = provenance["reference"]
    require(_commit(reference["commit"]) and _digest(reference["sha256"])
            and reference["dependencies"] == ["collections", "datetime", "itertools"], "INVALID_REFERENCE_METADATA")
    source_required = ("season", "filename", "sha256", "retrieved_at_utc")
    source_allowed = set(source_required) | set(_COUNTS_KEYS) | {
        "accepted_row_count", "columns", "configuration_version", "dataset_version", "encoding", "resolved_url", "source_url",
    }
    _allowed_keys(provenance["source"], source_required, source_allowed)
    source = provenance["source"]
    require(source["season"] == "2023/24" and _text(source["filename"])
            and source["sha256"] == plan.source_data_sha256, "SOURCE_DATA_BINDING_MISMATCH")
    _instant(source["retrieved_at_utc"])
    for key in _COUNTS_KEYS:
        if key in source:
            require(source[key] == clean_counts[key] and type(source[key]) is type(clean_counts[key]), "INVALID_SOURCE_COUNTS")
    if "columns" in source:
        require(type(source["columns"]) is list and all(_text(item) for item in source["columns"])
                and len(source["columns"]) == len(set(source["columns"])), "INVALID_SOURCE_COLUMNS")
    selection = inputs["selection_manifest-v1.json"]
    selection_required = ("schema_version", "artifact_hashes", "artifact_roles", "feature_columns", "output_orders", "partitions",
                          "preprocessing_metadata", "provenance", "selected_components", "final_test_authorized")
    _allowed_keys(selection, selection_required, _SELECTION_KEYS)
    require(selection["schema_version"] == "validation-selection-v1" and selection["final_test_authorized"] is False,
            "INVALID_SELECTION_METADATA")
    for key in ("artifact_hashes", "artifact_roles", "feature_columns", "selected_components"):
        _keys(selection[key], ("goals", "ou", "wdl"))
    require(selection["artifact_roles"] == {key: key for key in ("goals", "ou", "wdl")}
            and selection["feature_columns"] == {"goals": list(CS_NAMES), "ou": list(CORE_NAMES), "wdl": list(CORE_NAMES)}
            and selection["artifact_hashes"] == {key: payload_map[key]["sha256"] for key in ("goals", "ou", "wdl")}
            and selection["output_orders"] == {"goals": ["home_goals", "away_goals"], "ou": [0, 1], "wdl": ["H", "D", "A"]}
            and all(type(item) is int for item in selection["output_orders"]["ou"]), "INVALID_SELECTION_BINDINGS")
    for role, selected_id in SELECTED:
        chosen = selection["selected_components"][role]
        _allowed_keys(chosen, ("id", "family", "feature_set", "task", "variant"),
                      ("id", "family", "feature_set", "task", "variant", "eligible", "feature_count", "fit_warnings", "metrics", "parameters", "reason", "status"))
        require(chosen["id"] == selected_id and chosen["task"] == role
                and chosen["family"] == ("poisson" if role == "goals" else "lr")
                and chosen["feature_set"] == ("CS" if role == "goals" else "C")
                and chosen["variant"] == ("sigmoid" if role == "ou" else "raw"), "INVALID_SELECTED_COMPONENT")
        if "feature_count" in chosen:
            require(type(chosen["feature_count"]) is int and chosen["feature_count"] == (25 if role == "goals" else 21), "INVALID_SELECTED_COMPONENT")
    _keys(selection["partitions"], ("train", "calibration", "selection"))
    train = selection["partitions"]["train"]
    _keys(train, ("rows", "seasons"))
    require(type(train["rows"]) is int and train["rows"] > 0 and type(train["seasons"]) is list
            and bool(train["seasons"])
            and all(type(item) is str and re.fullmatch(r"20[0-9]{2}/[0-9]{2}", item) for item in train["seasons"])
            and len(train["seasons"]) == len(set(train["seasons"])), "INVALID_TRAIN_METADATA")
    require(train["seasons"] == sorted(train["seasons"])
            and all(int(item[5:]) == (int(item[:4]) + 1) % 100 and int(item[:4]) < 2023
                    for item in train["seasons"]), "INVALID_TRAIN_METADATA")
    for role, operator, count in (("calibration", "<2024-01-01", len(plan.calibration_ids)), ("selection", ">=2024-01-01", len(plan.selection_ids))):
        partition = selection["partitions"][role]
        _keys(partition, ("date_operator", "rows", "season"))
        require(partition == {"date_operator": operator, "rows": count, "season": "2023/24"}
                and type(partition["rows"]) is int, "INVALID_SELECTION_PARTITION")
    preprocessing = selection["preprocessing_metadata"]
    _keys(preprocessing, ("goals", "ou", "wdl"))
    for role, names, children in (("goals", CS_NAMES, ("home_goals", "away_goals")), ("ou", CORE_NAMES, ("ou",)), ("wdl", CORE_NAMES, ("wdl",))):
        _keys(preprocessing[role], children)
        for child in children:
            _preprocessing(preprocessing[role][child], names, train["rows"])
    require(type(selection["provenance"]) is dict and selection["provenance"].get("working_tree_dirty") is True, "INVALID_FITTED_PROVENANCE")
    if "final_test_unopened" in selection:
        require(selection["final_test_unopened"] is True, "INVALID_FINAL_TEST_FLAG")
    freeze = inputs["selection_review_freeze-v1.json"]
    _keys(freeze, ("artifact_hashes", "candidate_coverage", "candidate_resolution_ledger_sha256", "final_test_authorized", "final_test_unopened",
                   "review", "schema_version", "selected_components", "selection_commit", "selection_manifest_sha256", "status", "unresolved", "validation_replay_sha256"))
    require(freeze["schema_version"] == "selection-review-freeze-v1" and freeze["status"] == "selection_frozen"
            and freeze["final_test_authorized"] is False and freeze["final_test_unopened"] is True
            and freeze["artifact_hashes"] == selection["artifact_hashes"] and freeze["selected_components"] == dict(SELECTED)
            and freeze["selection_manifest_sha256"] == pins["selection_manifest-v1.json"].sha256
            and _commit(freeze["selection_commit"]) and _digest(freeze["candidate_resolution_ledger_sha256"])
            and _digest(freeze["validation_replay_sha256"]) and _count(freeze["candidate_coverage"])
            and type(freeze["unresolved"]) is int and freeze["unresolved"] == 0, "INVALID_SELECTION_FREEZE")
    _keys(freeze["review"], ("actionable_critical", "actionable_important", "actionable_minor", "evidence", "passed"))
    require(all(_count(freeze["review"][key]) for key in ("actionable_critical", "actionable_important", "actionable_minor"))
            and freeze["review"]["passed"] is True and _text(freeze["review"]["evidence"]), "INVALID_FREEZE_REVIEW")
    features = inputs["feature_sets-v1.json"]
    _keys(features, ("version", "core", "shots", "opponent_adjusted", "feature_sets", "transformed_columns", "metadata_as_inputs"))
    sets = {"C": list(CORE_NAMES), "CS": list(CS_NAMES), "CO": list(CORE_NAMES + OPPONENT_NAMES), "CSO": list(CS_NAMES + OPPONENT_NAMES)}
    require(features["version"] == "feature-sets-v1" and features["core"] == list(CORE_NAMES)
            and features["shots"] == list(SHOTS_NAMES) and features["opponent_adjusted"] == list(OPPONENT_NAMES)
            and features["feature_sets"] == sets and features["metadata_as_inputs"] is False
            and features["transformed_columns"] == {key: [*names, *(name + "__missing" for name in names)] for key, names in sets.items()}, "INVALID_FEATURE_CONFIG")
    validation = inputs["validation_selection-v1.json"]
    _allowed_keys(validation, ("cutoff", "calibration_rows", "selection_rows", "calibration_api", "final_test_authorized", "base_refit_on_validation"), _VALIDATION_CONFIG_KEYS)
    require(validation["cutoff"] == "2024-01-01" and type(validation["calibration_rows"]) is int
            and validation["calibration_rows"] == len(plan.calibration_ids) and type(validation["selection_rows"]) is int
            and validation["selection_rows"] == len(plan.selection_ids) and validation["final_test_authorized"] is False
            and validation["base_refit_on_validation"] is False
            and validation["calibration_api"] == "CalibratedClassifierCV(FrozenEstimator(pipeline), method='sigmoid', ensemble=False, n_jobs=1)", "INVALID_VALIDATION_CONFIG")
    if plan.evidence_mode == "development_validation":
        require(reference["commit"] == "3d64d116a7e69c4fa342e35a263cc7271824aac7"
                and reference["sha256"] == "d14f9a884a15c8c252e9099dde3e415fa2e5a873a235554cbff2445394307494"
                and freeze["selection_commit"] == "f69a3f2cf4f6569765507dfba7ff9c2955443f49"
                and selection["provenance"].get("code_commit") == "af1b18e787063996482bb1d385a68e8641ace45f"
                and train == {"rows": 3040, "seasons": [f"{year}/{str(year + 1)[-2:]}" for year in range(2015, 2023)]}, "REAL_PROVENANCE_BINDING_MISMATCH")
        recorded = selection["provenance"].get("source_and_config_hashes")
        require(type(recorded) is dict
                and recorded.get("config/experiments/feature_sets-v1.json") == pins["feature_sets-v1.json"].sha256
                and recorded.get("config/experiments/validation_selection-v1.json") == pins["validation_selection-v1.json"].sha256,
                "REAL_CONFIG_BINDING_MISMATCH")


def validate_record_metadata(record, inputs) -> None:
    selection = inputs["selection_manifest-v1.json"]
    manifest = inputs["input-manifest.json"]
    bundle = record["bundle_metadata"]
    require(dict(bundle["artifact_hashes"]) == selection["artifact_hashes"]
            and bundle["selection_manifest_sha256"] == manifest["metadata"]["selection"]["sha256"]
            and dict(bundle["runtime_versions"]) == manifest["runtime_versions"]
            and strict_json(bundle["original_provenance_json"].encode("utf-8")) == selection["provenance"], "RECORD_METADATA_BINDING_MISMATCH")
    for component in record["component_metadata"]:
        require(component["configuration_sha256"] == content_sha256(selection["feature_columns"])
                and component["code_sha256"] == content_sha256(selection["provenance"]), "COMPONENT_CONFIG_BINDING_MISMATCH")


_REAL_EVIDENCE_ROOT = Path("C:/Users/Admin/AppData/Local/Temp/fyp-stage1c-real-execution-20260928-010837")
_REAL_REPOSITORY_ROOT = Path("C:/Users/Admin/Documents/ChatGPT/fyp")
REAL_SOURCE_PINS = (
    SourcePin("application-results.jsonl", _REAL_EVIDENCE_ROOT / "application-results.jsonl", 13079670, "444f67fc42334145aa804b7f264481025e858b78e3c715e4598b2b886859cb37"),
    SourcePin("case-manifest.json", _REAL_EVIDENCE_ROOT / "case-manifest.json", 17243, "e7c8e7673a4f39d98ad94aa3e137c3dbc7923a7a28c39cd1ff7e7d5f50044f23"),
    SourcePin("input-manifest.json", _REAL_EVIDENCE_ROOT / "input-manifest.json", 3510, "a490f5e6f0b2c3c4ea6ace92941d35d94c69d294a2c5f986283ccb59e5bbf39f"),
    SourcePin("matches.csv", _REAL_EVIDENCE_ROOT / "inputs/validation-2023-24/matches.csv", 70630, "6e07d2c2b6deb4cd8f97997d64765cedd06811c7493059eac49de59862a5768c"),
    SourcePin("features-reference.csv", _REAL_EVIDENCE_ROOT / "inputs/validation-2023-24/features-reference.csv", 159043, "ef4fe0517f5a8b287b9a684402784df673dc11b05fa8b814b3b408643782e63e"),
    SourcePin("labels.csv", _REAL_EVIDENCE_ROOT / "inputs/validation-2023-24/labels.csv", 16312, "979052e334eed6d0e5a5dc046cae2fa38f6ea5501217b5c11da2b33c078baff1"),
    SourcePin("partitions.csv", _REAL_EVIDENCE_ROOT / "inputs/validation-2023-24/partitions.csv", 51293, "ef7656adf61ffdab21283cc32b581df86fc8978b90c115213bed57254a143088"),
    SourcePin("provenance.json", _REAL_EVIDENCE_ROOT / "inputs/validation-2023-24/provenance.json", 3038, "1589fb734c18229d67a8686637aab25312baafa39717ba712e62654d850cefb4"),
    SourcePin("selection_manifest-v1.json", _REAL_REPOSITORY_ROOT / "reports/increment2-v1/published/selection_manifest-v1.json", 27232, "ab5965ecca7c2db7f4e807a76e7b412f7c0dc9ea0d40b91a882f08701f082973"),
    SourcePin("selection_review_freeze-v1.json", _REAL_REPOSITORY_ROOT / "reports/increment2-v1/published/selection_review_freeze-v1.json", 1247, "6db030f610a8d20d5e3b7735c641be6f7287fcd24a9d7fd78ebaa1442fb5e275"),
    SourcePin("feature_sets-v1.json", _REAL_REPOSITORY_ROOT / "config/experiments/feature_sets-v1.json", 11202, "50cfacef928c1cb188ff467a0fd2be40dd38ebd8100573a23dfdf6be5b78800a"),
    SourcePin("validation_selection-v1.json", _REAL_REPOSITORY_ROOT / "config/experiments/validation_selection-v1.json", 1803, "6140855c16236284b3e37005fc2b075223aa782cd614f9686db556dcd56894ee"),
)
