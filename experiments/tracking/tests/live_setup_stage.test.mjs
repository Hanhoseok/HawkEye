// 세팅 화면(scripts/live_setup.html)의 판(Stage) — 확대 · 이동 · 짚기. 실행: node tests/live_setup_stage.test.mjs
// 화면 없이 돌린다: html 에서 판 코드만 뽑아 가짜 캔버스에 붙인다. (pytest 가 test_live_setup_stage.py 로 부른다)
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const html = readFileSync(fileURLToPath(new URL("../scripts/live_setup.html", import.meta.url)), "utf8");
const from = html.indexOf("const clone ="), to = html.indexOf("// 4점으로 바닥");
assert.ok(from > 0 && to > from, "판 코드를 찾지 못했다");
const make = new Function("window", "W", "H", html.slice(from, to) + "\nreturn { Stage, clampView, zoomView, panView, FULL, MIN_SPAN };");
const lib = make({ addEventListener() {}, devicePixelRatio: 1 }, 1920, 1080);
const { Stage, clampView, zoomView, panView, FULL, MIN_SPAN } = lib;
const near = (a, b, eps = 1e-9) => a.forEach((v, i) => assert.ok(Math.abs(v - b[i]) < eps, `${a} != ${b}`));

function canvas(width = 540) {
  const ctx = new Proxy({}, { get: () => () => {}, set: () => true });
  const handlers = {};
  return { clientWidth: width, width: 0, height: 0, style: {}, handlers,
    addEventListener: (name, f) => { handlers[name] = f; }, getContext: () => ctx,
    getBoundingClientRect: () => ({ left: 0, top: 0 }), setPointerCapture() {} };
}
const ev = (id, x, y) => ({ pointerId: id, clientX: x, clientY: y });
function stage(opts = {}) { const cv = canvas(); const st = new Stage(cv, opts); st.draw(); return { st, on: cv.handlers }; }
const tests = [];
const test = (name, f) => tests.push([name, f]);

test("확대해도 짚은 점은 화면의 같은 자리에 남는다", () => {
  const v = zoomView(FULL, [0.3, 0.6], 2);
  near([v[2] - v[0], v[3] - v[1]], [0.54, 0.54]);
  near([(0.3 - v[0]) / (v[2] - v[0]), (0.6 - v[1]) / (v[3] - v[1])], [(0.3 + 0.04) / 1.08, (0.6 + 0.04) / 1.08]);
});
test("전체 보기보다 넓어지지 않고 가장 좁은 폭에서 멈춘다", () => {
  near(zoomView(FULL, [0.5, 0.5], 0.5), FULL);
  let v = FULL; for (let i = 0; i < 30; i++) v = zoomView(v, [0.5, 0.5], 2);
  assert.ok(Math.abs(v[2] - v[0] - MIN_SPAN) < 1e-9);
  near(clampView([-1, -1, 3, 3]), FULL);
});
test("이동은 전체 보기 밖으로 나가지 않는다", () => {
  const v = zoomView(FULL, [0.5, 0.5], 2);
  const left = panView(v, 5, 0), down = panView(v, 0, -5);
  assert.equal(left[0], FULL[0]); near([left[2] - left[0]], [0.54]);
  assert.ok(Math.abs(down[3] - FULL[3]) < 1e-9);
  near(panView(FULL, 0.3, 0.3), FULL);          // 전체 보기에서는 움직일 곳이 없다
});
test("빈 곳은 손을 뗄 때 짚인다 — 끌거나 취소하면 짚이지 않는다", () => {
  const taps = []; const { on } = stage({ tap: r => taps.push(r) });
  on.pointerdown(ev(1, 270, 150)); assert.equal(taps.length, 0);
  on.pointerup(ev(1, 270, 150)); assert.equal(taps.length, 1);
  near(taps[0], [-0.04 + 270 / 540 * 1.08, -0.04 + 150 / 303.75 * 1.08], 1e-6);
  on.pointerdown(ev(1, 100, 100)); on.pointermove(ev(1, 140, 100)); on.pointerup(ev(1, 140, 100));
  on.pointerdown(ev(1, 100, 100)); on.pointercancel(ev(1, 100, 100));
  assert.equal(taps.length, 1);
});
test("두 손가락을 벌리면 확대되고, 그동안 점이 찍히거나 꼭짓점이 움직이지 않는다", () => {
  const taps = []; let changes = 0;
  const { st, on } = stage({ tap: r => taps.push(r), change: () => changes++ });
  st.shapes = [{ id: "a", color: "#fff", closed: true, free: true, pts: [[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]] }];
  st.sel = "a"; st.draw();
  const before = JSON.stringify(st.shapes[0].pts), corner = st.px([0.2, 0.2]);
  on.pointerdown(ev(1, corner[0], corner[1])); on.pointermove(ev(1, corner[0] + 30, corner[1] + 10));   // 꼭짓점을 끌다가
  assert.notEqual(JSON.stringify(st.shapes[0].pts), before);
  on.pointerdown(ev(2, corner[0] + 130, corner[1] + 10));                                              // 두 번째 손가락
  assert.equal(JSON.stringify(st.shapes[0].pts), before);
  const anchor = st.ratio(corner[0] + 80, corner[1] + 10);
  on.pointermove(ev(2, corner[0] + 230, corner[1] + 10));                                              // 100px → 200px
  near([st.view[2] - st.view[0]], [0.54], 1e-6);
  near(st.ratio(corner[0] + 130, corner[1] + 10), anchor, 1e-6);                                       // 손가락 가운데 밑의 점이 그대로
  on.pointerup(ev(2, 0, 0)); on.pointermove(ev(1, 0, 0)); on.pointerup(ev(1, 0, 0));
  assert.equal(JSON.stringify(st.shapes[0].pts), before); assert.equal(changes, 0); assert.equal(taps.length, 0);
});
test("고친 적 있는 꼭짓점을 다시 끌다 두 손가락으로 넘어가도 저장할 좌표는 그대로다", () => {
  // 세팅 화면은 끌기가 끝나면 도형의 점 배열을 저장할 상태에 그대로 물린다 (pullShapes) — 그 뒤의 끌기는 같은 배열을 고친다
  const saved = {}; let stRef;
  const { st, on } = stage({ change: () => { saved.pts = stRef.shapes[0].pts; } }); stRef = st;
  st.shapes = [{ id: "a", color: "#fff", closed: true, free: true, pts: [[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]] }];
  st.sel = "a"; st.draw();
  let c = st.px([0.2, 0.2]); on.pointerdown(ev(1, c[0], c[1])); on.pointermove(ev(1, c[0] + 20, c[1])); on.pointerup(ev(1, c[0] + 20, c[1]));
  const kept = JSON.stringify(saved.pts);
  c = st.px(st.shapes[0].pts[0]); on.pointerdown(ev(1, c[0], c[1])); on.pointermove(ev(1, c[0] + 40, c[1] + 40));
  assert.notEqual(JSON.stringify(saved.pts), kept);                 // 끄는 동안은 같은 배열이 바뀐다
  on.pointerdown(ev(2, c[0] + 150, c[1])); on.pointerup(ev(2, 0, 0)); on.pointerup(ev(1, 0, 0));
  assert.equal(JSON.stringify(saved.pts), kept); assert.equal(JSON.stringify(st.shapes[0].pts), kept);
});
test("확대한 채로 꼭짓점을 끌면 손가락을 따라간다", () => {
  let changes = 0; const { st, on } = stage({ change: () => changes++ });
  st.shapes = [{ id: "a", color: "#fff", closed: true, free: true, pts: [[0.4, 0.4], [0.6, 0.4], [0.6, 0.6], [0.4, 0.6]] }];
  st.sel = "a"; st.zoomBy(3);
  const c = st.px([0.4, 0.4]); on.pointerdown(ev(1, c[0], c[1])); on.pointermove(ev(1, c[0] + 50, c[1] + 20)); on.pointerup(ev(1, c[0] + 50, c[1] + 20));
  near(st.px(st.shapes[0].pts[0]), [c[0] + 50, c[1] + 20], 1e-6); assert.equal(changes, 1);
});
test("확대한 뒤 빈 곳을 한 손가락으로 끌면 화면이 움직인다", () => {
  const { st, on } = stage(); st.zoomBy(2); const v = st.view.slice();
  on.pointerdown(ev(1, 300, 150)); on.pointermove(ev(1, 250, 150)); on.pointerup(ev(1, 250, 150));
  near([st.view[0] - v[0]], [50 / 540 * 0.54], 1e-6); near([st.view[1]], [v[1]], 1e-6);
});
test("Ctrl+휠로만 확대된다 (그냥 휠은 화면 넘기기)", () => {
  const { st, on } = stage(); let stopped = 0;
  on.wheel({ ctrlKey: false, deltaY: -100, clientX: 10, clientY: 10, preventDefault: () => stopped++ }); near(st.view, FULL);
  on.wheel({ ctrlKey: true, deltaY: -100, clientX: 10, clientY: 10, preventDefault: () => stopped++ });
  assert.ok(st.view[2] - st.view[0] < 1.08); assert.equal(stopped, 1);
});

let failed = 0;
for (const [name, f] of tests) { try { f(); console.log("ok   " + name); } catch (e) { failed++; console.log("FAIL " + name + "\n" + e.stack); } }
process.exit(failed ? 1 : 0);
