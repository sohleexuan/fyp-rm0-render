import {useEffect,useRef} from 'react';
import {authRequest,notifySessionCleared} from '../api/admin';

export function useProtectedPreviewSession(active:boolean,clear:()=>void) {
  const current=useRef({active,clear});current.current={active,clear};
  useEffect(()=>{
    let pending:AbortController|null=null;
    const reset=()=>current.current.clear();
    const channel=typeof window.BroadcastChannel==='function'?new window.BroadcastChannel('fyp-development-session'):null;
    channel?.addEventListener('message',reset);
    const verify=()=>{
      if(!current.current.active)return;
      pending?.abort();pending=new AbortController();const controller=pending;
      void authRequest('session',undefined,controller.signal).catch(()=>{if(!controller.signal.aborted)notifySessionCleared();});
    };
    window.addEventListener('fyp-auth-cleared',reset);window.addEventListener('focus',verify);
    const timer=window.setInterval(verify,30_000);
    return ()=>{pending?.abort();channel?.close();window.clearInterval(timer);window.removeEventListener('fyp-auth-cleared',reset);window.removeEventListener('focus',verify);};
  },[]);
}
