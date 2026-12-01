// 결제 기록 서버 전송: 확인 응답을 받아야만 완료, 실패하면 대기열에 남아 다시 보냄.
// 실제 서버(100.118.214.101)로는 보내지 않는다 — 127.0.0.1 의 가짜 수신기만 쓴다.
const test = require('node:test');
const assert = require('node:assert');
const http = require('http');
const os = require('os');
const path = require('path');
const fs = require('fs');

const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'checkout-sink-test-'));
process.env.PAYMENT_SINK = 'off'; // 기본값으로 실제 서버에 보내지 않게
process.env.DB_PATH = path.join(tmp, 'test.db');
process.env.PUBLIC_URL = 'https://x.example.test';

const store = require('../db');
const { createPaymentSink, parseSink, isTailscaleIp, backoffMs } = require('../payment-sink');
const { start } = require('../server');

// 가짜 수신기: mode 에 따라 응답을 바꾼다
function fakeReceiver() {
  const got = [];
  let mode = 'ok';
  const srv = http.createServer((req, res) => {
    let body = '';
    req.on('data', (c) => (body += c));
    req.on('end', () => {
      const p = JSON.parse(body || '{}');
      got.push(p);
      const key = `${p.device_id}:${p.order_id}`;
      if (mode === 'hang') return; // 응답하지 않음
      res.setHeader('Content-Type', 'application/json');
      if (mode === 'reject') { res.statusCode = 400; return res.end(JSON.stringify({ ok: false, error: 'bad' })); }
      if (mode === 'wrongkey') return res.end(JSON.stringify({ ok: true, key: 'other:1' }));
      res.end(JSON.stringify({ ok: true, key, duplicate: got.filter((g) => `${g.device_id}:${g.order_id}` === key).length > 1 }));
    });
  });
  return new Promise((resolve) => srv.listen(0, '127.0.0.1', () => resolve({
    srv, got, url: `http://127.0.0.1:${srv.address().port}`,
    setMode: (m) => { mode = m; },
  })));
}

function newOrder(total = 4200) {
  const items = [{ barcode: '4710128023022', name: '애플사이다', price: 1800, qty: 1 }, { barcode: '8801056018900', name: '칸타타', price: 2400, qty: 1 }];
  const id = store.recordOrder('S1', total, items);
  return { v: 1, device_id: store.getDeviceId(), order_id: id, session_id: 'S1', paid_at: '2026-12-02T14:03:05.123+09:00', paid_at_epoch_ms: 1, total, count: 2, method: 'TEST', items };
}
const deliveryOf = (id) => store.listOrders(200).find((o) => o.id === id).delivery;

test('주소 해석과 Tailscale 대역 판별', () => {
  assert.equal(parseSink('off'), null);
  assert.equal(parseSink(''), null);
  assert.deepEqual(parseSink('100.118.214.101:4230'), { base: 'http://100.118.214.101:4230', host: '100.118.214.101', port: 4230 });
  assert.ok(isTailscaleIp('100.118.214.101'));
  assert.ok(!isTailscaleIp('100.200.1.1'));
  assert.ok(!isTailscaleIp('192.168.0.2'));
  assert.equal(backoffMs(1), 5000);
  assert.equal(backoffMs(2), 10000);
  assert.equal(backoffMs(20), 300000);
});

test('서버가 저장 확인 응답을 주면 전송됨으로 바뀌고, 품목과 결제 시각이 그대로 간다', async () => {
  const rx = await fakeReceiver();
  const sink = createPaymentSink({ store, target: rx.url, log: () => {} });
  const order = newOrder();
  sink.enqueue(order);
  await sink.tick();
  try {
    assert.equal(deliveryOf(order.order_id).status, 'delivered');
    const p = rx.got.at(-1);
    assert.equal(p.order_id, order.order_id);
    assert.equal(p.paid_at, '2026-12-02T14:03:05.123+09:00');
    assert.deepEqual(p.items.map((i) => i.name), ['애플사이다', '칸타타']);
    assert.ok(p.sent_at);
  } finally { rx.srv.close(); }
});

test('서버가 꺼져 있으면 대기열에 남고, 다시 켜지면 자동으로 보낸다', async () => {
  let clock = Date.now();
  const rx = await fakeReceiver();
  const url = rx.url;
  await new Promise((r) => rx.srv.close(r)); // 수신기 끔
  const sink = createPaymentSink({ store, target: url, log: () => {}, now: () => clock, timeoutMs: 1000 });
  const order = newOrder();
  sink.enqueue(order);
  await sink.tick();
  let d = deliveryOf(order.order_id);
  assert.equal(d.status, 'pending');
  assert.equal(d.attempts, 1);
  assert.ok(d.error);

  await sink.tick(); // 아직 다시 보낼 시각(5초 뒤)이 아님
  assert.equal(deliveryOf(order.order_id).attempts, 1);

  // 같은 포트로 수신기를 다시 켜고 시간을 6초 앞으로
  const port = Number(new URL(url).port);
  const got = [];
  const srv2 = http.createServer((req, res) => {
    let b = ''; req.on('data', (c) => (b += c)); req.on('end', () => {
      const p = JSON.parse(b); got.push(p);
      res.end(JSON.stringify({ ok: true, key: `${p.device_id}:${p.order_id}` }));
    });
  });
  await new Promise((r) => srv2.listen(port, '127.0.0.1', r));
  try {
    clock += 6000;
    await sink.tick();
    d = deliveryOf(order.order_id);
    assert.equal(d.status, 'delivered');
    assert.equal(d.attempts, 2);
    assert.equal(got.length, 1);
  } finally { srv2.close(); }
});

test('거부·잘못된 확인 응답·응답 없음은 전송됨으로 처리하지 않는다', async () => {
  const rx = await fakeReceiver();
  let clock = Date.now();
  const sink = createPaymentSink({ store, target: rx.url, log: () => {}, now: () => clock, timeoutMs: 300 });
  try {
    for (const mode of ['reject', 'wrongkey', 'hang']) {
      rx.setMode(mode);
      const order = newOrder();
      sink.enqueue(order);
      await sink.tick();
      const d = deliveryOf(order.order_id);
      assert.equal(d.status, 'pending', `${mode} 는 대기여야 함`);
      if (mode === 'hang') assert.match(d.error, /응답 없음/);
      clock += 10 * 60 * 1000; // 다음 주문 때 이전 것도 다시 시도되게
      rx.setMode('ok');
      await sink.tick();
      assert.equal(deliveryOf(order.order_id).status, 'delivered', `${mode} 뒤 정상 응답이면 전송됨`);
    }
  } finally { rx.srv.closeAllConnections?.(); rx.srv.close(); }
});

test('결제 API → 대기열 → 전송 → 결제 내역과 SSE 에 전송됨 표시', async () => {
  const rx = await fakeReceiver();
  const { server } = await start({ port: 0, host: '127.0.0.1', log: false, paymentSinkTarget: rx.url });
  const base = `http://127.0.0.1:${server.address().port}`;
  const j = async (method, url, body) => {
    const r = await fetch(base + url, { method, headers: { 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined });
    return r.json();
  };
  try {
    const sid = (await j('GET', '/api/sessions/current')).sessionId;
    const ac = new AbortController();
    const sse = await fetch(`${base}/api/sessions/${sid}/events`, { signal: ac.signal });
    const reader = sse.body.getReader();
    let buf = '';
    const waitEvent = async (name) => {
      for (;;) {
        const i = buf.indexOf('\n\n');
        if (i >= 0) { const b = buf.slice(0, i); buf = buf.slice(i + 2); const m = b.match(/event: (\w+)\ndata: (.*)/); if (m && m[1] === name) return JSON.parse(m[2]); continue; }
        const { value, done } = await reader.read(); if (done) throw new Error('ended'); buf += Buffer.from(value).toString('utf8');
      }
    };
    const products = await j('GET', '/api/products');
    await j('POST', `/api/sessions/${sid}/scan`, { barcode: products[0].barcode });
    const receipt = await j('POST', `/api/sessions/${sid}/checkout`);
    const ev = await waitEvent('delivery');
    assert.equal(ev.pending, 0);
    const p = rx.got.find((g) => g.order_id === receipt.orderId);
    assert.ok(p, '수신기가 결제를 받아야 함');
    assert.equal(p.total, products[0].price);
    assert.match(p.paid_at, /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}[+-]\d\d:\d\d$/);
    assert.equal(p.paid_at_epoch_ms, Date.parse(receipt.paidAt));
    const order = (await j('GET', '/api/orders')).find((o) => o.id === receipt.orderId);
    assert.equal(order.delivery.status, 'delivered');
    const st = await j('GET', '/api/payment-sink');
    assert.equal(st.enabled, true);
    assert.equal(st.target, rx.url);
    ac.abort();
  } finally { server.close(); rx.srv.close(); }
});

test.after(() => {
  try { store.db.close(); } catch { /* ignore */ }
  try { fs.rmSync(tmp, { recursive: true, force: true }); } catch { /* ignore */ }
});
