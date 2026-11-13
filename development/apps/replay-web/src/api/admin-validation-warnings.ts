import { AuthError } from './admin';

export const RECORD_STATES = {
  valid:'Recorded; selected fields available', incomplete:'Partial / incomplete record', missing:'Missing record',
  invalid:'Invalid or unmatched record', unreadable:'Cannot safely read record', not_linked:'Not used; report association unavailable',
} as const;
export const TOTAL_LABELS = {accepted:'Accepted rows', quarantined:'Quarantined rows', duplicates:'Duplicate rows removed', warnings:'Cleaning warning entries'} as const;
export const SEASON_LABELS = {
  ...TOTAL_LABELS, core_missing:'Matches with generated core features missing',
  experimental_missing:'Matches with generated experimental features missing', date_only:'Matches with date-only timing',
  home_shots_missing:'Cleaned home shots missing', away_shots_missing:'Cleaned away shots missing',
  home_shots_on_target_missing:'Cleaned home shots on target missing', away_shots_on_target_missing:'Cleaned away shots on target missing',
} as const;
export const REASON_LABELS = {
  not_epl:'Non-EPL row', invalid_match_date:'Invalid match date', date_outside_season_envelope:'Date outside season envelope',
  date_after_retrieval:'Date after recorded retrieval', unknown_team_alias:'Unmapped team alias',
  same_home_away_team:'Same home and away team', missing_final_goals:'Missing final goals',
  invalid_nonnegative_integer:'Invalid nonnegative integer', result_score_conflict:'Result and score conflict',
  conflicting_duplicate:'Conflicting duplicate', duplicate_record:'Duplicate record', invalid_kickoff_time:'Invalid kickoff time',
  invalid_experimental_stat:'Invalid experimental statistic', shots_on_target_exceeds_shots:'Shots on target exceed shots',
  extreme_goals_review:'Extreme goals recorded for review', unrecognized_reason:'Unknown / unrecognized recorded reason',
} as const;
export const ISSUE_LABELS = {quarantine:'Quarantine log', duplicates:'Duplicate log', warnings:'Cleaning warning log'} as const;
type RecordState = keyof typeof RECORD_STATES;
type Reason = keyof typeof REASON_LABELS;
type Counts<K extends string> = Record<K, number | null>;
export type ValidationWarnings = {
  schema_version:'admin-validation-warnings-v1'; dataset:'increment1-v1'; snapshot:'football-data-20260914';
  report_state:RecordState; report_created_at_utc:string | null;
  totals:Counts<keyof typeof TOTAL_LABELS>;
  seasons:{season:string; counts:Counts<keyof typeof SEASON_LABELS>}[];
  issues:{kind:keyof typeof ISSUE_LABELS; state:RecordState; recorded_rows:number | null;
    reason_counts:{reason:Reason; count:number}[];
    details:{season:string; source_row:number | null; reason:Reason; side:'home' | 'away' | null}[];
    details_truncated:boolean}[];
  unmapped_rows:number | null; raw_missing_count:null; post_imputation_missing_count:null;
};
function invalid(): never { throw new AuthError(503); }
function object(value:unknown): Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : invalid();
}
function enumKey<T extends object>(value:unknown, labels:T): keyof T {
  return typeof value === 'string' && Object.hasOwn(labels, value) ? value as keyof T : invalid();
}
function count(value:unknown):number | null {
  return value === null || (typeof value === 'number' && Number.isInteger(value) && value >= 0 && value <= 10_000_000) ? value : invalid();
}
function counts<K extends string>(value:unknown, labels:Record<K, string>):Counts<K> {
  const raw = object(value);
  return Object.fromEntries(Object.keys(labels).map(key => [key, count(raw[key])])) as Counts<K>;
}
function array<T>(value:unknown, max:number, parse:(item:unknown) => T):T[] {
  return Array.isArray(value) && value.length <= max ? value.map(parse) : invalid();
}
function season(value:unknown):string {
  if (typeof value !== 'string' || !/^20\d{2}\/\d{2}$/.test(value) || Number(value.slice(-2)) !== (Number(value.slice(0,4)) + 1) % 100) return invalid();
  return value;
}
export function parseValidationWarnings(value:unknown):ValidationWarnings {
  const raw = object(value);
  if (raw.schema_version !== 'admin-validation-warnings-v1' || raw.dataset !== 'increment1-v1' || raw.snapshot !== 'football-data-20260914'
    || raw.raw_missing_count !== null || raw.post_imputation_missing_count !== null) return invalid();
  const timestamp = raw.report_created_at_utc;
  if (timestamp !== null && (typeof timestamp !== 'string' || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$/.test(timestamp) || !Number.isFinite(Date.parse(timestamp)))) return invalid();
  const seasons = array(raw.seasons, 64, value => {
    const item = object(value); return {season:season(item.season), counts:counts(item.counts, SEASON_LABELS)};
  });
  if (new Set(seasons.map(item => item.season)).size !== seasons.length) return invalid();
  const issues = array<ValidationWarnings['issues'][number]>(raw.issues, 3, value => {
    const item = object(value);
    if (typeof item.details_truncated !== 'boolean') return invalid();
    return {kind:enumKey(item.kind, ISSUE_LABELS), state:enumKey(item.state, RECORD_STATES), recorded_rows:count(item.recorded_rows),
      reason_counts:array(item.reason_counts, 16, value => {
        const r = object(value), n = count(r.count); if (n === null) return invalid();
        return {reason:enumKey(r.reason, REASON_LABELS), count:n};
      }), details:array<ValidationWarnings['issues'][number]['details'][number]>(item.details, 20, value => {
        const d = object(value);
        if (d.side !== null && d.side !== 'home' && d.side !== 'away') return invalid();
        return {season:season(d.season), source_row:count(d.source_row), reason:enumKey(d.reason, REASON_LABELS), side:d.side};
      }), details_truncated:item.details_truncated};
  });
  if (issues.length !== 3 || new Set(issues.map(item => item.kind)).size !== 3) return invalid();
  return {schema_version:'admin-validation-warnings-v1', dataset:'increment1-v1', snapshot:'football-data-20260914',
    report_state:enumKey(raw.report_state, RECORD_STATES), report_created_at_utc:timestamp as string | null,
    totals:counts(raw.totals, TOTAL_LABELS), seasons, issues, unmapped_rows:count(raw.unmapped_rows),
    raw_missing_count:null, post_imputation_missing_count:null};
}
export async function fetchValidationWarnings(signal:AbortSignal):Promise<ValidationWarnings> {
  const response = await fetch('/api/v1/admin/validation-warnings', {credentials:'same-origin', cache:'no-store', signal});
  if (!response.ok) throw new AuthError(response.status);
  try { return parseValidationWarnings(await response.json()); } catch { throw new AuthError(503); }
}
