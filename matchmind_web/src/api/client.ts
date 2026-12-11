import { ContractError } from './contracts';
import { parseDisplayResponse, validContext } from './display-contracts';
import type { Association, Responses } from './display-contracts';

export class ApiError extends Error {
  constructor(public code: string, public status: number, public retryable: boolean, public requestId: string | null = null) {
    super(status === 409 ? 'The catalog changed. Refresh the catalog to continue.' : status === 503 ? 'The display service is temporarily unavailable.' : code === 'INVALID_RESPONSE' ? 'The response could not be verified for this match.' : 'The requested saved content could not be loaded.');
    this.name = 'ApiError';
  }
}
const BASE = import.meta.env.VITE_API_BASE_URL ?? '';
export async function get<K extends keyof Responses>(kind: K, path: string, signal: AbortSignal, expected: Association = {}, query: Record<string, string> = {}): Promise<Responses[K]> {
  const hasContext = expected.catalog_id !== undefined || expected.catalog_revision !== undefined;
  if ((kind !== 'catalog' || hasContext) && !validContext(expected)) throw new ApiError('INVALID_CATALOG_CONTEXT', 500, false);
  if (Object.hasOwn(query, 'catalog_id') || (query.cursor !== undefined && !hasContext)) throw new ApiError('INVALID_CATALOG_CONTEXT', 500, false);
  const params = new URLSearchParams(query);
  if (expected.catalog_id !== undefined) params.set('catalog_id', expected.catalog_id);
  let response: Response;
  try { response = await fetch(`${BASE}/api/v1/${path}?${params}`, { signal, headers: { Accept: 'application/json' }, cache: 'no-store' }); }
  catch (error) { if (signal.aborted) throw error; throw new ApiError('NETWORK_ERROR', 0, true); }
  if (!response.ok) {
    let code = 'REQUEST_FAILED'; let retryable = response.status === 503; let requestId: string | null = null;
    try {
      const body: unknown = await response.json();
      if (body && typeof body === 'object' && 'error' in body && body.error && typeof body.error === 'object') {
        const e = body.error as Record<string, unknown>;
        if (typeof e.code === 'string' && /^[A-Z_]+$/.test(e.code)) code = e.code;
        if (typeof e.retryable === 'boolean') retryable = e.retryable;
        if (typeof e.request_id === 'string' && /^[A-Za-z0-9_-]{1,128}$/.test(e.request_id)) requestId = e.request_id;
      }
    } catch { /* Keep a safe local error; server text never reaches the display. */ }
    throw new ApiError(code, response.status, retryable, requestId);
  }
  try { return parseDisplayResponse(kind, await response.json(), expected); }
  catch (error) { if (signal.aborted) throw error; if (error instanceof ContractError || error instanceof SyntaxError) throw new ApiError('INVALID_RESPONSE', 500, false); throw error; }
}
