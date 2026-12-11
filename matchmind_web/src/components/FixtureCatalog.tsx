import { clubName } from '../footballNames';
import { tr, dateFormatter } from '../i18n';
import { useState } from 'react';
import type { Catalog, Fixture } from '../api/display-contracts';
import { AsyncState } from './AsyncState';
import type { LoadState } from './AsyncState';
import { MatchCalendar } from './MatchCalendar';

export interface Filters { season: string; team: string; dateFrom: string; dateTo: string }
const EMPTY: Filters = { season: '', team: '', dateFrom: '', dateTo: '' };

const sourceDateFormat = dateFormatter({
  day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC',
});
export function formatDate(value: string) {
  return sourceDateFormat.format(new Date(value + 'T00:00:00Z'));
}

export function FixtureCatalog({ state, selectedKey, select, reload, filter, more, blocked = false, loadingMore = false }: {
  state: LoadState<Catalog>; selectedKey: string | null; select: (fixture: Fixture) => void;
  reload: () => void; filter: (filters: Filters) => void; more: (cursor: string) => void; blocked?: boolean; loadingMore?: boolean;
}) {
  const [filters, setFilters] = useState(EMPTY);
  const [filtered, setFiltered] = useState(false);
  const [matchday, setMatchday] = useState<string | null>(null);
  const [calendarOpen, setCalendarOpen] = useState(false);
  const catalog = state.status === 'success' ? state.data : undefined;
  const saved = catalog && 'facets' in catalog ? catalog : undefined;
  const seasons = saved?.facets.seasons ?? [...new Set(catalog?.items.map(f => f.identity.season))];
  const dates = [...new Set(catalog?.items.map(f => f.match_date))].sort();
  const day = matchday && dates.includes(matchday) ? matchday : null;
  const fixtures = catalog?.items.filter(f => !day || f.match_date === day) ?? [];
  function apply(values: Filters) {
    setMatchday(null);
    setFiltered(Object.values(values).some(Boolean));
    filter(values);
  }

  function resetFilters() {
    setFilters(EMPTY);
    apply(EMPTY);
  }

  const Heading = selectedKey ? 'h2' : 'h1';
  return <section className="match-browser" aria-labelledby="catalog-heading">
    <header className="browser-heading">
      <div><p className="league-label">{tr("Premier League")}</p><Heading id="catalog-heading" tabIndex={-1}>{tr("Historical replay")}</Heading></div>
      <button type="button" className="text-button" onClick={reload}>{tr("Refresh catalog")}</button>
    </header>
    <form onSubmit={e => { e.preventDefault(); apply(filters); }} className="filters" aria-label={tr("Fixture filters")}>
      <label>{tr("Season")}<select value={filters.season} onChange={e => setFilters({...filters, season: e.target.value})}><option value="">{tr("All seasons")}</option>{seasons.map(season => <option key={season}>{season}</option>)}</select></label>
      <label>{tr("Team")}{saved ? <select value={filters.team} onChange={e => setFilters({...filters, team: e.target.value})}><option value="">{tr("All teams")}</option>{saved.facets.teams.map(team => <option key={team.team_id} value={team.team_id}>{clubName(team.name)}</option>)}</select> : <input type="search" value={filters.team} maxLength={64} placeholder={tr("Exact team name")} onChange={e => setFilters({...filters, team: e.target.value})}/>}</label>
      <div className="date-fields"><label>{tr("From")}<input type="date" value={filters.dateFrom} max={filters.dateTo || undefined} onChange={e => setFilters({...filters, dateFrom: e.target.value})}/></label><label>{tr("To")}<input type="date" min={filters.dateFrom || undefined} value={filters.dateTo} onChange={e => setFilters({...filters, dateTo: e.target.value})}/></label></div>
      <div className="filter-actions"><button className="button button-secondary" type="submit">{tr("Apply filters")}</button><button className="text-button" type="button" onClick={resetFilters}>{tr("Reset filters")}</button></div>
    </form>
    {dates.length > 0 && <button type="button" className="button button-secondary mobile-calendar-toggle" aria-expanded={calendarOpen} aria-controls="match-calendar" onClick={() => setCalendarOpen(!calendarOpen)}>{calendarOpen ? tr('Close calendar') : tr('Choose matchday')}</button>}
    <div data-testid="catalog-status"><AsyncState state={state} label="Catalog" retry={reload}>{data => <div className="browser-grid">
      <div className="match-list"><div className="list-heading"><h2>{day ? formatDate(day) : tr('All matchdays')}</h2>
        <span className="badge badge-subtle">{data.evidence_mode === 'development_validation' ? tr('Historical replay') : data.evidence_mode === 'synthetic_validation' ? tr('Fictional QA') : tr('Synthetic')}</span></div>
        {day && <div className="day-navigation">
          <button className="text-button" disabled={day === dates[0]} onClick={() => setMatchday(dates[dates.indexOf(day) - 1])}>{tr("‹ Previous matchday")}</button>
          <button className="text-button" disabled={day === dates[dates.length - 1]} onClick={() => setMatchday(dates[dates.indexOf(day) + 1])}>{tr("Next matchday ›")}</button>
          <button className="text-button" onClick={() => setMatchday(null)}>{tr("Show all matchdays")}</button>
        </div>}
        <p className="catalog-count">{fixtures.length} {fixtures.length === 1 ? tr('fixture') : tr('fixtures')} {tr("in this view")}{'total' in data && <span> · {data.total} {tr(data.total === 1 ? 'match' : 'matches')} {tr("in filtered catalog")}</span>}</p>
        {fixtures.length === 0 ? <div className="empty-state"><h3>{tr("No matches in this view")}</h3>{filtered ? <button type="button" className="text-button" onClick={resetFilters}>{tr("Clear filters and show all matches")}</button> : <p>{tr("No fixtures are available in this catalog.")}</p>}</div> :
          <ul className="fixture-list">{fixtures.map(f => <li key={f.fixture_key}><button id={'match-' + f.fixture_key} type="button" data-testid={'fixture-' + f.fixture_key} className="match-row" aria-pressed={selectedKey === f.fixture_key} disabled={blocked || loadingMore} aria-label={clubName(f.home_team_name) + ' versus ' + clubName(f.away_team_name) + ', ' + formatDate(f.match_date) + (f.saved_prediction_available ? ', saved replay' : ', outputs unavailable')} onClick={() => select(f)}>
            <span className="row-date">{formatDate(f.match_date)}</span>
            <span className="row-teams"><strong>{clubName(f.home_team_name)}</strong><small>v</small><strong>{clubName(f.away_team_name)}</strong></span>
            <span className="row-status">{f.saved_prediction_available ? tr('Saved replay') : tr('Outputs unavailable')}</span><span className="row-arrow" aria-hidden="true">›</span>
          </button></li>)}</ul>}
        {data.next_cursor && <button className="button button-secondary load-more" type="button" disabled={loadingMore || blocked} onClick={() => more(data.next_cursor!)}>{loadingMore ? tr('Loading fixtures…') : tr('Load more fixtures')}</button>}
        <p className="catalog-footnote">{tr("Source dates only. Kickoff and original capture times are unknown.")}</p>
      </div>
      <div id="match-calendar" className={'calendar-area' + (calendarOpen ? ' is-open' : '')}>
        <MatchCalendar key={day?.slice(0, 7)} dates={dates} selected={day} onSelect={date => { setMatchday(date); setCalendarOpen(false); }}/>
      </div>
    </div>}</AsyncState></div>
  </section>;
}
