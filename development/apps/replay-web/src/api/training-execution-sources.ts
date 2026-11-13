/** Source identities describe a binding; they do not confer execution approval. */
export type ExecutionSources={binding_id:string;binding_sha256:string;content_sha256:string;review_state:'review_pending'|'synthetic_qualified'|'qualified_for_pilot';source_count:number;limitation:'EXACT_V1_FROZEN_EVIDENCE_BYTES_UNAVAILABLE'};
export const SOURCE_REASONS:Record<string,string>={
  TRAINING_EXECUTION_SOURCE_BINDING_MISSING:'No execution-source binding was retained. This legacy plan cannot create new work.',
  TRAINING_EXECUTION_SOURCE_BINDING_INVALID:'The execution-source binding or historical association is unverified.',
  TRAINING_EXECUTION_SOURCE_MAP_MISMATCH:'The execution-source map is incomplete, contains extra entries or has mismatched identities.',
  TRAINING_EXECUTION_SOURCE_REVIEW_PENDING:'The development execution-source binding is review pending and cannot authorize execution.',
  TRAINING_EXECUTION_SOURCE_UNQUALIFIED:'Execution-source qualification is missing or ineligible.',
  TRAINING_EXECUTION_SOURCE_ROOT_MISSING:'No server-owned execution-source root is configured.',
  TRAINING_EXECUTION_SOURCE_TEST_SCOPE_REQUIRED:'Synthetic source qualification is restricted to temporary fake-execution tests.',
  TRAINING_EXECUTION_SOURCE_CHANGED:'An execution source or historical reference is missing or differs from its pinned raw bytes.',
};
const MODULES=['__init__','candidates','experiments','validation_data','data','features','preprocessing','metrics','splits','baselines','poisson','frozen_evidence','git_metadata'];
function ensure(v:unknown):asserts v{if(!v)throw new Error('Execution-source metadata is unverified.');}
function obj(v:unknown):Record<string,unknown>{ensure(v!==null&&typeof v==='object'&&!Array.isArray(v));return v as Record<string,unknown>;}
const sha=(v:unknown):v is string=>typeof v==='string'&&/^[a-f0-9]{64}$/.test(v);
const identifier=(v:unknown):v is string=>typeof v==='string'&&/^[A-Za-z0-9_-]{1,200}$/.test(v);
const uuid=(v:unknown):v is string=>typeof v==='string'&&/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(v);
function boundedQualification(plan:Record<string,unknown>,binding:Record<string,unknown>,task:'ou'|'goals'){
  const q=obj(binding.qualification),scope=obj(q.scope),grant=obj(plan.pilot_input_authorization),grantScope=obj(grant.scope);
  const inputs=obj(plan.input_hashes),granted=obj(grant.input_hashes);
  const parts=['train','validation_selection','lineage',...(task==='ou'?['validation_calibration']:[])].sort();
  ensure(JSON.stringify(Object.keys(inputs).sort())===JSON.stringify(parts)&&JSON.stringify(Object.keys(granted).sort())===JSON.stringify(parts));
  ensure(parts.every(k=>sha(inputs[k])&&granted[k]===inputs[k])&&sha(grant.export_manifest_sha256));
  ensure(identifier(q.evidence_id)&&sha(q.evidence_sha256)&&grant.source_qualification_sha256===q.evidence_sha256);
  ensure(typeof q.authorized_identity==='string'&&q.authorized_identity.length>0&&q.authorized_identity.length<=200&&grant.authorized_identity===q.authorized_identity&&identifier(grant.authorization_id));
  ensure(q.source_content_sha256===binding.content_sha256&&q.configuration_sha256===plan.configuration_sha256);
  ensure(typeof q.qualified_at_utc==='string'&&/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(q.qualified_at_utc)&&Number.isFinite(Date.parse(q.qualified_at_utc)));
  const expected:Record<string,unknown>={task,model_id:plan.selected_model_id,pilot_id:plan.plan_id,processing:plan.processing,
    dataset_snapshot_id:plan.dataset_snapshot_id,train_rows:3040,selection_rows:184,calibration_rows:task==='ou'?196:0,
    estimator_fits:task==='ou'?1:2,sigmoid_fits:task==='ou'?1:0,model_serializations:1,maximum_jobs:1,limit_seconds:120,
    job_store:'.runtime/fr43-ou-goals-real-training-01/jobs/wdl-jobs.json',request_id:grantScope.request_id};
  ensure(uuid(expected.request_id)&&sha(scope.application_source_sha256));
  ensure(JSON.stringify(Object.keys(grantScope).sort())===JSON.stringify(Object.keys(expected).sort()));
  ensure(JSON.stringify(Object.keys(scope).sort())===JSON.stringify([...Object.keys(expected),'application_source_sha256'].sort()));
  ensure(Object.entries(expected).every(([k,v])=>scope[k]===v&&grantScope[k]===v));
}
export function parseExecutionSources(plan:Record<string,unknown>,task:'wdl'|'ou'|'goals'):ExecutionSources|null{
  const raw=plan.execution_source_binding,hash=plan.execution_source_binding_sha256;
  if(raw===undefined&&hash===undefined)return null;
  const b=obj(raw),c=obj(b.content),sources=obj(c.sources),refs=obj(c.historical_references);
  ensure(sha(hash)&&b.schema_version==='training-execution-source-binding-v1'&&sha(b.content_sha256)&&c.task===task&&c.project==='original_fyp');
  const expected=[...MODULES.map(n=>`src/epl_models/${n}.py`),'src/epl_pipeline/__init__.py','src/epl_pipeline/features.py','requirements.lock','config/experiments/feature_sets-v1.json',
    ...(task==='ou'?['src/epl_models/validation.py','config/experiments/validation_selection-v1.json']:[])].sort();
  ensure(JSON.stringify(Object.keys(sources).sort())===JSON.stringify(expected)&&Object.values(sources).every(sha));
  const selection='reports/increment2-v1/published/selection_manifest-v1.json',amendment='reports/increment2-v1/published/post_selection_security_amendment-v1.json';
  ensure(Object.keys(refs).length===2&&sha(refs[selection])&&sha(refs[amendment])&&refs[selection]===plan.selection_sha256&&refs[amendment]===plan.historical_amendment_sha256);
  ensure(Array.isArray(c.historical_limitations)&&c.historical_limitations.length===1);
  const limit=obj(c.historical_limitations[0]);ensure(limit.code==='EXACT_V1_FROZEN_EVIDENCE_BYTES_UNAVAILABLE'&&limit.project_relative_path==='src/epl_models/frozen_evidence.py'&&limit.availability==='unavailable'&&limit.historical_sha256==='6ea27576182e773803a440e1f566dbacc09926a00ba58647a142fa5dcca73fa9');
  const pending=b.review_state==='review_pending'&&b.evidence_kind==='development_candidate'&&b.qualification===null&&b.binding_id===`development-${task}-source-closure-v1`;
  let synthetic=false,bounded=false;
  if(b.qualification!==null){const q=obj(b.qualification);synthetic=b.review_state==='synthetic_qualified'&&b.evidence_kind==='synthetic_test'&&plan.evidence_kind==='synthetic_test'&&b.binding_id===`synthetic-${task}-source-closure-v1`&&q.kind==='synthetic_test_only'&&q.scope==='authored_sources_and_fake_execution';}
  if(task!=='wdl'&&b.evidence_kind==='bounded_task_training'){
    ensure(plan.evidence_kind==='authorized_training_inputs'&&b.review_state==='qualified_for_pilot'&&b.binding_id===`${task}-real-training-source-closure-v1`);
    boundedQualification(plan,b,task);bounded=true;
  }
  ensure(pending||synthetic||bounded);
  return {binding_id:b.binding_id as string,binding_sha256:hash,content_sha256:b.content_sha256,review_state:b.review_state as ExecutionSources['review_state'],source_count:expected.length,limitation:'EXACT_V1_FROZEN_EVIDENCE_BYTES_UNAVAILABLE'};
}
export function sourceLabel(value:ExecutionSources|null|undefined){
  if(value?.review_state==='qualified_for_pilot')return `${value.binding_id} · server-reported source qualification / bounded task training only; model review remains separate`;
  return value?`${value.binding_id} · ${value.review_state==='review_pending'?'review pending / execution ineligible':'synthetic qualified / fake execution tests only'}`:'Not retained (legacy plan); no new source qualification is implied.';
}
