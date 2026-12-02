'use strict';
// 결제 기록을 외부 서버(tools/payment_receiver.py)로 보낸다. TCP 위의 HTTP.
// - 결제가 생기면 먼저 DB 대기열(payment_deliveries)에 넣는다 → 노트북을 껐다 켜도 사라지지 않는다.
// - 서버가 200 + {"ok":true, "key":"<device_id>:<order_id>"} 로 답해야만 delivered 로 바꾼다.
// - 실패하면 5초, 10초, 20초 … 최대 5분 간격으로 계속 다시 보낸다. 결제 자체는 막지 않는다.
// - 받는 주소가 Tailscale 대역(100.64.0.0/10)이면 Tailscale 경로일 때만 보낸다
//   (그 대역은 통신사 내부망과 겹쳐서, Tailscale 이 꺼져 있으면 엉뚱한 곳으로 나갈 수 있다).
const dgram = require('dgram');

const DEFAULT_SINK = 'http://100.118.214.101:4230';

function isTailscaleIp(ip) {
  const m = /^(\d+)\.(\d+)\./.exec(ip || '');
  return !!m && Number(m[1]) === 100 && Number(m[2]) >= 64 && Number(m[2]) <= 127;
}

// 그 주소로 보낼 때 OS 가 고르는 이 PC 쪽 주소 (UDP connect 는 패킷을 보내지 않는다)
function localIpFor(host, port) {
  return new Promise((resolve) => {
    const s = dgram.createSocket('udp4');
    const done = (v) => { try { s.close(); } catch { /* ignore */ } resolve(v); };
    s.on('error', () => done(null));
    try {
      s.connect(port, host, (err) => { if (err) return done(null); try { done(s.address().address); } catch { done(null); } });
    } catch { done(null); }
  });
}

function backoffMs(attempts) {
  return Math.min(5 * 60 * 1000, 5000 * 2 ** Math.max(0, attempts - 1));
}

function parseSink(text) {
  const t = String(text || '').trim();
  if (!t || /^(off|false|0|none)$/i.test(t)) return null;
  const u = new URL(/^https?:\/\//i.test(t) ? t : `http://${t}`);
  return { base: `${u.protocol}//${u.host}`, host: u.hostname, port: Number(u.port || (u.protocol === 'https:' ? 443 : 80)) };
}

function createPaymentSink(opts = {}) {
  const {
    store,
    target = process.env.PAYMENT_SINK === undefined ? DEFAULT_SINK : process.env.PAYMENT_SINK,
    onChange = () => {},
    log = (m) => console.log(m),
    timeoutMs = 5000,
    tickMs = 2000,
    checkRoute = true,
    now = () => Date.now(),
  } = opts;
  const sink = parseSink(target);
  let timer = null;
  let busy = false;
  let lastWarn = '';
  let lastWarnAt = 0;
  const state = { enabled: !!sink, target: sink ? sink.base : null, lastError: null, lastOkAt: null };

  function warn(msg) {
    const t = now();
    if (msg !== lastWarn || t - lastWarnAt > 60000) { log(`  [결제 전송] ${msg}`); lastWarn = msg; lastWarnAt = t; }
  }

  async function routeProblem() {
    if (!checkRoute || !isTailscaleIp(sink.host)) return null;
    const local = await localIpFor(sink.host, sink.port);
    if (!local || !isTailscaleIp(local)) return `${sink.host} 로 가는 경로가 Tailscale 이 아님 (이 PC 쪽 주소 ${local}). Tailscale 을 켜고 로그인하세요`;
    return null;
  }

  async function deliver(d) {
    const at = new Date(now()).toISOString();
    const key = `${d.payload.device_id}:${d.payload.order_id}`;
    let error = await routeProblem();
    if (!error) {
      try {
        const r = await fetch(`${sink.base}/payments`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ ...d.payload, sent_at: at }),
          signal: AbortSignal.timeout(timeoutMs),
        });
        const body = await r.json().catch(() => ({}));
        if (r.ok && body.ok === true && body.key === key) {
          store.markDelivered(d.order_id, at);
          state.lastError = null; state.lastOkAt = at;
          log(`  [결제 전송] 주문 #${d.order_id} → ${sink.base} 저장 확인${body.duplicate ? ' (이미 받은 결제)' : ''}`);
          return true;
        }
        error = r.ok ? `서버 응답이 확인 형식이 아님: ${JSON.stringify(body).slice(0, 120)}` : `서버 거부 ${r.status}: ${body.error || ''}`;
      } catch (e) {
        error = e.name === 'TimeoutError' ? `응답 없음 (${timeoutMs / 1000}초)` : (e.cause && e.cause.code) || e.message;
      }
    }
    store.markDeliveryFailed(d.order_id, error, at, now() + backoffMs(d.attempts + 1));
    state.lastError = error;
    warn(`주문 #${d.order_id} 전송 실패: ${error} — 자동으로 다시 보냅니다`);
    return false;
  }

  async function tick() {
    if (!sink || busy) return;
    busy = true;
    let changed = false;
    try {
      for (const d of store.dueDeliveries(now())) {
        await deliver(d);
        changed = true;
      }
    } finally {
      busy = false;
      if (changed) onChange(status());
    }
  }

  function status() {
    return { ...state, pending: store.pendingDeliveryCount() };
  }

  return {
    get enabled() { return !!sink; },
    status,
    // 결제 직후 호출. 대기열에 넣고 바로 한 번 보내 본다.
    enqueue(order) {
      if (!sink) return;
      store.addDelivery(order.order_id, order);
      setImmediate(() => tick().catch((e) => warn(e.message)));
    },
    start() {
      if (!sink || timer) return;
      log(`  결제 전송 대상: ${sink.base} (TCP, 저장 확인 응답을 받아야 완료)`);
      timer = setInterval(() => tick().catch((e) => warn(e.message)), tickMs);
      timer.unref();
      setImmediate(() => tick().catch((e) => warn(e.message)));
    },
    stop() { clearInterval(timer); timer = null; },
    tick, // 테스트용
  };
}

module.exports = { createPaymentSink, parseSink, isTailscaleIp, backoffMs, DEFAULT_SINK };
