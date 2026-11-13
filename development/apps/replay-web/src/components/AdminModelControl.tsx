import {useCallback,useEffect,useRef,useState} from 'react';
import {AuthError,notifySessionCleared} from '../api/admin';
import {activateVersion,controlReason,fetchModelControl,ModelControlError} from '../api/admin-model-control';
import type {ModelControl,Task} from '../api/admin-model-control';
import {TASK_LABELS} from '../api/admin-model-versions';
import {useProtectedPreviewSession} from '../hooks/useProtectedPreviewSession';
const unknown='Unknown / not established';
export function AdminModelControl({onUnauthorized}:{onUnauthorized:()=>void}){
  const [data,setData]=useState<ModelControl|null>(null),[busy,setBusy]=useState(false),[note,setNote]=useState('');
  const [selected,setSelected]=useState<Record<Task,string>>({wdl:'',ou:'',goals:''});
  const pending=useRef<AbortController|null>(null);
  const clear=()=>{pending.current?.abort();setData(null);setBusy(false);setSelected({wdl:'',ou:'',goals:''});setNote('Administrator session ended. Version details and receipts cleared.');};
  useProtectedPreviewSession(data!==null||busy,clear);
  const accept=useCallback((d:ModelControl)=>{setData(d);setSelected(old=>Object.fromEntries((['wdl','ou','goals'] as const).map(t=>[t,d.candidates.some(c=>c.version.task===t&&c.version.version_id===old[t])?old[t]:d.candidates.find(c=>c.version.task===t)?.version.version_id??''])) as Record<Task,string>);},[]);
  const read=useCallback(async()=>{
    pending.current?.abort();const c=new AbortController();pending.current=c;setData(null);setNote('');setBusy(true);
    try{const d=await fetchModelControl(c.signal);if(!c.signal.aborted)accept(d);}
    catch(e){if(c.signal.aborted)return;if(e instanceof AuthError&&(e.status===401||e.status===403)){notifySessionCleared();onUnauthorized();}else setNote('Model control unavailable or unverified. No active binding can be assumed.');}
    finally{if(!c.signal.aborted){setBusy(false);pending.current=null;}}
  },[accept,onUnauthorized]);
  useEffect(()=>{void read();return()=>pending.current?.abort();},[read]);
  async function activate(t:Task){
    if(!data||pending.current&&!pending.current.signal.aborted)return;
    const v=data.candidates.find(c=>c.version.task===t&&c.version.version_id===selected[t]);
    if(!v||v.qualification_state!=='validated'||!data.enabled||!data.activation_authorized||!data.registry_configured)return;
    const c=new AbortController();pending.current=c;setBusy(true);setNote('');
    let receipt='';
    try{
      const event=await activateVersion(t,v.version.version_id,data.revision,c.signal);if(c.signal.aborted)return;
      receipt=`Activation committed: ${event.version.version_id} · ${event.activated_at_utc} · event ${event.event_sha256}.`;
      setNote(receipt);
      setData(null);const d=await fetchModelControl(c.signal);if(!c.signal.aborted)accept(d);
    }catch(e){if(c.signal.aborted)return;setData(null);if(e instanceof AuthError&&(e.status===401||e.status===403)){notifySessionCleared();onUnauthorized();}else setNote(receipt?`${receipt} The latest state could not be reread. Read versions again.`:`${e instanceof ModelControlError?controlReason(e.code)+' ':''}Activation state unconfirmed. Read versions again; no success is inferred from a click or failed response.`);}
    finally{if(!c.signal.aborted){setBusy(false);pending.current=null;}}
  }
  return <section className="admin-data-sources" aria-label="Controlled task versions"><h3>Controlled task versions</h3>
    <p>FR42 · Local development model and probability-processing bindings. Selected candidates, qualified versions and active versions are separate states.</p>
    {busy&&<p role="status">Reading or committing version state…</p>}{note&&<p role="status">{note}</p>}
    {data&&<>
      <p>Control: {data.enabled?'enabled':'disabled (default)'}. Activation authorization: {data.activation_authorized?'granted by explicit server configuration':'not granted'}. Execution authorization: {data.execution_authorized?'granted by explicit server configuration':'not granted'}. Registry: {data.registry_configured?'configured':'not configured'}.</p>
      <p>Current revision: <code>{data.revision}</code></p>
      {(['wdl','ou','goals'] as const).map(t=>{const list=data.candidates.filter(c=>c.version.task===t),chosen=list.find(c=>c.version.version_id===selected[t]),active=data.active[t];return <article className="data-source-card" key={t} aria-label={`${TASK_LABELS[t]} controlled versions`}>
        <h4>{TASK_LABELS[t]}</h4><p>Active binding: {active?`${active.version_id} · activated ${active.activated_at_utc}`:'None established'}</p>
        {active&&<><p>Active binding qualification now: {active.qualification_current?'still backed by matching qualification':'blocked for future jobs'}.</p>{active.blocking_reasons.map(r=><p key={r}>{controlReason(r)}</p>)}</>}
        <label>{TASK_LABELS[t]} version<select disabled={busy} value={selected[t]} onChange={e=>{setSelected(old=>({...old,[t]:e.target.value}));setNote('');}}>
          {!list.length&&<option value="">No server-known compatible version</option>}{list.map(c=><option key={c.version.version_id} value={c.version.version_id}>{c.version.version_id}</option>)}
        </select></label>
        {chosen&&<><p>Selection: {chosen.version.training?'unselected training candidate':'development candidate'}. Activation eligibility: <strong>{chosen.qualification_state}</strong>. Review: {chosen.version.review_state} (historical). Evidence: {chosen.version.evidence_kind==='synthetic_test'?'Synthetic test only':chosen.version.training?'Job-owned training output':'Retained candidate metadata'}.</p>
          {chosen.version.training&&<p>Training job {chosen.version.training.job_id} · original administrator {chosen.version.training.administrator} · completed {chosen.version.training.completed_at_utc}. Fitted graph inspection is not performed by metadata handoff.</p>}
          {chosen.review&&<section aria-label={`${chosen.version.task==='wdl'?'WDL':chosen.version.task==='ou'?'O/U':'Goals'} review evidence`}><h5>{chosen.version.task==='wdl'?'WDL':chosen.version.task==='ou'?'O/U':'Goals'} review evidence</h5>
            <p>Technical inspection: <strong>{chosen.review.technical_inspection.state==='passed'?'passed':chosen.review.technical_inspection.state==='invalid'?'unverified':'not configured'}</strong>.</p>
            {chosen.review.technical_inspection.state==='passed'&&chosen.review.qualification_decision.state==='missing'&&<p>Technical inspection passed; model qualification not established.</p>}
            <p>Qualification decision: {chosen.review.qualification_decision.state==='passed'?'passed':chosen.review.qualification_decision.state==='invalid'?'unverified':'not established'}. Activation approval: {chosen.review.activation_approval.state==='approved'?'approved':chosen.review.activation_approval.state==='invalid'?'unverified':'not established'}.</p>
            <p>Runtime support: {chosen.review.runtime_support.state}. {chosen.review.runtime_support.reason?controlReason(chosen.review.runtime_support.reason):'Trusted runtime metadata supports this candidate. Real runtime and activation acceptance remain separate.'}</p>
            <p>The immutable handoff remains awaiting_review and artifact_contained_uninspected. Current review evidence is separate from that historical declaration.</p>
            {chosen.review.technical_inspection.completed_at_utc&&<p>Inspection completed {chosen.review.technical_inspection.completed_at_utc} · capture {chosen.review.technical_inspection.capture_sha256} · fitted state {chosen.review.technical_inspection.fitted_state_sha256}.</p>}
            {chosen.review.technical_inspection.evidence&&<details><summary>Authenticated inspection references</summary><dl>{Object.entries(chosen.review.technical_inspection.evidence).map(([role,ref])=><div key={role}><dt>{role}</dt><dd>{ref.id} · {ref.sha256}</dd></div>)}</dl></details>}
            {(['qualification_decision','activation_approval'] as const).map(field=>{const ref=chosen.review![field].reference;return ref?<p key={field}>{field==='qualification_decision'?'Qualification decision':'Activation approval'} reference: {ref.id} · {ref.sha256}.</p>:null;})}
          </section>}
          <dl><dt>Model / processing</dt><dd>{chosen.version.model_id} · {chosen.version.processing}{t==='goals'?' · Poisson and Poisson-derived outputs':''}</dd>
            <dt>Bound model version</dt><dd>{chosen.version.model_version_id}</dd><dt>Task configuration SHA-256</dt><dd>{chosen.version.configuration_sha256}</dd>
            <dt>Model artifact SHA-256</dt><dd>{chosen.version.artifact_sha256}</dd><dt>Version content SHA-256</dt><dd>{chosen.version.content_sha256}</dd>
            <dt>Feature configuration</dt><dd>{chosen.version.feature_configuration_version} · {chosen.version.feature_set} · {chosen.version.features.length} ordered input columns</dd>
            <dt>Feature configuration SHA-256</dt><dd>{chosen.version.feature_configuration_sha256}</dd>
            <dt>Preprocessing source SHA-256</dt><dd>{chosen.version.preprocessing_source_sha256??unknown}</dd>
            <dt>Evaluation association</dt><dd>{chosen.version.evaluation.id} · {chosen.version.evaluation.stage} · {chosen.version.evaluation.sha256??unknown}</dd>
            <dt>Qualification evidence</dt><dd>{chosen.version.qualification?`${chosen.version.qualification.id} · ${chosen.version.qualification.sha256}`:unknown}</dd>
            <dt>Activation approval evidence</dt><dd>{chosen.version.approval?`${chosen.version.approval.id} · ${chosen.version.approval.sha256}`:unknown}</dd></dl>
          {t==='ou'&&<p>Sigmoid belongs to the bound O/U base classifier and fitted preprocessing; it is not a separate switch.</p>}
          <details><summary>Bound input feature order</summary><ol>{chosen.version.features.map(name=><li key={name}>{name}</li>)}</ol></details>
          <ul aria-label={`${TASK_LABELS[t]} activation blockers`}>{chosen.blocking_reasons.map(r=><li key={r}>{controlReason(r)}</li>)}</ul>
        </>}
        {data.enabled&&<button type="button" disabled={busy||!data.activation_authorized||!data.registry_configured||chosen?.qualification_state!=='validated'} onClick={()=>{void activate(t);}}>Activate {TASK_LABELS[t]} bound version</button>}
      </article>;})}
      <h4>Activation history</h4>
      {!data.events.length?<p>No committed activation events are recorded. Selected candidates are not active versions.</p>:<ol aria-label="Committed activation events">{data.events.map(e=><li key={e.event_sha256}>
        {e.sequence} · {TASK_LABELS[e.task]} · {e.version.version_id} · {e.activated_at_utc} · administrator {e.administrator} · {e.version.evidence_kind==='synthetic_test'?'Synthetic test activation':'Controlled activation event'}<br/>
        Configuration {e.version.configuration_sha256} · model {e.version.artifact_sha256} · processing {e.version.processing} · event {e.event_sha256}
        {e.review_snapshot&&<p>Frozen {e.task==='wdl'?'WDL':e.task==='ou'?'O/U':'Goals'} review: proof {e.review_snapshot.review_proof_sha256} · qualification {e.review_snapshot.qualification.id} / {e.review_snapshot.qualification.sha256} · activation approval {e.review_snapshot.activation_approval.id} / {e.review_snapshot.activation_approval.sha256}. These references do not change with later reviews.</p>}
      </li>)}</ol>}
      <p>History is bounded to {data.history_limit} immutable events. Full history is shown; reaching the limit blocks new activation rather than deleting events.</p>
    </>}
    <button disabled={busy} type="button" onClick={()=>{void read();}}>Read controlled versions</button>
    <p>Reads never load models, refresh data, fit calibration, register versions or activate anything. Metrics do not grant approval. Activation does not authorize Gate, final testing, training, serving or publication. Existing jobs and saved forecasts retain their original binding. Development preview / Not publishable. Predictions remain unavailable; the strict snapshot remains unpassed.</p>
  </section>;
}
