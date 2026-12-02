// 테스트용 가짜 cloudflared. 실제 cloudflared 의 출력 형식을 흉내 낸다.
// FAKE_MODE: normal(기본) | crash(주소 없이 바로 종료) | api-error(발급 실패 메시지 후 종료)
const mode = process.env.FAKE_MODE || 'normal';
const sub = process.env.FAKE_SUB || 'blue-sky-test-tunnel';
const out = (s) => process.stderr.write(`2026-12-02T10:00:00Z ${s}\n`);
const d = Number(process.env.FAKE_DELAY_MS || 0); // 시연용: 주소 발급·연결을 늦춘다
out(`INF ARGS ${process.argv.slice(2).join(' ')}`);
out('INF Requesting new quick Tunnel on trycloudflare.com...');
if (mode === 'crash') process.exit(1);
if (mode === 'api-error') {
  out('ERR failed to request quick Tunnel: Post "https://api.trycloudflare.com/tunnel": dial tcp: i/o timeout');
  process.exit(1);
}
setTimeout(() => {
  out('INF +--------------------------------------------------------------------------------------------+');
  out('INF |  Your quick Tunnel has been created! Visit it at (it may take some time to be reachable):  |');
  out(`INF |  https://${sub}.trycloudflare.com                                                 |`);
  out('INF +--------------------------------------------------------------------------------------------+');
}, 30 + d);
setTimeout(() => out('ERR Failed to initialize DNS local resolver error="lookup region1.v2.argotunnel.com: i/o timeout"'), 50 + d);
setTimeout(() => out('INF Registered tunnel connection connIndex=0 connection=abc event=0 ip=198.41.200.233 location=icn05 protocol=quic'), 80 + d * 2);
setInterval(() => {}, 1000); // 종료될 때까지 살아 있음
