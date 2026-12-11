import { playerName } from '../footballNames';
import { clubName } from '../footballNames';
import { language, locale, tr, dateFormatter } from '../i18n';
import { Club } from '../components/Club';
import { tableUrl } from '../tableUrl';
import { useEffect, useMemo, useState } from 'react';
import { MatchCalendar } from '../components/MatchCalendar';
import { TeamSearchInput } from '../components/TeamSearchInput';
import { ForecastExplanationPage, MatchForecast, type SavedForecast } from '../components/MatchForecast';
import './matchdays.css';

interface Match {
  status?: string;
  kickoff?: string;
  schedule_as_of?: string;
  forecasts?: SavedForecast[];
  result_source?: 'forecast_snapshot' | 'fpl_core_insights';
  match_id: string;
  season: string;
  home_team_name: string;
  away_team_name: string;
  home_team_id: string;
  away_team_id: string;
  home_goals: number | null;
  away_goals: number | null;
  home_shots: number | null;
  away_shots: number | null;
  home_shots_on_target: number | null;
  away_shots_on_target: number | null;
}
interface Matchday { day: string | null; today: string; dates: string[]; fixtures: Match[]; seasons_by_month: Record<string, string[]>; forecast_status: 'available' | 'unavailable' }
interface Favourite { id: string; day: string; home: string; away: string }
const favouriteKey = 'matchday.favourites.v1';
const shortDate = dateFormatter({day: 'numeric', month: 'short', timeZone: 'UTC'});
const weekday = dateFormatter({weekday: 'long', timeZone: 'UTC'});
const dayMonth = dateFormatter({day: 'numeric', month: 'long', timeZone: 'UTC'});
const kickoffTime = dateFormatter({hourCycle: 'h23', hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Kuala_Lumpur'});
const captureDate = dateFormatter({day: 'numeric', month: 'short', year: 'numeric', timeZone: 'Asia/Kuala_Lumpur'});
function dateText(day: string, format?: ReturnType<typeof dateFormatter>) {
  const date = new Date(day + 'T00:00:00Z');
  return format ? format.format(date) : weekday.format(date) + (language === 'zh' ? '，' : ', ') + dayMonth.format(date);
}
function href(day?: string | null, team?: string, match?: string, favourites = false, today = false) {
  const query = new URLSearchParams();
  if (day) query.set('day', day);
  if (team) query.set('team', team);
  if (match) query.set('match', match);
  if (favourites) query.set('favourites', '1');
  if (today) query.set('today', '1');
  return query.size ? '/?' + query.toString() : '/';
}
function readFavourites(): Favourite[] {
  try {
    const items: unknown = JSON.parse(localStorage.getItem(favouriteKey) ?? '[]');
    return Array.isArray(items) ? items.filter(item => item && ['id','day','home','away'].every(k => typeof item[k] === 'string')) : [];
  } catch { return []; }
}
function score(match: Match) {
  if (match.status === 'POSTPONED') return 'PPD';
  if (match.home_goals !== null && match.away_goals !== null) return match.home_goals + ' – ' + match.away_goals;
  return match.kickoff ? kickoffTime.format(new Date(match.kickoff)) : 'v';
}

export function MatchdayPage() {
  const query = new URLSearchParams(window.location.search);
  const requestedDay = query.get('day');
  const team = query.get('team') ?? '';
  const selectedId = query.get('match');
  const favouritesOnly = query.get('favourites') === '1';
  const showToday = query.get('today') === '1';
  const [data, setData] = useState<Matchday | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [calendarOpen, setCalendarOpen] = useState(false);
  const [favourites, setFavourites] = useState(readFavourites);
  const [saveError, setSaveError] = useState(false);
  const [revealedMatch, setRevealedMatch] = useState<string | null>(null);
  const favouriteIds = useMemo(() => new Set(favourites.map(f => f.id)), [favourites]);
  const filterBody = favouritesOnly && !selectedId ? JSON.stringify([...favouriteIds]) : undefined;
  useEffect(() => {
    const sync = () => setFavourites(readFavourites());
    window.addEventListener('storage', sync);
    window.addEventListener('pageshow', sync);
    return () => {
      window.removeEventListener('storage', sync);
      window.removeEventListener('pageshow', sync);
    };
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams();
    if (requestedDay) params.set('day', requestedDay);
    if (team) params.set('team', team);
    if (selectedId) params.set('match_id', selectedId);
    if (showToday && !selectedId) params.set('show_today', 'true');
    async function load() {
      try {
        const path = '/api/matchdays/' + (filterBody === undefined ? '' : 'favourites');
        const options = filterBody === undefined ? {} : {
          method: 'POST', headers: {'Content-Type': 'application/json'}, body: filterBody,
        };
        const response = await fetch((import.meta.env.VITE_API_BASE_URL ?? '') + path + '?' + params, {...options, signal: controller.signal});
        if (!response.ok) throw new Error();
        const result: Matchday = await response.json();
        if (!Array.isArray(result.dates) || !Array.isArray(result.fixtures)) throw new Error();
        if (!controller.signal.aborted) { setData(result); setFailed(false); }
      } catch { if (!controller.signal.aborted) setFailed(true); }
    }
    void load();
    return () => controller.abort();
  }, [requestedDay, team, attempt, showToday, selectedId, filterBody]);

  const day = data?.day;
  const fixtures = (data?.fixtures ?? []).filter(f => !favouritesOnly || selectedId || favouriteIds.has(f.match_id)).sort((a,b) =>
    Number(favouriteIds.has(b.match_id)) - Number(favouriteIds.has(a.match_id)));
  const selected = selectedId ? fixtures.find(f => f.match_id === selectedId) : undefined;
  const completed = selected != null && selected.home_goals !== null && selected.away_goals !== null;
  const retained = selected?.forecasts ?? [];
  const preview = completed && retained.length > 0 && query.get('view') === 'pre-match';
  const canReplay = completed && retained.length > 0 && data?.forecast_status === 'available';
  const replayRequested = query.get('view') === 'replay';
  const replay = canReplay && replayRequested;
  const showResult = completed && !preview && (!replay || revealedMatch === selectedId);
  const kickoff = selected?.kickoff ?? retained[0]?.kickoff;
  const postponed = selected?.status === 'POSTPONED';
  const awaiting = !completed && !postponed && (selected?.status === 'AWAITING_VERIFICATION' ||
    (retained.length > 0 && kickoff && Date.parse(kickoff) < Date.now()));
  const saved = favourites.some(f => f.id === selectedId);
  function toggleFavourite(fixture: Match, date: string) {
    const existing = readFavourites();
    const next = existing.some(f => f.id === fixture.match_id) ? existing.filter(f => f.id !== fixture.match_id) : [...existing, {
      id: fixture.match_id, day: date, home: fixture.home_team_name, away: fixture.away_team_name,
    }];
    try { localStorage.setItem(favouriteKey, JSON.stringify(next)); setFavourites(next); setSaveError(false); }
    catch { setSaveError(true); }
  }
  useEffect(() => {
    if (!data || selectedId) return;
    try {
      const key = 'matchday.scroll.' + location.search;
      const y = sessionStorage.getItem(key);
      if (y) {
        sessionStorage.removeItem(key);
        window.scrollTo(0,Number(y));
      }
    } catch { /* Browser storage is optional. */ }
  }, [data,selectedId]);
  const previous = day && data?.dates.filter(d => d < day).at(-1);
  const next = day && data?.dates.find(d => d > day);
  const backHref = href(day, team, undefined, favouritesOnly, showToday);
  if (failed) return <section className="async-state" role="alert"><h1>{tr("Matches unavailable")}</h1><p>{tr("The matchday could not be loaded.")}</p><button className="button" onClick={() => { setFailed(false); setAttempt(attempt + 1); }}>{tr("Retry")}</button><a className="text-button" href="/">{tr("Back to matches")}</a></section>;
  if (!data) return <p className="async-state" role="status">{tr("Loading matchday…")}</p>;
  if (selectedId && !selected) return <section className="async-state"><h1>{tr("Match unavailable")}</h1><a href={backHref}>{tr("Back to matches")}</a></section>;
  const matchHref = href(day, team, selected?.match_id, favouritesOnly, showToday);
  const detailHref = matchHref + (preview ? '&view=pre-match' : replay ? '&view=replay' : '');
  if (selected && replayRequested && !canReplay) return <section className="async-state">
    <h1>{tr("Replay unavailable")}</h1><p>{tr("Replay requires a completed match and a saved pre-match forecast.")}</p>
    <a href={matchHref}>{tr("Back to match details")}</a></section>;
  if (selected && query.has('forecast')) {
    const record = retained.find(item => item.record_id === query.get('forecast'));
    const historyHref = detailHref + '#prediction-history';
    return record && data.forecast_status === 'available'
      ? <ForecastExplanationPage record={record} home={clubName(selected.home_team_name)} away={clubName(selected.away_team_name)} backHref={historyHref}/>
      : <section className="async-state"><h1>{tr("Forecast record unavailable")}</h1><a href={historyHref}>{tr("Back to match details")}</a></section>;
  }
  if (selected && day) return <section className="public-scorebook detail-scorebook">
    <a className="back-link text-button" href={replay ? matchHref : backHref}>{replay ? tr('← Back to match details') : tr('← Back to matches')}</a>
    <h1 className={replay ? 'scorebook-title' : 'detail-reader-title'}>{replay ? tr('Historical replay') : preview ? tr('Saved pre-match view') : completed ? tr('Match details') : tr('Fixture details')}</h1>
    <div className="fixture-dateline"><strong>{tr("Premier League ·")} {selected.season}</strong><time dateTime={day}>{language === 'zh' ? new Date(day + 'T00:00:00Z').toLocaleDateString(locale(), {dateStyle:'full',timeZone:'UTC'}) : dateText(day) + ' ' + day.slice(0,4)}</time></div>
    <div className="score-card"><div className="detail-score" id="match-score" aria-live={replay ? 'polite' : undefined} aria-atomic="true">
      <Club home id={selected.home_team_id} name={selected.home_team_name} href={tableUrl(selected.season, selected.home_team_id)}/>
      {postponed ? <strong className="postponed">PPD</strong> : !showResult && kickoff ? <time className="detail-kickoff" dateTime={kickoff} aria-description="Kick-off in Malaysia time">{kickoffTime.format(new Date(kickoff))}</time> : <strong>{showResult ? score(selected) : 'v'}</strong>}
      <Club id={selected.away_team_id} name={selected.away_team_name} href={tableUrl(selected.season, selected.away_team_id)}/>
    </div>
    {postponed && <p role="status">{tr("Postponed · New kick-off time to be confirmed.")}</p>}
    {awaiting && <p role="status">{tr("Awaiting verified result")}</p>}
    {!postponed && (showResult || !kickoff) && <p>{showResult ? tr('Full time') : tr('Kick-off time to be confirmed')}</p>}
    {replay ? <button type="button" className="button" aria-controls="match-score" onClick={() => setRevealedMatch(showResult ? null : selected.match_id)}>
      {showResult ? tr('Hide result') : tr('Reveal result')}
    </button> : <button type="button" className="button button-secondary" aria-pressed={saved} onClick={() => toggleFavourite(selected, day)}>{saved ? tr('★ Remove from favourites') : tr('☆ Add to favourites')}</button>}
    </div>
    {selected.schedule_as_of && <p className="match-date">{tr("Schedule snapshot ·")} {captureDate.format(new Date(selected.schedule_as_of))}</p>}
    {saveError && <p role="alert">{tr("Your browser could not save this change.")}</p>}
    {!postponed && <MatchForecast key={selected.match_id} detailHref={detailHref} records={retained} available={data.forecast_status === 'available'}
      home={clubName(selected.home_team_name)} away={clubName(selected.away_team_name)} homeGoals={showResult ? selected.home_goals : null} awayGoals={showResult ? selected.away_goals : null}/>}
    {canReplay && !replay && !preview && <p><a className="text-button" href={matchHref + '&view=replay'}>{tr("Historical replay")}</a></p>}
    {completed && !replay && retained.length > 0 && <p><a className="text-button" href={matchHref + (preview ? '' : '&view=pre-match')}>
      {preview ? tr('View full-time result') : tr('View saved pre-match forecast')}</a></p>}
    {showResult && <section className="match-stats"><h2>{tr("Match statistics")}</h2>{selected.result_source === 'forecast_snapshot'
      ? <p>{tr("Shot statistics were not retained with this verified score.")}</p> : <table>
      <thead><tr><th>{tr("Statistic")}</th><th>{clubName(selected.home_team_name)}</th><th>{clubName(selected.away_team_name)}</th></tr></thead>
      <tbody><tr><th>{tr("Shots")}</th><td>{selected.home_shots ?? '—'}</td><td>{selected.away_shots ?? '—'}</td></tr>
      <tr><th>{tr("Shots on target")}</th><td>{selected.home_shots_on_target ?? '—'}</td><td>{selected.away_shots_on_target ?? '—'}</td></tr></tbody>
    </table>}</section>}
    {showResult && selected.match_id === 'EPL_2025_26_liverpool_bournemouth' && <section className="match-stats">
      <h2>{tr('Selected player running stats')}</h2>
      <table><thead><tr><th>{tr('Player')}</th><th>{tr('Distance covered')} (km)</th><th>{tr('Sprints')}</th><th>{tr('Top speed')} (km/h)</th></tr></thead>
      <tbody>{[
        ['Dominik Szoboszlai', '11.8', '23', '—'],
        ['Marcus Tavernier', '11.9', '—', '—'],
        ['David Brooks', '—', '27', '—'],
        ['Jeremie Frimpong', '—', '—', '33.4'],
      ].map(([name, distance, sprints, speed]) => <tr key={name}><th scope="row">{playerName(name)}</th><td>{distance}</td><td>{sprints}</td><td>{speed}</td></tr>)}</tbody></table>
      <p className="club-dateline"><a href="https://www.sofascore.com/news/premier-league-running-stats-top-runners-from-matchday-1-so-far">Sofascore · Running Performance</a> · {tr('— indicates an unreported value.')}</p>
    </section>}
  </section>;

  const searching = !!team.trim() && !favouritesOnly;
  const sourceNote = fixtures.some(f => f.schedule_as_of) ? tr('Scheduled kick-offs from the local football-data.org snapshot.')
    : fixtures.some(f => f.result_source === 'fpl_core_insights')
      ? <>{tr('Results from')} <a href="https://github.com/olbauday/FPL-Core-Insights">FPL-Core-Insights</a></>
      : fixtures.some(f => f.result_source === 'forecast_snapshot')
        ? tr('Includes fixtures from the local saved-forecast snapshot. Matchday coverage may be partial.')
        : tr('Historical results from Football-Data.co.uk');
  function renderRows(rows: Match[], day: string) {
    return <ul className="daily-scores">{rows.map(f => <li key={f.match_id}>
        {searching && <time className="result-day" dateTime={day} title={day}>{dateText(day,shortDate)}</time>}
        <button className="fixture-star" type="button" aria-pressed={favouriteIds.has(f.match_id)}
          aria-label={'Favourite: ' + clubName(f.home_team_name) + ' vs ' + clubName(f.away_team_name)}
          title={favouriteIds.has(f.match_id) ? tr('Remove from favourites') : tr('Add to favourites')}
          onClick={() => toggleFavourite(f, day)}>
          <span aria-hidden="true">{favouriteIds.has(f.match_id) ? '★' : '☆'}</span>
        </button>
        <a onClick={() => {
          try { sessionStorage.setItem('matchday.scroll.' + href(day,team,undefined,favouritesOnly,showToday).slice(1),String(window.scrollY)); }
          catch { /* Navigation remains available without storage. */ }
        }} className={'score-row' + (favouriteIds.has(f.match_id) ? ' is-favourite' : '')} href={href(day,team,f.match_id,favouritesOnly,showToday)} aria-label={(favouriteIds.has(f.match_id) ? 'Favourite, ' : '') + clubName(f.home_team_name) + ' versus ' + clubName(f.away_team_name) + ', ' + score(f) + ', match details'}>
          <Club home id={f.home_team_id} name={f.home_team_name}/><b className="score-num">{score(f)}</b>
          <Club id={f.away_team_id} name={f.away_team_name}/><span className="full-time">{f.home_goals !== null && f.away_goals !== null ? 'FT' : ''}</span><span className="score-chevron" aria-hidden="true">›</span>
        </a></li>)}</ul>;
  }
  return <section className="public-scorebook">
    <header><p className="league-label">{tr("Premier League")}</p><h1 className="scorebook-title">{favouritesOnly ? tr('Favourite matches') : searching ? tr('Matches') : tr('Fixtures & results')}</h1></header>
    {!requestedDay && !showToday && !team && !favouritesOnly && day && day < data.today && !next &&
      <p className="match-date">{tr("No future fixtures have been announced. Showing the latest recorded matchday.")}</p>}
    {favouritesOnly && <p className="match-date">{tr("Saved in this browser")}</p>}
    <div className={searching ? 'team-results' : 'browser-grid'}><div className="match-list">
      {!searching && day && <div className="day-switch">
        {previous ? <a aria-label={tr('Previous matchday, ') + dateText(previous)} href={href(previous,team,undefined,favouritesOnly)}>← {dateText(previous,shortDate)}</a> : <button aria-label={tr("No previous matchday")} disabled>←</button>}
        <h2>{dateText(day)} {day === data.today && <small>{tr("Today")}</small>}</h2>
        {next ? <a aria-label={tr('Next matchday, ') + dateText(next)} href={href(next,team,undefined,favouritesOnly)}>{dateText(next,shortDate)} →</a> : <button aria-label={tr("No next matchday")} disabled>→</button>}
      </div>}
      <div className="score-tools">
        {!searching && <strong>{fixtures.length} {fixtures.length === 1 ? tr('match') : tr('matches')}</strong>}
        <form action="/" role="search"><label htmlFor="team-search">{tr("Search teams")}</label>
          {favouritesOnly && <input type="hidden" name="favourites" value="1"/>}
          {day && <input type="hidden" name="day" value={day}/>}
          <TeamSearchInput initial={team} onChoose={club => window.location.assign(href(day,club,undefined,favouritesOnly))}/>
          {team && <a href={href(day,undefined,undefined,favouritesOnly)} aria-label={tr("Clear team search")}>{searching ? tr('Clear') : '×'}</a>}
        </form>
        <a className="favourite-filter" href={href(day,team,undefined,!favouritesOnly)}
          aria-label={favouritesOnly ? tr('Show all matches') : tr('Show favourite matches')}>
          {!searching && <span aria-hidden="true">{favouritesOnly ? '★' : '☆'}</span>} {favouritesOnly ? tr('All matches') : tr('Favourites')}
        </a>
      </div>
      {saveError && <p role="alert">{tr("Your browser could not save this change.")}</p>}
      {searching ? <TeamSearchResults key={team} team={team} data={data} renderRows={renderRows}/> : fixtures.length && day ? renderRows(fixtures, day) : <p className="empty-state" role="status">
          {favouritesOnly ? tr('No favourite matches') : tr('No fixtures available in the archive')}{showToday ? tr(' for today') : ''}{team && ' for “' + team + '”'}.
          {favouritesOnly && !favourites.length && tr(' Select the star beside a match to save it here.')}
        </p>}
      {!searching && fixtures.length > 0 && day && <p className="match-date archive-note">{fixtures[0].season}{!requestedDay && day < data.today && tr(' · Latest recorded matchday')} · {sourceNote}</p>}
    </div>
    {!searching && day && <div className="score-calendar">
      <button className="button button-secondary mobile-calendar-toggle" aria-expanded={calendarOpen} onClick={() => setCalendarOpen(!calendarOpen)}>{tr("Match calendar")}</button>
      <div className={'calendar-area' + (calendarOpen ? ' is-open' : '')}><MatchCalendar key={day} dates={data.dates} selected={day} today={data.today} seasonsByMonth={data.seasons_by_month}
        todayHref={href(undefined,team,undefined,favouritesOnly,true)} favouritesOnly={favouritesOnly}
        onSelect={d => { window.location.assign(href(d,team,undefined,favouritesOnly)); }}/></div>
    </div>}</div>
  </section>;
}

function TeamSearchResults({team, data, renderRows}: {
  team: string; data: Matchday; renderRows: (rows: Match[], day: string) => React.ReactNode;
}) {
  const [offsets, setOffsets] = useState({Past: 0, Upcoming: 0});
  const [days, setDays] = useState<Record<string, Match[]>>({});
  const [failed, setFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  const pageSize = 1;
  const groups = {
    Past: data.dates.filter(day => day <= data.today).reverse(),
    Upcoming: data.dates.filter(day => day >= data.today),
  };
  const sections = ['Past', 'Upcoming'] as const;
  const needed = [...new Set(sections.flatMap(group => groups[group].slice(offsets[group], offsets[group] + pageSize)))];
  const missing = needed.filter(day => day !== data.day && !days[day]).join(',');
  useEffect(() => {
    if (!missing) return;
    const controller = new AbortController();
    async function load() {
      try {
        const entries = await Promise.all(missing.split(',').map(async day => {
          const params = new URLSearchParams({day, team});
          const response = await fetch((import.meta.env.VITE_API_BASE_URL ?? '') + '/api/matchdays/?' + params, {signal: controller.signal});
          if (!response.ok) throw new Error();
          const result: Matchday = await response.json();
          return [day, result.day === day ? result.fixtures : []] as const;
        }));
        if (!controller.signal.aborted) setDays(old => ({...old, ...Object.fromEntries(entries)}));
      } catch { if (!controller.signal.aborted) setFailed(true); }
    }
    void load();
    return () => controller.abort();
  }, [missing, team, retry]);
  if (!data.dates.length) return <p role="status">{tr("No matches found for “")}{clubName(team)}”.</p>;
  if (failed) return <p role="alert">{tr("Search results could not be loaded.")} <button onClick={() => {setFailed(false); setRetry(retry + 1);}}>{tr("Retry")}</button></p>;
  return <>{sections.map(group => {
    const dates = groups[group].slice(offsets[group], offsets[group] + pageSize);
    const batches = dates.map(day => ({day, rows: (day === data.day ? data.fixtures : days[day] ?? [])
      .filter(f => group === 'Past' ? f.home_goals !== null && f.away_goals !== null : f.home_goals === null || f.away_goals === null)}));
    return <section key={group} aria-label={tr(group)} className="team-results-group"><h2>{tr(group)}</h2>
      {batches.filter(b => b.rows.length).map(b => <div key={b.day}>{renderRows(b.rows, b.day)}</div>)}
      {dates.some(day => day !== data.day && !days[day]) ? <p role="status">{tr("Loading matches…")}</p> :
        batches.every(b => !b.rows.length) && <p>{language === 'en' ? 'No ' + group.toLowerCase() + ' matches on these dates.' : tr('No matches on these dates.')}</p>}
      {groups[group].length > pageSize && <div className="search-pages">
        <button className="button button-secondary" disabled={!offsets[group]} onClick={() => setOffsets(old => ({...old, [group]: old[group] - pageSize}))}>{tr("Previous")}</button>
        <button className="button button-secondary" disabled={offsets[group] + pageSize >= groups[group].length} onClick={() => setOffsets(old => ({...old, [group]: old[group] + pageSize}))}>{tr("Next")}</button>
      </div>}
    </section>;
  })}</>;
}
