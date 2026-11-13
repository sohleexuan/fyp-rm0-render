"""Read-only fixture ownership and display projection services."""
import base64
from datetime import date
import json

from .errors import ApiError
from .projections import project_actual, project_inputs, project_model, project_replay
from .schemas import CATALOG_ID, CatalogResponse, ExplanationMethod, ExplanationsResponse


class DisplayService:
    def __init__(self, replays, outcomes):
        self.replays = replays
        self.outcomes = outcomes
        self.catalog_id = getattr(replays, "catalog_id", CATALOG_ID)
        self.catalog_revision = getattr(replays, "catalog_revision", CATALOG_ID)
        if self.catalog_id != self.catalog_revision or self.catalog_id not in {CATALOG_ID, "synthetic-p2-rollback-v1"}:
            raise ApiError("INVALID_RETAINED_EVIDENCE", 500)
        if (getattr(outcomes, "catalog_id", self.catalog_id), getattr(outcomes, "catalog_revision", self.catalog_revision)) != (self.catalog_id, self.catalog_revision):
            raise ApiError("INVALID_RETAINED_EVIDENCE", 500)

    def check_catalog(self, catalog_id):
        if catalog_id is not None and catalog_id != self.catalog_id:
            raise ApiError("CATALOG_CHANGED", 409, field="catalog_id")

    def _record_context(self, record):
        if (record.catalog_id, record.catalog_revision) != (self.catalog_id, self.catalog_revision):
            raise ApiError("INVALID_RETAINED_EVIDENCE", 500)
        return record

    def catalog(self, *, season=None, date_from=None, date_to=None, team_id=None, limit=20, cursor=None):
        if season is not None and (not 1900 <= int(season[:4]) <= 9998 or int(season[5:]) != (int(season[:4]) + 1) % 100):
            raise ApiError("INVALID_QUERY", 422, field="season")
        if date_from is not None and date_to is not None and date_from > date_to:
            raise ApiError("INVALID_QUERY", 422, field="date_to")
        filters = {"season": season, "date_from": date_from.isoformat() if date_from else None,
            "date_to": date_to.isoformat() if date_to else None, "team_id": team_id}
        offset = 0
        if cursor is not None:
            try:
                payload = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
                if set(payload) != {"catalog_id", "offset", "filters"} or payload["catalog_id"] != self.catalog_id or payload["filters"] != filters:
                    raise ApiError("CATALOG_CHANGED", 409, field="cursor")
                offset = payload["offset"]
                if type(offset) is not int or offset <= 0:
                    raise ValueError
            except ApiError:
                raise
            except Exception:
                raise ApiError("INVALID_QUERY", 422, field="cursor") from None
        rows = tuple(row for row in self.replays.fixtures() if (season is None or row.identity.season == season)
            and (date_from is None or date.fromisoformat(row.match_date) >= date_from)
            and (date_to is None or date.fromisoformat(row.match_date) <= date_to)
            and (team_id is None or team_id in (row.identity.home_team_id, row.identity.away_team_id)))
        if offset > len(rows):
            raise ApiError("INVALID_QUERY", 422, field="cursor")
        selected = rows[offset:offset + limit]
        next_cursor = None
        if offset + limit < len(rows):
            value = {"catalog_id": self.catalog_id, "offset": offset + limit, "filters": filters}
            next_cursor = base64.urlsafe_b64encode(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).decode().rstrip("=")
        return CatalogResponse(catalog_id=self.catalog_id, catalog_revision=self.catalog_revision, items=selected, next_cursor=next_cursor)

    def _fixture_record(self, fixture_key, replay_record_id=None):
        self.replays.fixture(fixture_key)
        record = self._record_context(self.replays.replay(fixture_key))
        if replay_record_id is not None and self.replays.fixture_for_record(replay_record_id) != fixture_key:
            raise ApiError("INVALID_SCOPE", 403, field="replay_record_id")
        return record

    def replay(self, fixture_key, replay_record_id=None):
        return project_replay(self._fixture_record(fixture_key, replay_record_id))

    def inputs(self, fixture_key, replay_record_id=None):
        self._fixture_record(fixture_key, replay_record_id)
        return project_inputs(self._record_context(self.replays.inputs(fixture_key)))

    def actual(self, fixture_key, result_revision_id=None):
        fixture = self.replays.fixture(fixture_key)
        result = self._record_context(self.outcomes.actual_result(fixture_key))
        if fixture.actual_result_available != (result.availability == "available"):
            raise ApiError("INVALID_RETAINED_EVIDENCE", 500)
        if result.result is not None and result.result.match_date != fixture.match_date:
            raise ApiError("INVALID_RETAINED_EVIDENCE", 500)
        if result_revision_id is not None and (result.result is None or result.result.revision_id != result_revision_id):
            raise ApiError("INVALID_SCOPE", 403, field="result_revision_id")
        return project_actual(result)

    def explanations(self, replay_record_id, component_id=None):
        fixture_key = self.replays.fixture_for_record(replay_record_id)
        replay = self._record_context(self.replays.replay(fixture_key))
        model = self._record_context(self.replays.model(replay.model_version_id))
        if component_id is not None and component_id not in {component.component_id for component in model.components}:
            raise ApiError("INVALID_SCOPE", 403, field="component_id")
        return ExplanationsResponse(catalog_id=self.catalog_id, catalog_revision=self.catalog_revision,
            replay_record_id=replay_record_id, component_id=component_id, methods=(
            ExplanationMethod(method="linear_score_contributions", availability="not_retained", reason_code="EXACT_OPERANDS_NOT_RETAINED"),
            ExplanationMethod(method="shap", availability="not_implemented", reason_code="SHAP_NOT_IMPLEMENTED"),
        ))

    def model(self, model_version_id):
        return project_model(self._record_context(self.replays.model(model_version_id)))
