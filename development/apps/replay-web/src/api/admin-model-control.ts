import {AuthError} from './admin';
export type Task='wdl'|'ou'|'goals';
export type Version={version_id:string;task:Task;content_sha256:string;evidence_kind:'synthetic_test'|'retained_candidate'|'training_candidate';review_state:'validated'|'review_pending'|'unknown'|'awaiting_review';
  model_id:string;model_version_id:string;configuration_sha256:string;artifact_sha256:string;processing:'raw'|'sigmoid';feature_set:'C'|'CS';features:string[];
  feature_configuration_version:string;feature_configuration_sha256:string;preprocessing_source_sha256:string|null;selection_sha256:string;
  evaluation:{id:string;sha256:string|null;stage:string};qualification:{id:string;sha256:string}|null;approval:{id:string;sha256:string}|null;
  training?:{job_id:string;administrator:string;completed_at_utc:string;plan_sha256:string;source_binding_sha256:string}};
type Reference={id:string;sha256:string};
type ReviewDecision={state:'missing'|'invalid'|'passed'|'approved';reference:Reference|null;reason:string|null};
export type WdlReview={schema_version:'wdl-candidate-review-v1';binding_sha256:string|null;
  technical_inspection:{state:'not_configured'|'invalid'|'passed';reason:string|null;evidence:Record<'receipt'|'result'|'worker'|'controller',Reference>|null;capture_sha256:string|null;fitted_state_sha256:string|null;completed_at_utc:string|null};
  qualification_decision:ReviewDecision;activation_approval:ReviewDecision;
  runtime_support:{state:'supported'|'unsupported';reason:string|null};
  activation_eligibility:{state:'eligible'|'blocked';blocking_reasons:string[]}};
export type ReviewSnapshot={schema_version:'wdl-activation-review-snapshot-v1'|'task-activation-review-snapshot-v1';task:Task;candidate_id:string;content_sha256:string;review_proof_sha256:string;
  qualification:Reference;activation_approval:Reference&{qualification_sha256:string}};
export type Candidate={version:Version;qualification_state:'validated'|'blocked';blocking_reasons:string[];review?:WdlReview;review_snapshot?:ReviewSnapshot|null};
export type Activation={sequence:number;event_sha256:string;previous_revision:string;administrator:string;activated_at_utc:string;task:Task;version:Version;review_snapshot?:ReviewSnapshot};
export type ModelControl={enabled:boolean;activation_authorized:boolean;execution_authorized:boolean;registry_configured:boolean;revision:string;
  candidates:Candidate[];active:Record<Task,{version_id:string;content_sha256:string;event_sha256:string;activated_at_utc:string;qualification_current:boolean;blocking_reasons:string[];review_snapshot?:ReviewSnapshot}|null>;events:Activation[];history_limit:128};
export const CONTROL_REASONS:Record<string,string>={
  TRAINING_CANDIDATE_AWAITING_REVIEW:'Completed training output is awaiting review. Handoff is not validation, approval or activation eligibility.',
  CANDIDATE_BINDING_INVALID:'The retained training candidate binding is invalid.',
  TRAINING_CANDIDATE_RUNTIME_UNSUPPORTED:'Trusted application execution support for this training candidate is not established. Activation remains blocked.',
  WDL_RUNTIME_NOT_CONFIGURED:'No trusted WDL runtime policy is configured.',
  WDL_RUNTIME_CONFIGURATION_INVALID:'The trusted WDL runtime policy is not configured correctly.',
  WDL_RUNTIME_DISABLED:'The configured WDL runtime capability is disabled.',
  WDL_RUNTIME_NOT_AUTHORIZED:'The configured WDL runtime capability is not authorized.',
  WDL_RUNTIME_POLICY_UNVERIFIED:'Matching server-pinned runtime qualification evidence is missing or unverifiable.',
  WDL_RUNTIME_REVIEW_PENDING:'The runtime qualification is still pending review.',
  WDL_RUNTIME_POLICY_EXPIRED:'The runtime qualification evidence is expired.',
  WDL_RUNTIME_POLICY_INVALID:'The runtime qualification evidence is invalid.',
  WDL_RUNTIME_CANDIDATE_MISMATCH:'The runtime qualification identifies another candidate or version content.',
  WDL_RUNTIME_REVIEW_UNVERIFIED:'The runtime capability requires authenticated inspection, qualification and activation approval.',
  WDL_RUNTIME_REVIEW_MISMATCH:'The runtime qualification does not match the authenticated review binding.',
  WDL_RUNTIME_SOURCE_MAP_INVALID:'The runtime qualification does not retain the required source binding map.',
  WDL_RUNTIME_NAMESPACE_MISMATCH:'The runtime qualification does not match the fixed server-owned source locations.',
  WDL_RUNTIME_MODULE_ORIGIN_MISMATCH:'A runtime module origin does not match its trusted binding.',
  WDL_RUNTIME_VERSION_INCOMPATIBLE:'The runtime versions do not match the qualified candidate configuration.',
  WDL_RUNTIME_FILE_UNAVAILABLE:'A required runtime source or configuration file is unavailable.',
  WDL_RUNTIME_UNSAFE_PATH:'A required runtime path does not satisfy the existing path protections.',
  WDL_RUNTIME_FILE_CHANGED:'A required runtime file changed during verification.',
  WDL_RUNTIME_BYTES_MISMATCH:'Required runtime source or configuration bytes do not match their trusted binding.',
  WDL_RUNTIME_INVENTORY_MISMATCH:'The scoped runtime inventory does not match its trusted binding.',
  WDL_REVIEW_NOT_CONFIGURED:'No server-pinned WDL review evidence is configured.',
  WDL_REVIEW_EVIDENCE_INVALID:'The retained WDL inspection evidence could not be authenticated. No technical success is assumed.',
  WDL_QUALIFICATION_INVALID:'The qualification decision does not match the complete verified WDL evidence binding.',
  WDL_ACTIVATION_APPROVAL_INVALID:'The activation approval does not match the WDL binding and exact qualification digest.',
  WDL_REVIEW_CONFIGURATION_INVALID:'The server review resolver is not configured correctly.',
  ACTIVE_REVIEW_REFERENCE_MISMATCH:'The active event does not retain the same authenticated review references. Future jobs are blocked.',
  REVIEW_SNAPSHOT_INVALID:'The complete WDL qualification and activation-approval snapshot could not be verified.',
  SELECTION_REVIEW_PENDING:'Selection review is pending. Available metrics do not establish validation or approval.',
  QUALIFICATION_NOT_ESTABLISHED:'The version has no established qualification state.',
  BINDING_METADATA_UNVERIFIED:'The complete binding metadata could not be verified.',
  QUALIFICATION_EVIDENCE_UNVERIFIABLE:'Matching server-pinned qualification evidence is missing or unverifiable.',
  APPROVAL_EVIDENCE_UNVERIFIABLE:'Matching activation approval evidence is missing or unverifiable.',
  EVALUATION_EVIDENCE_MISSING:'Associated evaluation evidence is missing or unverifiable.',
  TASK_CONFIGURATION_MISMATCH:'The task and configuration do not match.',VERSION_CONTENT_MISMATCH:'The version content does not match its digest.',
  BINDING_INVALID:'The complete model/preprocessing binding is invalid.',FEATURE_COMPATIBILITY_UNVERIFIED:'Feature compatibility is not established.',
  SELECTION_EVIDENCE_UNVERIFIABLE:'The selection identity is not verifiable.',PIPELINE_TASK_MISMATCH:'A pipeline belongs to the wrong task.',
  CLASS_MAPPING_MISMATCH:'The class mapping does not match this task.',OU_BASE_CALIBRATION_MISMATCH:'The O/U sigmoid is not bound to this base pipeline.',
  PROCESSING_TASK_MISMATCH:'Probability processing or output source does not match this task.',
  MODEL_CONTROL_DISABLED:'Controlled version management is disabled.',ACTIVATION_NOT_AUTHORIZED:'Activation is not authorized by the server boundary.',
  REGISTRY_NOT_CONFIGURED:'No activation store is configured.',STALE_REVISION:'The version revision changed. Read versions again before retrying.',
  ACTIVATION_BUSY:'Another activation is in progress. No activation was queued.',VERSION_NOT_KNOWN:'The selected identifier is not server-known.',
  ACTIVATION_PERSISTENCE_FAILED:'Activation was not committed. The previous active binding remains selected.',
  REGISTRY_UNAVAILABLE:'Activation history could not be verified. No active binding may be assumed.',
  ACTIVATION_HISTORY_LIMIT:'The bounded activation history is full. No event was removed or overwritten.',
  ACTIVE_BINDING_NO_LONGER_QUALIFIED:'The retained active binding is no longer backed by the same qualified server-known version. Future jobs are blocked.',
};
export const controlReason=(code:string)=>CONTROL_REASONS[code]??'The version operation was not confirmed.';
export class ModelControlError extends Error{constructor(public code:string){super(controlReason(code));}}
function ensure(v:unknown):asserts v{if(!v)throw new Error('Model version control could not be verified.');}
function obj(v:unknown):Record<string,unknown>{ensure(v!==null&&typeof v==='object'&&!Array.isArray(v));return v as Record<string,unknown>;}
const sha=(v:unknown):v is string=>typeof v==='string'&&/^[a-f0-9]{64}$/.test(v);
const id=(v:unknown):v is string=>typeof v==='string'&&/^[A-Za-z0-9_./-]{1,240}$/.test(v)&&!v.includes('..');
const task=(v:unknown):v is Task=>v==='wdl'||v==='ou'||v==='goals';
function utc(v:unknown):v is string{
  if(typeof v!=='string')return false;const m=/^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.\d{1,6})?(?:Z|\+00:00)$/.exec(v);
  const n=m?Date.parse(m[1]+'Z'):NaN;return !!m&&Number.isFinite(n)&&new Date(n).toISOString().slice(0,19)===m[1];
}
function reference(v:unknown):{id:string;sha256:string}|null{if(v===null)return null;const r=obj(v);ensure(id(r.id)&&sha(r.sha256));return {id:r.id,sha256:r.sha256};}
export function parseControlledVersion(raw:unknown):Version{
  const v=obj(raw),c=obj(v.content),b=obj(c.binding),fc=obj(c.feature_configuration),e=obj(v.evaluation_reference);
  ensure(id(v.version_id)&&task(v.task)&&sha(v.content_sha256)&&b.task===v.task&&id(b.configuration_id)&&id(b.model_version_id)&&sha(b.configuration_sha256));
  ensure(['synthetic_test','retained_candidate','training_candidate'].includes(v.evidence_kind as string)&&['validated','review_pending','unknown','awaiting_review'].includes(v.review_state as string));
  ensure(c.probability_processing===(v.task==='ou'?'sigmoid':'raw')&&Array.isArray(b.pipelines)&&b.pipelines.length===(v.task==='goals'?2:1));
  const p=obj(b.pipelines[0]),a=obj(p.artifact);ensure(sha(a.sha256)&&p.feature_set===(v.task==='goals'?'CS':'C'));
  ensure(Array.isArray(fc.raw_features)&&fc.raw_features.length===(v.task==='goals'?25:21)&&fc.raw_features.every(id)&&new Set(fc.raw_features).size===fc.raw_features.length);
  ensure(id(fc.version)&&sha(fc.sha256)&&(fc.preprocessing_source_sha256===null||sha(fc.preprocessing_source_sha256))&&sha(c.selection_manifest_sha256));
  ensure(id(e.id)&&(e.sha256===null||sha(e.sha256))&&e.stage==='validation_selection');
  if(v.task==='ou'){const cal=obj(b.calibration);ensure(cal.method==='sigmoid'&&cal.base_component_id===p.component_id&&cal.base_pipeline_id===p.pipeline_id&&cal.preprocessing_id===p.preprocessing_id);}
  else ensure(b.calibration===null);
  let training:Version['training'];
  if(c.training!==undefined){
    const t=obj(c.training),j=obj(t.job),plan=obj(j.plan),outputs=obj(j.outputs),layout=obj(c.artifact_resolution),binding=obj(plan.execution_source_binding);
    ensure(v.review_state==='awaiting_review'&&v.selection_state==='unselected_training_candidate'&&v.qualification===null&&v.approval===null&&['synthetic_test','training_candidate'].includes(v.evidence_kind as string));
    ensure(typeof j.job_id==='string'&&/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(j.job_id)&&j.state==='succeeded'&&j.cleanup_confirmed===true&&sha(t.job_record_sha256)&&sha(j.plan_sha256)&&utc(j.completed_at_utc));
    ensure(typeof j.administrator==='string'&&j.administrator.length>0&&j.administrator.length<=128&&Array.from(j.administrator).every(c=>c.charCodeAt(0)>=32));
    ensure(plan.task===v.task&&plan.processing===c.probability_processing&&plan.configuration_sha256===b.configuration_sha256&&sha(plan.execution_source_binding_sha256)&&binding.content!==undefined);
    ensure(outputs.artifact_sha256===a.sha256&&outputs.evaluation_sha256===e.sha256&&outputs.evaluation_id===e.id&&outputs.qualification==='awaiting_review');
    ensure(b.model_version_id===`training-${j.job_id}`&&a.reference_id===outputs.artifact_id&&a.provenance_reference===`training-plan-${j.plan_sha256}`&&a.origin==='external_reference');
    ensure(fc.preprocessing_metadata_sha256===null&&fc.fitted_state_evidence==='artifact_contained_uninspected');
    ensure(layout.format===`job-owned-${v.task}-v1`&&layout.filename===(v.task==='goals'?'goals':v.task)+'.joblib'&&layout.variant===c.probability_processing&&layout.kind===(v.task==='goals'?'goals':'classifier'));
    const expected=v.task==='goals'?[['models','home_goals'],['models','away_goals']]:[['model']];
    ensure(JSON.stringify(layout.model_selectors)===JSON.stringify(expected)&&JSON.stringify(layout.base_selector)===JSON.stringify(v.task==='ou'?['base_pipeline']:null));
    if(v.task==='ou'){const cal=obj(b.calibration),out=obj(outputs.calibration_binding);ensure(out.parent_artifact_sha256===a.sha256&&out.base_component_id===`training-${j.job_id}-ou-raw`&&obj(cal.artifact).sha256===a.sha256);}
    b.pipelines.forEach(raw=>{const pipe=obj(raw);ensure(obj(pipe.artifact).sha256===a.sha256&&JSON.stringify(pipe.raw_features)===JSON.stringify(fc.raw_features));});
    training={job_id:j.job_id,administrator:j.administrator,completed_at_utc:j.completed_at_utc,plan_sha256:j.plan_sha256,source_binding_sha256:plan.execution_source_binding_sha256};
  }else ensure(v.evidence_kind!=='training_candidate'&&v.review_state!=='awaiting_review');
  return {version_id:v.version_id,task:v.task,content_sha256:v.content_sha256,evidence_kind:v.evidence_kind as Version['evidence_kind'],review_state:v.review_state as Version['review_state'],
    model_id:b.configuration_id,model_version_id:b.model_version_id,configuration_sha256:b.configuration_sha256,artifact_sha256:a.sha256,
    processing:c.probability_processing,feature_set:p.feature_set,features:fc.raw_features,feature_configuration_version:fc.version,
    feature_configuration_sha256:fc.sha256,preprocessing_source_sha256:fc.preprocessing_source_sha256,selection_sha256:c.selection_manifest_sha256,
    evaluation:{id:e.id,sha256:e.sha256,stage:e.stage},qualification:reference(v.qualification),approval:reference(v.approval),...(training?{training}:{})} as Version;
}
const version=parseControlledVersion;
function parseReviewSnapshot(raw:unknown,v:Version):ReviewSnapshot{
  const r=obj(raw),q=obj(r.qualification),a=obj(r.activation_approval);
  ensure(v.training!==undefined&&r.schema_version===(v.task==='wdl'?'wdl-activation-review-snapshot-v1':'task-activation-review-snapshot-v1')&&r.task===v.task);
  ensure(Object.keys(r).sort().join(',')==='activation_approval,candidate_id,content_sha256,qualification,review_proof_sha256,schema_version,task'&&JSON.stringify(r).length<=4096);
  ensure(r.candidate_id===v.version_id&&r.content_sha256===v.content_sha256&&sha(r.review_proof_sha256));
  ensure(Object.keys(q).sort().join(',')==='id,sha256'&&id(q.id)&&sha(q.sha256));
  ensure(Object.keys(a).sort().join(',')==='id,qualification_sha256,sha256'&&id(a.id)&&sha(a.sha256)&&a.qualification_sha256===q.sha256);
  return{schema_version:v.task==='wdl'?'wdl-activation-review-snapshot-v1':'task-activation-review-snapshot-v1',task:v.task,candidate_id:v.version_id,content_sha256:v.content_sha256,review_proof_sha256:r.review_proof_sha256,
    qualification:{id:q.id,sha256:q.sha256},activation_approval:{id:a.id,sha256:a.sha256,qualification_sha256:q.sha256}};
}
function parseReview(raw:unknown,v:Version,reasons:string[],aggregate:unknown):WdlReview{
  const r=obj(raw),t=obj(r.technical_inspection),q=obj(r.qualification_decision),a=obj(r.activation_approval),runtime=obj(r.runtime_support),eligibility=obj(r.activation_eligibility);
  ensure(v.training!==undefined&&r.schema_version==='wdl-candidate-review-v1'&&['validated','blocked'].includes(aggregate as string));
  ensure(Object.keys(r).sort().join(',')==='activation_approval,activation_eligibility,binding_sha256,qualification_decision,runtime_support,schema_version,technical_inspection');
  ensure(['not_configured','invalid','passed'].includes(t.state as string));
  ensure(Object.keys(t).sort().join(',')==='capture_sha256,completed_at_utc,evidence,fitted_state_sha256,reason,state');
  let evidence:WdlReview['technical_inspection']['evidence']=null;
  if(t.state==='passed'){
    ensure(t.reason===null&&sha(t.capture_sha256)&&sha(t.fitted_state_sha256)&&utc(t.completed_at_utc)&&sha(r.binding_sha256));
    const e=obj(t.evidence);ensure(Object.keys(e).sort().join(',')==='controller,receipt,result,worker');
    evidence=Object.fromEntries(['receipt','result','worker','controller'].map(k=>{const ref=reference(e[k]);ensure(ref!==null);return[k,ref];})) as NonNullable<typeof evidence>;
  }else ensure(t.evidence===null&&t.capture_sha256===null&&t.fitted_state_sha256===null&&t.completed_at_utc===null&&r.binding_sha256===null&&t.reason===(t.state==='invalid'?'WDL_REVIEW_EVIDENCE_INVALID':'WDL_REVIEW_NOT_CONFIGURED'));
  function decision(d:Record<string,unknown>,kind:'qualification'|'approval'):ReviewDecision{
    ensure(Object.keys(d).sort().join(',')==='reason,reference,state');
    const success=kind==='qualification'?'passed':'approved';
    ensure(['missing','invalid',success].includes(d.state as string));const ref=reference(d.reference);
    if(d.state===success)ensure(t.state==='passed'&&ref!==null&&d.reason===null);
    else ensure(ref===null&&d.reason===(d.state==='missing'?null:kind==='qualification'?'WDL_QUALIFICATION_INVALID':'WDL_ACTIVATION_APPROVAL_INVALID'));
    return{state:d.state as ReviewDecision['state'],reference:ref,reason:d.reason as string|null};
  }
  const qualification=decision(q,'qualification'),approval=decision(a,'approval');
  if(approval.state==='approved')ensure(qualification.state==='passed');
  ensure(Object.keys(runtime).sort().join(',')==='reason,state'&&['supported','unsupported'].includes(runtime.state as string));
  if(runtime.state==='supported')ensure(runtime.reason===null&&t.state==='passed'&&qualification.state==='passed'&&approval.state==='approved'
    &&!reasons.some(reason=>reason==='TRAINING_CANDIDATE_RUNTIME_UNSUPPORTED'||reason.startsWith('WDL_RUNTIME_')));
  else ensure(typeof runtime.reason==='string'&&Object.hasOwn(CONTROL_REASONS,runtime.reason)
    &&(runtime.reason==='TRAINING_CANDIDATE_RUNTIME_UNSUPPORTED'||runtime.reason.startsWith('WDL_RUNTIME_'))&&reasons.includes(runtime.reason));
  ensure(Object.keys(eligibility).sort().join(',')==='blocking_reasons,state'
    &&eligibility.state===(aggregate==='validated'?'eligible':'blocked')&&JSON.stringify(eligibility.blocking_reasons)===JSON.stringify(reasons));
  if(aggregate==='validated')ensure(runtime.state==='supported');
  return{schema_version:'wdl-candidate-review-v1',binding_sha256:r.binding_sha256 as string|null,
    technical_inspection:{state:t.state as WdlReview['technical_inspection']['state'],reason:t.reason as string|null,evidence,capture_sha256:t.capture_sha256 as string|null,fitted_state_sha256:t.fitted_state_sha256 as string|null,completed_at_utc:t.completed_at_utc as string|null},
    qualification_decision:qualification,activation_approval:approval,runtime_support:{state:runtime.state as WdlReview['runtime_support']['state'],reason:runtime.reason as string|null},activation_eligibility:{state:eligibility.state as WdlReview['activation_eligibility']['state'],blocking_reasons:reasons}};
}
export function parseActivation(raw:unknown):Activation{
  const e=obj(raw);ensure(typeof e.sequence==='number'&&Number.isInteger(e.sequence)&&e.sequence>0&&e.sequence<=128&&sha(e.event_sha256)&&sha(e.previous_revision)&&task(e.task)&&utc(e.activated_at_utc));
  ensure(typeof e.administrator==='string'&&Array.from(e.administrator).length>0&&Array.from(e.administrator).length<=128&&Array.from(e.administrator).every(c=>c.charCodeAt(0)>=32));
  const v=version(e.version);ensure(v.task===e.task);
  const review_snapshot=e.review_snapshot===undefined?undefined:parseReviewSnapshot(e.review_snapshot,v);
  return {sequence:e.sequence,event_sha256:e.event_sha256,previous_revision:e.previous_revision,administrator:e.administrator,activated_at_utc:e.activated_at_utc,task:e.task,version:v,...(review_snapshot?{review_snapshot}:{})};
}
const activation=parseActivation;
export function parseModelControl(raw:unknown):ModelControl{
  const d=obj(raw);ensure(d.schema_version==='controlled-model-versions-v1'&&sha(d.revision)&&d.history_limit===128);
  for(const f of ['enabled','activation_authorized','execution_authorized','registry_configured'])ensure(typeof d[f]==='boolean');
  ensure(d.predictions_available===false&&d.strict_snapshot_passed===false&&d.publishable===false);
  ensure(Array.isArray(d.candidates)&&d.candidates.length<=32&&Array.isArray(d.events)&&d.events.length<=128);
  const candidates=d.candidates.map(raw=>{const c=obj(raw),v=version(c.version);ensure(['validated','blocked'].includes(c.qualification_state as string)&&Array.isArray(c.blocking_reasons)&&c.blocking_reasons.length<=24&&c.blocking_reasons.every(r=>typeof r==='string'&&Object.hasOwn(CONTROL_REASONS,r)));ensure((c.qualification_state==='validated')===(c.blocking_reasons.length===0));const review=c.review===undefined?undefined:parseReview(c.review,v,c.blocking_reasons as string[],c.qualification_state);
    const snapshot=c.review_snapshot==null?c.review_snapshot:parseReviewSnapshot(c.review_snapshot,v);
    if(snapshot){ensure(review?.technical_inspection.state==='passed'&&review.qualification_decision.state==='passed'&&review.activation_approval.state==='approved'&&snapshot.review_proof_sha256===review.binding_sha256);ensure(JSON.stringify(snapshot.qualification)===JSON.stringify(review.qualification_decision.reference));ensure(snapshot.activation_approval.id===review.activation_approval.reference?.id&&snapshot.activation_approval.sha256===review.activation_approval.reference?.sha256);}
    return {version:v,qualification_state:c.qualification_state,blocking_reasons:c.blocking_reasons,...(review?{review}:{}),...(snapshot!==undefined?{review_snapshot:snapshot}:{})} as Candidate;});
  ensure(new Set(candidates.map(c=>c.version.version_id)).size===candidates.length);
  const events=d.events.map(activation),active=obj(d.active);ensure(Object.keys(active).length===3);
  const pins={} as ModelControl['active'];
  for(const t of ['wdl','ou','goals'] as const){
    if(active[t]===null)pins[t]=null;else{
      const a=obj(active[t]);ensure(id(a.version_id)&&sha(a.content_sha256)&&sha(a.event_sha256)&&utc(a.activated_at_utc));
      ensure(typeof a.qualification_current==='boolean'&&Array.isArray(a.blocking_reasons)&&a.blocking_reasons.length<=24&&a.blocking_reasons.every(r=>typeof r==='string'&&Object.hasOwn(CONTROL_REASONS,r))&&a.qualification_current===(a.blocking_reasons.length===0));
      const e=events.find(e=>e.task===t);ensure(e&&e.event_sha256===a.event_sha256&&e.version.version_id===a.version_id&&e.version.content_sha256===a.content_sha256&&e.activated_at_utc===a.activated_at_utc);
      const snapshot=a.review_snapshot===undefined?undefined:parseReviewSnapshot(a.review_snapshot,e.version);
      ensure(JSON.stringify(snapshot)===JSON.stringify(e.review_snapshot));
      pins[t]={version_id:a.version_id,content_sha256:a.content_sha256,event_sha256:a.event_sha256,activated_at_utc:a.activated_at_utc,qualification_current:a.qualification_current,blocking_reasons:a.blocking_reasons as string[],...(snapshot?{review_snapshot:snapshot}:{})};
    }
    ensure((pins[t]!==null)===events.some(e=>e.task===t));
  }
  if(events.length)ensure(events[0].event_sha256===d.revision);
  for(let i=0;i<events.length;i++){ensure(events[i].sequence===events.length-i);if(i+1<events.length)ensure(events[i].previous_revision===events[i+1].event_sha256);}
  return {enabled:d.enabled,activation_authorized:d.activation_authorized,execution_authorized:d.execution_authorized,registry_configured:d.registry_configured,
    revision:d.revision,candidates,active:pins,events,history_limit:128} as ModelControl;
}
async function request(path:string,signal:AbortSignal,body?:unknown){
  const r=await fetch(path,{signal,credentials:'same-origin',cache:'no-store',...(body?{method:'POST',headers:{'Content-Type':'application/json','X-FYP-Admin':'1'},body:JSON.stringify(body)}:{})});
  if(!r.ok){
    let error:Record<string,unknown>|null=null;
    try{const text=await r.text();if(text.length<=4096)error=obj(JSON.parse(text));}catch{ /* Unverified errors stay generic or protected. */ }
    // Only this exact activation-route envelope distinguishes policy from auth.
    const policy=r.status===403&&body!==undefined&&/^\/api\/v1\/admin\/model-control\/(?:wdl|ou|goals)\/activate$/.test(path)
      &&error!==null&&Object.keys(error).length===3&&error.committed===false
      &&Array.isArray(error.blocking_reasons)&&error.blocking_reasons.length===0
      &&(error.error==='MODEL_CONTROL_DISABLED'||error.error==='ACTIVATION_NOT_AUTHORIZED');
    if((r.status===401||r.status===403)&&!policy)throw new AuthError(r.status);
    let code='VERSION_OPERATION_UNCONFIRMED';
    if(error&&typeof error.error==='string'&&Object.hasOwn(CONTROL_REASONS,error.error)&&error.committed===false)code=error.error;
    throw new ModelControlError(code);
  }
  const text=await r.text();ensure(text.length<=2000000);return JSON.parse(text) as unknown;
}
export async function fetchModelControl(signal:AbortSignal){return parseModelControl(await request('/api/v1/admin/model-control',signal));}
export async function activateVersion(t:Task,versionId:string,revision:string,signal:AbortSignal){
  const raw=obj(await request(`/api/v1/admin/model-control/${t}/activate`,signal,{version_id:versionId,expected_revision:revision}));
  ensure(raw.committed===true);const e=activation(raw.event);ensure(e.task===t&&e.version.version_id===versionId&&e.previous_revision===revision);return e;
}
