"""Deterministic revision selection and truthful receipt provenance, in memory."""
from dataclasses import asdict
import hashlib
import json

from .contracts import (AuditEnvelope, Receipt, RevisionRef, require)


def reference(entity, group, value, structured_identity=None):
    return RevisionRef(entity, group, value.revision, value.observation.source_id,
                       value.observation.receipt_id, structured_identity)


def latest(revisions, as_of):
    """Largest source revision among usable observations, never receipt order.

    Callers filter event eligibility first. Duplicate/conflict checks apply only
    to eligible versions; excluded observations remain visible in the audit.
    """
    eligible = tuple(r for r in revisions if r.observation.usable_at <= as_of)
    require(len({r.observation.source_id for r in eligible}) <= 1, 'SOURCE_CONFLICT')
    seen = {}
    for value in eligible:
        if value.revision in seen:
            require(value != seen[value.revision], 'DUPLICATE_REVISION')
            require(False, 'REVISION_CONFLICT')
        seen[value.revision] = value
    return max(eligible, key=lambda r: r.revision, default=None)


def select_inputs(timeline, history, as_of):
    fixture = latest(timeline.revisions, as_of)
    require(fixture is not None, 'NO_ELIGIBLE_FIXTURE')
    require(fixture.status == 'scheduled' and fixture.kickoff_at_utc is not None
            and fixture.kickoff_at_utc > as_of, 'FIXTURE_NOT_PREDICTABLE')
    require(fixture.timezone_verified, 'TIME_PROVENANCE_UNVERIFIED')
    known = set(history.known_team_ids)
    require({fixture.home_team_id, fixture.away_team_id} <= known, 'UNKNOWN_TEAM')
    coverage = latest(tuple(c for c in history.coverage
                            if c.season == fixture.season and c.before_date == fixture.match_date), as_of)
    require(coverage is not None and coverage.complete, 'CORE_HISTORY_INCOMPLETE')
    fixture_identity = fixture.structured_identity
    selected = [reference(fixture.fixture_id, 'fixture', fixture, fixture_identity),
                reference(fixture.season + '/' + fixture.match_date.isoformat(), 'coverage', coverage)]
    rows = []
    seen = set()
    legacy_identities = {fixture.fixture_id: fixture_identity}
    selected_ids = set()
    for match in history.matches:
        if match.season != fixture.season:
            continue
        result = latest(tuple(r for r in match.results if r.match_date < fixture.match_date), as_of)
        if result is None:
            continue
        match_identity = match.structured_identity
        require(match.match_id not in legacy_identities
                or legacy_identities[match.match_id] == match_identity, 'MATCH_IDENTITY_CONFLICT')
        require(match_identity not in seen, 'DUPLICATE_MATCH')
        require(match_identity != fixture_identity, 'TARGET_IN_HISTORY')
        require({match.home_team_id, match.away_team_id} <= known, 'UNKNOWN_TEAM')
        legacy_identities[match.match_id] = match_identity
        seen.add(match_identity)
        selected_ids.add(match.match_id)
        shots = latest(match.shots, as_of)
        selected.append(reference(match.match_id, 'result', result, match_identity))
        if shots is not None:
            require(shots.observation.first_observed_at >= result.completed_at_utc, 'SHOTS_BEFORE_COMPLETION')
            selected.append(reference(match.match_id, 'shots', shots, match_identity))
        row = dict(match_id=match.match_id, season=match.season, match_date=result.match_date.isoformat(),
                   home_team_id=match.home_team_id, away_team_id=match.away_team_id,
                   home_goals=result.home_goals, away_goals=result.away_goals)
        for field in ('home_shots', 'away_shots', 'home_shots_on_target', 'away_shots_on_target'):
            row[field] = getattr(shots, field) if shots is not None else None
        rows.append(row)
    require(selected_ids == set(coverage.expected_match_ids), 'CORE_HISTORY_INCOMPLETE')
    return fixture, tuple(sorted(rows, key=lambda r: (r['match_date'], r['match_id']))), tuple(sorted(selected))


def audit_envelope(timeline, history):
    receipts = []
    def receipt(entity, group, value, structured_identity=None):
        # Hash source values as well as timestamps; no payload values are retained
        # in the audit envelope itself. This is provenance, not authorization.
        payload = asdict(value)
        if group == 'coverage':
            payload['expected_match_ids'] = sorted(payload['expected_match_ids'])
        if structured_identity is not None:
            # Named JSON fields bind enclosing identity without delimiter ambiguity.
            payload = {'identity': asdict(structured_identity), 'revision': payload}
        raw = json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False,
                         allow_nan=False, default=lambda v: v.isoformat()).encode('utf-8')
        return Receipt(reference(entity, group, value, structured_identity), value.observation,
                       hashlib.sha256(raw).hexdigest())
    for value in timeline.revisions:
        receipts.append(receipt(timeline.fixture_id, 'fixture', value, value.structured_identity))
    for value in history.coverage:
        entity = value.season + '/' + value.before_date.isoformat()
        receipts.append(receipt(entity, 'coverage', value))
    for match in history.matches:
        for group, revisions in (('result', match.results), ('shots', match.shots)):
            for value in revisions:
                receipts.append(receipt(match.match_id, group, value, match.structured_identity))
    def key(receipt):
        observation = receipt.observation
        return (receipt.reference, observation.first_observed_at, observation.ingested_at,
                observation.provider_published_at.isoformat() if observation.provider_published_at else '',
                receipt.payload_sha256)
    return AuditEnvelope(history.snapshot_id, tuple(sorted(history.known_team_ids)), tuple(sorted(receipts, key=key)))
