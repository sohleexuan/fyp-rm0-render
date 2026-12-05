import { CURRENT_ISSUES } from './current-season';

export const UPCOMING_ISSUES = {
  ...CURRENT_ISSUES,
  SCHEDULE_SNAPSHOT_READ_FAILED: 'The latest fixture update is temporarily unavailable.',
};

export interface UpcomingTeam {
  provider_id: number; name: string; short_name: string | null; canonical_team_id: string | null;
  mapping_status: 'mapped' | 'unknown' | 'ambiguous'; provider_updated_at_utc: string | null;
}
const CONDITION_STATUS = {
  KICKOFF_CONFIRMED_FUTURE: 'passed', KICKOFF_NOT_FUTURE: 'blocked', KICKOFF_UNCONFIRMED: 'unknown',
  STATUS_PRE_MATCH_ALLOWED: 'passed', STATUS_NOT_PRE_MATCH_ALLOWED: 'blocked',
  TEAM_MAPPING_VALID_DISTINCT: 'passed', TEAM_MAPPING_MISSING: 'unknown',
  TEAM_MAPPING_AMBIGUOUS: 'blocked', TEAM_MAPPING_SAME_CANONICAL_ID: 'blocked',
} as const;
export type ConditionReason = keyof typeof CONDITION_STATUS;
export const CONDITION_REASONS: Record<ConditionReason, string> = {
  KICKOFF_CONFIRMED_FUTURE: 'Confirmed kickoff is strictly later than the server check time.',
  KICKOFF_NOT_FUTURE: 'Kickoff has been reached or has already passed.',
  KICKOFF_UNCONFIRMED: 'No confirmed kickoff time. A tentative or previous provider date cannot confirm kickoff.',
  STATUS_PRE_MATCH_ALLOWED: 'The provider status is SCHEDULED or TIMED, an allowed pre-match status.',
  STATUS_NOT_PRE_MATCH_ALLOWED: 'The provider status is postponed or cancelled; this match cannot pass the status check.',
  TEAM_MAPPING_VALID_DISTINCT: 'Both teams map to valid, different canonical team IDs.',
  TEAM_MAPPING_MISSING: 'At least one team has no verified canonical team mapping.',
  TEAM_MAPPING_AMBIGUOUS: 'At least one team name maps to conflicting canonical team IDs.',
  TEAM_MAPPING_SAME_CANONICAL_ID: 'Both teams map to the same canonical team ID; distinct teams could not be verified.',
};
export interface ConditionCheck { status: 'passed' | 'blocked' | 'unknown'; reason_code: ConditionReason; }
export interface MatchConditionChecks {
  checked_at_utc: string; kickoff: ConditionCheck; match_status: ConditionCheck; team_mapping: ConditionCheck; all_passed: boolean;
}
export interface UpcomingFixture {
  provider: 'football-data.org'; competition_id: 2021; competition_code: 'PL'; competition_name: string;
  provider_match_id: number; season_id: number; season_start_date: string; season_end_date: string; season_label: string;
  status: 'SCHEDULED' | 'TIMED' | 'POSTPONED' | 'CANCELLED'; provider_utc_date: string | null;
  kickoff_at_utc: string | null; provider_updated_at_utc: string | null; home_team: UpcomingTeam; away_team: UpcomingTeam;
  matchday: number | null; predictions_available: false; condition_checks: MatchConditionChecks;
}
export interface UpcomingResponse {
  schema_version: 'upcoming-fixtures-v1'; source: 'football-data.org'; state: 'available' | 'empty' | 'stale' | 'unavailable';
  schedule_mode?: 'provider' | 'archive';
  issue: string | null; retrieved_at_utc: string | null; checked_at_utc: string; next_refresh_at_utc: string | null;
  window_start_date: string; window_end_date_exclusive: string; cached: boolean; warnings: string[]; items: UpcomingFixture[];
}
function ensure(value: unknown): asserts value { if (!value) throw new Error('The fixtures response could not be verified.'); }
function object(value: unknown): Record<string, unknown> { ensure(value !== null && typeof value === 'object' && !Array.isArray(value)); return value as Record<string, unknown>; }
function id(value: unknown) { ensure(typeof value === 'number' && Number.isSafeInteger(value) && value > 0); }
function text(value: unknown) { ensure(typeof value === 'string' && value.trim().length > 0 && value.length <= 300); }
function timestamp(value: unknown, nullable = true) {
  if (value === null && nullable) return;
  ensure(typeof value === 'string' && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|\+00:00)$/.test(value) && Number.isFinite(Date.parse(value)));
  ensure(new Date(value).toISOString().slice(0, 19) === value.slice(0, 19));
}
function date(value: unknown): asserts value is string { ensure(typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value) && new Date(`${value}T00:00:00Z`).toISOString().slice(0, 10) === value); }
function team(value: unknown) {
  const t = object(value); id(t.provider_id); text(t.name); if (t.short_name !== null) text(t.short_name);
  ensure(['mapped', 'unknown', 'ambiguous'].includes(t.mapping_status as string));
  if (t.mapping_status === 'mapped') { text(t.canonical_team_id); ensure(/^[a-z0-9_]+$/.test(t.canonical_team_id as string)); }
  else ensure(t.canonical_team_id === null);
  timestamp(t.provider_updated_at_utc);
}
export function conditionChecks(value: unknown, checkedAt: unknown) {
  const checks = object(value);
  timestamp(checks.checked_at_utc, false);
  ensure(checks.checked_at_utc === checkedAt);
  const fields = {
    kickoff: ['KICKOFF_CONFIRMED_FUTURE', 'KICKOFF_NOT_FUTURE', 'KICKOFF_UNCONFIRMED'],
    match_status: ['STATUS_PRE_MATCH_ALLOWED', 'STATUS_NOT_PRE_MATCH_ALLOWED'],
    team_mapping: ['TEAM_MAPPING_VALID_DISTINCT', 'TEAM_MAPPING_MISSING', 'TEAM_MAPPING_AMBIGUOUS', 'TEAM_MAPPING_SAME_CANONICAL_ID'],
  };
  const statuses = Object.entries(fields).map(([field, reasons]) => {
    const result = object(checks[field]);
    ensure(reasons.includes(result.reason_code as string));
    ensure(result.status === CONDITION_STATUS[result.reason_code as ConditionReason]);
    return result.status;
  });
  ensure(typeof checks.all_passed === 'boolean' && checks.all_passed === statuses.every(status => status === 'passed'));
}
export function parseUpcoming(value: unknown): UpcomingResponse {
  const data = object(value);
  ensure(data.schema_version === 'upcoming-fixtures-v1' && data.source === 'football-data.org');
  ensure(['available', 'empty', 'stale', 'unavailable'].includes(data.state as string));
  ensure(data.issue === null || typeof data.issue === 'string' && Object.hasOwn(UPCOMING_ISSUES, data.issue));
  timestamp(data.retrieved_at_utc); timestamp(data.checked_at_utc, false);
  ensure(data.schedule_mode === undefined || data.schedule_mode === 'provider' || data.schedule_mode === 'archive');
  if (data.schedule_mode === 'archive') ensure(data.next_refresh_at_utc === null);
  else timestamp(data.next_refresh_at_utc, false);
  date(data.window_start_date); date(data.window_end_date_exclusive); ensure(data.window_start_date < data.window_end_date_exclusive);
  ensure(typeof data.cached === 'boolean' && Array.isArray(data.warnings) && data.warnings.every(w => ['INVALID_RECORDS_OMITTED', 'NON_EPL_RECORDS_OMITTED'].includes(w)));
  ensure(Array.isArray(data.items) && data.items.length <= 500);
  const ids = new Set();
  for (const value of data.items) {
    const f = parseUpcomingFixture(value, data.checked_at_utc);
    ensure(!ids.has(f.provider_match_id)); ids.add(f.provider_match_id);
  }
  if (data.state === 'unavailable' || data.state === 'empty') ensure(data.items.length === 0);
  if (data.state !== 'unavailable') ensure(data.retrieved_at_utc !== null);
  if (data.state === 'stale' || data.state === 'unavailable') ensure(data.issue !== null);
  else ensure(data.issue === null);
  return data as unknown as UpcomingResponse;
}
export function parseUpcomingFixture(value: unknown, checkedAt: unknown): UpcomingFixture {
  const f = object(value);
  ensure(f.provider === 'football-data.org' && f.competition_id === 2021 && f.competition_code === 'PL' && f.predictions_available === false);
  text(f.competition_name); id(f.provider_match_id);
  id(f.season_id); date(f.season_start_date); date(f.season_end_date); ensure(f.season_start_date <= f.season_end_date);
  ensure(f.season_label === `${(f.season_start_date as string).slice(0, 4)}/${(f.season_end_date as string).slice(2, 4)}`);
  ensure(['SCHEDULED', 'TIMED', 'POSTPONED', 'CANCELLED'].includes(f.status as string));
  timestamp(f.provider_utc_date); timestamp(f.kickoff_at_utc); timestamp(f.provider_updated_at_utc);
  ensure(f.kickoff_at_utc === (f.status === 'TIMED' ? f.provider_utc_date : null));
  team(f.home_team); team(f.away_team); ensure(object(f.home_team).provider_id !== object(f.away_team).provider_id);
  conditionChecks(f.condition_checks, checkedAt);
  if (f.matchday !== null) id(f.matchday);
  return f as unknown as UpcomingFixture;
}
export async function getUpcoming(signal: AbortSignal): Promise<UpcomingResponse> {
  const base = import.meta.env.VITE_API_BASE_URL ?? '';
  const response = await fetch(`${base}/api/v1/upcoming-fixtures`, {signal, cache: 'no-store', headers: {Accept: 'application/json'}});
  if (!response.ok) throw new Error('The fixtures service is unavailable. Try again later.');
  return parseUpcoming(await response.json());
}
export function searchTeams(fixtures: UpcomingFixture[], query: string) {
  const term = query.trim().toLocaleLowerCase('en-GB');
  return fixtures.filter(f => [f.home_team.name, f.home_team.short_name, f.away_team.name, f.away_team.short_name].some(name => name?.toLocaleLowerCase('en-GB').includes(term)));
}
const localFormat = new Intl.DateTimeFormat('en-GB', {timeZone: 'Asia/Kuala_Lumpur', day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23'});
export function localKickoff(value: string) { return `${localFormat.format(new Date(value))} · Asia/Kuala_Lumpur (UTC+08:00)`; }
export function utcLabel(value: string) { return `${new Date(value).toISOString().replace('T', ' ').replace('.000Z', '')} UTC`; }
