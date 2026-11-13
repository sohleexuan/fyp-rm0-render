import {AuthError} from './admin';

export const WARNING_REASONS={
  OPTIONAL_SHOT_ABSENT:'Optional shot measurement was not supplied; it remains missing.',
  OPTIONAL_SHOT_INVALID:'The supplied shot measurement is not a nonnegative integer (booleans are invalid); it remains missing.',
  SHOT_STATISTICS_CONTAINER_INVALID:'The supplied team statistics container is invalid; its shot fields remain missing.',
  SHOTS_ON_TARGET_EXCEEDS_SHOTS:'Shots on target exceed total shots; neither measurement in this pair is trusted.',
  COMPETITION_MISMATCH:'The competition does not match the supported EPL inventory.',
  RESPONSE_COUNT_INVALID:'The inventory size or declared response count is invalid.',
  SEASON_IDENTITY_INVALID:'The source season identity is invalid.',SEASON_MISMATCH:'The source season does not match the requested season.',
  DUPLICATE_MATCH_ID:'This provider match identifier occurs at more than one source position.',
  MATCH_IDENTITY_CONFLICT:'The source contains a repeated or conflicting match/team identity.',
  SOURCE_CONFLICT:'The response conflicts with a retained valid source measurement or identity.',
  INVENTORY_REGRESSION:'Previously retained inventory records are missing from this response.',
  INVALID_FULL_TIME_SCORE:'A complete valid full-time score is unavailable; this result is excluded.',
  UNSUPPORTED_SCORE_DURATION:'The score duration is not REGULAR; this result is excluded.',
  INVALID_RESULT_KICKOFF:'The source kickoff is missing or outside the allowed season/retrieval boundary.',
  TEAM_MAPPING_CONFLICT:'The existing mapping is ambiguous or conflicts; no canonical identity is assigned here.',
  TEAM_MAPPING_UNVERIFIED:'The team mapping is unresolved; no canonical identity is invented.',
  STATUS_UNKNOWN:'The source status is unrecognized and excluded from completed-result input.',
  INVALID_RESPONSE:'The source field is invalid; validation stopped without repairing it.',
  CACHE_OBSERVATION_INVALID:'A retained first-FINISHED observation is invalid.',
} as const;
export const DECISIONS={accepted_result:'Accepted result · optional data unavailable',excluded_result:'Excluded result',
  excluded_status:'Excluded status',rejected_acquisition:'Acquisition rejection'} as const;
const fields=['record','inventory','id','competition','season','teams','status','utcDate','lastUpdated','homeTeam.lastUpdated','awayTeam.lastUpdated',
  'score.fullTime','score.duration','home_shots','home_shots_on_target','away_shots','away_shots_on_target'];
const categories=['missing_value','invalid_value','duplicate','team_mapping','invalid_timestamp','source_conflict'];
type Item={source_position:number|null;provider_match_id:number|null;team_side:'home'|'away'|null;provider_team_id:number|null;
  field:string;reason_code:keyof typeof WARNING_REASONS;category:string;record_decision:keyof typeof DECISIONS};
export type WarningScope={outcome:'retained_cache'|'cached_acquisition'|'rejected_acquisition'|'unknown_acquisition';response_sha256:string|null;season_id:number|null;
  requested_season_year:number|null;
  fetched_at_utc:string|null;started_at_utc:string|null;completed_at_utc:string|null;reason_code:string|null;
  diagnostics:{coverage:'complete'|'partial';warning_item_count:number;affected_record_count:number|null;retained_item_count:number;truncated:boolean;detail_limit:100;items:Item[]}|null};
export type CurrentWarnings={schema_version:'current-validation-warnings-v1';enabled:boolean;state:'available'|'disabled'|'busy';
  source:'football-data.org';competition:'PL';current_cache:WarningScope|null;latest_attempt:WarningScope|null;
  predictions_available:false;strict_snapshot_passed:false;publishable:false};
function ensure(value:unknown):asserts value {if(!value)throw new Error('Current warning details could not be verified.');}
function obj(value:unknown):Record<string,unknown>{ensure(value!==null&&typeof value==='object'&&!Array.isArray(value));return value as Record<string,unknown>;}
const count=(v:unknown,max=10000):v is number=>typeof v==='number'&&Number.isSafeInteger(v)&&v>=0&&v<=max;
const id=(v:unknown):v is number=>count(v,Number.MAX_SAFE_INTEGER)&&v>0;
function utc(v:unknown){
  if(v===null)return true;if(typeof v!=='string')return false;
  const m=/^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.\d{1,6})?(?:Z|\+00:00)$/.exec(v);
  const parsed=m?Date.parse(m[1]+'Z'):NaN;
  return !!m&&Number.isFinite(parsed)&&new Date(parsed).toISOString().slice(0,19)===m[1];
}
function parseScope(value:unknown,outcomes:string[]):WarningScope|null {
  if(value===null)return null;
  const s=obj(value);ensure(outcomes.includes(s.outcome as string));
  ensure(s.response_sha256===null||typeof s.response_sha256==='string'&&/^[a-f0-9]{64}$/.test(s.response_sha256));
  ensure(s.season_id===null||id(s.season_id));
  ensure(s.requested_season_year===null||count(s.requested_season_year,9999)&&s.requested_season_year>=1900);
  for(const key of ['fetched_at_utc','started_at_utc','completed_at_utc'])ensure(utc(s[key]));
  ensure(s.reason_code===null||typeof s.reason_code==='string'&&/^[A-Z_]{1,80}$/.test(s.reason_code));
  let diagnostics:WarningScope['diagnostics']=null;
  if(s.diagnostics!==null){
    const d=obj(s.diagnostics);ensure(['complete','partial'].includes(d.coverage as string));
    ensure(count(d.warning_item_count)&&(d.affected_record_count===null||count(d.affected_record_count,500))&&count(d.retained_item_count,100)&&d.detail_limit===100);
    ensure(d.retained_item_count<=d.warning_item_count&&typeof d.truncated==='boolean'&&d.truncated===(d.warning_item_count>d.retained_item_count));
    ensure(Array.isArray(d.items)&&d.items.length===d.retained_item_count);
    const items:Item[]=d.items.map(raw=>{
      const i=obj(raw);ensure(i.source_position===null||count(i.source_position,500)&&i.source_position>0);
      ensure(i.provider_match_id===null||id(i.provider_match_id));ensure(i.provider_team_id===null||id(i.provider_team_id));
      ensure([null,'home','away'].includes(i.team_side as null|string)&&fields.includes(i.field as string)&&categories.includes(i.category as string));
      ensure(typeof i.reason_code==='string'&&Object.hasOwn(WARNING_REASONS,i.reason_code)&&typeof i.record_decision==='string'&&Object.hasOwn(DECISIONS,i.record_decision));
      return {source_position:i.source_position,provider_match_id:i.provider_match_id,team_side:i.team_side,provider_team_id:i.provider_team_id,
        field:i.field,reason_code:i.reason_code,category:i.category,record_decision:i.record_decision} as Item;
    });
    if(d.affected_record_count!==null){
      ensure(items.every(i=>i.source_position!==null));
      const identified=new Set(items.map(i=>i.source_position)).size;
      ensure(identified<=d.affected_record_count&&(d.truncated||identified===d.affected_record_count));
    }
    diagnostics={coverage:d.coverage as 'complete'|'partial',warning_item_count:d.warning_item_count,affected_record_count:d.affected_record_count,
      retained_item_count:d.retained_item_count,truncated:d.truncated,detail_limit:100,items};
  }
  return {outcome:s.outcome,response_sha256:s.response_sha256,season_id:s.season_id,requested_season_year:s.requested_season_year,fetched_at_utc:s.fetched_at_utc,
    started_at_utc:s.started_at_utc,completed_at_utc:s.completed_at_utc,reason_code:s.reason_code,diagnostics} as WarningScope;
}
export function parseCurrentWarnings(value:unknown):CurrentWarnings {
  const d=obj(value);ensure(d.schema_version==='current-validation-warnings-v1'&&typeof d.enabled==='boolean');
  ensure(['available','disabled','busy'].includes(d.state as string)&&d.source==='football-data.org'&&d.competition==='PL');
  ensure(d.predictions_available===false&&d.strict_snapshot_passed===false&&d.publishable===false);
  const current_cache=parseScope(d.current_cache,['retained_cache']),latest_attempt=parseScope(d.latest_attempt,['cached_acquisition','rejected_acquisition','unknown_acquisition']);
  if(d.state!=='available')ensure(current_cache===null&&latest_attempt===null);
  ensure(d.enabled===(d.state!=='disabled'));
  return {schema_version:'current-validation-warnings-v1',enabled:d.enabled,state:d.state as CurrentWarnings['state'],source:'football-data.org',competition:'PL',
    current_cache,latest_attempt,predictions_available:false,strict_snapshot_passed:false,publishable:false};
}
export async function fetchCurrentWarnings(signal:AbortSignal){
  const r=await fetch('/api/v1/admin/current-validation-warnings',{signal,credentials:'same-origin',cache:'no-store'});
  if(!r.ok)throw new AuthError(r.status);
  const text=await r.text();ensure(text.length<=150000);return parseCurrentWarnings(JSON.parse(text));
}
