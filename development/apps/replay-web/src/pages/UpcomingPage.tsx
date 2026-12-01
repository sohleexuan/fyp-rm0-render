import { useCallback, useEffect, useRef, useState } from 'react';
import { CONDITION_REASONS, getUpcoming, localKickoff, searchTeams, utcLabel } from '../api/upcoming';
import type { UpcomingResponse } from '../api/upcoming';
import { providerFavouriteKey, useFavourites } from '../hooks/useFavourites';
import { MatchPrediction } from '../components/MatchPrediction';
import { MatchLineups } from '../components/LeagueTeams';
import { PredictionPreparation } from '../components/PredictionPreparation';
import { fixtureSelectionKey } from '../api/prediction-preparation';
import { DevelopmentPreview } from '../components/DevelopmentPreview';
import { CURRENT_ISSUES } from '../api/current-season';

const ISSUES: Record<string, string> = {
  ...CURRENT_ISSUES,
  MISSING_CREDENTIALS: 'The fixtures provider is not configured on the server.',
  AUTHENTICATION_FAILED: 'The fixtures provider rejected the server credentials.',
  RATE_LIMITED: 'The fixtures provider rate limit was reached. Updates are delayed.',
  PROVIDER_TIMEOUT: 'The fixtures provider timed out.',
  INVALID_RESPONSE: 'The provider response could not be verified.',
  PROVIDER_UNAVAILABLE: 'The fixtures provider is unavailable.',
};
const CONDITION_LABELS = {passed: 'Passed', blocked: 'Blocked', unknown: 'Unknown'};
export function UpcomingPage({adminTools=false,onClub}:{adminTools?:boolean;onClub?:(id:number)=>void}={}) {
  const localReadonlyMode = import.meta.env.VITE_LOCAL_READONLY_MODE === '1';
  const [data, setData] = useState<UpcomingResponse | null>(null);
  const [loading, setLoading] = useState(true); const [failed, setFailed] = useState(false);
  const [query, setQuery] = useState(''); const [selectedId, setSelectedId] = useState<number | null>(null);
  const [now, setNow] = useState(Date.now);
  const [preparationVersion,setPreparationVersion]=useState(0); const [previewVersion,setPreviewVersion]=useState(0);
  const {favourites, notice, toggleFavourite} = useFavourites();
  const pending = useRef<AbortController | null>(null); const heading = useRef<HTMLHeadingElement>(null);
  const load = useCallback(async () => {
    pending.current?.abort(); const controller = new AbortController(); pending.current = controller;
    setLoading(true); setFailed(false);
    try { const result = await getUpcoming(controller.signal); if (!controller.signal.aborted) setData(result); }
    catch { if (!controller.signal.aborted) { setData(null); setFailed(true); } }
    finally { if (!controller.signal.aborted) { setLoading(false); setNow(Date.now()); } }
  }, []);
  useEffect(() => { void load(); const timer = window.setInterval(() => setNow(Date.now()), 30_000); return () => { pending.current?.abort(); window.clearInterval(timer); }; }, [load]);
  useEffect(() => { if (selectedId !== null) heading.current?.focus(); }, [selectedId]);
  const fixtures = data?.items.filter(f => !f.kickoff_at_utc || Date.parse(f.kickoff_at_utc) > now) ?? [];
  const filtered = searchTeams(fixtures, query);
  const selected = fixtures.find(f => f.provider_match_id === selectedId);
  const archived = data?.schedule_mode === 'archive';
  const due = data?.next_refresh_at_utc && now >= Date.parse(data.next_refresh_at_utc);
  return <div className="replay-layout upcoming-layout">
    <aside className="catalog-rail" aria-labelledby="upcoming-heading">
      <div className="section-label">01 / FIND A FIXTURE</div>
      <div className="catalog-title"><h2 id="upcoming-heading">Upcoming matches</h2><button className="text-button" type="button" disabled={loading} onClick={() => { void load(); }}>Refresh fixtures</button></div>
      <p className="small">EPL · Next 14 UTC days. Postponed and cancelled listings retain their provider status.</p>
      <p className="catalog-footnote"><a href="https://www.football-data.org/" target="_blank" rel="noreferrer">Football data provided by the Football-Data.org API</a></p>
      <div className="filters"><label>Search teams<input type="search" value={query} maxLength={100} placeholder="Any part of a team name" onChange={e => setQuery(e.target.value)}/></label></div>
      {notice && <p role="status" className="favourites-notice small">{notice}</p>}
      {loading ? <p role="status" className="async-state">Loading upcoming fixtures…</p> : failed ? <p role="alert" className="async-state error-state">The fixtures service could not be reached or verified. Try refreshing later.</p> : data && <>
        <div className="fixture-freshness small" role="status">
          <strong>{data.state === 'stale' ? 'Stale fixtures — update delayed' : data.state === 'unavailable' ? 'Fixtures unavailable' : archived ? 'Archived provider fixtures' : due ? 'Refresh due — showing last retrieved fixtures' : data.cached ? 'Cached provider fixtures' : 'Provider fixtures retrieved'}</strong>
          {data.issue && <p>{ISSUES[data.issue]}</p>}
          <p>{data.retrieved_at_utc ? <>Source retrieved <time dateTime={data.retrieved_at_utc}>{utcLabel(data.retrieved_at_utc)}</time></> : 'No successful retrieval yet.'}</p>
          <p>Viewed at <time dateTime={data.checked_at_utc}>{utcLabel(data.checked_at_utc)}</time></p>
          {data.next_refresh_at_utc && <p>Next provider refresh eligible: {localKickoff(data.next_refresh_at_utc)}. Cached for five minutes; provider data may be delayed.</p>}
          {data.warnings.length > 0 && <p>Some invalid or non-EPL records were omitted.</p>}
        </div>
        {data.state !== 'unavailable' && <>
          <p className="catalog-count">{filtered.length} {filtered.length === 1 ? 'fixture' : 'fixtures'} in this view</p>
          {filtered.length === 0 ? <div className="empty-state"><h3>No upcoming matches in this view</h3><p>{query ? 'Try another team name or clear the search.' : 'The provider returned no eligible fixtures in this window.'}</p></div> : <ul className="fixture-list">{filtered.map(f => {
            const key = providerFavouriteKey(f); const pressed = favourites.has(key);
            return <li className="fixture-card" key={key}>
              <button type="button" className={`fixture-button ${selectedId === f.provider_match_id ? 'selected' : ''}`} data-testid={`upcoming-${f.provider_match_id}`} aria-pressed={selectedId === f.provider_match_id} onClick={() => { setSelectedId(f.provider_match_id); if (selectedId === f.provider_match_id) heading.current?.focus(); }}>
                <span className="fixture-meta">{f.season_label} · {f.status}</span>
                <span className="fixture-teams">{f.home_team.name}<span className="versus">v</span>{f.away_team.name}</span>
                <span className="fixture-availability">{f.kickoff_at_utc ? localKickoff(f.kickoff_at_utc) : f.status === 'POSTPONED' ? 'Postponed · kickoff unconfirmed' : f.status === 'CANCELLED' ? 'Cancelled · no scheduled kickoff' : 'Kickoff time unconfirmed'}</span>
              </button>
              <button type="button" className="favourite-button" aria-label={`Favourite ${f.home_team.name} v ${f.away_team.name}`} aria-pressed={pressed} onClick={() => toggleFavourite(key)}><span aria-hidden="true">{pressed ? '★' : '☆'}</span> {pressed ? 'Favourited' : 'Favourite'}</button>
            </li>;
          })}</ul>}
        </>}
      </>}
    </aside>
    <section className="workspace" aria-label="Upcoming fixture details">
      {selected && !loading ? <>
        <header className="match-header"><div className="section-label">02 / FIXTURE DETAILS</div><p className="match-date">{selected.competition_name} · {selected.season_label}</p><h2 ref={heading} tabIndex={-1} className="upcoming-detail-heading">{selected.home_team.name}<span className="heading-versus">versus</span>{selected.away_team.name}</h2></header>
        <p>{selected.kickoff_at_utc ? localKickoff(selected.kickoff_at_utc) : 'Kickoff to be confirmed'}</p>
        {!adminTools && <><MatchPrediction key={fixtureSelectionKey(selected)} mid={selected.provider_match_id} kickoff={selected.kickoff_at_utc} season={selected.season_label}/>
          <MatchLineups year={Number(selected.season_label.slice(0,4))} home={selected.home_team.provider_id} away={selected.away_team.provider_id} kickoff={selected.kickoff_at_utc}/>
          {onClub && <p>{[selected.home_team,selected.away_team].map(team=><button type="button" className="club-link" key={team.provider_id} onClick={()=>onClub(team.provider_id)}>{team.name}</button>)}</p>}</>}
        {adminTools && <><div className="panel"><dl className="fixture-details">
          <div><dt>Provider status</dt><dd>{selected.status}</dd></div>
          <div><dt>Scheduled kickoff</dt><dd>{selected.kickoff_at_utc ? <><time dateTime={selected.kickoff_at_utc}>{localKickoff(selected.kickoff_at_utc)}</time><br/><span className="small">{utcLabel(selected.kickoff_at_utc)}</span></> : 'No confirmed kickoff time'}</dd></div>
          {selected.provider_utc_date && !selected.kickoff_at_utc && <div><dt>Provider tentative / previous date (not a confirmed kickoff)</dt><dd>{utcLabel(selected.provider_utc_date)}</dd></div>}
          <div><dt>Provider last updated</dt><dd>{selected.provider_updated_at_utc ? utcLabel(selected.provider_updated_at_utc) : 'Not supplied'}</dd></div>
          <div><dt>Provider identity</dt><dd>football-data.org · Competition {selected.competition_code} ({selected.competition_id}) · Match {selected.provider_match_id}</dd></div>
          <div><dt>Season</dt><dd>{selected.season_label} · Provider season {selected.season_id} · {selected.season_start_date} to {selected.season_end_date}</dd></div>
          <div><dt>Team mappings</dt><dd>{[selected.home_team, selected.away_team].map(team => <p key={team.provider_id}>{team.name} (provider {team.provider_id}): {team.canonical_team_id ? `Existing team ID ${team.canonical_team_id}` : `${team.mapping_status} mapping — no model inputs inferred`}</p>)}</dd></div>
        </dl></div>
        <p><a href={`?view=development-history&match_id=${selected.provider_match_id}`}>View prediction history for this match</a></p>
        <section className="panel" aria-labelledby="match-conditions-heading">
          <h3 id="match-conditions-heading">Match condition checks</h3>
          <p className="small">Checked by server: <time dateTime={selected.condition_checks.checked_at_utc}>{utcLabel(selected.condition_checks.checked_at_utc)}</time>. Results apply at this check time.</p>
          <p>{selected.condition_checks.all_passed ? 'All three match conditions passed.' : 'These match conditions have not all passed.'}</p>
          <dl className="fixture-details">{([
            ['Confirmed future kickoff', selected.condition_checks.kickoff],
            ['Pre-match status', selected.condition_checks.match_status],
            ['Distinct team mappings', selected.condition_checks.team_mapping],
          ] as const).map(([label, check]) => <div key={label}><dt>{label}</dt><dd><strong>{CONDITION_LABELS[check.status]}</strong> — {CONDITION_REASONS[check.reason_code]}</dd></div>)}</dl>
          <p className="small">These checks cover only kickoff, match status and team mappings. Feature snapshots, feature freshness, model execution and storage conditions remain unverified. The fixture cache refresh interval does not establish feature validity.</p>
        </section>
        <PredictionPreparation key={`preparation-${fixtureSelectionKey(selected)}-${preparationVersion}`} fixture={selected} onInspect={()=>setPreviewVersion(v=>v+1)}/>
        {localReadonlyMode ? <section className="panel" aria-label="Read-only prediction scope"><h3>Read-only workspace</h3><p>New predictions and source refresh are disabled here. Open Saved predictions to review the admitted retained forecast.</p></section> : <DevelopmentPreview key={`preview-${fixtureSelectionKey(selected)}-${previewVersion}`} fixture={selected}
          onInputsChanging={()=>setPreparationVersion(v=>v+1)} onRefreshed={load}/>}</>}
      </> : <div className="workspace-welcome"><div className="section-label">FIXTURE INFORMATION</div><h2>Select an upcoming match.</h2><p>Search either team, mark favourites, then select a fixture to inspect its schedule and source information.</p>{selectedId !== null && !selected && !loading && <p role="status">The selected fixture is no longer in the returned upcoming window.</p>}</div>}

    </section>
  </div>;
}
