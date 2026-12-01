import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { UpcomingPage } from '../pages/UpcomingPage';
import {
  CAPTURE_LABELS, FRESHNESS_LABELS, MODEL_TASK_LABELS, parsePreparation, PREPARATION_REASONS, SOURCE_LABELS,
} from '../api/prediction-preparation';
import type { PreparationResponse } from '../api/prediction-preparation';
import { parseUpcomingFixture } from '../api/upcoming';


// Explicit local backend exports supply the four normal GET responses.
const responseDirectory = process.env.FYP_PREPARATION_MODEL_RESPONSES;
const CASES = ['matched', 'missing-version', 'incompatible-configuration', 'wrong-artifact-digest'] as const;

function responseCase(name: string, directory = responseDirectory): PreparationResponse {
  const value = JSON.parse(readFileSync(resolve(directory!, `${name}.json`), 'utf-8'));
  return parsePreparation(value, parseUpcomingFixture(value.fixture, value.checked_at_utc));
}

function transport(body: PreparationResponse) {
  const checked = new Date(body.checked_at_utc);
  vi.spyOn(Date, 'now').mockReturnValue(checked.getTime());
  const end = new Date(checked.getTime() + 14 * 86_400_000);
  const upcoming = {
    schema_version: 'upcoming-fixtures-v1', source: 'football-data.org', state: 'available', issue: null,
    retrieved_at_utc: body.checked_at_utc, checked_at_utc: body.checked_at_utc,
    next_refresh_at_utc: new Date(checked.getTime() + 300_000).toISOString(),
    window_start_date: checked.toISOString().slice(0, 10),
    window_end_date_exclusive: end.toISOString().slice(0, 10),
    cached: true, warnings: [], items: [body.fixture],
  };
  const fetch = vi.fn(async (url: string) => {
    const value = url.endsWith('/upcoming-fixtures') ? upcoming
      : url.endsWith(`/upcoming-fixtures/${body.provider_match_id}/preparation`) ? body
      : null;
    if (value === null) throw new Error('Unexpected request in the offline page test');
    return new Response(JSON.stringify(value), {status: 200});
  });
  vi.stubGlobal('fetch', fetch);
  return fetch;
}

beforeEach(() => {
  window.history.replaceState(null, '', '/?view=upcoming');
  localStorage.clear();
});

afterEach(() => {
  window.history.replaceState(null, '', '/');
  localStorage.clear();
});

describe.skipIf(!responseDirectory)('model compatibility through the normal preparation page', () => {
  it.each(CASES)('accepts the backend response for %s', name => {
    const body = responseCase(name);
    expect(body.snapshot_checks_passed).toBe(true);
    expect(body.checks.model.reason_code).toBe({
      matched: 'MODEL_COMPATIBLE',
      'missing-version': 'MODEL_VERSION_MISSING',
      'incompatible-configuration': 'MODEL_INPUT_CONFIGURATION_MISMATCH',
      'wrong-artifact-digest': 'MODEL_ARTIFACT_DIGEST_MISMATCH',
    }[name]);
  });

  it.each(CASES)('shows the model status and attributed task reasons for %s', async name => {
    const body = responseCase(name);
    const fetch = transport(body);
    const user = userEvent.setup();
    render(<UpcomingPage adminTools/>);
    await user.click(await screen.findByTestId(`upcoming-${body.provider_match_id}`));
    const region = screen.getByRole('region', {name: 'Prediction preparation'});
    await user.click(within(region).getByRole('button', {name: 'Check prediction preparation'}));
    await within(region).findByText(name === 'matched' ? 'Preparation incomplete' : 'Preparation blocked');
    expect(region).toHaveTextContent('Snapshot contract and association checks passed.');
    expect(region).toHaveTextContent('Model compatibility');
    expect(region).toHaveTextContent(PREPARATION_REASONS[body.checks.model.reason_code][1]);
    for (const [task, check] of Object.entries(body.model_tasks ?? {})) {
      const tasks = within(region).getByRole('region', {name: 'Model tasks'});
      const label = MODEL_TASK_LABELS[task as keyof typeof MODEL_TASK_LABELS];
      expect(within(tasks).getByText(label).parentElement)
        .toHaveTextContent(PREPARATION_REASONS[check.reason_code][1]);
    }
    expect(region).toHaveTextContent('Formal inference disabled.');
    expect(region).toHaveTextContent(PREPARATION_REASONS[body.checks.freshness.reason_code][1]);
    expect(region).toHaveTextContent('Source authenticity has not been verified.');
    expect(region).not.toHaveTextContent('Source authenticity, independent coverage and original publication remain unverified.');
    expect(within(region).queryByRole('alert')).not.toBeInTheDocument();
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it('accepts an older response with model evidence unverified and no per-task projection', () => {
    const body = responseCase('matched');
    delete body.model_tasks;
    body.checks.model = {status: 'unknown', reason_code: 'MODEL_EVIDENCE_UNVERIFIED'};
    expect(parsePreparation(body, body.fixture!)).toBe(body);
  });

  it('accepts an empty task projection when the server has no task attribution', () => {
    const body = responseCase('matched');
    body.model_tasks = {};
    body.checks.model = {status: 'unknown', reason_code: 'MODEL_VERSION_UNVERIFIED'};
    expect(parsePreparation(body, body.fixture!)).toBe(body);
  });

  it.each([
    {other: {status: 'passed', reason_code: 'MODEL_COMPATIBLE'}},
    {wdl: {status: 'passed', reason_code: 'MODEL_VERSION_MISSING'}},
    {wdl: {status: 'passed', reason_code: 'SCHEDULE_CURRENT'}},
    {wdl: {status: 'unknown', reason_code: 'MODEL_REASON_UNKNOWN'}},
  ])('rejects a malformed or unrelated model task check %#', tasks => {
    const body = responseCase('matched');
    expect(() => parsePreparation({...body, model_tasks: tasks}, body.fixture!)).toThrow();
  });

  it.each([undefined, {}, {wdl: {status: 'passed', reason_code: 'MODEL_COMPATIBLE'}}])(
    'requires three explicit compatible task checks for an overall model pass %#', tasks => {
      const body = responseCase('matched');
      expect(() => parsePreparation({...body, model_tasks: tasks}, body.fixture!)).toThrow();
    },
  );

  it.each(['passed', 'unknown'] as const)('rejects a blocked task under an overall %s status', status => {
    const body = responseCase('matched');
    body.checks.model = status === 'passed'
      ? {status, reason_code: 'MODEL_COMPATIBLE'}
      : {status, reason_code: 'MODEL_VERSION_UNVERIFIED'};
    body.model_tasks = {wdl: {status: 'blocked', reason_code: 'MODEL_VERSION_MISSING'}};
    expect(() => parsePreparation(body, body.fixture!)).toThrow();
  });
});

const freshnessDirectory = process.env.FYP_PREPARATION_FRESHNESS_RESPONSES;
const authDirectory = process.env.FYP_PREPARATION_AUTH_RESPONSES;
describe.skipIf(!authDirectory)('source authentication through the preparation page', () => {
  it.each(['trusted', 'missing', 'swapped', 'late'])('shows individual captures for %s', async name => {
    const body = responseCase(name, authDirectory);
    const fetch = transport(body);
    const user = userEvent.setup();
    render(<UpcomingPage adminTools/>);
    await user.click(await screen.findByTestId('upcoming-560643'));
    await user.click(screen.getByRole('button', {name:'Check prediction preparation'}));
    const region = await screen.findByRole('region', {name:'Source authentication evidence'});
    for (const [source, label] of Object.entries(SOURCE_LABELS)) {
      const details = within(region).getByText(label).nextElementSibling as HTMLElement;
      const item = body.source_authentication_items![source as keyof typeof SOURCE_LABELS]!;
      expect(details.querySelector('strong')?.textContent?.toLowerCase()).toBe(item.status);
      for (const evidence of item.evidence) {
        const line = within(details).getByText(evidence.capture_id).closest('li')!;
        expect(line).toHaveTextContent(CAPTURE_LABELS[evidence.role]);
        expect(line).toHaveTextContent(PREPARATION_REASONS[evidence.reason_code][1]);
      }
    }
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it('rejects an aggregate pass with a missing source, a duplicate role or a contradictory check', () => {
    const body = responseCase('trusted', authDirectory);
    const entries = body.source_authentication_items!;
    const oddspapi = entries.oddspapi!;
    for (const changed of [
      {...entries, 'football-data.co.uk':undefined},
      {...entries, oddspapi:{...oddspapi, evidence:[oddspapi.evidence[0], oddspapi.evidence[0]]}},
      {...entries, oddspapi:{...oddspapi, status:'unknown', reason_code:'SOURCE_AUTHENTICATION_UNVERIFIED'}},
    ]) {
      expect(() => parsePreparation({...body, source_authentication_items:changed}, body.fixture!)).toThrow();
    }
  });
});

describe.skipIf(!freshnessDirectory)('input freshness through the preparation page', () => {
  it.each(['matched', 'score-before-cutoff', 'score-after-cutoff', 'missing-evidence', 'synthetic-pass'])(
    'renders the five sets of revision evidence and their rules for %s', async name => {
      const body = responseCase(`freshness-${name}`, freshnessDirectory);
      const fetch = transport(body);
      const user = userEvent.setup();
      render(<UpcomingPage adminTools/>);
      await user.click(await screen.findByTestId('upcoming-560643'));
      await user.click(screen.getByRole('button', {name: 'Check prediction preparation'}));
      const region = await screen.findByRole('region', {name: 'Input freshness'});
      for (const [key, label] of Object.entries(FRESHNESS_LABELS)) {
        const item = body.freshness_items![key as keyof typeof FRESHNESS_LABELS]!;
        const row = within(region).getByText(label).parentElement;
        expect(row).toHaveTextContent(PREPARATION_REASONS[item.revision_reason_code][1]);
        expect(row).toHaveTextContent(PREPARATION_REASONS[item.policy_reason_code][1]);
      }
      expect(body.checks.freshness.status).toBe(name === 'score-before-cutoff' ? 'blocked'
        : name === 'synthetic-pass' ? 'passed' : 'unknown');
      expect(screen.getByText('Source authenticity').parentElement).toHaveTextContent('Unknown');
      expect(fetch).toHaveBeenCalledTimes(2);
    });
});
