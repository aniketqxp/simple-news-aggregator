// Drives the sample-mode UI in headless Chrome, checks it and saves screenshots.
//   python -m tools.sample_app        (in one terminal)
//   node tools/sample_capture.mjs     (needs Node 22+; set CHROME if not default)
import { spawn } from 'node:child_process';
import { mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const BASE = 'http://127.0.0.1:8765';
const chrome = spawn(process.env.CHROME || 'C:/Program Files/Google/Chrome/Application/chrome.exe', [
  '--headless=new', '--remote-debugging-port=9333', '--no-first-run', '--disable-background-networking',
  `--user-data-dir=${mkdtempSync(join(tmpdir(), 'feed-sample-'))}`, 'about:blank']);
const sleep = ms => new Promise(r => setTimeout(r, ms));

let target;
for (let i = 0; i < 50 && !target; i++) {
  await sleep(200);
  target = await fetch('http://127.0.0.1:9333/json').then(r => r.json())
    .then(t => t.find(x => x.type === 'page')).catch(() => null);
}
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise(r => ws.addEventListener('open', r));
let id = 0; const pending = new Map(), requests = [], errors = [];
ws.addEventListener('message', ({ data }) => {
  const m = JSON.parse(data);
  if (m.id) pending.get(m.id)(m.result);
  if (m.method === 'Network.requestWillBeSent') requests.push(m.params.request.url);
  if (m.method === 'Runtime.exceptionThrown') errors.push(m.params.exceptionDetails.text);
});
const send = (method, params = {}) => new Promise(r => { pending.set(++id, r); ws.send(JSON.stringify({ id, method, params })); });
const run = async expression => (await send('Runtime.evaluate', { expression, returnByValue: true })).result.value;
const until = async expression => {
  for (let i = 0; i < 100; i++) { if (await run(expression)) return; await sleep(100); }
  throw new Error('timed out: ' + expression);
};
const size = (width, height, mobile) => send('Emulation.setDeviceMetricsOverride', { width, height, mobile, deviceScaleFactor: 1 });
const shot = async name => writeFileSync(`news-demo/no-image-${name}.png`,
  Buffer.from((await send('Page.captureScreenshot', { format: 'png' })).data, 'base64'));
const search = q => run(`document.getElementById('search-input').value='${q}';document.getElementById('search-form').requestSubmit()`);
const cards = "document.querySelectorAll('.news-card').length";
const visible = sel => `!document.querySelector('${sel}').classList.contains('hidden')`;
const metrics = () => fetch(BASE + '/sample-metrics').then(r => r.json());
const report = {};

try {
  await send('Page.enable'); await send('Network.enable'); await send('Runtime.enable');
  for (const [name, w, h, mobile] of [['desktop', 1440, 900, false], ['mobile', 390, 844, true]]) {
    await size(w, h, mobile);
    await send('Page.navigate', { url: BASE + '/' });
    await sleep(500);
    await until(`${cards} > 0`);
    await sleep(800);
    report[name] = {
      cards: await run(cards),
      merged_labels: await run("[...document.querySelectorAll('.news-card span')].filter(e=>/\\+\\d+ more/.test(e.textContent)).map(e=>e.textContent.trim())"),
      horizontal_overflow: await run('document.documentElement.scrollWidth > innerWidth'),
    };
    await shot(name);
    if (!report.first_load) report.first_load = await metrics();
  }
  report.after_second_load = await metrics();

  const retry = () => run("document.querySelector('#error-state button').click()");
  for (const [name, w, h, mobile] of [['desktop', 1440, 900, false], ['mobile', 390, 844, true]]) {
    await size(w, h, mobile);
    await send('Page.navigate', { url: BASE + '/' });
    await until(`${cards} > 0`);

    await search('slow');
    await until(visible('#loading-state'));
    const loading = true;
    await until(`${cards} > 0`);

    await search('flaky');
    await until(visible('#error-state'));
    const during = await run(cards);
    await retry();
    await until(`${cards} > 0`);
    const retried = !(await run(visible('#error-state')));

    // Leaving an error for an already cached topic must clear the error.
    await search('error');
    await until(visible('#error-state'));
    await search('AI');
    await until(`${cards} > 0`);
    report[name + '_states'] = { loading_shown: loading, loading_cleared: !(await run(visible('#loading-state'))),
      cards_during_error: during, retry_recovered: retried, cached_recovered: !(await run(visible('#error-state'))) };
  }

  // Image mode: a local asset renders, an off-origin URL is ignored.
  report.image_mode = await run(`(() => {
    const base = categoryData.ai[0];
    renderNews([{ ...base, thumbnail: '/assets/publisher.svg' }, { ...base, thumbnail: '//images.invalid/a.png' }]);
    return [...document.querySelectorAll('.news-card')].map(c => c.querySelectorAll('.card-image').length);
  })()`);

  report.external_requests = requests.filter(u => !u.startsWith(BASE) && !u.startsWith('data:') && u !== 'about:blank');
  report.page_exceptions = errors;
  console.log(JSON.stringify(report, null, 2));
} finally {
  await send('Browser.close').catch(() => {});
  chrome.kill();
}
