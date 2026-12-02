const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {createRequire} = require('node:module');
const web = createRequire(path.resolve(__dirname, '../development/apps/replay-web/package.json'));
const {chromium, expect} = web('@playwright/test');

async function main() {
  const [id, kickoff, recordId, destination] = process.argv.slice(2);
  assert(/^\d+$/.test(id) && Number.isFinite(Date.parse(kickoff)) && recordId && destination);
  const origin = 'https://fyp-rm0-render.onrender.com';
  const browser = await chromium.launch({channel: 'chrome'});
  try {
    const context = await browser.newContext({timezoneId: 'Asia/Kuala_Lumpur'});
    const page = await context.newPage();
    await page.goto(origin + '/?view=league');
    const button = name => page.getByRole('button', {name, exact: true});
    await button('Matches').click();
    await page.locator('.league-tabs').getByRole('button', {name: 'Upcoming matches', exact: true}).click();
    const [response] = await Promise.all([
      page.waitForResponse(r => {
        const u = new URL(r.url());
        return u.origin === origin && u.pathname === '/api/v1/saved-predictions/by-fixture/' + id &&
               Date.parse(u.searchParams.get('kickoff')) === Date.parse(kickoff);
      }),
      page.getByTestId('upcoming-' + id).click()
    ]);
    assert.equal(response.status(), 200);
    assert.equal(response.request().method(), 'GET');
    assert.equal(await response.request().headerValue('cookie'), null);
    const data = await response.json();
    const card = page.getByRole('region', {name: 'Match prediction'});
    if (recordId === 'empty') {
      assert.equal(data, null);
      await expect(card).toContainText('No prediction is available');
    } else {
      assert.equal(data.record_id, recordId);
      assert.equal(data.fixture.provider_match_id, Number(id));
      assert.equal(Date.parse(data.fixture.kickoff_at_utc), Date.parse(kickoff));
      await expect(card).toContainText('Saved development preview');
      const markets = card.locator('.market-grid > section');
      await expect(markets).toHaveCount(3);
      const labels = {H:'Home', D:'Draw', A:'Away', Under:'Under 2.5', Over:'Over 2.5',
                      under:'Under 2.5', over:'Over 2.5'};
      for (const [index, task] of ['wdl', 'ou'].entries()) {
        const out = data.tasks[task].output;
        assert.equal(out.labels.length, index === 0 ? 3 : 2);
        for (const [i, label] of out.labels.entries()) {
          const row = markets.nth(index).locator('dl > div').nth(i);
          await expect(row.locator('dt')).toHaveText(labels[label]);
          await expect(row.locator('dd')).toHaveText((out.probabilities[i]*100).toFixed(2) + '%');
        }
      }
      const goals = data.tasks.goals.output;
      await expect(markets.nth(2).locator('p b')).toHaveText(
        [goals.expected_home_goals, goals.expected_away_goals].map(v => v.toFixed(2)));
      assert(goals.top_scorelines.length > 0);
      await expect(markets.nth(2).locator('ol li')).toHaveText(goals.top_scorelines.map(s =>
        s.home_goals + '–' + s.away_goals + ' · ' + (s.probability*100).toFixed(2) + '%'));
    }
    const advanceRead = new Date().toISOString();
    assert(Date.parse(advanceRead) < Date.parse(kickoff), 'Kickoff passed before the UI was verified');
    fs.writeFileSync(destination, JSON.stringify({checked_at_utc:advanceRead, id, kickoff,
      origin, cookie_sent:false, http:response.status(), text:await card.innerText(), response:data}, null, 2),
      {flag:'wx'});
  } finally { await browser.close(); }
}
main().catch(error => { console.error(error.message); process.exitCode = 1; });
