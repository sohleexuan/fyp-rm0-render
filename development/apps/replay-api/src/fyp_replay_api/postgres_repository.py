"""SELECT-only adapters over explicit projections; outcomes remain a separate query."""
import json
from sqlalchemy import text

from .errors import ApiError
from .schemas import ActualResultResponse, FixtureSummary, InputsResponse, ModelVersionResponse, ReplayResponse


def _decode(schema, value):
    return schema.model_validate_json(json.dumps(value, allow_nan=False))


class _Context:
    def __init__(self, session, catalog_uuid, public_id, revision):
        self.session = session
        self.catalog_uuid = catalog_uuid
        self.catalog_id = public_id
        self.catalog_revision = revision


class PostgresReplayRepository(_Context):
    def fixtures(self):
        rows = self.session.execute(text("SELECT projection FROM replay.api_fixtures WHERE catalog_id=:catalog_id ORDER BY match_date,fixture_key"), {"catalog_id": self.catalog_uuid}).scalars()
        return tuple(_decode(FixtureSummary, row) for row in rows)

    def fixture(self, fixture_key):
        value = self.session.execute(text("SELECT projection FROM replay.api_fixtures WHERE catalog_id=:catalog_id AND fixture_key=:fixture_key"), {"catalog_id": self.catalog_uuid, "fixture_key": fixture_key}).scalar_one_or_none()
        if value is None:
            raise ApiError("NOT_FOUND", 404)
        return _decode(FixtureSummary, value)

    def _content(self, view, schema, fixture_key):
        value = self.session.execute(text(f"SELECT projection FROM replay.{view} WHERE catalog_id=:catalog_id AND fixture_key=:fixture_key"), {"catalog_id": self.catalog_uuid, "fixture_key": fixture_key}).scalar_one_or_none()
        if value is None:
            raise ApiError("NOT_FOUND", 404)
        return _decode(schema, value)

    def replay(self, fixture_key):
        return self._content("api_replays", ReplayResponse, fixture_key)

    def inputs(self, fixture_key):
        return self._content("api_inputs", InputsResponse, fixture_key)

    def model(self, model_version_id):
        value = self.session.execute(text("SELECT projection FROM replay.api_models WHERE catalog_id=:catalog_id AND model_version_id=:model_id"), {"catalog_id": self.catalog_uuid, "model_id": model_version_id}).scalar_one_or_none()
        if value is None:
            raise ApiError("NOT_FOUND", 404)
        return _decode(ModelVersionResponse, value)

    def fixture_for_record(self, replay_record_id):
        value = self.session.execute(text("SELECT fixture_key FROM replay.api_replays WHERE catalog_id=:catalog_id AND replay_record_id=:record_id"), {"catalog_id": self.catalog_uuid, "record_id": replay_record_id}).scalar_one_or_none()
        if value is None:
            raise ApiError("NOT_FOUND", 404)
        return value


class PostgresOutcomeRepository(_Context):
    def actual_result(self, fixture_key):
        value = self.session.execute(text("SELECT projection FROM replay.api_actual_results WHERE catalog_id=:catalog_id AND fixture_key=:fixture_key"), {"catalog_id": self.catalog_uuid, "fixture_key": fixture_key}).scalar_one_or_none()
        if value is None:
            raise ApiError("NOT_FOUND", 404)
        return _decode(ActualResultResponse, value)


def repositories_for_session(session):
    context = session.execute(text("SELECT catalog_id,public_id,catalog_revision FROM replay.api_catalog")).one_or_none()
    if context is None:
        raise ApiError("CATALOG_UNAVAILABLE", 503, retryable=False)
    if context.public_id not in {"synthetic-p1-v1", "synthetic-p2-rollback-v1"} or context.catalog_revision != context.public_id:
        raise ApiError("INVALID_RETAINED_EVIDENCE", 500)
    return (PostgresReplayRepository(session, *context), PostgresOutcomeRepository(session, *context))
