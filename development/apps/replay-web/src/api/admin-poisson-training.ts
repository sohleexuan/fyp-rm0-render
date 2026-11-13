import {CS_FEATURES} from './poisson-explanation';
import {TRAINING_REASONS,trainingRequest} from './admin-wdl-training';
import type {TrainingJob} from './admin-wdl-training';
import {parseExecutionSources} from './training-execution-sources';
import type {ExecutionSources} from './training-execution-sources';
const REASONS:Record<string,string>={...TRAINING_REASONS,
  TRAINING_DISABLED:'Poisson training is disabled by default.',
  TRAINING_CONFIGURATION_UNSUPPORTED:'The plan does not match the selected Poisson CS raw configuration, targets or feature order.',
  POISSON_TRAINING_FAILED:'The Poisson fit did not return two eligible fitted goal models.',
  POISSON_MODEL_ASSOCIATION_INVALID:'The home/away goal pipelines or training-only preprocessing could not be verified.',
};
export const poissonTrainingReason=(code:string|null)=>code?REASONS[code]??'The training operation could not be confirmed.':'';
export type PoissonPlan={plan_id:string;dataset_snapshot_id:string;configuration_id:string;task:'goals';processing:'raw';selected_model_id:'poisson_goals_CS_raw';
  evidence_kind:string;feature_names:string[];input_hashes?:Record<string,string>;target_columns:string[];counts:{train:3040;validation_selection:184};configuration_sha256:string;feature_configuration_sha256:string;
  planned_stages:string[];execution_sources:ExecutionSources|null};
type Component={component_id:string;target:string;selector:string[];output:string;unit:'goals per match'};
type Binding={processing:'raw';calibration:'none';parent_artifact_sha256:string;components:Component[]};
export type GoalMetrics={home_mae:number;away_mae:number;home_rmse:number;away_rmse:number;home_poisson_deviance:number;away_poisson_deviance:number;mean_poisson_deviance:number;joint_nll:number};
type Outputs={artifact_id:string;artifact_sha256:string;evaluation_id:string;evaluation_sha256:string;qualification:'awaiting_review';integration_blockers:string[];processing:'raw';
  model_binding:Binding;metrics:GoalMetrics;observed:{estimator_fits:2;preprocessing_fit_rows:{home_goals:3040;away_goals:3040};selection_rows:184;calibrated:false}};
export type PoissonJob=Omit<TrainingJob,'plan'|'counts'|'outputs'>&{plan:PoissonPlan;counts:{train:number|null;validation_selection:number|null};outputs:Outputs|null};
export type PoissonTrainingStatus={enabled:boolean;execution_authorized:boolean;plan:PoissonPlan;plan_sha256:string;blocking_reasons:string[];jobs:PoissonJob[];history_limit:16;admission_scope:'shared_wdl_ou_poisson_store_v1'};
const TARGETS=['home_goals','away_goals'];
function ensure(v:unknown):asserts v{if(!v)throw new Error('Poisson training metadata is unverified.');}
function obj(v:unknown):Record<string,unknown>{ensure(v!==null&&typeof v==='object'&&!Array.isArray(v));return v as Record<string,unknown>;}
const id=(v:unknown):v is string=>typeof v==='string'&&/^[A-Za-z0-9_-]{1,200}$/.test(v);
const sha=(v:unknown):v is string=>typeof v==='string'&&/^[a-f0-9]{64}$/.test(v);
const uuid=(v:unknown):v is string=>typeof v==='string'&&/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(v);
const same=(a:unknown,b:unknown)=>JSON.stringify(a)===JSON.stringify(b);
const finite=(v:unknown):v is number=>typeof v==='number'&&Number.isFinite(v);
function time(v:unknown){if(typeof v!=='string')return false;const m=/^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.\d{1,6})?(?:Z|\+00:00)$/.exec(v);const n=m?Date.parse(m[1]+'Z'):NaN;return !!m&&Number.isFinite(n)&&new Date(n).toISOString().slice(0,19)===m[1];}
function reasons(v:unknown):string[]{ensure(Array.isArray(v)&&v.length<=24&&v.every(r=>typeof r==='string'&&Object.hasOwn(REASONS,r)));return v;}
function plan(raw:unknown):PoissonPlan{
  const p=obj(raw),c=obj(p.counts),candidate=obj(p.candidate),params=obj(candidate.parameters);
  ensure(id(p.plan_id)&&id(p.dataset_snapshot_id)&&id(p.configuration_id)&&p.task==='goals'&&p.processing==='raw'&&p.selected_model_id==='poisson_goals_CS_raw');
  ensure(candidate.id==='poisson_goals_CS'&&candidate.task==='goals'&&candidate.family==='poisson'&&candidate.feature_set==='CS'&&candidate.feature_count===25);
  ensure(Object.keys(params).length===5&&params.alpha===1&&params.fit_intercept===true&&params.max_iter===2000&&params.solver==='lbfgs'&&params.tol===1e-8);
  ensure(['synthetic_test','authorized_training_inputs','retained_plan_unqualified'].includes(p.evidence_kind as string)&&same(p.feature_names,CS_FEATURES)&&same(p.target_columns,TARGETS));
  for(const k of ['configuration_sha256','selection_sha256','feature_configuration_sha256','split_source_sha256','selected_artifact_sha256'])ensure(sha(p[k]));
  ensure(c.train===3040&&c.validation_selection===184&&Object.keys(c).length===2&&p.limit_seconds===120&&p.evaluation_season==='2023/24'&&p.evaluation_min_date==='2024-01-01');
  ensure(same(p.train_seasons,Array.from({length:8},(_,i)=>`${2015+i}/${String(2016+i).slice(-2)}`))&&same(p.planned_stages,['fit_home_away_train','assess_raw_goals_selection']));
  if(p.input_hashes!==undefined){const inputs=obj(p.input_hashes);ensure(Object.entries(inputs).every(([k,v])=>['train','validation_selection','lineage'].includes(k)&&sha(v)));}
  return {...p,execution_sources:parseExecutionSources(p,'goals')} as unknown as PoissonPlan;
}
function metrics(raw:unknown):GoalMetrics{
  const m=obj(raw),keys=['home_mae','away_mae','home_rmse','away_rmse','home_poisson_deviance','away_poisson_deviance','mean_poisson_deviance','joint_nll'];
  ensure(Object.keys(m).length===keys.length);for(const k of keys)ensure(finite(m[k])&&m[k]>=0);
  ensure(m.mean_poisson_deviance===((m.home_poisson_deviance as number)+(m.away_poisson_deviance as number))/2);return m as unknown as GoalMetrics;
}
function job(raw:unknown):PoissonJob{
  const j=obj(raw);ensure(uuid(j.job_id)&&uuid(j.request_id)&&['queued','running','succeeded','failed','interrupted'].includes(j.state as string)&&sha(j.plan_sha256));
  ensure(j.reason_code===null||typeof j.reason_code==='string'&&Object.hasOwn(REASONS,j.reason_code));
  ensure(typeof j.administrator==='string'&&j.administrator.length>0&&j.administrator.length<=128&&Array.from(j.administrator).every(c=>c.charCodeAt(0)>=32));
  ensure(time(j.created_at_utc));for(const k of ['started_at_utc','completed_at_utc','termination_requested_at_utc'])ensure(j[k]===null||time(j[k]));
  ensure(j.duration_seconds===null||finite(j.duration_seconds)&&j.duration_seconds>=0);ensure(typeof j.cleanup_confirmed==='boolean'&&id(j.stage)&&j.progress_percent===null);
  const p=plan(j.plan),counts=obj(j.counts);for(const k of ['train','validation_selection'])ensure(counts[k]===null||finite(counts[k])&&Number.isInteger(counts[k])&&counts[k]>=0);
  let output:Outputs|null=null;
  if(j.outputs!==null){
    const o=obj(j.outputs),b=obj(o.model_binding),v=obj(o.observed),inputs=obj(obj(j.plan).input_hashes);
    ensure(o.artifact_id===`training-${j.job_id}-goals`&&o.evaluation_id===`training-${j.job_id}-evaluation`&&sha(o.artifact_sha256)&&sha(o.evaluation_sha256)&&o.processing==='raw'&&o.qualification==='awaiting_review');
    ensure(b.processing==='raw'&&b.calibration==='none'&&b.parent_artifact_sha256===o.artifact_sha256&&b.configuration_sha256===p.configuration_sha256&&same(b.feature_names,p.feature_names)&&b.fit_partition==='train'&&b.fit_input_sha256===inputs.train);
    ensure(Array.isArray(b.components)&&b.components.length===2);
    const components=b.components;TARGETS.forEach((t,i)=>{const c=obj(components[i]);ensure(c.component_id===`training-${j.job_id}-${t}`&&c.target===t&&same(c.selector,['models',t])&&c.output===`expected_${t}`&&c.unit==='goals per match');});
    const rows=obj(v.preprocessing_fit_rows);ensure(v.estimator_fits===2&&rows.home_goals===3040&&rows.away_goals===3040&&v.selection_rows===184&&v.calibrated===false&&same(v.assessed_variants,['raw']));
    metrics(o.metrics);reasons(o.integration_blockers);output=o as unknown as Outputs;
  }
  ensure(j.state!=='succeeded'||output!==null&&j.cleanup_confirmed===true&&j.completed_at_utc!==null);ensure(j.state==='succeeded'||output===null);
  return {...j,plan:p,outputs:output} as unknown as PoissonJob;
}
export function parsePoissonTraining(raw:unknown):PoissonTrainingStatus{
  const d=obj(raw);ensure(d.schema_version==='goals-controlled-training-v1'&&d.admission_scope==='shared_wdl_ou_poisson_store_v1'&&typeof d.enabled==='boolean'&&typeof d.execution_authorized==='boolean'&&sha(d.plan_sha256)&&d.history_limit===16);
  ensure(d.predictions_available===false&&d.strict_snapshot_passed===false&&d.publishable===false&&Array.isArray(d.jobs)&&d.jobs.length<=16);
  const jobs=d.jobs.map(job);ensure(new Set(jobs.map(j=>j.job_id)).size===jobs.length);
  return {enabled:d.enabled,execution_authorized:d.execution_authorized,plan:plan(d.plan),plan_sha256:d.plan_sha256,blocking_reasons:reasons(d.blocking_reasons),jobs,history_limit:16,admission_scope:'shared_wdl_ou_poisson_store_v1'};
}
const URL='/api/v1/admin/poisson-training';
const request=(path:string,signal:AbortSignal,body?:unknown)=>trainingRequest(path,signal,body,REASONS);
export async function fetchPoissonTraining(signal:AbortSignal){return parsePoissonTraining(await request(URL,signal));}
export async function startPoissonTraining(data:PoissonTrainingStatus,requestId:string,signal:AbortSignal){
  const p=data.plan,d=await request(URL+'/jobs',signal,{plan_id:p.plan_id,dataset_snapshot_id:p.dataset_snapshot_id,configuration_id:p.configuration_id,plan_sha256:data.plan_sha256,request_id:requestId});
  ensure(d.accepted===true&&typeof d.reused==='boolean');const j=job(d.job);ensure(j.request_id===requestId&&j.plan_sha256===data.plan_sha256);return j;
}
export async function interruptPoissonTraining(jobId:string,signal:AbortSignal){
  ensure(uuid(jobId));const d=await request(`${URL}/jobs/${jobId}/interrupt`,signal,{});ensure(d.termination_requested===true&&typeof d.cleanup_confirmed==='boolean');
  const j=job(d.job);ensure(j.job_id===jobId&&j.cleanup_confirmed===d.cleanup_confirmed);return j;
}
