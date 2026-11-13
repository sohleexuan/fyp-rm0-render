import type { Catalog, Replay } from '../api/display-contracts';

export function EvidenceNotice({ replay, catalog }: { replay?: Replay; catalog?: Catalog }) {
  const evidence = replay ?? catalog;
  const saved = evidence && 'evidence_label' in evidence ? evidence : undefined;
  return <div className="evidence-notice"><span className="badge">{saved ? saved.synthetic_authored ? 'Fictional saved-catalog QA' : 'Historical replay' : evidence ? 'Synthetic demonstration' : 'Awaiting verified catalog'}</span><p>{saved ? saved.evidence_label : evidence ? 'Imaginary fixtures and manually authored saved outputs. This replay is not a forecast stored before kickoff.' : 'Evidence status appears after the display catalog is verified.'}</p><dl className="evidence-times"><div><dt>Original generation</dt><dd>Unknown</dd></div><div><dt>Information cutoff</dt><dd>Unknown</dd></div><div><dt>Original storage</dt><dd>Unknown</dd></div></dl>{saved && <><p className="small">Kickoff, timezone, original revision and historical receipt provenance unavailable.</p><p className="small">Administrative import: {saved.administration.imported_at_utc}. This is separate from historical forecast time.</p></>}{replay && <p className="small source-code">Record {replay.replay_record_id} · final_test_authorized=false</p>}</div>;
}
