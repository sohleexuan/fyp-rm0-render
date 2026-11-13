import {notifySessionCleared} from './admin';

export type Task='wdl'|'ou'|'goals';
export type EvaluationQuery={task:Task|null;pipeline_id:string|null;from:string|null;to:string|null};
export type Pipeline={pipeline_id:string;task:Task;model_id:string|null;artifact_sha256:string|null;processing:string|null;source:string|null;feature_configuration_version:string|null;feature_order_sha256:string};
export type EvaluationGroup={task:Task;pipeline:Pipeline;eligible_matches:number;candidate_records:number;excluded_records:number;excluded_matches:number;
  exclusion_reasons:Record<string,number>;metrics:Record<string,number|null>;empty_reason:'NO_ELIGIBLE_COMPLETED_MATCHES'|null;
  period:{from:string|null;to:string|null;basis:'prediction_generation_completed_utc';end_inclusive:true;observed_generation_from_utc:string|null;observed_generation_to_utc:string|null};
  metric_rules_version:string;computed_at_utc:string;samples:{record_id:string;provider_match_id:number;generated_at_utc:string;saved_at_utc:string;input_snapshot_sha256:string;prediction_content_sha256:string;result_id:string}[]};
export type Evaluation={schema_version:'saved-forecast-evaluation-v1';cohort:'saved_prospective_forecasts'|'synthetic_test_only';mode:'development_preview';publishable:false;predictions_available:false;
  has_eligible_samples:boolean;empty_reason:'NO_ELIGIBLE_COMPLETED_MATCHES'|null;
  computed_at_utc:string;filters:EvaluationQuery;period_basis:'prediction_generation_completed_utc';groups:EvaluationGroup[];pipeline_options:Pipeline[];
  rules:Record<string,string>;exclusion_definitions:Record<string,string>;selection_rule:string;exclusion_count_basis:string;retrospective_included:false};
const TASKS=['wdl','ou','goals'],SHA=/^[a-f0-9]{64}$/,UUID=/^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i;
const METRICS={wdl:['accuracy','macro_f1','f1_H','f1_D','f1_A','log_loss','brier'],ou:['accuracy','log_loss','brier'],goals:['home_mae','away_mae','overall_mae']};
const GOAL_DISTRIBUTION_METRICS=['home_rmse','away_rmse','home_poisson_deviance','away_poisson_deviance','mean_poisson_deviance','joint_nll'];
const PROBABILITY_SUM_TOLERANCE=1e-6; // NFR6, matching forecast_metrics.py.
const METRIC_ROUNDING_TOLERANCE=16*Number.EPSILON;
function metricUpperBound(name:string,task:Task){
  // With p in [0,1] and sum <= 1+epsilon, unnormalized WDL Brier
  // can reach 2+epsilon^2. Permit that value plus arithmetic roundoff;
  // preserve the received metric rather than clamping it to the ideal bound.
  if(name==='brier')return (task==='wdl'?2+PROBABILITY_SUM_TOLERANCE**2:1)+METRIC_ROUNDING_TOLERANCE;
  return ['accuracy','macro_f1','f1_H','f1_D','f1_A'].includes(name)?1+METRIC_ROUNDING_TOLERANCE:Infinity;
}
function ensure(v:unknown):asserts v{if(!v)throw new Error('Forecast evaluation response could not be verified.');}
function object(v:unknown){ensure(v&&typeof v==='object'&&!Array.isArray(v));return v as Record<string,unknown>;}
function integer(v:unknown):asserts v is number{ensure(Number.isSafeInteger(v)&&(v as number)>=0);}
function instant(v:unknown):asserts v is string{ensure(typeof v==='string'&&Number.isFinite(Date.parse(v)));}
function pipeline(v:unknown){const p=object(v);ensure(TASKS.includes(p.task as string)&&typeof p.pipeline_id==='string'&&SHA.test(p.pipeline_id)&&typeof p.feature_order_sha256==='string'&&SHA.test(p.feature_order_sha256));
  for(const k of ['model_id','processing','source','feature_configuration_version'])ensure(p[k]===null||typeof p[k]==='string');ensure(p.artifact_sha256===null||typeof p.artifact_sha256==='string'&&SHA.test(p.artifact_sha256));return p;}
export function parseEvaluation(value:unknown,query:EvaluationQuery,allowSyntheticTest=false):Evaluation{
  const d=object(value);ensure(d.schema_version==='saved-forecast-evaluation-v1'&&d.mode==='development_preview'&&d.publishable===false&&d.predictions_available===false&&d.retrospective_included===false
    &&(d.cohort==='saved_prospective_forecasts'||allowSyntheticTest&&d.cohort==='synthetic_test_only')&&d.period_basis==='prediction_generation_completed_utc');instant(d.computed_at_utc);
  const f=object(d.filters);for(const key of ['task','pipeline_id','from','to'] as const)ensure(f[key]===query[key]);
  ensure(Array.isArray(d.groups)&&Array.isArray(d.pipeline_options));const ids=new Set<string>();
  for(const raw of d.pipeline_options){const p=pipeline(raw);ensure(!ids.has(p.pipeline_id as string));ids.add(p.pipeline_id as string);}
  const definitions=object(d.exclusion_definitions);for(const v of Object.values(definitions))ensure(typeof v==='string');
  const rules=object(d.rules);ensure(['saved-forecast-metrics-v1','saved-forecast-metrics-v1.1','saved-forecast-metrics-v1.2'].includes(rules.version as string));for(const v of Object.values(rules))ensure(typeof v==='string');
  ensure(typeof d.selection_rule==='string'&&typeof d.exclusion_count_basis==='string');
  const seen=new Set();
  for(const raw of d.groups){
    const g=object(raw),p=pipeline(g.pipeline);ensure(g.task===p.task&&ids.has(p.pipeline_id as string)&&!seen.has(p.pipeline_id)&&(!query.task||query.task===g.task)&&(!query.pipeline_id||query.pipeline_id===p.pipeline_id));seen.add(p.pipeline_id);
    for(const k of ['eligible_matches','candidate_records','excluded_records','excluded_matches'])integer(g[k]);
    ensure((g.candidate_records as number)===(g.eligible_matches as number)+(g.excluded_records as number)&&(g.excluded_matches as number)<=(g.excluded_records as number));
    const reasons=object(g.exclusion_reasons);for(const [code,count] of Object.entries(reasons)){integer(count);ensure(count>0&&count<=(g.excluded_records as number)&&typeof definitions[code]==='string');}
    const names=[...METRICS[g.task as Task],...(g.task==='goals'&&rules.version==='saved-forecast-metrics-v1.2'?GOAL_DISTRIBUTION_METRICS:[])];
    const m=object(g.metrics);ensure(Object.keys(m).length===names.length);
    for(const name of names){const v=m[name];ensure(g.eligible_matches===0?v===null:typeof v==='number'&&Number.isFinite(v)&&v>=0);if(typeof v==='number')ensure(v<=metricUpperBound(name,g.task as Task));}
    ensure(g.empty_reason===(g.eligible_matches===0?'NO_ELIGIBLE_COMPLETED_MATCHES':null)&&g.metric_rules_version===rules.version&&g.computed_at_utc===d.computed_at_utc);
    const period=object(g.period);ensure(period.from===query.from&&period.to===query.to&&period.basis===d.period_basis&&period.end_inclusive===true);
    for(const k of ['observed_generation_from_utc','observed_generation_to_utc']){if(g.eligible_matches===0)ensure(period[k]===null);else instant(period[k]);}
    ensure(Array.isArray(g.samples)&&g.samples.length===g.eligible_matches);const matches=new Set();
    for(const raw of g.samples){const s=object(raw);ensure(typeof s.record_id==='string'&&UUID.test(s.record_id)&&typeof s.result_id==='string'&&UUID.test(s.result_id)&&Number.isSafeInteger(s.provider_match_id)&&!matches.has(s.provider_match_id));matches.add(s.provider_match_id);
      instant(s.generated_at_utc);instant(s.saved_at_utc);ensure(Date.parse(s.generated_at_utc)<=Date.parse(s.saved_at_utc));
      for(const k of ['input_snapshot_sha256','prediction_content_sha256'])ensure(typeof s[k]==='string'&&SHA.test(s[k] as string));}
  }
  const populated=(d.groups as EvaluationGroup[]).some(g=>g.eligible_matches>0);
  ensure(d.has_eligible_samples===populated&&d.empty_reason===(populated?null:'NO_ELIGIBLE_COMPLETED_MATCHES'));
  return d as unknown as Evaluation;
}
export async function getEvaluation(query:EvaluationQuery,signal:AbortSignal){
  const p=new URLSearchParams();if(query.task)p.set('task',query.task);if(query.pipeline_id)p.set('pipeline_id',query.pipeline_id);if(query.from)p.set('date_from',query.from);if(query.to)p.set('date_to',query.to);
  const response=await fetch(`/api/v1/forecast-evaluation?${p}`,{signal,cache:'no-store',credentials:'same-origin'});
  if(!response.ok){if(response.status===401)notifySessionCleared();throw new Error(response.status===401?'Administrator session ended. Please sign in again.':response.status===403?'Administrator access is required.':response.status===400?'Choose a valid evaluation period and pipeline.':'Forecast evaluation is disabled or could not be read.');}
  return parseEvaluation(await response.json(),query);
}
