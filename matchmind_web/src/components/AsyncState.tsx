import { tr } from '../i18n';
import type { ReactNode } from 'react';
import { ApiError } from '../api/client';

export type LoadState<T> = { status: 'idle' } | { status: 'loading' } | { status: 'success'; data: T } | { status: 'error'; error: ApiError };
export function AsyncState<T>({ state, label, retry, children }: { state: LoadState<T>; label: string; retry: () => void; children: (data: T) => ReactNode }) {
  if (state.status === 'idle') return null;
  if (state.status === 'loading') return <div className="async-state" role="status" aria-live="polite">{tr("Loading")} {tr(label).toLowerCase()}…</div>;
  if (state.status === 'error') return <div className="async-state error-state" role="alert"><p>{state.error.message}</p><p className="small">{tr("Code:")} {state.error.code}{state.error.requestId ? ` · Request: ${state.error.requestId}` : ''}</p><button type="button" className="button button-secondary" onClick={retry}>{tr("Retry")} {tr(label).toLowerCase()}</button></div>;
  return children(state.data);
}
