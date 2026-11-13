import {parseControlledVersion} from './admin-model-control';
import type {Task,Version} from './admin-model-control';
import {trainingRequest,TrainingRequestError} from './admin-wdl-training';
export {TrainingRequestError};
export const HANDOFF_REASONS:Record<string,string>={
  CANDIDATE_HANDOFF_DISABLED:'Candidate handoff is disabled by default.',
  CANDIDATE_HANDOFF_NOT_AUTHORIZED:'The server has not authorized candidate retention.',
  CANDIDATE_STORE_NOT_CONFIGURED:'No candidate catalogue storage is configured.',
  CANDIDATE_JOB_INCOMPLETE:'Only retained successful jobs with confirmed cleanup and complete outputs can be handed off.',
  CANDIDATE_LINEAGE_UNVERIFIED:'Training input/source lineage is missing or unqualified.',
  CANDIDATE_BINDING_INVALID:'The training task, features, processing or retained lineage could not be verified.',
  CANDIDATE_JOB_UNKNOWN:'The job identifier is not server-known.',
  CANDIDATE_JOB_UNVERIFIED:'Retained training metadata could not be verified.',
  CANDIDATE_OUTPUT_MISMATCH:'Output bytes or their task/evaluation/model association changed or do not match.',
  CANDIDATE_HANDOFF_CONFLICT:'This job already has a different immutable candidate binding. No overwrite was made.',
  CANDIDATE_HANDOFF_BUSY:'Another catalogue transaction is in progress. No handoff was queued.',
  CANDIDATE_HISTORY_LIMIT:'The bounded candidate catalogue is full. Existing entries remain retained.',
  CANDIDATE_PERSISTENCE_FAILED:'Candidate retention was not committed. Existing candidates and active bindings remain unchanged.',
  CANDIDATE_STORE_UNAVAILABLE:'The candidate catalogue is unavailable or unverified. No empty fallback is assumed.',
  CANDIDATE_TRAINING_SCOPE_MISMATCH:'Training jobs do not share the expected server store.',
  CANDIDATE_IDENTITY_INVALID:'Administrator identity or retention time could not be verified.',
};
export const handoffReason=(r:string)=>HANDOFF_REASONS[r]??'Candidate retention was not confirmed.';
export type HandoffJob={job_id:string;task:Task;state:string;artifact_id:string|null;evaluation_id:string|null;blocking_reasons:string[]};
export type HandoffEntry={sequence:number;event_sha256:string;previous_revision:string;administrator:string;retained_at_utc:string;version:Version};
export type HandoffStatus={enabled:boolean;authorized:boolean;store_configured:boolean;blocking_reasons:string[];jobs:HandoffJob[];entries:HandoffEntry[];revision:string;history_limit:16};
function ensure(v:unknown):asserts v{if(!v)throw new Error('Candidate handoff metadata is unverified.');}
function obj(v:unknown):Record<string,unknown>{ensure(v!==null&&typeof v==='object'&&!Array.isArray(v));return v as Record<string,unknown>;}
const sha=(v:unknown):v is string=>typeof v==='string'&&/^[a-f0-9]{64}$/.test(v);
const id=(v:unknown):v is string=>typeof v==='string'&&/^[A-Za-z0-9_./-]{1,240}$/.test(v)&&!v.includes('..');
const uuid=(v:unknown):v is string=>typeof v==='string'&&/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(v);
function reasons(v:unknown):string[]{ensure(Array.isArray(v)&&v.length<=16&&v.every(r=>typeof r==='string'&&Object.hasOwn(HANDOFF_REASONS,r)));return v;}
function entry(raw:unknown):HandoffEntry{
  const e=obj(raw),v=parseControlledVersion(e.version);ensure(v.training&&v.review_state==='awaiting_review'&&v.qualification===null&&v.approval===null);
  ensure(typeof e.sequence==='number'&&Number.isInteger(e.sequence)&&e.sequence>0&&e.sequence<=16&&sha(e.event_sha256)&&sha(e.previous_revision));
  ensure(typeof e.administrator==='string'&&e.administrator.length>0&&e.administrator.length<=128&&Array.from(e.administrator).every(c=>c.charCodeAt(0)>=32));
  ensure(typeof e.retained_at_utc==='string'&&/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(e.retained_at_utc)&&Number.isFinite(Date.parse(e.retained_at_utc)));
  return {...e,version:v} as HandoffEntry;
}
export function parseHandoff(raw:unknown):HandoffStatus{
  const d=obj(raw);ensure(d.schema_version==='training-candidate-handoff-v1'&&typeof d.enabled==='boolean'&&typeof d.authorized==='boolean'&&typeof d.store_configured==='boolean'&&sha(d.revision)&&d.history_limit===16);
  ensure(d.predictions_available===false&&d.strict_snapshot_passed===false&&d.publishable===false&&Array.isArray(d.jobs)&&d.jobs.length<=16&&Array.isArray(d.entries)&&d.entries.length<=16);
  const jobs=d.jobs.map(raw=>{const j=obj(raw);ensure(uuid(j.job_id)&&['wdl','ou','goals'].includes(j.task as string)&&['queued','running','succeeded','failed','interrupted'].includes(j.state as string));
    ensure((j.artifact_id===null||id(j.artifact_id))&&(j.evaluation_id===null||id(j.evaluation_id)));const why=reasons(j.blocking_reasons);
    ensure(why.length>0||j.state==='succeeded'&&j.artifact_id!==null&&j.evaluation_id!==null);return {...j,blocking_reasons:why} as HandoffJob;});
  const entries=d.entries.map(entry);ensure(new Set(jobs.map(j=>j.job_id)).size===jobs.length&&new Set(entries.map(e=>e.version.training!.job_id)).size===entries.length);
  if(entries.length)ensure(entries[0].event_sha256===d.revision);
  entries.forEach((e,i)=>{ensure(e.sequence===entries.length-i);if(i+1<entries.length)ensure(e.previous_revision===entries[i+1].event_sha256);});
  return {...d,jobs,entries,blocking_reasons:reasons(d.blocking_reasons)} as HandoffStatus;
}
const URL='/api/v1/admin/candidate-handoff';
export async function fetchHandoff(signal:AbortSignal){return parseHandoff(await trainingRequest(URL,signal,undefined,HANDOFF_REASONS));}
export async function retainCandidate(job:HandoffJob,signal:AbortSignal){
  const d=await trainingRequest(`${URL}/${job.task}`,signal,{job_id:job.job_id,artifact_id:job.artifact_id,evaluation_id:job.evaluation_id},HANDOFF_REASONS);
  ensure(d.committed===true&&typeof d.reused==='boolean');const e=entry(d.entry);ensure(e.version.training?.job_id===job.job_id&&e.version.task===job.task);
  return {entry:e,reused:d.reused};
}
