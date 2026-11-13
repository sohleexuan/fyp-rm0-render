import {parsePreview} from '../api/development-preview';
import type {Preview} from '../api/development-preview';
import type {UpcomingFixture} from '../api/upcoming';
import {fixtureSelectionKey} from '../api/prediction-preparation';
import {parseUpcomingFixture} from '../api/upcoming';
import type {ProcessingIdentity} from './corresponding-calibration';

type Task='wdl'|'ou'|'goals';
export type CurrentProcessing=ProcessingIdentity&{state:'recorded'|'synthetic'|'unavailable'|'unverified'|'unsupported'|'inconsistent';
  processing:'raw'|'sigmoid';message:string;configuration_version:string|null;dataset_version:string|null};
const models={wdl:'lr_wdl_C_raw',ou:'lr_ou_C_sigmoid',goals:'poisson_goals_CS_raw'};
const obj=(v:unknown):Record<string,unknown>|null=>v!==null&&typeof v==='object'&&!Array.isArray(v)?v as Record<string,unknown>:null;
const text=(v:unknown):v is string=>typeof v==='string'&&v.trim().length>0;
const sha=(v:unknown):v is string=>typeof v==='string'&&/^[a-f0-9]{64}$/.test(v);

export function currentProcessing(data:Preview,fixture:UpcomingFixture,task:Task):CurrentProcessing{
  const item=data.tasks?.[task],base:CurrentProcessing={state:'unverified',model_id:item?.model_id??'Unknown',processing:task==='ou'?'sigmoid':'raw',
    artifact_sha256:null,message:'Current execution provenance or artifact binding is missing/unverified. Reported outputs are unchanged.',configuration_version:null,dataset_version:null};
  const fail=(state:CurrentProcessing['state'],message:string):CurrentProcessing=>({...base,state,message});
  try{parsePreview(data,fixture);}catch{return fail('inconsistent','Current preview transport or selected-fixture binding is inconsistent. Processing is unverified.');}
  if(!item||item.status==='unavailable')return fail('unavailable','Current task unavailable. No successful processing or other task output is substituted.');
  const c=obj(data.processing_context);if(!c)return base;
  if(c.schema_version!=='current-execution-processing-v1'||c.execution_id!==data.execution_id||c.provider_match_id!==fixture.provider_match_id
    ||c.input_revision!==data.input_revision||!sha(c.input_revision)||!sha(c.feature_snapshot_sha256))return fail('inconsistent','Execution, fixture, input revision or snapshot metadata is inconsistent. Processing is unverified.');
  // The fixture was captured when the job started, not at this later status
  // response's check time. Keep the existing parser, using its own check time.
  try{const captured=obj(c.fixture),checked=obj(captured?.condition_checks)?.checked_at_utc;
    if(fixtureSelectionKey(parseUpcomingFixture(c.fixture,checked))!==fixtureSelectionKey(fixture))return fail('inconsistent','Execution fixture metadata differs from this selection.');
  }catch{return fail('inconsistent','Execution fixture metadata could not be verified.');}
  if(c.evidence_kind==='synthetic_test')return fail('synthetic','Synthetic current execution metadata — not authenticated real model processing.');
  if(c.evidence_kind!=='selected_model_execution'||c.source!=='same_worker_authenticated_load'||c.input_binding_verified!==true||!text(c.dataset_version)||!text(c.configuration_version))return base;
  if(c.configuration_version!=='increment-1-v1')return fail('unsupported','Current feature configuration is unsupported for this processing context.');
  const t=obj(obj(c.tasks)?.[task]);if(!t)return base;
  if(t.state==='synthetic')return fail('synthetic','Synthetic task metadata — not authenticated model processing.');
  if(t.state==='unsupported')return fail('unsupported','Current model or configuration is unsupported for this processing context.');
  if(t.state==='inconsistent')return fail('inconsistent','Current task capture, output or processing metadata is inconsistent.');
  if(t.state!=='recorded')return base;
  if(t.task!==task||t.model_id!==models[task]||t.model_id!==item.model_id||t.processing!==base.processing||item.processing!==base.processing
    ||t.feature_set!==(task==='goals'?'CS':'C')||t.source!==(task==='goals'?'poisson_and_poisson_derived':'selected_classifier')
    ||item.status!=='computed'||item.reason!==null)return fail('inconsistent','Current task/model/source or raw/sigmoid metadata is inconsistent.');
  if(t.artifact_evidence!=='authenticated_at_execution'||!sha(t.artifact_sha256)||!sha(t.model_configuration_sha256)||!text(t.model_version_id))return base;
  return {...base,state:'recorded',artifact_sha256:t.artifact_sha256,configuration_version:c.configuration_version,dataset_version:c.dataset_version,
    message:task==='wdl'?'Current authenticated raw W/D/L dedicated-classifier probabilities. No sigmoid is recorded for this task.'
    :task==='ou'?'Current authenticated O/U probabilities are already processed with the retained sigmoid mapping. Values stay unchanged; sigmoid is not applied again.'
    :'Current authenticated raw Poisson expected-goal rates. Classifier sigmoid is not applicable; Poisson-derived markets remain separate from dedicated classifiers.'};
}
