import {useCallback,useEffect,useRef,useState} from 'react';
import {AuthError,notifySessionCleared} from '../api/admin';
import {fetchHandoff,handoffReason,retainCandidate,TrainingRequestError} from '../api/admin-candidate-handoff';
import type {HandoffJob,HandoffStatus} from '../api/admin-candidate-handoff';
import {useProtectedPreviewSession} from '../hooks/useProtectedPreviewSession';
export function AdminCandidateHandoff({onUnauthorized}:{onUnauthorized:()=>void}){
  const [data,setData]=useState<HandoffStatus|null>(null),[busy,setBusy]=useState(false),[note,setNote]=useState('');
  const pending=useRef<AbortController|null>(null);
  useProtectedPreviewSession(data!==null||busy,()=>{pending.current?.abort();setData(null);setBusy(false);setNote('Administrator session ended. Candidate details and receipts cleared.');});
  const read=useCallback(async()=>{
    pending.current?.abort();const c=new AbortController();pending.current=c;setBusy(true);setData(null);setNote('');
    try{const d=await fetchHandoff(c.signal);if(!c.signal.aborted)setData(d);}
    catch(e){if(c.signal.aborted)return;if(e instanceof AuthError){notifySessionCleared();onUnauthorized();}else setNote('Candidate catalogue unavailable or unverified.');}
    finally{if(!c.signal.aborted){pending.current=null;setBusy(false);}}
  },[onUnauthorized]);
  useEffect(()=>{void read();return()=>pending.current?.abort();},[read]);
  async function retain(job:HandoffJob){
    if(!data||!data.enabled||!data.authorized||!data.store_configured||data.blocking_reasons.length||job.blocking_reasons.length||pending.current&&!pending.current.signal.aborted)return;
    const c=new AbortController();pending.current=c;setBusy(true);setNote('');let receipt='';
    try{
      const result=await retainCandidate(job,c.signal);if(c.signal.aborted)return;
      receipt=`${result.reused?'Candidate already retained':'Candidate retention committed'}: ${result.entry.version.version_id}. Awaiting review / Not qualified / Not active.`;
      setNote(receipt);setData(null);const d=await fetchHandoff(c.signal);if(!c.signal.aborted)setData(d);
    }catch(e){if(c.signal.aborted)return;setData(null);if(e instanceof AuthError){notifySessionCleared();onUnauthorized();}else setNote(receipt?`${receipt} Latest catalogue could not be read.`:e instanceof TrainingRequestError?e.message:'Candidate retention was not confirmed.');}
    finally{if(!c.signal.aborted){pending.current=null;setBusy(false);}}
  }
  return <section className="admin-data-sources" aria-label="Training candidate handoff"><h3>Retain training output as a candidate</h3>
    <p>FR43 → FR42 · Explicit administrator handoff · Default disabled. Development preview / Not publishable.</p>
    <p>Completed training is not validation, approval or activation. Metadata handoff never loads a model or inspects its fitted graph. Current candidate-specific technical review evidence is shown separately under Controlled task versions.</p>
    {busy&&<p role="status">Reading or retaining candidate metadata…</p>}{note&&<p role="status">{note}</p>}
    {data&&<>
      <p>Handoff enabled: {String(data.enabled)}. Server authorization: {String(data.authorized)}. Candidate storage configured: {String(data.store_configured)}.</p>
      <ul>{data.blocking_reasons.map(r=><li key={r}>{handoffReason(r)}</li>)}</ul>
      <h4>Retained training jobs</h4>{!data.jobs.length?<p>No server-known training outputs.</p>:data.jobs.map(j=><article className="data-source-card" key={j.job_id} aria-label={`Candidate handoff ${j.task} ${j.job_id}`}>
        <p>{j.task} · {j.job_id} · {j.state}</p><p>Artifact {j.artifact_id??'Not retained'} · Evaluation {j.evaluation_id??'Not retained'}</p>
        <p>Listed eligibility checks retained metadata only. Output bytes and associations are rechecked on explicit handoff.</p>
        <ul>{j.blocking_reasons.map(r=><li key={r}>{handoffReason(r)}</li>)}</ul>
        <button disabled={busy||!data.enabled||!data.authorized||!data.store_configured||data.blocking_reasons.length>0||j.blocking_reasons.length>0} onClick={()=>{void retain(j);}}>Retain {j.task} output as awaiting-review candidate</button>
      </article>)}
      <h4>Committed candidate receipts</h4>{!data.entries.length?<p>No candidate handoffs committed.</p>:<ol>{data.entries.map(e=><li key={e.event_sha256}>
        {e.version.version_id} · {e.version.task} · Awaiting review / Not qualified / Not active<br/>
        {e.version.evidence_kind==='synthetic_test'?'Synthetic test evidence only':'Job-owned training output'} · original training administrator {e.version.training!.administrator}<br/>
        Training completed {e.version.training!.completed_at_utc} · retained {e.retained_at_utc} by {e.administrator}<br/>
        Artifact SHA-256 {e.version.artifact_sha256} · evaluation SHA-256 {e.version.evaluation.sha256}<br/>
        Plan SHA-256 {e.version.training!.plan_sha256} · source binding SHA-256 {e.version.training!.source_binding_sha256}<br/>
        Processing {e.version.processing} · {e.version.features.length} ordered features · receipt {e.event_sha256}
      </li>)}</ol>}
      <p>Catalogue limit: {data.history_limit} immutable candidates. Existing training records, selected versions, active bindings and saved forecasts are not rewritten.</p>
    </>}
    <button disabled={busy} onClick={()=>{void read();}}>Read candidate handoff status</button>
  </section>;
}
