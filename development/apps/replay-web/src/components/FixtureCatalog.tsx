import { useState } from 'react';
import type { FormEvent } from 'react';
import type { Catalog, Fixture } from '../api/display-contracts';
import { AsyncState } from './AsyncState';
import type { LoadState } from './AsyncState';
import { favouriteKey, useFavourites } from '../hooks/useFavourites';

export interface Filters { season: string; team: string; dateFrom: string; dateTo: string }
const EMPTY: Filters = { season: '', team: '', dateFrom: '', dateTo: '' };
export function FixtureCatalog({ state, selectedKey, select, reload, filter, more, blocked = false }: { state: LoadState<Catalog>; selectedKey: string | null; select: (fixture: Fixture) => void; reload: () => void; filter: (filters: Filters) => void; more: (cursor: string) => void; blocked?: boolean }) {
  const [filters, setFilters] = useState(EMPTY);
  const { favourites, notice, toggleFavourite } = useFavourites();
  const saved = state.status === 'success' && 'facets' in state.data ? state.data : undefined;
  const seasons = saved ? saved.facets.seasons : state.status === 'success' ? [...new Set(state.data.items.map(f => f.identity.season))] : [];
  function submit(e: FormEvent) { e.preventDefault(); filter(filters); }
  return <aside className="catalog-rail" aria-labelledby="catalog-heading">
    <div className="section-label">01 / SELECT A MATCH</div>
    <div className="catalog-title"><h2 id="catalog-heading">Replay catalog</h2><button type="button" className="text-button" onClick={reload}>Refresh catalog</button></div>
    <form onSubmit={submit} className="filters" aria-label="Fixture filters">
      <label>Season<select value={filters.season} onChange={e => setFilters({...filters, season: e.target.value})}><option value="">All seasons</option>{seasons.map(season => <option key={season} value={season}>{season}</option>)}</select></label>
      <label>Team{saved ? <select value={filters.team} onChange={e => setFilters({...filters, team: e.target.value})}><option value="">All teams</option>{saved.facets.teams.map(team => <option key={team.team_id} value={team.team_id}>{team.name}</option>)}</select> : <input type="search" value={filters.team} maxLength={64} placeholder="Exact team name" onChange={e => setFilters({...filters, team: e.target.value})}/>}</label>
      <div className="date-fields"><label>From<input type="date" value={filters.dateFrom} onChange={e => setFilters({...filters, dateFrom: e.target.value})}/></label><label>To<input type="date" value={filters.dateTo} onChange={e => setFilters({...filters, dateTo: e.target.value})}/></label></div>
      <div className="filter-actions"><button className="button button-secondary" type="submit">Apply filters</button><button className="text-button" type="button" onClick={() => { setFilters(EMPTY); filter(EMPTY); }}>Reset filters</button></div>
    </form>
    <p className="favourites-note small">Use the star to keep favourites in this browser.</p>
    {notice && <p className="favourites-notice small" role="status">{notice}</p>}
    <div data-testid="catalog-status"><AsyncState state={state} label="Catalog" retry={reload}>{catalog => <>
      <p className="catalog-count">{catalog.items.length} {catalog.items.length === 1 ? 'fixture' : 'fixtures'} in this view <span className="badge badge-subtle">{catalog.evidence_mode === 'development_validation' ? 'Historical replay' : catalog.evidence_mode === 'synthetic_validation' ? 'Fictional QA' : 'Synthetic'}</span>{'total' in catalog && <span className="small"> · {catalog.total} match{catalog.total === 1 ? '' : 'es'} in filtered catalog</span>}</p>
      {catalog.items.length === 0 ? <div className="empty-state"><h3>No matches in this view</h3><p>Reset filters to return to the catalog. Missing content is never generated.</p></div> : <ul className="fixture-list">{catalog.items.map((fixture, index) => {
        const key = favouriteKey(catalog, fixture); const favourited = favourites.has(key); const fixtureDate = formatDate(fixture.match_date);
        return <li key={fixture.fixture_key} className="fixture-card"><button type="button" data-testid={`fixture-${fixture.fixture_key}`} className={`fixture-button ${selectedKey === fixture.fixture_key ? 'selected' : ''}`} aria-pressed={selectedKey === fixture.fixture_key} disabled={blocked} onClick={() => select(fixture)}>
        <span className="fixture-meta"><span>{fixtureDate}</span><span className="fixture-number">{String(index + 1).padStart(2, '0')}</span></span>
        <span className="fixture-teams">{fixture.home_team_name}<span className="versus">v</span>{fixture.away_team_name}</span>
        <span className="fixture-availability">{fixture.saved_prediction_available ? 'Saved outputs available' : 'Saved outputs unavailable'}<span aria-hidden="true"> ↗</span></span>
      </button><button type="button" className="favourite-button" aria-label={`Favourite ${fixture.home_team_name} v ${fixture.away_team_name} on ${fixtureDate}`} aria-pressed={favourited} onClick={() => toggleFavourite(key)}><span aria-hidden="true">{favourited ? '★' : '☆'}</span> {favourited ? 'Favourited' : 'Favourite'}</button></li>;
      })}</ul>}
      {catalog.next_cursor && <button className="button button-secondary load-more" type="button" onClick={() => more(catalog.next_cursor!)}>Load more fixtures</button>}
      <p className="catalog-footnote">Source dates only. Kickoff and original capture times are unknown.</p>
    </>}</AsyncState></div>
  </aside>;
}
export function formatDate(value: string) { const [year, month, day] = value.split('-').map(Number); return new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' }).format(new Date(Date.UTC(year, month - 1, day))); }
