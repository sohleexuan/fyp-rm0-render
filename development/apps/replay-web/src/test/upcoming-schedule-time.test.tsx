import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { UpcomingPage } from '../pages/UpcomingPage';
import type { UpcomingResponse } from '../api/upcoming';

const retrieved = '2026-11-19T14:00:00.000Z';
const viewTime = '2026-11-19T14:02:00.000Z';
const laterView = '2026-11-19T14:08:00.000Z';

function response(mode: 'archive' | 'provider', checked: string): UpcomingResponse {
  return {
    schema_version: 'upcoming-fixtures-v1', source: 'football-data.org', schedule_mode: mode,
    state: 'empty', issue: null, retrieved_at_utc: retrieved, checked_at_utc: checked,
    next_refresh_at_utc: mode === 'archive' ? null : '2026-11-19T14:05:00.000Z',
    window_start_date: '2026-11-19', window_end_date_exclusive: '2026-12-03',
    cached: true, warnings: [], items: [],
  };
}

function stubSchedule(...responses: UpcomingResponse[]) {
  const fetch = vi.fn<() => Promise<Response>>();
  for (const body of responses) {
    fetch.mockResolvedValueOnce(new Response(JSON.stringify(body), {status: 200}));
  }
  vi.stubGlobal('fetch', fetch);
  return fetch;
}

afterEach(() => vi.unstubAllGlobals());

it('keeps the original archive retrieval time when the view is checked again', async () => {
  const fetch = stubSchedule(response('archive', viewTime), response('archive', laterView));
  const user = userEvent.setup();
  render(<UpcomingPage/>);
  await screen.findByText('Archived provider fixtures');
  expect(screen.getByText('Source retrieved').querySelector('time')).toHaveAttribute('datetime', retrieved);
  expect(screen.getByText('Viewed at').querySelector('time')).toHaveAttribute('datetime', viewTime);
  expect(screen.queryByText(/Next provider refresh eligible/)).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', {name: 'Refresh fixtures'}));
  await screen.findByText('Archived provider fixtures');
  expect(screen.getByText('Source retrieved').querySelector('time')).toHaveAttribute('datetime', retrieved);
  expect(screen.getByText('Viewed at').querySelector('time')).toHaveAttribute('datetime', laterView);
  expect(fetch.mock.calls).toHaveLength(2);
});

it('shows the accepted source timestamp and refresh eligibility for provider schedules', async () => {
  const body = response('provider', laterView);
  stubSchedule({...body, state: 'stale', issue: 'CACHE_EXPIRED'});
  render(<UpcomingPage/>);
  const notice = await screen.findByText('Stale fixtures — update delayed');
  const status = within(notice.parentElement!);
  expect(status.getByText('Source retrieved').querySelector('time')).toHaveAttribute('datetime', retrieved);
  expect(status.getByText('Viewed at').querySelector('time')).toHaveAttribute('datetime', laterView);
  expect(status.getByText(/Next provider refresh eligible/)).toBeInTheDocument();
});

it('shows the cached schedule warning when the database is unavailable', async () => {
  stubSchedule({...response('provider', laterView), state: 'stale', issue: 'SCHEDULE_SNAPSHOT_READ_FAILED'});
  render(<UpcomingPage/>);
  await screen.findByText('The latest fixture update is temporarily unavailable.');
  expect(screen.getByRole('button', {name: 'Refresh fixtures'})).toBeEnabled();
});
