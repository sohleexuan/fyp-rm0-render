"""Result-free prospective snapshots, without models, resources or implicit clocks."""
from epl_pipeline.features import CORE_COLUMNS, EXPERIMENTAL_COLUMNS, QUALITY, feature_for_fixture

from .availability import audit_envelope, select_inputs
from .contracts import FeatureSnapshot, FixtureTimeline, HistorySnapshot, instant, require


def build_feature_snapshot(fixture, history, *, as_of_utc):
    require(type(fixture) is FixtureTimeline and type(history) is HistorySnapshot, 'INVALID_INPUT')
    as_of_utc = instant(as_of_utc)
    chosen, completed, selected = select_inputs(fixture, history, as_of_utc)
    target = dict(match_id=chosen.fixture_id, season=chosen.season, match_date=chosen.match_date.isoformat(),
                  home_team_id=chosen.home_team_id, away_team_id=chosen.away_team_id)
    # Fixed v1 semantics; no configuration acquisition and no caller overrides.
    config = {'window': 5, 'readiness': {'general_min': 5, 'venue_min': 3, 'opponent_min': 1}}
    row = feature_for_fixture(target, completed, config)
    columns = tuple(CORE_COLUMNS + EXPERIMENTAL_COLUMNS)
    diagnostic_names = [f'{side}_{name}' for side in ('home', 'away') for name in QUALITY] + [
        'core_feature_missing_count', 'experimental_feature_missing_count', 'feature_missing_count', 'core_ready']
    warnings = []
    if any(row[f'{side}_season_history_count'] == 0 for side in ('home', 'away')):
        warnings.append('COLD_START')
    if not row['core_ready']:
        warnings.append('SHORT_OR_MISSING_CORE_HISTORY')
    if any(row[f'{side}_{name}'] is None for side in ('home', 'away')
           for name in ('shots_avg_5', 'shots_on_target_avg_5')):
        warnings.append('HISTORICAL_SHOTS_MISSING')
    return FeatureSnapshot('prospective-feature-snapshot-v1', 'prior-date-receipt-cutoff-v1',
        chosen.fixture_id, chosen.revision, chosen.match_date, as_of_utc, columns,
        tuple(row[c] for c in columns), tuple((k, row[k]) for k in diagnostic_names), selected,
        tuple(warnings), audit_envelope(fixture, history), chosen)
