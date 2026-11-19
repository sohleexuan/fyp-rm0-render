const assert = require('node:assert/strict');

const sources = {'football-data.org': 'Football-Data.org', 'football-data.co.uk': 'Football-Data.co.uk', oddspapi: 'OddsPapi'};
const roles = {
  season_fixtures: 'Full-season fixtures and scores',
  season_results_csv: 'Season results and shots CSV',
  historical_completions: 'Historical full-time batch',
  coverage_gap: 'League coverage interval query',
};

async function inspectSources(preparation, body, name) {
  const expected = {
    trusted: ['passed', null],
    missing: ['unknown', 'SOURCE_CAPTURE_PROOF_MISSING'],
    swapped: ['blocked', 'SOURCE_CAPTURE_BINDING_MISMATCH'],
    late: ['unknown', 'SOURCE_CAPTURE_PROOF_LATE'],
  };
  const [status, fault] = expected[name];
  const region = preparation.getByRole('region', {name: 'Source authentication evidence'});
  await region.waitFor();
  assert.equal(body.checks.source_authentication.status, status);
  const summary = await preparation.getByText('Source authenticity', {exact:true}).locator('xpath=following-sibling::dd[1]').innerText();
  assert.ok(summary.toLowerCase().startsWith(status));
  const displayed = {};
  const failures = [];
  assert.deepEqual(Object.keys(body.source_authentication_items).sort(), Object.keys(sources).sort());
  for (const [source, label] of Object.entries(sources)) {
    const dd = region.getByText(label, {exact:true}).locator('xpath=following-sibling::dd[1]');
    const sourceState = body.source_authentication_items[source];
    const displayedState = await dd.locator('strong').first().innerText();
    assert.equal(displayedState.toLowerCase(), sourceState.status);
    if (name === 'trusted') assert.equal(sourceState.status, 'passed');
    assert.equal(await dd.locator('li').count(), sourceState.evidence.length);
    const evidence = [];
    for (const capture of sourceState.evidence) {
      const li = dd.locator('li').filter({hasText:roles[capture.role]});
      assert.equal(await li.locator('code').innerText(), capture.capture_id);
      const reason = await li.locator('p').innerText();
      assert.ok(reason.toLowerCase().startsWith(capture.status));
      const messages = {
        SOURCE_CAPTURE_AUTHENTICATED: 'verifies the expected HTTPS host',
        SOURCE_CAPTURE_PROOF_MISSING: 'receipt for this capture is missing',
        SOURCE_CAPTURE_PROOF_LATE: 'after the snapshot cutoff',
        SOURCE_CAPTURE_BINDING_MISMATCH: 'different capture',
      };
      assert.ok(messages[capture.reason_code] && reason.includes(messages[capture.reason_code]), capture.reason_code);
      if (capture.status !== 'passed') failures.push([source, capture.role, capture.reason_code]);
      evidence.push({...capture, rendered:await li.innerText()});
    }
    displayed[source] = {status:sourceState.status, evidence};
  }
  assert.equal(Object.values(displayed).reduce((n, source) => n + source.evidence.length, 0), 4);
  assert.equal(failures.length, fault ? 1 : 0);
  if (fault) assert.equal(failures[0][2], fault);
  if (name === 'swapped') assert.deepEqual(failures[0].slice(0,2), ['oddspapi', 'historical_completions']);
  if (name === 'missing' || name === 'late') assert.deepEqual(failures[0].slice(0,2), ['oddspapi', 'coverage_gap']);
  return {sources:displayed, summary, failures};
}

module.exports = {inspectSources};
