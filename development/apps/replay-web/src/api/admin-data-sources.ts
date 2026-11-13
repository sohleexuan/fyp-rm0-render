import { AuthError } from './admin';

export const TIME_LABELS = {
  collection_first_at_utc:'First recorded collection (UTC)',
  collection_last_at_utc:'Last recorded collection (UTC)',
  processing_report_created_at_utc:'Processing report created (UTC)',
  imported_at_utc:'Imported (UTC)', provider_updated_at_utc:'Provider updated (UTC)',
} as const;
export const METADATA_LABELS = {
  configuration:'Business configuration', acquisition_manifest:'Acquisition manifest', processing_report:'Processing report',
} as const;
export const METADATA_STATES = {
  valid:'Exists; valid metadata', incomplete:'Exists; incomplete metadata',
  missing:'Missing', invalid:'Exists; invalid metadata', unreadable:'Cannot safely read', not_applicable:'Not applicable',
} as const;
type MetadataState = keyof typeof METADATA_STATES;
export type DataSource = {
  id: 'historical-csv' | 'upcoming-provider'; name: string; purpose: string;
  configured_seasons: string[]; recorded_seasons: string[];
  date_coverage: {from: string | null; to: string | null; basis:'source_calendar_dates' | 'not_recorded'};
  times: Record<keyof typeof TIME_LABELS, string | null>;
  metadata: Record<keyof typeof METADATA_LABELS, MetadataState>;
  online: {status:'not_checked'; checked_at_utc:null}; warnings:string[];
};

function invalid(): never { throw new AuthError(503); }
function object(value: unknown): Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : invalid();
}
function text(value: unknown, max = 240): string {
  return typeof value === 'string' && value.length > 0 && value.length <= max ? value : invalid();
}
function seasons(value: unknown): string[] {
  if (!Array.isArray(value) || value.length > 64) return invalid();
  return value.map(item => {
    const label = text(item, 7);
    return /^20\d{2}\/\d{2}$/.test(label) ? label : invalid();
  });
}
function calendarDate(value: unknown): string | null {
  if (value === null) return null;
  const label = text(value, 10);
  return /^\d{4}-\d{2}-\d{2}$/.test(label) && new Date(label).toISOString().slice(0,10) === label ? label : invalid();
}

export function parseDataSources(value: unknown): DataSource[] {
  const envelope = object(value);
  if (envelope.schema_version !== 'admin-data-sources-v1' || !Array.isArray(envelope.sources) || envelope.sources.length > 2) return invalid();
  const seen = new Set<string>();
  return envelope.sources.map(raw => {
    const source = object(raw);
    if ((source.id !== 'historical-csv' && source.id !== 'upcoming-provider') || seen.has(source.id)) return invalid();
    seen.add(source.id);
    const coverage = object(source.date_coverage), rawTimes = object(source.times), rawMetadata = object(source.metadata), online = object(source.online);
    if ((coverage.basis !== 'source_calendar_dates' && coverage.basis !== 'not_recorded') || online.status !== 'not_checked' || online.checked_at_utc !== null) return invalid();
    const from = calendarDate(coverage.from), to = calendarDate(coverage.to);
    if ((from === null) !== (to === null) || (from !== null && to !== null && from > to) ||
        (coverage.basis === 'not_recorded') !== (from === null)) return invalid();
    const times = {} as DataSource['times'];
    for (const key of Object.keys(TIME_LABELS) as (keyof typeof TIME_LABELS)[]) {
      const value = rawTimes[key];
      if (value !== null && (typeof value !== 'string' || value.length > 32 || !value.endsWith('Z') || !Number.isFinite(Date.parse(value)))) return invalid();
      times[key] = value as string | null;
    }
    const metadata = {} as DataSource['metadata'];
    for (const key of Object.keys(METADATA_LABELS) as (keyof typeof METADATA_LABELS)[]) {
      const state = rawMetadata[key];
      if (typeof state !== 'string' || !Object.hasOwn(METADATA_STATES, state)) return invalid();
      metadata[key] = state as MetadataState;
    }
    if (!Array.isArray(source.warnings) || source.warnings.length > 12) return invalid();
    return {id:source.id, name:text(source.name), purpose:text(source.purpose),
      configured_seasons:seasons(source.configured_seasons), recorded_seasons:seasons(source.recorded_seasons),
      date_coverage:{from, to, basis:coverage.basis}, times, metadata,
      online:{status:'not_checked', checked_at_utc:null}, warnings:source.warnings.map(warning => text(warning))};
  });
}

export async function fetchDataSources(signal: AbortSignal): Promise<DataSource[]> {
  const response = await fetch('/api/v1/admin/data-sources', {credentials:'same-origin', cache:'no-store', signal});
  if (!response.ok) throw new AuthError(response.status);
  return parseDataSources(await response.json());
}
