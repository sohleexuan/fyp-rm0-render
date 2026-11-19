import {notifySessionCleared} from './admin';
import type {SavedRecord} from './development-history';
import {savedVersionAssociation} from '../components/saved-processing-context';

export type SavedExplanationTask='wdl'|'ou'|'goals';
export const SAVED_EXPLANATION_NAMES={wdl:'WDL',ou:'O/U',goals:'Poisson'};
const SCALES={wdl:'dimensionless_multinomial_class_score',ou:'calibrated_over_versus_under_log_odds',goals:'log_expected_goals'};
const LABELS={wdl:['H','D','A'],ou:['Under','Over'],goals:['home_goals','away_goals']};
export type SavedExplanationBinding={task:SavedExplanationTask;record_id:string;execution_id:string;provider_match_id:number;
  saved_document_sha256:string;input_sha256:string;input_revision:string;feature_snapshot_sha256:string;version_pin_sha256:string;
  version_id:string;version_content_sha256:string;model_version_id:string;configuration_sha256:string;artifact_sha256:string;
  probability_processing:'raw'|'sigmoid';background_sha256:string};
export type SavedExplanation={schema_version:'saved-shap-display-v1';record_id:string;task:SavedExplanationTask;
  state:'disabled'|'unavailable'|'available';reason_code:string|null;mode:'development_preview';publishable:false;predictions_available:false;
  strict_snapshot_passed:false;compute_enabled:boolean;explanation:null|{model_id:string;model_sha256:string;method:'shap.LinearExplainer';
    shap_version:'0.48.0';output_scale:string;labels:string[];computed_at_utc:string;absolute_tolerance:1e-10;binding:SavedExplanationBinding;
    local:{execution_id:string;document_sha256:string;input_revision:string;raw_input_sha256:string;generated_at_utc:string;saved_at_utc:string;
      baselines:number[];scores:number[];features:{name:string;value:number|null;missing:boolean;contributions:number[]}[]};
    global:{rows:number;seasons:string[];first_match_date:string;last_match_date:string;aggregation:string;features:{name:string;importance:number[]}[]};
    limitations:string[]}};

function ensure(v:unknown):asserts v{if(!v)throw new Error('Saved explanation response could not be verified.');}
function object(v:unknown):Record<string,unknown>{ensure(v!==null&&typeof v==='object'&&!Array.isArray(v));return v as Record<string,unknown>;}
function number(v:unknown):asserts v is number{ensure(typeof v==='number'&&Number.isFinite(v));}
function vector(v:unknown,n:number):asserts v is number[]{ensure(Array.isArray(v)&&v.length===n);v.forEach(number);}
function hash(v:unknown){ensure(typeof v==='string'&&/^[a-f0-9]{64}$/.test(v));}
function instant(v:unknown):asserts v is string{ensure(typeof v==='string'&&Number.isFinite(Date.parse(v)));}
function date(v:unknown):asserts v is string{ensure(typeof v==='string'&&/^\d{4}-\d\d-\d\d$/.test(v)&&new Date(v+'T00:00:00Z').toISOString().slice(0,10)===v);}
function strings(v:unknown):asserts v is string[]{ensure(Array.isArray(v)&&v.length>0&&v.every(s=>typeof s==='string'&&s.length>0));}
const same=(a:unknown,b:unknown)=>JSON.stringify(a)===JSON.stringify(b);
function sigmoid(v:number){if(v>=0)return 1/(1+Math.exp(-v));const e=Math.exp(v);return e/(1+e);}

export function parseSavedExplanation(value:unknown,record:SavedRecord,task:SavedExplanationTask):SavedExplanation{
  const d=object(value);ensure(d.schema_version==='saved-shap-display-v1'&&d.record_id===record.record_id&&d.task===task
    &&d.mode==='development_preview'&&d.publishable===false&&d.predictions_available===false&&d.strict_snapshot_passed===false&&typeof d.compute_enabled==='boolean');
  if(d.state!=='available'){
    ensure(['disabled','unavailable'].includes(d.state as string)&&typeof d.reason_code==='string'&&/^[A-Z][A-Z0-9_]{0,95}$/.test(d.reason_code)&&d.explanation===null);
    ensure(d.state!=='disabled'||!d.compute_enabled);return d as SavedExplanation;
  }
  ensure(d.reason_code===null);const e=object(d.explanation),b=object(e.binding),l=object(e.local),g=object(e.global);
  const association=savedVersionAssociation(record);ensure(association.state==='recorded');
  const version=association.tasks.find(v=>v.task===task)?.version;ensure(version);
  const model=record.document.models[task],input=record.document.input,output=record.document.preview.tasks?.[task];
  ensure(record.document.evidence_kind!=='unknown'&&output?.status==='computed'&&output.output!==null&&output.model_id===model.model_id
    &&output.processing===version.processing&&model.processing===version.processing&&model.artifact_sha256===version.artifact_sha256);
  ensure(b.task===task&&b.record_id===record.record_id&&b.execution_id===record.execution_id&&b.provider_match_id===record.provider_match_id
    &&b.saved_document_sha256===record.content_sha256&&b.input_revision===input.revision&&b.feature_snapshot_sha256===input.feature_snapshot_sha256
    &&b.version_pin_sha256===association.pin_sha256&&b.version_id===version.version_id&&b.version_content_sha256===version.content_sha256
    &&b.model_version_id===version.model_version_id&&b.configuration_sha256===version.configuration_sha256&&b.artifact_sha256===version.artifact_sha256
    &&b.probability_processing===version.processing&&e.model_id===model.model_id&&e.model_sha256===b.artifact_sha256);
  [b.saved_document_sha256,b.input_sha256,b.feature_snapshot_sha256,b.version_pin_sha256,b.version_content_sha256,b.configuration_sha256,b.artifact_sha256,b.background_sha256].forEach(hash);
  ensure(e.method==='shap.LinearExplainer'&&e.shap_version==='0.48.0'&&e.output_scale===SCALES[task]&&same(e.labels,LABELS[task])&&e.absolute_tolerance===1e-10);
  ensure(l.execution_id===record.execution_id&&l.document_sha256===record.content_sha256&&l.input_revision===input.revision&&l.raw_input_sha256===b.input_sha256);
  [e.computed_at_utc,l.generated_at_utc,l.saved_at_utc].forEach(instant);
  ensure(l.generated_at_utc===record.document.preview.completed_at_utc&&Date.parse(l.saved_at_utc as string)===Date.parse(record.saved_at_utc)
    &&Date.parse(e.computed_at_utc as string)>=Date.parse(l.saved_at_utc as string));
  const n=LABELS[task].length;vector(l.baselines,n);vector(l.scores,n);ensure(Array.isArray(l.features)&&l.features.length===version.features.length);
  const totals=Array<number>(n).fill(0);
  l.features.forEach((raw,i)=>{const f=object(raw),name=version.features[i],index=input.feature_names.indexOf(name);
    ensure(index>=0&&f.name===name&&f.value===input.feature_values[index]&&f.missing===(f.value===null));if(f.value!==null)number(f.value);
    vector(f.contributions,n);f.contributions.forEach((v,j)=>totals[j]+=v);
    if(task==='ou')ensure(f.contributions[0]===-f.contributions[1]);
  });
  l.baselines.forEach((v,j)=>ensure(Math.abs(v+totals[j]-(l.scores as number[])[j])<=1e-10));
  if(task==='goals'){
    const saved=object(output.output),rates=[saved.expected_home_goals,saved.expected_away_goals];rates.forEach(number);
    l.scores.forEach((v,j)=>ensure((rates[j] as number)>0&&Number.isFinite(Math.exp(v))&&Math.abs(Math.exp(v)-(rates[j] as number))<=1e-10));
  }else{
    const saved=object(output.output);vector(saved.probabilities,n);ensure(same(saved.labels,LABELS[task]));
    ensure(saved.probabilities.every(p=>p>=0&&p<=1)&&Math.abs(saved.probabilities.reduce((a,b)=>a+b,0)-1)<=1e-6);
    if(task==='ou'){
      ensure(l.baselines[0]===-l.baselines[1]&&l.scores[0]===-l.scores[1]);
      l.scores.forEach((v,j)=>ensure(Math.abs(sigmoid(v)-(saved.probabilities as number[])[j])<=1e-6));
    }else{
      const weights=l.scores.map(v=>Math.exp(v-Math.max(...l.scores as number[]))),sum=weights.reduce((a,b)=>a+b,0);
      weights.forEach((v,j)=>ensure(Math.abs(v/sum-(saved.probabilities as number[])[j])<=1e-6));
    }
  }
  ensure(Number.isSafeInteger(g.rows)&&(g.rows as number)>0);strings(g.seasons);date(g.first_match_date);date(g.last_match_date);
  ensure(g.first_match_date<=g.last_match_date&&g.aggregation==='mean(abs(phi_value + phi_missing))'&&Array.isArray(g.features)&&g.features.length===version.features.length);
  g.features.forEach((raw,i)=>{const f=object(raw);ensure(f.name===version.features[i]);vector(f.importance,n);ensure(f.importance.every(v=>v>=0));if(task==='ou')ensure(f.importance[0]===f.importance[1]);});
  strings(e.limitations);return d as SavedExplanation;
}

const REASONS:Record<string,string>={
  DEVELOPMENT_MODE_DISABLED:'Development explanations are disabled. Ask an administrator to review the development settings.',
  SAVED_SHAP_DISABLED:'Saved prediction explanations are disabled. Ask an administrator to enable the reviewed explanation setup.',
  SAVED_SHAP_NOT_AUTHORIZED:'Explanation computation is not authorized. Ask an administrator to review and grant execution access.',
  SHAP_BUSY:'Another explanation is running or being cleaned up. Wait for it to finish, then try again.',
  EXPLANATION_NOT_RETAINED:'No explanation is saved for this prediction and task. Use Compute when it is enabled.',
  BACKGROUND_NOT_CONFIGURED:'No reviewed background is configured for this saved model version. Ask an administrator to prepare and configure its matching background.',
  BACKGROUND_MISSING:'A required background or training-source file is missing. Ask an administrator to restore the reviewed files before retrying.',
  BACKGROUND_DIGEST_MISMATCH:'A background or source file no longer matches its recorded digest. Ask an administrator to verify the reviewed files before retrying.',
  BACKGROUND_EVIDENCE_MISSING:'The background has incomplete evidence. Ask an administrator to supply the reviewed source and roster references.',
  BACKGROUND_SCHEMA_UNSUPPORTED:'This background format is unsupported. Ask an administrator to prepare a compatible reviewed background.',
  BACKGROUND_VERSION_MISMATCH:'The background belongs to a different model version. Ask an administrator to configure this prediction’s saved version.',
  BACKGROUND_CONFIGURATION_MISMATCH:'The background features or preprocessing configuration do not match the saved model. Ask an administrator to verify its configuration.',
  BACKGROUND_TRAINING_SOURCE_MISMATCH:'The background does not match the model’s recorded training source. Ask an administrator to verify the original source references.',
  BACKGROUND_OPERANDS_MISMATCH:'The background values do not match the reviewed source. Ask an administrator to restore the matching background and source files.',
  BACKGROUND_ROSTER_INVALID:'The background match roster is invalid or inconsistent. Ask an administrator to verify its match identities and ordering.',
  BACKGROUND_VALUES_INVALID:'The background contains invalid values. Ask an administrator to validate the reviewed training inputs.',
  BACKGROUND_PERIOD_INVALID:'The background period is invalid or outside the allowed training period. Ask an administrator to verify its training roster.',
  EVIDENCE_MISSING:'Required explanation evidence is missing. Ask an administrator to restore the reviewed files.',
  EVIDENCE_UNREADABLE:'Required explanation evidence could not be read. Ask an administrator to check the files and access permissions.',
  EVIDENCE_INCONSISTENT:'Required explanation evidence is inconsistent or unsupported. Ask an administrator to review it before retrying.',
  EVIDENCE_TOO_LARGE:'An evidence file exceeds the supported size. Ask an administrator to check the prepared evidence.',
  EVIDENCE_LINK_FORBIDDEN:'An evidence path uses an unsupported file link. Ask an administrator to restore the reviewed regular files.',
  EVIDENCE_DUPLICATE_KEY:'An evidence file contains duplicate fields. Ask an administrator to validate the prepared JSON.',
  EVIDENCE_NONFINITE:'An evidence file contains invalid numeric values. Ask an administrator to validate the prepared evidence.',
  SAVED_VERSION_BINDING_MISSING:'This prediction has no saved controlled model binding. Use a record with a complete saved version pin.',
  SAVED_RECORD_UNAVAILABLE:'The saved prediction could not be read or verified. Reload the record, then ask an administrator if the problem persists.',
  SAVED_RECORD_BINDING_MISMATCH:'The saved record identity does not match its evidence. Ask an administrator to verify the original saved record.',
  SAVED_MODEL_BINDING_MISMATCH:'The model evidence does not match this saved prediction. Ask an administrator to verify its saved version and artifact.',
  SAVED_INPUT_INCOMPATIBLE:'The saved input is incomplete or incompatible with the model. Ask an administrator to verify the original input snapshot.',
  SAVED_OUTPUT_MISMATCH:'The explanation does not reconstruct the saved output within the required tolerance. Ask an administrator to investigate; the prediction is unchanged.',
  EXPLANATION_RETENTION_CHANGED:'The saved explanation no longer matches its retained digest. Ask an administrator to inspect it; it will not be overwritten.',
  SAVED_SHAP_STORE_UNAVAILABLE:'The local explanation store could not be read or written.',
  SAVED_SHAP_STORE_CONFLICT:'The retained explanation could not be confirmed for this binding.',
  EXPLANATION_BINDING_MISMATCH:'The explanation does not match this prediction’s saved binding. Ask an administrator to verify the retained evidence.',
  EXPLANATION_TIME_INVALID:'The explanation timestamps could not be verified. Ask an administrator to review the original prediction and explanation times.',
  EXPLANATION_FEATURE_MAPPING_MISMATCH:'The explanation features do not match the saved input. Ask an administrator to verify feature ordering and preprocessing.',
  EXPLANATION_VALUES_INVALID:'The explanation contains invalid numeric values. Ask an administrator to review the recorded computation.',
  EXPLANATION_ADDITIVITY_FAILURE:'The contributions do not reconstruct the model score within the required tolerance. Ask an administrator to investigate the computation.',
  EXPLANATION_GROUPING_FAILURE:'The grouped feature contributions failed validation. Ask an administrator to review the recorded computation.',
  EXPLANATION_VERIFICATION_INVALID:'The recorded numerical verification did not pass. Ask an administrator to review the computation evidence.',
  EXPLANATION_COHORT_INVALID:'The global summary does not match its declared background cohort. Ask an administrator to verify the background and summary.',
  OU_NEGATION_MISMATCH:'The Under and Over explanations are inconsistent. Ask an administrator to review the calibrated explanation evidence.',
  SHAP_DEPENDENCY_UNAVAILABLE:'A required explanation dependency is unavailable. Ask an administrator to verify the approved runtime; no packages are installed automatically.',
  SHAP_CONFIGURATION_INCOMPATIBLE:'The saved configuration is incompatible with this explanation method. Ask an administrator to review runtime and model compatibility.',
  SHAP_EXECUTION_UNAVAILABLE:'The explanation worker could not complete a verified run. Ask an administrator to inspect the recorded failure and cleanup.',
  SHAP_TIMEOUT:'Explanation computation exceeded the time limit. Ask an administrator to check the recorded run and cleanup before retrying.',
  SHAP_CLEANUP_FAILED:'Process cleanup could not be confirmed. No explanation was accepted; ask an administrator to confirm cleanup before retrying.',
  SHAP_WORKER_BINDING_MISMATCH:'The worker response does not match this explanation request. Ask an administrator to review the recorded worker evidence.',
  SHAP_RUNTIME_ARTIFACT_MISMATCH:'The loaded artifact does not match the saved model version. Ask an administrator to verify the original artifact reference.',
  SAVED_SHAP_ARTIFACT_MISMATCH:'The loaded artifact does not match the saved model version. Ask an administrator to verify the original artifact reference.',
  SHAP_VERSION_MISMATCH:'The runtime does not provide the required SHAP version. Ask an administrator to verify the approved runtime.',
  DEPENDENCY_MISMATCH:'The runtime dependencies do not match the approved versions. Ask an administrator to review runtime qualification.',
  TRAINING_CANDIDATE_EXECUTION_NOT_QUALIFIED:'This saved training candidate has no usable execution qualification. Ask an administrator to verify its original authority.',
  WDL_RUNTIME_INTERPRETER_MISMATCH:'The interpreter does not match the saved runtime authority. Ask an administrator to select the approved interpreter.',
  WDL_RUNTIME_INVENTORY_MISMATCH:'The runtime inventory differs from its qualification. Ask an administrator to investigate without changing the saved authority.',
  WDL_RUNTIME_PARENT_WORKER_MISMATCH:'The worker authority does not match the saved runtime binding. Ask an administrator to verify the original authority and source references.',
  WDL_RUNTIME_FITTED_STATE_MISMATCH:'The loaded fitted model state failed its recorded check. Ask an administrator to verify the original artifact.',
  SHAP_BACKGROUND_MISSING:'The matching model background is missing. Ask an administrator to restore the reviewed background files.',
  SHAP_BINDING_MISMATCH:'The explanation binding does not match this saved prediction. Ask an administrator to verify its retained evidence.',
  SHAP_ARTIFACT_MISMATCH:'The model artifact does not match the saved prediction. Ask an administrator to verify the original artifact reference.'};
export function savedExplanationReason(code:string){return REASONS[code]??`Explanation unavailable: ${code}.`;}
export async function requestSavedExplanation(record:SavedRecord,task:SavedExplanationTask,signal:AbortSignal,compute=false){
  const response=await fetch(`/api/v1/development-previews/${encodeURIComponent(record.record_id)}/saved-explanations/${task}`,{
    signal,credentials:'same-origin',cache:'no-store',...(compute?{method:'POST',headers:{'Content-Type':'application/json','X-FYP-Admin':'1'},body:'{}'}:{})});
  if(response.status===401||response.status===403){notifySessionCleared();throw new Error('Administrator access is required for saved explanations.');}
  if(!response.ok){const value=await response.json().catch(()=>null),raw=value&&typeof value==='object'?'error'in value?value.error:null:null;
    throw new Error(typeof raw==='string'&&/^[A-Z][A-Z0-9_]{0,95}$/.test(raw)?savedExplanationReason(raw):'The saved explanation request could not be completed.');}
  return parseSavedExplanation(await response.json(),record,task);
}
