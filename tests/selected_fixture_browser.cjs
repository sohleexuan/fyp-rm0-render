// Run against the isolated loopback cloud entry. No browser responses are mocked.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require(process.argv[2]);
const {checkOutputs, signIn} = require('./strict_forecast_history_browser.cjs');
const [origin, phase, recordId, optionsRaw] = process.argv.slice(3);
const {report, match, originalReport = report, verifyStrictNotice = false} = JSON.parse(optionsRaw);
const api = '/api/v1/upcoming-fixtures/' + match;
const preview = api + '/development-preview';
const history = '/api/v1/development-previews/';
const publicList = '/api/v1/saved-predictions';
const endpoint = (method, pathname) => res =>
  res.request().method() === method && new URL(res.url()).pathname === pathname;
const read = name => JSON.parse(fs.readFileSync(path.join(originalReport, name + '.json')));
const save = (name, body) => fs.writeFileSync(path.join(report, name + '.json'), JSON.stringify(body, null, 2), {flag:'wx'});

async function stats(page) {
  const res = await page.request.get('/api/v1/admin/runtime-stats');
  assert.equal(res.status(), 200);
  const body = await res.json();
  assert.ok(Number.isSafeInteger(body.provider_requests));
  return body;
}

async function buttonRequest(page, button, method, pathname) {
  const [res] = await Promise.all([
    page.waitForResponse(endpoint(method, pathname), {timeout:180000}),
    page.getByRole('button', {name:button, exact:true}).click(),
  ]);
  assert.equal(res.status(), 200);
  return res.json();
}

async function selectAndCheck(page) {
  const listing = await buttonRequest(page, 'Upcoming matches', 'GET', '/api/v1/upcoming-fixtures');
  const fixture = listing.items.find(item => item.provider_match_id === match);
  assert.ok(fixture, 'Fixture missing from ordinary upcoming schedule');
  assert.ok(['SCHEDULED','TIMED'].includes(fixture.status));
  assert.ok(Date.now() < Date.parse(fixture.kickoff_at_utc));
  await page.getByTestId('upcoming-' + match).click();
  const before = await stats(page);
  const initial = await buttonRequest(page, 'Check prediction preparation', 'GET', api + '/preparation');
  assert.equal(initial.provider_match_id, match);
  return {fixture, viewed_at_utc:listing.checked_at_utc, source_retrieved_at_utc:listing.retrieved_at_utc,
    initial, before};
}

async function prepareAndGenerate(page, methods) {
  const observed = await selectAndCheck(page);
  save('initial-preparation', observed);
  const {fixture, initial} = observed;
  assert.notEqual(initial.status, 'passed');
  assert.match(JSON.stringify(initial), /STRICT_HISTORY_EVIDENCE_MISSING/);
  const prepared = await buttonRequest(page, 'Prepare strict forecast inputs', 'POST', api + '/preparation');
  const after = await stats(page);
  save('prepared', {response:prepared, before:observed.before, after,
    provider_requests:after.provider_requests - observed.before.provider_requests});
  assert.equal(prepared.status, 'passed', JSON.stringify(prepared.checks));
  assert.equal(Object.keys(prepared.checks).length, 13);
  assert.ok(Object.values(prepared.checks).every(c => c.status === 'passed'));
  assert.equal(prepared.snapshot_checks_passed, true);
  assert.equal(prepared.fixture.provider_match_id, match);
  assert.equal(prepared.fixture.kickoff_at_utc, fixture.kickoff_at_utc);
  const snapshot = prepared.strict_snapshot;
  assert.match(snapshot.feature_snapshot_sha256, /^[a-f0-9]{64}$/);
  assert.ok(Date.parse(snapshot.information_cutoff_utc) <= Date.parse(prepared.checked_at_utc));
  assert.ok(Date.parse(prepared.checked_at_utc) < Date.parse(fixture.kickoff_at_utc));
  await page.getByRole('region',{name:'Prediction preparation'}).getByText('Preparation passed',{exact:true}).waitFor();
  const generateButton = page.getByRole('button', {name:/^Generate (local strict forecast|development preview)$/i});
  await generateButton.waitFor();
  assert.ok(await generateButton.isEnabled());
  save('generation-submission', {match, at_utc:new Date().toISOString()});
  const completed = page.waitForResponse(async res => {
    if (new URL(res.url()).pathname !== preview) return false;
    const body = await res.json();
    return !['running','saving','idle'].includes(body.state);
  }, {timeout:160000});
  await generateButton.click();
  const res = await completed;
  const output = await res.json();
  save('generation-response', output);
  assert.equal(output.state, 'complete', JSON.stringify(output));
  assert.equal(output.save_receipt.committed, true);
  assert.equal(output.save_receipt.provider_match_id, match);
  assert.equal(output.feature_snapshot_sha256, snapshot.feature_snapshot_sha256);
  assert.equal(Date.parse(output.input_cutoff_utc), Date.parse(snapshot.information_cutoff_utc));
  assert.equal(methods.filter(x => x === 'POST ' + preview).length, 1);
  assert.equal(methods.filter(x => x === 'POST ' + api + '/preparation').length, 1);
  const text = await checkOutputs(page, output.tasks);
  const link = page.locator('a[href*="view=development-history&record="]');
  await link.waitFor();
  assert.equal(new URL(await link.getAttribute('href'),origin).searchParams.get('record'), output.save_receipt.record_id);
  return {record_id:output.save_receipt.record_id, text, methods};
}

async function grant(page) {
  const detail = page.waitForResponse(endpoint('GET', history + recordId));
  await page.goto('/?view=development-history&record=' + recordId);
  const record = await (await detail).json();
  assert.equal(record.record_id, recordId);
  await checkOutputs(page, read('generation-response').tasks);
  const [admitted] = await Promise.all([
    page.waitForResponse(endpoint('POST',history+recordId+'/general-viewing')),
    page.getByRole('button',{name:'Allow general viewing',exact:true}).click(),
  ]);
  assert.ok(admitted.ok());
  await page.getByText('Available in Saved predictions.',{exact:true}).waitFor();
  return {record_id:recordId, content_sha256:record.content_sha256, http:admitted.status(), admission:await admitted.json()};
}

async function guest(page, methods) {
  assert.deepEqual(await page.context().cookies(), []);
  await page.goto('/?view=upcoming');
  const listed = await buttonRequest(page, 'Saved predictions', 'GET', publicList);
  const item = listed.items.find(x => x.record_id === recordId);
  assert.ok(item);
  const names = item.fixture.home_team.name + ' v ' + item.fixture.away_team.name;
  const [res] = await Promise.all([
    page.waitForResponse(endpoint('GET', publicList + '/' + recordId)),
    page.getByRole('button',{name:new RegExp('^' + names + ' · Saved ')}).click(),
  ]);
  assert.equal(res.status(), 200);
  assert.equal(await res.request().headerValue('cookie'), null);
  const body = await res.json();
  const generation = read('generation-response');
  assert.equal(body.record_id, recordId);
  assert.equal(body.content_sha256, read('grant-browser').content_sha256);
  assert.equal(body.fixture.provider_match_id, match);
  const view = page.getByRole('article',{name:'Saved prediction details'});
  await view.getByRole('heading',{name:names,exact:true}).waitFor();
  const text = {};
  if (verifyStrictNotice) {
    assert.equal(body.snapshot_checks_passed, true);
    const notice = view.getByText(/strict.snapshot checks (?:have )?passed|passed.*strict.snapshot checks/i);
    await notice.first().waitFor();
    text.strict_notice = await notice.allTextContents();
    assert.ok(text.strict_notice.some(line=>line.includes('The strict snapshot checks passed before this prediction was saved.')));
    assert.ok(!(await view.innerText()).includes('The original strict-snapshot checks have not passed.'));
  }
  for (const [task,name] of [['wdl','WDL'],['ou','O/U'],['goals','Poisson']]) {
    const original = generation.tasks[task].output;
    const output = body.tasks[task].output;
    assert.equal(body.tasks[task].status, 'computed');
    const region = view.getByRole('region',{name:'Saved ' + name + ' output'});
    text[task] = await region.innerText();
    if (task === 'goals') {
      for (const field of ['expected_home_goals','expected_away_goals']) assert.equal(output[field], original[field]);
      assert.ok(text.goals.includes('Expected goals: home ' + original.expected_home_goals.toPrecision(6) + ' · away ' + original.expected_away_goals.toPrecision(6)));
    } else {
      assert.deepEqual(output.probabilities, original.probabilities);
      for (const [i, label] of output.labels.entries()) {
        const line = label + (task === 'ou' ? ' 2.5 goals' : '') + ': ' + (original.probabilities[i]*100).toFixed(2) + '%';
        assert.equal(await region.locator('li').nth(i).innerText(), line);
      }
    }
  }
  assert.ok(methods.every(method => method.startsWith('GET ')));
  return {record_id:recordId, content_sha256:body.content_sha256, anonymous:true, body, text, methods};
}

async function main() {
  assert.equal(new URL(origin).hostname, '127.0.0.1');
  const browser = await chromium.launch({channel:'chrome', headless:true, args:['--disable-background-networking']});
  try {
    const ctx = await browser.newContext({baseURL:origin,serviceWorkers:'block'});
    const external = [];
    await ctx.route('**/*', route => {
      if (new URL(route.request().url()).origin === origin) return route.continue();
      external.push(new URL(route.request().url()).hostname);
      return route.abort();
    });
    const page = await ctx.newPage();
    page.setDefaultTimeout(15000);
    const methods = [];
    page.on('request', req => methods.push(req.method() + ' ' + new URL(req.url()).pathname));
    if (phase !== 'guest') await signIn(page);
    let result;
    if (phase === 'baseline') result = await selectAndCheck(page);
    else if (phase === 'prepare') result = await prepareAndGenerate(page, methods);
    else if (phase === 'grant') result = await grant(page);
    else if (phase === 'guest') result = await guest(page, methods);
    else if (['archive-initial','archive-import','archive-restored'].includes(phase)) {
      const {collectionCheck} = require('./collection_update_browser.cjs');
      result = await collectionCheck({page,phase,report,match,methods,recordId,selectAndCheck,buttonRequest,stats});
    }
    else if (['stats-before-guest','stats-after-guest'].includes(phase)) result = await stats(page);
    else throw new Error('Unknown phase');
    assert.deepEqual(external, []);
    save(phase + '-browser', {...result, methods, external_requests:external.length});
  } finally {
    await browser.close();
  }
}
main().catch(err => {console.error(err.stack); process.exitCode=1;});
