'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../public/app.js'), 'utf8');
function extract(start, end, context, name) {
  const from = source.indexOf(start), to = source.indexOf(end, from);
  assert.ok(from >= 0 && to > from);
  vm.createContext(context);
  return vm.runInContext(`${source.slice(from,to)}\n${name}`, context);
}
class Element {
  constructor() { this.attrs={}; this.events={}; this.value=''; this.textContent=''; }
  setAttribute(k,v) { this.attrs[k]=v; }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(k,fn) { this.events[k]=fn; }
}
function elements() {
  const map = new Map();
  return id => { if (!map.has(id)) map.set(id, new Element()); return map.get(id); };
}
function requestHarness(fetch) {
  const timers=[], cleared=[];
  const context={AbortController,fetch,setTimeout:(fn,ms)=>{const item={fn,ms};timers.push(item);return item;},clearTimeout:id=>cleared.push(id),Error};
  const api=extract('  async function api(', '\n  function saleSource', context, 'api');
  return {api,timers,cleared};
}
function neverRespond(_url,{signal}) {
  return new Promise((_resolve,reject)=>{ const abort=()=>reject(Object.assign(new Error('Aborted'),{name:'AbortError'})); if(signal.aborted)abort();else signal.addEventListener('abort',abort); });
}
test('read timeout aborts pending transport and gives an actionable error, including body reads', async () => {
  const ui=requestHarness(async(_url,options)=>({ok:true,json:()=>neverRespond(_url,options)}));
  const pending=ui.api('data');
  await Promise.resolve();
  assert.equal(ui.timers[0].ms,30000);
  ui.timers[0].fn();
  await assert.rejects(pending,/took too long/);
  assert.equal(ui.cleared[0],ui.timers[0]);
});
test('caller cancellation remains AbortError and clears the read timer', async () => {
  const controller=new AbortController(),ui=requestHarness(neverRespond);
  const pending=ui.api('suggest?q=example',{signal:controller.signal});
  controller.abort();
  await assert.rejects(pending,{name:'AbortError'});
  assert.equal(ui.cleared[0],ui.timers[0]);
});
test('other mutations are sent once without a read timeout or automatic retry', async () => {
  let calls=0;
  const ui=requestHarness(async()=>{calls++;throw Error('Connection interrupted');});
  await assert.rejects(ui.api('provider',{method:'POST',body:'{}'}),/interrupted/);
  assert.equal(calls,1);assert.equal(ui.timers.length,0);
});
test('failed snapshot reload retains cached sales and offers a read-only retry', async () => {
  const $=elements(),sales=[{lat:37.8,lng:-122.2}],notices=[];
  const context={$ ,state:{sales},api:async()=>{throw Error('Offline');},esc:String,showMapNotice:message=>notices.push(message)};
  const load=extract('  async function loadData(', '\n  function clearEstimateTooltip', context, 'loadData');
  $('record-count').textContent='1 eligible sold home';
  assert.equal(await load(),false);
  assert.equal(context.state.sales,sales);
  assert.equal($('record-count').textContent,'1 eligible sold home');
  assert.match($('data-notice').innerHTML,/saved map remains visible/);
  assert.equal($('retry-data').events.click,load);
  assert.match(notices[0],/last loaded snapshot/);
});
test('snapshot age is visible instead of calling an old snapshot recent', () => {
  const $=elements(),notices=[];
  const context={$ ,state:{sales:[{}]},saleSource:()=>null,number:String,showMapNotice:message=>notices.push(message),Date,openConnection(){},document:{querySelectorAll:()=>[]}};
  const apply=extract('  function applyMetadata(', '\n  async function loadData', context, 'applyMetadata');
  apply({updated_at:'2024-01-01T12:00:00Z',coverage:{complete:false}});
  assert.match($('header-status').textContent,/saved sold homes/);
  assert.match($('updated-at').textContent,/Snapshot saved Jan 1, 2024.*days ago/);
  assert.match(notices[0],/Partial snapshot.*Jan 1, 2024/);
});
test('estimate failure clears busy state and its retry uses the current home assumptions', async () => {
  const $=elements(),requests=[],rendered=[];
  $('sqft').value='2500';$('beds').value='3';
  const context={$ ,state:{selected:{lat:37.8,lng:-122.2},estimateId:0},waterMask:null,AbortController,URLSearchParams,esc:String,clearEstimateTooltip(){},renderEstimate:data=>rendered.push(data),
    api:async(url)=>{requests.push(url);if(requests.length===1)throw Error('Offline');return {estimate_ppsf:800};}};
  const estimate=extract('  async function fetchEstimate(', '\n  function installAddressSearch', context, 'fetchEstimate');
  await estimate();
  assert.equal($('estimate-section').attrs['aria-busy'],undefined);
  assert.match($('estimate-section').innerHTML,/Try estimate again/);
  $('beds').value='4';
  await $('retry-estimate').events.click();
  assert.match(requests[1],/beds=4/);
  assert.equal(rendered[0].estimate_ppsf,800);
  assert.equal($('estimate-section').attrs['aria-busy'],undefined);
});

test('a hung refresh acknowledgement aborts after 60 seconds without repeating the POST', async () => {
  let calls=0;
  const ui=requestHarness((url,options)=>{calls++;return neverRespond(url,options);});
  const pending=ui.api('refresh',{method:'POST',body:'{}'});
  assert.equal(ui.timers[0].ms,60000);
  ui.timers[0].fn();
  await assert.rejects(pending,/saved server status must be checked/);
  assert.equal(calls,1);
});
