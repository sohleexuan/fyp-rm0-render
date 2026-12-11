export type TableVenue = 'all' | 'home' | 'away';

export function tableUrl(season: string, club?: string, venue: TableVenue = 'all') {
  const params = new URLSearchParams({season});
  if (club) params.set('club', club);
  if (venue !== 'all') params.set('venue', venue);
  return '/table?' + params;
}
