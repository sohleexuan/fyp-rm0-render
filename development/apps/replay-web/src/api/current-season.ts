import type { UpcomingFixture } from './upcoming';

export const CURRENT_ISSUES: Record<string, string> = {
  MISSING_CREDENTIALS: 'The server provider credentials are not configured.',
  AUTHENTICATION_FAILED: 'The provider rejected the server credentials. Further requests were stopped.',
  RATE_LIMITED: 'The provider rate limit was reached. Further requests were stopped.',
  PROVIDER_TIMEOUT: 'The season request timed out.', PROVIDER_UNAVAILABLE: 'The season provider is unavailable.',
  INVALID_RESPONSE: 'The season response could not be verified.', INVALID_SEASON: 'The requested season is invalid.',
  CACHE_EMPTY: 'No season results have been acquired yet.', CACHE_EXPIRED: 'The cached results are due for refresh.',
  CACHE_INVALID: 'The season cache could not be verified.', CACHE_OBSERVATION_INVALID: 'The recorded observation timeline is invalid.',
  CACHE_WRITE_FAILED: 'The updated results could not be cached; the previous valid content was retained.',
  ACQUISITION_LOG_WRITE_FAILED: 'The results were cached, but the separate acquisition log could not be updated.',
  COMPETITION_MISMATCH: 'The response does not consistently identify EPL matches.',
  SEASON_IDENTITY_INVALID: 'The provider season identity is invalid.', SEASON_MISMATCH: 'The returned season differs from the selected match.',
  RESPONSE_COUNT_INVALID: 'The response count does not match the returned match list.',
  DUPLICATE_MATCH_ID: 'The season response contains duplicate match IDs.',
  MATCH_IDENTITY_CONFLICT: 'The season response contains conflicting match identities.',
  SOURCE_CONFLICT: 'Updated results conflict with retained source records. They were not substituted.',
  INVENTORY_REGRESSION: 'The new response omits previously recorded matches. The previous inventory was retained.',
  INVALID_ACQUISITION_TIME: 'The server acquisition timeline could not be established.',
};
export const EXCLUSION_LABELS: Record<string, string> = {
  STATUS_SCHEDULED: 'Scheduled', STATUS_TIMED: 'Timed', STATUS_IN_PLAY: 'In play', STATUS_PAUSED: 'Paused',
  STATUS_POSTPONED: 'Postponed', STATUS_CANCELLED: 'Cancelled', STATUS_SUSPENDED: 'Suspended', STATUS_AWARDED: 'Awarded', STATUS_UNKNOWN: 'Unknown status',
  INVALID_FULL_TIME_SCORE: 'Missing or invalid full-time score', UNSUPPORTED_SCORE_DURATION: 'Unsupported score duration',
  INVALID_RESULT_KICKOFF: 'Missing, future or invalid result kickoff', TEAM_MAPPING_UNVERIFIED: 'Team mapping unverified', TEAM_MAPPING_CONFLICT: 'Conflicting team mappings',
};
export interface CurrentSeasonSummary {
  source: 'football-data.org'; endpoint: 'https://api.football-data.org/v4/competitions/PL/matches';
  state: 'available' | 'stale' | 'unavailable'; issue: string | null; season_id: number | null; season_label: string | null;
  season_start_date: string | null; season_end_date: string | null; requested_season_year: number | null;
  fetched_started_at_utc: string | null; fetched_at_utc: string | null; response_sha256: string | null;
  response_count: number; accepted_results: number; excluded_counts: Record<string, number>;
  provider_updated_at_utc: string | null; first_finished_observed_at_utc: string | null; latest_finished_observed_at_utc: string | null;
  eligible_results: number; excluded_by_availability: number; missing_shot_statistics: number;
  shot_statistics_fields: {valid: number; absent: number; invalid: number};
  completed_at_known: false; publication_time_known: false; independent_coverage_verified: false;
}
function ensure(value: unknown): asserts value { if (!value) throw new Error('The current-season response could not be verified.'); }
export function parseCurrentSeason(value: unknown, selected: UpcomingFixture, checkedAt: string): void {
  ensure(value !== null && typeof value === 'object' && !Array.isArray(value));
  const c = value as Record<string, unknown>;
  ensure(c.source === 'football-data.org' && c.endpoint === 'https://api.football-data.org/v4/competitions/PL/matches');
  ensure(['available', 'stale', 'unavailable'].includes(c.state as string));
  ensure(c.issue === null || typeof c.issue === 'string' && Object.hasOwn(CURRENT_ISSUES, c.issue));
  ensure((c.state === 'available') === (c.issue === null));
  ensure(c.season_id === selected.season_id && c.season_label === selected.season_label);
  ensure(c.requested_season_year === null || c.requested_season_year === Number(selected.season_start_date.slice(0, 4)));
  ensure(c.completed_at_known === false && c.publication_time_known === false && c.independent_coverage_verified === false);
  for (const key of ['response_count', 'accepted_results', 'eligible_results', 'excluded_by_availability', 'missing_shot_statistics']) {
    ensure(typeof c[key] === 'number' && Number.isSafeInteger(c[key]) && (c[key] as number) >= 0 && (c[key] as number) <= 500);
  }
  ensure(c.excluded_counts !== null && typeof c.excluded_counts === 'object' && !Array.isArray(c.excluded_counts));
  let excluded = 0;
  for (const [key, n] of Object.entries(c.excluded_counts as Record<string, unknown>)) {
    ensure(Object.hasOwn(EXCLUSION_LABELS, key) && typeof n === 'number' && Number.isSafeInteger(n) && n >= 0);
    excluded += n;
  }
  ensure((c.accepted_results as number) + excluded === c.response_count && (c.eligible_results as number) <= (c.accepted_results as number));
  ensure((c.missing_shot_statistics as number) <= (c.accepted_results as number));
  const shots = c.shot_statistics_fields as Record<string, unknown>;
  ensure(shots !== null && typeof shots === 'object' && !Array.isArray(shots)
    && Object.keys(shots).length === 3);
  for (const key of ['valid', 'absent', 'invalid']) {
    ensure(typeof shots[key] === 'number' && Number.isSafeInteger(shots[key]) && (shots[key] as number) >= 0);
  }
  const missingFields = (shots.absent as number) + (shots.invalid as number);
  ensure((shots.valid as number) + missingFields === 4 * (c.accepted_results as number)
    && missingFields >= (c.missing_shot_statistics as number) && missingFields <= 4 * (c.missing_shot_statistics as number));
  for (const key of ['fetched_started_at_utc', 'fetched_at_utc', 'provider_updated_at_utc', 'first_finished_observed_at_utc', 'latest_finished_observed_at_utc']) {
    const t = c[key];
    if (t !== null) ensure(typeof t === 'string' && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|\+00:00)$/.test(t)
      && Number.isFinite(Date.parse(t)) && new Date(t).toISOString().slice(0, 19) === t.slice(0, 19));
  }
  if (c.state !== 'unavailable') {
    ensure(c.season_start_date === selected.season_start_date && c.season_end_date === selected.season_end_date);
    ensure(typeof c.response_sha256 === 'string' && /^[a-f0-9]{64}$/.test(c.response_sha256));
    ensure(typeof c.fetched_started_at_utc === 'string' && typeof c.fetched_at_utc === 'string'
      && Date.parse(c.fetched_started_at_utc) <= Date.parse(c.fetched_at_utc) && Date.parse(c.fetched_at_utc) <= Date.parse(checkedAt));
    if (c.first_finished_observed_at_utc !== null || c.latest_finished_observed_at_utc !== null) {
      ensure(typeof c.first_finished_observed_at_utc === 'string' && typeof c.latest_finished_observed_at_utc === 'string'
        && Date.parse(c.first_finished_observed_at_utc) <= Date.parse(c.latest_finished_observed_at_utc)
        && Date.parse(c.latest_finished_observed_at_utc) <= Date.parse(c.fetched_at_utc));
    }
  }
}
