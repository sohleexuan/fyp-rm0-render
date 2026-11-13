import {AuthError} from './admin';

export const SOURCE_LABELS = {
  'historical-csv':'Historical EPL CSV source',
  'upcoming-provider':'Upcoming EPL fixtures provider',
} as const;
export type AvailabilitySourceId = keyof typeof SOURCE_LABELS;
export const AVAILABILITY_STATES = {
  not_checked:'Not checked', checking:'Checking', available:'Available for the checked scope',
  unavailable:'Unavailable for the checked scope', unknown:'Availability unknown',
} as const;
export const AVAILABILITY_REASONS = {
  NOT_CHECKED:'No explicit source check has been performed in this server process.',
  ACCESS_CONFIRMED:'Access was confirmed for the stated scope at the recorded check time.',
  AUTHENTICATION_FAILED:'The provider rejected authentication.',
  RATE_LIMITED:'The provider rate limit prevented this check.',
  TIMEOUT:'The source check timed out.',
  NETWORK_ERROR:'The source could not be reached.',
  HTTP_ERROR:'The source returned an unsuccessful HTTP status.',
  INVALID_RESPONSE:'The response did not confirm access to the expected source content.',
  CHECK_IN_PROGRESS:'The existing check is still running; no duplicate request will be started.',
  CHECK_BUDGET_EXHAUSTED:'The source check budget for this server process has been used.',
  NOT_CONFIGURED:'The source check is not configured in this server process.',
} as const;
export const AVAILABILITY_SCOPES = {
  historical_csv_sample:'One configured historical CSV sample',
  upcoming_fixtures_endpoint:'Configured upcoming fixtures endpoint',
} as const;
export type SourceAvailability = {
  source_id:AvailabilitySourceId; state:keyof typeof AVAILABILITY_STATES;
  started_at_utc:string|null; checked_at_utc:string|null;
  scope:keyof typeof AVAILABILITY_SCOPES; reason_code:keyof typeof AVAILABILITY_REASONS;
  http_status:number|null; requests_made:0|1; request_budget:1; can_check:boolean;
};
export type SourceAvailabilityStatus = {schema_version:'source-availability-v1';sources:SourceAvailability[]};

function invalid():never {throw new AuthError(503);}
function object(value:unknown):Record<string,unknown>{
  return value!==null&&typeof value==='object'&&!Array.isArray(value)?value as Record<string,unknown>:invalid();
}
function utc(value:unknown):bigint|null {
  if(value===null)return null;
  if(typeof value!=='string')return invalid();
  const match=/^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{1,6}))?Z$/.exec(value);
  if(!match)return invalid();
  const milliseconds=Date.parse(`${match[1]}Z`);
  if(!Number.isFinite(milliseconds)||new Date(milliseconds).toISOString()!==`${match[1]}.000Z`)return invalid();
  return BigInt(milliseconds)*1000n+BigInt((match[2]??'').padEnd(6,'0'));
}
function member<T extends Record<string,string>>(value:unknown,labels:T):keyof T {
  return typeof value==='string'&&Object.hasOwn(labels,value)?value:invalid();
}

export function parseSourceAvailability(value:unknown):SourceAvailabilityStatus {
  const envelope=object(value);
  if(envelope.schema_version!=='source-availability-v1'||!Array.isArray(envelope.sources)||envelope.sources.length!==2)return invalid();
  const seen=new Set<AvailabilitySourceId>();
  const sources=envelope.sources.map(raw=>{
    const source=object(raw), sourceId=member(source.source_id,SOURCE_LABELS);
    if(seen.has(sourceId))return invalid();
    seen.add(sourceId);
    const state=member(source.state,AVAILABILITY_STATES), reason=member(source.reason_code,AVAILABILITY_REASONS);
    const scope=member(source.scope,AVAILABILITY_SCOPES);
    if(scope!==(sourceId==='historical-csv'?'historical_csv_sample':'upcoming_fixtures_endpoint'))return invalid();
    const started=utc(source.started_at_utc), checked=utc(source.checked_at_utc);
    if(checked!==null&&(started===null||checked<started))return invalid();
    if(source.request_budget!==1||(source.requests_made!==0&&source.requests_made!==1)||typeof source.can_check!=='boolean')return invalid();
    if(source.http_status!==null&&(!Number.isInteger(source.http_status)||(source.http_status as number)<100||(source.http_status as number)>599))return invalid();
    if(state==='not_checked'&&(reason!=='NOT_CHECKED'||started!==null||checked!==null||source.requests_made!==0||source.http_status!==null))return invalid();
    if(state==='checking'&&(reason!=='CHECK_IN_PROGRESS'||started===null||checked!==null||source.can_check||source.http_status!==null))return invalid();
    if(state!=='not_checked'&&source.can_check)return invalid();
    if(state==='available'&&(reason!=='ACCESS_CONFIRMED'||checked===null||source.requests_made!==1||(source.http_status!==200&&source.http_status!==null)))return invalid();
    if((state==='unavailable'||state==='unknown')&&reason!=='NOT_CONFIGURED'&&checked===null)return invalid();
    return {source_id:sourceId,state,started_at_utc:source.started_at_utc as string|null,
      checked_at_utc:source.checked_at_utc as string|null,scope,reason_code:reason,
      http_status:source.http_status as number|null,requests_made:source.requests_made as 0|1,
      request_budget:1 as const,can_check:source.can_check};
  });
  return {schema_version:'source-availability-v1',sources};
}

async function request(path:string,signal:AbortSignal,action=false):Promise<SourceAvailabilityStatus>{
  const response=await fetch(path,{credentials:'same-origin',cache:'no-store',signal,
    ...(action?{method:'POST',headers:{'Content-Type':'application/json','X-FYP-Admin':'1'},body:'{}'}:{})});
  if(!response.ok)throw new AuthError(response.status);
  return parseSourceAvailability(await response.json());
}
export function fetchSourceAvailability(signal:AbortSignal){return request('/api/v1/admin/source-availability',signal);}
export function checkSourceAvailability(sourceId:AvailabilitySourceId,signal:AbortSignal){
  if(!Object.hasOwn(SOURCE_LABELS,sourceId))return invalid();
  return request(`/api/v1/admin/source-availability/${sourceId}/check`,signal,true);
}
