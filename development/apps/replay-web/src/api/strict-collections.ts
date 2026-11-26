import {AuthError} from './admin';

export const MAX_COLLECTION_BYTES = 8 * 1024 * 1024;
export type SeasonArchive = {
  season_id: number;
  completed_matches: number;
  archive_sha256: string;
  source: 'release' | 'postgres';
  observed_at_utc: string;
  accepted_at_utc: string | null;
  already_accepted?: boolean;
};

export async function seasonArchive(signal: AbortSignal, file?: File): Promise<SeasonArchive> {
  const response = await fetch('/api/v1/admin/strict-collections', {
    credentials: 'same-origin', cache: 'no-store', signal,
    ...(file && {method: 'POST', headers: {'Content-Type': 'application/zip', 'X-FYP-Admin': '1'}, body: file}),
  });
  if (!response.ok) {
    if (response.status === 409) {
      const reason = (await response.json().catch(() => null))?.error;
      if (typeof reason === 'string' && /^[A-Z][A-Z0-9_]{0,79}$/.test(reason))
        throw new Error(`Collection rejected (${reason}).`);
    }
    throw new AuthError(response.status);
  }
  const value = await response.json();
  if (!value || !Number.isSafeInteger(value.season_id) || value.season_id <= 0 ||
      !Number.isSafeInteger(value.completed_matches) || value.completed_matches < 0 ||
      typeof value.archive_sha256 !== 'string' || !/^[a-f0-9]{64}$/.test(value.archive_sha256) ||
      !['release', 'postgres'].includes(value.source) || typeof value.observed_at_utc !== 'string' ||
      !Number.isFinite(Date.parse(value.observed_at_utc)) ||
      !(value.accepted_at_utc === null || (typeof value.accepted_at_utc === 'string' && Number.isFinite(Date.parse(value.accepted_at_utc)))) ||
      (file && typeof value.already_accepted !== 'boolean'))
    throw new Error('Invalid collection receipt.');
  return value;
}
