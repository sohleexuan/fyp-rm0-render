import {render, screen} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {expect, it, vi} from 'vitest';
import {AdminStrictCollections} from '../components/AdminStrictCollections';

it('reads the release on entry and imports the selected ZIP only on explicit submission', async () => {
  const user = userEvent.setup();
  const release = {season_id: 2502, completed_matches: 100, archive_sha256: 'a'.repeat(64),
    source: 'release', observed_at_utc: '2026-11-01T00:00:00Z', accepted_at_utc: null};
  const accepted = {...release, completed_matches: 110, archive_sha256: 'b'.repeat(64),
    source: 'postgres', accepted_at_utc: '2026-11-25T00:00:00Z'};
  const send = vi.fn().mockResolvedValueOnce(Response.json(release))
    .mockResolvedValueOnce(Response.json({...accepted, already_accepted: false}))
    .mockResolvedValueOnce(Response.json({...accepted, already_accepted: true}));
  vi.stubGlobal('fetch', send);
  render(<AdminStrictCollections onUnauthorized={vi.fn()}/>);
  expect(await screen.findByText('100')).toBeVisible();
  const submit = screen.getByRole('button', {name: 'Import signed collection'});
  expect(submit).toBeDisabled();
  const file = new File(['signed archive'], 'season.zip', {type: 'application/zip'});
  await user.upload(screen.getByLabelText('Signed collection ZIP'), file);
  expect(send).toHaveBeenCalledTimes(1);
  await user.click(submit);
  expect(await screen.findByText('Signed collection imported.')).toBeVisible();
  expect(screen.getByText('110')).toBeVisible();
  expect(screen.getByText('PostgreSQL')).toBeVisible();
  expect(send).toHaveBeenNthCalledWith(2, '/api/v1/admin/strict-collections', expect.objectContaining({
    method: 'POST', body: file, headers: {'Content-Type': 'application/zip', 'X-FYP-Admin': '1'},
  }));
  await user.click(submit);
  expect(await screen.findByText('This signed collection was already accepted.')).toBeVisible();
});
