"""FR41 projection of existing business reports. Never imports or executes the pipeline."""
from collections import Counter
import csv
import io
from pathlib import Path
import re
import stat

from .admin_data_sources import DATASET, MAX_BYTES, REPORT, SNAPSHOT, DataSourceService, season, utc

CONFIGURATION = 'increment-1-v1'
ISSUE_FILES = {kind: f'reports/{DATASET}/{kind}.csv' for kind in ('quarantine', 'duplicates', 'warnings')}
MAX_ROWS = 4096
MAX_DETAILS = 20
REASONS = {
    'quarantine': frozenset(('not_epl', 'invalid_match_date', 'date_outside_season_envelope',
        'date_after_retrieval', 'unknown_team_alias', 'same_home_away_team', 'missing_final_goals',
        'invalid_nonnegative_integer', 'result_score_conflict', 'conflicting_duplicate')),
    'duplicates': frozenset(('duplicate_record',)),
    'warnings': frozenset(('invalid_kickoff_time', 'invalid_experimental_stat',
        'shots_on_target_exceeds_shots', 'extreme_goals_review')),
}
TOTAL_FIELDS = {'accepted': 'total_accepted', 'quarantined': 'total_quarantined',
                'duplicates': 'total_duplicates', 'warnings': 'total_warnings'}
SEASON_FIELDS = {'accepted': 'accepted_row_count', 'quarantined': 'quarantined_row_count',
    'duplicates': 'duplicate_row_count', 'warnings': 'warning_count',
    'core_missing': 'matches_with_core_missing', 'experimental_missing': 'matches_with_experimental_missing',
    'date_only': 'date_only_count'}
STATS = ('home_shots', 'away_shots', 'home_shots_on_target', 'away_shots_on_target')


def count(value):
    # bool, floats, negative values and enormous values are unknown, never coerced to zero.
    return value if type(value) is int and 0 <= value <= 10_000_000 else None


class ValidationWarningService(DataSourceService):
    """Same trusted root as FR39; exactly four fixed files, no directory discovery."""
    def _csv(self, kind):
        relative = ISSUE_FILES[kind]
        try:
            current = self.root
            for component in (None, *Path(relative).parts):
                if component is not None:
                    current = current / component
                info = current.lstat()
                if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                    return None, 'unreadable'
            if not stat.S_ISREG(info.st_mode):
                return None, 'unreadable'
            with current.open('rb') as stream:
                body = stream.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                return None, 'invalid'
            reader = csv.DictReader(io.StringIO(body.decode('utf-8-sig'), newline=''), strict=True)
            if reader.fieldnames != ['season', 'source_file', 'source_row', 'reason', 'detail']:
                return None, 'invalid'
            rows = []
            for row in reader:
                if len(rows) >= MAX_ROWS or None in row or any(v is None for v in row.values()):
                    return None, 'invalid'
                rows.append(row)
            return rows, 'valid'
        except FileNotFoundError:
            return None, 'missing'
        except OSError:
            return None, 'unreadable'
        except (ValueError, UnicodeError, csv.Error):
            return None, 'invalid'

    def status(self):
        report, state = self._read(REPORT)
        totals = dict.fromkeys(TOTAL_FIELDS)
        seasons = []
        timestamp = None
        linked = False
        if report is not None:
            expected = {'dataset_version': DATASET, 'snapshot_id': SNAPSHOT, 'configuration_version': CONFIGURATION}
            if any(report.get(k) not in (None, v) for k, v in expected.items()):
                state = 'invalid'
            elif any(report.get(k) is None for k in expected):
                state = 'incomplete'
            else:
                linked = True
                timestamp = utc(report.get('created_at_utc'))
                totals = {k: count(report.get(v)) for k, v in TOTAL_FIELDS.items()}
                if timestamp is None or None in totals.values():
                    state = 'incomplete'
                entries = report.get('seasons')
                if not isinstance(entries, list) or not 0 < len(entries) <= 64:
                    state = 'incomplete'
                else:
                    labels = [e.get('season') for e in entries if isinstance(e, dict) and season(e.get('season'))]
                    for entry in entries:
                        if (not isinstance(entry, dict) or not season(entry.get('season'))
                                or labels.count(entry['season']) != 1):
                            state = 'incomplete'
                            continue
                        counts = {k: count(entry.get(v)) for k, v in SEASON_FIELDS.items()}
                        stats = entry.get('source_stat_missing')
                        counts.update({f'{s}_missing': count(stats.get(s)) if isinstance(stats, dict) else None for s in STATS})
                        if None in counts.values():
                            state = 'incomplete'
                        seasons.append({'season': entry['season'], 'counts': counts})
                    for k in TOTAL_FIELDS:
                        values = [s['counts'][k] for s in seasons]
                        if not values or None in values or totals[k] is None or sum(values) != totals[k]:
                            state = 'incomplete'
        seasons.sort(key=lambda item: item['season'])
        issues = []
        for kind, total_key in (('quarantine', 'quarantined'), ('duplicates', 'duplicates'), ('warnings', 'warnings')):
            rows, issue_state = self._csv(kind) if linked else (None, 'not_linked')
            details, reasons = [], Counter()
            recorded_rows = None
            if rows is not None:
                recorded_rows = len(rows)
                counts = Counter()
                for row in rows:
                    label = row['season']
                    if not season(label) or label not in [s['season'] for s in seasons]:
                        issue_state = 'incomplete'
                        continue
                    counts[label] += 1
                    reason = row['reason'] if row['reason'] in REASONS[kind] else 'unrecognized_reason'
                    reasons[reason] += 1
                    if reason == 'unrecognized_reason':
                        issue_state = 'incomplete'
                    source_row = row['source_row']
                    source_row = int(source_row) if re.fullmatch(r'[0-9]{1,8}', source_row) else None
                    if source_row is None or not 2 <= source_row <= 10_000_000:
                        source_row = None
                        issue_state = 'incomplete'
                    # Arbitrary filenames/details never leave this reader, even for valid reasons.
                    side = row['detail'] if reason == 'shots_on_target_exceeds_shots' and row['detail'] in ('home', 'away') else None
                    if len(details) < MAX_DETAILS:
                        details.append({'season': label, 'source_row': source_row, 'reason': reason, 'side': side})
                if totals[total_key] is None or recorded_rows != totals[total_key]:
                    issue_state = 'incomplete'
                for item in seasons:
                    if item['counts'][total_key] is None or counts[item['season']] != item['counts'][total_key]:
                        issue_state = 'incomplete'
            issues.append({'kind': kind, 'state': issue_state, 'recorded_rows': recorded_rows,
                'reason_counts': [{'reason': reason, 'count': n} for reason, n in sorted(reasons.items())],
                'details': details, 'details_truncated': recorded_rows is not None and recorded_rows > len(details)})
        quarantine = issues[0]
        unmapped = (next((r['count'] for r in quarantine['reason_counts'] if r['reason'] == 'unknown_team_alias'), 0)
                    if quarantine['state'] == 'valid' else None)
        return {'schema_version': 'admin-validation-warnings-v1', 'dataset': DATASET, 'snapshot': SNAPSHOT,
            'report_state': state, 'report_created_at_utc': timestamp, 'totals': totals,
            'seasons': seasons, 'issues': issues, 'unmapped_rows': unmapped,
            'raw_missing_count': None, 'post_imputation_missing_count': None}
