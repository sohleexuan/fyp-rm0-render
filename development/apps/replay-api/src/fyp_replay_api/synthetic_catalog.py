"""Bounded synthetic inspect/seed/activate tooling; no real-evidence interface."""
import argparse
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
import hashlib
import json
from pathlib import Path
import re
from types import MappingProxyType
from uuid import UUID, uuid4

from .schemas import ActualResultResponse, FixtureSummary, InputsResponse, ModelVersionResponse, ReplayResponse
from .synthetic_repository import strict_json

A = "synthetic-p1-v1"
B = "synthetic-p2-rollback-v1"
EXPECTED_MEMBERS = MappingProxyType({
    "manifest.json": "dec163811ed12c8531dbdca04a17e8534ff11eda06b986f624e05f9e0aca44d3",
    "fixtures.jsonl": "f6ebf8bcaaf51cc4346fd14dde6098e0f1832b697081f9f5c417199b113427bd",
    "predictions.jsonl": "b7b42eefe254d26254b9c73ce46583463f977a91fbea5bb47b41d35951e82d36",
    "input-snapshots.jsonl": "3d26f579a7462e600ad9d3f83bc86adac86010841cbbe0bc900e144f5e265645",
    "actual-results.jsonl": "6373f468baa8688e738f64fed159d6f77681b8619555c6f864429e2f7c71104d",
    "model-versions.json": "6c96d58ca7026b3e331354814b15553f9e851b979bf895144609294bbac237d8",
    "feature-definitions.json": "a084fe7fd0efa914086f094a2d8974977e827b28b36bb599a1ed8c3f264ef95b",
})
FIXTURE_ROOT = Path(__file__).resolve().parents[2] / "fixtures" / "synthetic"
MAX_MEMBER_BYTES = 1048576


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(value):
    return hashlib.sha256(value).hexdigest()


def _redirect(path):
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def _capture_members():
    if any(_redirect(part) for part in (FIXTURE_ROOT, *FIXTURE_ROOT.parents)) or {path.name for path in FIXTURE_ROOT.iterdir()} != set(EXPECTED_MEMBERS):
        raise ValueError("INVALID_SYNTHETIC_INVENTORY")
    captured = {}
    for name in sorted(EXPECTED_MEMBERS):
        path = FIXTURE_ROOT / name
        if _redirect(path) or not path.is_file() or path.stat().st_size > MAX_MEMBER_BYTES:
            raise ValueError("INVALID_SYNTHETIC_MEMBER")
        with path.open("rb") as stream:
            captured[name] = stream.read(MAX_MEMBER_BYTES + 1)
        if not captured[name] or len(captured[name]) > MAX_MEMBER_BYTES:
            raise ValueError("INVALID_SYNTHETIC_MEMBER")
    return MappingProxyType(captured)


@dataclass(frozen=True)
class PreparedCatalog:
    catalog_id: str
    manifest_bytes: bytes
    manifest_sha256: str
    members: object
    fixtures: tuple
    replays: tuple
    inputs: tuple
    outcomes: tuple
    models: tuple
    definitions: tuple


def _prepare(catalog_id, members):
    if catalog_id not in {A, B}:
        raise ValueError("SYNTHETIC_CATALOG_REQUIRED")
    if set(members) != set(EXPECTED_MEMBERS) or any(digest(members[name]) != expected for name, expected in EXPECTED_MEMBERS.items()):
        raise ValueError("SYNTHETIC_SOURCE_CHANGED")
    manifest = strict_json(members["manifest.json"].decode("utf-8"))
    if manifest != {"schema_version": "synthetic-display-manifest-v1", "catalog_id": A, "evidence_mode": "synthetic_demo", "final_test_authorized": False, "fixture_count": 4, "files": sorted(set(EXPECTED_MEMBERS) - {"manifest.json"})}:
        raise ValueError("INVALID_SYNTHETIC_MANIFEST")
    def rows(name, schema):
        result = []
        for line in members[name].splitlines():
            if not line.strip():
                raise ValueError("INVALID_SYNTHETIC_RECORD")
            value = strict_json(line.decode("utf-8"))
            if name == "predictions.jsonl":
                value["content_sha256"] = digest(canonical(value))
            schema.model_validate_json(canonical(value))
            if schema is not FixtureSummary:
                value.update(catalog_id=catalog_id, catalog_revision=catalog_id)
            result.append(schema.model_validate_json(canonical(value)).model_dump(mode="json"))
        return tuple(result)
    fixtures = rows("fixtures.jsonl", FixtureSummary)
    replays = rows("predictions.jsonl", ReplayResponse)
    inputs = rows("input-snapshots.jsonl", InputsResponse)
    outcomes = rows("actual-results.jsonl", ActualResultResponse)
    model_values = strict_json(members["model-versions.json"].decode("utf-8"))
    models = tuple(ModelVersionResponse.model_validate_json(canonical(dict(value, catalog_id=catalog_id, catalog_revision=catalog_id))).model_dump(mode="json") for value in model_values)
    definitions = tuple(strict_json(members["feature-definitions.json"].decode("utf-8")))
    expected_keys = tuple(f"syn-{number:03}" for number in range(1, 5))
    if any(tuple(row["fixture_key"] for row in values) != expected_keys for values in (fixtures, replays, inputs, outcomes)) or len(models) != 1 or len(definitions) != 27:
        raise ValueError("SYNTHETIC_ASSOCIATION_MISMATCH")
    for fixture, replay, snapshot, outcome in zip(fixtures, replays, inputs, outcomes, strict=True):
        if replay["time"]["match_date"] != fixture["match_date"] or replay["replay_record_id"] != snapshot["replay_record_id"] or replay["input_snapshot_id"] != snapshot["input_snapshot_id"] or replay["model_version_id"] != models[0]["model_version_id"] or fixture["saved_prediction_available"] != (replay["availability"] == "available") or fixture["retained_inputs_available"] != (snapshot["availability"] == "available") or fixture["actual_result_available"] != (outcome["availability"] == "available"):
            raise ValueError("SYNTHETIC_ASSOCIATION_MISMATCH")
        if snapshot["availability"] == "available":
            registry = [{key: row[key] for key in ("name", "unit", "display_label", "used_by_component_ids")} for row in snapshot["features"]]
            if registry != list(definitions):
                raise ValueError("SYNTHETIC_ASSOCIATION_MISMATCH")
        if outcome["result"] is not None and outcome["result"]["match_date"] != fixture["match_date"]:
            raise ValueError("SYNTHETIC_ASSOCIATION_MISMATCH")
    projections = {}
    for kind, values, key in (("fixtures", fixtures, "fixture_key"), ("replays", replays, "replay_record_id"), ("inputs", inputs, "fixture_key"), ("outcomes", outcomes, "fixture_key"), ("models", models, "model_version_id")):
        for row in values:
            projections[f"{kind}:{row[key]}"] = digest(canonical(row))
    wrapper = {"schema_version": "synthetic-p2-seed-v1", "catalog_id": catalog_id, "catalog_revision": catalog_id,
        "evidence_mode": "synthetic_demo", "comparison": "synthetic_authored", "final_test_authorized": False,
        "fixture_keys": list(expected_keys), "fixture_count": 4,
        "members": {name: {"length": len(members[name]), "sha256": EXPECTED_MEMBERS[name]} for name in sorted(members)},
        "projections": projections, "projection_set_sha256": digest(canonical(projections)),
        "content_hash_basis": "canonical_authored_A_prediction_before_content_sha256",
        "counts": {"fixtures": 4, "replays": 4, "available_markets": 3, "snapshots": 3, "results": 3, "models": 1, "components": 5, "definitions": 27}}
    wrapper_bytes = canonical(wrapper)
    return PreparedCatalog(catalog_id, wrapper_bytes, digest(wrapper_bytes), MappingProxyType(dict(members)), fixtures, replays, inputs, outcomes, models, definitions)


def capture_catalog(catalog_id):
    if catalog_id not in {A, B}:
        raise ValueError("SYNTHETIC_CATALOG_REQUIRED")
    return _prepare(catalog_id, _capture_members())


def _projection_fields(value):
    serialized = canonical(value)
    return {"projection": value, "projection_bytes": serialized, "projection_sha256": digest(serialized)}


def _new_rows(prepared):
    catalog_uuid = uuid4()
    model_uuid = uuid4()
    fixture_ids = {row["fixture_key"]: uuid4() for row in prepared.fixtures}
    input_ids = {row["fixture_key"]: uuid4() for row in prepared.inputs if row["availability"] == "available"}
    replay_ids = {row["fixture_key"]: uuid4() for row in prepared.replays}
    outcome_ids = {row["fixture_key"]: uuid4() for row in prepared.outcomes if row["availability"] == "available"}
    shared = {"catalog_id": catalog_uuid, "publication_id": prepared.catalog_id, "final_test_authorized": False}
    records = {name: [] for name in ("source_catalog", "catalog_source_member", "fixture", "model_version", "input_snapshot", "prediction_record", "actual_result_revision", "catalog_entry")}
    records["source_catalog"] = [{"id": catalog_uuid, "public_id": prepared.catalog_id, "revision": prepared.catalog_id,
        "manifest": json.loads(prepared.manifest_bytes), "manifest_bytes": prepared.manifest_bytes, "manifest_sha256": prepared.manifest_sha256,
        "evidence_mode": "synthetic_demo", "comparison": "synthetic_authored", "final_test_authorized": False}]
    records["catalog_source_member"] = [{"catalog_id": catalog_uuid, "name": name, "content": content, "content_length": len(content), "content_sha256": digest(content), "final_test_authorized": False} for name, content in prepared.members.items()]
    source_rows = {name: prepared.members[name].splitlines() for name in ("input-snapshots.jsonl", "predictions.jsonl", "actual-results.jsonl")}
    records["model_version"] = [{**shared, "id": model_uuid, "public_id": row["model_version_id"], **_projection_fields(row)} for row in prepared.models]
    for index, (fixture, replay, snapshot, outcome) in enumerate(zip(prepared.fixtures, prepared.replays, prepared.inputs, prepared.outcomes, strict=True)):
        key = fixture["fixture_key"]
        fixture_id = fixture_ids[key]
        match_date = date.fromisoformat(fixture["match_date"])
        records["fixture"].append({"catalog_id": catalog_uuid, "id": fixture_id, "public_key": key, "match_date": match_date, **fixture["identity"], **_projection_fields(fixture), "final_test_authorized": False})
        def content_source(member):
            raw = source_rows[member][index]
            return {"source_bytes": raw, "source_sha256": digest(raw)}
        if key in input_ids:
            records["input_snapshot"].append({**shared, "id": input_ids[key], "fixture_id": fixture_id, "match_date": match_date,
                "public_id": snapshot["input_snapshot_id"], **content_source("input-snapshots.jsonl"), **_projection_fields(snapshot)})
        records["prediction_record"].append({**shared, "id": replay_ids[key], "fixture_id": fixture_id, "match_date": match_date,
            "public_id": replay["replay_record_id"], "model_id": model_uuid, "input_id": input_ids.get(key), "availability": replay["availability"],
            "reason_code": replay["reason_code"], "content_sha256": replay["content_sha256"], "mode": "synthetic_demo", "comparison": "synthetic_authored",
            **content_source("predictions.jsonl"), **_projection_fields(replay)})
        if key in outcome_ids:
            result = outcome["result"]
            records["actual_result_revision"].append({**shared, "id": outcome_ids[key], "fixture_id": fixture_id, "match_date": match_date,
                "public_id": result["revision_id"], **{field: result[field] for field in ("home_goals", "away_goals", "result", "over_2_5")},
                **content_source("actual-results.jsonl"), **_projection_fields(outcome)})
        missing_projections = {}
        for kind, content in (("input", snapshot), ("outcome", outcome)):
            raw = canonical(content) if content["availability"] == "unavailable" else None
            missing_projections.update({f"unavailable_{kind}_projection": content if raw else None,
                f"unavailable_{kind}_bytes": raw, f"unavailable_{kind}_sha256": digest(raw) if raw else None})
        records["catalog_entry"].append({"catalog_id": catalog_uuid, "fixture_id": fixture_id, "match_date": match_date,
            "prediction_id": replay_ids[key], "input_id": input_ids.get(key), "outcome_id": outcome_ids.get(key),
            "input_availability": snapshot["availability"], "input_reason": snapshot["reason_code"],
            "outcome_availability": outcome["availability"], "outcome_reason": outcome["reason_code"], "final_test_authorized": False, **missing_projections})
    return records


def _insert_rows(connection, records):
    from . import models
    for name, rows in records.items():
        connection.execute(models.metadata.tables[f"replay.{name}"].insert(), rows)


@contextmanager
def _operator_connection(url, role, *, passfile=None):
    from .db import operator_engine
    engine = operator_engine(url, role, passfile=passfile)
    try:
        with engine.begin() as connection:
            yield connection
    finally:
        engine.dispose()


def seed_catalog(prepared, url, expected_manifest, *, passfile=None, before_seal=None):
    from sqlalchemy import text
    if not re.fullmatch(r"[0-9a-f]{64}", expected_manifest or "") or expected_manifest != prepared.manifest_sha256:
        raise ValueError("SEED_IDENTITY_MISMATCH")
    verified = _prepare(prepared.catalog_id, prepared.members)
    if verified.manifest_bytes != prepared.manifest_bytes or any(canonical(getattr(verified, field)) != canonical(getattr(prepared, field)) for field in ("fixtures", "replays", "inputs", "outcomes", "models", "definitions")):
        raise ValueError("SEED_IDENTITY_MISMATCH")
    with _operator_connection(url, "fyp_catalog_importer", passfile=passfile) as connection:
        if before_seal is not None and connection.engine.url.database != "fyp_replay_test":
            raise ValueError("TEST_HOOK_REQUIRES_TEST_DATABASE")
        existing = connection.execute(text("SELECT id,manifest_bytes,manifest_sha256 FROM replay.source_catalog WHERE public_id=:public_id"), {"public_id": prepared.catalog_id}).one_or_none()
        if existing is not None:
            if bytes(existing.manifest_bytes) != prepared.manifest_bytes or existing.manifest_sha256 != expected_manifest:
                raise ValueError("SEED_IDENTITY_MISMATCH")
            seal = connection.execute(text("SELECT manifest_sha256 FROM replay.catalog_seal WHERE catalog_id=:id"), {"id": existing.id}).scalar_one_or_none()
            stored = {row.name: bytes(row.content) for row in connection.execute(text("SELECT name,content FROM replay.catalog_source_member WHERE catalog_id=:id"), {"id": existing.id})}
            if seal != expected_manifest or stored != dict(prepared.members):
                raise ValueError("SEED_IDENTITY_MISMATCH")
            return {"catalog_id": prepared.catalog_id, "manifest_sha256": expected_manifest, "created": False}
        records = _new_rows(prepared)
        _insert_rows(connection, records)
        if before_seal is not None:
            before_seal(connection, records)
        connection.execute(text("SELECT replay.seal_synthetic_catalog(:catalog_id,:manifest_sha256)"), {"catalog_id": records["source_catalog"][0]["id"], "manifest_sha256": expected_manifest})
    return {"catalog_id": prepared.catalog_id, "manifest_sha256": expected_manifest, "created": True}


def activate_catalog(url, target, expected_previous, expected_manifest, operation_id, *, passfile=None):
    from sqlalchemy import text
    if target not in {A, B, None} or expected_previous not in {A, B, None} or not re.fullmatch(r"[0-9a-f]{64}", expected_manifest or ""):
        raise ValueError("INVALID_PUBLICATION_OPERATION")
    operation_uuid = UUID(operation_id)
    if target is None and (expected_previous is None or "fyp_replay_test" not in url):
        raise ValueError("WITHDRAWAL_REQUIRES_EXPLICIT_TEST_PUBLICATION")
    with _operator_connection(url, "fyp_catalog_activator", passfile=passfile) as connection:
        event_id = connection.scalar(text("SELECT replay.activate_synthetic_catalog(:target,:previous,:manifest,:operation)"),
            {"target": target, "previous": expected_previous, "manifest": expected_manifest, "operation": operation_uuid})
    return {"catalog_id": target, "expected_previous": expected_previous, "manifest_sha256": expected_manifest, "operation_id": str(event_id)}


def _write_inspection(prepared, destination):
    from .db import OPERATION_ROOT
    candidate = Path(destination)
    root = OPERATION_ROOT / "reports"
    if not candidate.is_absolute() or not candidate.resolve().is_relative_to(root.resolve()) or any(_redirect(part) for part in (candidate, *candidate.parents)):
        raise ValueError("DEDICATED_REPORT_PATH_REQUIRED")
    with candidate.open("xb") as stream:
        stream.write(canonical({"manifest_sha256": prepared.manifest_sha256, "manifest": json.loads(prepared.manifest_bytes)}))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Synthetic-only replay publication operations")
    commands = parser.add_subparsers(dest="operation", required=True)
    inspect = commands.add_parser("inspect")
    inspect.add_argument("--catalog-id", choices=(A, B), required=True)
    inspect.add_argument("--report", required=True)
    seed = commands.add_parser("seed")
    seed.add_argument("--catalog-id", choices=(A, B), required=True)
    seed.add_argument("--expected-manifest-sha256", required=True)
    seed.add_argument("--database-url", required=True)
    activate = commands.add_parser("activate")
    activate.add_argument("--catalog-id", choices=(A, B, "none"), required=True)
    activate.add_argument("--expected-previous", choices=(A, B, "none"), required=True)
    activate.add_argument("--expected-manifest-sha256", required=True)
    activate.add_argument("--operation-id", required=True)
    activate.add_argument("--database-url", required=True)
    args = parser.parse_args(argv)
    try:
        if args.operation == "inspect":
            prepared = capture_catalog(args.catalog_id)
            _write_inspection(prepared, args.report)
            receipt = {"catalog_id": prepared.catalog_id, "manifest_sha256": prepared.manifest_sha256, "operation": "inspect"}
        elif args.operation == "seed":
            receipt = seed_catalog(capture_catalog(args.catalog_id), args.database_url, args.expected_manifest_sha256)
        else:
            receipt = activate_catalog(args.database_url, None if args.catalog_id == "none" else args.catalog_id,
                None if args.expected_previous == "none" else args.expected_previous, args.expected_manifest_sha256, args.operation_id)
        print(json.dumps(receipt, sort_keys=True))
        return 0
    except Exception:
        print('{"error":"SYNTHETIC_PUBLICATION_FAILED"}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
