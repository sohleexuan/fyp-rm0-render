import {useCallback,useEffect,useRef,useState} from 'react';
import {allowGeneralViewing,getDevelopmentHistory,getDevelopmentRecord,linkDevelopmentResult} from '../api/development-history';
import type {HistoryFilters,HistoryList,HistoryOptions,SavedRecord} from '../api/development-history';
import {useProtectedPreviewSession} from '../hooks/useProtectedPreviewSession';
import {PreviewOutput} from '../components/PreviewOutput';
import {VerifiedResult} from '../components/VerifiedResult';
import {WdlExplanation} from '../components/WdlExplanation';
import {OuExplanation} from '../components/OuExplanation';
import {PoissonExplanation} from '../components/PoissonExplanation';
import {SavedExplanation} from '../components/SavedExplanation';
import {RetainedTeamComparison} from '../components/RetainedTeamComparison';
import {SavedProcessingContext} from '../components/SavedProcessingContext';
import {RetainedLimitationNotice} from '../components/RetainedLimitationNotice';
import {utcLabel} from '../api/upcoming';

type HistoryQuery=HistoryFilters&{page:number};
function positive(value:string|null){const n=Number(value);return Number.isSafeInteger(n)&&n>0?n:null;}
function locationQuery():HistoryQuery{const p=new URLSearchParams(location.search);return {page:Math.min(positive(p.get('page'))??1,100000),match_id:positive(p.get('match_id')),team_id:positive(p.get('team_id'))};}
function historyUrl(query:HistoryQuery,id:string|null){const p=new URLSearchParams({view:'development-history'});if(query.match_id)p.set('match_id',String(query.match_id));if(query.team_id)p.set('team_id',String(query.team_id));if(query.page>1)p.set('page',String(query.page));if(id)p.set('record',id);return `?${p}`;}

function GeneralViewing({record}:{record:SavedRecord}){
  const [visible,setVisible]=useState(record.general_viewing===true);
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState('');
  const pending=useRef<AbortController|null>(null);
  useEffect(()=>()=>pending.current?.abort(),[]);
  async function allow(){
    if(pending.current||visible)return;
    const request=new AbortController();
    pending.current=request;
    setBusy(true);
    setMessage('');
    try{
      await allowGeneralViewing(record,request.signal);
      if(!request.signal.aborted)setVisible(true);
    }catch{
      if(!request.signal.aborted)setMessage('Could not confirm general viewing. Reopen the record to check its status.');
    }finally{
      if(!request.signal.aborted)setBusy(false);
      pending.current=null;
    }
  }
  return <section aria-label="General viewing">
    {visible?<p role="status">Available in Saved predictions.</p>:<>
      <p>Allow visitors to read this record in Saved predictions.</p>
      <button type="button" disabled={busy} onClick={()=>void allow()}>Allow general viewing</button>
    </>}
    {message&&<p role="alert">{message}</p>}
  </section>;
}

export function DevelopmentHistoryPage(){
  const [query,setQuery]=useState<HistoryQuery>(locationQuery);const {page,match_id,team_id}=query;
  const [options,setOptions]=useState<HistoryOptions|null>(null);const [list,setList]=useState<HistoryList|null>(null);const [record,setRecord]=useState<SavedRecord|null>(null);
  const [selected,setSelected]=useState<string|null>(()=>new URLSearchParams(location.search).get('record'));
  const [linking,setLinking]=useState(false);const [linkMessage,setLinkMessage]=useState<{error:boolean;text:string}|null>(null);
  const linkPending=useRef<AbortController|null>(null);
  const [loading,setLoading]=useState(false);const [detailLoading,setDetailLoading]=useState(false);const [error,setError]=useState('');
  const pending=useRef<AbortController|null>(null);const detailPending=useRef<AbortController|null>(null);
  useProtectedPreviewSession(list!==null||record!==null,()=>{pending.current?.abort();detailPending.current?.abort();linkPending.current?.abort();setLinking(false);setLinkMessage(null);setList(null);setOptions(null);setRecord(null);setSelected(null);setLoading(false);setDetailLoading(false);setError('Administrator session ended or could not be confirmed. Please sign in again.');});
  const load=useCallback(async()=>{
    pending.current?.abort();const controller=new AbortController();pending.current=controller;
    setList(null);setLoading(true);setError('');
    try{const result=await getDevelopmentHistory(page,controller.signal,{match_id,team_id});if(!controller.signal.aborted){setList(result);setOptions(result.filter_options);}}
    catch(failure){if(!controller.signal.aborted){detailPending.current?.abort();linkPending.current?.abort();setLinking(false);setLinkMessage(null);setRecord(null);setDetailLoading(false);setError(failure instanceof Error?failure.message:'Development history could not be read.');}}
    finally{if(!controller.signal.aborted)setLoading(false);}
  },[page,match_id,team_id]);
  useEffect(()=>{void load();return()=>pending.current?.abort();},[load]);
  useEffect(()=>{
    detailPending.current?.abort();linkPending.current?.abort();setLinking(false);setLinkMessage(null);setRecord(null);setDetailLoading(false);
    if(!selected)return;
    const controller=new AbortController();detailPending.current=controller;setDetailLoading(true);setError('');
    void getDevelopmentRecord(selected,controller.signal).then(value=>{if(!controller.signal.aborted)setRecord(value);})
      .catch(failure=>{if(!controller.signal.aborted)setError(failure instanceof Error?failure.message:'The development record could not be read.');})
      .finally(()=>{if(!controller.signal.aborted)setDetailLoading(false);});
    return()=>{controller.abort();linkPending.current?.abort();};
  },[selected,page,match_id,team_id]);
  function choose(id:string|null){if(id===selected)return;detailPending.current?.abort();linkPending.current?.abort();setLinking(false);setLinkMessage(null);setRecord(null);setDetailLoading(false);setSelected(id);window.history.replaceState(null,'',historyUrl(query,id));}
  function navigate(next:HistoryQuery){pending.current?.abort();detailPending.current?.abort();linkPending.current?.abort();setLinking(false);setLinkMessage(null);setList(null);setRecord(null);setDetailLoading(false);setSelected(null);setError('');setQuery(next);window.history.replaceState(null,'',historyUrl(next,null));}
  function changePage(next:number){navigate({...query,page:next});}
  useEffect(()=>{
    function restore(){
      const next=locationQuery();const id=new URLSearchParams(location.search).get('record');
      const changed=next.page!==page||next.match_id!==match_id||next.team_id!==team_id;
      if(changed){pending.current?.abort();setList(null);setQuery(next);}
      if(changed||id!==selected){detailPending.current?.abort();linkPending.current?.abort();setLinking(false);setLinkMessage(null);setRecord(null);setDetailLoading(false);setSelected(id);setError('');}
    }
    window.addEventListener('popstate',restore);return()=>window.removeEventListener('popstate',restore);
  },[page,match_id,team_id,selected]);
  async function linkResult(){
    if(!record||linking)return;
    linkPending.current?.abort();const controller=new AbortController();linkPending.current=controller;setLinking(true);setLinkMessage(null);
    try{
      const receipt=await linkDevelopmentResult(record,controller.signal);if(controller.signal.aborted)return;
      setRecord({...record,result_status:receipt.result_status});
      setLinkMessage({error:receipt.state==='conflict',text:receipt.state==='linked'?'Verified result linked. The database commit was confirmed.':receipt.state==='already_linked'?'Already linked. The original result and association were returned.':'Result conflict recorded. The original information was not overwritten.'});
      await load();
    }catch(failure){if(!controller.signal.aborted)setLinkMessage({error:true,text:failure instanceof Error?failure.message:'The result could not be linked.'});}
    finally{if(!controller.signal.aborted)setLinking(false);}
  }
  const matchLabel=options?.matches.find(m=>m.provider_match_id===match_id)?.label??`Match ${match_id}`;
  const teamLabel=options?.teams.find(t=>t.provider_id===team_id)?.name??`Team ${team_id}`;
  const strict=record?.document.local_strict_prediction;
  return <section aria-label="Development preview history">
    <h2>Development preview history</h2><p>Immutable development records · Not publishable. These are historical snapshots, not current predictions. Reading history does not refresh data or run models.</p>
    <div className="filters" aria-label="History filters">
      <label>Filter by match<select value={match_id??''} onChange={e=>navigate({...query,page:1,match_id:positive(e.target.value)})}>
        <option value="">All saved matches</option>{match_id&&!options?.matches.some(m=>m.provider_match_id===match_id)&&<option value={match_id}>{matchLabel}</option>}
        {options?.matches.map(m=><option key={m.provider_match_id} value={m.provider_match_id}>{m.label}</option>)}
      </select></label>
      <label>Filter by team<select value={team_id??''} onChange={e=>navigate({...query,page:1,team_id:positive(e.target.value)})}>
        <option value="">All saved teams</option>{team_id&&!options?.teams.some(t=>t.provider_id===team_id)&&<option value={team_id}>{teamLabel}</option>}
        {options?.teams.map(t=><option key={t.provider_id} value={t.provider_id}>{t.name}</option>)}
      </select></label>
      <button type="button" disabled={!match_id&&!team_id} onClick={()=>navigate({page:1,match_id:null,team_id:null})}>Clear history filters</button>
    </div>
    <p>Current filters: {match_id?matchLabel:'All saved matches'} · {team_id?teamLabel:'All saved teams'}</p>
    <p className="small">Filter choices come from saved database records. Team matching includes home and away appearances.</p>
    {error&&<p role="alert">{error}</p>}
    <button type="button" disabled={loading} onClick={()=>{choose(null);void load();}}>Reload development history</button>
    {loading?<p role="status">Loading development history…</p>:list&&<>
      <p>Newest saved first · Saved time descending, then record ID descending · {list.total} {list.total===1?'record':'records'}.</p>
      {!list.items.length?<p>No saved development previews.</p>:<ul>{list.items.map(item=><li key={item.record_id}>
        <button type="button" aria-pressed={selected===item.record_id} onClick={()=>choose(item.record_id)}>{item.fixture.home_team.name} v {item.fixture.away_team.name} · {item.state} · {item.record_id}</button>
        <p>Generated {utcLabel(item.generated_at_utc)} · Saved {utcLabel(item.saved_at_utc)}</p>
        <VerifiedResult status={item.result_status}/>
        <p className="small">{item.evidence_kind==='local_strict_prediction'?'Local strict forecast':'Development preview'} · Not publishable{item.evidence_kind==='synthetic_test'?' · Synthetic test record':''}</p>
      </li>)}</ul>}
      <div className="view-navigation"><button type="button" disabled={page===1} onClick={()=>changePage(page-1)}>Previous history page</button><span>Page {list.page}</span><button type="button" disabled={!list.has_more} onClick={()=>changePage(page+1)}>Next history page</button></div>
    </>}
    {detailLoading&&<p role="status">Loading development record…</p>}
    {record&&<article aria-label="Saved development preview details" className="panel" style={{overflowWrap:'anywhere'}}>
      <h3>{record.document.fixture.home_team.name} v {record.document.fixture.away_team.name}</h3>
      <p>Record {record.record_id} · Execution {record.execution_id} · Saved {utcLabel(record.saved_at_utc)}</p>
      {typeof record.general_viewing==='boolean'&&<GeneralViewing key={record.record_id} record={record}/>}
      <section aria-label="Final result association">
        <h4>Final result association</h4><VerifiedResult status={record.result_status}/>
        <p className="small">Administrator action: check the retained source and link a verified final score. No data refresh or model execution occurs. General-user access is not implemented.</p>
        <button type="button" disabled={linking} onClick={()=>void linkResult()}>{linking?'Linking verified result…':'Link retained final result (admin)'}</button>
        {linkMessage&&<p role={linkMessage.error?'alert':'status'}>{linkMessage.text}</p>}
      </section>
      <p>Season {record.document.fixture.season_label} · Kickoff at generation {utcLabel(record.document.fixture.kickoff_at_utc!)}</p>
      {record.document.evidence_kind==='synthetic_test'&&<p><strong>Synthetic test record. No real model or provider was used.</strong></p>}
      {strict?<section aria-label="Strict forecast input">
        <h4>Strict forecast input</h4>
        <p>Snapshot checks passed at generation.</p>
        <dl className="evidence-times">
          <div><dt>Information cutoff</dt><dd><time dateTime={strict.input_cutoff_utc}>{strict.input_cutoff_utc}</time></dd></div>
          <div><dt>Snapshot SHA-256</dt><dd><code>{strict.feature_snapshot_sha256}</code></dd></div>
          <div><dt>Execution started</dt><dd><time dateTime={strict.execution_started_at_utc}>{strict.execution_started_at_utc}</time></dd></div>
          <div><dt>Execution completed</dt><dd><time dateTime={strict.execution_completed_at_utc}>{strict.execution_completed_at_utc}</time></dd></div>
        </dl>
      </section>:<RetainedLimitationNotice key={`limitations-${record.record_id}-${record.content_sha256}`} record={record}/>}
      <PreviewOutput data={record.document.preview} historical/>
      {!strict&&<>
      <SavedProcessingContext key={`processing-${record.record_id}-${record.content_sha256}`} record={record}/>
      <RetainedTeamComparison key={`comparison-${record.record_id}-${record.content_sha256}`} record={record}/>
      <WdlExplanation key={`wdl-${record.record_id}-${record.content_sha256}`} record={record}/>
      <OuExplanation key={`ou-${record.record_id}-${record.content_sha256}`} record={record}/>
      <PoissonExplanation key={`poisson-${record.record_id}-${record.content_sha256}`} record={record}/>
      </>}
      {record.document.version_association!==undefined&&(['wdl','ou','goals'] as const).map(task=><SavedExplanation key={`saved-${task}-${record.record_id}-${record.content_sha256}`} record={record} task={task}/>)}
      <h4>Inputs at generation</h4><p>Dataset {record.document.input.dataset_version} · Configuration {record.document.input.configuration_version}</p>
      <p className="small">Input revision {record.document.input.revision}.{!strict&&' The original strict snapshot has not passed. Source authenticity, actual completion/publication and independent history coverage remain unknown.'}</p>
      <div className="table-region" role="region" aria-label="Retained input features" tabIndex={0}><table><caption>27 raw input features in original order</caption><thead><tr><th>Feature</th><th>Value</th><th>Missing</th></tr></thead><tbody>{record.document.input.feature_names.map((name,i)=><tr key={name}><th scope="row">{name}</th><td>{record.document.input.feature_values[i]??'Missing'}</td><td>{record.document.input.feature_values[i]===null?'Yes':'No'}</td></tr>)}</tbody></table></div>
      <h4>Retained model identities</h4><ul>{Object.entries(record.document.models).map(([task,model])=><li key={task}>{model.model_id} · {model.processing} · {model.source}.{strict&&<> Registry version: {model.version_id} · Model version: {model.model_version_id}.</>} Artifact evidence: {model.artifact_evidence}; SHA-256: {model.artifact_sha256??'Unknown — no model artifact loaded for this synthetic record.'}</li>)}</ul>
    </article>}
  </section>;
}
