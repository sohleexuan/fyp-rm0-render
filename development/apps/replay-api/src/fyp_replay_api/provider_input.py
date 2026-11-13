"""Application-only observed-inventory policy; never a strict receipt approval."""
from datetime import timedelta
import hashlib
from typing import Literal

from pydantic import Field

from .current_season import canonical, project_results
from .upcoming import DTO, mapping_digest, team, timestamp

POLICY = 'provider-observed-prior-date-v1'
MAX_AGE_SECONDS = 300


class ProviderObservedChecks(DTO):
    policy_version: Literal['provider-observed-prior-date-v1'] = POLICY
    status: Literal['passed', 'blocked']
    checks: dict[str, bool]
    reasons: list[str]
    required_results: int = Field(ge=0, le=500)
    admitted_results: int = Field(ge=0, le=500)
    max_age_seconds: Literal[300] = MAX_AGE_SECONDS
    mapping_version: Literal['development-team-map-v2'] = 'development-team-map-v2'
    binding_sha256: str | None = None
    response_sha256: str | None = None
    projection_sha256: str | None = None
    mapping_sha256: str | None = None
    configuration_sha256: str | None = None
    target_sha256: str | None = None
    snapshot_sha256: str | None = None
    strict_snapshot_passed: Literal[False] = False
    independent_coverage_verified: Literal[False] = False
    completed_at_known: Literal[False] = False
    publication_time_known: Literal[False] = False
    predictions_available: Literal[False] = False


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def evaluate(fixture, view, aliases, eligible, declaration, summary, *, checked_at):
    """Revalidate captured inventory and exact builder inputs; no resource I/O.

    Availability of this response content uses its acquisition, never the first
    observation of FINISHED from a potentially different score/statistics value.
    Complete means closure against this captured list, not independent truth.
    """
    cutoff, built = declaration.snapshot.information_cutoff_utc, declaration.built_at_utc
    checks = dict(binding=False, coverage=False, availability=False, history=summary.core_ready is True,
                  data_age=False, timing=False)
    required, admitted = set(), {r.get('provider_match_id') for r in eligible}
    values = {}
    try:
        if view is None or view.payload is None: raise ValueError()
        fetched = view.summary.fetched_at_utc
        projected, _ = project_results(view.payload, fetched, {}, aliases, fixture,
                                       view.summary.fetched_started_at_utc, view.summary.requested_season_year)
        def content_rows(rows):
            return [{k: v for k, v in row.items() if k != 'first_finished_observed_at_utc'} for row in rows]
        if content_rows(projected.rows) != content_rows(view.rows): raise ValueError()
        limit = min(fixture.kickoff_at_utc.date(), cutoff.date())
        invalid_date = False
        for match in view.payload['matches']:
            if match['status'] != 'FINISHED' or match['id'] == fixture.provider_match_id: continue
            sides = [team(match[side + 'Team'], aliases) for side in ('home', 'away')]
            if tuple(t.canonical_team_id for t in sides) == (fixture.home_team.canonical_team_id, fixture.away_team.canonical_team_id): continue
            kickoff = timestamp(match.get('utcDate'))
            if kickoff is None:
                invalid_date = True
            elif kickoff.date() < limit:
                required.add(match['id'])
        expected_rows = [r for r in projected.rows if r['provider_match_id'] in required]
        # Archive substitutions/additions in this season cannot silently acquire
        # the provider response's availability or coverage credentials.
        fields = ('match_id', 'season', 'match_date', 'home_team_id', 'away_team_id',
                  'home_goals', 'away_goals', 'home_shots', 'away_shots', 'home_shots_on_target', 'away_shots_on_target',
                  'provider_match_id', 'content_observed_at_utc')
        def rows_key(rows):
            return sorted([{k: r.get(k) for k in fields} for r in rows], key=lambda r: r['match_id'])
        checks['coverage'] = not invalid_date and required == admitted and rows_key(expected_rows) == rows_key(eligible)
        checks['availability'] = fetched <= cutoff and all(timestamp(r.get('content_observed_at_utc')) == fetched for r in eligible)
        checks['data_age'] = (view.summary.state == 'available' and
            timedelta(0) <= checked_at - fetched < timedelta(seconds=MAX_AGE_SECONDS))
        checks['timing'] = fixture.status == 'TIMED' and cutoff <= built <= checked_at < fixture.kickoff_at_utc
        from epl_prediction.serialization import content_sha256
        from epl_prediction.prospective_contracts import SNAPSHOT_FEATURES, _number, _input_status
        snapshot = declaration.snapshot
        schema_valid = (snapshot.feature_names == SNAPSHOT_FEATURES and len(snapshot.feature_values) == 27
            and all(v is None or _number(v) for v in snapshot.feature_values))
        # Reuse only diagnostic consistency checks. This is explicitly NOT a
        # successful call to the original strict receipt validator.
        schema_valid = schema_valid and _input_status(snapshot).core_ready == summary.core_ready
        expected_fixture = declaration.snapshot.fixture
        identity = (expected_fixture.season, expected_fixture.home_team_id, expected_fixture.away_team_id, expected_fixture.kickoff_at_utc)
        target = (fixture.season_label, fixture.home_team.canonical_team_id, fixture.away_team.canonical_team_id, fixture.kickoff_at_utc)
        checks['binding'] = (schema_valid and identity == target and declaration.feature_snapshot_sha256 == content_sha256(declaration.snapshot)
                             and declaration.configuration_version == summary.configuration_version
                             and declaration.dataset_version == summary.dataset_version)
        values = dict(response_sha256=digest(view.payload), projection_sha256=digest(projected.rows),
            mapping_sha256=mapping_digest(aliases), configuration_sha256=summary.configuration_sha256,
            target_sha256=digest(fixture.model_dump(mode='json')), snapshot_sha256=declaration.feature_snapshot_sha256)
        checks['binding'] = checks['binding'] and values['response_sha256'] == view.summary.response_sha256
        values['binding_sha256'] = digest({'policy': POLICY, **values})
    except Exception:
        checks['binding'] = False
    reasons = [key.upper() + '_NOT_SATISFIED' for key, passed in checks.items() if not passed]
    return ProviderObservedChecks(status='passed' if all(checks.values()) else 'blocked', checks=checks,
        reasons=reasons, required_results=len(required), admitted_results=len(admitted - {None}), **values)
