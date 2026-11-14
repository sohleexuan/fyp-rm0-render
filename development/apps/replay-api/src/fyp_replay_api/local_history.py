"""Read local processed matches and reuse the original prior-date feature function.

CSV dates are not event completion/publication timestamps. This adapter creates
an explicitly UNVERIFIED FeatureSnapshot candidate, with actual local read
observations and no invented coverage receipt. The existing validator must reject
the missing coverage closure; the feature vector is never promoted to a forecast.
No source acquisition, cleaning, pipeline, model or persistence code runs here.
"""
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re

from .prediction_preparation import LocalDataSummary, PreparationEvidence


class LocalHistoryFailure(ValueError):
    pass


@dataclass(frozen=True)
class LocalHistorySettings:
    matches_path: Path
    configuration_path: Path
    max_history_gap_days: int = 60

    def validate(self):
        for path in (self.matches_path, self.configuration_path):
            if not isinstance(path, Path) or not path.is_absolute() or str(path).startswith(('\\\\', '//')):
                raise LocalHistoryFailure('LOCAL_HISTORY_SETTINGS_INVALID')
        if type(self.max_history_gap_days) is not int or not 1 <= self.max_history_gap_days <= 366:
            raise LocalHistoryFailure('LOCAL_HISTORY_SETTINGS_INVALID')
        return self


def _utc(clock):
    value = clock()
    if type(value) is not datetime or value.tzinfo is None or value.utcoffset() is None:
        raise LocalHistoryFailure('LOCAL_HISTORY_CLOCK_INVALID')
    return value.astimezone(timezone.utc)


def _bytes(path, limit):
    # Parse and hash the SAME bounded bytes; no later re-open for interpretation.
    try:
        with path.open('rb') as stream:
            value = stream.read(limit + 1)
        if len(value) > limit:
            raise LocalHistoryFailure('LOCAL_HISTORY_FILE_TOO_LARGE')
        return value
    except FileNotFoundError:
        raise LocalHistoryFailure('LOCAL_HISTORY_FILE_MISSING') from None
    except OSError:
        raise LocalHistoryFailure('LOCAL_HISTORY_READ_FAILED') from None


def _json(raw, code):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise LocalHistoryFailure(code)
            result[key] = value
        return result
    try:
        value = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=unique,
            parse_constant=lambda _: (_ for _ in ()).throw(LocalHistoryFailure(code)))
        if type(value) is not dict:
            raise LocalHistoryFailure(code)
        return value
    except (ValueError, UnicodeError):
        raise LocalHistoryFailure(code) from None


def _configuration(raw):
    value = _json(raw, 'LOCAL_FEATURE_CONFIGURATION_INVALID')
    if (type(value.get('window')) is not int or value['window'] != 5
            or value.get('cutoff') != 'strictly_prior_date'
            or value.get('reset_each_season') is not True
            or value.get('readiness') != {'general_min': 5, 'venue_min': 3, 'opponent_min': 1}
            or any(type(v) is not int for v in value.get('readiness', {}).values())
            or not isinstance(value.get('configuration_version'), str)
            or re.fullmatch(r'[A-Za-z0-9_.-]{1,80}', value['configuration_version']) is None):
        raise LocalHistoryFailure('LOCAL_FEATURE_CONFIGURATION_INVALID')
    return value


def _rows(raw):
    from epl_prediction.contracts import match_identity, season_date
    required = {'match_id', 'competition_id', 'season', 'match_date', 'home_team_id', 'away_team_id',
                'home_goals', 'away_goals', 'result', 'home_shots', 'away_shots',
                'home_shots_on_target', 'away_shots_on_target'}
    try:
        reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig'), newline=''), strict=True)
        names = reader.fieldnames
        if not names or len(names) != len(set(names)) or not required <= set(names):
            raise ValueError()
        rows, identities = [], set()
        for source in reader:
            if len(rows) >= 20_000 or None in source or any(source[k] is None for k in names):
                raise ValueError()
            season = source['season']
            day = date.fromisoformat(source['match_date'])
            identity = match_identity(season, source['home_team_id'], source['away_team_id'])
            season_date(day, season)
            if (source['competition_id'] != 'EPL' or source['match_id'] != identity
                    or identity in identities or day.isoformat() != source['match_date']):
                raise ValueError()
            identities.add(identity)
            row = {key: source[key] for key in ('match_id', 'season', 'match_date', 'home_team_id', 'away_team_id')}
            for field in ('home_goals', 'away_goals', 'home_shots', 'away_shots', 'home_shots_on_target', 'away_shots_on_target'):
                value = source[field]
                if value == '' and 'shots' in field:
                    row[field] = None
                elif re.fullmatch(r'\d{1,5}', value):
                    row[field] = int(value)
                else:
                    raise ValueError()
            for side in ('home', 'away'):
                shots, on_target = row[side + '_shots'], row[side + '_shots_on_target']
                if shots is not None and on_target is not None and on_target > shots:
                    raise ValueError()
            result = 'H' if row['home_goals'] > row['away_goals'] else 'A' if row['home_goals'] < row['away_goals'] else 'D'
            if source['result'] != result:
                raise ValueError()
            rows.append(row)
        return rows
    except (ValueError, TypeError, KeyError, UnicodeError, csv.Error):
        raise LocalHistoryFailure('LOCAL_HISTORY_FILE_INVALID') from None


class LocalHistoryReader:
    def __init__(self, clock, settings=None, *, settings_path=None, current_results=None,
                 source_archive=None):
        self.clock, self.settings = clock, settings
        self.current_results = current_results
        self.source_archive = source_archive
        self.settings_path = Path(settings_path) if settings_path else Path(
            os.environ.get('FYP_LOCAL_HISTORY_SETTINGS') or
            Path(__file__).resolve().parents[2] / 'config' / 'local-history.json')

    def _settings(self):
        if self.settings is not None:
            return self.settings.validate()
        try:
            value = _json(_bytes(self.settings_path, 16_384), 'LOCAL_HISTORY_SETTINGS_INVALID')
            if set(value) != {'matches_path', 'configuration_path', 'max_history_gap_days'}:
                raise ValueError()
            return LocalHistorySettings(Path(value['matches_path']), Path(value['configuration_path']),
                                        value['max_history_gap_days']).validate()
        except (ValueError, TypeError):
            raise LocalHistoryFailure('LOCAL_HISTORY_SETTINGS_INVALID') from None

    def read(self, fixture):
        summary = LocalDataSummary(target_season=fixture.season_label, issues=[])
        try:
            return self._read(fixture, summary)
        except ImportError:
            summary.issues.append('LOCAL_FEATURE_BUILDER_UNAVAILABLE')
        except LocalHistoryFailure as error:
            summary.issues.append(str(error))
        except Exception:
            summary.issues.append('LOCAL_SNAPSHOT_BUILD_FAILED')
        return PreparationEvidence(fixture.provider_match_id, fixture.season_id, local_data=summary)

    def _read(self, fixture, summary):
        settings = self._settings()
        summary.max_history_gap_days = settings.max_history_gap_days
        raw = _bytes(settings.matches_path, 8_000_000)
        summary.matches_read_at_utc = _utc(self.clock)
        summary.matches_sha256 = hashlib.sha256(raw).hexdigest()
        config_raw = _bytes(settings.configuration_path, 65_536)
        summary.configuration_read_at_utc = _utc(self.clock)
        summary.configuration_sha256 = hashlib.sha256(config_raw).hexdigest()
        config = _configuration(config_raw)
        summary.configuration_version = config['configuration_version']
        rows = _rows(raw)
        view = None
        dataset_digest = summary.matches_sha256
        if self.current_results is not None:
            view = self.current_results.read(fixture)
            summary.current_season = view.summary
            if view.summary.state != 'available':
                summary.issues.append('LOCAL_CURRENT_RESULTS_STALE' if view.summary.state == 'stale' else 'LOCAL_CURRENT_RESULTS_UNAVAILABLE')
            # Never overwrite another source silently, even when the new source
            # is the official endpoint. Equal core results can coexist; missing
            # provider shots do not erase retained archive shot measurements.
            existing = {r['match_id']: r for r in rows}
            for result in view.rows:
                previous = existing.get(result['match_id'])
                if previous and any(previous[key] != result[key] for key in
                    ('season', 'match_date', 'home_team_id', 'away_team_id', 'home_goals', 'away_goals')):
                    raise LocalHistoryFailure('LOCAL_CURRENT_SOURCE_CONFLICT')
                if previous is None:
                    rows.append(result)
                else:
                    for field in ('home_shots', 'away_shots', 'home_shots_on_target', 'away_shots_on_target'):
                        incoming, retained = result[field], previous[field]
                        if incoming is not None and retained is not None and incoming != retained:
                            raise LocalHistoryFailure('LOCAL_CURRENT_SOURCE_CONFLICT')
                        if retained is None:
                            previous[field] = incoming
                    # Individually valid partial sources can form an invalid
                    # pair when combined. Reject that conflict too.
                    for side in ('home', 'away'):
                        shots, on_target = previous[side + '_shots'], previous[side + '_shots_on_target']
                        if shots is not None and on_target is not None and on_target > shots:
                            raise LocalHistoryFailure('LOCAL_CURRENT_SOURCE_CONFLICT')
                    previous.update({key: result[key] for key in ('provider_match_id', 'first_finished_observed_at_utc', 'content_observed_at_utc')})
            if view.summary.response_sha256 is not None:
                from .provider_input import digest
                from .upcoming import mapping_digest
                dataset_digest = digest([summary.matches_sha256, view.summary.response_sha256,
                    digest(view.rows), mapping_digest(self.current_results.aliases), summary.configuration_sha256])
        summary.row_count = len(rows)
        summary.seasons = sorted({r['season'] for r in rows})
        days = sorted(r['match_date'] for r in rows)
        summary.first_match_date = date.fromisoformat(days[0]) if days else None
        summary.latest_match_date = date.fromisoformat(days[-1]) if days else None
        summary.dataset_version = 'local-content-' + dataset_digest
        if self.source_archive is not None:
            if view is None or not view.source_captures:
                raise LocalHistoryFailure('SOURCE_ARCHIVE_MISSING')
            try:
                for capture in view.source_captures:
                    self.source_archive.validate_receipt(capture)
            except ValueError:
                raise LocalHistoryFailure('SOURCE_ARCHIVE_INVALID') from None
        cutoff = _utc(self.clock)
        if cutoff < max(summary.matches_read_at_utc, summary.configuration_read_at_utc):
            raise LocalHistoryFailure('LOCAL_HISTORY_CLOCK_INVALID')
        summary.input_cutoff_utc = cutoff
        if not rows:
            summary.issues.append('LOCAL_HISTORY_EMPTY')
        if fixture.season_label not in summary.seasons:
            summary.issues.append('LOCAL_SEASON_MISSING')
        all_teams = {r[k] for r in rows for k in ('home_team_id', 'away_team_id')}
        home, away = fixture.home_team.canonical_team_id, fixture.away_team.canonical_team_id
        if not home or not away or home == away:
            raise LocalHistoryFailure('LOCAL_FIXTURE_MAPPING_UNAVAILABLE')
        if not {home, away} <= all_teams:
            summary.issues.append('LOCAL_TEAM_MISSING')
        if fixture.status != 'TIMED' or fixture.kickoff_at_utc is None:
            raise LocalHistoryFailure('LOCAL_KICKOFF_UNCONFIRMED')
        if fixture.kickoff_at_utc <= cutoff:
            raise LocalHistoryFailure('LOCAL_KICKOFF_NOT_FUTURE')
        target_day = fixture.kickoff_at_utc.date()
        target = {'season': fixture.season_label, 'home_team_id': home, 'away_team_id': away}
        # Exclude target identity even if a malformed/rescheduled target date is
        # earlier in the file. Also exclude cutoff-date rows: no exact completion
        # time is retained, so within-day availability cannot be established.
        eligible, excluded_target, excluded_date, excluded_availability = [], 0, 0, 0
        for row in rows:
            if row['season'] != fixture.season_label:
                continue  # Existing semantics reset at every season boundary.
            if all(row[key] == value for key, value in target.items()):
                excluded_target += 1
            elif row['match_date'] >= min(target_day, cutoff.date()).isoformat():
                excluded_date += 1
            elif row.get('content_observed_at_utc') is not None and datetime.fromisoformat(row['content_observed_at_utc']) > cutoff:
                excluded_availability += 1
            else:
                eligible.append(row)
        if summary.current_season is not None:
            summary.current_season.eligible_results = sum('provider_match_id' in row for row in eligible)
            summary.current_season.excluded_by_availability = excluded_availability
        summary.eligible_match_count = len(eligible)
        summary.excluded_target_count, summary.excluded_date_count = excluded_target, excluded_date
        last = max((r['match_date'] for r in eligible), default=None)
        summary.latest_eligible_match_date = date.fromisoformat(last) if last else None
        latest_prior = max((r['match_date'] for r in rows
            if r['match_date'] < min(target_day, cutoff.date()).isoformat()), default=None)
        gap_base = summary.latest_eligible_match_date or (date.fromisoformat(latest_prior) if latest_prior else None)
        if gap_base is not None:
            summary.history_gap_days = max(0, (target_day - gap_base).days)
            if summary.history_gap_days > settings.max_history_gap_days:
                summary.issues.append('LOCAL_HISTORY_TOO_OLD')
        for side, team in (('home', home), ('away', away)):
            history = [r for r in eligible if team in (r['home_team_id'], r['away_team_id'])]
            setattr(summary, side + '_history_count', len(history))
            latest = max((r['match_date'] for r in history), default=None)
            setattr(summary, side + '_latest_match_date', date.fromisoformat(latest) if latest else None)
        if not summary.home_history_count or not summary.away_history_count:
            summary.issues.append('LOCAL_TEAM_HISTORY_MISSING')
        if summary.history_gap_days is None and rows:
            summary.issues.append('LOCAL_PRIOR_HISTORY_MISSING')
        team_gaps = [(target_day - value).days for value in
            (summary.home_latest_match_date, summary.away_latest_match_date) if value is not None]
        if team_gaps:
            summary.history_gap_days = max(team_gaps + ([summary.history_gap_days] if summary.history_gap_days is not None else []))
            if summary.history_gap_days > settings.max_history_gap_days and 'LOCAL_HISTORY_TOO_OLD' not in summary.issues:
                summary.issues.append('LOCAL_HISTORY_TOO_OLD')
        evidence = self._build(fixture, target_day, target, eligible, all_teams, config, cutoff, summary)
        if self.source_archive is not None:
            from .source_archive import build_binding
            try:
                binding = build_binding(fixture, view, eligible, cutoff,
                    evidence.declaration.feature_snapshot_sha256, view.source_captures,
                    aliases=self.current_results.aliases)
            except ValueError:
                raise LocalHistoryFailure('SOURCE_ARCHIVE_INVALID') from None
            evidence = replace(evidence, source_archive=binding)
        if view is not None:
            from .provider_input import evaluate
            summary.provider_observed = evaluate(fixture, view, self.current_results.aliases, eligible,
                evidence.declaration, summary, checked_at=_utc(self.clock))
        return evidence

    def _build(self, fixture, target_day, target, rows, all_teams, config, cutoff, summary):
        from epl_pipeline.features import CORE_COLUMNS, EXPERIMENTAL_COLUMNS, QUALITY, feature_for_fixture
        from epl_prediction.contracts import (AuditEnvelope, FeatureSnapshot, FixtureRevision,
            Observation, Receipt, RevisionRef, match_identity)
        from epl_prediction.serialization import content_sha256
        from .input_snapshot_contract import InputSnapshotDeclaration, InputSnapshotExpectation

        target['match_id'] = match_identity(target['season'], target['home_team_id'], target['away_team_id'])
        target['match_date'] = target_day.isoformat()
        # The SAME pure computation used by build_feature_snapshot. No feature
        # formula, column order, window, readiness or imputation is reimplemented.
        values = feature_for_fixture(target, rows, config)
        columns = tuple(CORE_COLUMNS + EXPERIMENTAL_COLUMNS)
        diagnostic_names = tuple(f'{side}_{name}' for side in ('home', 'away') for name in QUALITY) + (
            'core_feature_missing_count', 'experimental_feature_missing_count', 'feature_missing_count', 'core_ready')
        warnings = []
        if not values['home_season_history_count'] or not values['away_season_history_count']:
            warnings.append('COLD_START')
        if not values['core_ready']:
            warnings.append('SHORT_OR_MISSING_CORE_HISTORY')
            summary.issues.append('LOCAL_HISTORY_INSUFFICIENT')
        if any(values[f'{side}_{name}'] is None for side in ('home', 'away')
               for name in ('shots_avg_5', 'shots_on_target_avg_5')):
            warnings.append('HISTORICAL_SHOTS_MISSING')
        # This observation means "read this schedule now", not a provider receipt
        # or historical publication. Revision 1 is local to this content-addressed
        # observation; it is never represented as a provider revision number.
        schedule_digest = content_sha256(fixture.model_dump(mode='json'))
        observed = Observation('local-schedule-view-' + schedule_digest, 'local-read-' + cutoff.isoformat(),
                               cutoff, cutoff, None)
        revision = FixtureRevision(target['match_id'], 1, target['season'], target['home_team_id'],
            target['away_team_id'], target_day, fixture.kickoff_at_utc, 'scheduled', 'UTC', True,
            'validated-provider-utc-field-not-source-authentication', observed)
        fixture_ref = RevisionRef(revision.fixture_id, 'fixture', revision.revision,
                                  observed.source_id, observed.receipt_id, revision.structured_identity)
        receipt = Receipt(fixture_ref, observed, content_sha256({'identity': revision.structured_identity, 'revision': revision}))
        # Keep only the truthful local fixture observation. A result-date CSV has
        # no ResultRevision.completed_at_utc or attested CoverageRevision. Do not
        # fabricate either to make build_feature_snapshot/validate_snapshot pass.
        audit = AuditEnvelope(summary.dataset_version, tuple(sorted(all_teams)), (receipt,))
        snapshot = FeatureSnapshot('prospective-feature-snapshot-v1', 'prior-date-receipt-cutoff-v1',
            revision.fixture_id, revision.revision, target_day, cutoff, columns,
            tuple(values[c] for c in columns), tuple((name, values[name]) for name in diagnostic_names),
            (fixture_ref,), tuple(warnings), audit, revision)
        built = _utc(self.clock)
        if built < cutoff:
            raise LocalHistoryFailure('LOCAL_HISTORY_CLOCK_INVALID')
        summary.built_at_utc, summary.candidate_built = built, True
        summary.feature_count = len(columns)
        summary.core_missing_count = values['core_feature_missing_count']
        summary.experimental_missing_count = values['experimental_feature_missing_count']
        summary.core_ready = values['core_ready']
        for side in ('home', 'away'):
            for name in ('venue_history_count', 'opponent_history_count'):
                setattr(summary, f'{side}_{name}', values[f'{side}_{name}'])
        summary.issues.append('LOCAL_HISTORY_RECEIPTS_INCOMPLETE')
        retrieval_times = [summary.matches_read_at_utc, summary.configuration_read_at_utc]
        if summary.current_season is not None and summary.current_season.fetched_at_utc is not None:
            retrieval_times.append(summary.current_season.fetched_at_utc)
        declaration = InputSnapshotDeclaration('local-candidate-' + content_sha256(snapshot),
            content_sha256(snapshot), snapshot, summary.dataset_version, summary.configuration_version,
            built, max(retrieval_times), 'prospective_unverified')
        expected = InputSnapshotExpectation(revision, summary.dataset_version, summary.configuration_version)
        return PreparationEvidence(fixture.provider_match_id, fixture.season_id, expected, declaration, summary)
