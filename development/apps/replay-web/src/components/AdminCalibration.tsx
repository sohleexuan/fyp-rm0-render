import {useEffect,useId,useRef,useState} from 'react';
import {AuthError} from '../api/admin';
import {CALIBRATION_ISSUES,fetchCalibration} from '../api/admin-calibration';
import type {CalibrationAssessment,CalibrationTask} from '../api/admin-calibration';
import {useProtectedPreviewSession} from '../hooks/useProtectedPreviewSession';
import './admin-calibration.css';

const TITLE='Retrospective calibration assessment — validation selection';
const METRICS:Record<string,string>={log_loss:'Log Loss',accuracy:'Accuracy',macro_f1:'Macro-F1',brier:'Brier Score',f1:'Over F1',roc_auc:'ROC AUC'};
const exact=(value:number|null)=>value===null?'Not observed':String(value);

function ReliabilityPlot({task,event}:{task:CalibrationTask;event:string}){
  const id=useId(),x=(p:number)=>62+p*350,y=(p:number)=>344-p*310;
  const descriptor=task.events.find(e=>e.event===event)!;
  return <figure className="calibration-figure">
    <svg viewBox="0 0 450 410" role="img" aria-labelledby={`${id}-title`} aria-describedby={`${id}-description`}>
      <title id={`${id}-title`}>{descriptor.label} reliability scatter plot</title>
      <desc id={`${id}-description`}>Retained mean predicted probability on the horizontal axis and observed frequency on the vertical axis, both zero to one. Raw circles and sigmoid diamonds; no connecting lines. Dashed diagonal is y equals x. Empty bins have no plotted point.</desc>
      {[0,.25,.5,.75,1].map(t=><g key={t}><line className="calibration-grid" x1={x(t)} y1={y(0)} x2={x(t)} y2={y(1)}/><line className="calibration-grid" x1={x(0)} y1={y(t)} x2={x(1)} y2={y(t)}/><text x={x(t)} y={365} textAnchor="middle">{t}</text><text x={48} y={y(t)+4} textAnchor="end">{t}</text></g>)}
      <line className="calibration-reference" x1={x(0)} y1={y(0)} x2={x(1)} y2={y(1)}/>
      <text x={235} y={395} textAnchor="middle">Mean predicted probability</text><text transform="translate(16,190) rotate(-90)" textAnchor="middle">Observed frequency</text>
      {task.variants.map(series=>series.bins[event].filter(b=>b.count>0).map(b=>{
        const label=`${series.variant==='raw'?'Raw':'Sigmoid'}, bin ${b.bin}, count ${b.count}, mean probability ${b.mean_probability}, observed frequency ${b.observed_frequency}`;
        return series.variant==='raw'?<circle key={`${series.variant}-${b.bin}`} className="calibration-point calibration-raw" data-variant="raw" data-bin={b.bin} role="img" aria-label={label} cx={x(b.mean_probability!)} cy={y(b.observed_frequency!)} r={5}><title>{label}</title></circle>
          :<rect key={`${series.variant}-${b.bin}`} className="calibration-point calibration-sigmoid" data-variant="sigmoid" data-bin={b.bin} role="img" aria-label={label} x={x(b.mean_probability!)-4.5} y={y(b.observed_frequency!)-4.5} width={9} height={9} transform={`rotate(45 ${x(b.mean_probability!)} ${y(b.observed_frequency!)})`}><title>{label}</title></rect>;
      }))}
    </svg>
    <figcaption><span className="calibration-legend-raw">○ Raw</span> <span className="calibration-legend-sigmoid">◆ Sigmoid</span> <span>┄ y=x reference</span></figcaption>
  </figure>;
}

export function AdminCalibration({onUnauthorized}:{onUnauthorized:()=>void}){
  const [data,setData]=useState<CalibrationAssessment|null>(null),[loading,setLoading]=useState(false),[failed,setFailed]=useState(false);
  const [taskId,setTask]=useState<'wdl'|'ou'>('wdl'),[event,setEvent]=useState('H');
  const pending=useRef<AbortController|null>(null),heading=useId();
  useEffect(()=>()=>pending.current?.abort(),[]);
  useProtectedPreviewSession(loading||data!==null,()=>{pending.current?.abort();setData(null);setLoading(false);setFailed(false);});
  async function load(){
    pending.current?.abort();const controller=new AbortController();pending.current=controller;setData(null);setFailed(false);setLoading(true);
    try{const result=await fetchCalibration(controller.signal);if(!controller.signal.aborted){setData(result);setTask('wdl');setEvent('H');}}
    catch(error){if(!controller.signal.aborted){if(error instanceof AuthError&&error.status===401)onUnauthorized();else setFailed(true);}}
    finally{if(!controller.signal.aborted)setLoading(false);}
  }
  const task=data?.tasks.find(t=>t.task===taskId),chosen=task?.events.find(e=>e.event===event);
  return <section id="retrospective-calibration" className="admin-data-sources admin-calibration" aria-labelledby={heading}>
    <div className="calibration-header"><div><p className="section-label">FR36 / RETAINED ASSESSMENT</p><h3 id={heading}>{TITLE}</h3></div><span className="calibration-stage">{data?.state==='available'?'N=184 · retrospective':'Retrospective · metadata only'}</span></div>
    <p>Development preview / Not publishable. This is separate from saved prospective forecast performance. This cohort informed model selection and is not an independent final test.</p>
    <button type="button" disabled={loading} onClick={()=>{void load();}}>{loading?'Loading retained calibration assessment…':data?'Reload retained calibration assessment':'Load retained calibration assessment'}</button>
    {failed&&<p role="alert">Retrospective calibration metadata could not be verified or read. No curves are displayed.</p>}
    {data?.state!=='available'&&data&&<p role="status">{CALIBRATION_ISSUES[data.issue_code!]}</p>}
    {data?.state==='available'&&task&&chosen&&<>
      <div className="calibration-cohorts">
        <div><span>BASE TRAINING</span><strong>{data.training!.rows.toLocaleString('en-GB')} matches</strong><small>2015/16–2022/23</small></div>
        <div><span>SIGMOID FITTING</span><strong>{data.calibration!.rows} matches</strong><small>{data.calibration!.recorded_first_date}–{data.calibration!.recorded_last_date}</small></div>
        <div><span>LATER ASSESSMENT</span><strong>{data.assessment!.rows} matches</strong><small>{data.assessment!.recorded_first_date}–{data.assessment!.recorded_last_date}</small></div>
      </div>
      <p className="small">2023/24 cutoff: fitting before 2024-01-01; assessment on or after 2024-01-01. {data.date_meaning} Fitting-set performance is not shown.</p>
      <div className="calibration-controls">
        <label>Calibration task <select aria-label="Calibration task" value={taskId} onChange={e=>{const next=e.target.value as 'wdl'|'ou';setTask(next);setEvent(next==='wdl'?'H':'0');}}><option value="wdl">W/D/L classifier</option><option value="ou">O/U 2.5 classifier</option></select></label>
        <label>Evaluated event <select aria-label="Evaluated event" value={event} onChange={e=>setEvent(e.target.value)}>{task.events.map(e=><option key={e.event} value={e.event}>{e.label}</option>)}</select></label>
      </div>
      <p><strong>{chosen.label}: {chosen.meaning}.</strong> {chosen.positive_count} observed events / 184 assessed matches.</p>
      <p>Selected in manifest: <strong>{task.selected_model_id}</strong> ({task.selected_variant}). Selection status: {data.manifest_status}. Sigmoid is not assumed to improve every task.</p>
      <div className="calibration-assessment-grid">
        <div><ReliabilityPlot task={task} event={event}/><p className="small">{task.variants.map(v=>`${v.variant==='raw'?'Raw':'Sigmoid'}: ${v.bins[event].filter(b=>b.count>0).length} occupied bins`).join(' · ')}. Sparse series remain points, not smoothed curves.</p></div>
        <div className="calibration-metrics"><h4>Recorded comparison</h4><table><caption>Later selection assessment · N=184</caption><thead><tr><th scope="col">Metric</th><th scope="col">Raw</th><th scope="col">Sigmoid</th></tr></thead><tbody>{Object.keys(task.variants[0].metrics).filter(name=>name!=='roc_auc_reason').map(name=><tr key={name}><th scope="row">{METRICS[name]}</th>{task.variants.map(v=><td key={v.variant} title={String(v.metrics[name])}>{v.metrics[name]===null?'Unknown':v.metrics[name]!.toFixed(6)}</td>)}</tr>)}</tbody></table><p className="small">Retained fitting status: {task.fit_status}; base unchanged: {task.base_unchanged?'recorded yes':'unknown'}. These are historical records, not a new fitting check.</p></div>
      </div>
      <div className="calibration-table-region" role="region" aria-label="Ten retained reliability bins" tabIndex={0}><table><caption>Ten equal-width bins · exact retained coordinates · empty bins kept</caption><thead><tr><th scope="col">Interval</th><th scope="col">Raw count</th><th scope="col">Raw mean P</th><th scope="col">Raw observed</th><th scope="col">Sigmoid count</th><th scope="col">Sigmoid mean P</th><th scope="col">Sigmoid observed</th></tr></thead><tbody>{task.variants[0].bins[event].map((b,i)=><tr key={b.bin}><th scope="row">[{b.lower.toFixed(1)}, {b.upper.toFixed(1)}{b.upper_inclusive?']':')'}</th>{task.variants.map(v=>{const row=v.bins[event][i];return <Cell key={v.variant} count={row.count} mean={row.mean_probability} frequency={row.observed_frequency}/>;})}</tr>)}</tbody></table></div>
      <p className="small">{data.binning.rule} Null coordinates mean no observations; they are omitted from the scatter plot. Points use retained mean probabilities, not bin midpoints.</p>
      <p><strong>Poisson sigmoid calibration: Not applicable.</strong> No sigmoid is applied to goal rates or goal distributions.</p>
      <details><summary>Source identity and evidence limits</summary><p>Read at {data.read_at_utc}. Fitting, publication and activation timestamps: Unknown. Read time is not any of those events.</p><p>Same-cohort evidence comes from recorded routing and common provenance. Per-configuration match rosters and row-level probabilities are not retained here; no independent cohort reconstruction is claimed.</p><p>Source alignment observations are dated {data.source_alignment.audit_date}. Source bytes are not checked at request time. These known differences do not mean the adopted JSON summaries are inconsistent.</p><ul>{data.source_alignment.observations.map(o=><li key={o.source_name}>{o.source_name}: audit-observed {o.observed_sha256}; run-recorded {o.recorded_sha256}.</li>)}</ul><p>Recorded working tree dirty: {String(data.recorded_working_tree_dirty)}. Retained flags: final test authorized {String(data.recorded_final_test_authorized)}, final test unopened {String(data.recorded_final_test_unopened)}. These flags grant no execution permission.</p><ul>{Object.entries(data.metadata).map(([name,m])=><li key={name}>{name}: {m.state} · SHA-256 {m.sha256}</li>)}</ul><p>Only selected components have artifact digests in this view. Counterpart bins do not establish a separately authenticated model binary. No rebinning, uncertainty bands or per-match data are available.</p></details>
    </>}
  </section>;
}

function Cell({count,mean,frequency}:{count:number;mean:number|null;frequency:number|null}){return <><td>{count}</td><td>{exact(mean)}</td><td>{exact(frequency)}</td></>;}
