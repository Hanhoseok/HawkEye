// npm run start:tunnel 의 동작을 가짜 cloudflared 로 확인한다 (실제 터널은 열지 않음).
const test = require('node:test');
const assert = require('node:assert');
const os = require('os');
const path = require('path');
const fs = require('fs');

const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'checkout-tunnel-test-'));
process.env.PAYMENT_SINK = 'off'; // 테스트가 실제 서버로 결제를 보내지 않게
process.env.DB_PATH = path.join(tmp, 'test.db');
process.env.PUBLIC_URL = 'https://fallback.example.test';

const { parseTunnelUrl, startTunnel } = require('../tunnel');
const { start, setTunnelState } = require('../server');
const store = require('../db');

const FAKE = path.join(__dirname, 'fixtures', 'fake-cloudflared.js');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function runFake(env, extra = {}) {
  const states = [];
  const logs = [];
  Object.assign(process.env, env);
  const t = startTunnel({
    port: 4321, bin: process.execPath, binArgs: [FAKE], restartDelayMs: 20, maxRestarts: 2,
    onState: (s) => states.push(s), log: (m) => logs.push(m), ...extra,
  });
  return { t, states, logs };
}
async function waitFor(fn, ms = 5000) {
  const end = Date.now() + ms;
  while (Date.now() < end) { if (fn()) return true; await sleep(20); }
  return false;
}

test('cloudflared 출력에서 공개 주소를 읽고, 발급 요청 주소(api.)는 무시한다', () => {
  assert.equal(parseTunnelUrl('INF |  https://Blue-Sky-1.trycloudflare.com       |'), 'https://blue-sky-1.trycloudflare.com');
  assert.equal(parseTunnelUrl('ERR failed: Post "https://api.trycloudflare.com/tunnel"'), null);
  assert.equal(parseTunnelUrl('INF Requesting new quick Tunnel on trycloudflare.com...'), null);
});

test('주소 발급 → 연결 확인 순서로 상태가 바뀌고, 끄면 stopped', async () => {
  const { t, states, logs } = runFake({ FAKE_MODE: 'normal', FAKE_SUB: 'blue-sky-test-tunnel' }, { protocol: 'http2', verbose: true });
  assert.ok(await waitFor(() => t.status.state === 'ready'), 'ready 가 되어야 한다');
  assert.deepEqual(states.map((s) => s.state).slice(0, 3), ['starting', 'connecting', 'ready']);
  assert.equal(t.status.url, 'https://blue-sky-test-tunnel.trycloudflare.com');
  const argsLine = logs.find((l) => l.includes('ARGS'));
  assert.match(argsLine, /tunnel --no-autoupdate --url http:\/\/localhost:4321 --protocol http2/);
  t.stop();
  assert.ok(await waitFor(() => t.status.state === 'stopped'));
  assert.equal(t.status.url, null);
});

test('cloudflared 가 계속 꺼지면 정해진 횟수만 다시 켜고 failed', async () => {
  const { t, states } = runFake({ FAKE_MODE: 'api-error' });
  assert.ok(await waitFor(() => t.status.state === 'failed'));
  assert.equal(states.filter((s) => s.state === 'restarting').length, 2);
  assert.ok(!states.some((s) => s.url && s.url.includes('api.')), '발급 요청 주소를 공개 주소로 쓰면 안 된다');
});

test('cloudflared 가 없으면 unavailable 이고 다시 시도하지 않는다', async () => {
  const states = [];
  const t = startTunnel({ port: 4321, bin: 'definitely-not-cloudflared-xyz', onState: (s) => states.push(s), log: () => {}, restartDelayMs: 20 });
  assert.ok(await waitFor(() => t.status.state === 'unavailable'));
  await sleep(100);
  assert.ok(!states.some((s) => s.state === 'restarting'));
});

test('터널이 준비되면 QR 주소가 바뀌고, 계산대 화면에 publicurl 이벤트가 가며, DB 설정은 그대로다', async () => {
  const { server } = await start({ port: 0, host: '127.0.0.1', log: false, withTunnel: true });
  const base = `http://127.0.0.1:${server.address().port}`;
  const j = async (url) => (await fetch(base + url)).json();
  try {
    const sid = (await j('/api/sessions/current')).sessionId;
    let q = await j(`/api/sessions/${sid}/qr`);
    assert.equal(q.scanUrl, `https://fallback.example.test/scan?s=${sid}`, '준비 전에는 기존 주소');
    assert.ok(q.warnings.some((w) => w.includes('터널이 준비되면')));

    const ac = new AbortController();
    const sse = await fetch(`${base}/api/sessions/${sid}/events`, { signal: ac.signal });
    const reader = sse.body.getReader();
    let buf = '';
    const nextEvent = async (name) => {
      for (;;) {
        const i = buf.indexOf('\n\n');
        if (i >= 0) {
          const block = buf.slice(0, i); buf = buf.slice(i + 2);
          const m = block.match(/event: (\w+)\ndata: (.*)/);
          if (m && m[1] === name) return JSON.parse(m[2]);
          continue;
        }
        const { value, done } = await reader.read();
        if (done) throw new Error('stream ended');
        buf += Buffer.from(value).toString('utf8');
      }
    };
    await nextEvent('cart');

    setTunnelState({ state: 'ready', url: 'https://blue-sky-test-tunnel.trycloudflare.com', message: '연결됨' });
    const ev = await nextEvent('publicurl');
    assert.equal(ev.source, 'tunnel');
    assert.equal(ev.effective, 'https://blue-sky-test-tunnel.trycloudflare.com');
    q = await j(`/api/sessions/${sid}/qr`);
    assert.equal(q.scanUrl, `https://blue-sky-test-tunnel.trycloudflare.com/scan?s=${sid}`);
    assert.equal(q.warnings.length, 0);
    assert.equal(store.getSetting('public_url'), null, '터널 주소는 DB에 저장하지 않는다');

    setTunnelState({ state: 'stopped', url: null, message: '터널을 껐습니다' });
    await nextEvent('publicurl');
    q = await j(`/api/sessions/${sid}/qr`);
    assert.equal(q.scanUrl, `https://fallback.example.test/scan?s=${sid}`, '터널이 꺼지면 원래 주소로');
    ac.abort();
  } finally {
    server.close();
  }
});

test.after(() => {
  try { store.db.close(); } catch { /* ignore */ }
  try { fs.rmSync(tmp, { recursive: true, force: true }); } catch { /* ignore */ }
});
