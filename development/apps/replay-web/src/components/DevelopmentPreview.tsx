import { useEffect, useRef, useState } from 'react';
import { getPreview, previewReason, refreshPreviewData } from '../api/development-preview';
import type { Preview } from '../api/development-preview';
import type { UpcomingFixture } from '../api/upcoming';
import {PreviewOutput} from './PreviewOutput';
import {saveDevelopmentPreview} from '../api/development-history';
import type {SaveReceipt} from '../api/development-history';
import {useProtectedPreviewSession} from '../hooks/useProtectedPreviewSession';
import {CurrentPreviewLimitations} from './CurrentPreviewLimitations';
import {CurrentProcessingContext} from './CurrentProcessingContext';

export function DevelopmentPreview({fixture,onInputsChanging,onRefreshed}:{fixture:UpcomingFixture;onInputsChanging:()=>void;onRefreshed:()=>Promise<void>}) {
  const [data,setData]=useState<Preview|null>(null); const [busy,setBusy]=useState(false); const [note,setNote]=useState('');
  const pending=useRef<AbortController|null>(null);
  const strict=data?.execution_scope==='local_strict_forecast';
  const [saved,setSaved]=useState<SaveReceipt|null>(null);const [saving,setSaving]=useState(false);const [saveNote,setSaveNote]=useState('');
  useProtectedPreviewSession(data!==null||saved!==null,()=>{pending.current?.abort();setData(null);setSaved(null);setSaving(false);setBusy(false);setNote('Administrator session ended or could not be confirmed. Please sign in again.');setSaveNote('');});
  useEffect(()=>()=>{pending.current?.abort();},[]);
  useEffect(()=>{
    const fetched=data?.data_fetched_at_utc;
    if(!fixture.kickoff_at_utc || (!strict && !fetched)) return;
    const kickoff=Date.parse(fixture.kickoff_at_utc);
    const deadline=!strict && fetched ? Math.min(Date.parse(fetched)+300_000,kickoff) : kickoff;
    const expire=()=>{pending.current?.abort();setData(null);setSaved(null);setSaving(false);setSaveNote('');setNote(strict
      ? 'The match has started. The saved prediction is available in administrator history.'
      : 'The development preview is no longer current. Refresh data and recheck preparation.');};
    const remaining=deadline-Date.now();
    if(remaining<=0) {expire();return;}
    const timer=window.setTimeout(expire,Math.min(remaining,2_147_483_647));
    return ()=>window.clearTimeout(timer);
  },[data,fixture.kickoff_at_utc,strict]);
  async function action(refresh=false) {
    pending.current?.abort(); const controller=new AbortController(); pending.current=controller;
    setData(null);setSaved(null);setSaveNote('');setNote('');setBusy(true);
    if(refresh) onInputsChanging();
    try {
      if(refresh) {
        const result=await refreshPreviewData(fixture,controller.signal); if(controller.signal.aborted) return;
        setNote(result.state==='refreshed'?'Data refreshed. Recheck preparation, then generate a development preview.':previewReason(result.reason_code));
        if(result.state==='refreshed') await onRefreshed();
      } else {
        let result=await getPreview(fixture,controller.signal,true);
        const started=Date.now();
        while(result.state==='running'||result.state==='saving') {
          if(controller.signal.aborted) return;
          setNote(result.state==='saving'?'Saving development preview… Waiting for the database commit.':'Generating development preview…');
          await new Promise<void>(resolve=>window.setTimeout(resolve,500));
          if(controller.signal.aborted) return;
          if(Date.now()-started>125_000) throw new Error('Development preview timed out. No current output is available.');
          result=await getPreview(fixture,controller.signal);
        }
        if(!controller.signal.aborted) {setData(result);setSaved(result.save_receipt??null);setNote(previewReason(result.reason_code));}
      }
    } catch(error) {if(!controller.signal.aborted) {setData(null);setNote(error instanceof Error?error.message:'The request failed. No current output is available.');}}
    finally {if(!controller.signal.aborted) setBusy(false);}
  }
  async function save() {
    if(!data?.execution_id)return;
    pending.current?.abort();const controller=new AbortController();pending.current=controller;
    setSaved(null);setSaveNote('');setSaving(true);
    try {
      const receipt=await saveDevelopmentPreview(fixture.provider_match_id,data.execution_id,controller.signal);
      if(!controller.signal.aborted){
        setSaved(receipt);setSaveNote('The same execution was saved. The database commit was confirmed.');setNote('');
        try {
          const result=await getPreview(fixture,controller.signal);
          if(!controller.signal.aborted)setData(result);
        } catch {
          if(!controller.signal.aborted)setSaveNote('The database commit was confirmed. Open the saved record to review it.');
        }
      }
    } catch(error){if(!controller.signal.aborted){setSaved(null);setSaveNote(error instanceof Error?error.message:'Saving was not confirmed.');}}
    finally{if(!controller.signal.aborted)setSaving(false);}
  }
  return <section className="panel" aria-label="Development preview">
    <h3>Development preview</h3>
    <p className="small">Local development mode only. The server checks the selected match; one model task can run at a time. Each completed development preview is saved automatically before success is reported; it is not a publishable prediction.</p>
    <div className="view-navigation"><button type="button" disabled={busy||saving} onClick={()=>{void action(true);}}>Refresh data (admin)</button>
      <button type="button" disabled={busy||saving} onClick={()=>{void action();}}>Generate development preview</button></div>
    {(busy||note)&&<p role="status">{busy&&!note?'Contacting the development server…':note}</p>}
    {data&&!strict&&<CurrentPreviewLimitations key={`limitations-${data.execution_id??data.state}-${data.input_revision??'unknown'}`} fixture={fixture} data={data}/>}
    {data&&<PreviewOutput data={data}/>}
    {data&&<CurrentProcessingContext key={`processing-${fixture.provider_match_id}-${data.execution_id??data.state}-${data.input_revision??'unknown'}`} fixture={fixture} data={data}/>}
    {data&&(['complete','partial','save_failed'].includes(data.state))&&<div className="panel">
      {data.state==='save_failed'&&!saved&&<button type="button" disabled={saving||busy||!data.execution_id} onClick={()=>{void save();}}>{saving?'Saving development preview…':'Retry saving this execution'}</button>}
      <p role="status">{saveNote||(saving?'Saving… Waiting for the database commit.':saved?'Saved automatically. The database commit was confirmed.':'Database saving was not confirmed.')}</p>
      {saved&&<p>Record {saved.record_id} · Saved {saved.saved_at_utc}. <a href={`?view=development-history&record=${saved.record_id}`}>{strict?'View saved local strict prediction':'View saved development preview'}</a></p>}
    </div>}
  </section>;
}
