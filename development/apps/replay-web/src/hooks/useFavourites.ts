import { useState } from 'react';
import { CATALOG_IDS } from '../api/contracts';
import type { Catalog, Fixture } from '../api/display-contracts';
import { isSavedId } from '../api/saved-contracts';
import type { UpcomingFixture } from '../api/upcoming';

export const FAVOURITES_STORAGE_KEY = 'fyp-replay:favourites:v1';
const UNREADABLE = 'Saved favourites could not be fully restored. You can mark favourites again.';
const UNAVAILABLE = 'Favourites storage is unavailable. Changes may not be saved for your next visit.';
const UNSAVED = 'Favourites could not be saved. Your changes are available for this visit only.';
type FavouritesState = { keys: Set<string>; notice: string | null };

// Fixture keys are scoped to their evidence mode and catalog, not a row or replay record.
export function favouriteKey(catalog: Pick<Catalog, 'catalog_id' | 'evidence_mode'>, fixture: Pick<Fixture, 'fixture_key'>) {
  return `${catalog.evidence_mode}:${catalog.catalog_id}:${fixture.fixture_key}`;
}

export function providerFavouriteKey(fixture: Pick<UpcomingFixture, 'provider' | 'competition_id' | 'provider_match_id'>) {
  return `${fixture.provider}:${fixture.competition_id}:${fixture.provider_match_id}`;
}

function validKey(value: unknown): value is string {
  if (typeof value !== 'string') return false;
  const parts = value.split(':');
  if (parts.length !== 3) return false;
  const [mode, catalog, fixture] = parts;
  if (mode === 'football-data.org') return catalog === '2021' && /^[1-9]\d*$/.test(fixture) && Number.isSafeInteger(Number(fixture));
  if (mode === 'synthetic_demo') return CATALOG_IDS.some(id => id === catalog) && /^syn-00[1-4]$/.test(fixture);
  return (mode === 'development_validation' || mode === 'synthetic_validation') && isSavedId(catalog) && isSavedId(fixture);
}

function restoreFavourites(): FavouritesState {
  let raw: string | null;
  try { raw = window.localStorage.getItem(FAVOURITES_STORAGE_KEY); }
  catch { return { keys: new Set(), notice: UNAVAILABLE }; }
  if (raw === null) return { keys: new Set(), notice: null };
  try {
    const saved: unknown = JSON.parse(raw);
    if (saved === null || typeof saved !== 'object' || !('version' in saved) || saved.version !== 1 || !('keys' in saved) || !Array.isArray(saved.keys)) {
      return { keys: new Set(), notice: UNREADABLE };
    }
    const keys = saved.keys.filter(validKey);
    return { keys: new Set(keys), notice: keys.length === saved.keys.length ? null : UNREADABLE };
  } catch { return { keys: new Set(), notice: UNREADABLE }; }
}

export function useFavourites() {
  const [state, setState] = useState(restoreFavourites);
  function toggleFavourite(key: string) {
    const keys = new Set(state.keys);
    if (keys.has(key)) keys.delete(key); else keys.add(key);
    let notice: string | null = null;
    try { window.localStorage.setItem(FAVOURITES_STORAGE_KEY, JSON.stringify({ version: 1, keys: [...keys] })); }
    catch { notice = UNSAVED; }
    setState({ keys, notice });
  }
  return { favourites: state.keys, notice: state.notice, toggleFavourite };
}
