import { AuthError } from './admin';
import { RECORD_STATES } from './admin-validation-warnings';

export { RECORD_STATES };
export const TASK_LABELS = {wdl:'WDL', goals:'Goals / score distribution', ou:'O/U 2.5'} as const;
export const FAMILY_LABELS = {lr:'Logistic regression', rf:'Random forest', xgb:'XGBoost', poisson:'Poisson regression', mean_goal_poisson:'Mean-goal Poisson reference', derived:'Derived from selected goal distribution'} as const;
export const VARIANT_LABELS = {raw:'Raw / no probability calibration', sigmoid:'Sigmoid probability calibration'} as const;
export const METADATA_LABELS = {selection:'Selection manifest', validation:'Validation metrics record', readiness:'Readiness v2 record', feature_configuration:'Feature configuration'} as const;
export const FLAG_LABELS = {
  selection_frozen:'Selection frozen (recorded)', selection_review_passed:'Selection review passed (recorded)',
  readiness_checks_passed:'Readiness checks passed (recorded)', ready_for_separate_human_authorization:'Ready for separate human authorization (recorded)',
  final_test_authorized:'Final test authorized (recorded)', final_test_unopened:'Final test unopened (recorded)',
} as const;
export const METRIC_LABELS = {
  log_loss:'Log loss', accuracy:'Accuracy', macro_f1:'Macro F1', brier:'Brier score', f1:'F1', roc_auc:'ROC AUC',
  home_mae:'Home goals MAE', away_mae:'Away goals MAE', home_rmse:'Home goals RMSE', away_rmse:'Away goals RMSE',
  home_poisson_deviance:'Home Poisson deviance', away_poisson_deviance:'Away Poisson deviance',
  mean_poisson_deviance:'Mean Poisson deviance', joint_nll:'Joint negative log likelihood',
} as const;
export const TASK_METRICS = {wdl:['log_loss','accuracy','macro_f1','brier'],
  goals:['home_mae','away_mae','home_rmse','away_rmse','home_poisson_deviance','away_poisson_deviance','mean_poisson_deviance','joint_nll'],
  ou:['log_loss','accuracy','f1','brier','roc_auc']} as const;
type State = keyof typeof RECORD_STATES;
export type ModelRecord = {
  task:keyof typeof TASK_LABELS; metadata_state:State; model_id:string | null; model_version:null;
  record_version:'validation-selection-v1' | null; dataset_version:'increment1-v1' | null;
  family:keyof typeof FAMILY_LABELS | null; variant:keyof typeof VARIANT_LABELS | null;
  feature_set:'C' | 'CS' | 'CO' | 'CSO' | null; feature_count:number | null;
  feature_configuration_version:'feature-sets-v1' | null; feature_columns:string[];
  selection_state:'selected' | 'unknown'; component_status:'ok' | 'unavailable' | null;
  validation_state:State; validation_rows:number | null; validation_metrics:Partial<Record<keyof typeof METRIC_LABELS, number | null>>;
  prediction_availability:'not_verified';
};
export type ModelVersions = {
  schema_version:'admin-model-versions-v1'; metadata:Record<keyof typeof METADATA_LABELS, State>;
  records:ModelRecord[]; manifest_status:'review_pending' | null; readiness_state:'security_review_pending' | null;
  readiness_flags:Record<keyof typeof FLAG_LABELS, boolean | null>;
  recorded_at_utc:Record<keyof typeof METADATA_LABELS, string | null>;
  trained_at_utc:null; published_at_utc:null; metric_stage:'validation_selection'; development_metrics:'not_included'; final_test_metrics:'not_read';
};
function invalid():never { throw new AuthError(503); }
function object(v:unknown):Record<string,unknown> { return v !== null && typeof v === 'object' && !Array.isArray(v) ? v as Record<string,unknown> : invalid(); }
function key<T extends object>(v:unknown, allowed:T):keyof T { return typeof v === 'string' && Object.hasOwn(allowed,v) ? v as keyof T : invalid(); }
function oneOf<T extends string | null>(v:unknown, allowed:readonly T[]):T { return allowed.includes(v as T) ? v as T : invalid(); }
function count(v:unknown):number | null { return v === null || (typeof v === 'number' && Number.isInteger(v) && v >= 0 && v <= 10_000_000) ? v : invalid(); }
function timestamp(v:unknown):string | null {
  return v === null || (typeof v === 'string' && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$/.test(v) && Number.isFinite(Date.parse(v))) ? v : invalid();
}
function parseRecord(v:unknown):ModelRecord {
  const r=object(v), task=key(r.task,TASK_LABELS);
  if (r.model_version !== null || r.prediction_availability !== 'not_verified') return invalid();
  if (r.model_id !== null && (typeof r.model_id !== 'string' || !/^(?:(?:lr|rf|xgb)_(?:wdl|ou)_(?:C|CS|CO|CSO)_(?:raw|sigmoid)|(?:poisson_goals_(?:C|CS|CO|CSO)_raw|mean_goal_poisson_goals_raw)(?:_(?:wdl|ou)_derived)?)$/.test(r.model_id))) return invalid();
  if (!Array.isArray(r.feature_columns) || r.feature_columns.length > 64 || !r.feature_columns.every(c => typeof c === 'string' && c.length <= 64 && /^(?:home|away)_[a-z0-9_]+$|^(?:form_ppg_diff|season_ppg_diff|rest_days_epl_diff)$/.test(c))) return invalid();
  const rawMetrics=object(r.validation_metrics);
  const metrics=Object.fromEntries(TASK_METRICS[task].map(k => {
    const n=rawMetrics[k];
    if (n !== null && !(typeof n === 'number' && Number.isFinite(n) && n >= 0 && n <= 1_000_000)) return invalid();
    return [k,n];
  }));
  return {task, metadata_state:key(r.metadata_state,RECORD_STATES), model_id:r.model_id as string | null, model_version:null,
    record_version:oneOf(r.record_version,['validation-selection-v1',null]), dataset_version:oneOf(r.dataset_version,['increment1-v1',null]),
    family:r.family === null ? null : key(r.family,FAMILY_LABELS), variant:r.variant === null ? null : key(r.variant,VARIANT_LABELS),
    feature_set:oneOf(r.feature_set,['C','CS','CO','CSO',null]), feature_count:count(r.feature_count),
    feature_configuration_version:oneOf(r.feature_configuration_version,['feature-sets-v1',null]), feature_columns:r.feature_columns,
    selection_state:oneOf(r.selection_state,['selected','unknown']), component_status:oneOf(r.component_status,['ok','unavailable',null]),
    validation_state:key(r.validation_state,RECORD_STATES), validation_rows:count(r.validation_rows), validation_metrics:metrics,
    prediction_availability:'not_verified'};
}
export function parseModelVersions(v:unknown):ModelVersions {
  const r=object(v);
  if (r.schema_version !== 'admin-model-versions-v1' || r.metric_stage !== 'validation_selection' || r.development_metrics !== 'not_included'
    || r.final_test_metrics !== 'not_read' || r.trained_at_utc !== null || r.published_at_utc !== null || !Array.isArray(r.records) || r.records.length !== 3) return invalid();
  const records=r.records.map(parseRecord);
  if (new Set(records.map(m => m.task)).size !== 3) return invalid();
  const metadata=object(r.metadata), times=object(r.recorded_at_utc), flags=object(r.readiness_flags);
  return {schema_version:'admin-model-versions-v1', records,
    metadata:Object.fromEntries(Object.keys(METADATA_LABELS).map(k => [k,key(metadata[k],RECORD_STATES)])) as ModelVersions['metadata'],
    recorded_at_utc:Object.fromEntries(Object.keys(METADATA_LABELS).map(k => [k,timestamp(times[k])])) as ModelVersions['recorded_at_utc'],
    readiness_flags:Object.fromEntries(Object.keys(FLAG_LABELS).map(k => {
      if (flags[k] !== null && typeof flags[k] !== 'boolean') return invalid(); return [k,flags[k]];
    })) as ModelVersions['readiness_flags'],
    manifest_status:oneOf(r.manifest_status,['review_pending',null]), readiness_state:oneOf(r.readiness_state,['security_review_pending',null]),
    trained_at_utc:null, published_at_utc:null, metric_stage:'validation_selection', development_metrics:'not_included', final_test_metrics:'not_read'};
}
export async function fetchModelVersions(signal:AbortSignal):Promise<ModelVersions> {
  const response=await fetch('/api/v1/admin/model-versions',{credentials:'same-origin',cache:'no-store',signal});
  if (!response.ok) throw new AuthError(response.status);
  try { return parseModelVersions(await response.json()); } catch { throw new AuthError(503); }
}
