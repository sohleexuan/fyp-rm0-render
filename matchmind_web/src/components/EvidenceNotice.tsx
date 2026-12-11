import { tr } from '../i18n';
import type { Catalog, Replay } from '../api/display-contracts';

export function EvidenceNotice({ replay, catalog }: { replay?: Replay; catalog?: Catalog }) {
  const evidence = replay ?? catalog;
  const saved = evidence && 'evidence_label' in evidence ? evidence : undefined;
  return <div className="evidence-notice"><span className="badge">{saved ? saved.synthetic_authored ? 'Fictional saved-catalog QA' : tr('Historical replay') : evidence ? tr('Synthetic demonstration') : 'Awaiting verified catalog'}</span><p>{saved ? saved.evidence_label : evidence ? tr('Imaginary fixtures and manually authored saved outputs. This replay is not a forecast stored before kickoff.') : 'Evidence status appears after the display catalog is verified.'}</p><details className="record-details"><summary>{tr("Record details and timestamps")}</summary><dl className="evidence-times"><div><dt>{tr("Original generation")}</dt><dd>{tr("Unknown")}</dd></div><div><dt>{tr("Information cutoff")}</dt><dd>{tr("Unknown")}</dd></div><div><dt>{tr("Original storage")}</dt><dd>{tr("Unknown")}</dd></div></dl>{saved && <><p className="small">{tr("Kickoff, timezone, original revision and historical receipt provenance unavailable.")}</p><p className="small">{tr("Administrative import:")} {saved.administration.imported_at_utc}{tr(". This is separate from historical forecast time.")}</p></>}{replay && <p className="small source-code">{tr("Record")} {replay.replay_record_id} · final_test_authorized=false</p>}</details></div>;
}
