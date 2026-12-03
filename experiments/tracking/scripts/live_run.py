"""실시간 카메라 2대로 판정을 돌린다 — 팀 서버용 (후속 87).

    python scripts/live_run.py --camera angle1=rtsp://<서버>:8554/cam1 --camera angle0=rtsp://<서버>:8554/cam2 \
        --device cuda:0 --alert-server http://<서버>:8000 --sensor-dir ~/shelf_relay --payment-dir ~/payment_relay

- angle1 = 매장(전체) 카메라, angle0 = 진열대(선반) 카메라. 입력은 rtsp 주소 · USB 번호 · 영상 파일.
- 설정은 그 촬영 회차의 판정 기준 그대로다 (scripts/dual_eval.dual_config — 녹화본 판정과 같은 값).
- 구역 · 바닥 지도는 그 회차의 기준 화면(area_setting) 좌표로 그려져 있다. 실행을 시작할 때 **두 카메라의 첫 장면을 기준 화면에
  맞춰** 구역을 지금 카메라 자리로 옮긴다 — 채점이 영상마다 하는 것과 같은 계산 (scripts/live_align.py, 후속 88).
    못 맞추면 (일치점 부족) 멈춘다 — 카메라가 다른 곳을 보고 있다.
    도는 중에는 --align-every 초마다 다시 견줘, 시작 때보다 움직였으면 알린다 (구역은 다시 옮기지 않는다 — 다시 시작한다).
    --no-align  : 맞추지 않는다. 구역을 그린 자리 그대로.
  기준 화면은 outputs/live_ref/shoot<N>/<카메라>.png (--reference). 없으면 그 회차의 area_setting.mp4 에서 만든다.
  **저장소에 없는 파일**이라 서버에는 따로 올린다. 카메라를 다른 자리로 옮겼으면 (돌아간 것이 아니라) 구역을 새로 그려야 한다.
- 상품 모델을 두 카메라의 모든 장면에 돌려 판정에 넘긴다 (든 사람 · 임시 개수 · 물건 장부). 끄려면 --no-products.
- --sensor-dir · --payment-dir : 서버 수신기가 기록을 쌓는 폴더 (relay_server.py --out, payment_receiver.py --out).
  주면 그 기록을 들어오는 대로 판정에 넣는다. 안 주면 영상만으로 판정한다 (결제 = 계산대 체류).
- --event-delay : 영상이 서버에 닿기까지의 늦음 + 기기 시계 차이(초). **재지 않은 값** — 기본 0 (src/inputs/live_feeds.py).
- 멈추기: Ctrl+C. 그때까지의 기록을 정리하고 요약을 낸다. 기록은 outputs/<--out>/.

가중치(상품 모델 · 관절 모델)와 구역 파일, 기준 화면이 이 폴더에 있어야 한다 — 가중치와 기준 화면은 저장소에 없다.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))


def watch_speed(worker, name: str, live: bool, every_s: float = 10.0) -> None:
    """카메라마다 처리 속도와 지연을 every_s 초마다 알린다 (지연 = 장면을 받은 순간 → 처리가 끝난 순간).
    영상 파일을 입력으로 주면 지연은 안 쓴다 — 파일은 미리 읽어 두므로 뜻이 없다."""
    step = worker.step
    seen = {"n": 0, "lag": [], "at": time.time()}

    def run_step(frame):
        out = step(frame)
        seen["n"] += 1
        if live and frame.wall_ms is not None:
            seen["lag"].append(time.time() * 1000.0 - frame.wall_ms)
        now = time.time()
        if now - seen["at"] >= every_s:
            lag = sorted(seen["lag"])
            mid = f" · 지연 가운데 {lag[len(lag) // 2] / 1000:.2f}초 · 가장 큼 {lag[-1] / 1000:.2f}초" if lag else ""
            print(f"  [속도] {name}: 초당 {seen['n'] / (now - seen['at']):.1f}장{mid}", flush=True)
            seen.update(n=0, lag=[], at=now)
        return out

    worker.step = run_step


def align_cameras(shoot: int, sources: dict, folder: str | None) -> dict:
    """두 카메라의 첫 장면을 기준 화면에 맞춘다 → {카메라: (기준 화면, 맞춘 결과)}. 못 맞추면 멈춘다."""
    import live_align
    import shoots

    s = shoots.get(shoot)
    folder = Path(folder).expanduser() if folder else ROOT / "outputs" / "live_ref" / f"shoot{shoot}"
    out = {}
    for cam, video_dir in (("angle1", s.angle1), ("angle0", s.angle0)):
        ref = live_align.reference_frame(folder, cam, video_dir / "area_setting.mp4")
        frame = live_align.first_frame(sources[cam])
        if frame is None:
            raise SystemExit(f"{cam}: 입력에서 장면을 못 읽음 — {sources[cam]}")
        size = (frame.shape[1], frame.shape[0])
        if abs(size[0] / size[1] - live_align.SIZE[0] / live_align.SIZE[1]) > 0.01:
            print(f"  주의: {cam} 장면이 {size[0]}x{size[1]} — 기준 화면과 가로세로 비가 다르다")
        got, inliers, matches = live_align.align(ref, frame, s.rough[cam])
        if got is None:
            raise SystemExit(f"{cam}: 카메라 자리를 기준 화면에 못 맞춤 (일치 {inliers}/{matches}) — 카메라가 다른 곳을 보고 있거나 "
                             "가려졌다. 자리를 확인하고 다시 시작한다 (맞추지 않고 돌리려면 --no-align).")
        print(f"카메라 자리 {cam}: 기준 화면에서 {got.moved:.1f}px (일치 {inliers}/{matches})", flush=True)
        out[cam] = (ref, got)
    return out


def watch_moves(worker, watch) -> None:
    """그 카메라의 장면마다 움직임 확인(MoveWatch)에 알린다."""
    step = worker.step

    def run_step(frame):
        watch.note(getattr(frame, "image", None))
        return step(frame)

    worker.step = run_step


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--camera", action="append", default=[], metavar="이름=입력", required=True,
                    help="angle1=<매장 카메라> · angle0=<진열대 카메라> (rtsp 주소, USB 번호, 영상 파일). 둘 다 준다")
    ap.add_argument("--shoot", type=int, choices=[3, 4], default=4, help="어느 촬영 회차의 구역 · 판정 기준으로 (기본 4)")
    ap.add_argument("--no-align", action="store_true", help="첫 장면으로 카메라 자리를 맞추지 않는다 (구역을 그린 자리 그대로)")
    ap.add_argument("--reference", metavar="폴더", help="기준 화면 폴더 (<카메라>.png). 기본 outputs/live_ref/shoot<N>")
    ap.add_argument("--align-every", type=float, default=60.0, metavar="초",
                    help="도는 중에 카메라가 움직였는지 보는 간격 (기본 60, 0 = 안 봄)")
    ap.add_argument("--device", help="모델을 돌릴 장치 (예: cuda:0). 없으면 config.yaml 의 값")
    ap.add_argument("--no-products", action="store_true", help="상품 모델을 모든 장면에 돌리지 않는다 (물건 장부 없이)")
    ap.add_argument("--sensor-dir", help="서버 센서 기록 폴더 (<폴더>/<날짜>/events.jsonl) 또는 jsonl 파일")
    ap.add_argument("--payment-dir", help="서버 결제 기록 폴더 (<폴더>/<날짜>/payments.jsonl) 또는 jsonl 파일")
    ap.add_argument("--sensor-lanes", default="L1,L2", help="센서를 믿는 레인 (기본 L1,L2 — 4차 판정 기준과 같다)")
    ap.add_argument("--event-delay", type=float, default=0.0, help="센서 · 결제 시각에 더할 늦음(초) — 영상 송출 지연 + 시계 차이")
    ap.add_argument("--alert-server", help="경보 서버 주소 (예: http://127.0.0.1:8000). API 키는 환경변수 HAWKEYE_API_KEY")
    ap.add_argument("--camera-id", default="cam1", help="경보 서버에 보낼 카메라 이름 (기본 cam1)")
    ap.add_argument("--out", default="live_run", help="outputs/ 아래 기록 폴더 (기본 live_run)")
    ap.add_argument("--set", action="append", default=[], metavar="절.키=값", help="설정 덮어쓰기 (dual_eval 과 같음)")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    os.chdir(ROOT)   # 가중치 · 구역 · 경보 전송 모듈의 상대 경로가 이 폴더 기준이다

    import dual_eval
    import live_align
    import src.multicam as multicam
    from src.core.config import AppConfig
    from src.detectors.yolo_detector import build_detector, build_item_detector
    from src.identity.embedder import build_embedder
    from src.identity.registry import IdentityRegistry
    from src.inputs.live_feeds import JsonlTail, LivePaymentFeed, LiveSensorFeed
    from src.interaction.detector import InteractionDetector
    from src.risk.engine import RiskEngine
    from src.risk.payments import PaymentFeed
    from src.shelf.watcher import ShelfWatcher
    from src.sinks.alert_sink import AlertSink
    from src.trackers import build_tracker

    dual_eval.set_profile(args.shoot)
    dual_eval.OVERRIDES = args.set
    pair = dual_eval.BASE_PAIR
    given = dict(spec.partition("=")[::2] for spec in args.camera)
    for name in ("angle1", "angle0"):
        if not given.get(name):
            ap.error(f"--camera {name}=<입력> 이 없다 (angle1 = 매장 카메라, angle0 = 진열대 카메라)")
    aligned = {} if args.no_align else align_cameras(args.shoot, given, args.reference)   # 모델을 올리기 전에 — 못 맞추면 바로 멈춘다
    dual_eval.set_live_alignment(*(aligned[c][1].h for c in ("angle1", "angle0"))) if aligned else dual_eval.set_live_alignment()
    cfg = dual_eval.dual_config(AppConfig.load(ROOT / "config.yaml"), pair, 0.0)
    for cam in cfg.cameras:
        cam.source, cam.offset_ms = given[cam.name], 0.0   # 실시간 카메라는 같은 시계 — 녹화본 시차를 쓰지 않는다
    if args.device:
        cfg.detector.device = args.device
        cfg.tracker.reid.device = args.device
    lanes = tuple(x.strip() for x in args.sensor_lanes.split(",") if x.strip()) or None
    lanes = dual_eval.live_inputs(cfg, bool(args.sensor_dir), bool(args.payment_dir), lanes)   # 판정 설정과 센서 입력이 같은 레인을 쓴다
    missing = dual_eval.missing_model(cfg)
    if missing is not None:
        raise SystemExit(f"상품 모델 파일이 없다: {missing} (저장소에 없는 파일 — experiments/tracking 아래 그 경로에 올린다)")

    sensor_feed = (LiveSensorFeed(JsonlTail(args.sensor_dir, "events.jsonl"), args.event_delay, lanes)
                   if args.sensor_dir else None)
    payment_feed = LivePaymentFeed(JsonlTail(args.payment_dir, "payments.jsonl"), args.event_delay) if args.payment_dir else None
    alert = AlertSink.create(args.alert_server, args.camera_id, cfg.alerts.client_path)
    pipe = multicam.build_multicam(cfg, ROOT / "outputs" / args.out, build_detector=build_detector,
                                   build_tracker=build_tracker, build_embedder=build_embedder,
                                   build_item_detector=build_item_detector, IdentityRegistry=IdentityRegistry,
                                   InteractionDetector=InteractionDetector, ShelfWatcher=ShelfWatcher, RiskEngine=RiskEngine,
                                   PaymentFeed=PaymentFeed, live_products=not args.no_products, sensor_feed=sensor_feed,
                                   payment_feed=payment_feed, alert_sink=alert)
    pipe.judge.detail_point = dual_eval.detail_point_for(pair)   # 녹화본 판정과 같게 (카메라 자리 되돌림)
    watch_speed(pipe.overview, pipe.overview_cam.name, multicam.is_live_source(pipe.overview_cam.source))
    if pipe.detail is not None:
        watch_speed(pipe.detail, pipe.detail_cam.name, multicam.is_live_source(pipe.detail_cam.source))
    watches = []
    if aligned and args.align_every > 0:
        import shoots
        for worker, cam in ((pipe.overview, pipe.overview_cam), (pipe.detail, pipe.detail_cam)):
            if worker is not None:
                ref, start = aligned[cam.name]
                watches.append(live_align.MoveWatch(cam.name, ref, start, shoots.get(args.shoot).rough[cam.name], args.align_every))
                watch_moves(worker, watches[-1])
    place = "맞추지 않음 (그린 자리 그대로)" if not aligned else " · ".join(
        f"{c} {aligned[c][1].moved:.1f}px" for c in ("angle1", "angle0"))
    print(f"{args.shoot}차 기준 · 카메라 자리 {place} · 장치 {cfg.detector.device} · "
          f"상품 상자 {'넘김' if pipe.product_detector is not None else '안 넘김'} · "
          f"센서 {args.sensor_dir or '없음'} · 결제 {args.payment_dir or '없음 (계산대 체류 = 결제)'} · "
          f"경보 {alert.server if alert is not None else '안 보냄'}", flush=True)
    stats = pipe.run()
    print(stats.summary())
    for w in watches:
        print(f"카메라 자리 확인 : {w.camera} {w.checks}번, 알림 {w.warnings}번")
    return 0 if sum(stats.frames.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
