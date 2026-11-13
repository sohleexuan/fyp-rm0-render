import type {SavedRecord} from '../api/development-history';
import {CORE_FEATURES,FEATURE_NAMES} from '../api/contracts';
import {CS_FEATURES} from '../api/poisson-explanation';
import {savedProcessing} from './saved-processing-context';
import type {Task} from './saved-processing-context';

export const SHOT_FIELDS=CS_FEATURES.filter(name=>!CORE_FEATURES.includes(name));
const models={wdl:'lr_wdl_C_raw',ou:'lr_ou_C_sigmoid',goals:'poisson_goals_CS_raw'};
const text=(v:unknown)=>typeof v==='string'&&v.trim().length>0;
const sha=(v:unknown)=>typeof v==='string'&&/^[a-f0-9]{64}$/.test(v);
type InputEvidence={state:'consistent'|'unknown'|'inconsistent';reason:string|null;values:Map<string,number|null>};
function inputs(record:SavedRecord):InputEvidence{
  const input=record.document.input;
  const fail=(state:'unknown'|'inconsistent',reason:string):InputEvidence=>({state,reason,values:new Map()});
  if(!input||!text(input.dataset_version)||!text(input.configuration_version)||!sha(input.revision)||!sha(input.feature_snapshot_sha256))
    return fail('unknown','Retained input identity metadata is absent or invalid. Field completeness is unknown.');
  const {feature_names:names,feature_values:values,missing_features:missing}=input;
  if(!Array.isArray(names)||!Array.isArray(values)||!Array.isArray(missing)||names.length!==FEATURE_NAMES.length||values.length!==names.length
    ||!names.every(n=>typeof n==='string'&&FEATURE_NAMES.includes(n))||new Set(names).size!==names.length
    ||!missing.every(n=>typeof n==='string'&&names.includes(n))||new Set(missing).size!==missing.length
    ||!values.every(v=>v===null||typeof v==='number'&&Number.isFinite(v))
    ||names.some((n,i)=>missing.includes(n)!==(values[i]===null)))
    return fail('inconsistent','Retained feature names, values or missing flags are absent or inconsistent. No input-field counts are asserted.');
  if(record.document.preview.input_revision!==input.revision)
    return fail('inconsistent','The saved input revision and execution input revision disagree. Field completeness is unverified.');
  const byName=new Map(names.map((n,i)=>[n,values[i]]));
  const shotMissing=SHOT_FIELDS.filter(n=>byName.get(n)===null).length;
  if(record.document.preview.missing_shot_features!==shotMissing)
    return fail('inconsistent','The saved shot summary and named raw inputs disagree. Shot completeness is unverified.');
  return {state:'consistent',reason:null,values:byName};
}

// Counts describe named retained fields, not feature computation, fitted values,
// source coverage, historical availability, freshness or predictive quality.
export function retainedInputLimitations(record:SavedRecord){
  const evidence=inputs(record),input=record.document.input;
  const tasks=(['wdl','ou','goals'] as const).map((task:Task)=>{
    const model=record.document.models?.[task],item=record.document.preview.tasks?.[task],processing=task==='ou'?'sigmoid':'raw';
    const configured=input?.configuration_version==='increment-1-v1'&&model?.model_id===models[task]&&item?.model_id===models[task]
      &&model.processing===processing&&item.processing===processing&&model.source===(task==='goals'?'poisson_and_poisson_derived':'selected_classifier');
    const fields=task==='goals'?CS_FEATURES:CORE_FEATURES;
    const counts=configured&&evidence.state==='consistent'?{
      fields:fields.length,missing:fields.filter(n=>evidence.values.get(n)===null).length,
      numeric:fields.filter(n=>evidence.values.get(n)!==null).length,zero:fields.filter(n=>evidence.values.get(n)===0).length,
    }:null;
    const execution=configured&&evidence.state==='consistent'?savedProcessing(record,task).state:'unverified';
    return {task,configured,feature_set:task==='goals'?'CS25':'C21',counts,execution,
      fitted_missing_handling_recorded:execution==='recorded'&&counts!==null&&counts.missing>0};
  });
  return {evidence_state:evidence.state,reason:evidence.reason,tasks,
    missing_shots:evidence.state==='consistent'?SHOT_FIELDS.filter(n=>evidence.values.get(n)===null):null,
    zero_shots:evidence.state==='consistent'?SHOT_FIELDS.filter(n=>evidence.values.get(n)===0):null};
}
