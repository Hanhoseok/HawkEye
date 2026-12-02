'use strict';
// Cloudflare 빠른 터널(cloudflared)을 띄우고, 출력에서 공개 주소와 연결 상태를 읽는다.
// - 주소: "https://xxxx.trycloudflare.com" 이 처음 보이면 'connecting'
// - "Registered tunnel connection" 이 보이면 'ready' (이때부터 QR에 반영)
// - 예기치 않게 꺼지면 잠시 뒤 다시 켠다 (빠른 터널은 켤 때마다 주소가 바뀐다)
const { spawn } = require('child_process');

// api.trycloudflare.com 은 터널 발급 요청 주소라 공개 주소가 아니다 (오류 메시지에 나올 수 있음)
const URL_RE = /https:\/\/(?!api\.)[a-z0-9-]+\.trycloudflare\.com/i;
const READY_RE = /Registered tunnel connection/i;
const ERR_RE = /\b(ERR|error)\b/;

function parseTunnelUrl(line) {
  const m = String(line).match(URL_RE);
  return m ? m[0].toLowerCase() : null;
}

function startTunnel(opts = {}) {
  let {
    bin = process.env.CLOUDFLARED_PATH || 'cloudflared',
    binArgs = [],                                  // 테스트에서 가짜 cloudflared 스크립트 경로를 넣는다
  } = opts;
  binArgs = [...binArgs];
  const {
    port,
    protocol = process.env.TUNNEL_PROTOCOL || '',  // 'http2' 로 주면 UDP(QUIC)를 막는 망에서도 붙는다
    onState = () => {},
    log = console.log,
    verbose = !!process.env.TUNNEL_VERBOSE,
    maxRestarts = 5,
    restartDelayMs = 3000,
  } = opts;
  if (!port) throw new Error('port 가 필요합니다');
  // CLOUDFLARED_PATH 에 .js 파일을 주면 node 로 실행한다 (테스트·시연용 가짜 cloudflared)
  if (/\.js$/i.test(bin)) { binArgs.unshift(bin); bin = process.execPath; }

  let child = null;
  let stopped = false;
  let restarts = 0;
  let restartTimer = null;
  const status = { state: 'off', url: null, message: '' };

  function set(state, patch = {}) {
    Object.assign(status, { state }, patch);
    onState({ ...status });
  }

  function run() {
    const args = [...binArgs, 'tunnel', '--no-autoupdate', '--url', `http://localhost:${port}`];
    if (protocol) args.push('--protocol', protocol);
    set('starting', { url: null, message: '터널을 여는 중' });
    let lastErr = '';
    try {
      child = spawn(bin, args, { windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
    } catch (e) {
      set('unavailable', { message: `cloudflared 를 실행할 수 없습니다: ${e.message}` });
      return;
    }
    const onLine = (line) => {
      if (!line.trim()) return;
      if (verbose) log(`  [cloudflared] ${line}`);
      const url = parseTunnelUrl(line);
      if (url && status.url !== url && status.state === 'starting') set('connecting', { url, message: '주소 발급됨, 연결 중' });
      if (READY_RE.test(line) && status.url && status.state !== 'ready') {
        restarts = 0;
        set('ready', { message: '연결됨' });
      }
      if (!verbose && ERR_RE.test(line)) {
        let msg = line.replace(/^\S+Z\s+/, '').slice(0, 200);
        // 공용 Wi-Fi 등에서 자주 뜨지만 터널 연결과는 무관한 경고
        if (/DNS local resolver/i.test(msg)) msg = 'DNS 조회 경고 (연결에는 영향 없음, 무시해도 됩니다)';
        if (msg !== lastErr) { log(`  [cloudflared] ${msg}`); lastErr = msg; }
      }
    };
    for (const stream of [child.stdout, child.stderr]) {
      let buf = '';
      stream.setEncoding('utf8');
      stream.on('data', (d) => {
        buf += d;
        let i;
        while ((i = buf.indexOf('\n')) >= 0) { onLine(buf.slice(0, i).replace(/\r$/, '')); buf = buf.slice(i + 1); }
      });
    }
    child.on('error', (e) => {
      if (e.code === 'ENOENT') {
        stopped = true; // 설치돼 있지 않으면 다시 시도해도 소용없다
        set('unavailable', { url: null, message: 'cloudflared 가 설치되어 있지 않거나 PATH 에 없습니다' });
      } else {
        set('failed', { url: null, message: e.message });
      }
    });
    child.on('exit', (code) => {
      child = null;
      if (stopped) { if (status.state !== 'unavailable') set('stopped', { url: null, message: '터널을 껐습니다' }); return; }
      if (restarts >= maxRestarts) { set('failed', { url: null, message: `cloudflared 가 계속 꺼집니다 (종료 코드 ${code})` }); return; }
      restarts++;
      set('restarting', { url: null, message: `cloudflared 가 꺼져서 다시 켭니다 (${restarts}/${maxRestarts})` });
      restartTimer = setTimeout(run, restartDelayMs);
    });
  }

  run();
  return {
    get status() { return { ...status }; },
    stop() {
      stopped = true;
      clearTimeout(restartTimer);
      if (child) { try { child.kill(); } catch { /* ignore */ } }
      else if (status.state !== 'unavailable') set('stopped', { url: null, message: '터널을 껐습니다' });
    },
  };
}

module.exports = { startTunnel, parseTunnelUrl };
