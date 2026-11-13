import {AuthError} from './admin';
import {parseExecutionSources,SOURCE_REASONS} from './training-execution-sources';
import type {ExecutionSources} from './training-execution-sources';
export const TRAINING_REASONS:Record<string,string>={
  ...SOURCE_REASONS,
  TRAINING_DISABLED:'WDL training is disabled by default.',TRAINING_EXECUTION_NOT_AUTHORIZED:'Training execution is not authorized.',
  TRAINING_STORE_NOT_CONFIGURED:'No training job store is configured.',TRAINING_RUNNER_UNAVAILABLE:'No authorized training process is configured.',
  TRAINING_INPUT_AUTHORIZATION_MISSING:'Authorized train-only and validation-only input evidence is missing.',
  TRAIN_VALIDATION_SUBSETS_MISSING:'Separate pinned training and validation-selection artifacts are unavailable. Mixed datasets are not a fallback.',
  TRAINING_SOURCE_PINS_MISSING:'Relevant source identities are missing.',TRAINING_CONFIGURATION_UNSUPPORTED:'The plan does not match the selected raw WDL configuration.',
  TRAINING_PLAN_UNVERIFIED:'The plan configuration or feature identities cannot be verified.',CHRONOLOGICAL_POLICY_MISMATCH:'The frozen chronological boundaries do not match.',
  TRAINING_BUSY:'One training job is active. No additional job is queued.',TRAINING_CLEANUP_UNCONFIRMED:'Worker termination or cleanup is unconfirmed. Further execution is blocked.',
  TRAINING_METADATA_BUSY:'Job state could not be retained because metadata storage remained busy. Success was not confirmed.',
  TRAINING_PLAN_CHANGED:'The server plan or input identity changed. Read the plan again.',TRAINING_REQUEST_CONFLICT:'This request identifier belongs to different inputs.',
  TRAINING_INPUT_OR_SOURCE_CHANGED:'An input or source file is missing or no longer matches its pinned hash.',TRAINING_SUBSET_LINEAGE_INVALID:'Subset lineage, identity or chronological checks failed.',
  TRAINING_PERSISTENCE_FAILED:'Job retention failed. No successful completion was confirmed.',TRAINING_STAGING_FAILED:'The job could not prepare its own staging directory.',
  TRAINING_STORE_UNAVAILABLE:'Retained job metadata could not be verified.',TRAINING_EXECUTION_FAILED:'The training worker failed; no usable output was confirmed.',
  TRAINING_TIMEOUT:'The bounded training execution timed out.',TRAINING_PROCESS_INTERRUPTED_RESTART:'The prior process ended without retained completion; work was not rerun.',
  TRAINING_INTERRUPTED:'The job was interrupted.',TRAINING_OUTPUT_INVALID:'Output hashes or evaluation associations could not be verified.',
  TRAINING_HISTORY_LIMIT:'The bounded retained job history is full.',TRAINING_JOB_NOT_HELD:'This process does not hold the requested worker.',
  WDL_TRAINING_FAILED:'The WDL training function did not return an eligible fitted candidate.',TRAINING_RUNTIME_MISMATCH:'The required training runtime versions do not match.',
  TRAINING_EVALUATION_INVALID:'The validation result could not be verified.',FR42_NEW_ARTIFACT_BINDING_UNSUPPORTED:'The current FR42 catalogue/loader cannot represent this new artifact. Integration and review remain pending.',
};
export const trainingReason=(code:string|null)=>code?TRAINING_REASONS[code]??'The training operation could not be confirmed.':'';
export class TrainingRequestError extends Error{}
export type TrainingPlan={plan_id:string;dataset_snapshot_id:string;configuration_id:string;selected_model_id:'lr_wdl_C_raw';task:'wdl';processing:'raw';
  evidence_kind:string;feature_names:string[];counts:{train:3040;validation_selection:184};configuration_sha256:string;feature_configuration_sha256:string;
  selection_sha256:string;split_source_sha256:string;limit_seconds:120;train_seasons:string[];evaluation_season:'2023/24';evaluation_min_date:'2024-01-01';execution_sources:ExecutionSources|null};
export type TrainingJob={job_id:string;request_id:string;state:'queued'|'running'|'succeeded'|'failed'|'interrupted';reason_code:string|null;administrator:string;
  created_at_utc:string;started_at_utc:string|null;completed_at_utc:string|null;duration_seconds:number|null;termination_requested_at_utc:string|null;
  cleanup_confirmed:boolean;stage:string;progress_percent:null;plan:TrainingPlan;plan_sha256:string;counts:{train:number|null;validation_selection:number|null};
  outputs:{artifact_id:string;artifact_sha256:string;evaluation_id:string;evaluation_sha256:string;qualification:'awaiting_review';integration_blockers:string[]}|null};
export type TrainingStatus={enabled:boolean;execution_authorized:boolean;plan:TrainingPlan;plan_sha256:string;blocking_reasons:string[];jobs:TrainingJob[];history_limit:16};
function ensure(v:unknown):asserts v{if(!v)throw new Error('Training metadata is unverified.');}
function obj(v:unknown):Record<string,unknown>{ensure(v!==null&&typeof v==='object'&&!Array.isArray(v));return v as Record<string,unknown>;}
const id=(v:unknown):v is string=>typeof v==='string'&&/^[A-Za-z0-9_-]{1,200}$/.test(v);
const sha=(v:unknown):v is string=>typeof v==='string'&&/^[a-f0-9]{64}$/.test(v);
const uuid=(v:unknown):v is string=>typeof v==='string'&&/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(v);
function time(v:unknown){if(typeof v!=='string')return false;const m=/^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.\d{1,6})?(?:Z|\+00:00)$/.exec(v);const n=m?Date.parse(m[1]+'Z'):NaN;return !!m&&Number.isFinite(n)&&new Date(n).toISOString().slice(0,19)===m[1];}
function reasons(v:unknown):string[]{ensure(Array.isArray(v)&&v.length<=24&&v.every(r=>typeof r==='string'&&Object.hasOwn(TRAINING_REASONS,r)));return v;}
function plan(raw:unknown):TrainingPlan{
  const p=obj(raw),c=obj(p.counts);ensure(id(p.plan_id)&&id(p.dataset_snapshot_id)&&id(p.configuration_id)&&p.selected_model_id==='lr_wdl_C_raw'&&p.task==='wdl'&&p.processing==='raw');
  ensure(['synthetic_test','authorized_training_inputs','retained_plan_unqualified'].includes(p.evidence_kind as string));
  ensure(Array.isArray(p.feature_names)&&p.feature_names.length===21&&p.feature_names.every(id)&&new Set(p.feature_names).size===21);
  for(const name of ['configuration_sha256','feature_configuration_sha256','selection_sha256','split_source_sha256'])ensure(sha(p[name]));
  ensure(c.train===3040&&c.validation_selection===184&&p.limit_seconds===120&&p.evaluation_season==='2023/24'&&p.evaluation_min_date==='2024-01-01');
  ensure(JSON.stringify(p.train_seasons)===JSON.stringify(Array.from({length:8},(_,i)=>`${2015+i}/${String(2016+i).slice(-2)}`)));
  return {plan_id:p.plan_id,dataset_snapshot_id:p.dataset_snapshot_id,configuration_id:p.configuration_id,selected_model_id:p.selected_model_id,
    task:'wdl',processing:'raw',evidence_kind:p.evidence_kind,feature_names:p.feature_names,counts:{train:3040,validation_selection:184},
    configuration_sha256:p.configuration_sha256,feature_configuration_sha256:p.feature_configuration_sha256,selection_sha256:p.selection_sha256,
    split_source_sha256:p.split_source_sha256,limit_seconds:120,train_seasons:p.train_seasons,evaluation_season:'2023/24',evaluation_min_date:'2024-01-01',execution_sources:parseExecutionSources(p,'wdl')} as TrainingPlan;
}
function job(raw:unknown):TrainingJob{
  const j=obj(raw);ensure(uuid(j.job_id)&&uuid(j.request_id)&&['queued','running','succeeded','failed','interrupted'].includes(j.state as string)&&sha(j.plan_sha256));
  ensure(j.reason_code===null||typeof j.reason_code==='string'&&Object.hasOwn(TRAINING_REASONS,j.reason_code));
  ensure(typeof j.administrator==='string'&&j.administrator.length>0&&j.administrator.length<=128&&Array.from(j.administrator).every(c=>c.charCodeAt(0)>=32));
  ensure(time(j.created_at_utc));for(const k of ['started_at_utc','completed_at_utc','termination_requested_at_utc'])ensure(j[k]===null||time(j[k]));
  ensure(j.duration_seconds===null||typeof j.duration_seconds==='number'&&Number.isFinite(j.duration_seconds)&&j.duration_seconds>=0);
  ensure(typeof j.cleanup_confirmed==='boolean'&&id(j.stage)&&j.progress_percent===null);
  const counts=obj(j.counts);for(const k of ['train','validation_selection'])ensure(counts[k]===null||typeof counts[k]==='number'&&Number.isInteger(counts[k])&&(counts[k] as number)>=0);
  let outputs:TrainingJob['outputs']=null;
  if(j.outputs!==null){const o=obj(j.outputs);ensure(o.artifact_id===`training-${j.job_id}-wdl`&&o.evaluation_id===`training-${j.job_id}-evaluation`&&sha(o.artifact_sha256)&&sha(o.evaluation_sha256)&&o.qualification==='awaiting_review');outputs={artifact_id:o.artifact_id as string,artifact_sha256:o.artifact_sha256,evaluation_id:o.evaluation_id as string,evaluation_sha256:o.evaluation_sha256,qualification:'awaiting_review',integration_blockers:reasons(o.integration_blockers)};}
  ensure(j.state!=='succeeded'||outputs!==null&&j.cleanup_confirmed===true&&j.completed_at_utc!==null);ensure(j.state==='succeeded'||outputs===null);
  return {job_id:j.job_id,request_id:j.request_id,state:j.state,reason_code:j.reason_code,administrator:j.administrator,
    created_at_utc:j.created_at_utc,started_at_utc:j.started_at_utc,completed_at_utc:j.completed_at_utc,duration_seconds:j.duration_seconds,
    termination_requested_at_utc:j.termination_requested_at_utc,cleanup_confirmed:j.cleanup_confirmed,stage:j.stage,progress_percent:null,
    plan:plan(j.plan),plan_sha256:j.plan_sha256,counts,outputs} as TrainingJob;
}
export function parseTraining(raw:unknown):TrainingStatus{
  const d=obj(raw);ensure(d.schema_version==='wdl-controlled-training-v1'&&typeof d.enabled==='boolean'&&typeof d.execution_authorized==='boolean'&&sha(d.plan_sha256)&&d.history_limit===16);
  ensure(d.predictions_available===false&&d.strict_snapshot_passed===false&&d.publishable===false&&Array.isArray(d.jobs)&&d.jobs.length<=16);
  const jobs=d.jobs.map(job);ensure(new Set(jobs.map(j=>j.job_id)).size===jobs.length);
  return {enabled:d.enabled,execution_authorized:d.execution_authorized,plan:plan(d.plan),plan_sha256:d.plan_sha256,blocking_reasons:reasons(d.blocking_reasons),jobs,history_limit:16};
}
export async function trainingRequest(path:string,signal:AbortSignal,body?:unknown,messages=TRAINING_REASONS){
  const r=await fetch(path,{signal,credentials:'same-origin',cache:'no-store',...(body?{method:'POST',headers:{'Content-Type':'application/json','X-FYP-Admin':'1'},body:JSON.stringify(body)}:{})});
  if(r.status===401||r.status===403)throw new AuthError(r.status);
  const text=await r.text();ensure(text.length<=1000000);const d=obj(JSON.parse(text));
  if(!r.ok)throw new TrainingRequestError(typeof d.error==='string'&&Object.hasOwn(messages,d.error)?messages[d.error]:'The training operation was not confirmed.');
  return d;
}
const request=trainingRequest;
export async function fetchTraining(signal:AbortSignal){return parseTraining(await request('/api/v1/admin/wdl-training',signal));}
export async function startTraining(data:TrainingStatus,requestId:string,signal:AbortSignal){
  const p=data.plan;const d=await request('/api/v1/admin/wdl-training/jobs',signal,{plan_id:p.plan_id,dataset_snapshot_id:p.dataset_snapshot_id,configuration_id:p.configuration_id,plan_sha256:data.plan_sha256,request_id:requestId});
  ensure(d.accepted===true&&typeof d.reused==='boolean');const j=job(d.job);ensure(j.request_id===requestId&&j.plan_sha256===data.plan_sha256);return j;
}
export async function interruptTraining(jobId:string,signal:AbortSignal){
  ensure(uuid(jobId));const d=await request(`/api/v1/admin/wdl-training/jobs/${jobId}/interrupt`,signal,{});
  ensure(d.termination_requested===true&&typeof d.cleanup_confirmed==='boolean');const j=job(d.job);ensure(j.job_id===jobId&&j.cleanup_confirmed===d.cleanup_confirmed);return j;
}
