import {parseActivation,parseControlledVersion} from '../api/admin-model-control';
import type {Activation,Version} from '../api/admin-model-control';
import type {SavedRecord} from '../api/development-history';
export {correspondingAssessment} from './corresponding-calibration';
export type {AssessmentMatch} from './corresponding-calibration';

export type Task='wdl'|'ou'|'goals';
export type SavedProcessing={state:'recorded'|'synthetic'|'unavailable'|'unverified'|'unsupported'|'inconsistent';
  model_id:string;processing:'raw'|'sigmoid';artifact_sha256:string|null;message:string};
const selected={wdl:'lr_wdl_C_raw',ou:'lr_ou_C_sigmoid',goals:'poisson_goals_CS_raw'};
function object(value:unknown):Record<string,unknown>|null{return value!==null&&typeof value==='object'&&!Array.isArray(value)?value as Record<string,unknown>:null;}
const same=(a:unknown,b:unknown)=>JSON.stringify(a)===JSON.stringify(b);
const finite=(v:unknown):v is number=>typeof v==='number'&&Number.isFinite(v);
// Same acceptance boundary as the existing saved-preview parser. No repair,
// normalization, calibration or mutation of the retained probabilities.
function probabilities(v:unknown,n:number){return Array.isArray(v)&&v.length===n&&v.every(p=>finite(p)&&p>=0&&p<=1)&&Math.abs(v.reduce((a,b)=>a+b,0)-1)<1e-9;}

export function savedProcessing(record:SavedRecord,task:Task):SavedProcessing{
  const doc=record.document,item=doc.preview.tasks?.[task],model=doc.models?.[task],output=object(item?.output);
  const processing=task==='ou'?'sigmoid':'raw';
  const result:SavedProcessing={state:'unverified',model_id:item?.model_id??model?.model_id??'Unknown',processing,artifact_sha256:null,message:''};
  const fail=(state:SavedProcessing['state'],message:string):SavedProcessing=>({...result,state,message});
  if(doc.evidence_kind==='synthetic_test')return fail('synthetic','Synthetic saved task. Processing metadata is authored test evidence, not authenticated model execution.');
  if(doc.evidence_kind!=='selected_model_execution')return fail('unverified','Saved execution evidence is unknown. Successful probability processing is unverified.');
  if(!item)return fail('unavailable','No saved task output was retained.');
  if(item.status==='unavailable'&&item.output===null)return fail('unavailable','Saved task unavailable. No output or processing success is substituted.');
  if(item.model_id!==selected[task]||model?.model_id!==selected[task])return fail('unsupported','The saved model identity is unsupported for this processing context.');
  if(item.status!=='computed'||item.reason!==null||!output||!['complete','partial'].includes(doc.preview.state)
    ||doc.execution_id!==record.execution_id||doc.preview.execution_id!==record.execution_id
    ||doc.preview.provider_match_id!==record.provider_match_id||doc.fixture.provider_match_id!==record.provider_match_id
    ||doc.preview.input_revision!==doc.input.revision||item.processing!==processing||model.processing!==processing
    ||model.source!==(task==='goals'?'poisson_and_poisson_derived':'selected_classifier'))return fail('inconsistent','Saved task status, execution binding, source or processing metadata is inconsistent. Processing cannot be confirmed.');
  if(model.artifact_evidence!=='authenticated_at_execution'||typeof model.artifact_sha256!=='string'||!/^[a-f0-9]{64}$/.test(model.artifact_sha256))return fail('unverified','An authenticated execution-time model artifact identity is missing. Processing is unverified.');
  if(task==='goals'){
    if(output.calibration!=='none'||output.origin!=='selected_poisson_role'||output.derived_wdl_origin!=='poisson_derived'||output.derived_ou_origin!=='poisson_derived'
      ||!finite(output.expected_home_goals)||output.expected_home_goals<=0||!finite(output.expected_away_goals)||output.expected_away_goals<=0
      ||!probabilities(output.wdl_probabilities,3)||!probabilities(output.ou_probabilities,2))return fail('inconsistent','The saved Poisson rates or output-source metadata are inconsistent. Processing cannot be confirmed.');
  }else if(output.task!==task||output.origin!=='selected_classifier_role'||output.calibration!==(task==='ou'?'sigmoid':'none')
    ||!same(output.labels,task==='wdl'?['H','D','A']:['Under','Over'])||!probabilities(output.probabilities,task==='wdl'?3:2)
    ||!same(output.component_ids,task==='wdl'?[selected.wdl]:['lr_ou_C_raw',selected.ou]))return fail('inconsistent','The saved classifier output, class order, source or processing metadata is inconsistent. Processing cannot be confirmed.');
  return {...result,state:'recorded',artifact_sha256:model.artifact_sha256,message:task==='wdl'
    ?'Saved raw W/D/L classifier probabilities. No sigmoid mapping is recorded for this task.'
    :task==='ou'?'Saved O/U probabilities are already sigmoid processed according to authenticated execution metadata. Values remain unchanged; sigmoid is not applied again.'
    :'Saved expected-goal rates come from raw Poisson pipelines. Classifier sigmoid calibration is not applicable to these rates. Poisson-derived W/D/L and O/U probabilities remain separate from the dedicated classifiers.'};
}


// Only project the immutable saved document. Never consult current active versions.
export function savedVersionAssociation(record:SavedRecord){
  const unknown={state:'unknown' as const,message:'Saved controlled version and review association: Unknown / not recorded. No current active version is substituted.'};
  const pin=object(record.document.version_association);
  if(!pin)return unknown;
  try{
    const tasks=['wdl','ou','goals'] as const,raw=object(pin.tasks);
    const sha=(v:unknown)=>typeof v==='string'&&/^[a-f0-9]{64}$/.test(v);
    const require=(v:unknown)=>{if(!v)throw new Error('Saved association is inconsistent');};
    const v2=pin.schema_version==='execution-version-pin-v2';
    require(v2||pin.schema_version==='execution-version-pin-v1');
    require(JSON.stringify(pin).length<=2_000_000&&sha(pin.pin_sha256)&&sha(pin.registry_revision));
    const expected=['schema_version','registry_revision','tasks','pin_sha256',...(v2?['activation_events']:[]),...('runtime_binding'in pin?['runtime_binding']:[])];
    require(Object.keys(pin).sort().join(',')===expected.sort().join(',')&&(!('runtime_binding'in pin)||v2));
    require(raw&&Object.keys(raw).sort().join(',')==='goals,ou,wdl');
    const versions={} as Record<Task,Version>,events={} as Record<Task,Activation>;
    for(const task of tasks){
      const v=parseControlledVersion(raw![task]),model=record.document.models[task];
      require(v.task===task&&model&&model.model_id===v.model_id&&model.processing===v.processing&&model.artifact_sha256===v.artifact_sha256);
      require(v2||!v.training);versions[task]=v;
    }
    if(v2){
      const source=object(pin.activation_events);require(source&&Object.keys(source).sort().join(',')==='goals,ou,wdl');
      for(const task of tasks){
        const event=parseActivation(source![task]);
        require(event.task===task&&same(event.version,versions[task])&&(!versions[task].training||event.review_snapshot));events[task]=event;
      }
      require(new Set(tasks.map(t=>events[t].sequence)).size===3);
      require(tasks.map(t=>events[t]).sort((a,b)=>b.sequence-a.sequence)[0].event_sha256===pin.registry_revision);
    }
    return {state:'recorded' as const,registry_revision:pin.registry_revision as string,pin_sha256:pin.pin_sha256 as string,
      tasks:tasks.map(task=>({task,version:versions[task],event:v2?events[task]:null,
        qualification:events[task]?.review_snapshot?.qualification??versions[task].qualification,
        approval:events[task]?.review_snapshot?.activation_approval??versions[task].approval})),
      synthetic:record.document.evidence_kind==='synthetic_test'};
  }catch{return {...unknown,message:'Saved controlled version and review association is inconsistent or unsupported. Unknown; no current active version is substituted.'};}
}
