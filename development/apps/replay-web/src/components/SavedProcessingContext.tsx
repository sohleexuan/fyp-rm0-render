import {useEffect,useRef,useState} from 'react';
import type {SavedRecord} from '../api/development-history';
import {AuthError,notifySessionCleared} from '../api/admin';
import {CALIBRATION_ISSUES,fetchCalibration} from '../api/admin-calibration';
import type {CalibrationAssessment} from '../api/admin-calibration';
import {useProtectedPreviewSession} from '../hooks/useProtectedPreviewSession';
import {savedProcessing,correspondingAssessment,savedVersionAssociation} from './saved-processing-context';

const titles={wdl:'W/D/L classifier',ou:'O/U 2.5 classifier',goals:'Poisson expected goals'};
export function SavedProcessingContext({record}:{record:SavedRecord}){
  const [data,setData]=useState<CalibrationAssessment|null>(null),[loading,setLoading]=useState(false),[error,setError]=useState('');
  const pending=useRef<AbortController|null>(null);
  useEffect(()=>{setData(null);setLoading(false);setError('');return()=>pending.current?.abort();},[record.record_id,record.content_sha256]);
  useProtectedPreviewSession(loading||data!==null,()=>{pending.current?.abort();setData(null);setLoading(false);setError('Administrator session ended or could not be confirmed. Sign in again to read assessment evidence.');});
  const saved={wdl:savedProcessing(record,'wdl'),ou:savedProcessing(record,'ou'),goals:savedProcessing(record,'goals')};
  async function load(){
    pending.current?.abort();const controller=new AbortController();pending.current=controller;setData(null);setError('');setLoading(true);
    try{const result=await fetchCalibration(controller.signal);if(!controller.signal.aborted)setData(result);}
    catch(failure){if(!controller.signal.aborted){
      if(failure instanceof AuthError&&(failure.status===401||failure.status===403))notifySessionCleared();
      else setError('Retrospective calibration evidence could not be verified or read. Saved probabilities and rates are unchanged.');
    }}finally{if(!controller.signal.aborted)setLoading(false);}
  }
  return <section className="panel" aria-label="Saved probability processing context">
    <div className="panel-heading"><h4>Saved probability processing and calibration context</h4><span className="badge badge-subtle">Development preview / Not publishable</span></div>
    <p>Processing recorded at execution and corresponding assessment availability are separate. The probability tables and goal rates above remain the saved values; this section does not transform or calibrate them.</p>
    <SavedVersionAssociation record={record}/>
    {record.document.evidence_kind==='synthetic_test'&&<p><strong>Synthetic test record — not evidence of real probability processing.</strong></p>}
    {(['wdl','ou','goals'] as const).map(task=>{
      const context=saved[task],match=task==='goals'?null:correspondingAssessment(context,task,data);
      return <section key={task} aria-label={`${titles[task]} saved processing`}>
        <h5>{titles[task]}</h5><p className="small">Saved task status: {record.document.preview.tasks?.[task]?.status??'Not retained'} · Model: <code>{context.model_id}</code></p>
        <p>Execution evidence: <strong>{context.state}</strong>. {context.message}</p>
        {match&&<p role="status">{error&&match.state==='not_checked'?'Corresponding calibration evaluation is unverified; the latest read could not be confirmed.':match.message}</p>}
        {match?.state==='matched'&&<>
          <p>{task==='wdl'?'The matched retrospective selection assessment supports retaining this raw W/D/L configuration.':'The matched retrospective selection assessment selected this sigmoid O/U configuration.'} This does not establish good calibration, accuracy or guaranteed outcomes.</p>
          <p className="small">Selected {match.variant.model_id} · {match.variant.variant} · Artifact SHA-256: {match.variant.artifact_sha256}<br/>
            Retained assessment Log Loss: raw {String(match.task.variants.find(v=>v.variant==='raw')!.metrics.log_loss)}; sigmoid {String(match.task.variants.find(v=>v.variant==='sigmoid')!.metrics.log_loss)}. N={data!.assessment!.rows}, recorded match dates {data!.assessment!.recorded_first_date}–{data!.assessment!.recorded_last_date}.</p>
        </>}
        {task==='goals'&&<p className="small">Classifier calibration assessment: Not applicable to Poisson rates or distributions. No classifier reliability curve is attributed to this task.</p>}
      </section>;
    })}
    <button type="button" disabled={loading||!(['wdl','ou'] as const).some(t=>saved[t].state==='recorded')} onClick={()=>void load()}>{loading?'Checking corresponding calibration assessment…':data?'Recheck corresponding calibration assessment':'Check corresponding calibration assessment'}</button>
    {loading&&<p role="status">Reading existing retrospective assessment metadata…</p>}
    {error&&<p role="alert">{error}</p>}
    {data&&data.state!=='available'&&<p role="status">{CALIBRATION_ISSUES[data.issue_code!]}</p>}
    {data?.state==='available'&&<>
      <p>Retrospective source context: training reference {data.training!.rows.toLocaleString('en-GB')} rows; sigmoid fitting {data.calibration!.rows} rows; later selection assessment {data.assessment!.rows} rows. The 2023/24 split cutoff is {data.calibration!.cutoff}: fitting before it, assessment on or after it.</p>
      <p className="small">This assessment cohort ({data.dataset_version}) is separate from the saved match input snapshot ({record.document.input.dataset_version}). Dataset identifiers are not required to be equal. This is retrospective model-selection evidence, not independent final-test or prospective forecast performance. {data.date_meaning}</p>
      <p className="small">Sparse bins remain sparse: ten retained equal-width bins, null empty-bin coordinates, no smoothing or invented curves. {data.binning.rule} Sigmoid processing alone does not demonstrate calibration quality. Manifest status {data.manifest_status} is not activation or publication approval.</p>
      <p className="small">Metadata integrity is limited to the retained pinned summaries. Source-alignment observations are dated {data.source_alignment.audit_date}; source bytes are not checked at request time. Per-configuration rosters and row-level probabilities are not retained here; no independent cohort reconstruction is claimed.</p>
      <details className="disclosure"><summary>Retrospective assessment source context and limitations</summary>
        <p>Training: 2015/16–2022/23. Fitting: {data.calibration!.recorded_first_date}–{data.calibration!.recorded_last_date}. Assessment: {data.assessment!.recorded_first_date}–{data.assessment!.recorded_last_date}. These are recorded match dates, not fitting/publication times.</p>
        <p>Metadata read at {data.read_at_utc}. Fitting, publication and activation timestamps: Unknown. Read time is not any of those events.</p>
        <ul>{Object.entries(data.metadata).map(([name,m])=><li key={name}>{name}: {m.state} · SHA-256 {m.sha256}</li>)}</ul>
        <p>Only selected components have authenticated artifact digests in this assessment. Counterpart bin summaries do not authenticate another binary. Full raw/sigmoid metrics, events, bins and dated source-alignment observations remain in the existing FR36 area.</p>
      </details>
    </>}
    <p><a href="/?view=admin#retrospective-calibration">Open FR36 reliability diagrams in Admin</a></p>
    <p className="small">Sign in if required, then load the retained calibration assessment and select W/D/L or O/U. This link alone does not establish a match to this record. No curves are constructed from saved matches. The original strict snapshot has not passed; predictions_available=false.</p>
  </section>;
}

function SavedVersionAssociation({record}:{record:SavedRecord}){
  const association=savedVersionAssociation(record);
  return <section aria-label="Saved controlled version association">
    <h5>Version and review association at execution</h5>
    {association.state==='unknown'?<p>{association.message}</p>:<>
      <p>Frozen saved association metadata; this does not check current approval or authorize execution. Current active versions are not substituted.</p>
      {association.synthetic&&<p>Synthetic association metadata only; not real model execution evidence.</p>}
      <p className="small">Registry revision: {association.registry_revision}<br/>Captured pin: {association.pin_sha256}</p>
      {association.tasks.map(({task,version,event,qualification,approval})=><section key={task} aria-label={task+' saved version association'}>
        <p><strong>{task}</strong> · Controlled version: {version.version_id}<br/>Model version: {version.model_version_id}<br/>
          Processing: {version.processing} · Configuration SHA-256: {version.configuration_sha256}</p>
        <p>Qualification: {qualification?qualification.id+' / '+qualification.sha256:'Unknown / not recorded'}<br/>
          Activation approval: {approval?approval.id+' / '+approval.sha256:'Unknown / not recorded'}</p>
        {event?<p className="small">Captured activation: {event.event_sha256} · {event.activated_at_utc}
          {event.review_snapshot&&<><br/>Frozen review proof: {event.review_snapshot.review_proof_sha256}</>}</p>:
          <p className="small">Activation event and review snapshot: Unknown / not recorded in this legacy pin.</p>}
      </section>)}
    </>}
  </section>;
}
