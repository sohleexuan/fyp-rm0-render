const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

async function collectionCheck({page,phase,report,match,methods,recordId,selectAndCheck,buttonRequest,stats}) {
  const endpoint = '/api/v1/admin/strict-collections';
  const status = await buttonRequest(page,'Read collection status','GET',endpoint);
  const region = page.getByRole('region',{name:'Signed season collection'});
  await region.getByText(String(status.completed_matches),{exact:true}).waitFor();
  const original = JSON.parse(fs.readFileSync(path.join(report,'historical-database-proof.json'))).current_database_readback;
  const oldRecord = async () => {
    const detailUrl = '/api/v1/development-previews/' + recordId;
    const response = page.waitForResponse(r=>r.request().method()==='GET' && new URL(r.url()).pathname===detailUrl);
    await page.goto('/?view=development-history&record='+recordId);
    const res = await response;
    assert.equal(res.status(),200);
    const body = await res.json();
    for(const key of ['record_id','execution_id','provider_match_id','content_sha256','document']) assert.deepEqual(body[key],original[key]);
    await page.getByRole('article',{name:'Saved development preview details'}).waitFor();
    assert.ok((await page.getByRole('region',{name:'Strict forecast input'}).innerText()).includes(original.document.local_strict_prediction.feature_snapshot_sha256));
    return {record_id:body.record_id,execution_id:body.execution_id,content_sha256:body.content_sha256};
  };
  if(phase==='archive-initial'){
    assert.equal(status.completed_matches,100);
    assert.equal(status.source,'release');
    return {status,old_record:await oldRecord(),methods};
  }
  let accepted;
  if(phase==='archive-import'){
    assert.equal(status.source,'release');
    await page.getByLabel('Signed collection ZIP').setInputFiles(path.join(report,'signed-collection.zip'));
    const pending=page.waitForResponse(r=>r.request().method()==='POST' && new URL(r.url()).pathname===endpoint);
    await page.getByRole('button',{name:'Import signed collection',exact:true}).click();
    const uploaded=await pending;
    assert.ok(uploaded.ok(), 'HTTP '+uploaded.status());
    await region.getByText('110',{exact:true}).waitFor();
    await region.getByText('PostgreSQL',{exact:true}).waitFor();
    accepted = await buttonRequest(page,'Read collection status','GET',endpoint);
    assert.equal(accepted.completed_matches,110);
    assert.equal(accepted.source,'postgres');
  } else {
    accepted = status;
    assert.equal(status.completed_matches,110);
    assert.equal(status.source,'postgres');
  }
  const query = await selectAndCheck(page);
  const before = query.before;
  const prepared = phase==='archive-import'
    ? await buttonRequest(page,'Prepare strict forecast inputs','POST','/api/v1/upcoming-fixtures/'+match+'/preparation')
    : query.initial;
  assert.equal(prepared.status,'passed',JSON.stringify(prepared));
  assert.ok(Object.values(prepared.checks).every(c=>c.status==='passed'));
  assert.equal(Object.keys(prepared.checks).length,13);
  assert.ok(prepared.strict_snapshot.history_match_count===110);
  assert.ok(Date.parse(query.fixture.kickoff_at_utc)>Date.parse(prepared.checked_at_utc));
  const after = await stats(page);
  const old = await oldRecord();
  assert.ok(!methods.some(m=>m.startsWith('POST ')&&m.endsWith('/development-preview')));
  return {status,accepted,query,prepared,before,after,old_record:old,methods};
}

module.exports={collectionCheck};
