import { useCallback, useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { AuthError, authRequest } from '../api/admin';
import type { AdminIdentity } from '../api/admin';
import { AdminDataSources } from '../components/AdminDataSources';
import { AdminValidationWarnings } from '../components/AdminValidationWarnings';
import { AdminModelVersions } from '../components/AdminModelVersions';
import {AdminCalibration} from '../components/AdminCalibration';

import {UpcomingPage} from './UpcomingPage';
import {ForecastJobs} from '../components/ForecastJobs';
const unavailable = 'Authentication service unavailable. Please retry.';

export function AdminPage() {
  const [identity, setIdentity] = useState<AdminIdentity | null>(null);
  const [state, setState] = useState<'loading' | 'ready' | 'unavailable'>('loading');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [showSources, setShowSources] = useState(true);
  const revision = useRef(0);
  const mutating = useRef(false);
  const invalidate = useCallback(() => { ++revision.current; }, []);
  const sessionExpired = useCallback(() => {
    invalidate(); setIdentity(null); setState('ready'); setShowSources(false);
    setError('Session expired. Please log in again.');
  }, [invalidate]);

  const restore = useCallback(async () => {
    if (mutating.current) return;
    const current = ++revision.current;
    try {
      const value = await authRequest('session');
      if (current !== revision.current) return;
      setIdentity(value); setState('ready'); setShowSources(true); setError('');
    } catch (failure) {
      if (current !== revision.current) return;
      setIdentity(null);
      if (failure instanceof AuthError && failure.status === 401) {
        setState('ready'); setError('');
      } else { setState('unavailable'); setError(unavailable); }
    }
  }, []);

  useEffect(() => {
    void restore();
    const focus = () => { void restore(); };
    window.addEventListener('focus', focus);
    return () => { invalidate(); window.removeEventListener('focus', focus); };
  }, [restore, invalidate]);

  async function login(event: FormEvent) {
    event.preventDefault();
    const usernameLength = Array.from(username).length;
    if (usernameLength < 1 || usernameLength > 128) { setError('Username must be 1–128 characters.'); return; }
    if (Array.from(password).length > 128) { setPassword(''); setError('Password must be 1–128 characters.'); return; }
    const current = ++revision.current;
    mutating.current = true; setBusy(true); setError('');
    try {
      const value = await authRequest('login', {username, password});
      if (current === revision.current) { setIdentity(value); setShowSources(true); }
    } catch (failure) {
      if (current === revision.current) setError(failure instanceof AuthError && failure.status === 401
        ? 'Invalid username or password.' : failure instanceof AuthError && failure.status === 429
          ? 'Too many failed attempts. Try again later.' : unavailable);
    } finally { setPassword(''); setBusy(false); mutating.current = false; }
  }

  async function logout() {
    const current = ++revision.current;
    setShowSources(false);
    mutating.current = true; setBusy(true); setError('');
    try {
      await authRequest('logout');
      if (current === revision.current) { setIdentity(null); setState('ready'); }
    } catch (failure) {
      if (current === revision.current) {
        if (failure instanceof AuthError && failure.status === 401) { setIdentity(null); setState('ready'); }
        setError('Logout could not be confirmed. Please retry.');
      }
    } finally { setBusy(false); mutating.current = false; }
  }

  return <section className="admin-panel" aria-labelledby="admin-heading">
    <p className="section-label">ADMINISTRATOR AUTHENTICATION</p><h2 id="admin-heading">Admin</h2>
    {error && <p role="alert">{error}</p>}
    {state === 'loading' ? <p role="status">Checking session…</p> : state === 'unavailable'
      ? <button type="button" onClick={() => { void restore(); }}>Retry session</button>
      : identity ? <>
        <p>Signed in as <strong>{identity.username}</strong> · {identity.role}</p>
        <p>Administrator operations are limited to explicitly configured local development tools.</p>
        <button type="button" disabled={busy} onClick={() => { void logout(); }}>{busy ? 'Logging out…' : 'Log out'}</button>
        <ForecastJobs/><details><summary>Fixture preparation and manual retry</summary><UpcomingPage adminTools/></details>
        <p><a href="?view=development-history">Development history</a> · <a href="?view=forecast-evaluation">Forecast evaluation</a></p>
        {showSources && <><AdminDataSources onUnauthorized={sessionExpired}/><AdminValidationWarnings onUnauthorized={sessionExpired}/><AdminModelVersions onUnauthorized={sessionExpired}/><AdminCalibration onUnauthorized={sessionExpired}/></>}
      </> : <form onSubmit={event => { void login(event); }}>
        <label htmlFor="admin-username">Username</label>
        <input id="admin-username" autoComplete="username" required value={username} onChange={event => setUsername(event.target.value)}/>
        <label htmlFor="admin-password">Password</label>
        <input id="admin-password" type="password" autoComplete="current-password" required value={password} onChange={event => setPassword(event.target.value)}/>
        <button type="submit" disabled={busy}>{busy ? 'Logging in…' : 'Log in'}</button>
      </form>}
  </section>;
}
