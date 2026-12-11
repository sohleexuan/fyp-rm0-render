import { clubName } from '../footballNames';
import { tr } from '../i18n';
import type { Actual, Fixture } from '../api/display-contracts';
import { AsyncState } from './AsyncState';
import type { LoadState } from './AsyncState';

export function OutcomeReveal({ state, fixture, reveal, hide }: {
  state: LoadState<Actual>; fixture: Fixture; reveal: () => void; hide: () => void;
}) {
  const open = state.status === 'success';
  return <section className="panel outcome-panel" aria-labelledby="outcome-heading">
    <div className="panel-heading"><h3 id="outcome-heading">{tr("Final result")}</h3>
      <button type="button" className="button reveal-button" aria-expanded={open} aria-controls="outcome-content"
        aria-disabled={state.status === 'loading'} aria-busy={state.status === 'loading'}
        onClick={() => { if (open) hide(); else if (state.status !== 'loading') reveal(); }}>
        {state.status === 'loading' ? tr('Loading result…') : open ? tr('Hide result') : tr('Reveal actual result')}
      </button>
    </div>
    {state.status === 'idle' && <p>{tr("Hidden until you reveal it.")}</p>}
    <div id="outcome-content" data-testid="outcome-status" aria-live="polite">
      <AsyncState state={state} label="Actual result" retry={reveal}>{actual => actual.result ?
        <div className="actual-result" data-testid="actual-result">
          <span className="badge">{actual.evidence_mode === 'synthetic_demo' ? tr('Synthetic outcome') : actual.evidence_mode === 'synthetic_validation' ? tr('Fictional QA outcome') : tr('Retained actual result')}</span>
          <div className="scoreboard"><span>{clubName(fixture.home_team_name)}</span><strong className="actual-score">{actual.result.home_goals} – {actual.result.away_goals}</strong><span>{clubName(fixture.away_team_name)}</span></div>
          <p>{actual.result.result === 'H' ? tr('Home win') : actual.result.result === 'D' ? tr('Draw') : tr('Away win')} · {actual.result.over_2_5 ? tr('Over') : tr('Under')} {tr("2.5 goals")}</p>
          <p className="small">{actual.result.revision_id} {tr("· Original completion and receipt times unknown")}</p>
        </div> : <div className="empty-state"><h4>{tr("Actual result unavailable")}</h4><p>{tr("No actual outcome was retained for this fixture.")}</p><p className="small">{tr("Reason:")} {actual.reason_code}</p></div>}
      </AsyncState>
    </div>
  </section>;
}
