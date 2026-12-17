"""실시간 흉내 — 녹화본을 카메라 속도로 흘려 실시간 입력(LiveSource)으로 카메라 2대 파이프라인을 돌리고 채점한다.

실제 rtsp 카메라가 없어서, 영상 파일을 원래 속도대로만 내보내는 가짜 카메라 두 대를 만들고
파이프라인을 실시간 모드(최신 장면만 처리, 밀린 장면은 버림, 판정은 파이프라인 안에서 바로)로 돌린다.
보는 것: 이 컴퓨터로 실시간 시연이 되는가 — 처리 속도(장면/초)·버린 장면, 판정이 녹화본 judge 단계 점수와 얼마나 다른가.

- 두 카메라는 같은 시각 0점(LiveSource.start_s)에서 시작한다. 짝의 시차(sync.csv)는 기다리지 않고 앞부분을 건너뛰어 맞춘다
  (offset>0: 전체 카메라 앞 offset ms, offset<0: 선반 카메라 앞 -offset ms) — 첫 장면을 늦추면 두 입력을 섞는 쪽이 멈춰 장면이 버려진다.
- 3차 전체 카메라는 장면을 빠뜨리는 영상(VFR) → 실제 장면 시각표대로 내보낸다.
- 결과는 실행마다 조금씩 다르다 (벽시계, 장면 버림). 기본은 결제 라벨·센서를 쓰지 않는다 (비교 기준: judge 단계 '영상만').
- 후속 87 (서버 실행 scripts/live_run.py 와 같은 길을 노트북에서 확인):
    --products : 상품 모델을 두 카메라의 모든 장면에 돌려 판정에 넘긴다 (든 사람 · 임시 개수 · 물건 장부). 느려진다.
    --logs     : 그 영상의 센서 · 결제 라벨을 **서버 수신기와 같은 모양의 파일**에 제 시각에 써 넣고, 판정이 그 파일을 읽게 한다
                 (src/inputs/live_feeds — 비교 기준: judge 단계 '센서+결제').
    --alerts   : 판정이 나오면 팀의 경보 전송 모듈(app-pos/client)로 보내되, 서버 대신 파일(alerts.jsonl)이 받는다 — 보내는 내용 확인.
    --files    : 카메라 속도로 흘리지 않고 파일을 처음부터 끝까지 다 읽는다 (장면 버림 없음) — --products 가 만든 상품 상자가
                 녹화본 기록(product_items.jsonl)과 같은지 볼 때. --logs 와 같이 못 쓴다 (벽시계가 없다).

    python scripts/live_sim.py --shoot 3            # 3차 전부
    python scripts/live_sim.py --shoot 2 "C1*"      # 2차 일부
    python scripts/live_sim.py --shoot 3 --set tracker.name=bytetrack --out live_bt3   # 가볍게 한 설정으로
    python scripts/live_sim.py --shoot 4 N03 --products --logs --out live_sim_full   # 상품 상자 + 센서 · 결제 기록까지
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import dual_eval  # noqa: E402
import sync_pair  # noqa: E402
from src.core.config import AppConfig  # noqa: E402
from src.core.types import RiskLevel  # noqa: E402
from src.inputs.live_source import LiveSource  # noqa: E402
from src.inputs.sync import SyncTable  # noqa: E402
import src.multicam as multicam  # noqa: E402


class PacedCapture:
    """영상 파일을 원래 속도로만 내보내는 가짜 카메라. 끝나면 읽기 실패(=끊김).

    start_s: 공통 시각 0점(time.time 기준) — 이 순간에 (skip_ms 뒤) 첫 장면이 나온다.
    times: 장면 번호 → 영상 시각(ms). 없으면 번호 ÷ fps.
    """

    def __init__(self, path, start_s: float, skip_ms: float = 0.0, times: list[float] | None = None):
        self.cap = cv2.VideoCapture(str(path))
        self.fps = self.cap.get(cv2.CAP_PROP_FPS) or 30.0
        self.times = times
        self.start_s, self.skip_ms = start_s, max(0.0, skip_ms)
        self.n = 0
        while self.skip_ms > 0 and self._t(self.n) < self.skip_ms:   # 앞부분 건너뛰기 (기다리지 않음)
            if not self.cap.grab():
                break
            self.n += 1

    def _t(self, n: int) -> float:
        if self.times:
            return self.times[min(n, len(self.times) - 1)] if n < len(self.times) else float("inf")
        return n * 1000.0 / self.fps

    def isOpened(self):
        return self.cap.isOpened()

    def get(self, prop):
        return self.cap.get(prop)

    def read(self):
        t = self._t(self.n)
        if t == float("inf"):
            return False, None
        wait = self.start_s + (t - self.skip_ms) / 1000.0 - time.time()
        if wait > 0:
            time.sleep(wait)
        self.n += 1
        return self.cap.read()

    def release(self):
        self.cap.release()


class FakeLogs:
    """그 영상의 센서 · 결제 라벨을 서버 수신기와 같은 모양으로, 제 시각에 파일에 써 넣는다 (--logs).

    센서 줄 = relay_server.py 의 events.jsonl, 결제 줄 = payment_receiver.py 의 payments.jsonl.
    시각: 센서 라벨은 angle0 시각, 결제 라벨은 angle1(공통) 시각 — 실시간 흉내는 앞부분을 건너뛰어 두 카메라를 맞추므로
    (skip) 그만큼 뺀 것이 '0점 이후 초'다."""

    def __init__(self, folder: Path, pair: str, skip: dict[str, float]) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        self.sensor_path, self.payment_path = folder / "events.jsonl", folder / "payments.jsonl"
        for f in (self.sensor_path, self.payment_path):
            f.write_text("", encoding="utf-8")
        self.rows: list[tuple[float, Path, dict]] = []   # (0점 이후 초, 파일, 줄 내용을 만드는 재료)
        path = dual_eval.RUN.labels / "sensor" / f"{pair}.csv"
        if path.exists():
            with path.open(encoding="utf-8-sig", newline="") as f:
                for r in csv.DictReader(f):
                    if str(r.get("in_video", "1")).strip() != "1":
                        continue
                    start = (r.get("start_sec") or "").strip()
                    self.rows.append((float(r["time_sec"]) - skip["angle0"] / 1000.0, self.sensor_path,
                                      {"kind": "sensor", "event": r["event"], "lane": int(r["lane"].lstrip("L")),
                                       "before": int(r["before"]), "after": int(r["after"]),
                                       "start": float(start) - skip["angle0"] / 1000.0 if start else None}))
        from label_payments import load_labels
        for r in load_labels(dual_eval.RUN.labels / "payments.csv").get(pair, []):
            if r.result == "paid" and r.time_sec is not None:
                self.rows.append((r.time_sec - skip["angle1"] / 1000.0, self.payment_path,
                                  {"kind": "payment", "items": r.items}))
        self.rows.sort(key=lambda x: x[0])
        self.written = {"sensor": 0, "payment": 0}

    @staticmethod
    def _line(start_s: float, at: float, d: dict) -> dict:
        if d["kind"] == "payment":
            return {"recv": start_s + at, "key": f"sim:{at:.2f}",
                    "data": {"v": 1, "paid_at_epoch_ms": round((start_s + at) * 1000.0),
                             "items": [{"name": "라벨", "qty": d["items"]}]}}
        iso = lambda t: datetime.fromtimestamp(start_s + t).isoformat(timespec="milliseconds")
        data = {"message_type": "EVENT", "event": d["event"], "lane_id": d["lane"], "previous_count": d["before"],
                "current_count": d["after"], "pc_time": iso(at)}
        if d["start"] is not None:
            data["change_start_time"] = iso(d["start"])
        return {"recv": start_s + at, "sent": start_s + at, "data": data}

    def start(self, start_s: float) -> None:
        def run():
            for at, path, d in self.rows:
                wait = start_s + at - time.time()
                if wait > 0:
                    time.sleep(wait)
                with path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(self._line(start_s, at, d), ensure_ascii=False) + "\n")
                self.written[d["kind"]] += 1
        threading.Thread(target=run, daemon=True).start()


def recording_alerts(cfg, path: Path):
    """경보를 팀 전송 모듈(AlertPublisher)로 보내되 서버 대신 파일이 받는다 — 보낸 내용(판정 · 사진 크기)을 한 줄씩 남긴다."""
    import base64

    from src.sinks.alert_sink import AlertSink

    client = str((ROOT / cfg.alerts.client_path).resolve())
    if client not in sys.path:
        sys.path.insert(0, client)
    from hawkeye_client import AlertPublisher

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")

    def receive(url, body, headers, timeout):
        data = json.loads(body.decode("utf-8"))
        photo = data.pop("snapshot_jpeg_b64", None)
        data["snapshot_bytes"] = len(base64.b64decode(photo)) if photo else 0
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"url": url, **data}, ensure_ascii=False) + chr(10))
        return 200

    return AlertSink("http://alerts.test", "cam1", publisher=AlertPublisher("http://alerts.test", camera_id="cam1",
                                                                             transport=receive))


def same_products(made: Path, saved: Path) -> str:
    """이 실행이 만든 상품 상자 기록과 녹화본 기록을 장면마다 견준다 → 한 줄 요약."""
    def load(path):
        out = {}
        with path.open(encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    r = json.loads(line)
                    out[r["frame"]] = r["items"]
        return out
    if not made.exists() or not saved.exists():
        return f"견줄 기록 없음 ({saved if not saved.exists() else made})"
    a, b = load(made), load(saved)
    both = sorted(set(a) & set(b))
    same = sum(1 for i in both if a[i] == b[i])
    count = sum(1 for i in both if len(a[i]) == len(b[i]))
    return (f"장면 {len(a)} / 녹화본 기록 {len(b)}, 겹치는 {len(both)}장 중 상자가 글자까지 같은 장면 {same}, "
            f"상자 수가 같은 장면 {count}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("only", nargs="?", help="짝 이름 패턴 (dual_eval 과 같음)")
    ap.add_argument("--shoot", type=int, choices=[2, 3, 4], default=2)
    ap.add_argument("--out", help="outputs/ 아래 폴더 (기본 live_sim_shoot<N>)")
    ap.add_argument("--set", action="append", default=[], metavar="절.키=값",
                    help="설정 덮어쓰기 (dual_eval 과 같음, 여러 번) — 예: --set tracker.name=bytetrack --set detector.imgsz=480")
    ap.add_argument("--products", action="store_true", help="상품 모델을 두 카메라의 모든 장면에 돌려 판정에 넘긴다 (후속 87)")
    ap.add_argument("--logs", action="store_true", help="센서 · 결제 라벨을 서버 수신기 모양 파일로 흘려 판정에 넣는다 (후속 87)")
    ap.add_argument("--sensor-lanes", default="L1,L2", help="--logs 에서 센서를 믿는 레인 (기본 L1,L2 — 4차 판정 기준과 같다)")
    ap.add_argument("--alerts", action="store_true", help="판정을 팀 경보 전송 모듈로 보낸다 — 서버 대신 alerts.jsonl 이 받는다")
    ap.add_argument("--files", action="store_true", help="카메라 속도로 흘리지 않고 파일을 다 읽는다 (--products 의 상자 견주기)")
    ap.add_argument("--device", help="모델을 돌릴 장치 (예: cuda:0). 없으면 config.yaml 의 값")
    args = ap.parse_args()
    if args.files and args.logs:
        ap.error("--files 는 벽시계가 없어서 --logs 와 같이 못 쓴다")
    dual_eval.set_profile(args.shoot)
    dual_eval.RUN.overrides = args.set
    out_root = ROOT / "outputs" / (args.out or f"live_sim_shoot{args.shoot}")
    base = AppConfig.load(ROOT / "config.yaml")
    table = SyncTable.load(dual_eval.RUN.labels / "sync.csv")
    truth = dual_eval.load_truth()
    from src.detectors.yolo_detector import build_detector, build_item_detector
    from src.identity.embedder import build_embedder
    from src.identity.registry import IdentityRegistry
    from src.interaction.detector import InteractionDetector
    from src.risk.engine import RiskEngine
    from src.risk.payments import PaymentFeed
    from src.shelf.watcher import ShelfWatcher
    from src.trackers import build_tracker

    from src.inputs.live_feeds import JsonlTail, LivePaymentFeed, LiveSensorFeed
    if not args.files:
        multicam.is_live_source = lambda source: True   # 영상 파일을 실시간 카메라로 다룬다 (시간축·처리 속도)
    lanes = tuple(x.strip() for x in args.sensor_lanes.split(",") if x.strip()) or None
    rows = []
    for pair in dual_eval.pairs(args.only):
        offset = table.offset_ms(pair) or 0.0
        try:
            # 시차 0 — 실시간은 시계 하나, 시차는 건너뛰기로. --files 는 녹화본처럼 시차를 그대로 준다
            cfg = dual_eval.dual_config(base, pair, offset if args.files else 0.0)
        except dual_eval.PAIR_ERRORS as e:
            print(f"{pair}: 건너뜀 {type(e).__name__}: {e}", flush=True)
            continue
        if args.device:
            cfg.detector.device = args.device
            cfg.tracker.reid.device = args.device
        used_lanes = dual_eval.use_inputs(cfg, args.logs, args.logs, lanes)   # 판정 설정과 센서 입력이 같은 레인을 쓴다
        skip = {"angle1": max(0.0, offset), "angle0": max(0.0, -offset)}
        times = {}
        if dual_eval.per_clip():
            import clip_inputs
            video, ref = sync_pair.pair_files(pair, args.shoot)
            for cam, path in (("angle0", video), ("angle1", ref)):
                times[cam] = clip_inputs.cached_times(path, dual_eval.RUN.out / pair / f"times_{cam}.json")
        live: dict[str, LiveSource] = {}

        def live_source(self, cam, start_s=None):
            opener = lambda src, cam=cam: PacedCapture(src, start_s, skip[cam.name], times.get(cam.name))
            live[cam.name] = LiveSource(cam.source, cam.name, max_reconnects=0, opener=opener,
                                        idle_timeout_seconds=3.0, start_s=start_s)
            return live[cam.name]

        if not args.files:
            multicam.MultiCameraPipeline._source = live_source
        fake = FakeLogs(out_root / pair / "server_logs", pair, skip) if args.logs else None
        sensor_feed = LiveSensorFeed(JsonlTail(fake.sensor_path), 0.0, used_lanes) if fake else None
        payment_feed = LivePaymentFeed(JsonlTail(fake.payment_path), 0.0) if fake else None
        pipe = multicam.build_multicam(cfg, out_root / pair, build_detector=build_detector, build_tracker=build_tracker,
                                       build_embedder=build_embedder, build_item_detector=build_item_detector,
                                       IdentityRegistry=IdentityRegistry, InteractionDetector=InteractionDetector,
                                       ShelfWatcher=ShelfWatcher, RiskEngine=RiskEngine, PaymentFeed=PaymentFeed,
                                       live_products=args.products, sensor_feed=sensor_feed, payment_feed=payment_feed,
                                       alert_sink=recording_alerts(cfg, out_root / pair / "alerts.jsonl") if args.alerts else None)
        if fake:
            pipe.on_start.append(fake.start)
        if dual_eval.per_clip():
            pipe.judge.detail_point = dual_eval.detail_point_for(pair)   # judge 단계와 같게 (카메라 움직임 되돌림)
        lag: dict[str, list[float]] = {}

        def timed(worker, name):
            step = worker.step

            def run_step(frame):
                out = step(frame)
                if frame.wall_ms is not None:   # 카메라에서 받은 순간 → 이 장면 처리가 끝난 순간 (ms)
                    lag.setdefault(name, []).append(time.time() * 1000.0 - frame.wall_ms)
                return out
            worker.step = run_step

        timed(pipe.overview, pipe.overview_cam.name)
        if pipe.detail is not None:
            timed(pipe.detail, pipe.detail_cam.name)
        started = time.perf_counter()
        stats = pipe.run()
        wall = time.perf_counter() - started
        resolve = pipe.overview.registry.resolve
        finals = [e for e in stats.events if e.level != RiskLevel.WARNING]
        people = sum(1 for c in pipe.judge.risk.book.customers.values() if c.seen_inside)
        scored = dual_eval.score(pair, [(resolve(e.person_id), e.level.value) for e in finals], people, truth)
        rate = {cam: round(n / max(wall, 1e-6), 2) for cam, n in stats.frames.items()}
        row = {"pair": pair, "kind": dual_eval.kind(pair), "verdicts": [e.level.value for e in finals], **scored,
               "people": people, "reasons": [f"P{e.person_id} {e.level.value}: {e.reason}" for e in finals],
               "frames": dict(stats.frames), "dropped": {k: v.dropped for k, v in live.items()},
               "products": pipe.product_detector is not None,
               "logs": ({"written": dict(fake.written), "sensor_read": sensor_feed.seen, "payment_read": len(payment_feed)}
                        if fake else None),
               "rate": rate, "wall_sec": round(wall, 1),
               "lag_ms": {k: {"median": round(sorted(v)[len(v) // 2]), "p90": round(sorted(v)[int(len(v) * 0.9)]),
                              "max": round(max(v))} for k, v in lag.items() if v}}
        rows.append(row)
        mark = "OK" if row["correct"] else "XX"
        print(f"{mark} {pair}: 장면/초 {rate} 버림 {row['dropped']} 지연 {row['lag_ms']} {wall:.1f}s "
              f"판정 {row['verdicts']} 손님 {people}", flush=True)
        if fake:
            print(f"   센서 · 결제 기록: 써 넣음 {fake.written} · 판정이 읽음 센서 {sensor_feed.seen} 결제 {len(payment_feed)}", flush=True)
        if args.files and pipe.product_detector is not None:
            for cam in stats.frames:
                row.setdefault("same_products", {})[cam] = same_products(
                    out_root / pair / cam / "product_items.jsonl", dual_eval.RUN.out / pair / cam / "product_items.jsonl")
                print(f"   상품 상자 {cam}: {row['same_products'][cam]}", flush=True)
    out_root.mkdir(parents=True, exist_ok=True)
    (out_root / "results_live.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    dual_eval.print_summary(dual_eval.summarize(rows), f"{'파일' if args.files else '실시간'} {args.shoot}차")
    if rows:
        tot = {cam: sum(r["frames"].get(cam, 0) for r in rows) / sum(r["wall_sec"] for r in rows) for cam in rows[0]["frames"]}
        print("평균 처리 장면/초: " + ", ".join(f"{k} {v:.2f}" for k, v in tot.items()))
        for cam in rows[0]["frames"]:
            meds = sorted(r["lag_ms"][cam]["median"] for r in rows if cam in r.get("lag_ms", {}))
            if meds:
                print(f"처리 지연 {cam}: 짝별 중앙값의 중앙값 {meds[len(meds) // 2]}ms, 가장 큰 짝 {meds[-1]}ms")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
