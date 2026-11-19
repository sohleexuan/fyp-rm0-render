"""Effective-dated freshness rule for a locally collected strict-input inventory."""
from contextlib import closing
from dataclasses import dataclass
import json
from pathlib import Path
import sqlite3

from epl_prediction.contracts import match_identity

from .freshness import ACCEPTED_REVISION_RULE, ITEM_GROUPS
from .source_archive import _canonical, _digest, _require, _utc, utc_now


POLICY_VERSION = 'strict-local-inventory-freshness-v1'
DATABASE = 'policy.sqlite'
CRITERIA = (
    'For each selected input, compare its version with the latest locally accepted revision '
    'at or before the information cutoff. A complete accepted inventory for that input '
    'is required to pass. A valid superseding revision or withdrawal blocks it. '
    'Missing or unverifiable coverage leaves the revision check unknown.'
)


@dataclass(frozen=True)
class PolicyDecision:
    rule: str | None
    reason: str
    version: str | None = None
    effective_from_utc: str | None = None
    expires_at_utc: str | None = None
    policy_sha256: str | None = None


def _scope(fixture, provider_match_ids):
    _require(provider_match_ids and
             all(type(mid) is int and mid > 0 and type(entity) is str and entity
                 for mid, entity in provider_match_ids.items())
             and len(set(provider_match_ids.values())) == len(provider_match_ids),
             'FRESHNESS_POLICY_INVALID_INVENTORY')
    return dict(provider=fixture.provider, competition_id=fixture.competition_id, season_id=fixture.season_id,
                season=fixture.season_label, provider_match_id=fixture.provider_match_id,
                home=fixture.home_team.canonical_team_id, away=fixture.away_team.canonical_team_id,
                kickoff_utc=_utc(fixture.kickoff_at_utc).isoformat(),
                history_ids=sorted([mid, entity] for mid, entity in provider_match_ids.items()))


def activate_policy(directory, fixture, provider_match_ids):
    """Offline only. Commit the scoped declaration, then stamp its actual activation and persist the receipt."""
    scope = _scope(fixture, provider_match_ids)
    declaration = dict(version=POLICY_VERSION, rule=ACCEPTED_REVISION_RULE,
                       items=list(ITEM_GROUPS), criteria=CRITERIA, scope=scope,
                       expires_at_utc=scope['kickoff_utc'])
    digest = _digest(declaration)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(directory / DATABASE)) as db:
        _require(db.execute('PRAGMA journal_mode').fetchone()[0] == 'delete',
                 'FRESHNESS_POLICY_JOURNAL_MODE_INVALID')
        db.execute('PRAGMA synchronous=FULL')
        with db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE IF NOT EXISTS policy (id INTEGER PRIMARY KEY CHECK(id=1), '
                       'sha256 TEXT NOT NULL, declaration BLOB NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS activation (id INTEGER PRIMARY KEY CHECK(id=1), '
                       'receipt BLOB NOT NULL, sha256 TEXT NOT NULL)')
            db.execute('INSERT OR IGNORE INTO policy VALUES (1, ?, ?)', (digest, _canonical(declaration)))
            _require(db.execute('SELECT sha256, declaration FROM policy').fetchone()
                     == (digest, _canonical(declaration)), 'FRESHNESS_POLICY_ALREADY_BOUND')
        with db:
            db.execute('BEGIN EXCLUSIVE')
            stored = db.execute('SELECT receipt, sha256 FROM activation').fetchone()
            if stored is None:
                effective = utc_now()
                _require(effective < _utc(scope['kickoff_utc']), 'FRESHNESS_POLICY_EXPIRED')
                receipt = dict(policy_sha256=digest, version=POLICY_VERSION,
                               effective_from_utc=effective.isoformat(), expires_at_utc=scope['kickoff_utc'])
                db.execute('INSERT INTO activation VALUES (1, ?, ?)', (_canonical(receipt), _digest(receipt)))
            else:
                receipt = json.loads(stored[0])
                _require(stored[1] == _digest(receipt) and receipt['policy_sha256'] == digest,
                         'FRESHNESS_POLICY_RECEIPT_INVALID')
    return declaration, receipt


def review_policy(policy_directory, fixture, snapshot, provider_match_ids):
    """Read the server-owned declaration and its durable activation as of this snapshot's cutoff."""
    if policy_directory is None:
        return PolicyDecision(None, 'record_unavailable')
    path = Path(policy_directory).resolve() / DATABASE
    if not path.is_file():
        return PolicyDecision(None, 'record_unavailable')
    try:
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
            row = db.execute('SELECT p.declaration, p.sha256, a.receipt, a.sha256 '
                             'FROM policy p JOIN activation a ON p.id=a.id WHERE p.id=1').fetchone()
        if row is None:
            return PolicyDecision(None, 'record_unavailable')
        raw, digest, receipt_raw, receipt_digest = row
        doc, receipt = json.loads(raw), json.loads(receipt_raw)
        _require(_digest(doc) == digest == receipt['policy_sha256'] and _digest(receipt) == receipt_digest
                 and doc['version'] == receipt['version'] == POLICY_VERSION
                 and doc['rule'] == ACCEPTED_REVISION_RULE and doc['criteria'] == CRITERIA
                 and doc['items'] == list(ITEM_GROUPS)
                 and doc['scope']['kickoff_utc'] == doc['expires_at_utc'] == receipt['expires_at_utc'])
        effective = _utc(receipt['effective_from_utc'])
        expires = _utc(receipt['expires_at_utc'])
        _require(effective < expires)
        details = dict(version=POLICY_VERSION, policy_sha256=digest, effective_from_utc=effective.isoformat(),
                       expires_at_utc=expires.isoformat())
        cutoff = _utc(snapshot.information_cutoff_utc)
        if cutoff < effective:
            return PolicyDecision(None, 'not_yet_effective', **details)
        if cutoff >= expires:
            return PolicyDecision(None, 'expired', **details)
        scope = doc['scope']
        selected = {ref.entity_id for ref in snapshot.selected_revisions if ref.group == 'result'}
        target_id = match_identity(scope['season'], scope['home'], scope['away'])
        if (scope != _scope(fixture, provider_match_ids) or snapshot.fixture_id != target_id
                or snapshot.fixture.kickoff_at_utc != expires
                or snapshot.history_date_exclusive != expires.date()
                or selected != set(provider_match_ids.values())):
            return PolicyDecision(None, 'out_of_scope', **details)
        return PolicyDecision(ACCEPTED_REVISION_RULE, 'applies', **details)
    except (OSError, sqlite3.Error, TypeError, ValueError, KeyError):
        return PolicyDecision(None, 'invalid_record')
