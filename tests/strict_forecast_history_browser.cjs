const assert = require('node:assert/strict');
const {chromium} = require(process.argv[2]);

const [baseURL, phase, recordId, rawOptions] = process.argv.slice(3);
const options = rawOptions ? JSON.parse(rawOptions) : {};
const match = options.match ?? 560643;
const predictionPath = '/api/v1/upcoming-fixtures/' + match + '/development-preview';
const preparationPath = '/api/v1/upcoming-fixtures/' + match + '/preparation';
const historyPath = '/api/v1/development-previews';
const digest = options.snapshotSha ?? 'c248b5393078070f28ee4730f6914d2a2bbcf883262bbf4d6baf0e3e233a8e24';
const cutoff = Date.parse(options.cutoff ?? '2026-11-18T13:54:26.243689Z');

function atPath(path) {
  return response => new URL(response.url()).pathname === path;
}

function probability(value) {
  return (value * 100).toFixed(2) + '%';
}

async function checkOutputs(page, tasks) {
  const sections = {};
  for (const [task, labels] of Object.entries({wdl: ['Home win', 'Draw', 'Away win'], ou: ['Under', 'Over']})) {
    const section = page.getByRole('region', {name: task + ' development output'});
    const lines = section.locator('li');
    for (const [i, label] of labels.entries()) {
      assert.equal(await lines.nth(i).innerText(), label + ': ' + probability(tasks[task].output.probabilities[i]));
    }
    sections[task] = await section.innerText();
  }
  const goals = page.getByRole('region', {name: 'goals development output'});
  const value = tasks.goals.output;
  const label = 'Expected goals: home ' + value.expected_home_goals.toFixed(3) +
    ' · away ' + value.expected_away_goals.toFixed(3);
  assert.match(await goals.innerText(), new RegExp(label.replaceAll('.', '\\.')));
  sections.goals = await goals.innerText();
  return sections;
}

async function signIn(page) {
  const password = process.env.FYP_STRICT_ACCEPTANCE_ADMIN_PASSWORD;
  assert.ok(password, 'Required local temporary credential was not supplied');
  await page.goto('/?view=admin');
  await page.getByLabel('Username').fill('strict-local-audit');
  await page.getByLabel('Password').fill(password);
  const login = page.waitForResponse(atPath('/api/v1/auth/login'));
  await page.getByRole('button', {name:'Log in', exact:true}).click();
  assert.equal((await login).status(), 200);
  await page.getByRole('button', {name:'Log out', exact:true}).waitFor();
}

async function generate(page, methods) {
  await page.getByRole('button', {name:'Upcoming matches', exact:true}).click();
  const selection = page.getByTestId('upcoming-' + match);
  const selectionText = await selection.innerText();
  await selection.click();
  const preparation = page.waitForResponse(atPath(preparationPath));
  await page.getByRole('button', {name:'Check prediction preparation', exact:true}).click();
  const pre = await preparation;
  const preBody = await pre.json();
  assert.equal(pre.status(), 200);
  assert.equal(preBody.provider_match_id, match);
  assert.equal(preBody.fixture.provider_match_id, match);
  assert.equal(preBody.status, 'passed');
  assert.equal(preBody.snapshot_checks_passed, true);
  assert.equal(Object.keys(preBody.checks).length, 13);
  assert.ok(Object.values(preBody.checks).every(check => check.status === 'passed'));
  assert.equal(preBody.inference_boundary, 'disabled');
  assert.equal(preBody.predictions_available, false);
  assert.equal(preBody.strict_snapshot.feature_snapshot_sha256, digest);
  assert.equal(Date.parse(preBody.strict_snapshot.information_cutoff_utc), cutoff);
  if (options.expectedFixture) {
    const {home, away, kickoff} = options.expectedFixture;
    assert.equal(preBody.fixture.home_team.name, home);
    assert.equal(preBody.fixture.away_team.name, away);
    assert.equal(Date.parse(preBody.fixture.kickoff_at_utc), Date.parse(kickoff));
    assert.ok(cutoff <= Date.parse(preBody.checked_at_utc) && Date.parse(preBody.checked_at_utc) < Date.parse(kickoff));
    assert.ok(selectionText.includes(home) && selectionText.includes(away));
  }
  if (options.expectedPPG) {
    for (const [field, value] of Object.entries(options.expectedPPG)) {
      assert.equal(preBody.strict_snapshot[field], value, field + ' in the same preparation response');
    }
    const evidence = {
      freshness_items: ['target_fixture', 'history_inventory', 'scores', 'shots', 'completion_times'],
      source_authentication_items: ['football-data.org', 'football-data.co.uk', 'oddspapi'],
      model_tasks: ['wdl', 'ou', 'goals'],
    };
    for (const [field, keys] of Object.entries(evidence)) {
      assert.deepEqual(Object.keys(preBody[field]).sort(), keys.sort());
      assert.ok(Object.values(preBody[field]).every(item => item.status === 'passed'));
    }
  }
  const panel = page.getByRole('region', {name:'Prediction preparation'});
  await panel.getByText('Preparation passed',{exact:true}).waitFor();
  await panel.getByText('Formal inference disabled.',{exact:true}).waitFor();
  const checked = await panel.innerText();

  const finished = page.waitForResponse(async response => {
    if (!atPath(predictionPath)(response)) return false;
    if (!response.ok()) return true;
    return !['idle', 'running', 'saving'].includes((await response.json()).state);
  }, {timeout: 125_000});
  await page.getByRole('button', {name:/^Generate (development preview|local strict forecast)$/i}).click();
  const generated = await finished;
  const output = await generated.json();
  assert.equal(output.state, 'complete', 'Generation terminal reason ' + (output.reason_code || output.detail || generated.status()));
  assert.equal(output.save_receipt.committed, true);
  assert.equal(output.save_receipt.provider_match_id, match);
  assert.equal(output.save_receipt.execution_id, output.execution_id);
  assert.equal(Date.parse(output.input_cutoff_utc), cutoff);
  assert.equal(output.feature_snapshot_sha256, digest);
  assert.equal(Object.keys(output.tasks).length, 3);
  assert.ok(Object.values(output.tasks).every(task => task.status === 'computed'));
  const link = page.locator('a[href*="view=development-history&record="]');
  await link.waitFor();
  assert.equal(new URL(await link.getAttribute('href'), baseURL).searchParams.get('record'), output.save_receipt.record_id);
  const text = await checkOutputs(page, output.tasks);
  assert.equal(methods.filter(r => r === 'POST ' + predictionPath).length, 1);
  assert.equal(methods.filter(r => r === 'GET ' + preparationPath).length, 1);
  return {record_id:output.save_receipt.record_id, selection_text:selectionText, preparation:preBody, preparation_text:checked, output,
    output_text:text, href:await link.getAttribute('href')};
}

async function history(page) {
  assert.match(recordId, /^[0-9a-f-]{36}$/);
  const response = page.waitForResponse(atPath(historyPath + '/' + recordId));
  await page.goto('/?view=development-history&record=' + recordId);
  const retained = await response;
  assert.equal(retained.status(), 200);
  const body = await retained.json();
  assert.equal(body.record_id, recordId);
  assert.equal(body.provider_match_id, match);
  if (options.documentSha) assert.equal(body.content_sha256, options.documentSha);
  const panel = page.getByRole('article', {name:'Saved development preview details'});
  await panel.waitFor();
  const input = panel.getByRole('region', {name:'Strict forecast input'});
  await input.waitFor();
  const text = await input.innerText();
  assert.ok(text.includes(digest));
  assert.ok(text.includes('Information cutoff'));
  const local = body.document.local_strict_prediction;
  assert.equal(local.snapshot_checks_passed, true);
  assert.equal(local.feature_snapshot_sha256, digest);
  assert.equal(Date.parse(local.input_cutoff_utc), cutoff);
  const outputs = await checkOutputs(panel, body.document.preview.tasks);
  const models = await panel.getByRole('heading', {name:'Retained model identities'}).locator('xpath=following-sibling::ul[1]').innerText();
  for (const task of ['wdl', 'ou', 'goals']) {
    const version = body.document.version_association.tasks[task];
    assert.ok(models.includes(version.version_id), task + ' registry version not shown');
  }
  return {body, snapshot_text:text, output_text:outputs, models_text:models};
}

async function main() {
  const browser = await chromium.launch({channel:'chrome', headless:true, args:['--disable-background-networking']});
  const context = await browser.newContext({baseURL, serviceWorkers:'block'});
  const external = [];
  try {
    await context.route('**/*', route => {
      const origin = new URL(route.request().url()).origin;
      if (origin === baseURL) return route.continue();
      external.push(origin);
      return route.abort();
    });
    const page = await context.newPage();
    const methods = [];
    page.on('request', r => methods.push(r.method() + ' ' + new URL(r.url()).pathname));
    await signIn(page);
    assert.ok(['generate', 'history'].includes(phase));
    const execution = phase === 'generate' ? await generate(page, methods) : await history(page);
    if (options.archiveRuntimeStats) {
      const response = await page.request.get('/api/v1/admin/runtime-stats');
      assert.equal(response.status(), 200);
      const stats = await response.json();
      assert.equal(stats.source_mode, 'archive');
      assert.equal(stats.provider_requests, 0);
      assert.ok(Number.isSafeInteger(stats.archive_reads) && stats.archive_reads >= 1);
      execution.runtime_stats = stats;
    }
    const posts = methods.filter(method => method.startsWith('POST'));
    assert.deepEqual(posts, phase === 'generate' ? ['POST /api/v1/auth/login', 'POST ' + predictionPath]
      : ['POST /api/v1/auth/login']);
    assert.deepEqual(external, []);
    process.stdout.write(JSON.stringify({phase, browser:browser.version(), methods, external_requests:0, ...execution}));
  } finally {
    await context.close();
    await browser.close();
  }
}

module.exports = {checkOutputs, signIn};
if (require.main === module) {
  main().catch(error => { console.error(error.message); process.exitCode = 1; });
}
