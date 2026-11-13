import {useCallback,useEffect,useRef,useState} from 'react';
import {AuthError,notifySessionCleared} from '../api/admin';
import {DECISIONS,fetchCurrentWarnings,WARNING_REASONS} from '../api/admin-current-warnings';
import type {CurrentWarnings,WarningScope} from '../api/admin-current-warnings';
import {useProtectedPreviewSession} from '../hooks/useProtectedPreviewSession';

const unknown='Unknown / not retained';
function Scope({value,title}:{value:WarningScope|null;title:string}){
  const d=value?.diagnostics;
  return <article className="data-source-card" aria-label={title}><h4>{title}</h4>
    {!value?<p>No retained context is available for this scope. Warning counts and details are unknown.</p>:<>
      <p>Source decision: {value.outcome}. {value.reason_code&&`Recorded reason: ${value.reason_code}.`}</p>
      <dl><dt>Response content SHA-256</dt><dd className="hash">{value.response_sha256??unknown}</dd>
        <dt>Validated source season ID</dt><dd>{value.season_id??unknown}</dd>
        <dt>Requested season start year</dt><dd>{value.requested_season_year??unknown}</dd>
        <dt>Actual response retrieval (UTC)</dt><dd>{value.fetched_at_utc??unknown}</dd>
        <dt>Attempt / retrieval started (UTC)</dt><dd>{value.started_at_utc??unknown}</dd>
        <dt>Attempt completed (UTC)</dt><dd>{value.completed_at_utc??unknown}</dd></dl>
      {!d?<p>Record details were not retained or could not be verified. Counts are unknown; the previous good cache is not evidence about this attempt.</p>:<>
        <p>Warning items: {d.coverage==='partial'?'at least ':''}{d.warning_item_count}. Affected source records: {d.affected_record_count===null?unknown:<>{d.coverage==='partial'?'at least ':''}{d.affected_record_count}</>}.</p>
        <p>{d.coverage==='complete'?'Complete traversal of the existing validator branches.':'Partial traversal: validation stopped early. Unvisited records and unchecked fields remain unknown.'}</p>
        <p>Bounded detail view: {d.retained_item_count} of {d.warning_item_count} observed warning items; maximum {d.detail_limit}. {d.truncated?'Truncated: additional items were counted but their details were not retained.':'No observed detail items were truncated.'} One record may have several field warnings.</p>
        {d.warning_item_count===0&&<p>{d.coverage==='complete'?'Confirmed zero warnings from these validator branches for this inventory.':'Zero warnings observed before interruption; not a confirmed warning-free inventory.'}</p>}
        {d.items.length>0&&<ol aria-label={`${title} affected records`}>{d.items.map((item,index)=><li key={`${item.source_position}-${item.field}-${item.reason_code}-${index}`}>
          <strong>Source position {item.source_position??unknown} · provider match ID {item.provider_match_id??unknown}</strong>
          {item.team_side&&` · ${item.team_side} team · provider team ID ${item.provider_team_id??unknown}`}
          <p>{DECISIONS[item.record_decision]} · {item.field} · {item.reason_code}</p>
          <p>{item.category==='invalid_timestamp'?'Invalid source timestamp data. ':''}{WARNING_REASONS[item.reason_code]}</p>
        </li>)}</ol>}
      </>}
    </>}
  </article>;
}
export function AdminCurrentWarnings({onUnauthorized}:{onUnauthorized:()=>void}){
  const [data,setData]=useState<CurrentWarnings|null>(null),[busy,setBusy]=useState(false),[note,setNote]=useState('');
  const pending=useRef<AbortController|null>(null);
  useProtectedPreviewSession(data!==null||busy,()=>{pending.current?.abort();setData(null);setBusy(false);setNote('Administrator session ended. Current warning details cleared.');});
  const read=useCallback(async()=>{
    pending.current?.abort();const c=new AbortController();pending.current=c;
    // Each read replaces the entire bound source view; never combine inventories.
    setData(null);setBusy(true);setNote('');
    try{const value=await fetchCurrentWarnings(c.signal);if(!c.signal.aborted)setData(value);}
    catch(e){if(c.signal.aborted)return;if(e instanceof AuthError&&(e.status===401||e.status===403)){notifySessionCleared();onUnauthorized();}else setNote('Current validation details unavailable or unverified. No warning-free conclusion can be drawn.');}
    finally{if(!c.signal.aborted){setBusy(false);pending.current=null;}}
  },[onUnauthorized]);
  useEffect(()=>{void read();return()=>pending.current?.abort();},[read]);
  return <section className="admin-data-sources" aria-label="Current-source validation warnings"><h3>Current-source validation warnings</h3>
    <p>FR41 · Read-only operating-cache and acquisition diagnostics, separate from historical pipeline warnings.</p>
    {busy&&<p role="status">Reading current warning details…</p>}{note&&<p role="status">{note}</p>}
    {data?.state==='disabled'?<p>Current-source diagnostics are disabled in this server configuration.</p>:data?.state==='busy'?<p>A refresh is in progress. Read details again after it finishes; no mixed source view is shown.</p>:data&&<>
      <Scope title="Currently retained operating-cache inventory" value={data.current_cache}/>
      <Scope title="Latest recorded refresh attempt" value={data.latest_attempt}/>
    </>}
    <button type="button" onClick={()=>{void read();}}>Read current warning details</button>
    <p className="small">This read never refreshes or repairs data. Cache details use the current validators on the retained inventory; attempt details use diagnostics retained during that attempt. A rejected acquisition does not replace the cache. Per-record decisions describe validator branches; only the scope decision establishes whether the acquisition was retained. Normal non-FINISHED statuses are exclusions, not validation warnings. Only checks actually reached are represented.</p>
    <p className="small">Source positions are one-based inventory positions, not internal fixture identities. Unknown identifiers stay unknown. Optional missing/invalid shots remain unavailable; genuine zero is observed data. Retrieval and attempt times are not publication or actual completion times. Zero warnings do not prove source authenticity, complete historical coverage, prediction eligibility or publication approval. Development preview / Not publishable.</p>
  </section>;
}
