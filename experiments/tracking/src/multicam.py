"""카메라 2대 파이프라인 — 전체 카메라(angle1) + 선반 카메라(angle0)를 함께 돌린다 (docs/multiview-design.md §4).

    전체 카메라 → 카메라 작업자(사람+관절·신원·바닥 위치) ──────────┐
    선반 카메라 → 카메라 작업자(사람+관절·신원·손-칸 접촉·선반 지도) ┼→ ⑦ 합치기(DualJudge) → ⑤ 손님 장부 → ⑥ 위험 판정
    선반 센서(있으면) ──────────────────────────────────────────────┘

두 영상의 장면을 공통 시각(pts_ms, 시차를 반영한 값) 순서로 섞어 하나씩 처리한다.
판단 층과 합치기 층은 영상을 모르고, 여기서 쓰는 기록 파일만으로 다시 돌릴 수 있다 (scripts/dual_eval.py judge).
"""

from __future__ import annotations

import heapq
import json
import time
from copy import deepcopy
from dataclasses import dataclass, field, replace
from pathlib import Path

import yaml

from .camera_worker import CameraWorker
from .core.config import AppConfig, CameraConfig, ShelfConfig
from .core.types import RiskLevel
from .fusion.judge import DualJudge
from .fusion.shelf_events import TimeAxis, load_sensor_events
from .inputs.live_source import INDEX_PER_SECOND, is_live_source, normalize_source
from .inputs.video_source import VideoSource
from .sinks.observation_log import ObservationLog
from .zones.floor import FloorMap, FloorZoneMap, detail_floor_map, shelf_image_zones
from .zones.zone_map import ZoneMap


def probe_source(source, opener=None) -> tuple[float, tuple[int, int]]:
    """입력의 (fps, (폭, 높이)). 실시간 카메라 주소는 LiveSource 와 같게 정규화한다(숫자 문자열 → 장치 번호).
    못 열거나 크기가 0 이면 멈춘다 — 크기 0 이 판정까지 가면 바닥 좌표 계산이 0 으로 나눈다."""
    if opener is None:
        import cv2
        opener = cv2.VideoCapture
    cap = opener(normalize_source(source))
    try:
        if not cap.isOpened():
            raise RuntimeError(f"입력을 열 수 없습니다: {source}")
        fps = float(cap.get(5) or 0.0)                 # cv2.CAP_PROP_FPS
        size = (int(cap.get(3) or 0), int(cap.get(4) or 0))   # 폭, 높이
    finally:
        cap.release()
    if size[0] <= 0 or size[1] <= 0:
        raise RuntimeError(f"입력 크기를 알 수 없습니다: {source} {size}")
    return fps or 30.0, size


@dataclass
class DetailSetup:
    """선반 카메라 구역 파일(angle0.yaml)에서 읽는 것: 칸(SHELF 구역), 선반 지도 영역, 띠 축 변환."""

    zone_map: ZoneMap
    shelves: list[dict]
    band_map: tuple[float, float]
    slot_shelf: dict[str, str]
    empty_slots: dict[str, str] = field(default_factory=dict)
    floor: FloorMap | None = None
    """선반 카메라 바닥 지도 (`floor_calibration`: 화면 보정점 + 전체 카메라와 같은 바닥 cm). 없으면 띠 위치만 쓴다."""

    @classmethod
    def load(cls, path: str | Path) -> "DetailSetup":
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        zm = ZoneMap.load(path)
        shelves = raw.get("shelves") or []
        first = shelves[0]["name"] if shelves else "shelf"
        slot_shelf = dict(raw.get("slot_shelf") or {})
        for z in zm.zones:
            slot_shelf.setdefault(z.name, first)
        a, b = raw.get("band_map") or (1.0, 0.0)
        return cls(zm, shelves, (float(a), float(b)), slot_shelf, dict(raw.get("empty_slots") or {}), detail_floor_map(raw))


@dataclass
class DualStats:
    frames: dict = field(default_factory=dict)
    elapsed_sec: float = 0.0
    events: list = field(default_factory=list)
    links: int = 0
    summary_lines: list = field(default_factory=list)

    def summary(self) -> str:
        lines = ["─" * 52]
        for cam, n in self.frames.items():
            lines.append(f"{cam:8s} 처리 장면 : {n}")
        total = sum(self.frames.values())
        if self.elapsed_sec:
            lines.append(f"처리 속도        : {total / self.elapsed_sec:.2f} 장면/초 (두 카메라 합, {self.elapsed_sec:.1f}s)")
        lines.append(f"카메라 사이 짝   : {self.links}건")
        lines += self.summary_lines
        lines.append("─" * 52)
        return "\n".join(lines)


def store_view(judge, resolve):
    """전체 카메라의 추적 번호 → 판정이 쓰는 손님 번호 (신원 합침 + 번호 맞바뀜 되돌리기).

    경보(RiskEvent.person_id)는 이 번호로 나간다 — 화면에 그릴 때 같은 변환을 써야 경보 색이 그 손님 상자에 붙는다."""
    if resolve is None:
        return judge.store_id
    return lambda person_id: judge.store_id(resolve(person_id))


class MultiCameraPipeline:
    def __init__(self, config: AppConfig, overview: CameraWorker, detail: CameraWorker | None,
                 overview_cam: CameraConfig, detail_cam: CameraConfig | None, judge: DualJudge,
                 out_dir: str | Path) -> None:
        self.config = config
        self.overview, self.detail = overview, detail
        self.overview_cam, self.detail_cam = overview_cam, detail_cam
        self.judge = judge
        self.out_dir = Path(out_dir)
        # 실시간에서 붙이는 것 (후속 87) — 없으면 예전 그대로 돈다.
        self.product_detector = None
        """상품 모델. 있으면 두 카메라의 모든 장면에서 상품 상자를 찾아 판정에 넘긴다 (든 사람 · 임시 개수 · 물건 장부).
        녹화본 판정은 이 상자를 미리 만든 product_items.jsonl 에서 읽는다 (scripts/products/product_overview_items.py) — 같은 모양."""
        self.sensor_feed = None
        """서버 센서 기록 (src/inputs/live_feeds.LiveSensorFeed) — 장면마다 새 기록을 판정에 넣는다."""
        self.payment_feed = None
        """서버 결제 기록 (LivePaymentFeed) — RiskEngine 이 읽는다. 여기서는 0점만 알려 준다."""
        self.alert_sink = None
        """경보 보내기 (src/sinks/alert_sink.AlertSink) — 판정이 나오면 전체 카메라 장면과 함께 보낸다."""
        self.frame_hooks: list = []
        """장면마다 판정 단계 뒤에 부른다: hook(카메라, 장면, 작업자 결과, 상품 상자, 판정들, 번호 풀기) — 보기만 하는 출구
        (src/sinks/ai_view.AiView). 판정에는 아무것도 돌려주지 않는다. 비어 있으면 예전 그대로 돈다."""
        self.on_start: list = []
        """실시간 공통 0점이 정해지면 부른다 (start_s) — 시험용 가짜 기록 쓰기 등."""

    def _source(self, cam: CameraConfig, start_s: float | None = None):
        """녹화본은 VideoSource(장면을 빼지 않음, 시차 반영), 실시간 카메라는 LiveSource(최신 장면만, 재연결).
        start_s: 실시간 카메라들이 같이 쓰는 시각 0점."""
        v = self.config.video
        if is_live_source(cam.source):
            from .inputs.live_source import LiveSource
            return LiveSource(cam.source, cam.name, max_frames=v.max_frames, start_s=start_s)
        return VideoSource(cam.source, start_time=v.start_time, max_frames=v.max_frames, stride=cam.stride,
                           camera_id=cam.name, offset_ms=cam.offset_ms)

    def _live_axes(self, cams: list[CameraConfig], sources: dict) -> None:
        """실시간 카메라의 판정 시간축 — LiveSource 장면 번호는 공통 0점 이후 밀리초, 시차 0(같은 시계).
        카메라가 알려 준 fps(없으면 대체값)와 상관없이 번호 = 시각. 녹화본 카메라는 그대로."""
        for c in cams:
            if not is_live_source(c.source):
                continue
            axis = TimeAxis(INDEX_PER_SECOND, 0.0)
            if self.detail_cam is not None and c.name == self.detail_cam.name:
                self.judge.fuser.detail_axis = axis
            else:
                self.judge.fuser.overview_axis = axis

    def run(self) -> DualStats:
        out = self.out_dir
        out.mkdir(parents=True, exist_ok=True)
        stats = DualStats()
        started = time.perf_counter()
        workers = {self.overview_cam.name: self.overview}
        cams = [self.overview_cam]
        if self.detail is not None:
            workers[self.detail_cam.name] = self.detail
            cams.append(self.detail_cam)
        logs: dict[str, dict[str, ObservationLog]] = {}
        live_start = time.time()   # 실시간 카메라 공통 시각 0점 — 카메라를 열기 전에 한 번 (LiveSource.start_s)
        for feed in (self.sensor_feed, self.payment_feed):
            if feed is not None:
                feed.start(live_start)
        for hook in self.on_start:
            hook(live_start)
        sources = {c.name: self._source(c, live_start) for c in cams}
        self._live_axes(cams, sources)
        self.judge.reset()
        for c in cams:
            w = workers[c.name]
            w.reset()
            src = sources[c.name]
            # 처리 속도(장면/초): 녹화본은 fps ÷ stride. 실시간은 밀린 장면을 버리므로 카메라 fps 가 아니라 처리 속도 어림 (선반 지도 확정 창)
            rate = (min(src.fps, self.config.video.live_process_fps) if is_live_source(c.source) else src.fps / c.stride)
            w.resolve(src.width, src.height, rate)
            d = out / c.name
            logs[c.name] = {k: ObservationLog(d / f"{k}.jsonl") for k in ("identities", "take_candidates")}
            stats.frames[c.name] = 0
            print(f"입력 {c.name} ({c.role}): {c.source} ({src.width}x{src.height}, {src.fps:.1f}fps, "
                  f"{c.stride}장에 1장, 시차 {c.offset_ms:+.0f}ms)")
        detail_visits = (out / (self.detail_cam.name if self.detail_cam else "_") / "shelf_visits.jsonl")
        visit_file = detail_visits.open("w", encoding="utf-8") if self.detail is not None else None
        slot_file = (detail_visits.with_name("slot_changes.jsonl").open("w", encoding="utf-8")
                     if self.detail is not None else None)
        appearance_file = (out / "appearance.jsonl").open("w", encoding="utf-8")
        risk_log = ObservationLog(out / self.config.output.risk_name)
        pay_log = ObservationLog(out / self.config.output.payments_name)
        # 신원 뒤바뀜 확인 값(registry.recent_consistency) — 판정을 기록만으로 다시 할 때(dual_eval judge --identity-check) 같은 시점의 값을 쓰게
        (out / self.overview_cam.name).mkdir(parents=True, exist_ok=True)
        consistency_file = (out / self.overview_cam.name / "consistency.jsonl").open("w", encoding="utf-8")
        last_app: dict[tuple[str, int], float] = {}
        last_overview = None
        fusion = self.config.fusion
        product_files = {}
        if self.product_detector is not None:
            # 찾은 상품 상자도 남긴다 — 이 실행의 기록만으로 판정을 다시 돌릴 수 있게 (dual_eval judge 가 읽는 모양)
            for c in cams:
                (out / c.name).mkdir(parents=True, exist_ok=True)
                product_files[c.name] = (out / c.name / "product_items.jsonl").open("w", encoding="utf-8")

        def note_appearance(cam: str, worker: CameraWorker, pid: int, ms: float):
            if worker.registry is None or ms - last_app.get((cam, pid), -1e9) < 500.0:
                return
            vec = worker.registry.appearance(pid)
            if vec is None:
                return
            last_app[(cam, pid)] = ms
            appearance_file.write(json.dumps({"camera": cam, "person_id": pid, "ms": round(ms, 1),
                                              "vec": [round(float(x), 4) for x in vec]}) + "\n")

        try:
            merged = heapq.merge(*(iter(s) for s in sources.values()), key=lambda f: f.pts_ms)
            for frame in merged:
                cam = frame.camera_id
                worker = workers[cam]
                step = worker.step(frame)
                stats.frames[cam] += 1
                ids = step.identities or []
                logs[cam]["identities"].write_many(ids)
                logs[cam]["take_candidates"].write_many(step.takes)
                resolve = worker.registry.resolve if worker.registry is not None else None
                view_id = resolve
                appearance = worker.registry.appearance if worker.registry is not None else None
                for o in ids:
                    if o.person_id > 0:
                        note_appearance(cam, worker, resolve(o.person_id), frame.pts_ms)
                if self.detail is not None and cam == self.detail_cam.name:
                    visits = []
                    for visit, change in zip(step.visits, step.changes):
                        visits.append((visit, change.start_ms, change.end_ms))
                        visit_file.write(json.dumps(visit.to_dict() | {"start_ms": round(change.start_ms, 1),
                                                                         "end_ms": round(change.end_ms, 1)},
                                                    ensure_ascii=False) + "\n")
                    for sc in step.slot_changes:
                        slot_file.write(json.dumps(sc.to_dict(), ensure_ascii=False) + "\n")
                    products = self._products(frame, product_files) if fusion.item_tracks and fusion.item_tracks_detail else None
                    self.judge.detail_step(frame.pts_ms, ids, step.takes, visits, appearance, resolve,
                                           step.slot_changes, step.open_visits, products)
                    events = []
                else:
                    if self.sensor_feed is not None:
                        for s in self.sensor_feed.poll():
                            self.judge.add_sensor(s)
                            print(f"  [센서] {frame.pts_ms / 1000:6.1f}s  {s.slot} {s.delta_g:+.0f}개 (변화 시각 {s.at_ms / 1000:.1f}s)")
                    products = self._products(frame, product_files) if fusion.overview_count else None
                    events, records = self.judge.overview_step(frame, ids, worker.registry.merges,
                                                               appearance, resolve, products)
                    view_id = store_view(self.judge, resolve)   # 판정이 쓰는 손님 번호 (번호 맞바뀜을 되돌린 것까지)
                    for pid in sorted({resolve(o.person_id) for o in ids if o.person_id > 0}):
                        value = worker.registry.recent_consistency(pid)
                        if value is not None:
                            consistency_file.write(json.dumps({"frame": frame.index, "person_id": pid,
                                                               "value": round(float(value), 6)}) + "\n")
                    risk_log.write_many(events)
                    pay_log.write_many(records)
                    for a in self.judge.risk.new_actions:
                        if a.kind != "LOOK":
                            print(f"  [행동] {frame.pts_ms / 1000:6.1f}s  {a.describe()}")
                    for e in events:
                        self._report(e)
                        self._alert(e, frame)
                    last_overview = frame
                for hook in self.frame_hooks:
                    hook(cam, frame, step, products, events, view_id)
        except KeyboardInterrupt:
            # 실시간은 사람이 멈춘다 (Ctrl+C) — 여기까지의 기록을 닫고 아래 '영상 끝' 처리를 그대로 한다
            print("멈춤 — 여기까지의 기록을 정리합니다")
        finally:
            for f in product_files.values():
                f.close()
            for c in cams:
                for log in logs[c.name].values():
                    log.close()
            if visit_file is not None:
                visit_file.close()
                slot_file.close()
            appearance_file.close()
            consistency_file.close()

        # 영상 끝: 열린 손 뻗기를 닫고, 대기 중인 선반 사건을 넘기고, 출구 쪽에서 막 사라진 손님을 확정
        if self.detail is not None:
            rest = self.detail.flush()
            self.judge.detail_step(float("inf"), [], rest, [])
        rest = self.overview.flush()
        if last_overview is not None:
            if rest:
                self.judge.risk.add_late_takes(rest, last_overview.pts_ms)
            resolve = self.overview.registry.resolve if self.overview.registry is not None else None
            for e in self.judge.finish(last_overview, resolve):
                self._report(e)
                self._alert(e, last_overview)
                risk_log.write_many([e])
        risk_log.close()
        pay_log.close()
        with ObservationLog(out / "cross_view_links.jsonl") as f:
            f.write_many(self.judge.linker.links)
        # 전체 카메라 번호 맞바뀜을 되돌린 기록 (fusion.swap_repair). 없어도 빈 파일 — 이전 실행의 것이 남지 않게.
        # 위 짝 기록의 전체 카메라 번호는 되돌려 읽은 뒤의 매장 신원이다.
        (out / "overview_swaps.jsonl").write_text(
            "".join(json.dumps(s, ensure_ascii=False) + "\n" for s in self.judge.swaps), encoding="utf-8")
        with ObservationLog(out / "shelf_events.jsonl") as f:
            f.write_many(self.judge.fuser.records)
        with ObservationLog(out / self.config.output.actions_name) as f:
            f.write_many(self.judge.risk.all_actions())
        for c in cams:
            reg = workers[c.name].registry
            if reg is not None:
                # 합침이 없어도 빈 파일을 쓴다 — 같은 폴더에 다시 돌렸을 때 이전 실행의 합침이 남지 않게
                (out / c.name / "identity_merges.jsonl").write_text(
                    "".join(json.dumps(m, ensure_ascii=False) + "\n" for m in reg.merges), encoding="utf-8")
        stats.elapsed_sec = time.perf_counter() - started
        stats.events = list(self.judge.events)
        stats.links = len(self.judge.linker.links)
        stats.summary_lines.append(self.judge.risk.summary())
        if self.judge.unowned_takes:
            stats.summary_lines.append(f"주인을 못 정한 손 접촉 : {self.judge.unowned_takes}건")
        if self.sensor_feed is not None:
            stats.summary_lines.append(f"받은 센서 기록   : {self.sensor_feed.seen}건")
        if self.payment_feed is not None:
            stats.summary_lines.append(f"받은 결제 기록   : {len(self.payment_feed)}건")
        if self.alert_sink is not None:
            stats.summary_lines.append(self.alert_sink.close())
        return stats

    def _products(self, frame, files: dict) -> list | None:
        """이 장면의 상품 상자 [[종류, x1, y1, x2, y2, 점수], …] — scripts/products/product_overview_items.row 와 같은 반올림."""
        if self.product_detector is None:
            return None
        items = [[d.class_name, *(round(float(v), 1) for v in d.bbox), round(float(d.score), 3)]
                 for d in self.product_detector.detect(frame)]
        f = files.get(frame.camera_id)
        if f is not None:
            f.write(json.dumps({"frame": frame.index, "items": items}, ensure_ascii=False) + "\n")
        return items

    def _alert(self, event, frame) -> None:
        if self.alert_sink is not None:
            # 가진 물건의 종류별 개수를 경보에 실어 보낸다 (앱의 사건 상세) — 판정 기록(RiskEvent)은 그대로다
            self.alert_sink.send(event, getattr(frame, "image", None),
                                 kinds=self.judge.risk.book.kinds_of(event.person_id))

    @staticmethod
    def _report(event) -> None:
        mark = {RiskLevel.HIGH_RISK: "!!", RiskLevel.REVIEW: "??", RiskLevel.WARNING: "!?"}.get(event.level, "ok")
        print(f"  [{mark}] {event.time_sec:7.2f}s  손님 {event.person_id}  {event.level.value}  {event.reason}")


LIVE_PRODUCT_IMGSZ, LIVE_PRODUCT_CONF = 1280, 0.1
"""실시간에 찾는 상품 상자의 탐지 설정 — 녹화본 기록을 만들 때와 같게 (scripts/products/product_overview_items.py 의 --imgsz · --conf 기본값)."""


def build_multicam(config: AppConfig, out_dir: str | Path, *, build_detector, build_tracker, build_embedder,
                   build_item_detector, IdentityRegistry, InteractionDetector, ShelfWatcher, RiskEngine,
                   PaymentFeed, live_products: bool = False, sensor_feed=None, payment_feed=None,
                   alert_sink=None) -> MultiCameraPipeline:
    """config.cameras 로 카메라 2대 파이프라인을 조립한다 (모델 생성 함수는 run_tracking 이 넘겨준다).

    live_products: 두 카메라의 모든 장면에서 상품 모델(shelves.model_path)을 돌려 판정에 넘긴다 (fusion.overview_count 일 때).
    sensor_feed · payment_feed: 서버 기록을 들어오는 대로 (src/inputs/live_feeds). payment_feed 를 주면 risk.payments 파일 대신 쓴다.
    alert_sink: 판정을 경보 서버로."""
    from .detectors.masked import MaskedDetector

    overview_cam = next((c for c in config.cameras if c.role == "overview"), None)
    detail_cam = next((c for c in config.cameras if c.role == "detail"), None)
    if overview_cam is None or not overview_cam.zones:
        raise SystemExit("cameras 에 role: overview (전체 카메라) 와 그 바닥 지도(zones: floor.yaml)가 필요합니다")
    floor = FloorMap.load(overview_cam.zones)
    floor.foot_mode, floor.ankle_conf = config.zones.foot_point, config.zones.ankle_conf
    floor_raw = yaml.safe_load(Path(overview_cam.zones).read_text(encoding="utf-8")) or {}
    embedder = build_embedder(config.tracker.reid)

    def registry(cam: CameraConfig):
        # 카메라마다 화각이 달라 신원 계층 값 일부(예: 늘 잘리는 변)를 따로 준다
        ident = replace(config.identity, **{k: tuple(v) if isinstance(v, list) else v for k, v in cam.identity.items()})
        return IdentityRegistry(ident, embedder, imgsz=config.detector.imgsz)

    # 전체 카메라: 사람 상자와 바닥 구역. '선반 앞 머묾' 감지기는 안 단다 (임시 근거라 지웠다 — 후속 58)
    floor_zones = FloorZoneMap(floor)
    ocfg = deepcopy(config.detector)
    if overview_cam.detector == "yolo-pose":
        # 위에서 보면 팔 뻗기가 잘 보인다 — 손목으로 '전체 카메라 팔 뻗기'(fusion.overview_reach_seconds)
        ocfg.name, ocfg.model_path = "yolo-pose", "yolov8n-pose.pt"
    ov_detector = build_detector(ocfg)
    ignore = [tuple(map(float, r)) for r in floor_raw.get("ignore_image") or []]
    if ignore:
        ov_detector = MaskedDetector(ov_detector, ignore)
    ov_registry = registry(overview_cam)
    inside = set(config.risk.inside_zones)
    if inside and hasattr(ov_registry, "set_promote_check"):
        # 임시 신원은 발이 매장 안 바닥(선반 앞·계산대·통로)에 있어야 정식이 된다 — 손님 조건(C-20)과 같은 기준
        ov_registry.set_promote_check(lambda bbox: any(h.zone in inside for h in floor_zones.evaluate(bbox)))
    overview = CameraWorker(overview_cam.name, ov_detector, build_tracker(config.tracker), ov_registry, floor_zones)

    detail = None
    setup = None
    if detail_cam is not None and detail_cam.zones:
        setup = DetailSetup.load(detail_cam.zones)
        dcfg = deepcopy(config.detector)
        if detail_cam.detector == "yolo-pose":
            dcfg.name, dcfg.model_path = "yolo-pose", "yolov8n-pose.pt"
        icfg = config.detail_interaction or deepcopy(config.interaction)
        scfg = ShelfConfig(**{**config.shelves.__dict__, "areas": setup.shelves})
        shelves = ShelfWatcher(scfg, build_item_detector(scfg.model_path, scfg.imgsz, scfg.conf,
                                                         config.detector.device, scfg.ignore),
                               slots=[(z.name, z.polygon) for z in setup.zone_map.zones]) if setup.shelves else None
        detail = CameraWorker(detail_cam.name, build_detector(dcfg), build_tracker(config.tracker), registry(detail_cam),
                              setup.zone_map, InteractionDetector(icfg, setup.zone_map), shelves)

    payments = payment_feed if payment_feed is not None else (
        PaymentFeed.load(config.risk.payments) if config.risk.payments else PaymentFeed.empty())
    risk = RiskEngine(config.risk, floor_zones, payments, consistency=ov_registry.recent_consistency)
    sensors = load_sensor_events(config.fusion.sensor_path) if config.fusion.sensor_path else []

    def probe(cam):
        return probe_source(cam.source)

    ov_fps, ov_size = probe(overview_cam)
    floor_zones.resolve(*ov_size)
    if detail_cam is not None:
        d_fps, d_size = probe(detail_cam)
    else:
        d_fps, d_size = 30.0, (1920, 1080)
    judge = DualJudge(config.fusion, risk, floor, setup.band_map if setup else (1.0, 0.0),
                      TimeAxis(d_fps, detail_cam.offset_ms if detail_cam else 0.0), TimeAxis(ov_fps, overview_cam.offset_ms),
                      d_size[0], ov_size, setup.slot_shelf if setup else {}, sensors, shelf_image_zones(floor_raw),
                      detail_floor=setup.floor if setup else None, detail_height=d_size[1])
    pipe = MultiCameraPipeline(config, overview, detail, overview_cam, detail_cam, judge, out_dir)
    if live_products and config.fusion.overview_count:
        pipe.product_detector = build_item_detector(config.shelves.model_path, LIVE_PRODUCT_IMGSZ, LIVE_PRODUCT_CONF,
                                                    config.detector.device, [])
    if sensor_feed is not None:
        pipe.sensor_feed = sensor_feed
        judge.expect_sensors()
    pipe.payment_feed, pipe.alert_sink = payment_feed, alert_sink
    return pipe
