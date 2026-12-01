'use strict';
// 서버와 Cloudflare 빠른 터널을 한 번에 켠다.
//   npm run start:tunnel
// 터널 주소가 생기면 계산대 화면의 QR이 자동으로 그 주소로 바뀐다 (복사·붙여넣기 불필요).
// 환경변수: PORT, TUNNEL_PROTOCOL=http2 (UDP가 막힌 망), CLOUDFLARED_PATH, TUNNEL_VERBOSE=1
const { start, setTunnelState } = require('../server');
const { startTunnel } = require('../tunnel');

(async () => {
  const { port } = await start({ withTunnel: true });
  console.log('Cloudflare 터널을 켜는 중입니다. 보통 10~20초 걸립니다.');

  let lastState = '';
  const t = startTunnel({
    port,
    onState: (st) => {
      setTunnelState(st);
      if (st.state === lastState) return;
      lastState = st.state;
      if (st.state === 'connecting') console.log(`  터널 주소 발급: ${st.url} (연결 확인 중)`);
      if (st.state === 'ready') {
        console.log('\n  터널 준비 완료');
        console.log(`  공개 주소: ${st.url}`);
        console.log('  계산대 화면(http://localhost:' + port + '/)의 QR이 이 주소로 자동으로 바뀌었습니다.');
        console.log('  휴대폰·태블릿에서 바로 안 열리면 10~30초 뒤 다시 시도하세요.');
        console.log('  이 창을 닫거나 Ctrl+C를 누르면 서버와 터널이 함께 꺼집니다.\n');
      }
      if (st.state === 'restarting') console.log(`  ! ${st.message}. 새 주소가 나오면 QR도 자동으로 바뀝니다.`);
      if (st.state === 'unavailable') {
        console.log(`\n  ! ${st.message}`);
        console.log('    설치(Windows): winget install --id Cloudflare.cloudflared  → 새 터미널에서 다시 실행');
        console.log('    서버는 계속 켜져 있고, QR은 같은 Wi-Fi 주소를 씁니다.\n');
      }
      if (st.state === 'failed') {
        console.log(`\n  ! ${st.message}`);
        console.log('    UDP가 막힌 망일 수 있습니다. 다음처럼 다시 실행해 보세요 (PowerShell):');
        console.log('    $env:TUNNEL_PROTOCOL="http2"; npm run start:tunnel\n');
      }
    },
  });

  const shutdown = () => { t.stop(); setTimeout(() => process.exit(0), 300); };
  process.on('SIGINT', shutdown);
  process.on('SIGTERM', shutdown);
  process.on('exit', () => t.stop());
})().catch((e) => { console.error(e); process.exit(1); });
