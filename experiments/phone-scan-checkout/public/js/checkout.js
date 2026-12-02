// 노트북 계산대 화면
(() => {
  const $ = (id) => document.getElementById(id);
  const won = (n) => n.toLocaleString('ko-KR') + '원';
  let session = null;
  let es = null;
  let lastFlashAt = null;

  async function api(method, url, body) {
    const r = await fetch(url, { method, headers: { 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw Object.assign(new Error(data.message || data.error || r.statusText), { status: r.status, data });
    return data;
  }

  function esc(s) { return String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])); }

  function setStatus(status) {
    const el = $('status');
    el.className = 'badge ' + status;
    el.textContent = { open: '열림', closed: '종료됨' }[status] || status;
  }

  function render(cart) {
    session = cart;
    setStatus(cart.status);
    const tbody = $('items');
    tbody.innerHTML = '';
    const ev0 = cart.lastEvent;
    const justAdded = ev0 && ev0.type === 'added' && ev0.at !== lastFlashAt ? ev0.barcode : null;
    if (justAdded) lastFlashAt = ev0.at;
    for (const it of cart.items) {
      const tr = document.createElement('tr');
      if (it.barcode === justAdded) tr.className = 'flash'; // 방금 담긴 줄을 잠깐 초록으로 강조
      tr.innerHTML = `
        <td>${esc(it.name)}<div class="muted mono">${esc(it.barcode)}</div></td>
        <td class="num">${won(it.price)}</td>
        <td class="num">
          <span class="qty">
            <button class="sm" data-act="dec" data-bc="${esc(it.barcode)}">−</button>
            <input type="number" min="0" max="999" value="${it.qty}" data-act="set" data-bc="${esc(it.barcode)}">
            <button class="sm" data-act="inc" data-bc="${esc(it.barcode)}">+</button>
          </span>
        </td>
        <td class="num"><b>${won(it.price * it.qty)}</b></td>
        <td class="num"><button class="sm danger" data-act="del" data-bc="${esc(it.barcode)}">삭제</button></td>`;
      tbody.appendChild(tr);
    }
    $('empty').style.display = cart.items.length ? 'none' : '';
    $('count').textContent = cart.count;
    $('total').textContent = won(cart.total);
    const open = cart.status === 'open';
    $('pay').disabled = !open || cart.items.length === 0;
    $('clearCart').disabled = !open || cart.items.length === 0;
    const ev = cart.lastEvent;
    const msg = ev && {
      added: `✔ "${ev.name}" 담김`,
      qty: `수량 변경: ${ev.name} → ${ev.qty}`,
      removed: `삭제: ${ev.name}`,
      paid: `결제 완료 #${ev.orderId} · ${won(ev.total || 0)} — 다음 손님 상품을 스캔하세요`,
      cleared: '장바구니를 비웠습니다',
    }[ev.type];
    $('event').textContent = msg || '';
    for (const b of document.querySelectorAll('[data-act]')) b.disabled = !open;
  }

  async function loadQr() {
    const q = await api('GET', `/api/sessions/${session.sessionId}/qr`);
    $('qr').src = q.qrDataUrl;
    $('sid').textContent = q.sessionId;
    $('scanUrl').textContent = q.scanUrl;
    $('qrWarn').innerHTML = q.warnings.map((w) => `<div class="warn">⚠ ${esc(w)}</div>`).join('');
  }

  async function loadPublicUrlSetting() {
    const s = await api('GET', '/api/settings/public-url');
    $('publicUrl').value = s.value;
    const src = { tunnel: 'npm run start:tunnel 로 켠 터널', setting: '저장된 설정', env: '환경변수 PUBLIC_URL', auto: '자동(LAN IP)' }[s.source];
    let info = `현재 적용: ${s.effective} (${src})` + (s.lanIp ? ` · 이 PC의 LAN IP: ${s.lanIp}` : '');
    if (s.tunnel && s.tunnel.state === 'ready') info += ' · 터널이 켜져 있는 동안 저장된 설정보다 터널 주소를 우선합니다.';
    $('publicUrlInfo').textContent = info;
  }

  // 터널이 켜지거나 주소가 바뀌면 서버가 알려 준다 → QR을 다시 그린다
  function onPublicUrlChanged() {
    loadQr().catch(() => {});
    loadPublicUrlSetting().catch(() => {});
  }

  async function loadOrders() {
    const orders = await api('GET', '/api/orders?limit=20');
    $('orderCount').textContent = orders.length ? `(최근 ${orders.length}건)` : '';
    $('ordersEmpty').style.display = orders.length ? 'none' : '';
    $('orders').innerHTML = orders.map((o) => `
      <tr>
        <td class="mono">#${o.id}</td>
        <td class="muted">${esc(o.paidAt)}</td>
        <td>${o.items.map((it) => `${esc(it.name)} × ${it.qty}`).join(', ')}</td>
        <td class="num">${o.count}</td>
        <td class="num"><b>${won(o.total)}</b></td>
        <td>${deliveryCell(o.delivery)}</td>
      </tr>`).join('');
    loadSinkInfo().catch(() => {});
  }

  // 결제 기록 서버 전송 상태: 서버가 저장했다고 응답해야 "전송됨"
  function deliveryCell(d) {
    if (!d) return '<span class="muted">-</span>';
    if (d.status === 'delivered') return `<span class="badge open" title="${esc(d.deliveredAt || '')}">전송됨</span>`;
    const tip = d.error ? ` title="${esc(d.error)}"` : '';
    return `<span class="badge closed"${tip}>대기${d.attempts ? ` · ${d.attempts}회 실패` : ''}</span>`;
  }
  async function loadSinkInfo() {
    const s = await api('GET', '/api/payment-sink');
    if (!s.enabled) { $('sinkInfo').textContent = '결제 기록 서버 전송: 꺼짐'; return; }
    let t = `결제 기록 서버 전송: ${s.target} · 보낼 결제 ${s.pending}건`;
    if (s.pending && s.lastError) t += ` · 마지막 오류: ${s.lastError}`;
    $('sinkInfo').textContent = t;
  }

  function connectEvents() {
    if (es) es.close();
    es = new EventSource(`/api/sessions/${session.sessionId}/events`);
    es.addEventListener('cart', (e) => render(JSON.parse(e.data)));
    es.addEventListener('paid', (e) => { showReceipt(JSON.parse(e.data)); loadOrders().catch(() => {}); });
    es.addEventListener('closed', () => { es.close(); $('closedOverlay').classList.add('show'); });
    es.addEventListener('publicurl', onPublicUrlChanged);
    es.addEventListener('delivery', () => loadOrders().catch(() => {}));
    es.onerror = () => { /* 브라우저가 자동 재연결 */ };
  }

  function showReceipt(r) {
    $('orderId').textContent = r.orderId;
    $('paidAt').textContent = new Date(r.paidAt).toLocaleString('ko-KR');
    $('receiptItems').innerHTML = r.items.map((it) => `<tr><td>${esc(it.name)}</td><td class="num">${it.qty}</td><td class="num">${won(it.price * it.qty)}</td></tr>`).join('');
    $('receiptTotal').textContent = won(r.total);
    $('paidOverlay').classList.add('show');
  }

  async function openSession(cart) {
    render(cart);
    await loadQr();
    connectEvents();
  }

  // 수량 조작
  document.addEventListener('click', async (e) => {
    const b = e.target.closest('[data-act]');
    if (!b || b.tagName === 'INPUT') return;
    const bc = b.dataset.bc;
    const it = session.items.find((x) => x.barcode === bc);
    if (!it) return;
    try {
      if (b.dataset.act === 'inc') await api('PATCH', `/api/sessions/${session.sessionId}/items/${bc}`, { qty: it.qty + 1 });
      if (b.dataset.act === 'dec') await api('PATCH', `/api/sessions/${session.sessionId}/items/${bc}`, { qty: it.qty - 1 });
      if (b.dataset.act === 'del') await api('DELETE', `/api/sessions/${session.sessionId}/items/${bc}`);
    } catch (err) { alert(err.message); }
  });
  document.addEventListener('change', async (e) => {
    const i = e.target;
    if (i.dataset.act !== 'set') return;
    const qty = Math.max(0, Math.min(999, parseInt(i.value, 10) || 0));
    try { await api('PATCH', `/api/sessions/${session.sessionId}/items/${i.dataset.bc}`, { qty }); }
    catch (err) { alert(err.message); }
  });

  // ---------- 결제 성공 "삑" 소리 (촬영 시 영상·음성 시간축 맞추기용) ----------
  // 음원 파일 없이 Web Audio로 합성한다. 결제 단말기 같은 맑은 2음 차임("띠링").
  // 사인파 + 약한 배음에 빠른 어택과 자연스러운 감쇠를 줘서 귀에 편하면서도 시작점은 또렷하다.
  const BEEP = {
    notes: [987.77, 1318.51], // B5 → E6 (올라가는 완전4도)
    gapMs: 110,               // 두 음 사이 간격
    decayMs: 450,             // 각 음이 사라지는 시간
    volume: 0.9,              // 0~1
  };
  let audioCtx = null;
  function primeAudio() {
    // 브라우저는 사용자 클릭 안에서만 소리를 허용하므로, 결제 버튼 클릭 시점에 미리 깨워 둔다
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return;
      if (!audioCtx) audioCtx = new AC();
      if (audioCtx.state === 'suspended') audioCtx.resume();
    } catch { /* 소리를 못 내도 결제는 진행 */ }
  }
  function beep() {
    if (!audioCtx) return;
    try {
      const now = audioCtx.currentTime;
      // 배음 구성: 기본음을 중심으로 2·3배음을 조금 섞어 종소리 같은 맑은 음색을 만든다 (합계 1.0 → 클리핑 없음)
      const partials = [[1, 0.72], [2, 0.2], [3, 0.08]];
      BEEP.notes.forEach((freq, i) => {
        const t0 = now + (i * BEEP.gapMs) / 1000;
        const t1 = t0 + BEEP.decayMs / 1000;
        const gain = audioCtx.createGain();
        gain.gain.setValueAtTime(0, t0);
        gain.gain.linearRampToValueAtTime(BEEP.volume, t0 + 0.005);    // 5ms 어택: 시작점이 또렷함
        gain.gain.exponentialRampToValueAtTime(0.001, t1);             // 자연스럽게 사라짐
        gain.connect(audioCtx.destination);
        for (const [mult, level] of partials) {
          const osc = audioCtx.createOscillator();
          const g = audioCtx.createGain();
          osc.type = 'sine';
          osc.frequency.setValueAtTime(freq * mult, t0);
          g.gain.value = level;
          osc.connect(g);
          g.connect(gain);
          osc.start(t0);
          osc.stop(t1 + 0.02);
        }
      });
    } catch { /* ignore */ }
  }

  // 결제 전 확인: 담긴 상품과 개수를 크게 보여 주고 한 번 더 누르게 한다.
  // 결제 시점(차임)은 "결제하기"를 누른 순간 기준이다.
  function openConfirm() {
    if (!session || !session.items.length) return;
    $('confirmCount').textContent = session.count;
    $('confirmItems').innerHTML = session.items.map((it) => `<tr><td>${esc(it.name)}</td><td class="num">${it.qty}</td><td class="num">${won(it.price * it.qty)}</td></tr>`).join('');
    $('confirmTotal').textContent = won(session.total);
    $('confirmOverlay').classList.add('show');
  }
  $('pay').addEventListener('click', openConfirm);
  $('confirmBack').addEventListener('click', () => $('confirmOverlay').classList.remove('show'));

  $('confirmPay').addEventListener('click', async () => {
    primeAudio();
    $('confirmOverlay').classList.remove('show');
    try {
      const r = await api('POST', `/api/sessions/${session.sessionId}/checkout`);
      beep(); // 서버가 결제 성공을 응답한 직후에만 울린다
      showReceipt(r);
      await loadOrders();
    } catch (err) { alert(err.message); }
  });
  $('nextCart').addEventListener('click', () => $('paidOverlay').classList.remove('show'));
  $('clearCart').addEventListener('click', async () => {
    if (!confirm('장바구니를 비울까요? (결제 기록은 남지 않습니다)')) return;
    try { await api('POST', `/api/sessions/${session.sessionId}/clear`); } catch (err) { alert(err.message); }
  });
  $('newCart').addEventListener('click', async () => {
    if (!confirm('새 QR을 발급하고 연결된 휴대폰을 모두 끊을까요? 현재 장바구니도 비워집니다.')) return;
    $('closedOverlay').classList.remove('show');
    await openSession(await api('POST', '/api/sessions'));
  });
  $('reloadCurrent').addEventListener('click', async () => {
    $('closedOverlay').classList.remove('show');
    await openSession(await api('GET', '/api/sessions/current'));
  });
  $('copyUrl').addEventListener('click', async () => {
    try { await navigator.clipboard.writeText($('scanUrl').textContent); $('copyUrl').textContent = '복사됨'; setTimeout(() => ($('copyUrl').textContent = '주소 복사'), 1500); }
    catch { alert($('scanUrl').textContent); }
  });
  $('savePublicUrl').addEventListener('click', async () => {
    try {
      await api('PUT', '/api/settings/public-url', { value: $('publicUrl').value });
      await loadPublicUrlSetting();
      await loadQr();
    } catch (err) { alert(err.message); }
  });

  (async () => {
    await loadPublicUrlSetting();
    await openSession(await api('GET', '/api/sessions/current'));
    await loadOrders();
  })().catch((e) => { alert('서버에 연결할 수 없습니다: ' + e.message); });
})();
