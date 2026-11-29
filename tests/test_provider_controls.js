'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../public/app.js'), 'utf8');
class Element {
  constructor() { this.value = ''; this.checked = false; this.disabled = false; this.hidden = false; this.events = {}; }
  addEventListener(type, callback) { this.events[type] = callback; }
}
function harness(provider) {
  const elements = new Map();
  const $ = id => { if (!elements.has(id)) elements.set(id, new Element()); return elements.get(id); };
  $('provider-kind').value = 'apify';
  $('provider-scope').value = 'bay_area';
  const context = {$, connectedProvider:provider, state:{refreshRunning:false, importing:false}, number:n=>Number(n).toLocaleString('en-US'), Number, Date};
  vm.createContext(context);
  const start = source.indexOf('  function providerControls(');
  const end = source.indexOf("  $('provider-kind').addEventListener", start);
  vm.runInContext(source.slice(start,end), context);
  const render = () => vm.runInContext('providerControls()',context);
  render();
  return {context, $, render};
}
function paidProvider(state='active') {
  return {provider_kind:'apify',configured:true,live_verified:true,apify_max_items_per_county:50,
    allowance:{mode:'paid',state,total_usd:75,used_usd:21,remaining_usd:54,
      usage_total_usd:73,usage_reserved_usd:0,usage_remaining_usd:73,expires_at:'2030-01-01T00:00:00+00:00'}};
}
test('paid allowance removes free-account assertions and shows one-time limits honestly', () => {
  const ui = harness(paidProvider());
  assert.equal(ui.$('apify-free-settings').hidden,true);
  assert.equal(ui.$('apify-free-plan').disabled,true);
  assert.equal(ui.$('apify-free-plan').required,false);
  assert.equal(ui.$('apify-paid-settings').hidden,false);
  assert.equal(ui.$('provider-refresh-button').disabled,false);
  assert.match(ui.$('apify-allowance-status').textContent,/\$75\.00 one-time spending limit/);
  assert.match(ui.$('apify-allowance-status').textContent,/committed or reserved/);
  assert.equal(ui.$('apify-allowance-status').textContent,`$75.00 one-time spending limit. $21.00 committed or reserved; $54.00 remains within that limit. Data usage: $0.00 reserved of $73.00. Expires ${new Date('2030-01-01T00:00:00+00:00').toLocaleString()}. `);
  assert.match(ui.$('apify-results-note').textContent,/limited to 50 homes/);
  assert.match(ui.$('apify-results-note').textContent,/do not establish complete coverage/);
});
test('expired exhausted disabled and completed allowances pause refresh without enabling free fallback', () => {
  const ui = harness(paidProvider());
  for (const status of ['expired','exhausted','disabled','invalid','completed','paused']) {
    ui.context.connectedProvider.allowance.state = status;
    ui.render();
    assert.equal(ui.$('provider-refresh-button').disabled,true,status);
    assert.equal(ui.$('apify-free-settings').hidden,true,status);
    assert.match(ui.$('apify-allowance-status').textContent,/paused|finished/,status);
  }
});
test('closed allowances label reservations as historical rather than a bill or spending availability', () => {
  for (const status of ['disabled','completed','expired','exhausted']) {
    const provider = {...paidProvider(status),budget:{counties_completed:9,credit_reserved_usd:32},
      refresh_readiness:{can_refresh:false,code:status,message:'Saved sales remain available.'}};
    provider.allowance.usage_reserved_usd=32;
    const ui=harness(provider),copy=ui.$('apify-allowance-status').textContent;
    assert.match(copy,/Historical one-time allowance: \$75\.00 limit/,status);
    assert.match(copy,/Recorded commitments or reservations: \$21\.00; unused portion of that historical limit: \$54\.00/,status);
    assert.match(copy,/Recorded data usage reservations: \$32\.00 of \$73\.00/,status);
    assert.match(copy,/not the current bill or permission for new spending/,status);
    assert.doesNotMatch(copy,/remains within that limit|Expires /,status);
    assert.match(ui.$('provider-status').textContent,/9\/9 county searches finished; historical credit reservation: \$32\.00\./,status);
    assert.equal(ui.$('provider-refresh-button').disabled,true,status);
  }
});
test('closed readiness updates historical copy even before the full provider status reloads', () => {
  const ui=harness({...paidProvider(),refresh_readiness:{can_refresh:false,code:'disabled'}});
  assert.match(ui.$('apify-allowance-status').textContent,/Historical one-time allowance/);
  assert.equal(ui.$('provider-refresh-button').disabled,true);
});
test('a resumable saved import retains its existing allowance copy and action', () => {
  const ui=harness({...paidProvider('expired'),refresh_readiness:{can_refresh:true,code:'reconciliation_pending',action_label:'Resume saved import'}});
  assert.doesNotMatch(ui.$('apify-allowance-status').textContent,/Historical/);
  assert.match(ui.$('apify-allowance-status').textContent,/\$75\.00 one-time spending limit/);
  assert.equal(ui.$('provider-refresh-button').disabled,false);
  assert.equal(ui.$('provider-refresh-label').textContent,'Resume saved import');
});
test('free accounts retain their editable credit controls', () => {
  const ui = harness({...paidProvider(),allowance:{mode:'free'}});
  assert.equal(ui.$('apify-free-settings').hidden,false);
  assert.equal(ui.$('apify-free-plan').disabled,false);
  assert.equal(ui.$('apify-credit-cap').disabled,false);
  assert.equal(ui.$('apify-paid-settings').hidden,true);
  assert.equal(ui.$('provider-refresh-button').disabled,false);
});
test('saving a paid connection never submits a grant, free confirmation or paid spending edits', async () => {
  const ui = harness(paidProvider());
  const calls = [];
  ui.context.api = async (endpoint, options) => { calls.push({endpoint,body:JSON.parse(options.body)}); return paidProvider(); };
  ui.$('apify-run-cap').value = '100';
  ui.$('apify-credit-cap').value = '100';
  ui.$('apify-free-plan').checked = true;
  const start = source.indexOf("  $('provider-form').addEventListener('submit'");
  const end = source.indexOf("  $('redfin-import-form').addEventListener",start);
  vm.runInContext(source.slice(start,end),ui.context);
  await ui.$('provider-form').events.submit({preventDefault(){}});
  assert.deepEqual(calls,[{endpoint:'provider',body:{provider_kind:'apify',scope:'bay_area'}}]);
  assert.equal(ui.$('save-provider').disabled,false);
});
test('returning from another provider preserves the saved paid allowance without submitting free settings', async () => {
  const ui = harness({provider_kind:'housedata',configured:true,apify_allowance_mode:'paid'});
  assert.equal(ui.$('apify-free-settings').hidden,true);
  assert.match(ui.$('apify-allowance-status').textContent,/existing allowance/);
  const calls = [];
  ui.context.api = async (_endpoint, options) => { calls.push(JSON.parse(options.body)); return paidProvider(); };
  const start = source.indexOf("  $('provider-form').addEventListener('submit'");
  const end = source.indexOf("  $('redfin-import-form').addEventListener",start);
  vm.runInContext(source.slice(start,end),ui.context);
  await ui.$('provider-form').events.submit({preventDefault(){}});
  assert.deepEqual(calls,[{provider_kind:'apify',scope:'bay_area'}]);
});
test('pending publication offers a saved-data action without presenting a new paid refresh', () => {
  const ui = harness(paidProvider('publication_pending'));
  assert.equal(ui.$('provider-refresh-button').disabled,false);
  assert.equal(ui.$('provider-refresh-label').textContent,'Publish saved results');
  assert.match(ui.$('apify-allowance-status').textContent,/makes no new provider request/);
  assert.equal(ui.$('apify-free-settings').hidden,true);
});

test('status monitoring retries only reads after a network failure and reloads partial publication', async () => {
  const ui = harness(paidProvider()), scheduled=[], requests=[];
  let fail=true, reloads=0;
  Object.assign(ui.context,{
    document:{hidden:false},setTimeout:(callback,delay)=>{scheduled.push({callback,delay});return scheduled.length;},clearTimeout:()=>{},
    showMapNotice:()=>{},loadData:async()=>{reloads++;},
    api:async(endpoint,options)=>{requests.push({endpoint,options});if(fail)throw Error('Temporarily offline');return endpoint==='refresh'?{state:'partial',message:'Saved county results were published offline.'}:paidProvider('disabled');}
  });
  const start = source.indexOf('  function applyRefresh(');
  const end = source.indexOf("  $('provider-refresh-button').addEventListener",start);
  vm.runInContext(source.slice(start,end),ui.context);
  vm.runInContext("applyRefresh({state:'running'})",ui.context);
  assert.equal(scheduled.at(-1).delay,5000);
  await vm.runInContext('checkRefresh()',ui.context);
  assert.equal(scheduled.length,2,'A read error must reschedule status monitoring');
  fail=false;
  await vm.runInContext('checkRefresh()',ui.context);
  assert.equal(reloads,1,'Partial publication must appear without waiting for the periodic map reload');
  assert.equal(ui.context.state.refreshRunning,false);
  assert.equal(ui.$('provider-refresh-button').disabled,true,'A disabled allowance stays disabled');
  assert.ok(requests.every(call=>!call.options),'Status recovery must never make a POST request');
});

test('server readiness blocks exhausted free refresh and explains why beside the control', () => {
  const ui = harness({...paidProvider(),allowance:{mode:'free'},refresh_readiness:{can_refresh:false,code:'budget_exhausted',message:'The saved credit allowance is exhausted.',action_label:'Refresh unavailable',network_required:true}});
  assert.equal(ui.$('provider-refresh-button').disabled,true);
  assert.equal(ui.$('provider-refresh-label').textContent,'Refresh unavailable');
  assert.equal(ui.$('provider-readiness').textContent,'The saved credit allowance is exhausted.');
  ui.context.connectedProvider.refresh_readiness={can_refresh:true,code:'publication_pending',message:'Publish downloaded records without another provider request.',action_label:'Publish saved results',network_required:false};
  ui.render();
  assert.equal(ui.$('provider-refresh-button').disabled,false);
  assert.equal(ui.$('provider-refresh-label').textContent,'Publish saved results');
});
test('an unsaved replacement key disables refresh until saved', () => {
  const ui=harness(paidProvider());
  ui.$('provider-key').value='replacement-test-token';ui.render();
  assert.equal(ui.$('provider-refresh-button').disabled,true);
  assert.match(ui.$('provider-readiness').textContent,/Save the replacement key/);
});
test('an interrupted refresh response is reconciled by GET and cannot trigger a duplicate POST', async () => {
  const ui=harness(paidProvider()),calls=[];
  Object.assign(ui.context,{
    document:{hidden:false},setTimeout:()=>1,clearTimeout(){},showMapNotice(){},loadData:async()=>{},
    api:async(endpoint,options)=>{calls.push({endpoint,method:options?.method||'GET'});if(options?.method==='POST')throw Error('Lost response');return {state:'running',message:'The original refresh is running.'};}
  });
  const start=source.indexOf('  function applyRefresh('),end=source.indexOf("  document.addEventListener('keydown'",start);
  vm.runInContext(source.slice(start,end),ui.context);
  await ui.$('provider-refresh-button').events.click();
  assert.deepEqual(calls,[{endpoint:'refresh',method:'POST'},{endpoint:'refresh',method:'GET'}]);
  assert.equal(ui.context.state.refreshRunning,true);
  assert.equal(ui.$('provider-refresh-button').disabled,true);
  await ui.$('provider-refresh-button').events.click();
  assert.equal(calls.length,2);
});

test('pending refresh survives control rerenders and stale status reads without allowing a second submission', async () => {
  const ui=harness(paidProvider()),calls=[];
  let resolveRead,resolvePost;
  Object.assign(ui.context,{
    document:{hidden:false},setTimeout:()=>1,clearTimeout(){},showMapNotice(){},loadData:async()=>{},
    api:async(endpoint,options)=>{calls.push({endpoint,method:options?.method||'GET'});return new Promise(resolve=>{if(options?.method==='POST')resolvePost=resolve;else resolveRead=resolve;});}
  });
  const start=source.indexOf('  function applyRefresh('),end=source.indexOf("  document.addEventListener('keydown'",start);
  vm.runInContext(source.slice(start,end),ui.context);
  const oldRead=vm.runInContext('checkRefresh()',ui.context);
  const submit=ui.$('provider-refresh-button').events.click();
  ui.render();
  assert.equal(ui.$('provider-refresh-button').disabled,true);
  assert.equal(ui.$('import-redfin').disabled,true);
  vm.runInContext("applyRefresh({state:'idle'})",ui.context);
  assert.equal(ui.context.state.refreshPending,true);
  resolveRead({state:'idle'});await oldRead;
  assert.equal(ui.context.state.refreshPending,true);
  await ui.$('provider-refresh-button').events.click();
  assert.equal(calls.filter(c=>c.method==='POST').length,1);
  resolvePost({state:'running'});await submit;
  assert.equal(ui.context.state.refreshPending,false);
  assert.equal(ui.context.state.refreshRunning,true);
});
