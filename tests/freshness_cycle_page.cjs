// Read the real preparation response and its rendered evidence in a fresh browser context.
const assert = require('node:assert/strict');
const { chromium } = require(process.argv[2]);
const hosts = JSON.parse(process.argv[3]);
const authentication = process.argv[4] === 'source_authentication';
const joint = process.argv[4] === 'joint';
const items = {
  target_fixture: 'Target fixture',
  history_inventory: 'Historical match list',
  scores: 'Final scores',
  shots: 'Shots and shots on target',
  completion_times: 'Actual full-time UTC',
};

async function inspectFreshness(preparation, body, passed) {
  assert.equal(body.checks.freshness.status, passed ? 'passed' : 'unknown');
  await preparation.getByRole('region', {name: 'Input freshness'}).waitFor();
  const rows = await preparation.locator('dl.fixture-details dt').evaluateAll(nodes =>
    Object.fromEntries(nodes.map(node => [node.innerText.trim(), node.nextElementSibling.innerText.trim()])));
  const dimensions = {};
  assert.deepEqual(Object.keys(body.freshness_items).sort(), Object.keys(items).sort());
  for (const [key, label] of Object.entries(items)) {
    const item = body.freshness_items[key];
    if (passed) {
      assert.equal(item.status, 'passed');
      assert.equal(item.revision_status, 'passed');
      assert.equal(item.policy_status, 'passed');
    }
    const rendered = rows[label];
    assert.ok(rendered && rendered.toLowerCase().startsWith(item.status));
    assert.ok(rendered.toLowerCase().includes('revision: ' + item.revision_status));
    assert.ok(rendered.toLowerCase().includes('policy: ' + item.policy_status));
    dimensions[key] = {label, rendered, ...item};
  }
  assert.ok(rows['Feature freshness'].toLowerCase().startsWith(body.checks.freshness.status));
  return {dimensions, summary: rows['Feature freshness'], source_authentication: rows['Source authenticity']};
}

async function main() {
  const browser = await chromium.launch({channel: 'chrome', headless: true, args: ['--disable-background-networking']});
  const report = {chrome: await browser.version(), cases: {}};
  try {
    for (const [name, port] of Object.entries(hosts)) {
      const origin = 'http://127.0.0.1:' + port;
      const context = await browser.newContext({baseURL: origin, serviceWorkers: 'block'});
      const external = [];
      await context.route('**/*', route => {
        if (new URL(route.request().url()).origin === origin) return route.continue();
        external.push(new URL(route.request().url()).origin);
        return route.abort();
      });
      try {
        const page = await context.newPage();
        const path = '/api/v1/upcoming-fixtures/560643/preparation';
        const preparationMethods = [];
        const mutations = [];
        page.on('request', req => {
          if (new URL(req.url()).pathname === path) preparationMethods.push(req.method());
          if (!['GET', 'HEAD'].includes(req.method())) mutations.push(req.method());
        });
        await page.goto('/?view=upcoming');
        await page.getByTestId('upcoming-560643').click();
        const preparation = page.getByRole('region', {name: 'Prediction preparation'});
        const pending = page.waitForResponse(res => new URL(res.url()).pathname === path);
        await preparation.getByRole('button', {name: 'Check prediction preparation'}).click();
        const response = await pending;
        const body = await response.json();
        assert.equal(response.status(), 200);
        assert.equal(body.provider_match_id, 560643);
        assert.equal(body.snapshot_checks_passed, true);
        assert.equal(body.inference_boundary, 'disabled');
        assert.equal(body.predictions_available, false);
        assert.deepEqual(preparationMethods, ['GET']);
        assert.deepEqual(mutations, []);
        assert.deepEqual(external, []);
        let observed;
        if (authentication || joint) {
          const {inspectSources} = require('./source_authentication_page.cjs');
          observed = await inspectSources(preparation, body, joint ? 'trusted' : name);
          if (joint) {
            const freshness = await inspectFreshness(preparation, body, true);
            observed = {
              freshness, source_authentication: observed,
              response_body_base64: (await response.body()).toString('base64'),
              response_headers: await response.allHeaders(),
              preparation_path: new URL(response.url()).pathname,
            };
          }
        } else {
          assert.equal(body.checks.source_authentication.status, 'unknown');
          observed = await inspectFreshness(preparation, body, name === 'new');
          assert.ok(observed.source_authentication.toLowerCase().startsWith('unknown'));
        }
        assert.equal(await preparation.getByRole('alert').count(), 0);
        assert.deepEqual(external, []);
        assert.deepEqual(mutations, []);
        assert.deepEqual(preparationMethods, ['GET']);
        report.cases[name] = {body, ...observed, http_status: response.status(), preparation_methods: preparationMethods,
          external_browser_requests: external.length, mutating_requests: mutations.length};
      } finally {
        await context.close();
      }
    }
    process.stdout.write(JSON.stringify(report));
  } finally {
    await browser.close();
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
