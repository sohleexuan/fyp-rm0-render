export const PROVIDER_CHECK_LABELS = {
  binding: 'Content and target binding', coverage: 'Captured inventory closure',
  availability: 'Content observed by cutoff', history: 'Existing 5/3/1 history requirements',
  data_age: 'Server cache age limit', timing: 'Cutoff, build and kickoff order',
} as const;
export interface ProviderObservedChecks {
  policy_version: 'provider-observed-prior-date-v1'; status: 'passed' | 'blocked';
  checks: Record<keyof typeof PROVIDER_CHECK_LABELS, boolean>; reasons: string[];
  required_results: number; admitted_results: number; max_age_seconds: 300;
  strict_snapshot_passed: false; independent_coverage_verified: false; completed_at_known: false;
  publication_time_known: false; predictions_available: false;
}
export function parseProviderObserved(value: unknown): void {
  function ensure(v: unknown): asserts v { if (!v) throw new Error('The observed-input response could not be verified.'); }
  ensure(value && typeof value === 'object' && !Array.isArray(value));
  const data = value as Record<string, unknown>;
  ensure(data.policy_version === 'provider-observed-prior-date-v1' && data.max_age_seconds === 300
    && data.mapping_version === 'development-team-map-v2');
  for (const key of ['strict_snapshot_passed', 'independent_coverage_verified', 'completed_at_known', 'publication_time_known', 'predictions_available']) ensure(data[key] === false);
  ensure(data.checks && typeof data.checks === 'object' && !Array.isArray(data.checks));
  const checks = data.checks as Record<string, unknown>;
  ensure(Object.keys(checks).length === 6);
  const reasons: string[] = [];
  for (const key of Object.keys(PROVIDER_CHECK_LABELS)) {
    ensure(typeof checks[key] === 'boolean');
    if (!checks[key]) reasons.push(`${key.toUpperCase()}_NOT_SATISFIED`);
  }
  ensure(data.status === (reasons.length ? 'blocked' : 'passed') && JSON.stringify(data.reasons) === JSON.stringify(reasons));
  for (const key of ['required_results', 'admitted_results']) ensure(Number.isSafeInteger(data[key]) && (data[key] as number) >= 0 && (data[key] as number) <= 500);
  if (checks.coverage) ensure(data.required_results === data.admitted_results);
  for (const key of ['binding_sha256', 'response_sha256', 'projection_sha256', 'mapping_sha256', 'configuration_sha256', 'target_sha256', 'snapshot_sha256']) {
    ensure(data[key] === null || typeof data[key] === 'string' && /^[a-f0-9]{64}$/.test(data[key]));
    if (checks.binding) ensure(typeof data[key] === 'string');
  }
}
