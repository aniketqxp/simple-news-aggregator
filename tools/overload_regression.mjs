// Browser half of `python -m tools.overload_regression`. No npm packages required.
import { spawn } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import assert from 'node:assert/strict';

const base = `http://127.0.0.1:${process.argv[2]}`;
const candidates = [process.env.CHROME, 'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe', '/usr/bin/chromium', '/usr/bin/google-chrome'];
const browser = candidates.find(p => p && existsSync(p));
if (!browser) throw new Error('Set CHROME to a Chrome/Chromium executable');
const profile = mkdtempSync(join(tmpdir(), 'feed-regression-'));
const chrome = spawn(browser, ['--headless=new', '--remote-debugging-port=0', '--no-first-run',
  '--disable-background-networking', '--no-default-browser-check',
  '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1', `--user-data-dir=${profile}`, 'about:blank'],
  { stdio: 'ignore' });
const sleep = ms => new Promise(r => setTimeout(r, ms));
const until = async (fn, label, timeout = 10000) => {
  const end = Date.now() + timeout;
  while (Date.now() < end) { if (await fn()) return; await sleep(100); }
  throw new Error(`Timed out waiting for ${label}`);
};
let ws;
try {
  const active = join(profile, 'DevToolsActivePort');
  await until(() => existsSync(active), 'browser startup');
  const debugPort = readFileSync(active, 'utf8').split('\n')[0];
  const targets = await fetch(`http://127.0.0.1:${debugPort}/json`).then(r => r.json());
  ws = new WebSocket(targets.find(t => t.type === 'page').webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { ws.addEventListener('open', resolve); ws.addEventListener('error', reject); });
  let id = 0;
  const pending = new Map(), requests = [], responses = [], exceptions = [];
  ws.addEventListener('message', ({ data }) => {
    const m = JSON.parse(data);
    if (m.id) {
      const p = pending.get(m.id);
      if (p) { clearTimeout(p.timer); pending.delete(m.id); m.error ? p.reject(new Error(m.error.message)) : p.resolve(m.result); }
    }
    if (m.method === 'Network.requestWillBeSent' && m.params.request.url.startsWith(base + '/fetch-news')) requests.push(m.params.request.url);
    if (m.method === 'Network.responseReceived' && m.params.response.url.startsWith(base + '/fetch-news')) responses.push(m.params.response);
    if (m.method === 'Runtime.exceptionThrown') exceptions.push(m.params.exceptionDetails.text);
    if (m.method === 'Fetch.requestPaused') {
      const url = m.params.request.url;
      send(url.startsWith(base + '/') || url.startsWith('data:') ? 'Fetch.continueRequest' : 'Fetch.failRequest',
        url.startsWith(base + '/') || url.startsWith('data:') ? {requestId: m.params.requestId} : {requestId: m.params.requestId, errorReason: 'BlockedByClient'}).catch(() => {});
    }
  });
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const commandId = ++id;
    const timer = setTimeout(() => { pending.delete(commandId); reject(new Error(`CDP timed out: ${method}`)); }, 5000);
    pending.set(commandId, {resolve, reject, timer});
    ws.send(JSON.stringify({id: commandId, method, params}));
  });
  const evaluate = async expression => {
    const result = await send('Runtime.evaluate', {expression, returnByValue: true});
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.text);
    return result.result.value;
  };
  await send('Page.enable'); await send('Network.enable'); await send('Runtime.enable');
  // The page configures the blocked Tailwind CDN script; supply its config holder offline.
  await send('Page.addScriptToEvaluateOnNewDocument', {source: 'window.tailwind = {config: {}};'});
  await send('Fetch.enable', {patterns: [{urlPattern: '*'}]});
  await until(async () => fetch(base + '/health').then(r => r.ok).catch(() => false), 'API startup');
  // Five distinct requests occupy real service admission slots until explicitly released.
  const holds = Array.from({length: 5}, (_, i) => fetch(`${base}/fetch-news?q=held-${i}`));
  await until(async () => (await fetch(base + '/__regression/state').then(r => r.json())).entered === 5, 'held upstream calls');
  await send('Page.navigate', {url: base + '/'});
  await until(() => evaluate("document.querySelector('#error-title')?.textContent === 'News service is busy'"), '503 message');
  assert.equal(await evaluate("document.querySelector('#error-state').classList.contains('hidden')"), false, 'busy state must be shown');
  assert.equal(await evaluate("document.querySelector('#error-message').textContent"), 'Please wait 5 seconds, then try again.');
  assert.equal(responses[0]?.status, 503);
  assert.equal(responses[0]?.headers['retry-after'] ?? responses[0]?.headers['Retry-After'], '5');
  await sleep(6200);
  assert.equal(requests.length, 1, 'UI must not automatically retry after Retry-After');
  assert.equal(responses.length, 1);
  await fetch(base + '/__regression/release', {method: 'POST'});
  assert.deepEqual((await Promise.all(holds)).map(r => r.status), [200, 200, 200, 200, 200]);
  await evaluate("document.querySelector('#error-state button').click()");
  await until(() => evaluate("document.querySelector('.news-card .card-title')?.textContent"), 'recovered card');
  assert.equal(requests.length, 2, 'Retry must issue exactly one new request');
  assert.equal(responses[1]?.status, 200);
  assert.equal(await evaluate("document.querySelector('.news-card .card-title').textContent"), 'Controlled story');
  assert.equal(await evaluate("document.querySelector('#error-state').classList.contains('hidden')"), true);
  assert.deepEqual(exceptions, []);
  console.log('PASS: real UI/API 503, no automatic retry after 6.2s, manual Retry recovers synthetic story');
} finally {
  ws?.close();
  chrome.kill();
  await new Promise(resolve => { if (chrome.exitCode !== null) resolve(); else { chrome.once('exit', resolve); setTimeout(resolve, 3000); } });
  rmSync(profile, {recursive: true, force: true, maxRetries: 5, retryDelay: 200});
}
