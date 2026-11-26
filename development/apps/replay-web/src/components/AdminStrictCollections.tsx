import {useCallback, useEffect, useRef, useState} from 'react';
import {AuthError, notifySessionCleared} from '../api/admin';
import {MAX_COLLECTION_BYTES, seasonArchive} from '../api/strict-collections';
import type {SeasonArchive} from '../api/strict-collections';
import {useProtectedPreviewSession} from '../hooks/useProtectedPreviewSession';

export function AdminStrictCollections({onUnauthorized}: {onUnauthorized: () => void}) {
  const [archive, setArchive] = useState<SeasonArchive | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [hidden, setHidden] = useState(false);
  const [message, setMessage] = useState('');
  const active = useRef<AbortController | null>(null);
  const clear = useCallback(() => {
    active.current?.abort();
    setArchive(null); setFile(null); setBusy(false); setMessage('');
  }, []);
  useProtectedPreviewSession(archive !== null || busy, clear);

  const load = useCallback(async (upload?: File) => {
    if (active.current && !active.current.signal.aborted) return;
    const controller = new AbortController();
    active.current = controller;
    setBusy(true); setMessage('');
    try {
      const next = await seasonArchive(controller.signal, upload);
      if (controller.signal.aborted) return;
      setArchive(next);
      if (upload) setMessage(next.already_accepted ? 'This signed collection was already accepted.' : 'Signed collection imported.');
    } catch (error) {
      if (controller.signal.aborted) return;
      if (error instanceof AuthError && (error.status === 401 || error.status === 403)) {
        clear(); notifySessionCleared(); onUnauthorized();
      } else if (error instanceof AuthError && error.status === 404) {
        setHidden(true);
      } else if (error instanceof Error && error.message.startsWith('Collection rejected')) {
        setMessage(error.message);
      } else if (error instanceof AuthError && error.status === 413) {
        setMessage('Choose a ZIP file of 8 MiB or less.');
      } else {
        setArchive(null);
        setMessage('The current collection could not be confirmed. Read its status again.');
      }
    } finally {
      if (!controller.signal.aborted) {
        setBusy(false); active.current = null;
      }
    }
  }, [clear, onUnauthorized]);
  useEffect(() => { void load(); return () => active.current?.abort(); }, [load]);

  if (hidden) return null;
  return <section className="panel" aria-labelledby="strict-collection-heading">
    <h4 id="strict-collection-heading">Signed season collection</h4>
    {archive && <dl>
      <dt>Season ID</dt><dd>{archive.season_id}</dd>
      <dt>Completed matches</dt><dd>{archive.completed_matches}</dd>
      <dt>Current source</dt><dd>{archive.source === 'release' ? 'Release bundle' : 'PostgreSQL'}</dd>
      <dt>Observed at (UTC)</dt><dd>{archive.observed_at_utc}</dd>
      {archive.accepted_at_utc && <><dt>Accepted at (UTC)</dt><dd>{archive.accepted_at_utc}</dd></>}
      <dt>Archive SHA-256</dt><dd><code>{archive.archive_sha256}</code></dd>
    </dl>}
    <button type="button" disabled={busy} onClick={() => { void load(); }}>Read collection status</button>
    {archive && <>
      <label>Signed collection ZIP
        <input type="file" accept=".zip,application/zip" disabled={busy} onChange={event => {
          const selected = event.currentTarget.files?.[0] ?? null;
          const valid = selected !== null && selected.size > 0 && selected.size <= MAX_COLLECTION_BYTES;
          setFile(valid ? selected : null);
          setMessage(selected && !valid ? 'Choose a nonempty ZIP file of 8 MiB or less.' : '');
        }}/>
      </label>
      <button type="button" disabled={busy || !file} onClick={() => { if (file) void load(file); }}>Import signed collection</button>
    </>}
    {busy && <p role="status">Checking signed collection…</p>}
    {message && <p role="status">{message}</p>}
  </section>;
}
