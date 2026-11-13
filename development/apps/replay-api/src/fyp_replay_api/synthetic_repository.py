"""Bounded static synthetic JSON readers; no executable artifacts or real catalog."""
import hashlib
import json
from pathlib import Path
from types import MappingProxyType

from .errors import ApiError
from .schemas import ActualResultResponse, FixtureSummary, InputsResponse, ModelVersionResponse, ReplayResponse
from .settings import Settings

FILES = frozenset({"manifest.json", "fixtures.jsonl", "input-snapshots.jsonl", "predictions.jsonl",
    "actual-results.jsonl", "model-versions.json", "feature-definitions.json"})
MAX_FILE_BYTES = 256_000


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON field")
        result[key] = value
    return result


def strict_json(raw: str):
    def invalid_constant(value):
        raise ValueError("Non-finite JSON constant")
    return json.loads(raw, object_pairs_hook=_pairs, parse_constant=invalid_constant)


def _redirect(path: Path) -> bool:
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def _read(settings: Settings, name: str) -> str:
    if name not in FILES:
        raise ValueError("Unapproved synthetic file")
    root = settings.fixture_root
    if any(_redirect(part) for part in (root, *root.parents)):
        raise ValueError("Redirected synthetic fixture root")
    path = root / name
    if _redirect(path) or not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("Invalid synthetic fixture file")
    with path.open("rb") as stream:
        captured = stream.read(MAX_FILE_BYTES + 1)
    if len(captured) > MAX_FILE_BYTES:
        raise ValueError("Oversized synthetic fixture file")
    return captured.decode("utf-8")


def _records(settings: Settings, name: str, schema):
    records = []
    for line in _read(settings, name).splitlines():
        if not line.strip():
            raise ValueError("Empty synthetic record")
        value = strict_json(line)
        if name == "predictions.jsonl":
            if "content_sha256" in value:
                raise ValueError("Synthetic digest must identify actual authored content")
            canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
            value["content_sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        records.append(schema.model_validate_json(json.dumps(value, allow_nan=False)))
    return tuple(records)


def _unique(records, key):
    values = {}
    for record in records:
        identifier = getattr(record, key)
        if identifier in values:
            raise ValueError("Duplicate synthetic identity")
        values[identifier] = record
    return MappingProxyType(values)


class SyntheticReplayRepository:
    catalog_id = catalog_revision = "synthetic-p1-v1"
    def __init__(self, settings: Settings):
        root = settings.fixture_root
        manifest = strict_json(_read(settings, "manifest.json"))
        if {path.name for path in root.iterdir()} != FILES:
            raise ValueError("Unexpected synthetic file inventory")
        if not isinstance(manifest, dict) or manifest.get("final_test_authorized") is not False or type(manifest.get("fixture_count")) is not int:
            raise ValueError("Invalid synthetic manifest types")
        if manifest != {"schema_version": "synthetic-display-manifest-v1", "catalog_id": settings.catalog_id,
            "evidence_mode": "synthetic_demo", "final_test_authorized": False, "fixture_count": 4,
            "files": sorted(FILES - {"manifest.json"})}:
            raise ValueError("Invalid synthetic manifest")
        self._fixtures = _unique(_records(settings, "fixtures.jsonl", FixtureSummary), "fixture_key")
        self._replays = _unique(_records(settings, "predictions.jsonl", ReplayResponse), "fixture_key")
        self._inputs = _unique(_records(settings, "input-snapshots.jsonl", InputsResponse), "fixture_key")
        model_values = strict_json(_read(settings, "model-versions.json"))
        self._models = _unique(tuple(ModelVersionResponse.model_validate_json(json.dumps(value)) for value in model_values), "model_version_id")
        definitions = strict_json(_read(settings, "feature-definitions.json"))
        if not isinstance(definitions, list) or len(definitions) != 27 or len({row["name"] for row in definitions}) != 27:
            raise ValueError("Invalid synthetic feature registry")
        if set(self._fixtures) != {f"syn-{number:03}" for number in range(1, 5)} or set(self._fixtures) != set(self._replays) or set(self._fixtures) != set(self._inputs):
            raise ValueError("Synthetic fixture association mismatch")
        structured = set()
        record_ids = {}
        for fixture in self._fixtures.values():
            identity = fixture.identity
            key = (identity.competition, identity.season, identity.home_team_id, identity.away_team_id)
            if key in structured:
                raise ValueError("Duplicate structured fixture")
            structured.add(key)
            replay, inputs = self._replays[fixture.fixture_key], self._inputs[fixture.fixture_key]
            if replay.replay_record_id != inputs.replay_record_id or replay.replay_record_id in record_ids:
                raise ValueError("Replay association mismatch")
            record_ids[replay.replay_record_id] = fixture.fixture_key
            if replay.model_version_id not in self._models or replay.time.match_date != fixture.match_date or replay.time.history_date_exclusive != fixture.match_date:
                raise ValueError("Record metadata mismatch")
            if replay.input_snapshot_id != inputs.input_snapshot_id or fixture.saved_prediction_available != (replay.availability == "available") or fixture.retained_inputs_available != (inputs.availability == "available"):
                raise ValueError("Availability association mismatch")
            if inputs.availability == "available":
                if inputs.quality is not None and any(day is not None and day >= fixture.match_date for day in (
                    inputs.quality.home_max_history_date, inputs.quality.away_max_history_date)):
                    raise ValueError("History date is not strictly earlier than target")
                public_definitions = [{"name": row.name, "unit": row.unit, "display_label": row.display_label,
                    "used_by_component_ids": list(row.used_by_component_ids)} for row in inputs.features]
                if public_definitions != definitions:
                    raise ValueError("Feature registry association mismatch")
        self._record_ids = MappingProxyType(record_ids)

    def fixtures(self):
        return tuple(sorted(self._fixtures.values(), key=lambda row: (row.match_date, row.fixture_key)))

    def fixture(self, fixture_key):
        try:
            return self._fixtures[fixture_key]
        except KeyError:
            raise ApiError("NOT_FOUND", 404) from None

    def replay(self, fixture_key):
        self.fixture(fixture_key)
        return self._replays[fixture_key]

    def inputs(self, fixture_key):
        self.fixture(fixture_key)
        return self._inputs[fixture_key]

    def model(self, model_version_id):
        try:
            return self._models[model_version_id]
        except KeyError:
            raise ApiError("NOT_FOUND", 404) from None

    def fixture_for_record(self, replay_record_id):
        try:
            return self._record_ids[replay_record_id]
        except KeyError:
            raise ApiError("NOT_FOUND", 404) from None


class SyntheticOutcomeRepository:
    """Outcome file is read only when the explicit reveal endpoint invokes us."""
    catalog_id = catalog_revision = "synthetic-p1-v1"
    def __init__(self, settings: Settings):
        self._settings = settings

    def actual_result(self, fixture_key):
        records = _unique(_records(self._settings, "actual-results.jsonl", ActualResultResponse), "fixture_key")
        try:
            return records[fixture_key]
        except KeyError:
            raise ApiError("NOT_FOUND", 404) from None
