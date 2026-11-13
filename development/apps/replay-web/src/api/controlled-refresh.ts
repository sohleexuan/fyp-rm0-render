import {AuthError, notifySessionCleared} from './admin';

export const COUNT_LABELS = {
  fetched_records:'Fetched inventory records', accepted_completed_results:'Accepted completed results',
  excluded_records:'Excluded from completed-result input', persisted_inventory_records:'Inventory records persisted to local operating cache',
  shot_fields_valid:'Valid supplied shot fields', shot_fields_absent:'Absent shot fields', shot_fields_invalid:'Invalid shot fields',
} as const;
type Counts = Record<keyof typeof COUNT_LABELS, number|null>;
type Attempt = {schema_version:'refresh-attempt-v1';state:'running'|'successful'|'partial'|'failed';season_id:number|null;
  reason_code:string|null;started_at_utc:string;completed_at_utc:string|null;duration_seconds:number|null;counts:Counts};
export type RefreshStatus = {
  schema_version:'controlled-refresh-v1';enabled:boolean;state:'ready'|'busy'|'cooldown'|'limited'|'disabled'|'unavailable';reason_code:string|null;
  source:'football-data.org';competition:'PL';destination:'local_operating_cache';
  scope:['fixtures','completed_results','supplied_shot_statistics'];unsupported_statistics:string[];
  target_season:{season_id:number;season_label:string}|null;
  targets:{provider_match_id:number;season_id:number;season_label:string;home_team:string;away_team:string}[];
  last_attempt:Attempt|null;last_successful:{fetched_at_utc:string;response_sha256:string;state:'available'|'stale';reason_code:string|null;
    inventory_records:number;accepted_completed_results:number;excluded_records:number;missing_shot_statistics:number;
    shot_statistics_fields:{valid:number;absent:number;invalid:number}}|null;
  retry_after_seconds:number|null;provider_gets:number|null;request_ceiling:2;
  predictions_available:false;strict_snapshot_passed:false;publishable:false;
};
const messages:Record<string,string> = {
  DEVELOPMENT_MODE_DISABLED:'Controlled refresh is disabled in this server configuration.',
  REFRESH_ALREADY_RUNNING:'A refresh is running. No duplicate acquisition will be started.',
  REFRESH_COOLDOWN:'The existing refresh cooldown or provider retry delay is active.',
  DEVELOPMENT_GET_LIMIT:'The development provider request ceiling has been reached.',
  MISSING_CREDENTIALS:'Provider credentials are not configured on the server.',
  AUTHENTICATION_FAILED:'The provider rejected the server credentials. Further requests are stopped.',
  RATE_LIMITED:'The provider rate limit was reached. Further requests are stopped.',
  PROVIDER_TIMEOUT:'The provider timed out. Previously retained data has not become newly retrieved.',
  PROVIDER_UNAVAILABLE:'The provider is unavailable.',CACHE_WRITE_FAILED:'The operating cache could not be updated. Previous content and retrieval time were retained.',
  ACQUISITION_LOG_WRITE_FAILED:'The cache was updated, but acquisition-log retention failed.',
  OPTIONAL_STATISTICS_INCOMPLETE:'Some supplied shot statistics are absent or invalid; they remain missing.',
  RESULT_RECORDS_EXCLUDED:'Some result records failed validation and were excluded.',
  SOURCE_CONFLICT:'The source conflicts with retained valid data; the update was rejected.',
  FIXTURE_NOT_UPCOMING:'The selected match is outside the supported upcoming window.',
  FIXTURE_IDENTITY_CHANGED:'The selected match identity changed. Re-select from the current server listing.',
  UNSUPPORTED_SEASON:'The selected season is not supported.',
};
export function refreshReason(code:string|null){return code ? messages[code]??'Refresh unavailable or rejected. Previous successful retrieval is shown separately.' : '';}
function ensure(v:unknown):asserts v {if(!v)throw new Error('Refresh status could not be verified.');}
function obj(v:unknown):Record<string,unknown>{ensure(v!==null&&typeof v==='object'&&!Array.isArray(v));return v as Record<string,unknown>;}
const count=(v:unknown):v is number=>typeof v==='number'&&Number.isSafeInteger(v)&&v>=0;
const id=(v:unknown)=>count(v)&&v>0;
function utcMicros(value:unknown):bigint|null {
  if(typeof value!=='string')return null;
  const match=/^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,6}))?(?:Z|\+00:00)$/.exec(value);
  if(!match)return null;
  const wholeSecond=Date.parse(`${match[1]}Z`);
  // Date.parse can normalize impossible dates or 24:00 into another day.
  if(!Number.isFinite(wholeSecond)||new Date(wholeSecond).toISOString().slice(0,19)!==match[1])return null;
  // Compare the retained fraction separately; Date.parse loses microseconds.
  return BigInt(wholeSecond)*1000n+BigInt((match[2]??'').padEnd(6,'0'));
}
const reason=(v:unknown)=>v===null||typeof v==='string'&&/^[A-Z_]{1,80}$/.test(v);
const label=(v:unknown)=>typeof v==='string'&&v.length>0&&v.length<=300&&Array.from(v).every(c=>c.charCodeAt(0)>=32);
export function parseRefreshStatus(value:unknown):RefreshStatus {
  const d=obj(value);
  ensure(d.schema_version==='controlled-refresh-v1'&&typeof d.enabled==='boolean'&&['ready','busy','cooldown','limited','disabled','unavailable'].includes(d.state as string));
  ensure(reason(d.reason_code)&&d.source==='football-data.org'&&d.competition==='PL'&&d.destination==='local_operating_cache');
  ensure(JSON.stringify(d.scope)===JSON.stringify(['fixtures','completed_results','supplied_shot_statistics'])&&Array.isArray(d.unsupported_statistics)&&d.unsupported_statistics.every(label));
  ensure(d.request_ceiling===2&&(d.provider_gets===null||count(d.provider_gets))&&(d.retry_after_seconds===null||count(d.retry_after_seconds)));
  ensure(d.predictions_available===false&&d.strict_snapshot_passed===false&&d.publishable===false);
  ensure(Array.isArray(d.targets)&&d.targets.length<=500);
  const season=d.target_season===null?null:obj(d.target_season);
  if(season)ensure(id(season.season_id)&&typeof season.season_label==='string'&&/^20\d\d\/\d\d$/.test(season.season_label));
  const ids=new Set();for(const raw of d.targets){const t=obj(raw);ensure(season&&id(t.provider_match_id)&&!ids.has(t.provider_match_id)&&t.season_id===season.season_id&&t.season_label===season.season_label&&label(t.home_team)&&label(t.away_team));ids.add(t.provider_match_id);}
  if(d.last_attempt!==null){
    const a=obj(d.last_attempt);ensure(a.schema_version==='refresh-attempt-v1'&&['running','successful','partial','failed'].includes(a.state as string));
    const started=utcMicros(a.started_at_utc),completed=utcMicros(a.completed_at_utc);
    ensure((a.season_id===null||id(a.season_id))&&reason(a.reason_code)&&started!==null);
    ensure(a.completed_at_utc===null||completed!==null&&completed>=started);
    ensure(a.duration_seconds===null||typeof a.duration_seconds==='number'&&Number.isFinite(a.duration_seconds)&&a.duration_seconds>=0);
    if(a.state==='running')ensure(a.completed_at_utc===null&&a.duration_seconds===null);else ensure(a.completed_at_utc!==null&&a.duration_seconds!==null);
    const c=obj(a.counts);for(const key of Object.keys(COUNT_LABELS))ensure(c[key]===null||count(c[key]));
    if(c.accepted_completed_results!==null&&c.excluded_records!==null&&c.fetched_records!==null)ensure((c.accepted_completed_results as number)+(c.excluded_records as number)===c.fetched_records);
    if(c.persisted_inventory_records!==null&&c.fetched_records!==null)ensure((c.persisted_inventory_records as number)<= (c.fetched_records as number));
  }
  if(d.last_successful!==null){
    const s=obj(d.last_successful);ensure(utcMicros(s.fetched_at_utc)!==null&&typeof s.response_sha256==='string'&&/^[a-f0-9]{64}$/.test(s.response_sha256)&&['available','stale'].includes(s.state as string)&&reason(s.reason_code));
    for(const k of ['inventory_records','accepted_completed_results','excluded_records','missing_shot_statistics'])ensure(count(s[k]));
    ensure((s.accepted_completed_results as number)+(s.excluded_records as number)===s.inventory_records&&(s.missing_shot_statistics as number)<=(s.accepted_completed_results as number));
    const fields=obj(s.shot_statistics_fields);for(const k of ['valid','absent','invalid'])ensure(count(fields[k]));
    ensure((fields.valid as number)+(fields.absent as number)+(fields.invalid as number)===4*(s.accepted_completed_results as number));
  }
  return d as unknown as RefreshStatus;
}
async function request(path:string,signal:AbortSignal,post=false){
  const response=await fetch(path,{signal,credentials:'same-origin',cache:'no-store',...(post?{method:'POST',headers:{'Content-Type':'application/json','X-FYP-Admin':'1'},body:'{}'}:{})});
  if(!response.ok){if(response.status===401||response.status===403)notifySessionCleared();throw new AuthError(response.status);}
  return response.json() as Promise<unknown>;
}
export async function fetchRefreshStatus(signal:AbortSignal){return parseRefreshStatus(await request('/api/v1/admin/data-refresh',signal));}
export async function runControlledRefresh(matchId:number,signal:AbortSignal){
  ensure(id(matchId));const d=obj(await request(`/api/v1/admin/upcoming-fixtures/${matchId}/refresh`,signal,true));
  ensure(d.provider_match_id===matchId&&['refreshed','failed','refreshing','disabled','blocked'].includes(d.state as string)&&d.predictions_available===false&&reason(d.reason_code));
  if(signal.aborted)throw new DOMException('Aborted','AbortError');
  // The same established action; the following metadata GET cannot start work.
  return {state:d.state as string,reason_code:d.reason_code as string|null,status:await fetchRefreshStatus(signal)};
}
