import { render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { MatchPrediction } from '../components/MatchPrediction'
import saved from './fixtures/public-560653.json'
const f = saved.fixture
const component = (mid = f.provider_match_id, ko = f.kickoff_at_utc) => (
  <MatchPrediction mid={mid} kickoff={ko} season={f.season_label} />
)
const reply = (v: unknown) => new Response(JSON.stringify(v))
afterEach(() => vi.unstubAllGlobals())
it('reads saved markets directly as an anonymous visitor', async () => {
  const fetch = vi.fn().mockResolvedValue(reply(saved))
  vi.stubGlobal('fetch', fetch)
  render(component())
  expect(await screen.findByText('38.76%')).toBeVisible()
  for (const text of [
    '27.88%',
    '33.36%',
    '63.31%',
    '36.69%',
    '1.25',
    '1.38',
    '1–1 · 12.41%',
    'Saved development preview',
  ])
    expect(screen.getByText(text)).toBeInTheDocument()
  expect(fetch.mock.calls[0][1].credentials).toBe('omit')
})
it('discards a previous selection that returns late', async () => {
  let finish!: (r: Response) => void
  vi.stubGlobal(
    'fetch',
    vi
      .fn()
      .mockReturnValueOnce(
        new Promise<Response>((r) => {
          finish = r
        }),
      )
      .mockResolvedValueOnce(reply(null)),
  )
  const view = render(component())
  view.rerender(component(560668, '2026-12-01T20:00:00Z'))
  expect(await screen.findByText(/No prediction is available/)).toBeVisible()
  finish(reply(saved))
  expect(screen.queryByText('38.76%')).toBeNull()
})
it('rejects a record for a different fixture', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(reply(saved)))
  render(component(560668, '2026-12-01T20:00:00Z'))
  expect(await screen.findByRole('alert')).toBeVisible()
})
it('keeps provider failure distinct from an empty result', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 503 })))
  render(component())
  expect(await screen.findByText('Try again')).toBeVisible()
  expect(screen.queryByText(/No prediction is available/)).toBeNull()
})
