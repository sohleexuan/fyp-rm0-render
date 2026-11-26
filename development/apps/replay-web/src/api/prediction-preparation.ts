import { conditionChecks, parseUpcomingFixture } from './upcoming';
import type { MatchConditionChecks, UpcomingFixture } from './upcoming';
import { parseCurrentSeason } from './current-season';
import type { CurrentSeasonSummary } from './current-season';
import { parseProviderObserved } from './provider-observed';
import type { ProviderObservedChecks } from './provider-observed';
import {FEATURE_NAMES} from './contracts';
import {notifySessionCleared} from './admin';

// Status/reason pairs are a transport contract, not browser-side readiness rules.
export const PREPARATION_REASONS = {
  SCHEDULE_CURRENT: ['passed', 'The server has a current schedule listing.'],
  SCHEDULE_ACCEPTED_FIXTURE: ['passed', 'The fixture comes from the last accepted schedule. The strict snapshot has a separate freshness check.'],
  SCHEDULE_STALE: ['unknown', 'The schedule update failed. Refresh fixtures before relying on preparation checks.'],
  SCHEDULE_UNAVAILABLE: ['unknown', 'The server could not obtain a usable schedule.'],
  FIXTURE_NOT_IN_UPCOMING_WINDOW: ['blocked', 'This match is no longer in the server upcoming window. Refresh fixtures.'],
  FIXTURE_LINK_MISSING: ['unknown', 'No server mapping to a domain fixture revision has been supplied.'],
  FIXTURE_LINK_MATCHED: ['passed', 'The server fixture revision matches this provider match, season, teams and kickoff.'],
  FIXTURE_LINK_MISMATCH: ['blocked', 'The server fixture revision does not match this provider match, season, teams or kickoff.'],
  SNAPSHOT_MISSING: ['missing', 'No feature snapshot has been supplied by the server.'],
  SNAPSHOT_PRESENT: ['passed', 'A server feature snapshot is present; its checks are listed separately.'],
  STRICT_HISTORY_EVIDENCE_MISSING: ['blocked', 'The server has no strict history evidence for this match.'],
  STRICT_HISTORY_EVIDENCE_INVALID: ['blocked', 'The supplied fixture, history or capture evidence is invalid.'],
  STRICT_SCORE_ARCHIVE_INVALID: ['blocked', 'The archived score versions or capture receipts could not be verified.'],
  STRICT_FIXTURE_REVISION_MISMATCH: ['blocked', 'The accepted fixture no longer matches the teams, kickoff or status in this strict snapshot.'],
  STRICT_ARCHIVE_FACTS_MISSING: ['blocked', 'Archived scores were verified. Actual full-time timestamps and independent league coverage are required for a strict snapshot.'],
  CORE_HISTORY_INCOMPLETE: ['blocked', 'A complete league inventory and all of its prior results must be available by the input cutoff.'],
  EVIDENCE_MODE_MISMATCH: ['blocked', 'The supplied source identifiers and declared evidence mode do not agree.'],
  EVIDENCE_READ_FAILED: ['unknown', 'The server could not read preparation evidence. Try checking again.'],
  SNAPSHOT_CHECK_UNAVAILABLE: ['unknown', 'A snapshot and trusted target configuration are required for this check.'],
  SNAPSHOT_VALIDATOR_UNAVAILABLE: ['unknown', 'The server snapshot validator is unavailable.'],
  INVALID_SERVER_EVIDENCE: ['blocked', 'The supplied server evidence could not be validated.'],
  INPUT_EXPECTATION_MISSING: ['unknown', 'No trusted target and dataset/feature configuration have been supplied.'],
  SNAPSHOT_CONTRACT_VALID: ['passed', 'The existing snapshot schema, columns, values and receipt contract passed.'],
  INVALID_SNAPSHOT: ['blocked', 'The snapshot schema, columns, values or receipt contract is invalid.'],
  SNAPSHOT_BINDING_MISMATCH: ['blocked', 'The snapshot content does not match its declared digest.'],
  TARGET_FIXTURE_MATCHED: ['passed', 'Snapshot identity, revision, match date and kickoff match the trusted target.'],
  TARGET_FIXTURE_MISMATCH: ['blocked', 'Snapshot identity, revision, match date or kickoff differs from the trusted target.'],
  INPUT_CONFIGURATION_MATCHED: ['passed', 'Dataset and feature configuration match the server expectation.'],
  INPUT_CONFIGURATION_UNVERIFIED: ['unknown', 'Snapshot dataset or feature configuration is missing.'],
  INPUT_CONFIGURATION_MISMATCH: ['blocked', 'Snapshot dataset or feature configuration differs from the server expectation.'],
  INPUT_AVAILABLE_BY_CUTOFF: ['passed', 'Selected receipt availability is consistent with the input cutoff.'],
  INPUT_AVAILABILITY_UNVERIFIED: ['unknown', 'Receipt availability cannot be established.'],
  INPUT_AVAILABLE_AFTER_CUTOFF: ['blocked', 'A selected input became available after the cutoff.'],
  INPUT_RECEIPT_CONFLICT: ['blocked', 'Selected input receipts conflict.'],
  INPUT_TIME_ORDER_VALID: ['passed', 'Input cutoff and build time are no later than the server check and precede confirmed kickoff.'],
  INPUT_TIME_UNVERIFIED: ['unknown', 'The snapshot input cutoff cannot be established.'],
  INPUT_CUTOFF_AFTER_CHECK: ['blocked', 'The input cutoff is later than the server check.'],
  SNAPSHOT_BUILD_TIME_UNVERIFIED: ['unknown', 'The snapshot build time is missing.'],
  SNAPSHOT_BUILT_BEFORE_CUTOFF: ['blocked', 'The snapshot was built before its input cutoff.'],
  SNAPSHOT_BUILT_AFTER_CHECK: ['blocked', 'The snapshot build time is later than the server check.'],
  RETRIEVED_AFTER_BUILD: ['blocked', 'Declared input retrieval occurred after the snapshot build.'],
  RETRIEVAL_TIME_RECORDED: ['passed', 'Input retrieval time is recorded; this does not prove input freshness.'],
  RETRIEVAL_TIME_UNVERIFIED: ['unknown', 'Input retrieval time is missing.'],
  RETRIEVAL_AFTER_CHECK: ['blocked', 'Input retrieval time is later than the server check.'],
  KICKOFF_UNCONFIRMED: ['unknown', 'The target has no confirmed kickoff and timezone evidence.'],
  KICKOFF_NOT_FUTURE: ['blocked', 'The target kickoff has been reached or has passed.'],
  FIXTURE_NOT_PREDICTABLE: ['blocked', 'The target is not scheduled for prediction preparation.'],
  INVALID_CLOCK: ['blocked', 'The server check clock is invalid.'],
  SERVER_CLOCK_UNAVAILABLE: ['unknown', 'The server check clock is unavailable.'],
  INVALID_CHECK_TIME: ['blocked', 'The server check time is invalid.'],
  CORE_FEATURES_UNVERIFIED: ['unknown', 'Core feature completeness has not been verified.'],
  CORE_FEATURES_MISSING: ['missing', 'The snapshot has insufficient core history or missing core features. Values were not filled.'],
  CORE_FEATURES_READY: ['passed', 'The snapshot reports sufficient core history and core feature completeness.'],
  FEATURE_FRESHNESS_UNVERIFIED: ['unknown', 'No feature freshness evidence or policy has been verified.'],
  FEATURE_FRESHNESS_PASSED: ['passed', 'All five input groups meet their freshness rules at the snapshot cutoff.'],
  FRESHNESS_ACCEPTED_REVISION_OUTDATED: ['blocked', 'A correction accepted by the cutoff replaced a value used by this snapshot.'],
  FRESHNESS_ACCEPTED_REVISION_WITHDRAWN: ['blocked', 'A withdrawal accepted by the cutoff removed the full-time value used by this snapshot.'],
  FRESHNESS_COMPLETION_BATCH_MISSING: ['unknown', 'The system has no accepted full-time revision batch for this roster at the cutoff.'],
  FRESHNESS_COMPLETION_ROSTER_INCOMPLETE: ['unknown', 'The accepted full-time batch could not establish the current value for every bound match.'],
  FRESHNESS_COMPLETION_LEDGER_INVALID: ['unknown', 'The archived full-time versions or their collection and acceptance receipts could not be verified.'],
  FRESHNESS_SCHEDULE_EXPORT_INCOMPLETE: ['unknown', 'A verified export of all schedule acceptances through this cutoff is missing.'],
  FRESHNESS_SCHEDULE_VALUES_INCOMPLETE: ['unknown', 'The accepted schedule and result captures do not establish every selected value for this input.'],
  FRESHNESS_SCORE_VALUES_INCOMPLETE: ['unknown', 'The accepted score receipts do not establish matching final scores for every selected match.'],
  FRESHNESS_SHOT_VALUES_INCOMPLETE: ['unknown', 'A valid shot and shots-on-target record is missing for at least one selected match.'],
  FRESHNESS_INPUT_UNAVAILABLE: ['unknown', 'A validated pre-match snapshot is required to check freshness.'],
  FRESHNESS_INPUT_INVALID: ['unknown', 'The snapshot could not be validated for the freshness check.'],
  FRESHNESS_EVIDENCE_INVALID: ['unknown', 'The server could not verify the revision evidence.'],
  FRESHNESS_EVIDENCE_BINDING_MISMATCH: ['unknown', 'The supplied revision evidence belongs to a different snapshot.'],
  FRESHNESS_ACCEPTED_REVISIONS_UNVERIFIED: ['unknown', 'The accepted revision history does not establish which values were current at the cutoff.'],
  FRESHNESS_SELECTED_REVISION_UNACCEPTED: ['unknown', 'The accepted history does not confirm the selected revision.'],
  FRESHNESS_REVISION_CONFLICT: ['unknown', 'The accepted records disagree about the selected revision.'],
  FRESHNESS_RULE_UNVERIFIED: ['unknown', 'No applicable freshness rule is documented for this input.'],
  FRESHNESS_RULE_EXPIRED: ['unknown', 'The local freshness rule expired before or at this cutoff.'],
  FRESHNESS_RULE_SCOPE_MISMATCH: ['unknown', 'The target fixture or historical roster falls outside the local freshness rule.'],
  FRESHNESS_RULE_RECEIPT_INVALID: ['unknown', 'The local freshness rule and its activation receipt could not be verified.'],
  FRESHNESS_REVISIONS_CURRENT: ['passed', 'The selected values match the accepted revisions at the cutoff.'],
  FRESHNESS_RULE_APPLICABLE: ['passed', 'The latest accepted revision rule applies at this cutoff.'],
  FRESHNESS_ITEM_PASSED: ['passed', 'The selected input meets its freshness rule.'],
  SOURCE_AUTHENTICATION_UNVERIFIED: ['unknown', 'Source authenticity has not been verified. Receipt consistency alone is insufficient.'],
  SOURCE_AUTHENTICATION_PASSED: ['passed', 'The required captures have trusted HTTPS receipts bound to this snapshot.'],
  SOURCE_AUTHENTICATION_BLOCKED: ['blocked', 'A source or capture binding conflicts with this snapshot.'],
  SOURCE_CAPTURE_AUTHENTICATED: ['passed', 'The trusted receipt verifies the expected HTTPS host, capture and response.'],
  SOURCE_CAPTURE_PROOF_MISSING: ['unknown', 'The trusted HTTPS receipt for this capture is missing.'],
  SOURCE_CAPTURE_PROOF_LATE: ['unknown', 'The trusted HTTPS receipt was accepted after the snapshot cutoff.'],
  SOURCE_CAPTURE_BINDING_MISMATCH: ['blocked', 'The receipt belongs to a different capture or its response details disagree.'],
  SOURCE_CAPTURE_HOST_MISMATCH: ['blocked', 'The response came from a different HTTPS host.'],
  SOURCE_CAPTURE_PROOF_UNTRUSTED: ['unknown', 'The collector or signature on this receipt could not be verified.'],
  MODEL_EVIDENCE_UNVERIFIED: ['unknown', 'No model artifacts or execution readiness evidence have been verified for this check.'],
  MODEL_COMPATIBLE: ['passed', 'The selected model versions, input configuration and artifact digests passed compatibility checks.'],
  MODEL_VERSION_MISSING: ['blocked', 'An active model version is missing.'],
  MODEL_VERSION_NOT_QUALIFIED: ['blocked', 'The active model version did not pass its qualification checks.'],
  MODEL_INPUT_UNAVAILABLE: ['unknown', 'A verified input snapshot is required to check model compatibility.'],
  MODEL_INPUT_CONFIGURATION_MISMATCH: ['blocked', 'The model requires a different input configuration.'],
  MODEL_FEATURE_ORDER_MISMATCH: ['blocked', 'The model feature order does not match the prepared inputs.'],
  MODEL_ARTIFACT_UNAVAILABLE: ['blocked', 'The model artifact could not be read.'],
  MODEL_ARTIFACT_DIGEST_MISMATCH: ['blocked', 'The model artifact content does not match its recorded digest.'],
  MODEL_VERSION_UNVERIFIED: ['unknown', 'The model version or its registry evidence could not be verified.'],
  LOCAL_SNAPSHOT_CANDIDATE: ['unknown', 'A feature snapshot candidate was computed from local data. It has not passed the receipt and coverage contract.'],
  HISTORICAL_PUBLICATION_UNVERIFIED: ['unknown', 'Original result completion and publication times are not retained. This read time is not a historical publication time.'],
  LOCAL_HISTORY_COVERAGE_UNVERIFIED: ['unknown', 'File contents do not establish a complete inventory of league results.'],
  LOCAL_HISTORY_EMPTY: ['missing', 'The local history file contains no matches.'],
  LOCAL_SEASON_MISSING: ['missing', 'The local dataset does not cover this match season. History from another season is not reused.'],
  LOCAL_TEAM_MISSING: ['missing', 'At least one selected team is absent from the local dataset.'],
  LOCAL_TEAM_HISTORY_MISSING: ['missing', 'At least one team has no eligible prior-date history in this season.'],
  LOCAL_HISTORY_TOO_OLD: ['missing', 'The recorded history exceeds the server data-age limit. Source freshness remains unverified.'],
  LOCAL_HISTORY_INSUFFICIENT: ['missing', 'Eligible history does not meet the existing core feature requirements.'],
  LOCAL_HISTORY_RECEIPTS_INCOMPLETE: ['missing', 'The CSV has no original completion receipts or attested prior-date league inventory. A legal prospective snapshot cannot be established.'],
  LOCAL_HISTORY_FILE_MISSING: ['missing', 'A configured local data file is missing.'],
  LOCAL_HISTORY_READ_FAILED: ['missing', 'The server could not read a configured local data file.'],
  LOCAL_HISTORY_FILE_TOO_LARGE: ['missing', 'A configured local data file exceeds the supported size.'],
  LOCAL_HISTORY_FILE_INVALID: ['missing', 'The local matches file is malformed or inconsistent. No inputs were accepted.'],
  LOCAL_FEATURE_CONFIGURATION_INVALID: ['missing', 'The local feature configuration is invalid or differs from the existing feature semantics.'],
  LOCAL_HISTORY_SETTINGS_INVALID: ['missing', 'The server local data configuration is unavailable or invalid.'],
  LOCAL_FEATURE_BUILDER_UNAVAILABLE: ['missing', 'The server feature calculation dependency is unavailable.'],
  LOCAL_SNAPSHOT_BUILD_FAILED: ['missing', 'The server could not construct a snapshot candidate from the local data.'],
  LOCAL_HISTORY_CLOCK_INVALID: ['missing', 'The server could not establish a valid local read and build timeline.'],
  LOCAL_FIXTURE_MAPPING_UNAVAILABLE: ['missing', 'Valid distinct team mappings are required to calculate local inputs.'],
  LOCAL_FIXTURE_LINK_UNVERIFIED: ['unknown', 'The candidate uses this schedule view. An authoritative provider-to-domain revision link is not retained.'],
  LOCAL_PRIOR_HISTORY_MISSING: ['missing', 'The local file has no recorded match before the target date and input cutoff date.'],
  LOCAL_CURRENT_RESULTS_STALE: ['missing', 'The current-season source is stale. The previous valid results were retained.'],
  LOCAL_CURRENT_RESULTS_UNAVAILABLE: ['missing', 'Verified current-season results could not be acquired or loaded.'],
  LOCAL_CURRENT_SOURCE_CONFLICT: ['missing', 'Current-season results conflict with retained historical data. No conflicting source values were substituted.'],
  LOCAL_KICKOFF_UNCONFIRMED: ['missing', 'A confirmed kickoff is required to calculate local inputs.'],
  LOCAL_KICKOFF_NOT_FUTURE: ['missing', 'Kickoff was reached before local inputs could be prepared.'],
} as const;
export type PreparationReason = keyof typeof PREPARATION_REASONS;
export type PreparationCheck = { status: 'passed' | 'blocked' | 'missing' | 'unknown'; reason_code: PreparationReason };
export const CHECK_LABELS = {
  schedule: 'Schedule source', fixture_link: 'Provider and domain fixture link', snapshot: 'Feature snapshot',
  contract: 'Snapshot contract', fixture_association: 'Snapshot match identity', configuration_association: 'Dataset and feature configuration',
  input_availability: 'Input receipt availability', time_order: 'Snapshot time order', retrieval_time: 'Input retrieval time',
  core_features: 'Core feature completeness', freshness: 'Feature freshness', source_authentication: 'Source authenticity', model: 'Model compatibility',
} as const;
export const MODEL_TASK_LABELS = {
  wdl: 'Win / draw / loss', ou: 'Under / over 2.5 goals', goals: 'Poisson (home and away goals)',
} as const;
export const FRESHNESS_LABELS = {
  target_fixture: 'Target fixture', history_inventory: 'Historical match list',
  scores: 'Final scores', shots: 'Shots and shots on target', completion_times: 'Actual full-time UTC',
} as const;
export const SOURCE_LABELS = {
  'football-data.org': 'Football-Data.org',
  'football-data.co.uk': 'Football-Data.co.uk',
  oddspapi: 'OddsPapi',
} as const;
export const CAPTURE_LABELS = {
  season_fixtures: 'Full-season fixtures and scores',
  season_results_csv: 'Season results and shots CSV',
  historical_completions: 'Historical full-time batch',
  coverage_gap: 'League coverage interval query',
} as const;
const CAPTURE_REASONS = ['SOURCE_CAPTURE_AUTHENTICATED', 'SOURCE_CAPTURE_PROOF_MISSING',
  'SOURCE_CAPTURE_PROOF_LATE', 'SOURCE_CAPTURE_BINDING_MISMATCH', 'SOURCE_CAPTURE_HOST_MISMATCH',
  'SOURCE_CAPTURE_PROOF_UNTRUSTED'];
type CaptureEvidence = PreparationCheck & {role: keyof typeof CAPTURE_LABELS; capture_id: string};
type SourceAuthenticationItem = PreparationCheck & {evidence: CaptureEvidence[]};
const REVISION_REASONS = ['FRESHNESS_REVISIONS_CURRENT', 'FRESHNESS_ACCEPTED_REVISION_OUTDATED',
  'FRESHNESS_ACCEPTED_REVISION_WITHDRAWN', 'FRESHNESS_COMPLETION_BATCH_MISSING', 'FRESHNESS_COMPLETION_ROSTER_INCOMPLETE',
  'FRESHNESS_COMPLETION_LEDGER_INVALID', 'FRESHNESS_SCHEDULE_EXPORT_INCOMPLETE', 'FRESHNESS_SCHEDULE_VALUES_INCOMPLETE',
  'FRESHNESS_SCORE_VALUES_INCOMPLETE', 'FRESHNESS_SHOT_VALUES_INCOMPLETE',
  'FRESHNESS_ACCEPTED_REVISIONS_UNVERIFIED', 'FRESHNESS_SELECTED_REVISION_UNACCEPTED', 'FRESHNESS_REVISION_CONFLICT',
  'FRESHNESS_INPUT_UNAVAILABLE', 'FRESHNESS_INPUT_INVALID', 'FRESHNESS_EVIDENCE_INVALID', 'FRESHNESS_EVIDENCE_BINDING_MISMATCH'];
const UNKNOWN_POLICY_REASONS = ['FRESHNESS_RULE_UNVERIFIED', 'FRESHNESS_RULE_EXPIRED',
  'FRESHNESS_RULE_SCOPE_MISMATCH', 'FRESHNESS_RULE_RECEIPT_INVALID'];
type FreshnessItem = PreparationCheck & {
  revision_status: PreparationCheck['status']; revision_reason_code: PreparationReason;
  policy_status: 'passed' | 'unknown'; policy_reason_code: PreparationReason;
};
export const LOCAL_CHECK_LABELS = {local_history: 'Local history', historical_publication: 'Historical publication evidence'} as const;
const CLOCK_REASONS = ['INVALID_CLOCK', 'SERVER_CLOCK_UNAVAILABLE', 'INVALID_CHECK_TIME'];
const FIELD_REASONS: Record<keyof typeof CHECK_LABELS, readonly string[]> = {
  schedule: ['SCHEDULE_CURRENT', 'SCHEDULE_ACCEPTED_FIXTURE', 'SCHEDULE_STALE', 'SCHEDULE_UNAVAILABLE'],
  fixture_link: ['FIXTURE_LINK_MISSING', 'FIXTURE_LINK_MATCHED', 'FIXTURE_LINK_MISMATCH', 'FIXTURE_NOT_IN_UPCOMING_WINDOW', 'LOCAL_FIXTURE_LINK_UNVERIFIED'],
  snapshot: ['SNAPSHOT_MISSING', 'SNAPSHOT_PRESENT', 'EVIDENCE_READ_FAILED', 'SNAPSHOT_CHECK_UNAVAILABLE', 'LOCAL_SNAPSHOT_CANDIDATE',
    'STRICT_HISTORY_EVIDENCE_MISSING', 'STRICT_HISTORY_EVIDENCE_INVALID', 'STRICT_SCORE_ARCHIVE_INVALID', 'STRICT_FIXTURE_REVISION_MISMATCH',
    'STRICT_ARCHIVE_FACTS_MISSING', 'CORE_HISTORY_INCOMPLETE', 'EVIDENCE_MODE_MISMATCH', 'FIXTURE_NOT_PREDICTABLE',
    'INPUT_CUTOFF_AFTER_CHECK'],
  contract: ['SNAPSHOT_CHECK_UNAVAILABLE', 'SNAPSHOT_CONTRACT_VALID', 'INVALID_SNAPSHOT', 'SNAPSHOT_BINDING_MISMATCH',
    'SNAPSHOT_VALIDATOR_UNAVAILABLE', 'INVALID_SERVER_EVIDENCE'],
  fixture_association: ['SNAPSHOT_CHECK_UNAVAILABLE', 'TARGET_FIXTURE_MATCHED', 'TARGET_FIXTURE_MISMATCH'],
  configuration_association: ['SNAPSHOT_CHECK_UNAVAILABLE', 'INPUT_EXPECTATION_MISSING', 'INPUT_CONFIGURATION_MATCHED',
    'INPUT_CONFIGURATION_UNVERIFIED', 'INPUT_CONFIGURATION_MISMATCH'],
  input_availability: ['SNAPSHOT_CHECK_UNAVAILABLE', 'INPUT_AVAILABLE_BY_CUTOFF', 'INPUT_AVAILABILITY_UNVERIFIED',
    'INPUT_AVAILABLE_AFTER_CUTOFF', 'INPUT_RECEIPT_CONFLICT'],
  time_order: ['SNAPSHOT_CHECK_UNAVAILABLE', 'INPUT_TIME_ORDER_VALID', 'INPUT_TIME_UNVERIFIED', 'INPUT_CUTOFF_AFTER_CHECK',
    'SNAPSHOT_BUILD_TIME_UNVERIFIED', 'SNAPSHOT_BUILT_BEFORE_CUTOFF', 'SNAPSHOT_BUILT_AFTER_CHECK', 'RETRIEVED_AFTER_BUILD',
    'KICKOFF_UNCONFIRMED', 'KICKOFF_NOT_FUTURE', 'FIXTURE_NOT_PREDICTABLE', ...CLOCK_REASONS],
  retrieval_time: ['SNAPSHOT_CHECK_UNAVAILABLE', 'RETRIEVAL_TIME_RECORDED', 'RETRIEVAL_TIME_UNVERIFIED', 'RETRIEVAL_AFTER_CHECK', ...CLOCK_REASONS],
  core_features: ['CORE_FEATURES_UNVERIFIED', 'CORE_FEATURES_MISSING', 'CORE_FEATURES_READY'],
  freshness: ['FEATURE_FRESHNESS_UNVERIFIED', 'FEATURE_FRESHNESS_PASSED', ...UNKNOWN_POLICY_REASONS,
    ...REVISION_REASONS.filter(reason => reason !== 'FRESHNESS_REVISIONS_CURRENT')],
  source_authentication: ['SOURCE_AUTHENTICATION_PASSED', 'SOURCE_AUTHENTICATION_UNVERIFIED', 'SOURCE_AUTHENTICATION_BLOCKED'],
  model: ['MODEL_EVIDENCE_UNVERIFIED', 'MODEL_COMPATIBLE', 'MODEL_VERSION_MISSING',
    'MODEL_VERSION_NOT_QUALIFIED', 'MODEL_INPUT_UNAVAILABLE',
    'MODEL_INPUT_CONFIGURATION_MISMATCH', 'MODEL_FEATURE_ORDER_MISMATCH', 'MODEL_ARTIFACT_UNAVAILABLE',
    'MODEL_ARTIFACT_DIGEST_MISMATCH', 'MODEL_VERSION_UNVERIFIED'],
};
export interface PreparationResponse {
  can_prepare_strict_inputs?: boolean;
  schema_version: 'prediction-preparation-v1'; provider_match_id: number; checked_at_utc: string;
  status: 'passed' | 'blocked' | 'incomplete'; fixture: UpcomingFixture | null; match_conditions: MatchConditionChecks | null;
  evidence_mode: 'synthetic_test' | 'prospective_unverified' | null; snapshot_checks_passed: boolean;
  strict_snapshot?: {information_cutoff_utc: string; feature_snapshot_sha256: string;
    history_match_count?: number; home_form_ppg_5?: number | null; away_form_ppg_5?: number | null} | null;
  checks: Record<keyof typeof CHECK_LABELS, PreparationCheck> & Partial<Record<keyof typeof LOCAL_CHECK_LABELS, PreparationCheck>>; predictions_available: false;
  model_tasks?: Partial<Record<keyof typeof MODEL_TASK_LABELS, PreparationCheck>>;
  freshness_items?: Partial<Record<keyof typeof FRESHNESS_LABELS, FreshnessItem>>;
  source_authentication_items?: Partial<Record<keyof typeof SOURCE_LABELS, SourceAuthenticationItem>>;
  prediction_reason: 'PREDICTION_DISPATCH_DISABLED';
  inference_boundary?: 'disabled';
  local_data: LocalDataSummary | null;
  score_archive?: {
    cutoff_utc: string;
    matches_verified: number;
    capture_count: number;
    missing_actual_full_time_utc: number;
    independent_coverage_verified: false;
  } | null;
  prepared_input?: PreparedInput | null;
}
export interface PreparedInput {
  schema_version:'prepared-comparison-input-v1';selection:UpcomingFixture;
  feature_snapshot_id:string;feature_snapshot_sha256:string;fixture_id:string;fixture_revision:number;match_date:string;
  dataset_version:string;configuration_version:string;information_cutoff_utc:string;built_at_utc:string|null;retrieved_at_utc:string|null;
  feature_names:string[];feature_values:(number|null)[];missing_features:string[];
  evidence_mode:'synthetic_test'|'prospective_unverified';strict_snapshot_passed:false;predictions_available:false;publishable:false;
}
export interface LocalDataSummary {
  target_season: string; issues: PreparationReason[]; matches_read_at_utc: string | null; configuration_read_at_utc: string | null;
  matches_sha256: string | null; configuration_sha256: string | null; row_count: number | null; seasons: string[];
  first_match_date: string | null; latest_match_date: string | null; eligible_match_count: number | null;
  excluded_target_count: number | null; excluded_date_count: number | null; home_history_count: number | null; away_history_count: number | null;
  home_latest_match_date: string | null; away_latest_match_date: string | null; latest_eligible_match_date: string | null;
  history_gap_days: number | null; max_history_gap_days: number | null; dataset_version: string | null; configuration_version: string | null;
  input_cutoff_utc: string | null; built_at_utc: string | null; feature_count: number | null; core_missing_count: number | null;
  experimental_missing_count: number | null; core_ready: boolean | null; candidate_built: boolean;
  historical_publication_known: false; coverage_verified: false; source_authenticated: false;
  current_season?: CurrentSeasonSummary | null;
  provider_observed?: ProviderObservedChecks | null;
  home_venue_history_count?: number | null; away_venue_history_count?: number | null;
  home_opponent_history_count?: number | null; away_opponent_history_count?: number | null;
}
function ensure(value: unknown): asserts value { if (!value) throw new Error('The preparation response could not be verified.'); }
function object(value: unknown): Record<string, unknown> { ensure(value !== null && typeof value === 'object' && !Array.isArray(value)); return value as Record<string, unknown>; }
function utc(value: unknown): asserts value is string {
  ensure(typeof value === 'string' && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|\+00:00)$/.test(value)
    && Number.isFinite(Date.parse(value)) && new Date(value).toISOString().slice(0, 19) === value.slice(0, 19));
}
function localSummary(value: unknown, checkedAt: string, selected: UpcomingFixture) {
  const d = object(value);
  ensure(d.target_season === selected.season_label && d.historical_publication_known === false
    && d.coverage_verified === false && d.source_authenticated === false);
  ensure(Array.isArray(d.issues) && d.issues.every(c => typeof c === 'string' && c.startsWith('LOCAL_')
    && Object.hasOwn(PREPARATION_REASONS, c) && PREPARATION_REASONS[c as PreparationReason][0] === 'missing'));
  ensure(Array.isArray(d.seasons) && d.seasons.length <= 100 && d.seasons.every(s => typeof s === 'string' && /^\d{4}\/\d{2}$/.test(s)));
  for (const key of ['matches_read_at_utc', 'configuration_read_at_utc', 'input_cutoff_utc', 'built_at_utc']) {
    if (d[key] !== null) { utc(d[key]); ensure(Date.parse(d[key]) <= Date.parse(checkedAt)); }
  }
  for (const key of ['first_match_date', 'latest_match_date', 'home_latest_match_date', 'away_latest_match_date', 'latest_eligible_match_date']) {
    const day = d[key];
    if (day !== null) ensure(typeof day === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(day)
      && new Date(`${day}T00:00:00Z`).toISOString().slice(0, 10) === day);
  }
  for (const key of ['row_count', 'eligible_match_count', 'excluded_target_count', 'excluded_date_count', 'home_history_count',
    'away_history_count', 'history_gap_days', 'max_history_gap_days', 'feature_count', 'core_missing_count', 'experimental_missing_count']) {
    ensure(d[key] === null || typeof d[key] === 'number' && Number.isSafeInteger(d[key]) && (d[key] as number) >= 0);
  }
  for (const key of ['matches_sha256', 'configuration_sha256']) ensure(d[key] === null || typeof d[key] === 'string' && /^[a-f0-9]{64}$/.test(d[key]));
  ensure(d.dataset_version === null || typeof d.dataset_version === 'string' && /^local-content-[a-f0-9]{64}$/.test(d.dataset_version));
  ensure(d.configuration_version === null || typeof d.configuration_version === 'string' && /^[A-Za-z0-9_.-]{1,80}$/.test(d.configuration_version));
  ensure(d.core_ready === null || typeof d.core_ready === 'boolean');
  ensure(typeof d.candidate_built === 'boolean');
  for (const key of ['home_venue_history_count', 'away_venue_history_count', 'home_opponent_history_count', 'away_opponent_history_count']) {
    if (d[key] !== undefined && d[key] !== null) ensure(typeof d[key] === 'number' && Number.isInteger(d[key]) && (d[key] as number) >= 0 && (d[key] as number) <= 5);
  }
  if (d.current_season !== null && d.current_season !== undefined) parseCurrentSeason(d.current_season, selected, checkedAt);
  if (d.provider_observed !== null && d.provider_observed !== undefined) parseProviderObserved(d.provider_observed);
  if (d.candidate_built) {
    ensure(d.feature_count === 27 && typeof d.core_missing_count === 'number' && d.core_missing_count <= 21
      && typeof d.experimental_missing_count === 'number' && d.experimental_missing_count <= 6 && typeof d.core_ready === 'boolean');
    utc(d.input_cutoff_utc); utc(d.built_at_utc); utc(d.matches_read_at_utc); utc(d.configuration_read_at_utc);
    ensure(Math.max(Date.parse(d.matches_read_at_utc), Date.parse(d.configuration_read_at_utc)) <= Date.parse(d.input_cutoff_utc)
      && Date.parse(d.input_cutoff_utc) <= Date.parse(d.built_at_utc));
  }
}
export function fixtureSelectionKey(f: UpcomingFixture): string {
  return JSON.stringify([f.provider, f.competition_id, f.provider_match_id, f.season_id, f.season_label,
    f.status, f.kickoff_at_utc, f.provider_updated_at_utc, f.home_team.provider_id, f.home_team.canonical_team_id,
    f.home_team.mapping_status, f.away_team.provider_id, f.away_team.canonical_team_id, f.away_team.mapping_status]);
}
function micros(value:unknown):bigint{
  utc(value);const match=/^(.*T\d\d:\d\d:\d\d)(?:\.(\d{1,6}))?(?:Z|\+00:00)$/.exec(value);ensure(match);
  return BigInt(Date.parse(`${match[1]}Z`))*1000n+BigInt((match[2]??'').padEnd(6,'0'));
}
function preparedInput(value:unknown,data:Record<string,unknown>,selected:UpcomingFixture){
  const p=object(value),selection=parseUpcomingFixture(p.selection,data.checked_at_utc as string);
  ensure(data.fixture!==null&&fixtureSelectionKey(selection)===fixtureSelectionKey(selected)&&selection.condition_checks.all_passed
    &&object(object(data.checks).schedule).status==='passed'&&p.schema_version==='prepared-comparison-input-v1');
  for(const name of ['feature_snapshot_id','fixture_id','dataset_version','configuration_version'])ensure(typeof p[name]==='string'&&(p[name] as string).trim().length>0&&(p[name] as string).length<512);
  ensure(typeof p.feature_snapshot_sha256==='string'&&/^[a-f0-9]{64}$/.test(p.feature_snapshot_sha256)&&Number.isSafeInteger(p.fixture_revision)&&(p.fixture_revision as number)>0);
  ensure(typeof p.match_date==='string'&&p.match_date===selected.kickoff_at_utc?.slice(0,10));
  ensure(p.evidence_mode===data.evidence_mode&&p.strict_snapshot_passed===false&&p.predictions_available===false&&p.publishable===false);
  ensure(JSON.stringify(p.feature_names)===JSON.stringify(FEATURE_NAMES)&&Array.isArray(p.feature_values)&&p.feature_values.length===27
    &&p.feature_values.every(v=>v===null||typeof v==='number'&&Number.isFinite(v))
    &&JSON.stringify(p.missing_features)===JSON.stringify(FEATURE_NAMES.filter((_,i)=>(p.feature_values as unknown[])[i]===null)));
  const cutoff=micros(p.information_cutoff_utc),checked=micros(data.checked_at_utc);ensure(cutoff<=checked&&checked<micros(selection.kickoff_at_utc));
  if(p.built_at_utc!==null)ensure(cutoff<=micros(p.built_at_utc)&&micros(p.built_at_utc)<=checked);
  if(p.retrieved_at_utc!==null)ensure(micros(p.retrieved_at_utc)<=checked&&(p.built_at_utc===null||micros(p.retrieved_at_utc)<=micros(p.built_at_utc)));
  if(data.local_data!==null){
    const local=object(data.local_data);ensure(local.candidate_built===true&&p.dataset_version===local.dataset_version&&p.configuration_version===local.configuration_version
      &&cutoff===micros(local.input_cutoff_utc)&&(p.built_at_utc===null?local.built_at_utc===null:micros(p.built_at_utc)===micros(local.built_at_utc)));
    if(local.provider_observed){const policy=object(local.provider_observed);ensure(object(policy.checks).binding===true&&policy.snapshot_sha256===p.feature_snapshot_sha256);}
  }
}
export function parsePreparation(value: unknown, selected: UpcomingFixture): PreparationResponse {
  const data = object(value);
  ensure(data.schema_version === 'prediction-preparation-v1' && data.provider_match_id === selected.provider_match_id);
  utc(data.checked_at_utc);
  ensure(data.predictions_available === false && data.prediction_reason === 'PREDICTION_DISPATCH_DISABLED');
  ensure(data.inference_boundary === undefined || data.inference_boundary === 'disabled');
  ensure(data.evidence_mode === null || data.evidence_mode === 'synthetic_test' || data.evidence_mode === 'prospective_unverified');
  const checks = object(data.checks);
  const hasLocalData = data.local_data !== null;
  ensure(Object.keys(checks).length === Object.keys(CHECK_LABELS).length + (hasLocalData ? 2 : 0));
  if (hasLocalData) {
    localSummary(data.local_data, data.checked_at_utc, selected);
    const local = object(checks.local_history);
    const summary = data.local_data as LocalDataSummary;
    ensure(local.reason_code === (summary.issues[0] ?? 'LOCAL_HISTORY_COVERAGE_UNVERIFIED'));
    ensure(local.status === (summary.issues.length ? 'missing' : 'unknown'));
    ensure(object(checks.historical_publication).reason_code === 'HISTORICAL_PUBLICATION_UNVERIFIED'
      && object(checks.historical_publication).status === 'unknown');
    ensure(data.snapshot_checks_passed === false);
    if (summary.candidate_built) ensure(object(checks.snapshot).reason_code === 'LOCAL_SNAPSHOT_CANDIDATE');
  }
  for (const key of Object.keys(CHECK_LABELS)) {
    const c = object(checks[key]);
    ensure(typeof c.reason_code === 'string' && Object.hasOwn(PREPARATION_REASONS, c.reason_code));
    ensure(c.status === PREPARATION_REASONS[c.reason_code as PreparationReason][0]);
    ensure(FIELD_REASONS[key as keyof typeof CHECK_LABELS].includes(c.reason_code));
  }
  if (data.model_tasks !== undefined) {
    const tasks = object(data.model_tasks);
    for (const [task, value] of Object.entries(tasks)) {
      ensure(Object.hasOwn(MODEL_TASK_LABELS, task));
      const c = object(value);
      ensure(typeof c.reason_code === 'string' && FIELD_REASONS.model.includes(c.reason_code));
      ensure(c.status === PREPARATION_REASONS[c.reason_code as PreparationReason][0]);
    }
    if (Object.values(tasks).some(value => object(value).status === 'blocked')) {
      ensure(object(checks.model).status === 'blocked');
    }
  }
  if (object(checks.model).status === 'passed') {
    const tasks = object(data.model_tasks);
    ensure(Object.keys(tasks).length === Object.keys(MODEL_TASK_LABELS).length);
    ensure(Object.values(tasks).every(value => {
      const c = object(value);
      return c.status === 'passed' && c.reason_code === 'MODEL_COMPATIBLE';
    }));
  }
  validateFreshness(data.freshness_items, object(checks.freshness));
  validateSourceAuthentication(data.source_authentication_items, object(checks.source_authentication));
  if (data.fixture === null) {
    ensure(data.match_conditions === null && object(checks.fixture_link).reason_code === 'FIXTURE_NOT_IN_UPCOMING_WINDOW');
  } else {
    const fixture = parseUpcomingFixture(data.fixture, data.checked_at_utc);
    ensure(fixtureSelectionKey(fixture) === fixtureSelectionKey(selected));
    conditionChecks(data.match_conditions, data.checked_at_utc);
    const conditions = data.match_conditions as MatchConditionChecks;
    ensure(conditions.all_passed === fixture.condition_checks.all_passed);
    for (const key of ['kickoff', 'match_status', 'team_mapping'] as const) {
      ensure(conditions[key].status === fixture.condition_checks[key].status
        && conditions[key].reason_code === fixture.condition_checks[key].reason_code);
    }
  }
  const conditions = data.match_conditions as MatchConditionChecks | null;
  if (data.can_prepare_strict_inputs !== undefined) {
    ensure(typeof data.can_prepare_strict_inputs === 'boolean' && (!data.can_prepare_strict_inputs ||
      (conditions?.all_passed && object(checks.snapshot).reason_code === 'STRICT_HISTORY_EVIDENCE_MISSING')));
  }
  const blocked = Object.values(checks).some(c => object(c).status === 'blocked') || Boolean(conditions &&
    [conditions.kickoff, conditions.match_status, conditions.team_mapping].some(c => c.status === 'blocked'));
  const ready = data.snapshot_checks_passed === true && conditions?.all_passed &&
    Object.values(checks).every(c => object(c).status === 'passed');
  ensure(data.status === (blocked ? 'blocked' : ready ? 'passed' : 'incomplete'));
  const passed = Boolean(conditions?.all_passed && ['schedule', 'fixture_link', 'snapshot', 'contract', 'fixture_association',
    'configuration_association', 'input_availability', 'time_order', 'retrieval_time'].every(k => object(checks[k]).status === 'passed'));
  ensure(data.snapshot_checks_passed === passed);
  if (data.strict_snapshot != null) {
    const identity = object(data.strict_snapshot);
    ensure(passed && typeof identity.feature_snapshot_sha256 === 'string' && /^[0-9a-f]{64}$/.test(identity.feature_snapshot_sha256));
    utc(identity.information_cutoff_utc);
    if (identity.history_match_count !== undefined)
      ensure(typeof identity.history_match_count === 'number' && Number.isSafeInteger(identity.history_match_count)
        && identity.history_match_count >= 0);
    ensure(micros(identity.information_cutoff_utc) <= micros(data.checked_at_utc));
    for (const field of ['home_form_ppg_5', 'away_form_ppg_5'] as const) {
      const value = identity[field];
      ensure(value == null || (typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= 3));
    }
  }
  if (object(checks.snapshot).status === 'passed') ensure(data.evidence_mode !== null);
  const hasScoreArchive = data.score_archive !== undefined && data.score_archive !== null;
  ensure(hasScoreArchive === (object(checks.snapshot).reason_code === 'STRICT_ARCHIVE_FACTS_MISSING'));
  if (hasScoreArchive) {
    const archive = object(data.score_archive);
    utc(archive.cutoff_utc);
    ensure(Date.parse(archive.cutoff_utc) <= Date.parse(data.checked_at_utc));
    ensure(typeof archive.matches_verified === 'number' && Number.isSafeInteger(archive.matches_verified)
      && archive.matches_verified > 0 && archive.missing_actual_full_time_utc === archive.matches_verified);
    ensure(archive.capture_count === 2 && archive.independent_coverage_verified === false);
  }
  if(data.prepared_input!==undefined&&data.prepared_input!==null)preparedInput(data.prepared_input,data,selected);
  return data as unknown as PreparationResponse;
}
function validateSourceAuthentication(value: unknown, overall: Record<string, unknown>) {
  const sources = value === undefined ? {} : object(value);
  if (Object.keys(sources).length === 0) {
    ensure(overall.status === 'unknown');
    return;
  }
  ensure(Object.keys(sources).length === Object.keys(SOURCE_LABELS).length);
  const required = {
    'football-data.org': ['season_fixtures'],
    'football-data.co.uk': ['season_results_csv'],
    oddspapi: ['historical_completions', 'coverage_gap'],
  } as const;
  function aggregate(states: unknown[]) {
    if (states.includes('blocked')) return 'blocked';
    if (states.includes('unknown')) return 'unknown';
    return 'passed';
  }
  const sourceStates = [];
  for (const [key, roles] of Object.entries(required)) {
    const source = object(sources[key]);
    ensure(FIELD_REASONS.source_authentication.includes(source.reason_code as string)
      && source.status === PREPARATION_REASONS[source.reason_code as PreparationReason][0]);
    ensure(Array.isArray(source.evidence) && source.evidence.length === roles.length);
    const states = [];
    const seen = new Set();
    for (const value of source.evidence) {
      const receipt = object(value);
      ensure(roles.some(role => role === receipt.role) && !seen.has(receipt.role));
      seen.add(receipt.role);
      ensure(typeof receipt.capture_id === 'string' && /^[a-zA-Z0-9_-]{1,128}$/.test(receipt.capture_id));
      ensure(CAPTURE_REASONS.includes(receipt.reason_code as string)
        && receipt.status === PREPARATION_REASONS[receipt.reason_code as PreparationReason][0]);
      states.push(receipt.status);
    }
    ensure(source.status === aggregate(states));
    sourceStates.push(source.status);
  }
  ensure(overall.status === aggregate(sourceStates));
}
function validateFreshness(value: unknown, overall: Record<string, unknown>) {
  const items = value === undefined ? {} : object(value);
  if (Object.keys(items).length === 0) {
    ensure(overall.status === 'unknown');
    return;
  }
  ensure(Object.keys(items).length === Object.keys(FRESHNESS_LABELS).length);
  const reasons: PreparationReason[] = [];
  for (const key of Object.keys(FRESHNESS_LABELS)) {
    const item = object(items[key]);
    const revision = item.revision_reason_code as PreparationReason;
    const policy = item.policy_reason_code as PreparationReason;
    ensure(REVISION_REASONS.includes(revision) && item.revision_status === PREPARATION_REASONS[revision][0]);
    ensure((policy === 'FRESHNESS_RULE_APPLICABLE' || UNKNOWN_POLICY_REASONS.includes(policy))
      && item.policy_status === PREPARATION_REASONS[policy][0]);
    const reason = item.revision_status !== 'passed' ? revision
      : item.policy_status !== 'passed' ? policy : 'FRESHNESS_ITEM_PASSED';
    ensure(item.reason_code === reason && item.status === PREPARATION_REASONS[reason][0]);
    reasons.push(reason);
  }
  const reason = reasons.find(r => PREPARATION_REASONS[r][0] === 'blocked')
    ?? reasons.find(r => PREPARATION_REASONS[r][0] === 'unknown') ?? 'FEATURE_FRESHNESS_PASSED';
  ensure(overall.reason_code === reason);
}
export async function getPreparation(selected: UpcomingFixture, signal: AbortSignal, prepare = false): Promise<PreparationResponse> {
  const base = import.meta.env.VITE_API_BASE_URL ?? '';
  const response = await fetch(`${base}/api/v1/upcoming-fixtures/${selected.provider_match_id}/preparation`,
    {signal, cache: 'no-store', credentials:'same-origin',headers: {Accept: 'application/json'},
      ...(prepare ? {method: 'POST', headers: {'Content-Type': 'application/json', 'X-FYP-Admin': '1'}, body: '{}'} : {})});
  if(response.status===401||response.status===403)notifySessionCleared();
  if (!response.ok) {
    const error = prepare && response.status === 409 ? await response.json().catch(() => null) : null;
    if (typeof error?.error === 'string' && /^[A-Z][A-Z0-9_]{0,79}$/.test(error.error))
      throw new Error(`Strict input preparation stopped (${error.error}).`);
    throw new Error('The preparation service is unavailable.');
  }
  return parsePreparation(await response.json(), selected);
}
