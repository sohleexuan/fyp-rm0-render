import { CATALOG_IDS, ContractError, parseResponse } from './contracts';
import type * as Synthetic from './contracts';
import { isSavedId, parseSavedResponse } from './saved-contracts';
import type { SavedAssociation, SavedResponses } from './saved-contracts';

export type Responses = {[K in keyof Synthetic.Responses]: Synthetic.Responses[K] | SavedResponses[K]};
export type Catalog = Responses['catalog'];
export type Replay = Responses['replay'];
export type Inputs = Responses['inputs'];
export type Actual = Responses['actual'];
export type Explanations = Responses['explanations'];
export type Model = Responses['model'];
export type Fixture = Catalog['items'][number];
export type Association = SavedAssociation;
export type CatalogContext = Synthetic.CatalogContext & {evidence_mode?: string; synthetic_authored?: boolean};
export type {Source, Wdl, Ou} from './contracts';
export function validContext(expected: Association) {return (CATALOG_IDS.some(id => id === expected.catalog_id) || isSavedId(expected.catalog_id)) && expected.catalog_revision === expected.catalog_id;}
export function parseDisplayResponse<K extends keyof Responses>(kind: K, data: unknown, expected: Association = {}): Responses[K] {
  if (data === null || typeof data !== 'object' || !('schema_version' in data) || !('evidence_mode' in data)) throw new ContractError();
  if (typeof data.schema_version === 'string' && data.schema_version.startsWith('saved-replay-') && (data.evidence_mode === 'development_validation' || data.evidence_mode === 'synthetic_validation')) return parseSavedResponse(kind, data, expected);
  if (data.evidence_mode === 'synthetic_demo') {const parsed = parseResponse(kind, data, expected); if (expected.evidence_mode !== undefined && expected.evidence_mode !== parsed.evidence_mode) throw new ContractError(); return parsed;}
  throw new ContractError();
}
