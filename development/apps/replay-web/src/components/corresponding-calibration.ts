import type {CalibrationAssessment,CalibrationTask,CalibrationVariant} from '../api/admin-calibration';

export type ProcessingIdentity={state:string;model_id:string;processing:string;artifact_sha256:string|null};
export type AssessmentMatch={state:'not_checked'|'unavailable'|'unverified';message:string}|{
  state:'matched';message:string;task:CalibrationTask;variant:CalibrationVariant};

// Independent adapters provide authenticated processing identity, never a
// fabricated SavedRecord. The assessment is always the existing strict DTO.
export function correspondingAssessment(processing:ProcessingIdentity,task:'wdl'|'ou',data:CalibrationAssessment|null,stage:'saved'|'current'='saved'):AssessmentMatch{
  if(processing.state!=='recorded')return {state:'unverified',message:`Corresponding calibration evaluation is unverified: authenticated ${stage} task processing is required.`};
  if(!data)return {state:'not_checked',message:'Corresponding calibration evaluation has not been checked.'};
  if(data.state!=='available')return {state:'unavailable',message:'Corresponding calibration evaluation is unavailable; no assessment was substituted.'};
  const tasks=data.tasks.filter(t=>t.task===task),t=tasks[0];
  if(tasks.length!==1||t.candidate_id!==`lr_${task}_C`||t.selected_model_id!==processing.model_id||t.selected_variant!==processing.processing)
    return {state:'unverified',message:'Corresponding evaluation is unverified: task, selected model or raw/sigmoid variant does not match.'};
  const variants=t.variants.filter(v=>v.selected&&v.model_id===processing.model_id&&v.variant===processing.processing),v=variants[0];
  if(variants.length!==1||v.status!=='ok'||!v.artifact_sha256||v.artifact_sha256!==processing.artifact_sha256)
    return {state:'unverified',message:`Corresponding evaluation is unverified: the selected artifact SHA-256 does not match the ${stage} execution.`};
  return {state:'matched',message:'Corresponding retrospective assessment matched by task, selected model, processing variant and authenticated artifact SHA-256.',task:t,variant:v};
}
