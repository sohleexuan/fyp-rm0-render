export const CATALOG_ID = 'synthetic-p1-v1';
export const CATALOG_IDS = [CATALOG_ID, 'synthetic-p2-rollback-v1'] as const;
export type CatalogId = typeof CATALOG_IDS[number];
export interface CatalogContext { catalog_id: string; catalog_revision: string }
export const MODEL_ID = 'synthetic-display-v1';
const HOME_FEATURES = ['form_ppg_5', 'goals_for_avg_5', 'goals_against_avg_5', 'venue_ppg_5', 'venue_goals_for_avg_5', 'venue_goals_against_avg_5', 'season_ppg', 'rest_days_epl', 'opponent_strength_avg_5'];
export const CORE_FEATURES = [...HOME_FEATURES.map(n => `home_${n}`), ...HOME_FEATURES.map(n => `away_${n}`), 'form_ppg_diff', 'season_ppg_diff', 'rest_days_epl_diff'];
export const FEATURE_NAMES = [...CORE_FEATURES, 'home_shots_avg_5', 'home_shots_on_target_avg_5', 'home_opponent_adjusted_ppg_5', 'away_shots_avg_5', 'away_shots_on_target_avg_5', 'away_opponent_adjusted_ppg_5'];
export const COMPONENT_IDS = ['synthetic-wdl_classifier', 'synthetic-ou_base', 'synthetic-ou_calibrated', 'synthetic-home_goals', 'synthetic-away_goals'];
const SHOTS = ['home_shots_avg_5', 'away_shots_avg_5', 'home_shots_on_target_avg_5', 'away_shots_on_target_avg_5'];

export interface Envelope extends CatalogContext { evidence_mode: 'synthetic_demo'; final_test_authorized: false }
export interface Identity { competition: 'EPL'; season: string; home_team_id: string; away_team_id: string }
export interface Fixture { fixture_key: string; identity: Identity; legacy_fixture_id: string; home_team_name: string; away_team_name: string; match_date: string; kickoff_at_utc: null; time_precision: 'source_date_only'; evidence_mode: 'synthetic_demo'; saved_prediction_available: boolean; retained_inputs_available: boolean; actual_result_available: boolean }
export interface Catalog extends Envelope { schema_version: 'replay-catalog-v1'; items: Fixture[]; next_cursor: string | null }
export interface Source { bundle_id: string; component_ids: string[]; kind: 'selected_classifier_role' | 'poisson_derived'; calibration: 'none' | 'sigmoid' }
export interface Wdl { labels: ['H', 'D', 'A']; probabilities: [number, number, number]; source: Source; predicted_label: 'H' | 'D' | 'A' }
export interface Ou { labels: ['Under', 'Over']; probabilities: [number, number]; source: Source; predicted_label: 'Under' | 'Over'; line: 2.5; classification_threshold: 0.5 }
export interface Poisson { source: Source; expected_home_goals: number; expected_away_goals: number; K: number; tail_mass: number; top_scorelines: {home_goals: number; away_goals: number; probability: number}[]; wdl: Wdl; ou: Ou }
export interface TimeMetadata { match_date: string; history_date_exclusive: string; availability_basis: string; information_cutoff_utc: null; generated_at_utc: null; original_stored_at_utc: null; fixture_revision_id: null; kickoff_at_utc: null; imported_at_utc: null }
export interface Replay extends Envelope { schema_version: 'application-replay-v1'; fixture_key: string; replay_record_id: string; model_version_id: string; input_snapshot_id: string | null; mode: 'synthetic_demo'; comparison: 'synthetic_authored'; availability: 'available' | 'unavailable'; reason_code: string | null; content_sha256: string; time: TimeMetadata; wdl: Wdl | null; ou: Ou | null; poisson: Poisson | null; warnings: string[] }
export interface Feature { name: string; value: number | null; missing: boolean; unit: string; display_label: string; used_by_component_ids: string[] }
export interface Quality { home_general_history_count: number; away_general_history_count: number; home_venue_history_count: number; away_venue_history_count: number; home_opponent_history_count: number; away_opponent_history_count: number; home_season_history_count: number; away_season_history_count: number; home_max_history_date: string | null; away_max_history_date: string | null; core_feature_missing_count: number; experimental_feature_missing_count: number; feature_missing_count: number; core_ready: boolean }
export interface Inputs extends Envelope { schema_version: 'replay-inputs-v1'; fixture_key: string; replay_record_id: string; input_snapshot_id: string | null; availability: 'available' | 'unavailable'; reason_code: string | null; features: Feature[]; quality: Quality | null; quality_origin: 'synthetic_authored' | null; warnings: string[] }
export interface ActualResult { revision_id: string; home_goals: number; away_goals: number; result: 'H' | 'D' | 'A'; over_2_5: boolean; match_date: string; completed_at_utc: null; first_observed_at_utc: null; source_reference: 'synthetic_authored' }
export interface Actual extends Envelope { schema_version: 'replay-actual-result-v1'; fixture_key: string; availability: 'available' | 'unavailable'; reason_code: string | null; result: ActualResult | null }
export interface ExplanationMethod { method: 'linear_score_contributions' | 'shap'; availability: 'not_retained' | 'not_implemented'; reason_code: string; implementation_status: 'not_implemented'; operand_retention: 'not_retained'; artifact: null }
export interface Explanations extends Envelope { schema_version: 'replay-explanations-v1'; replay_record_id: string; component_id: string | null; methods: ExplanationMethod[] }
export interface ComponentMetadata { component_id: string; role: string; family: 'synthetic_display'; calibration: 'none' | 'sigmoid'; feature_set: 'C' | 'CS'; raw_feature_count: number; transformed_feature_count: number; raw_features: string[]; output_labels: string[] }
export interface Model extends Envelope { schema_version: 'replay-model-version-v1'; model_version_id: string; bundle_id: string; artifact_verification: 'not_performed'; artifact_hashes: null; selection_manifest_sha256: null; components: ComponentMetadata[]; limitations: string[] }
export interface Responses { catalog: Catalog; replay: Replay; inputs: Inputs; actual: Actual; explanations: Explanations; model: Model }
export interface Association { catalog_id?: string; catalog_revision?: string; fixture_key?: string; replay_record_id?: string; model_version_id?: string; match_date?: string; input_snapshot_id?: string | null }
export class ContractError extends Error { constructor() { super('The response did not match the approved display contract.'); this.name = 'ContractError'; } }
type RecordValue = Record<string, unknown>;
function ensure(value: unknown): asserts value { if (!value) throw new ContractError(); }
function object(value: unknown, keys: string[]): RecordValue {
  ensure(value !== null && typeof value === 'object' && !Array.isArray(value));
  const result = value as RecordValue;
  ensure(Object.keys(result).length === keys.length && keys.every(k => Object.hasOwn(result, k)));
  return result;
}
function text(value: unknown): asserts value is string { ensure(typeof value === 'string' && value.trim().length > 0 && value.length < 2048 && [...value].every(character => character.charCodeAt(0) >= 32)); }
function finite(value: unknown): asserts value is number { ensure(typeof value === 'number' && Number.isFinite(value)); }
function integer(value: unknown): asserts value is number { finite(value); ensure(Number.isInteger(value) && value >= 0); }
function boolean(value: unknown) { ensure(typeof value === 'boolean'); }
function nullableText(value: unknown) { if (value !== null) text(value); }
function strings(value: unknown): asserts value is string[] { ensure(Array.isArray(value)); value.forEach(text); }
function ordered(value: unknown, names: readonly string[]) { strings(value); ensure(value.length === names.length && value.every((n, i) => n === names[i])); }
function date(value: unknown) { text(value); ensure(/^\d{4}-\d{2}-\d{2}$/.test(value)); const d = new Date(`${value}T00:00:00Z`); ensure(!Number.isNaN(d.getTime()) && d.toISOString().slice(0, 10) === value); }
const ENVELOPE_KEYS = ['catalog_id', 'catalog_revision', 'evidence_mode', 'final_test_authorized', 'schema_version'];
function envelope(data: unknown, keys: string[], schema: string): RecordValue { const o = object(data, [...ENVELOPE_KEYS, ...keys]); ensure(CATALOG_IDS.some(id => o.catalog_id === id) && o.catalog_revision === o.catalog_id && o.evidence_mode === 'synthetic_demo' && o.final_test_authorized === false && o.schema_version === schema); return o; }
function availability(o: RecordValue) { ensure(o.availability === 'available' || o.availability === 'unavailable'); nullableText(o.reason_code); ensure(o.availability === 'available' ? o.reason_code === null : typeof o.reason_code === 'string'); }
function source(value: unknown, role: 'wdl' | 'ou' | 'poisson') {
  const o = object(value, ['bundle_id', 'component_ids', 'kind', 'calibration']);
  ensure(o.bundle_id === 'synthetic-display-bundle');
  ordered(o.component_ids, role === 'wdl' ? [COMPONENT_IDS[0]] : role === 'ou' ? COMPONENT_IDS.slice(1, 3) : COMPONENT_IDS.slice(3));
  ensure(o.kind === (role === 'poisson' ? 'poisson_derived' : 'selected_classifier_role') && o.calibration === (role === 'ou' ? 'sigmoid' : 'none'));
}
function market(value: unknown, type: 'wdl' | 'ou', derived = false) {
  const o = object(value, ['labels', 'probabilities', 'source', 'predicted_label', ...(type === 'ou' ? ['line', 'classification_threshold'] : [])]);
  const labels = type === 'wdl' ? ['H', 'D', 'A'] : ['Under', 'Over']; ordered(o.labels, labels);
  ensure(Array.isArray(o.probabilities) && o.probabilities.length === labels.length);
  const values = o.probabilities as unknown[]; values.forEach(v => { finite(v); ensure(v >= 0 && v <= 1); });
  const probabilities = values as number[]; ensure(Math.abs(probabilities.reduce((a, b) => a + b, 0) - 1) <= 1e-12);
  const selected = type === 'wdl' ? labels[probabilities.indexOf(Math.max(...probabilities))] : (probabilities[1] >= 0.5 ? 'Over' : 'Under');
  ensure(o.predicted_label === selected); source(o.source, derived ? 'poisson' : type);
  if (type === 'ou') ensure(o.line === 2.5 && o.classification_threshold === 0.5);
}
function poisson(value: unknown) {
  const o = object(value, ['source', 'expected_home_goals', 'expected_away_goals', 'K', 'tail_mass', 'top_scorelines', 'wdl', 'ou']);
  source(o.source, 'poisson'); market(o.wdl, 'wdl', true); market(o.ou, 'ou', true);
  finite(o.expected_home_goals); finite(o.expected_away_goals); ensure(o.expected_home_goals > 0 && o.expected_away_goals > 0);
  integer(o.K); ensure(o.K >= 10 && o.K <= 100); finite(o.tail_mass); ensure(o.tail_mass >= 0 && o.tail_mass <= 1e-10);
  ensure(Array.isArray(o.top_scorelines) && o.top_scorelines.length > 0 && o.top_scorelines.length <= 5);
  const seen = new Set<string>(); o.top_scorelines.forEach(v => { const s = object(v, ['home_goals', 'away_goals', 'probability']); integer(s.home_goals); integer(s.away_goals); finite(s.probability); ensure(s.home_goals <= (o.K as number) && s.away_goals <= (o.K as number) && s.probability >= 0 && s.probability <= 1); const key = `${s.home_goals}/${s.away_goals}`; ensure(!seen.has(key)); seen.add(key); });
}
function fixture(v: unknown) {
  const o = object(v, ['fixture_key', 'identity', 'legacy_fixture_id', 'home_team_name', 'away_team_name', 'match_date', 'kickoff_at_utc', 'time_precision', 'evidence_mode', 'saved_prediction_available', 'retained_inputs_available', 'actual_result_available']);
  text(o.fixture_key); ensure(/^syn-00[1-4]$/.test(o.fixture_key)); text(o.legacy_fixture_id); text(o.home_team_name); text(o.away_team_name); date(o.match_date);
  ensure(o.kickoff_at_utc === null && o.time_precision === 'source_date_only' && o.evidence_mode === 'synthetic_demo');
  ['saved_prediction_available', 'retained_inputs_available', 'actual_result_available'].forEach(k => boolean(o[k]));
  const i = object(o.identity, ['competition', 'season', 'home_team_id', 'away_team_id']); ensure(i.competition === 'EPL'); text(i.season); ensure(/^\d{4}\/\d{2}$/.test(i.season)); text(i.home_team_id); text(i.away_team_id); ensure(i.home_team_id !== i.away_team_id);
}
function time(v: unknown) { const o = object(v, ['match_date', 'history_date_exclusive', 'availability_basis', 'information_cutoff_utc', 'generated_at_utc', 'original_stored_at_utc', 'fixture_revision_id', 'kickoff_at_utc', 'imported_at_utc']); date(o.match_date); date(o.history_date_exclusive); ensure(o.match_date === o.history_date_exclusive && o.availability_basis === 'synthetic_demonstration_no_historical_receipts'); ['information_cutoff_utc', 'generated_at_utc', 'original_stored_at_utc', 'fixture_revision_id', 'kickoff_at_utc', 'imported_at_utc'].forEach(k => ensure(o[k] === null)); }
function quality(v: unknown) {
  const countKeys = ['home_general_history_count', 'away_general_history_count', 'home_venue_history_count', 'away_venue_history_count', 'home_opponent_history_count', 'away_opponent_history_count', 'home_season_history_count', 'away_season_history_count', 'core_feature_missing_count', 'experimental_feature_missing_count', 'feature_missing_count'];
  const o = object(v, [...countKeys, 'home_max_history_date', 'away_max_history_date', 'core_ready']); countKeys.forEach(k => integer(o[k])); boolean(o.core_ready);
  ['home_max_history_date', 'away_max_history_date'].forEach(k => { if (o[k] !== null) date(o[k]); }); ensure((o.core_feature_missing_count as number) + (o.experimental_feature_missing_count as number) === o.feature_missing_count);
}
function component(v: unknown) {
  const o = object(v, ['component_id', 'role', 'family', 'calibration', 'feature_set', 'raw_feature_count', 'transformed_feature_count', 'raw_features', 'output_labels']);
  text(o.component_id); const index = COMPONENT_IDS.indexOf(o.component_id); ensure(index >= 0 && o.role === o.component_id.replace('synthetic-', '') && o.family === 'synthetic_display');
  const goals = index >= 3; ensure(o.feature_set === (goals ? 'CS' : 'C') && o.raw_feature_count === (goals ? 25 : 21) && o.transformed_feature_count === (goals ? 50 : 42)); ordered(o.raw_features, goals ? [...CORE_FEATURES, ...SHOTS] : CORE_FEATURES); ordered(o.output_labels, goals ? [] : index === 0 ? ['H', 'D', 'A'] : ['Under', 'Over']); ensure(o.calibration === (index === 2 ? 'sigmoid' : 'none'));
}
export function parseResponse<K extends keyof Responses>(kind: K, data: unknown, expected: Association = {}): Responses[K] {
  let o: RecordValue;
  switch (kind) {
    case 'catalog': {
      o = envelope(data, ['items', 'next_cursor'], 'replay-catalog-v1'); ensure(Array.isArray(o.items)); o.items.forEach(fixture); nullableText(o.next_cursor);
      const ids = (o.items as RecordValue[]).map(i => i.fixture_key); ensure(new Set(ids).size === ids.length); break;
    }
    case 'replay': {
      o = envelope(data, ['fixture_key', 'replay_record_id', 'model_version_id', 'input_snapshot_id', 'mode', 'comparison', 'availability', 'reason_code', 'content_sha256', 'time', 'wdl', 'ou', 'poisson', 'warnings'], 'application-replay-v1');
      text(o.fixture_key); text(o.replay_record_id); ensure(o.model_version_id === MODEL_ID && o.mode === 'synthetic_demo' && o.comparison === 'synthetic_authored'); nullableText(o.input_snapshot_id); text(o.content_sha256); ensure(/^[a-f0-9]{64}$/.test(o.content_sha256)); availability(o); time(o.time); strings(o.warnings);
      if (o.availability === 'available') { market(o.wdl, 'wdl'); market(o.ou, 'ou'); poisson(o.poisson); ensure(o.input_snapshot_id !== null); } else ensure(o.wdl === null && o.ou === null && o.poisson === null && o.input_snapshot_id === null); break;
    }
    case 'inputs': {
      o = envelope(data, ['fixture_key', 'replay_record_id', 'input_snapshot_id', 'availability', 'reason_code', 'features', 'quality', 'quality_origin', 'warnings'], 'replay-inputs-v1'); text(o.fixture_key); text(o.replay_record_id); nullableText(o.input_snapshot_id); availability(o); strings(o.warnings); ensure(Array.isArray(o.features));
      if (o.availability === 'available') {
        ensure(o.input_snapshot_id !== null && o.features.length === 27);
        ensure(o.quality === null ? o.quality_origin === null : o.quality_origin === 'synthetic_authored');
        o.features.forEach((v, i) => { const f = object(v, ['name', 'value', 'missing', 'unit', 'display_label', 'used_by_component_ids']); ensure(f.name === FEATURE_NAMES[i]); if (f.value !== null) finite(f.value); boolean(f.missing); ensure(f.missing === (f.value === null)); text(f.unit); text(f.display_label); ordered(f.used_by_component_ids, i < 21 ? COMPONENT_IDS : SHOTS.includes(f.name as string) ? COMPONENT_IDS.slice(3) : []); });
        if (o.quality !== null) { quality(o.quality); const q = o.quality as RecordValue; const all = o.features as RecordValue[]; ensure(q.feature_missing_count === all.filter(f => f.value === null).length && q.core_feature_missing_count === all.slice(0, 21).filter(f => f.value === null).length); }
      } else ensure(o.features.length === 0 && o.input_snapshot_id === null && o.quality === null && o.quality_origin === null); break;
    }
    case 'actual': {
      o = envelope(data, ['fixture_key', 'availability', 'reason_code', 'result'], 'replay-actual-result-v1'); text(o.fixture_key); availability(o);
      if (o.availability === 'available') { const r = object(o.result, ['revision_id', 'home_goals', 'away_goals', 'result', 'over_2_5', 'match_date', 'completed_at_utc', 'first_observed_at_utc', 'source_reference']); text(r.revision_id); integer(r.home_goals); integer(r.away_goals); date(r.match_date); ensure(r.source_reference === 'synthetic_authored' && r.completed_at_utc === null && r.first_observed_at_utc === null); ensure(r.result === (r.home_goals > r.away_goals ? 'H' : r.home_goals === r.away_goals ? 'D' : 'A') && r.over_2_5 === (r.home_goals + r.away_goals >= 3)); } else ensure(o.result === null); break;
    }
    case 'explanations': {
      o = envelope(data, ['replay_record_id', 'component_id', 'methods'], 'replay-explanations-v1'); text(o.replay_record_id); ensure(o.component_id === null); ensure(Array.isArray(o.methods) && o.methods.length === 2);
      o.methods.forEach((v, i) => { const m = object(v, ['method', 'availability', 'reason_code', 'implementation_status', 'operand_retention', 'artifact']); ensure(m.method === (i === 0 ? 'linear_score_contributions' : 'shap') && m.availability === (i === 0 ? 'not_retained' : 'not_implemented') && m.implementation_status === 'not_implemented' && m.operand_retention === 'not_retained' && m.artifact === null); text(m.reason_code); }); break;
    }
    case 'model': {
      o = envelope(data, ['model_version_id', 'bundle_id', 'artifact_verification', 'artifact_hashes', 'selection_manifest_sha256', 'components', 'limitations'], 'replay-model-version-v1'); ensure(o.model_version_id === MODEL_ID && o.bundle_id === 'synthetic-display-bundle' && o.artifact_verification === 'not_performed' && o.artifact_hashes === null && o.selection_manifest_sha256 === null); ensure(Array.isArray(o.components) && o.components.length === 5); o.components.forEach(component); const ids = (o.components as RecordValue[]).map(c => c.component_id); ensure(new Set(ids).size === 5); strings(o.limitations); break;
    }
    default: throw new ContractError();
  }
  for (const key of ['catalog_id', 'catalog_revision', 'fixture_key', 'replay_record_id', 'model_version_id', 'input_snapshot_id'] as const) if (Object.hasOwn(expected, key)) ensure(o[key] === expected[key]);
  if (expected.match_date && kind === 'replay') ensure((o.time as RecordValue).match_date === expected.match_date);
  if (expected.match_date && kind === 'actual' && o.result !== null) ensure((o.result as RecordValue).match_date === expected.match_date);
  return data as Responses[K]; // Cast only after all runtime and association checks above.
}
