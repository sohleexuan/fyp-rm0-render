import {CORE_FEATURES} from './contracts';
import {TRAINING_REASONS,trainingRequest} from './admin-wdl-training';
import type {TrainingJob} from './admin-wdl-training';
import {parseExecutionSources} from './training-execution-sources';
import type {ExecutionSources} from './training-execution-sources';
const REASONS:Record<string,string>={...TRAINING_REASONS,
  TRAINING_DISABLED:'O/U training and sigmoid calibration are disabled by default.',
  TRAINING_CONFIGURATION_UNSUPPORTED:'The plan does not match the selected O/U base and sigmoid configuration.',
  TRAINING_INPUT_AUTHORIZATION_MISSING:'Authorized training, calibration and validation-selection input evidence is missing.',
  OU_TRAIN_CALIBRATION_SELECTION_MISSING:'Separate pinned training, calibration and validation-selection artifacts are missing. Mixed datasets are not a fallback.',
  OU_CALIBRATION_EVIDENCE_MISSING:'The frozen sigmoid calibration source evidence is missing.',
  OU_TRAINING_FAILED:'The O/U base training function did not return an eligible fitted candidate.',
  OU_CALIBRATION_UNAVAILABLE:'Sigmoid fitting did not return the required calibration evidence.',
  OU_CALIBRATION_BASE_MISMATCH:'The fitted sigmoid, base pipeline or class mapping could not be bound together.',
};
export const ouTrainingReason=(code:string|null)=>code?REASONS[code]??'The training operation could not be confirmed.':'';
export type OuPlan={plan_id:string;dataset_snapshot_id:string;configuration_id:string;task:'ou';processing:'sigmoid';selected_model_id:'lr_ou_C_sigmoid';base_model_id:'lr_ou_C_raw';
  evidence_kind:string;feature_names:string[];input_hashes?:Record<string,string>;counts:{train:3040;validation_calibration:196;validation_selection:184};
  configuration_sha256:string;selection_sha256:string;feature_configuration_sha256:string;split_source_sha256:string;calibration_sha256:string;calibration_source_sha256:string;
  train_seasons:string[];evaluation_season:'2023/24';evaluation_min_date:'2024-01-01';calibration_max_date_exclusive:'2024-01-01';planned_stages:string[];limit_seconds:120;execution_sources:ExecutionSources|null};
type Metrics={accuracy:number;f1:number;log_loss:number;brier:number;roc_auc:number|null;roc_auc_reason:string|null};
type Binding={method:'sigmoid';base_component_id:string;component_id:string;parent_artifact_sha256:string;configuration_sha256:string;fit_input_sha256:string};
type Outputs={artifact_id:string;artifact_sha256:string;evaluation_id:string;evaluation_sha256:string;qualification:'awaiting_review';integration_blockers:string[];processing:'sigmoid';
  calibration_binding:Binding;assessments:{raw:Metrics;sigmoid:Metrics;comparison:{raw_minus_sigmoid_log_loss:number;selection_changed:false}};
  observed:{base_fits:1;preprocessing_fit_rows:3040;calibration_fit_rows:196;selection_rows:184;calibrated:true;base_unchanged:true;assessed_variants:string[];base_state_hash:string}};
export type OuJob=Omit<TrainingJob,'plan'|'counts'|'outputs'>&{plan:OuPlan;counts:{train:number|null;validation_calibration:number|null;validation_selection:number|null};outputs:Outputs|null};
export type OuTrainingStatus={enabled:boolean;execution_authorized:boolean;plan:OuPlan;plan_sha256:string;blocking_reasons:string[];jobs:OuJob[];history_limit:16;admission_scope:'shared_wdl_ou_store_v1'};
function ensure(v:unknown):asserts v{if(!v)throw new Error('O/U training metadata is unverified.');}
function obj(v:unknown):Record<string,unknown>{ensure(v!==null&&typeof v==='object'&&!Array.isArray(v));return v as Record<string,unknown>;}
const id=(v:unknown):v is string=>typeof v==='string'&&/^[A-Za-z0-9_-]{1,200}$/.test(v);
const sha=(v:unknown):v is string=>typeof v==='string'&&/^[a-f0-9]{64}$/.test(v);
const uuid=(v:unknown):v is string=>typeof v==='string'&&/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(v);
const same=(a:unknown,b:unknown)=>JSON.stringify(a)===JSON.stringify(b);
const finite=(v:unknown):v is number=>typeof v==='number'&&Number.isFinite(v);
function time(v:unknown){if(typeof v!=='string')return false;const m=/^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.\d{1,6})?(?:Z|\+00:00)$/.exec(v);const n=m?Date.parse(m[1]+'Z'):NaN;return !!m&&Number.isFinite(n)&&new Date(n).toISOString().slice(0,19)===m[1];}
function reasons(v:unknown):string[]{ensure(Array.isArray(v)&&v.length<=24&&v.every(r=>typeof r==='string'&&Object.hasOwn(REASONS,r)));return v;}
function plan(raw:unknown):OuPlan{
  const p=obj(raw),c=obj(p.counts),cal=obj(p.calibration);
  ensure(id(p.plan_id)&&id(p.dataset_snapshot_id)&&id(p.configuration_id)&&p.task==='ou'&&p.processing==='sigmoid'&&p.selected_model_id==='lr_ou_C_sigmoid'&&p.base_model_id==='lr_ou_C_raw');
  ensure(['synthetic_test','authorized_training_inputs','retained_plan_unqualified'].includes(p.evidence_kind as string)&&same(p.feature_names,CORE_FEATURES));
  for(const k of ['configuration_sha256','selection_sha256','feature_configuration_sha256','split_source_sha256','calibration_sha256','calibration_source_sha256'])ensure(sha(p[k]));
  ensure(c.train===3040&&c.validation_calibration===196&&c.validation_selection===184&&p.limit_seconds===120&&p.evaluation_season==='2023/24'&&p.evaluation_min_date==='2024-01-01'&&p.calibration_max_date_exclusive==='2024-01-01');
  ensure(same(p.train_seasons,Array.from({length:8},(_,i)=>`${2015+i}/${String(2016+i).slice(-2)}`))&&same(p.planned_stages,['fit_base_train','fit_sigmoid_calibration','assess_raw_selection','assess_sigmoid_selection']));
  ensure(cal.method==='sigmoid'&&cal.frozen_base===true&&cal.ensemble===false&&cal.n_jobs===1&&cal.minimum_class_count===30&&cal.base_component_id==='lr_ou_C_raw'&&cal.component_id==='lr_ou_C_sigmoid'&&cal.fit_partition==='validation_calibration');
  ensure(p.target_column==='over_2_5'&&Array.isArray(p.class_mapping)&&p.class_mapping.length===2);
  for(const [i,label] of ['Under','Over'].entries()){const m=obj(p.class_mapping[i]);ensure(m.encoded===i&&m.label===label);}
  if(p.input_hashes!==undefined){const inputs=obj(p.input_hashes);ensure(Object.entries(inputs).every(([k,v])=>['train','validation_selection','lineage','validation_calibration'].includes(k)&&sha(v)));}
  return {...p,execution_sources:parseExecutionSources(p,'ou')} as unknown as OuPlan;
}
function metrics(raw:unknown):Metrics{
  const m=obj(raw);for(const k of ['accuracy','f1','log_loss','brier'])ensure(finite(m[k])&&m[k]>=0&&(k==='log_loss'||m[k]<=1));
  ensure(m.roc_auc===null?m.roc_auc_reason==='Both classes required':finite(m.roc_auc)&&m.roc_auc>=0&&m.roc_auc<=1&&m.roc_auc_reason===null);return m as unknown as Metrics;
}
function job(raw:unknown):OuJob{
  const j=obj(raw);ensure(uuid(j.job_id)&&uuid(j.request_id)&&['queued','running','succeeded','failed','interrupted'].includes(j.state as string)&&sha(j.plan_sha256));
  ensure(j.reason_code===null||typeof j.reason_code==='string'&&Object.hasOwn(REASONS,j.reason_code));
  ensure(typeof j.administrator==='string'&&j.administrator.length>0&&j.administrator.length<=128&&Array.from(j.administrator).every(c=>c.charCodeAt(0)>=32));
  ensure(time(j.created_at_utc));for(const k of ['started_at_utc','completed_at_utc','termination_requested_at_utc'])ensure(j[k]===null||time(j[k]));
  ensure(j.duration_seconds===null||finite(j.duration_seconds)&&j.duration_seconds>=0);ensure(typeof j.cleanup_confirmed==='boolean'&&id(j.stage)&&j.progress_percent===null);
  const p=plan(j.plan),counts=obj(j.counts);for(const k of ['train','validation_calibration','validation_selection'])ensure(counts[k]===null||finite(counts[k])&&Number.isInteger(counts[k])&&counts[k]>=0);
  let output:Outputs|null=null;
  if(j.outputs!==null){
    const o=obj(j.outputs),b=obj(o.calibration_binding),a=obj(o.assessments),comparison=obj(a.comparison),observed=obj(o.observed);
    ensure(o.artifact_id===`training-${j.job_id}-ou`&&o.evaluation_id===`training-${j.job_id}-evaluation`&&sha(o.artifact_sha256)&&sha(o.evaluation_sha256)&&o.processing==='sigmoid'&&o.qualification==='awaiting_review');
    ensure(b.method==='sigmoid'&&b.base_component_id===`training-${j.job_id}-ou-raw`&&b.component_id===`training-${j.job_id}-ou-sigmoid`&&b.parent_artifact_sha256===o.artifact_sha256&&b.configuration_sha256===p.calibration_sha256);
    const inputs=obj(obj(j.plan).input_hashes);ensure(b.fit_input_sha256===inputs.validation_calibration&&b.fit_partition==='validation_calibration'&&b.frozen_base===true&&same(b.classes,[0,1])&&same(b.base_selector,['base_pipeline'])&&same(b.calibrated_selector,['model']));
    const rawMetrics=metrics(a.raw),sigmoid=metrics(a.sigmoid);
    ensure(comparison.scope==='validation_selection'&&comparison.same_cohort===true&&comparison.rows===184&&comparison.cohort_input_sha256===inputs.validation_selection&&comparison.selection_changed===false&&comparison.raw_minus_sigmoid_log_loss===rawMetrics.log_loss-sigmoid.log_loss);
    ensure(observed.base_fits===1&&observed.preprocessing_fit_rows===3040&&observed.calibration_fit_rows===196&&observed.selection_rows===184&&observed.calibrated===true&&observed.base_unchanged===true&&same(observed.assessed_variants,['raw','sigmoid']));
    ensure(typeof observed.base_state_hash==='string'&&/^[a-f0-9]{32}$/.test(observed.base_state_hash)&&observed.base_state_hash_method==='joblib.hash/md5');
    const cc=obj(observed.calibration_class_counts);ensure(finite(cc['0'])&&Number.isInteger(cc['0'])&&cc['0']>=30&&finite(cc['1'])&&Number.isInteger(cc['1'])&&cc['1']>=30&&cc['0']+cc['1']===196);
    reasons(o.integration_blockers);output=o as unknown as Outputs;
  }
  ensure(j.state!=='succeeded'||output!==null&&j.cleanup_confirmed===true&&j.completed_at_utc!==null);ensure(j.state==='succeeded'||output===null);
  return {...j,plan:p,outputs:output} as unknown as OuJob;
}
export function parseOuTraining(raw:unknown):OuTrainingStatus{
  const d=obj(raw);ensure(d.schema_version==='ou-controlled-training-v1'&&d.admission_scope==='shared_wdl_ou_store_v1'&&typeof d.enabled==='boolean'&&typeof d.execution_authorized==='boolean'&&sha(d.plan_sha256)&&d.history_limit===16);
  ensure(d.predictions_available===false&&d.strict_snapshot_passed===false&&d.publishable===false&&Array.isArray(d.jobs)&&d.jobs.length<=16);
  const jobs=d.jobs.map(job);ensure(new Set(jobs.map(j=>j.job_id)).size===jobs.length);
  return {enabled:d.enabled,execution_authorized:d.execution_authorized,plan:plan(d.plan),plan_sha256:d.plan_sha256,blocking_reasons:reasons(d.blocking_reasons),jobs,history_limit:16,admission_scope:'shared_wdl_ou_store_v1'};
}
const URL='/api/v1/admin/ou-training';
const request=(path:string,signal:AbortSignal,body?:unknown)=>trainingRequest(path,signal,body,REASONS);
export async function fetchOuTraining(signal:AbortSignal){return parseOuTraining(await request(URL,signal));}
export async function startOuTraining(data:OuTrainingStatus,requestId:string,signal:AbortSignal){
  const p=data.plan,d=await request(URL+'/jobs',signal,{plan_id:p.plan_id,dataset_snapshot_id:p.dataset_snapshot_id,configuration_id:p.configuration_id,plan_sha256:data.plan_sha256,request_id:requestId});
  ensure(d.accepted===true&&typeof d.reused==='boolean');const j=job(d.job);ensure(j.request_id===requestId&&j.plan_sha256===data.plan_sha256);return j;
}
export async function interruptOuTraining(jobId:string,signal:AbortSignal){
  ensure(uuid(jobId));const d=await request(`${URL}/jobs/${jobId}/interrupt`,signal,{});ensure(d.termination_requested===true&&typeof d.cleanup_confirmed==='boolean');
  const j=job(d.job);ensure(j.job_id===jobId&&j.cleanup_confirmed===d.cleanup_confirmed);return j;
}
