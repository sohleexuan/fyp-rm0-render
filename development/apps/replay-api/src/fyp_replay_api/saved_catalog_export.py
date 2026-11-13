"""Offline P3 capture and export. No API, modeling, database or publication imports.

Only explicitly pinned saved files are acquired. Mapping consumes immutable
buffers; a candidate is independent of P2's synthetic publisher. The command-line
real-data gate requires a separately reviewed operator authorization document.
No authorization document is issued by this module.
"""
from __future__ import annotations

import argparse
import base64
import csv
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import stat
from types import SimpleNamespace
import uuid

from . import saved_catalog_contracts as contracts
from .saved_catalog_contracts import (
    CandidateCatalog, CapturedSources, ExportError, ExportPlan, ExportReceipt,
    canonical_bytes, content_sha256, roster_sha256, sha256, strict_json,
)

PAYLOAD_MEMBERS = (
    "fixtures.jsonl", "input-snapshots.jsonl", "predictions.jsonl",
    "actual-results.jsonl", "model-versions.json", "feature-definitions.json",
    "source-records.jsonl",
)
ALL_MEMBERS = ("manifest.json",) + PAYLOAD_MEMBERS
MAX_RECORD = 256 * 1024
MAX_MANIFEST = 2 * 1024 * 1024
MAX_GENERATED = 4 * 1024 * 1024
MAX_CANDIDATE = 32 * 1024 * 1024
MAX_CAPTURE = 16 * 1024 * 1024
SOURCE_NAMES = (
    "application-results.jsonl", "case-manifest.json", "input-manifest.json",
    "matches.csv", "features-reference.csv", "labels.csv", "partitions.csv",
    "provenance.json", "selection_manifest-v1.json", "selection_review_freeze-v1.json",
    "feature_sets-v1.json", "validation_selection-v1.json",
)
JSON_SOURCES = tuple(name for name in SOURCE_NAMES if not name.endswith((".csv", ".jsonl")))
QUALITY_FIELDS = tuple(f"{side}_{suffix}" for side in ("home", "away") for suffix in (
    "general_history_count", "venue_history_count", "opponent_history_count",
    "season_history_count", "max_history_date",
)) + ("core_feature_missing_count", "experimental_feature_missing_count", "feature_missing_count", "core_ready")
EVIDENCE_LABEL = contracts.HISTORICAL_REPLAY_LABEL
LIMITATIONS = contracts.CATALOG_LIMITATIONS


def _fail(code: str) -> None:
    raise ExportError(code)


def _stamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def _path(path: Path | str) -> Path:
    return contracts.validate_path_spelling(path)


def _identity(info: os.stat_result) -> tuple:
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns,
            getattr(info, "st_nlink", 0), getattr(info, "st_file_attributes", 0))


def _ancestors(path: Path, *, file: bool = True) -> tuple:
    """Reject all observed redirections, including Windows junction/reparse parents."""
    path = _path(path)
    nodes = tuple(reversed(path.parents)) + (path,)
    observed = []
    for index, node in enumerate(nodes):
        try:
            info = os.lstat(node)
        except OSError:
            _fail("PATH_UNAVAILABLE")
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400 or node.is_symlink() or node.is_junction():
            _fail("REDIRECTED_PATH")
        last = index == len(nodes) - 1
        if last and file:
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                _fail("NON_ORDINARY_FILE")
        elif not stat.S_ISDIR(info.st_mode):
            _fail("NON_ORDINARY_DIRECTORY")
        observed.append((str(node), info.st_dev, info.st_ino, info.st_mode,
                         getattr(info, "st_file_attributes", 0)))
    return tuple(observed)


def _capture(path: Path, length: int, expected: str, *, ceiling: int) -> tuple[bytes, dict]:
    """Check size/hash and within-capture identity before exposing bytes to a parser."""
    if type(length) is not int or not 0 <= length <= ceiling:
        _fail("SOURCE_SIZE_LIMIT")
    parents = _ancestors(path)
    before = os.lstat(path)
    leaf = (str(path), before.st_dev, before.st_ino, before.st_mode,
            getattr(before, "st_file_attributes", 0))
    if leaf != parents[-1] or parents != _ancestors(path):
        _fail("SOURCE_IDENTITY_CHANGED")
    if before.st_size != length:
        _fail("SOURCE_SIZE_MISMATCH")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError:
        _fail("SOURCE_OPEN_FAILED")
    try:
        opened = os.fstat(descriptor)
        if (not stat.S_ISREG(opened.st_mode) or _identity(opened) != _identity(before)
                or parents != _ancestors(path)):
            _fail("SOURCE_IDENTITY_CHANGED")
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            raw = stream.read(length + 1)
        closed = os.fstat(descriptor)
    finally:
        os.close(descriptor)
    if len(raw) != length:
        _fail("SOURCE_SIZE_MISMATCH")
    if sha256(raw) != expected:
        _fail("SOURCE_HASH_MISMATCH")
    try:
        after = os.lstat(path)
    except OSError:
        _fail("SOURCE_IDENTITY_CHANGED")
    # On this Windows interpreter lstat ctime is creation time while fstat ctime
    # can be last-write time. Compare shared identity fields across APIs and each
    # API's ctime only against its own corresponding observation.
    if (_identity(before) != _identity(closed) or _identity(before) != _identity(after)
            or before.st_ctime_ns != after.st_ctime_ns or opened.st_ctime_ns != closed.st_ctime_ns
            or parents != _ancestors(path)):
        _fail("SOURCE_IDENTITY_CHANGED")
    return raw, {"path": str(path), "length": len(raw), "sha256": expected,
                 "device": before.st_dev, "file_id": before.st_ino,
                 "mtime_ns": before.st_mtime_ns, "lstat_ctime_ns": before.st_ctime_ns,
                 "fstat_ctime_ns": opened.st_ctime_ns, "within_capture_stable": True}


def _pins(plan: ExportPlan) -> dict:
    pins = {pin.name: pin for pin in plan.sources}
    if len(pins) != len(plan.sources) or set(pins) != set(SOURCE_NAMES):
        _fail("SOURCE_SET_MISMATCH")
    if len({str(_path(pin.path)).casefold() for pin in plan.sources}) != len(plan.sources):
        _fail("DUPLICATE_SOURCE_PATH")
    if sum(pin.length for pin in plan.sources) > MAX_CAPTURE:
        _fail("SOURCE_SIZE_LIMIT")
    for name, pin in pins.items():
        ceiling = 13079670 if name == "application-results.jsonl" else 65536 if name.endswith(".json") else MAX_GENERATED
        if type(pin.length) is not int or not 0 <= pin.length <= ceiling:
            _fail("SOURCE_SIZE_LIMIT")
    # Real pins cannot be impersonated by a synthetic test plan.
    real_paths = {str(pin.path).casefold() for pin in contracts.REAL_SOURCE_PINS}
    if plan.evidence_mode == "synthetic_validation" and any(str(pin.path).casefold() in real_paths for pin in plan.sources):
        _fail("REAL_CAPTURE_NOT_AUTHORIZED")
    return pins


def capture_sources(plan: ExportPlan) -> CapturedSources:
    """Acquire only twelve reviewed pins. No referenced model/data path is followed."""
    pins = _pins(plan)
    buffers, observations = [], []
    for name in SOURCE_NAMES:
        pin = pins[name]
        ceiling = 13079670 if name == "application-results.jsonl" else 65536 if name.endswith(".json") else MAX_GENERATED
        raw, observed = _capture(_path(pin.path), pin.length, pin.sha256, ceiling=ceiling)
        buffers.append((name, raw))
        observations.append(dict(observed, name=name))
    return CapturedSources(tuple(buffers), tuple(observations))


def _buffers(captured: CapturedSources, plan: ExportPlan) -> dict[str, bytes]:
    pins = _pins(plan)
    buffers = dict(captured.buffers)
    if len(buffers) != len(captured.buffers) or set(buffers) != set(pins):
        _fail("SOURCE_SET_MISMATCH")
    for name, raw in buffers.items():
        if type(raw) is not bytes or len(raw) != pins[name].length:
            _fail("SOURCE_SIZE_MISMATCH")
        if sha256(raw) != pins[name].sha256:
            _fail("SOURCE_HASH_MISMATCH")
    return buffers


def _span(raw: bytes, name: str, digest: str, number: int, offset: int, *, private: bool = False, header: bytes | None = None) -> dict:
    terminator = "CRLF" if raw.endswith(b"\r\n") else "LF" if raw.endswith(b"\n") else "none"
    text = raw[:-2] if terminator == "CRLF" else raw[:-1] if terminator == "LF" else raw
    binding = {"source_name": name, "source_file_sha256": digest, "row_number": number,
               "byte_offset": offset, "byte_length": len(raw), "line_sha256": sha256(raw),
               "record_text_sha256": sha256(text), "terminator": terminator}
    if private:
        binding["row_bytes_b64"] = base64.b64encode(raw).decode("ascii")
        if header is not None:
            binding["header_bytes_b64"] = base64.b64encode(header).decode("ascii")
    return binding


def _json_lines(raw: bytes, name: str, digest: str) -> list[tuple[dict, dict, bytes]]:
    result, offset = [], 0
    for number, line in enumerate(raw.splitlines(keepends=True), 1):
        if not line.strip() or len(line) > MAX_RECORD:
            _fail("JSONL_RECORD_LIMIT")
        value = strict_json(line)
        if type(value) is not dict:
            _fail("INVALID_JSONL_RECORD")
        result.append((value, _span(line, name, digest, number, offset), line))
        offset += len(line)
    return result


def _csv_records(raw: bytes, name: str, digest: str, fields: tuple[str, ...]) -> list[tuple[dict, dict]]:
    lines = raw.splitlines(keepends=True)
    if not lines or any(len(line) > MAX_RECORD for line in lines):
        _fail("CSV_RECORD_LIMIT")
    try:
        decoded = [line.decode("utf-8", errors="strict") for line in lines]
        reader = csv.reader(decoded, strict=True)
        header = next(reader)
        header_end = reader.line_num
        if tuple(header) != fields or len(set(header)) != len(header):
            _fail("CSV_SCHEMA_MISMATCH")
        header_bytes = b"".join(lines[:header_end])
        positions = [0]
        for line in lines:
            positions.append(positions[-1] + len(line))
        start = header_end
        records = []
        for row in reader:
            end = reader.line_num
            span = b"".join(lines[start:end])
            if len(row) != len(fields) or not row or len(span) > MAX_RECORD:
                _fail("CSV_SCHEMA_MISMATCH")
            records.append((dict(zip(fields, row, strict=True)),
                            _span(span, name, digest, start + 1, positions[start], private=True, header=header_bytes)))
            start = end
        return records
    except (UnicodeDecodeError, csv.Error, StopIteration):
        _fail("INVALID_CSV")


def _records(raw: bytes) -> list[dict]:
    values = [value for value, _, _ in _json_lines(raw, "candidate", sha256(raw))]
    if _jsonl(values) != raw:
        _fail("GENERATED_ENCODING_MISMATCH")
    return values


def _file(value) -> bytes:
    return canonical_bytes(value) + b"\n"


def _jsonl(values) -> bytes:
    return b"".join(_file(value) for value in values)


def _uuid(plan: ExportPlan, kind: str, value) -> str:
    return str(uuid.uuid5(uuid.UUID(plan.export_id), kind + ":" + canonical_bytes(value).decode("utf-8")))


def _envelope(plan: ExportPlan) -> dict:
    return {"catalog_id": plan.export_id, "catalog_revision": plan.export_id,
            "evidence_mode": plan.evidence_mode, "final_test_authorized": False}


def _projection_record(identifier: str, projection: dict) -> dict:
    return {"id": identifier, "sha256": content_sha256(projection)}


def _model_identity(record: dict, pins: dict) -> dict:
    return {"bundle_metadata": record["bundle_metadata"], "component_metadata": record["component_metadata"],
            "selection_review_freeze_sha256": pins["selection_review_freeze-v1.json"].sha256,
            "feature_sets_sha256": pins["feature_sets-v1.json"].sha256,
            "validation_selection_sha256": pins["validation_selection-v1.json"].sha256}


def _model_projection(record: dict, model_id: str, plan: ExportPlan) -> dict:
    components = []
    for component in record["component_metadata"]:
        goal = component["role"] in ("home_goals", "away_goals")
        components.append({"component_id": component["component_id"], "role": component["role"],
                           "family": "poisson" if goal else "lr", "calibration": component["calibration"],
                           "feature_set": component["feature_set"], "raw_features": component["raw_features"],
                           "raw_feature_count": len(component["raw_features"]),
                           "transformed_feature_count": len(component["transformed_features"]),
                           "output_labels": [] if goal else ["H", "D", "A"] if component["role"] == "wdl_classifier" else ["Under", "Over"]})
    bundle = record["bundle_metadata"]
    return dict(_envelope(plan), schema_version="replay-model-version-v1", model_version_id=model_id,
                bundle_id=bundle["bundle_id"], artifact_verification=record["artifact_verification"],
                artifact_hashes=bundle["artifact_hashes"], selection_manifest_sha256=bundle["selection_manifest_sha256"],
                components=components, limitations=list(LIMITATIONS))


def _definition(name: str, components: list[dict]) -> dict:
    unit = "days" if "rest_days" in name else "goals" if "goals_" in name else "shots" if "shots" in name else "points_per_game"
    return {"name": name, "unit": unit, "display_label": name.replace("_", " "),
            "used_by_component_ids": [c["component_id"] for c in components if name in c["raw_features"]]}


def _time(case: dict) -> dict:
    return {"match_date": case["match_date"], "history_date_exclusive": case["history_date_exclusive"],
            "availability_basis": case["availability_basis"], "information_cutoff_utc": None,
            "generated_at_utc": None, "original_stored_at_utc": None, "fixture_revision_id": None,
            "kickoff_at_utc": None, "imported_at_utc": None}


def _safe_markets(record: dict) -> dict:
    poisson = record["poisson"]
    # Positive allowlist: neither matrices nor private bundle metadata reach a DTO.
    return {"wdl": record["wdl"], "ou": dict(record["ou"], line=2.5, classification_threshold=0.5), "poisson": {name: poisson[name] for name in (
        "source", "expected_home_goals", "expected_away_goals", "K", "tail_mass", "top_scorelines", "wdl", "ou")}}


def _mapped_records(record, binding, legacy, match, match_binding, reference,
                    reference_binding, label, label_binding, plan, pins):
    """One positive-allowlist mapper, also used to check complete reopened rows."""
    case, envelope = record["historical_case"], _envelope(plan)
    definitions = [_definition(name, record["component_metadata"]) for name in contracts.HISTORICAL_NAMES]
    fixture_key = _uuid(plan, "fixture", case["structured_identity"])
    input_id = _uuid(plan, "input", record["case_sha256"])
    identity = _model_identity(record, pins)
    model_hash = content_sha256(identity)
    model_id = _uuid(plan, "model", model_hash)
    content_hash = content_sha256(record)
    replay_id = _uuid(plan, "prediction", content_hash)
    result_id = _uuid(plan, "outcome", {"identity": case["structured_identity"], "match_date": match["match_date"], "label": label})
    fixture_projection = dict(envelope, fixture_key=fixture_key, identity=case["structured_identity"], legacy_fixture_id=legacy,
                              home_team_name=match["home_team_name"], away_team_name=match["away_team_name"],
                              match_date=match["match_date"], kickoff_at_utc=None, time_precision=match["time_precision"],
                              saved_prediction_available=True, retained_inputs_available=True, actual_result_available=True)
    digest_only = {key: value for key, value in match_binding.items() if not key.endswith("_bytes_b64")}
    fixture = {"fixture_key": fixture_key, "identity": case["structured_identity"], "source_date": match["match_date"],
               "source_binding": digest_only, "retained_time_source": match["kickoff_time_source"],
               "source_file": match["source_file"], "source_row": match["source_row"], "projection": fixture_projection}
    quality = {name: reference[name] for name in QUALITY_FIELDS}
    if all(value is None for value in quality.values()):
        quality, quality_origin = None, None
    else:
        quality_origin = "reference_export"
        contracts.validate_quality(quality, quality_origin, case["match_date"])
    features = [dict(definition, value=value, missing=value is None) for definition, value in zip(definitions, case["feature_values"], strict=True)]
    input_projection = dict(envelope, schema_version="replay-inputs-v1", fixture_key=fixture_key, replay_record_id=replay_id,
                            input_snapshot_id=input_id, availability="available", reason_code=None,
                            features=features, quality=quality, quality_origin=quality_origin, warnings=record["warnings"])
    snapshot = {"input_snapshot_id": input_id, "fixture_key": fixture_key, "case_sha256": record["case_sha256"],
                "historical_case": case, "source_binding": binding, "reference_source_binding": reference_binding,
                "reference_feature_as_of": reference["feature_as_of"], "projection": input_projection}
    prediction_projection = dict(envelope, schema_version="replay-record-v1", fixture_key=fixture_key, replay_record_id=replay_id,
                                 model_version_id=model_id, input_snapshot_id=input_id, mode="historical_replay", comparison="combined",
                                 availability="available", reason_code=None, content_sha256=content_hash,
                                 time=_time(case), warnings=record["warnings"], **_safe_markets(record))
    prediction = {"replay_record_id": replay_id, "fixture_key": fixture_key, "input_snapshot_id": input_id,
                  "model_version_id": model_id, "content_sha256": content_hash, "source_binding": binding,
                  "projection": prediction_projection}
    result = {"revision_id": result_id, "home_goals": label["home_goals"], "away_goals": label["away_goals"],
              "result": label["result"], "over_2_5": bool(label["over_2_5"]), "match_date": case["match_date"],
              "completed_at_utc": None, "first_observed_at_utc": None, "source_reference": "saved-development-selection-label:" + legacy}
    outcome_projection = dict(envelope, schema_version="replay-actual-result-v1", fixture_key=fixture_key,
                              availability="available", reason_code=None, result=result)
    outcome = {"result_revision_id": result_id, "fixture_key": fixture_key,
               "source_binding": {"labels": label_binding, "matches": match_binding}, "projection": outcome_projection}
    model = {"model_version_id": model_id, "content_identity_sha256": model_hash, "identity": identity,
             "projection": _model_projection(record, model_id, plan)}
    return fixture, snapshot, prediction, outcome, model, definitions


def build_candidate(captured: CapturedSources, plan: ExportPlan) -> CandidateCatalog:
    """Pure validation/mapping. It never reads a path or executes model arithmetic."""
    buffers = _buffers(captured, plan)
    pins = _pins(plan)
    metadata = {name: strict_json(buffers[name]) for name in JSON_SOURCES}
    contracts.validate_metadata(metadata, plan)
    tables = {}
    headers = {"matches": contracts.MATCH_FIELDS, "features": contracts.REFERENCE_FIELDS,
               "labels": contracts.LABEL_FIELDS, "partitions": contracts.PARTITION_FIELDS}
    names = {"matches": "matches.csv", "features": "features-reference.csv", "labels": "labels.csv", "partitions": "partitions.csv"}
    expected_all = set(plan.selection_ids) | set(plan.calibration_ids)
    for kind, fields in headers.items():
        name = names[kind]
        rows = _csv_records(buffers[name], name, pins[name].sha256, fields)
        decoded = [(contracts.validate_csv_row(kind, row), binding) for row, binding in rows]
        indexed = {row["match_id"]: (row, binding) for row, binding in decoded}
        if len(indexed) != len(decoded) or set(indexed) != expected_all:
            _fail("CSV_ROSTER_MISMATCH")
        if [row["match_id"] for row, _ in decoded] != [row["match_id"] for row, _ in sorted(decoded, key=lambda item: (tables.get("matches", indexed)[item[0]["match_id"]][0]["match_date"], item[0]["match_id"]))]:
            _fail("CSV_ORDER_MISMATCH")
        tables[kind] = indexed
    identity_to_id = {}
    for legacy in expected_all:
        match = tables["matches"][legacy][0]
        identity = {"competition": match["competition_id"], "season": match["season"],
                    "home_team_id": match["home_team_id"], "away_team_id": match["away_team_id"]}
        identity_key = canonical_bytes(identity)
        if identity_key in identity_to_id:
            _fail("DUPLICATE_STRUCTURED_IDENTITY")
        identity_to_id[identity_key] = legacy
        feature = tables["features"][legacy][0]
        route = tables["partitions"][legacy][0]
        for row in (feature, route):
            if row["season"] != match["season"] or row["match_date"] != match["match_date"]:
                _fail("SOURCE_DATE_JOIN_MISMATCH")
        if feature["home_team_id"] != match["home_team_id"] or feature["away_team_id"] != match["away_team_id"]:
            _fail("SOURCE_IDENTITY_JOIN_MISMATCH")
        selection = legacy in plan.selection_ids
        if route["partition"] != ("validation_selection" if selection else "validation_calibration") or selection != (match["match_date"] >= "2024-01-01"):
            _fail("PARTITION_JOIN_MISMATCH")
        label = tables["labels"][legacy][0]
        if any(label[name] != match[name] for name in ("home_goals", "away_goals", "result")):
            _fail("OUTCOME_SOURCE_MISMATCH")
    for roster in (plan.calibration_ids, plan.selection_ids):
        if tuple(sorted(roster, key=lambda item: (tables["matches"][item][0]["match_date"], item))) != roster:
            _fail("ROSTER_ORDER_MISMATCH")

    source_rows = _json_lines(buffers["application-results.jsonl"], "application-results.jsonl", pins["application-results.jsonl"].sha256)
    expected_order = [(kind, legacy) for kind in ("identical", "combined") for legacy in plan.selection_ids]
    actual_order, selected = [], {}
    for record, binding, line in source_rows:
        contracts.validate_prediction(record, plan)
        contracts.validate_record_metadata(record, metadata)
        case = record["historical_case"]
        legacy = identity_to_id.get(canonical_bytes(case["structured_identity"]))
        if legacy not in plan.selection_ids or case["match_date"] != tables["matches"][legacy][0]["match_date"]:
            _fail("PREDICTION_IDENTITY_JOIN_MISMATCH")
        reference = tables["features"][legacy][0]
        if any(reference[name] != value for name, value in zip(case["feature_names"], case["feature_values"], strict=True)):
            _fail("FEATURE_VALUE_JOIN_MISMATCH")
        actual_order.append((record["comparison"], legacy))
        if record["comparison"] == "combined":
            if legacy in selected:
                _fail("DUPLICATE_COMBINED_RECORD")
            selected[legacy] = (record, binding, line)
    if actual_order != expected_order:
        _fail("COMPARISON_ROSTER_MISMATCH")

    fixtures, inputs, predictions, outcomes, models, source_lines = [], [], [], [], {}, []
    projections = {name: [] for name in PAYLOAD_MEMBERS if name != "source-records.jsonl"}
    first_record = selected[plan.selection_ids[0]][0]
    definitions = [_definition(name, first_record["component_metadata"]) for name in contracts.HISTORICAL_NAMES]
    for legacy in plan.selection_ids:
        record, binding, line = selected[legacy]
        match, match_binding = tables["matches"][legacy]
        reference, reference_binding = tables["features"][legacy]
        label, label_binding = tables["labels"][legacy]
        fixture, snapshot, prediction, outcome, model, _ = _mapped_records(
            record, binding, legacy, match, match_binding, reference, reference_binding,
            label, label_binding, plan, pins)
        fixtures.append(fixture)
        inputs.append(snapshot)
        predictions.append(prediction)
        outcomes.append(outcome)
        models[model["model_version_id"]] = model
        for name, row, key in (("fixtures.jsonl", fixture, "fixture_key"),
                               ("input-snapshots.jsonl", snapshot, "input_snapshot_id"),
                               ("predictions.jsonl", prediction, "replay_record_id"),
                               ("actual-results.jsonl", outcome, "result_revision_id")):
            projections[name].append(_projection_record(row[key], row["projection"]))
        source_lines.append(line)
    model_list = [models[key] for key in sorted(models)]
    projections["model-versions.json"] = [_projection_record(row["model_version_id"], row["projection"]) for row in model_list]
    definition_object = {"schema_version": "saved-feature-definitions-v1", "authored": True, "features": definitions}
    projections["feature-definitions.json"] = [_projection_record("definitions", definition_object)]
    members = (("fixtures.jsonl", _jsonl(fixtures)), ("input-snapshots.jsonl", _jsonl(inputs)),
               ("predictions.jsonl", _jsonl(predictions)), ("actual-results.jsonl", _jsonl(outcomes)),
               ("model-versions.json", _file({"schema_version": "saved-model-versions-v1", "model_versions": model_list})),
               ("feature-definitions.json", _file(definition_object)), ("source-records.jsonl", b"".join(source_lines)))
    manifest = {"schema_version": "saved-evidence-catalog-v1", **_envelope(plan),
                "exported_at_utc": plan.exported_at_utc, "comparison": "combined", "evidence_label": EVIDENCE_LABEL,
                "synthetic_authored": plan.evidence_mode == "synthetic_validation", "source_commit": plan.source_commit,
                "exporter_source_bindings": dict(plan.code_bindings), "approval_sha256": plan.approval_sha256,
                "approved_output_root": plan.approved_output_root,
                "selection_roster": list(plan.selection_ids), "selection_roster_sha256": roster_sha256(plan.selection_ids),
                "calibration_roster_sha256": roster_sha256(plan.calibration_ids),
                "source_data_sha256": plan.source_data_sha256,
                "sources": [{"name": name, "path": str(pins[name].path), "length": pins[name].length, "sha256": pins[name].sha256} for name in SOURCE_NAMES],
                "capture_observations": list(captured.observations),
                "members": {name: {"length": len(raw), "sha256": sha256(raw)} for name, raw in members},
                "counts": {"fixtures": len(fixtures), "input_snapshots": len(inputs), "predictions": len(predictions),
                           "actual_results": len(outcomes), "model_versions": len(models)},
                "projections": projections, "limitations": list(LIMITATIONS), "validation_status": "valid",
                "display_rules": contracts.CATALOG_DISPLAY_RULES,
                "explanations": contracts.CATALOG_EXPLANATIONS,
                "digest_bases": contracts.CATALOG_DIGEST_BASES}
    contracts.validate_catalog_manifest(manifest, plan=plan, captured=captured)
    candidate = CandidateCatalog(_file(manifest), members)
    _candidate_limits(candidate.manifest_bytes, dict(members))
    return candidate


def _candidate_limits(manifest_bytes: bytes, members: dict) -> None:
    if set(members) != set(PAYLOAD_MEMBERS) or len(manifest_bytes) > MAX_MANIFEST:
        _fail("CANDIDATE_MEMBER_SET_MISMATCH")
    if any(len(raw) > (13079670 if name == "source-records.jsonl" else MAX_GENERATED) for name, raw in members.items()):
        _fail("CANDIDATE_SIZE_LIMIT")
    if len(manifest_bytes) + sum(map(len, members.values())) > MAX_CANDIDATE:
        _fail("CANDIDATE_SIZE_LIMIT")


def _fresh(path: Path) -> None:
    path = _path(path)
    if os.path.lexists(path):
        _fail("OUTPUT_EXISTS")
    _ancestors(path.parent, file=False)


def _exclusive(path: Path, raw: bytes) -> None:
    _fresh(path)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
    except OSError:
        _fail("OUTPUT_WRITE_FAILED")


def _current_exporter_bindings() -> dict:
    """Only the two running exporter source modules, never metadata-supplied paths."""
    return {"saved_catalog_contracts.py": sha256(Path(contracts.__file__).read_bytes()),
            "saved_catalog_export.py": sha256(Path(__file__).read_bytes())}


def _validate_manifest_bindings(manifest, output_root, expected_plan, expected_capture) -> None:
    contracts.validate_catalog_manifest(manifest, plan=expected_plan, captured=expected_capture, output_root=output_root)
    if manifest["exporter_source_bindings"] and manifest["exporter_source_bindings"] != _current_exporter_bindings():
        _fail("CATALOG_CODE_BINDING_MISMATCH")


def write_candidate(candidate: CandidateCatalog, output_root: Path, *, expected_plan: ExportPlan | None = None,
                    expected_capture: CapturedSources | None = None) -> ExportReceipt:
    """Exclusive fresh staging writes; retain partial output on failure, never repair."""
    output_root = _path(output_root)
    members = dict(candidate.members)
    if len(members) != len(candidate.members):
        _fail("CANDIDATE_MEMBER_SET_MISMATCH")
    _candidate_limits(candidate.manifest_bytes, members)
    manifest = strict_json(candidate.manifest_bytes)
    if _file(manifest) != candidate.manifest_bytes:
        _fail("INVALID_CANDIDATE_MANIFEST")
    _validate_manifest_bindings(manifest, output_root, expected_plan, expected_capture)
    _fresh(output_root)
    try:
        output_root.mkdir(exist_ok=False)
    except OSError:
        _fail("OUTPUT_CREATE_FAILED")
    for name in PAYLOAD_MEMBERS:
        _exclusive(output_root / name, members[name])
    _exclusive(output_root / "manifest.json", candidate.manifest_bytes)
    return verify_candidate(output_root, candidate.manifest_sha256, expected_plan=expected_plan, expected_capture=expected_capture)


def _bound_span(binding: dict, name: str, pins: dict, raw: bytes, *, private: bool = False) -> None:
    """Bind retained coordinates to a declared source; never reacquire that source."""
    keys = {"source_name", "source_file_sha256", "row_number", "byte_offset", "byte_length",
            "line_sha256", "record_text_sha256", "terminator"}
    if private:
        keys |= {"row_bytes_b64", "header_bytes_b64"}
    if (type(binding) is not dict or set(binding) != keys or binding["source_name"] != name
            or binding["source_file_sha256"] != pins[name].sha256
            or type(binding["row_number"]) is not int or binding["row_number"] < 1
            or type(binding["byte_offset"]) is not int or binding["byte_offset"] < 0
            or type(binding["byte_length"]) is not int or binding["byte_length"] < 1
            or binding["byte_offset"] + binding["byte_length"] > pins[name].length):
        _fail("SOURCE_BINDING_INVALID")
    actual = _span(raw, name, pins[name].sha256, binding["row_number"], binding["byte_offset"])
    if any(actual[key] != binding[key] for key in actual):
        _fail("SOURCE_BINDING_INVALID")


def _private_csv(binding: dict, kind: str, pins: dict) -> dict:
    try:
        row = base64.b64decode(binding["row_bytes_b64"], validate=True)
        header = base64.b64decode(binding["header_bytes_b64"], validate=True)
    except (KeyError, ValueError, TypeError):
        _fail("SOURCE_BINDING_INVALID")
    name = {"matches": "matches.csv", "features": "features-reference.csv", "labels": "labels.csv"}[kind]
    _bound_span(binding, name, pins, row, private=True)
    if (binding["row_number"] < 2 or binding["byte_offset"] < len(header)
            or len(header) > MAX_RECORD or len(row) > MAX_RECORD
            or base64.b64encode(row).decode("ascii") != binding["row_bytes_b64"]
            or base64.b64encode(header).decode("ascii") != binding["header_bytes_b64"]):
        _fail("SOURCE_BINDING_INVALID")
    fields = {"matches": contracts.MATCH_FIELDS, "features": contracts.REFERENCE_FIELDS, "labels": contracts.LABEL_FIELDS}[kind]
    parsed = _csv_records(header + row, name, pins[name].sha256, fields)
    if len(parsed) != 1:
        _fail("SOURCE_BINDING_INVALID")
    return contracts.validate_csv_row(kind, parsed[0][0])


def _verify_structure(manifest: dict, members: dict[str, bytes]) -> None:
    """Reopened ownership/content/projection/source-span checks, not model evaluation."""
    contracts.validate_catalog_manifest(manifest)
    if manifest.get("schema_version") != "saved-evidence-catalog-v1" or manifest.get("final_test_authorized") is not False or manifest.get("validation_status") != "valid":
        _fail("INVALID_CANDIDATE_MANIFEST")
    if manifest.get("comparison") != "combined" or manifest.get("catalog_id") != manifest.get("catalog_revision"):
        _fail("INVALID_CANDIDATE_MANIFEST")
    declared = manifest.get("sources")
    if (type(declared) is not list or any(type(item) is not dict or set(item) != {"name", "path", "length", "sha256"} for item in declared)
            or [item["name"] for item in declared] != list(SOURCE_NAMES)):
        _fail("SOURCE_SET_MISMATCH")
    pins = {item["name"]: contracts.SourcePin(item["name"], Path(item["path"]), item["length"], item["sha256"]) for item in declared}
    roster = manifest.get("selection_roster")
    if type(roster) is not list or not roster or len(set(roster)) != len(roster) or roster_sha256(roster) != manifest.get("selection_roster_sha256"):
        _fail("CANDIDATE_ROSTER_MISMATCH")
    # This scope supplies validation/mapping values only; it cannot authorize capture.
    scope = SimpleNamespace(export_id=manifest["catalog_id"], evidence_mode=manifest["evidence_mode"],
                            selection_ids=tuple(roster), source_data_sha256=manifest["source_data_sha256"], sources=tuple(pins.values()))
    _pins(scope)
    if scope.evidence_mode not in ("synthetic_validation", "development_validation") or manifest.get("synthetic_authored") is not (scope.evidence_mode == "synthetic_validation"):
        _fail("INVALID_CANDIDATE_MANIFEST")
    if scope.evidence_mode == "development_validation" and (
            tuple(pins.values()) != contracts.REAL_SOURCE_PINS or len(roster) != 184
            or roster_sha256(roster) != contracts.REAL_SELECTION_ROSTER_SHA256
            or manifest.get("calibration_roster_sha256") != contracts.REAL_CALIBRATION_ROSTER_SHA256
            or scope.source_data_sha256 != contracts.REAL_SOURCE_DATA_SHA256
            or manifest.get("source_commit") != contracts.BASELINE_COMMIT
            or manifest.get("approved_output_root") is None or manifest.get("approval_sha256") is None):
        _fail("INVALID_CANDIDATE_MANIFEST")
    rows = {name: _records(members[name]) for name in PAYLOAD_MEMBERS[:4]}
    model_object = strict_json(members["model-versions.json"])
    if _file(model_object) != members["model-versions.json"]:
        _fail("GENERATED_ENCODING_MISMATCH")
    if type(model_object) is not dict or set(model_object) != {"schema_version", "model_versions"} or model_object["schema_version"] != "saved-model-versions-v1":
        _fail("INVALID_CANDIDATE_STRUCTURE")
    models = model_object["model_versions"]
    definitions = strict_json(members["feature-definitions.json"])
    if _file(definitions) != members["feature-definitions.json"]:
        _fail("GENERATED_ENCODING_MISMATCH")
    sources = _json_lines(members["source-records.jsonl"], "source-records.jsonl", sha256(members["source-records.jsonl"]))
    expected_counts = {"fixtures": len(rows["fixtures.jsonl"]), "input_snapshots": len(rows["input-snapshots.jsonl"]),
                       "predictions": len(rows["predictions.jsonl"]), "actual_results": len(rows["actual-results.jsonl"]), "model_versions": len(models)}
    if manifest.get("counts") != expected_counts or any(expected_counts[name] != len(roster) for name in ("fixtures", "input_snapshots", "predictions", "actual_results")) or len(sources) != len(roster):
        _fail("CANDIDATE_COUNT_MISMATCH")
    fixtures = {row["fixture_key"]: row for row in rows["fixtures.jsonl"]}
    inputs = {row["input_snapshot_id"]: row for row in rows["input-snapshots.jsonl"]}
    model_map = {row["model_version_id"]: row for row in models}
    if len(fixtures) != len(roster) or len(inputs) != len(roster) or len(model_map) != len(models):
        _fail("CANDIDATE_DUPLICATE_ID")
    projection_ids = {"fixtures.jsonl": "fixture_key", "input-snapshots.jsonl": "input_snapshot_id", "predictions.jsonl": "replay_record_id", "actual-results.jsonl": "result_revision_id"}
    for name, records in rows.items():
        expected = []
        for row in records:
            projection = row["projection"]
            if projection.get("catalog_id") != manifest["catalog_id"] or projection.get("catalog_revision") != manifest["catalog_revision"] or projection.get("evidence_mode") != manifest["evidence_mode"] or projection.get("final_test_authorized") is not False:
                _fail("CANDIDATE_PROJECTION_SCOPE_MISMATCH")
            expected.append(_projection_record(row[projection_ids[name]], projection))
        if manifest["projections"].get(name) != expected:
            _fail("CANDIDATE_PROJECTION_HASH_MISMATCH")
    expected_models = []
    for model in models:
        if content_sha256(model["identity"]) != model["content_identity_sha256"]:
            _fail("MODEL_IDENTITY_DIGEST_MISMATCH")
        expected_models.append(_projection_record(model["model_version_id"], model["projection"]))
    if manifest["projections"].get("model-versions.json") != expected_models or manifest["projections"].get("feature-definitions.json") != [_projection_record("definitions", definitions)]:
        _fail("CANDIDATE_PROJECTION_HASH_MISMATCH")
    if [row["projection"]["legacy_fixture_id"] for row in rows["fixtures.jsonl"]] != roster:
        _fail("CANDIDATE_ROSTER_MISMATCH")
    reconstructed_models, selected_bindings = {}, {name: [] for name in ("application-results.jsonl", "matches.csv", "features-reference.csv", "labels.csv")}
    expected_definitions = None
    for index, prediction in enumerate(rows["predictions.jsonl"]):
        source, _, line = sources[index]
        contracts.validate_prediction(source, scope)
        if source["bundle_metadata"]["selection_manifest_sha256"] != pins["selection_manifest-v1.json"].sha256:
            _fail("MODEL_SOURCE_BINDING_MISMATCH")
        fixture = fixtures.get(prediction["fixture_key"])
        snapshot = inputs.get(prediction["input_snapshot_id"])
        model = model_map.get(prediction["model_version_id"])
        if fixture is None or snapshot is None or model is None or source.get("comparison") != "combined":
            _fail("CANDIDATE_ASSOCIATION_MISMATCH")
        case = source["historical_case"]
        if fixture["identity"] != case["structured_identity"] or fixture["source_date"] != case["match_date"] or snapshot["fixture_key"] != prediction["fixture_key"] or snapshot["historical_case"] != case:
            _fail("CANDIDATE_ASSOCIATION_MISMATCH")
        if content_sha256(case) != source["case_sha256"] or snapshot["case_sha256"] != source["case_sha256"]:
            _fail("CASE_DIGEST_MISMATCH")
        if content_sha256(source) != prediction["content_sha256"] or prediction["projection"]["content_sha256"] != prediction["content_sha256"]:
            _fail("PREDICTION_CONTENT_DIGEST_MISMATCH")
        if prediction["source_binding"]["line_sha256"] != sha256(line):
            _fail("SOURCE_LINE_DIGEST_MISMATCH")
        _bound_span(prediction["source_binding"], "application-results.jsonl", pins, line)
        if (prediction["source_binding"]["row_number"] != len(roster) + index + 1
                or snapshot["source_binding"] != prediction["source_binding"]):
            _fail("SOURCE_BINDING_INVALID")
        if model["identity"]["bundle_metadata"] != source["bundle_metadata"] or model["identity"]["component_metadata"] != source["component_metadata"]:
            _fail("MODEL_SOURCE_BINDING_MISMATCH")
        if any(prediction["projection"].get(key) != value for key, value in _safe_markets(source).items()) or prediction["projection"].get("time") != _time(case):
            _fail("SAVED_PROJECTION_MISMATCH")
        features = snapshot["projection"]["features"]
        if [feature["name"] for feature in features] != case["feature_names"] or [feature["value"] for feature in features] != case["feature_values"] or any(feature["missing"] != (feature["value"] is None) for feature in features):
            _fail("SAVED_INPUT_PROJECTION_MISMATCH")
        reference = _private_csv(snapshot["reference_source_binding"], "features", pins)
        if reference["match_id"] != roster[index] or reference["match_date"] != case["match_date"]:
            _fail("CANDIDATE_ASSOCIATION_MISMATCH")
        outcome = rows["actual-results.jsonl"][index]
        label = _private_csv(outcome["source_binding"]["labels"], "labels", pins)
        match = _private_csv(outcome["source_binding"]["matches"], "matches", pins)
        result = outcome["projection"]["result"]
        if outcome["fixture_key"] != prediction["fixture_key"] or label["match_id"] != roster[index] or match["match_id"] != roster[index] or result["match_date"] != case["match_date"]:
            _fail("CANDIDATE_ASSOCIATION_MISMATCH")
        if any(result[key] != label[key] for key in ("home_goals", "away_goals", "result")) or result["over_2_5"] is not bool(label["over_2_5"]) or result["completed_at_utc"] is not None or result["first_observed_at_utc"] is not None:
            _fail("SAVED_OUTCOME_PROJECTION_MISMATCH")
        identity = {"competition": match["competition_id"], "season": match["season"],
                    "home_team_id": match["home_team_id"], "away_team_id": match["away_team_id"]}
        if (identity != case["structured_identity"] or match["match_date"] != case["match_date"]
                or reference["home_team_id"] != identity["home_team_id"] or reference["away_team_id"] != identity["away_team_id"]
                or any(reference[name] != value for name, value in zip(case["feature_names"], case["feature_values"], strict=True))
                or any(match[key] != label[key] for key in ("home_goals", "away_goals", "result"))):
            _fail("CANDIDATE_ASSOCIATION_MISMATCH")
        expected = _mapped_records(source, prediction["source_binding"], roster[index], match,
                                   outcome["source_binding"]["matches"], reference, snapshot["reference_source_binding"],
                                   label, outcome["source_binding"]["labels"], scope, pins)
        for retained, mapped in zip((rows["fixtures.jsonl"][index], snapshot, prediction, outcome, model), expected[:5], strict=True):
            if canonical_bytes(retained) != canonical_bytes(mapped):
                _fail("SAVED_COMPLETE_PROJECTION_MISMATCH")
        reconstructed_models[expected[4]["model_version_id"]] = expected[4]
        expected_definitions = {"schema_version": "saved-feature-definitions-v1", "authored": True, "features": expected[5]}
        for name, binding in (("application-results.jsonl", prediction["source_binding"]),
                              ("features-reference.csv", snapshot["reference_source_binding"]),
                              ("matches.csv", outcome["source_binding"]["matches"]),
                              ("labels.csv", outcome["source_binding"]["labels"])):
            selected_bindings[name].append(binding)
    expected_models = [reconstructed_models[key] for key in sorted(reconstructed_models)]
    if canonical_bytes(models) != canonical_bytes(expected_models) or canonical_bytes(definitions) != canonical_bytes(expected_definitions):
        _fail("SAVED_COMPLETE_PROJECTION_MISMATCH")
    # Selected rows form the final contiguous selection block in every saved source.
    # The omitted prefix remains authenticated only by the original capture receipt.
    for name, bindings in selected_bindings.items():
        for previous, current in zip(bindings, bindings[1:]):
            line_count = 1 if name.endswith(".jsonl") else len(base64.b64decode(previous["row_bytes_b64"], validate=True).splitlines(keepends=True))
            if (current["byte_offset"] != previous["byte_offset"] + previous["byte_length"]
                    or current["row_number"] != previous["row_number"] + line_count
                    or (name.endswith(".csv") and current["header_bytes_b64"] != previous["header_bytes_b64"])):
                _fail("SOURCE_BINDING_INVALID")
        if bindings[-1]["byte_offset"] + bindings[-1]["byte_length"] != pins[name].length:
            _fail("SOURCE_BINDING_INVALID")
    if set(manifest["projections"]) != set(PAYLOAD_MEMBERS) - {"source-records.jsonl"}:
        _fail("CANDIDATE_PROJECTION_SET_MISMATCH")


def verify_candidate(output_root: Path, expected_manifest_sha256: str, *, expected_plan: ExportPlan | None = None,
                     expected_capture: CapturedSources | None = None) -> ExportReceipt:
    """Verify new archive bytes and bindings; never follows original source paths."""
    output_root = _path(output_root)
    _ancestors(output_root, file=False)
    if set(os.listdir(output_root)) != set(ALL_MEMBERS):
        _fail("CANDIDATE_MEMBER_SET_MISMATCH")
    manifest_path = output_root / "manifest.json"
    _ancestors(manifest_path)
    length = os.lstat(manifest_path).st_size
    raw_manifest, _ = _capture(manifest_path, length, expected_manifest_sha256, ceiling=MAX_MANIFEST)
    manifest = strict_json(raw_manifest)
    if _file(manifest) != raw_manifest:
        _fail("INVALID_CANDIDATE_MANIFEST")
    # Declarations reject before member parsing; the original trusted hash was
    # already checked before this manifest was parsed.
    _validate_manifest_bindings(manifest, output_root, expected_plan, expected_capture)
    members = {}
    for name in PAYLOAD_MEMBERS:
        pin = manifest["members"][name]
        if type(pin) is not dict or set(pin) != {"length", "sha256"}:
            _fail("INVALID_CANDIDATE_MANIFEST")
        ceiling = 13079670 if name == "source-records.jsonl" else MAX_GENERATED
        members[name], _ = _capture(output_root / name, pin["length"], pin["sha256"], ceiling=ceiling)
    _candidate_limits(raw_manifest, members)
    try:
        _verify_structure(manifest, members)
    except (KeyError, TypeError, IndexError, ValueError) as error:
        if isinstance(error, ExportError):
            raise
        _fail("INVALID_CANDIDATE_STRUCTURE")
    if set(os.listdir(output_root)) != set(ALL_MEMBERS):
        _fail("CANDIDATE_MEMBER_SET_MISMATCH")
    return ExportReceipt(str(output_root), sha256(raw_manifest), len(ALL_MEMBERS), True, False)


def _authorization(path: Path, output: Path, report: Path | None) -> ExportPlan:
    """An operator receipt gates real reads; hashes never grant permission by themselves."""
    path = _path(path)
    _ancestors(path)
    size = os.lstat(path).st_size
    if size > MAX_MANIFEST:
        _fail("AUTHORIZATION_SIZE_LIMIT")
    # This is an explicit operator metadata file, not an input/model payload.
    with path.open("rb") as stream:
        raw = stream.read(MAX_MANIFEST + 1)
    value = strict_json(raw)
    keys = {"schema_version", "scope", "real_saved_output_reads_authorized", "final_test_authorized",
            "output_root", "report_path", "selection_ids", "calibration_ids", "export_id",
            "baseline_commit", "exporter_source_sha256"}
    if type(value) is not dict or set(value) != keys or value["schema_version"] != "bounded-p3-export-authorization-v1" or value["scope"] != "bounded_p3_saved_export_v1" or value["real_saved_output_reads_authorized"] is not True or value["final_test_authorized"] is not False:
        _fail("REAL_CAPTURE_NOT_AUTHORIZED")
    if value["output_root"] != str(output) or report is None or value["report_path"] != str(report) or value["baseline_commit"] != "954ab4a47dabfce1fbc7af29040cbf96f2354269":
        _fail("AUTHORIZATION_BINDING_MISMATCH")
    identities = _current_exporter_bindings()
    if value["exporter_source_sha256"] != identities:
        _fail("AUTHORIZATION_CODE_MISMATCH")
    return ExportPlan(sources=contracts.REAL_SOURCE_PINS, selection_ids=tuple(value["selection_ids"]),
                      calibration_ids=tuple(value["calibration_ids"]), source_data_sha256=contracts.REAL_SOURCE_DATA_SHA256,
                      export_id=value["export_id"], exported_at_utc=_stamp(), evidence_mode="development_validation",
                      source_commit=value["baseline_commit"], authorization_scope="bounded_p3_saved_export_v1",
                      code_bindings=tuple(sorted(identities.items())), approved_output_root=str(output), approval_sha256=sha256(raw))


def main(argv: list[str] | None = None, *, plan: ExportPlan | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline P3 saved catalog; no import/activation operations")
    parser.add_argument("operation", choices=("prepare", "verify"))
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--authorization", type=Path)
    parser.add_argument("--manifest-sha256")
    args = parser.parse_args(argv)
    status = {"status": "failed", "valid": False, "final_test_authorized": False}
    code = 2
    try:
        output = _path(args.output)
        if args.report is not None:
            _fresh(args.report)
            if args.report == output or output in args.report.parents:
                _fail("REPORT_PATH_INSIDE_CANDIDATE")
        if args.operation == "prepare":
            _fresh(output)
            if plan is None:
                if args.authorization is None:
                    _fail("REAL_CAPTURE_NOT_AUTHORIZED")
                plan = _authorization(args.authorization, output, args.report)
            elif plan.evidence_mode != "synthetic_validation" or plan.authorization_scope != "synthetic_only":
                _fail("REAL_CAPTURE_NOT_AUTHORIZED")
            captured = capture_sources(plan)
            candidate = build_candidate(captured, plan)
            # Recapture the same pins at completion; no parse, no inference, no fallback.
            completion = capture_sources(plan)
            if captured.buffers != completion.buffers:
                _fail("SOURCE_COMPLETION_MISMATCH")
            receipt = write_candidate(candidate, output, expected_plan=plan, expected_capture=captured)
        else:
            if args.manifest_sha256 is None:
                _fail("EXPECTED_MANIFEST_REQUIRED")
            receipt = verify_candidate(output, args.manifest_sha256)
        status.update(status="prepared" if args.operation == "prepare" else "verified", valid=True,
                      manifest_sha256=receipt.manifest_sha256, output_root=receipt.output_root,
                      member_count=receipt.member_count, verified=receipt.verified)
        code = 0
    except (ExportError, OSError, ValueError, TypeError) as error:
        status["error_code"] = error.code if isinstance(error, ExportError) else "EXPORT_OPERATION_FAILED"
    if args.report is not None:
        try:
            _exclusive(args.report, _file(dict(status, recorded_at_utc=_stamp())))
        except (ExportError, OSError):
            status["receipt_error_code"] = "FAILURE_RECEIPT_NOT_WRITTEN"
            code = 2
    print(json.dumps(status, ensure_ascii=False, sort_keys=True, allow_nan=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
