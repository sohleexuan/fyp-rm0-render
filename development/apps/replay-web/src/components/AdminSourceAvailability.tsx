import {useCallback,useEffect,useRef,useState} from 'react';
import {AuthError,notifySessionCleared} from '../api/admin';
import {AVAILABILITY_REASONS,AVAILABILITY_SCOPES,AVAILABILITY_STATES,checkSourceAvailability,fetchSourceAvailability,SOURCE_LABELS} from '../api/source-availability';
import type {AvailabilitySourceId,SourceAvailabilityStatus} from '../api/source-availability';
import {useProtectedPreviewSession} from '../hooks/useProtectedPreviewSession';

const unknown='Unknown / not recorded';
export function AdminSourceAvailability({onUnauthorized}:{onUnauthorized:()=>void}){
  const [data,setData]=useState<SourceAvailabilityStatus|null>(null);
  const [busy,setBusy]=useState(false),[note,setNote]=useState('');
  const pending=useRef<AbortController|null>(null);
  const clear=useCallback(()=>{
    pending.current?.abort();setData(null);setBusy(false);setNote('Administrator session ended. Source availability cleared.');
  },[]);
  useProtectedPreviewSession(data!==null||busy,clear);
  const load=useCallback(async(sourceId?:AvailabilitySourceId)=>{
    if(pending.current&&!pending.current.signal.aborted)return;
    const controller=new AbortController();pending.current=controller;setBusy(true);setNote('');
    if(!sourceId)setData(null);
    try{
      const value=await (sourceId?checkSourceAvailability(sourceId,controller.signal):fetchSourceAvailability(controller.signal));
      if(!controller.signal.aborted)setData(value);
    }catch(error){
      if(controller.signal.aborted)return;
      setData(null);
      if(error instanceof AuthError&&(error.status===401||error.status===403)){
        clear();notifySessionCleared();onUnauthorized();
      }else setNote('Source availability is unconfirmed. Read its recorded status before any further action.');
    }finally{
      if(!controller.signal.aborted){setBusy(false);pending.current=null;}
    }
  },[clear,onUnauthorized]);
  useEffect(()=>{void load();return()=>pending.current?.abort();},[load]);
  return <section className="panel" aria-label="Explicit source availability checks">
    <h4>Explicit source availability checks</h4>
    <p>FR39 · Reading this status never contacts a source. Each Check button permits at most one request for that source in this server process.</p>
    {busy&&<p role="status">Reading availability status or processing the explicit source check…</p>}
    {note&&<p role="status">{note}</p>}
    {data?.sources.map(source=><article className="data-source-card" key={source.source_id} aria-label={SOURCE_LABELS[source.source_id]}>
      <h5>{SOURCE_LABELS[source.source_id]}</h5>
      <p><strong>{AVAILABILITY_STATES[source.state]}</strong>. {AVAILABILITY_REASONS[source.reason_code]}</p>
      <dl><dt>Checked scope</dt><dd>{AVAILABILITY_SCOPES[source.scope]}</dd>
        <dt>Check started (UTC)</dt><dd>{source.started_at_utc??unknown}</dd>
        <dt>Check completed (UTC)</dt><dd>{source.checked_at_utc??unknown}</dd>
        <dt>Source response status</dt><dd>{source.http_status??unknown}</dd>
        <dt>Source requests in this process</dt><dd>{source.requests_made} / {source.request_budget}</dd>
      </dl>
      <button type="button" disabled={busy||!source.can_check} onClick={()=>{void load(source.source_id);}}>
        {source.source_id==='historical-csv'?'Check historical CSV availability':'Check upcoming provider availability'}
      </button>
    </article>)}
    <button type="button" disabled={busy} onClick={()=>{void load();}}>Read source availability</button>
    <p className="small">Results are retained for this server process. A successful sample or endpoint check confirms access at its recorded time; full coverage, data quality and processing completion require their separate evidence. These checks do not refresh the operating cache.</p>
  </section>;
}
