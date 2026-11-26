import {FEATURE_NAMES} from './contracts';
import {notifySessionCleared} from './admin';
import {parsePreview} from './development-preview';
import type {Preview} from './development-preview';
import type {UpcomingFixture} from './upcoming';

const UUID=/^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i;
const SHA=/^[a-f0-9]{64}$/;
function ensure(value:unknown):asserts value {if(!value)throw new Error('Development history response could not be verified.');}
function object(value:unknown){ensure(value&&typeof value==='object'&&!Array.isArray(value));return value as Record<string,unknown>;}
function instant(value:unknown):asserts value is string {ensure(typeof value==='string'&&Number.isFinite(Date.parse(value)));}
function fixture(value:unknown):UpcomingFixture {
  const f=object(value);ensure(Number.isSafeInteger(f.provider_match_id)&&Number.isSafeInteger(f.season_id));instant(f.kickoff_at_utc);
  ensure(typeof f.season_label==='string');
  for(const side of ['home_team','away_team']){const t=object(f[side]);ensure(typeof t.name==='string'&&Number.isSafeInteger(t.provider_id));}
  return f as unknown as UpcomingFixture;
}
export type SaveReceipt={schema_version:'development-preview-save-v1';committed:true;state:'saved'|'already_saved';record_id:string;execution_id:string;
  provider_match_id:number;saved_at_utc:string;content_sha256:string;mode:'development_preview';publishable:false};
export type HistoryFilters={match_id:number|null;team_id:number|null};
export type LinkedResult={result_id:string;verification_version:'retained-final-result-v1';evidence_kind:'synthetic_test'|'selected_model_execution';
  identity:{provider_match_id:number;season_id:number;home_team_id:number;away_team_id:number};home_goals:number;away_goals:number;wdl:'H'|'D'|'A';ou_2_5:'Under'|'Over';
  recorded_at_utc:string;linked_at_utc:string;source:{name:string;endpoint:string;response_sha256:string;match_content_sha256:string;
    fetched_started_at_utc:string;fetched_at_utc:string;provider_updated_at_utc:string|null;kickoff_at_utc?:string;kickoff_time_basis?:'provider_utcDate_in_retained_snapshot';
    actual_completed_at_utc:null;original_published_at_utc:null;independently_verified:false;verification_scope:'retained-final-result-v1'}};
export const EVALUATION_REASONS:Record<string,string>={
  VERIFIED_RESULT_REQUIRED:'A verified result association is required.',RESULT_CONFLICT:'A result conflict requires review.',
  REAL_EXECUTION_REQUIRED:'Synthetic or unverified executions are excluded from real evaluation.',
  PREDICTION_TIME_UNKNOWN:'The prediction time evidence is missing or invalid.',
  SOURCE_KICKOFF_UNKNOWN:'The adopted result has no usable source kickoff evidence. The old prediction kickoff is not a substitute.',
  INPUT_CUTOFF_AFTER_GENERATION:'The input cutoff is after generation completed.',
  GENERATION_AFTER_SAVE:'Generation completed after the record was saved.',
  SAVE_NOT_BEFORE_SOURCE_KICKOFF:'The prediction was saved at or after the kickoff recorded in the result source.'};
export type EvaluationEligibility={policy_version:'prediction-before-source-kickoff-v1';state:'eligible'|'ineligible'|'unknown';timing_state:'passed'|'failed'|'unknown';reason_codes:string[];
  input_cutoff_at_utc:string|null;generated_at_utc:string|null;saved_at_utc:string|null;source_kickoff_at_utc:string|null};
export type ResultStatus={state:'awaiting_verified_result'|'verified_result_linked'|'result_conflict';label:string;result:LinkedResult|null;
  conflict:{conflict_id:string;reason_code:string;detected_at_utc:string}|null;eligible_for_completed_evaluation:boolean;evaluation_eligibility?:EvaluationEligibility};
export type ResultLinkReceipt={schema_version:'development-result-link-v1';committed:true;state:'linked'|'already_linked'|'conflict';
  record_id:string;provider_match_id:number;result_id:string|null;conflict_id:string|null;result_status:ResultStatus};
export type HistoryOptions={matches:{provider_match_id:number;label:string}[];teams:{provider_id:number;name:string}[]};
export type HistoryItem={record_id:string;execution_id:string;provider_match_id:number;saved_at_utc:string;generated_at_utc:string;result_status:ResultStatus;content_sha256:string;fixture:UpcomingFixture;
  evidence_kind:'synthetic_test'|'selected_model_execution'|'local_strict_prediction'|'unknown';state:'complete'|'partial';mode:'development_preview';publishable:false};
type LocalStrictPrediction={schema_version:'local-strict-prediction-record-v1';snapshot_checks_passed:true;input_cutoff_utc:string;
  feature_snapshot_sha256:string;execution_started_at_utc:string;execution_completed_at_utc:string};
export type HistoryList={schema_version:'development-preview-history-v1';page:number;page_size:number;total:number;has_more:boolean;sort:'saved_at_desc_record_id_desc';items:HistoryItem[];filters:HistoryFilters;filter_options:HistoryOptions};
export type SavedRecord={record_id:string;execution_id:string;provider_match_id:number;saved_at_utc:string;result_status:ResultStatus;content_sha256:string;general_viewing?:boolean;document:{
  schema_version:'development-preview-record-v1';mode:'development_preview';publishable:false;strict_snapshot_passed:false;evidence_kind:HistoryItem['evidence_kind'];
  fixture:UpcomingFixture;execution_id:string;preview:Preview;input:{revision:string;feature_names:string[];feature_values:(number|null)[];missing_features:string[];dataset_version:string;configuration_version:string;feature_snapshot_sha256:string};
  version_association?:unknown;
  local_strict_prediction?:LocalStrictPrediction;
  models:Record<string,{model_id:string;artifact_sha256:string|null;artifact_evidence:string;processing:string;source:string;
    version_id?:string;model_version_id?:string}>}};
function identifiers(d:Record<string,unknown>){ensure(typeof d.record_id==='string'&&UUID.test(d.record_id)&&typeof d.execution_id==='string'&&UUID.test(d.execution_id));instant(d.saved_at_utc);ensure(typeof d.content_sha256==='string'&&SHA.test(d.content_sha256)&&Number.isSafeInteger(d.provider_match_id));}
export function parseReceipt(value:unknown,match:number,execution:string):SaveReceipt {
  const d=object(value);identifiers(d);ensure(d.schema_version==='development-preview-save-v1'&&d.committed===true&&['saved','already_saved'].includes(d.state as string)
    &&d.mode==='development_preview'&&d.publishable===false&&d.provider_match_id===match&&d.execution_id===execution);
  return d as unknown as SaveReceipt;
}
// PostgreSQL and Python retain microseconds. Date.parse alone loses the strict
// save-before-kickoff boundary when two instants share a millisecond.
function utcMicros(value:unknown):bigint|null{
  if(value===null)return null;
  ensure(typeof value==='string');const match=/^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,6}))?(?:Z|\+00:00)$/.exec(value);
  ensure(match&&Number.isFinite(Date.parse(`${match[1]}Z`)));
  return BigInt(Date.parse(`${match[1]}Z`))*1000n+BigInt((match[2]??'').padEnd(6,'0'));
}
function resultStatus(value:unknown,f:UpcomingFixture,kind:unknown,times:{generated:unknown;saved:unknown;cutoff?:unknown}){
  const s=object(value);const labels={awaiting_verified_result:'Awaiting verified result',verified_result_linked:'Verified result linked',result_conflict:'Result conflict — review required'};
  const resultKind=kind==='local_strict_prediction'?'selected_model_execution':kind;
  ensure(Object.hasOwn(labels,s.state as string)&&s.label===labels[s.state as keyof typeof labels]&&typeof s.eligible_for_completed_evaluation==='boolean');
  if(s.result!==null){
    const r=object(s.result),identity=object(r.identity),source=object(r.source);
    ensure(typeof r.result_id==='string'&&UUID.test(r.result_id)&&r.verification_version==='retained-final-result-v1'&&r.evidence_kind===resultKind
      &&identity.provider_match_id===f.provider_match_id&&identity.season_id===f.season_id&&identity.home_team_id===f.home_team.provider_id&&identity.away_team_id===f.away_team.provider_id);
    ensure(Number.isInteger(r.home_goals)&&Number.isInteger(r.away_goals)&&(r.home_goals as number)>=0&&(r.home_goals as number)<=100&&(r.away_goals as number)>=0&&(r.away_goals as number)<=100);
    const home=r.home_goals as number,away=r.away_goals as number;
    ensure(r.wdl===(home>away?'H':away>home?'A':'D')&&r.ou_2_5===(home+away<=2?'Under':'Over'));
    for(const v of [r.recorded_at_utc,r.linked_at_utc,source.fetched_started_at_utc,source.fetched_at_utc])instant(v);
    ensure(Date.parse(source.fetched_started_at_utc as string)<=Date.parse(source.fetched_at_utc as string)&&Date.parse(source.fetched_at_utc as string)<=Date.parse(r.recorded_at_utc as string)&&Date.parse(r.recorded_at_utc as string)<=Date.parse(r.linked_at_utc as string));
    ensure(source.name===(kind==='synthetic_test'?'Synthetic test snapshot':'football-data.org')&&source.endpoint==='https://api.football-data.org/v4/competitions/PL/matches'
      &&typeof source.response_sha256==='string'&&SHA.test(source.response_sha256)&&typeof source.match_content_sha256==='string'&&SHA.test(source.match_content_sha256)
      &&source.actual_completed_at_utc===null&&source.original_published_at_utc===null&&source.independently_verified===false&&source.verification_scope==='retained-final-result-v1');
    if(source.provider_updated_at_utc!==null){instant(source.provider_updated_at_utc);ensure(Date.parse(source.provider_updated_at_utc)<=Date.parse(source.fetched_at_utc as string));}
    if(source.kickoff_at_utc!==undefined||source.kickoff_time_basis!==undefined){
      instant(source.kickoff_at_utc);ensure(source.kickoff_time_basis==='provider_utcDate_in_retained_snapshot'
        &&utcMicros(source.kickoff_at_utc)!<=utcMicros(source.fetched_at_utc)!);
    }
  }
  if(s.conflict!==null){const c=object(s.conflict);ensure(typeof c.conflict_id==='string'&&UUID.test(c.conflict_id)&&typeof c.reason_code==='string');instant(c.detected_at_utc);}
  if(s.state==='awaiting_verified_result')ensure(s.result===null&&s.conflict===null&&!s.eligible_for_completed_evaluation);
  if(s.state==='verified_result_linked')ensure(s.result!==null&&s.conflict===null);
  if(s.state==='result_conflict')ensure(s.conflict!==null&&!s.eligible_for_completed_evaluation);
  if(s.evaluation_eligibility===undefined){ensure(!s.eligible_for_completed_evaluation);return;}
  const e=object(s.evaluation_eligibility);ensure(e.policy_version==='prediction-before-source-kickoff-v1');
  const cutoff=utcMicros(e.input_cutoff_at_utc),generated=utcMicros(e.generated_at_utc),saved=utcMicros(e.saved_at_utc),kickoff=utcMicros(e.source_kickoff_at_utc);
  ensure(generated===utcMicros(times.generated)&&saved===utcMicros(times.saved));
  if(times.cutoff!==undefined)ensure(cutoff===utcMicros(times.cutoff));
  const source=s.result===null?null:object(object(s.result).source);
  ensure(kickoff===utcMicros(source?.kickoff_at_utc??null));
  const reasons:string[]=[];
  if(s.state!=='verified_result_linked')reasons.push(s.state==='result_conflict'?'RESULT_CONFLICT':'VERIFIED_RESULT_REQUIRED');
  ensure(Array.isArray(e.reason_codes));
  if(resultKind!=='selected_model_execution'||e.reason_codes.includes('REAL_EXECUTION_REQUIRED'))reasons.push('REAL_EXECUTION_REQUIRED');
  const blocked=reasons.length>0;
  if(cutoff===null||generated===null||saved===null)reasons.push('PREDICTION_TIME_UNKNOWN');
  if(kickoff===null)reasons.push('SOURCE_KICKOFF_UNKNOWN');
  if(cutoff!==null&&generated!==null&&cutoff>generated)reasons.push('INPUT_CUTOFF_AFTER_GENERATION');
  if(generated!==null&&saved!==null&&generated>saved)reasons.push('GENERATION_AFTER_SAVE');
  if(saved!==null&&kickoff!==null&&saved>=kickoff)reasons.push('SAVE_NOT_BEFORE_SOURCE_KICKOFF');
  const failed=reasons.some(code=>['INPUT_CUTOFF_AFTER_GENERATION','GENERATION_AFTER_SAVE','SAVE_NOT_BEFORE_SOURCE_KICKOFF'].includes(code));
  const timing=failed?'failed':[cutoff,generated,saved,kickoff].includes(null)?'unknown':'passed';
  const state=blocked||failed?'ineligible':timing==='unknown'?'unknown':'eligible';
  ensure(e.timing_state===timing&&e.state===state&&JSON.stringify(e.reason_codes)===JSON.stringify(reasons)&&s.eligible_for_completed_evaluation===(state==='eligible'));
}
export function parseHistory(value:unknown,page:number,filters:HistoryFilters={match_id:null,team_id:null}):HistoryList {
  const d=object(value);ensure(d.schema_version==='development-preview-history-v1'&&d.page===page&&d.page_size===10&&Number.isSafeInteger(d.total)&&(d.total as number)>=0
    &&d.sort==='saved_at_desc_record_id_desc'&&typeof d.has_more==='boolean'&&Array.isArray(d.items)&&d.items.length<=10);
  const applied=object(d.filters);ensure(applied.match_id===filters.match_id&&applied.team_id===filters.team_id);
  const options=object(d.filter_options);ensure(Array.isArray(options.matches)&&Array.isArray(options.teams));
  for(const value of options.matches){const m=object(value);ensure(Number.isSafeInteger(m.provider_match_id)&&(m.provider_match_id as number)>0&&typeof m.label==='string');}
  for(const value of options.teams){const t=object(value);ensure(Number.isSafeInteger(t.provider_id)&&(t.provider_id as number)>0&&typeof t.name==='string');}
  for(const value of d.items){const row=object(value);identifiers(row);const f=fixture(row.fixture);instant(row.generated_at_utc);resultStatus(row.result_status,f,row.evidence_kind,{generated:row.generated_at_utc,saved:row.saved_at_utc});
    ensure(row.provider_match_id===f.provider_match_id&&(!filters.match_id||f.provider_match_id===filters.match_id)
      &&(!filters.team_id||[f.home_team.provider_id,f.away_team.provider_id].includes(filters.team_id))&&Date.parse(row.generated_at_utc)<=Date.parse(row.saved_at_utc as string));
    ensure(row.mode==='development_preview'&&row.publishable===false
    &&['synthetic_test','selected_model_execution','local_strict_prediction','unknown'].includes(row.evidence_kind as string)&&['complete','partial'].includes(row.state as string));
    if(row.evidence_kind==='local_strict_prediction')ensure(row.state==='complete');}
  ensure(d.has_more===((d.page as number)*10<(d.total as number)));return d as unknown as HistoryList;
}
export function parseSavedRecord(value:unknown,expected:string):SavedRecord {
  const d=object(value);identifiers(d);ensure(d.record_id===expected);const doc=object(d.document);const f=fixture(doc.fixture);const rawPreview=object(doc.preview);
  resultStatus(d.result_status,f,doc.evidence_kind,{generated:rawPreview.completed_at_utc,saved:d.saved_at_utc,cutoff:rawPreview.input_cutoff_utc});
  ensure(doc.schema_version==='development-preview-record-v1'&&doc.mode==='development_preview'&&doc.publishable===false&&doc.strict_snapshot_passed===false&&doc.execution_id===d.execution_id&&f.provider_match_id===d.provider_match_id);
  const p=parsePreview(doc.preview,f);ensure(p.execution_id===d.execution_id&&['complete','partial'].includes(p.state)&&Date.parse(d.saved_at_utc as string)>=Date.parse(p.completed_at_utc!)&&Date.parse(d.saved_at_utc as string)<Date.parse(f.kickoff_at_utc!));
  const input=object(doc.input);ensure(JSON.stringify(input.feature_names)===JSON.stringify(FEATURE_NAMES)&&Array.isArray(input.feature_values)&&input.feature_values.length===27
    &&input.feature_values.every(v=>v===null||typeof v==='number'&&Number.isFinite(v))&&JSON.stringify(input.missing_features)===JSON.stringify(FEATURE_NAMES.filter((_,i)=>(input.feature_values as unknown[])[i]===null)));
  ensure(['synthetic_test','selected_model_execution','local_strict_prediction','unknown'].includes(doc.evidence_kind as string));
  const localStrict=doc.evidence_kind==='local_strict_prediction';
  if(localStrict){
    const strict=object(doc.local_strict_prediction);
    ensure(strict.schema_version==='local-strict-prediction-record-v1'&&strict.snapshot_checks_passed===true
      &&p.execution_scope==='local_strict_forecast'&&p.snapshot_checks_passed===true
      &&strict.feature_snapshot_sha256===input.feature_snapshot_sha256&&strict.feature_snapshot_sha256===p.feature_snapshot_sha256
      &&strict.input_cutoff_utc===p.input_cutoff_utc&&strict.execution_started_at_utc===p.started_at_utc
      &&strict.execution_completed_at_utc===p.completed_at_utc&&p.state==='complete');
    const pinned=object(object(doc.version_association).tasks);
    for(const task of ['wdl','ou','goals']){
      const model=object(object(doc.models)[task]);const version=object(pinned[task]);const binding=object(object(version.content).binding);
      ensure(typeof model.version_id==='string'&&model.version_id===version.version_id
        &&typeof model.model_version_id==='string'&&model.model_version_id===binding.model_version_id
        &&model.artifact_evidence==='authenticated_at_execution');
    }
  }else ensure(doc.local_strict_prediction===undefined&&p.execution_scope===undefined);
  const models=object(doc.models);for(const task of ['wdl','ou','goals']){const m=object(models[task]);ensure(m.model_id===p.tasks![task as 'wdl'].model_id&&(m.artifact_sha256===null||typeof m.artifact_sha256==='string'&&SHA.test(m.artifact_sha256))&&typeof m.artifact_evidence==='string'&&typeof m.processing==='string'&&typeof m.source==='string');}
  return d as unknown as SavedRecord;
}
const ERRORS:Record<string,string>={RESULT_LINKING_DISABLED:'Result linking is disabled on this read-only server.',RESULT_SOURCE_UNAVAILABLE:'No retained result source is available for this season.',
  RESULT_SOURCE_DOMAIN_MISMATCH:'This source cannot be used for this prediction evidence type.',RESULT_SOURCE_INVALID:'The retained source could not be verified.',
  RESULT_NOT_IN_SOURCE:'This match is absent from the retained source.',RESULT_NOT_FINISHED:'The retained source does not show a finished match.',
  RESULT_FULL_TIME_SCORE_INVALID:'The retained final score is missing or invalid.',RESULT_DURATION_UNSUPPORTED:'The retained score duration is unsupported.',
  RESULT_SOURCE_TIME_INVALID:'The retained source times could not be verified.',RESULT_DUPLICATE_MATCH_ID:'The retained source has duplicate match identities.',
  RESULT_LINK_WRITE_FAILED:'The result-link transaction failed. Linking was not confirmed.',
  DEVELOPMENT_MODE_DISABLED:'Development history is disabled.',HISTORY_NOT_CONFIGURED:'The independent development history database is not configured.',
  HISTORY_WRITE_FAILED:'The database transaction failed. Saving was not confirmed.',HISTORY_READ_FAILED:'Development history could not be read.',HISTORY_RECORD_NOT_FOUND:'This development record was not found.',
  HISTORY_STRICT_RECORD_INVALID:'The saved local strict forecast could not be verified against its retained input and model identities.',
  EXECUTION_NOT_HELD:'This execution is not held by the server. Generate a new development preview.',EXECUTION_NOT_COMPLETED:'This execution has not completed.',
  EXECUTION_CONTENT_CONFLICT:'The execution content conflicts with an existing immutable record. Nothing was overwritten.',EXECUTION_IDENTITY_CONFLICT:'The execution belongs to another match.',
  PREVIEW_NO_LONGER_SAVE_ELIGIBLE:'The preview inputs or fixture changed, or the data expired. Recheck and generate a new preview.',SAVE_NOT_BEFORE_KICKOFF:'First saving must complete before kickoff.',MODEL_SAVE_EVIDENCE_MISSING:'Model execution evidence is missing; saving is blocked.'};
async function request(url:string,signal:AbortSignal,post=false){
  const response=await fetch(url,{signal,credentials:'same-origin',cache:'no-store',...(post?{method:'POST',headers:{'Content-Type':'application/json','X-FYP-Admin':'1'},body:'{}'}:{})});
  if(!response.ok){if(response.status===401)notifySessionCleared();const d=await response.json().catch(()=>({}));throw new Error(response.status===401?'Administrator session ended. Please sign in again.':response.status===403?'Administrator access and the configured origin are required.':ERRORS[d.error]??'The development history request failed. Saving was not confirmed.');}
  return response.json() as Promise<unknown>;
}
export async function saveDevelopmentPreview(match:number,execution:string,signal:AbortSignal){ensure(UUID.test(execution));return parseReceipt(await request(`/api/v1/upcoming-fixtures/${match}/development-preview/${execution}/save`,signal,true),match,execution);}
export async function getDevelopmentHistory(page:number,signal:AbortSignal,filters:HistoryFilters={match_id:null,team_id:null}){
  const params=new URLSearchParams({page:String(page),page_size:'10'});
  if(filters.match_id!==null)params.set('match_id',String(filters.match_id));if(filters.team_id!==null)params.set('team_id',String(filters.team_id));
  return parseHistory(await request(`/api/v1/development-previews?${params}`,signal),page,filters);
}
export async function getDevelopmentRecord(id:string,signal:AbortSignal){ensure(UUID.test(id));return parseSavedRecord(await request(`/api/v1/development-previews/${id}`,signal),id);}
export async function allowGeneralViewing(record:SavedRecord,signal:AbortSignal){
  const result=object(await request(`/api/v1/development-previews/${record.record_id}/general-viewing`,signal,true));
  ensure(result.general_viewing===true&&result.record_id===record.record_id&&result.content_sha256===record.content_sha256);
}
export function parseResultLink(value:unknown,saved:SavedRecord):ResultLinkReceipt{
  const d=object(value);ensure(d.schema_version==='development-result-link-v1'&&d.committed===true&&d.record_id===saved.record_id&&d.provider_match_id===saved.provider_match_id&&['linked','already_linked','conflict'].includes(d.state as string));
  resultStatus(d.result_status,saved.document.fixture,saved.document.evidence_kind,{generated:saved.document.preview.completed_at_utc,saved:saved.saved_at_utc,cutoff:saved.document.preview.input_cutoff_utc});const s=d.result_status as ResultStatus;
  ensure(d.result_id===(s.result?.result_id??null)&&(d.conflict_id===null||typeof d.conflict_id==='string'&&UUID.test(d.conflict_id)));
  ensure(d.state==='conflict'?s.state==='result_conflict':s.state==='verified_result_linked');
  return d as unknown as ResultLinkReceipt;
}
export async function linkDevelopmentResult(saved:SavedRecord,signal:AbortSignal){
  const response=await fetch(`/api/v1/development-previews/${saved.record_id}/verified-result`,{method:'POST',signal,credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-FYP-Admin':'1'},body:'{}'});
  const value=await response.json().catch(()=>({}));
  if(response.status===409&&value.state==='conflict')return parseResultLink(value,saved);
  if(!response.ok){if(response.status===401)notifySessionCleared();throw new Error(response.status===401?'Administrator session ended. Please sign in again.':response.status===403?'Administrator access and the configured origin are required.':ERRORS[value.error]??'The result could not be linked. No success was confirmed.');}
  return parseResultLink(value,saved);
}
