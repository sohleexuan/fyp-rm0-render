const assert = require('node:assert/strict');
const {chromium} = require(process.argv[2]);

const [baseURL, phase, recordId, documentSha] = process.argv.slice(3);
const historyPath = '/api/v1/development-previews/' + recordId;
const tasks = {wdl: ['WDL', 21], ou: ['O/U', 21], goals: ['Poisson', 25]};
const endpoint = task => historyPath + '/saved-explanations/' + task;
const at = (path, method) => response => new URL(response.url()).pathname === path && response.request().method() === method;

async function run() {
  const browser = await chromium.launch({channel:'chrome', headless:true, args:['--disable-background-networking']});
  const context = await browser.newContext({baseURL, serviceWorkers:'block'});
  const methods = [];
  const external = [];
  try {
    await context.route('**/*', route => {
      const origin = new URL(route.request().url()).origin;
      if (origin === baseURL) return route.continue();
      external.push(origin);
      return route.abort();
    });
    const page = await context.newPage();
    page.on('request', r => methods.push(r.method() + ' ' + new URL(r.url()).pathname));
    await page.goto('/?view=admin');
    await page.getByLabel('Username').fill('strict-local-audit');
    await page.getByLabel('Password').fill(process.env.FYP_STRICT_ACCEPTANCE_ADMIN_PASSWORD);
    const login = page.waitForResponse(at('/api/v1/auth/login', 'POST'));
    await page.getByRole('button', {name:'Log in', exact:true}).click();
    assert.equal((await login).status(), 200);
    await page.getByRole('button', {name:'Log out', exact:true}).waitFor();
    const history = page.waitForResponse(at(historyPath, 'GET'));
    await page.goto('/?view=development-history&record=' + recordId);
    const retained = await history;
    assert.equal(retained.status(), 200);
    const record = await retained.json();
    assert.equal(record.record_id, recordId);
    assert.equal(record.content_sha256, documentSha);
    assert.equal(record.document.evidence_kind, 'local_strict_prediction');
    const panel = page.getByRole('article', {name:'Saved development preview details'});
    await panel.waitFor();

    const section = name => panel.getByRole('region', {name:'Saved ' + name + ' version-bound explanation'});
    async function request(task, method) {
      const [name] = tasks[task];
      const action = method === 'GET' ? 'Check' : 'Compute';
      const response = page.waitForResponse(at(endpoint(task), method), {timeout: 140_000});
      response.catch(() => {});
      const button = panel.getByRole('button', {name:action + ' saved ' + name + ' explanation', exact:true});
      if (method === 'GET') {
        try {
          await button.waitFor({timeout: 10000});
        } catch (error) {
          throw new Error('Saved controls: '+JSON.stringify(await panel.getByRole('button').allTextContents()), {cause:error});
        }
      }
      if (method === 'GET') {
        // Dispatch all three real controls without competing for scroll position.
        await button.evaluate(element => element.click(), undefined, {timeout: 10000});
      } else {
        await button.click({timeout: 10000});
      }
      const result = await response;
      assert.equal(result.status(), 200);
      return await result.json();
    }

    const initial = Object.fromEntries(await Promise.all(Object.keys(tasks).map(async task => [task, await request(task, 'GET')])));
    const computed = {};
    if (phase === 'compute') {
      for (const [task, value] of Object.entries(initial)) {
        if (value.state === 'available') continue;
        assert.equal(value.reason_code, 'EXPLANATION_NOT_RETAINED');
        assert.equal(value.compute_enabled, true);
        computed[task] = await request(task, 'POST');
        assert.equal(computed[task].state, 'available', task + ' ' + computed[task].reason_code);
      }
    }
    const result = {...initial, ...computed};
    const displayed = {};
    if (phase === 'baseline') {
      for (const [task, [name]] of Object.entries(tasks)) {
        assert.equal(result[task].state, 'unavailable');
        const status = section(name).getByRole('status');
        await status.filter({hasNotText:'Checking'}).waitFor();
        displayed[task] = {status:await status.innerText()};
      }
    } else {
      for (const [task, [name, count]] of Object.entries(tasks)) {
        const response = result[task];
        assert.equal(response.state, 'available');
        assert.equal(response.explanation.binding.saved_document_sha256, documentSha);
        const region = section(name);
        const local = region.getByRole('region', {name:'All saved ' + name + ' SHAP contributions'});
        const global = region.getByRole('region', {name:'Saved ' + name + ' global importance'});
        await local.waitFor();
        assert.equal(await local.locator('tbody tr').count(), count);
        await region.getByLabel(name + ' saved explanation view').selectOption('global');
        await global.waitFor();
        assert.equal(await global.locator('tbody tr').count(), count);
        assert.match(await region.innerText(), /N=3040/);
        displayed[task] = {local_features:count, global_features:count, rows:3040};
      }
    }
    const observed = methods.filter(method => method.includes('/saved-explanations/'));
    assert.equal(observed.filter(method => method.startsWith('GET')).length, 3);
    assert.equal(observed.filter(method => method.startsWith('POST')).length, Object.keys(computed).length);
    assert.deepEqual(external, []);
    process.stdout.write(JSON.stringify({phase, browser:browser.version(), methods, external_requests:0,
      record_id:recordId, saved_document_sha256:record.content_sha256, initial, computed, displayed}));
  } finally {
    await context.close();
    await browser.close();
  }
}

run().catch(error => { console.error(error.stack); process.exitCode = 1; });
