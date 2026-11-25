import {readFileSync} from 'node:fs';
import {join} from 'node:path';
import {afterEach, describe, expect, it, vi} from 'vitest';
import {render, screen, within} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {DevelopmentHistoryPage} from '../pages/DevelopmentHistoryPage';
import {ForecastEvaluationPage} from '../pages/ForecastEvaluationPage';

const responses = process.env.FYP_TEST_STRICT_FR31_REPORT;
const recordId = '2f690762-008b-4de6-9952-446e97734ef9';
const detailPath = '/api/v1/development-previews/' + recordId;

function response(name: string) {
  return new Response(readFileSync(join(responses!, name + '.json'), 'utf8'), {status: 200});
}

afterEach(() => {
  vi.unstubAllGlobals();
  window.history.replaceState(null, '', '/');
});

describe.skipIf(!responses)('rendering the isolated strict FR31 responses', () => {
  it('settles the pending strict history entry through the shared admin control', async () => {
    window.history.replaceState(null, '', '/?view=development-history&record=' + recordId);
    let linked = false;
    const fetch = vi.fn(async (url: string, options?: RequestInit) => {
      if (url === detailPath) return response('pending-history');
      if (url.startsWith('/api/v1/development-previews?')) {
        return response(linked ? 'linked-listing' : 'pending-listing');
      }
      if (url === detailPath + '/verified-result' && options?.method === 'POST') {
        linked = true;
        return response('linked-receipt');
      }
      throw new Error('Unexpected request in the isolated FR31 page test');
    });
    vi.stubGlobal('fetch', fetch);
    render(<DevelopmentHistoryPage/>);
    const association = within(await screen.findByRole('region', {name: 'Final result association'}));
    expect(association.getByText('Awaiting verified result')).toBeInTheDocument();
    await userEvent.click(association.getByRole('button', {name: 'Link retained final result (admin)'}));
    expect(await association.findByText('Verified final score: 2–1 (home–away)')).toBeInTheDocument();
    expect(association.getByText('Completed-match evaluation: Eligible.')).toBeInTheDocument();
    expect(fetch.mock.calls.filter(([, options]) => options?.method === 'POST')).toHaveLength(1);
  });

  it('shows one eligible match and the same record trace in each evaluation pipeline', async () => {
    vi.stubGlobal('fetch', vi.fn(async (url: string) => {
      if (url.startsWith('/api/v1/forecast-evaluation')) return response('forecast-evaluation');
      throw new Error('Unexpected request in the isolated evaluation page test');
    }));
    render(<ForecastEvaluationPage/>);
    const groups = await screen.findAllByText(/^Eligible matches: 1 ·/);
    expect(groups).toHaveLength(3);
    const traces = screen.getAllByText('Match 560642 · Record ' + recordId);
    expect(traces).toHaveLength(3);
    for (const trace of traces) {
      expect(trace).toHaveAttribute('href', '?view=development-history&record=' + recordId);
    }
  });
});
