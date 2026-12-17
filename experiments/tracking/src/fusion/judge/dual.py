"""카메라 2대의 관찰을 합쳐 손님 장부·위험 판정(⑤⑥)에 넘긴다 — 실시간 파이프라인과 기록 재실행이 같이 쓴다.

    선반 카메라 장면  → detail_step   : 사람 위치(띠 축)·외형을 교차 화면 연결에, 손 접촉·선반 방문은 대기열에
    전체 카메라 장면  → overview_step : 바닥 위치를 연결에, 짝을 갱신하고, 대기열에서 주인이 정해진 사건을 꺼내
                                        전체 카메라 손님의 기록으로 위험 판정에 넣는다

판단(⑤⑥)은 전체 카메라의 장면 시계로 돈다. 선반 카메라의 사건은 짝이 그 시간을 덮을 때까지(조각 2개) 기다렸다 넘긴다.
영상·모델 라이브러리를 모른다 — 저장된 기록만으로 다시 돌릴 수 있다 (scripts/dual_eval.py judge).

매장 신원은 전체 카메라의 화면 신원 그대로다. 단 전체 카메라가 두 사람의 번호를 뒤바꿔 붙인 것을 선반 카메라로 알아챘을 때
(fusion.swap_repair)는 그때부터 두 번호를 서로 바꿔 읽는다 — 짝·손님 장부·판정에는 바꿔 읽은 번호(매장 신원)가 들어간다.

두 카메라 모두 '두 사람을 헷갈린 구간'(상자 겹침 · 합쳐짐)을 적는다 (confusion.ConfusionWatch). 전체 카메라가 헷갈린 구간은
선반 카메라로 정한다 (fusion.swap_since_confusion): 맞바뀜을 되돌릴 때 전체 카메라가 본 것은 번호가 바뀐 때부터 바꿔 읽고,
헷갈린 장면에서 본 '손에 든 상품'은 따로 둔다 (후속 68).
합쳐졌던 사람의 상자가 다시 생긴 순간에는 선반 카메라의 앞뒤 순서로 번호가 바뀌었는지 바로 묻는다 (fusion.swap_ask_detail, 후속 69).

이 클래스의 코드는 일별로 파일이 갈려 있다. 상태는 모두 DualJudge 한 객체에 있고, 파일마다 맨 위에 제 상태와 다른 부분에서
가져다 쓰는 것을 적어 두었다.

    dual.py          조립 (__init__) · 장면마다 부르는 차례 (detail_step · overview_step · finish) · 매장 카메라 팔 뻗기
    link_points.py   두 화면 짝에 넘길 발 자리 · 띠 위치 · 짝 후보
    swaps.py         매장 카메라의 뒤바뀐 번호 되돌리기
    release.py       손 접촉 · 선반 방문을 기다렸다 넘기기
    held.py          카메라가 손에 든 것을 본 순간 먼저 세기
    sensed.py        센서 기록이 온 순간 먼저 세기
    lane_kinds.py    그 자리의 상품이 아닌 것이 놓였나 (기록만)
    handover.py      손님끼리 건넨 것

글에서 전체 카메라 = 매장 카메라 (angle1), 선반 카메라 = 진열대 카메라 (angle0) — 같은 카메라를 두 이름으로 적어 왔다.

overview_step 의 차례 (바꾸면 판정이 달라진다): 상품 개수 → 사람 자리 · 짝 표본 → 헷갈린 구간 → 뒤바뀐 번호 묻기 →
든 사람 · 든 것 먼저 세기 → 센서 먼저 세기 → 짝 갱신 → 뒤바뀐 번호 되돌리기 → 때가 된 손 접촉 · 방문 넘기기 →
넘긴 방문이 덮는 든 것 · 센서 줄 지우기 → 손님 장부 · 위험 판정.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Callable

import numpy as np

from ...core.config import FusionConfig, InteractionConfig
from ...core.types import Frame, IdentityObservation, RiskEvent, TakeCandidate
from ...interaction.detector import InteractionDetector
from ...risk.customers import ShelfVisit
from ...zones.floor import FloorMap
from ...zones.zone_map import ZoneMap
from ..cross_view import CrossViewLinker
from ..hand_pass import PassWatch
from ..item_tracks import ItemTracker
from ..overview_count import HolderTracker, OverviewCounter
from ..shelf_events import SensorEvent, ShelfEventFuser, TimeAxis
from ..shelf_kinds import ShelfKindWatch
from .handover import Handovers
from .held import HeldItems
from .lane_kinds import LaneKinds
from .link_points import LinkPoints
from .release import ReleaseQueue
from .sensed import SensorFirst
from .swaps import SwapRepair


class DualJudge(LinkPoints, SwapRepair, ReleaseQueue, HeldItems, SensorFirst, LaneKinds, Handovers):
    def __init__(
        self,
        config: FusionConfig,
        risk,
        floor: FloorMap,
        band_map: tuple[float, float],
        detail_axis: TimeAxis,
        overview_axis: TimeAxis,
        detail_width: int,
        overview_size: tuple[int, int],
        slot_shelf: dict[str, str] | None = None,
        sensors: list[SensorEvent] | None = None,
        shelf_image: ZoneMap | None = None,
        detail_point=None,
        detail_floor: FloorMap | None = None,
        detail_height: int | None = None,
    ) -> None:
        self.config = config
        self.risk = risk
        self.floor = floor
        self.band_map = band_map
        """선반 카메라 사람 상자 가운데 x(화면 비율) → 띠 위치: band = a·x + b. 정상 영상으로 맞춘다."""
        self.detail_width = detail_width
        self.detail_point = detail_point
        """선반 카메라 사람 상자 → band_map 입력 x (화면 비율). 없으면 상자 가운데 x ÷ 화면 폭 (2차). 3차는 카메라 움직임을 되돌린 좌표."""
        self.detail_floor = detail_floor
        """선반 카메라 바닥 지도 (전체 카메라와 같은 바닥 좌표). 있으면 선반 카메라 사람의 발도 바닥 cm 로 연결에 넘긴다 (3차)."""
        self.detail_height = detail_height or round(detail_width * 9 / 16)
        self.overview_size = overview_size
        self.linker = CrossViewLinker(config)
        self.counter = (OverviewCounter(score=config.overview_count_score, edge_ms=config.event_tolerance_seconds * 1000.0,
                                        late_ms=config.overview_count_wait_seconds * 1000.0)
                        if config.overview_count else None)
        """전체 카메라 상품 개수 (fusion.overview_count). overview_step 에 상품 탐지 결과(products)가 들어와야 센다."""
        self.holders = (HolderTracker(min_frames=config.overview_owner_frames, score=config.overview_count_score)
                        if config.overview_owner and self.counter is not None else None)
        """전체 카메라에서 상품을 든 사람 (fusion.overview_owner). 주인을 못 정한 방문의 주인을 여기서 묻는다."""
        self.items = (ItemTracker(min_frames=config.overview_owner_frames, score=config.overview_count_score)
                      if config.item_tracks and config.overview_instant and self.holders is not None else None)
        """전체 카메라의 상품 상자를 물건 단위로 따라간 것 (fusion.item_tracks). 손에 든 것을 바로 셀 때 이것으로 센다."""
        self.items_detail = (ItemTracker(min_frames=config.overview_owner_frames, score=config.overview_count_score)
                             if config.item_tracks_detail and self.items is not None else None)
        """선반 카메라의 상품 상자를 물건 단위로 따라간 것 (fusion.item_tracks_detail). 신원은 선반 카메라 화면의 것 — 셀 때 손님으로 잇는다."""
        self.detail_region = OverviewCounter(score=config.overview_count_score) if self.items_detail is not None else None
        """선반 카메라 화면의 선반 자리 — 전체 카메라와 같은 방법 (처음 1초에 본 상품 상자를 감싼 네모) 으로 잡는다."""
        self.kinds = (ShelfKindWatch(config.shelf_kind_hold_seconds, config.overview_count_score)
                      if config.shelf_kind_check else None)
        """선반 물품 종류 검사 (fusion.shelf_kind_check). detail_step 에 선반 카메라의 모든 장면 상품 상자(products)가 들어와야 돈다."""
        self.fuser = ShelfEventFuser(config, self.linker, detail_axis, overview_axis, slot_shelf, sensors, self.counter,
                                     self.holders)
        self.visit_delay_ms = self.VISIT_DELAY_MS
        """선반 방문을 끝난 뒤 이만큼 기다렸다 넘긴다. 센서가 늦게 적는 매장(fusion.sensor_lag_seconds)은 그 기록이 올 때까지 더 기다린다."""
        if sensors and config.sensor_lag_seconds > 0:
            self.visit_delay_ms = max(self.VISIT_DELAY_MS,
                                      (config.event_tolerance_seconds + config.sensor_lag_seconds) * 1000.0)
        self.fuser.hold_wait_ms = self.visit_delay_ms
        if config.sensor_instant:
            self.fuser.locked = self._locked   # 꺼낸 순간에 확실히 정한 주인은 방문 끝에 다시 정하지 않는다 (후속 103)
            self.fuser.put_by = self._put_owners   # 놓은 것은 그 순간 정한 손님의 몫에 적는다 (후속 104)
        if self.holders is not None and getattr(risk, "book", None) is not None:
            self.holders.resolve = risk.book.resolve   # 든 뒤에 합쳐진 신원은 한 사람으로
        if self.holders is not None and config.swap_since_confusion:
            self.holders.confused = lambda pid, ms: bool(self.watch["overview"].touching(pid, ms, ms))
        if self.items is not None:
            self.items.confused = self.holders.confused
            if getattr(risk, "book", None) is not None:
                self.items.resolve = risk.book.resolve
        if self.items_detail is not None and config.swap_since_confusion:
            self.items_detail.confused = lambda pid, ms: bool(self.watch["detail"].touching(pid, ms, ms))
        self.handover_on = bool(config.handover and self.holders is not None and getattr(risk, "book", None) is not None)
        if self.handover_on:
            risk.before_judge = self._hand_overs   # 이번 장면의 방문 · 결제를 장부에 넣은 뒤, 판정하기 전에
        self.passes = {"overview": PassWatch(), "detail": PassWatch()} if self.handover_on else {}
        """카메라마다 '손에서 손으로 넘어가는 순간'을 본다 (src/fusion/hand_pass.py, 후속 98). 건넴은 **선반 카메라**가 넘김을 봤을 때
        인정한다 (사용자 결정 2026-12-08, 후속 100). 매장 카메라가 본 것은 기록만 한다 (pass_checks)."""
        self.shelf_image = shelf_image
        self.reach = None
        """전체 카메라 팔 뻗기 (손목이 화면의 선반 영역 안). 손목 기록만 있으면 되므로 기록 재실행에서도 같이 돈다."""
        if config.overview_reach_seconds > 0 and shelf_image:
            shelf_image.resolve(*overview_size)
            self.reach = InteractionDetector(
                InteractionConfig(signal="hand", min_seconds=config.overview_reach_seconds,
                                  hand_conf=config.overview_reach_conf), shelf_image)
        if getattr(risk, "consistency", None) is not None:
            # 신원 확인 값은 화면 신원으로 재 둔 것이다 — 손님 장부가 매장 신원으로 물으면 화면 신원으로 바꿔 묻는다
            check = risk.consistency
            risk.consistency = lambda pid: check(self.screen_id(pid))
        self.reset()

    def reset(self) -> None:
        self.linker.reset()
        self.fuser.reset()
        if self.counter is not None:
            self.counter.reset()
        if self.holders is not None:
            self.holders.reset()
        if self.items is not None:
            self.items.reset()
        if self.items_detail is not None:
            self.items_detail.reset()
            self.detail_region.reset()
        self.risk.reset()
        if self.reach is not None:
            self.reach.reset()
        self.events: list[RiskEvent] = []
        self._reset_swaps()
        self._reset_release()
        self._reset_held()
        self._reset_sensed()
        self._reset_lane_kinds()
        self._reset_handover()

    def detail_step(
        self,
        pts_ms: float,
        identities: list[IdentityObservation],
        takes: list[TakeCandidate],
        visits: list[tuple[ShelfVisit, float, float]],
        appearance: Callable[[int], np.ndarray | None] | None = None,
        resolve: Callable[[int], int] | None = None,
        slot_changes: list | None = None,
        open_visits: list[tuple[float, str]] | None = None,
        products: list | None = None,
    ) -> None:
        """open_visits = 지금 선반이 가려져 아직 안 끝난 방문 (시작 ms — 공통 시각, 선반 이름). None 이면 모름 (안 붙든다).
        products = 이 장면에서 찾은 상품 상자 [[종류, x1, y1, x2, y2, 점수], …] (fusion.item_tracks_detail 일 때만 쓴다)."""
        self._open_visits = list(open_visits or [])
        for sc in slot_changes or []:
            self.fuser.note_slot_change(sc)
        boxes = {}
        for obs in identities:
            if obs.person_id <= 0:
                continue
            pid = resolve(obs.person_id) if resolve else obs.person_id
            floor, ray = (self.floor_point(self.detail_floor, obs.bbox, getattr(obs, "keypoints", None),
                                           self.detail_width, self.detail_height)
                          if self.detail_floor is not None else (None, None))
            self.linker.observe("detail", pid, pts_ms, self.detail_band(obs.bbox),
                                appearance(pid) if appearance else None, floor, ray)
            boxes[pid] = obs.bbox
            self._shelf_checkout(pid, pts_ms, obs)
        self._note_boxes("detail", pts_ms, boxes)
        if self.kinds is not None and products is not None:
            # 선반 자리(처음 1초의 상품 상자를 감싼 네모)를 쓰는 실행이면 그 안의 상자만 본다 — 아직 못 잡았으면 기다린다
            region = self.detail_region.region if self.detail_region is not None else None
            if self.detail_region is None or region is not None:
                for e in self.kinds.update(pts_ms, products, bool(self._open_visits), region):
                    self._kind_event(e)
        if self.items_detail is not None and products is not None:
            hands = [(resolve(o.person_id) if resolve else o.person_id, o.bbox, getattr(o, "keypoints", None))
                     for o in identities if o.person_id > 0]
            self.detail_region.update(pts_ms, products, [bbox for _, bbox, _ in hands])
            if resolve is not None:
                self.items_detail.resolve = resolve   # 든 뒤에 합쳐진 화면 신원은 한 사람으로
            self.items_detail.update(pts_ms, products, hands, self.detail_region.region, self.detail_region.places)
            self._item_wait += self.items_detail.fresh()
            if self.passes:   # 이 카메라가 본 넘기는 순간 (사람은 이 화면의 신원 그대로 — 손님에게는 건넴을 따질 때 잇는다)
                self.passes["detail"].update(pts_ms, products, hands, self.detail_region.region, self.detail_region.places)
        for t in takes:
            pid = resolve(t.person_id) if resolve and t.person_id > 0 else t.person_id
            self._pending_takes.append((self.fuser.detail_axis.to_ms(t.end_frame), replace(t, person_id=pid)))
        for visit, start_ms, end_ms in visits:
            self._pending_visits.append((end_ms, visit, start_ms, end_ms))

    def overview_step(
        self,
        frame: Frame,
        identities: list[IdentityObservation],
        merges: list[dict],
        appearance: Callable[[int], np.ndarray | None] | None = None,
        resolve: Callable[[int], int] | None = None,
        products: list | None = None,
    ):
        """products = 이 장면에서 찾은 상품 상자 [[종류, x1, y1, x2, y2, 점수], …] (fusion.overview_count 일 때만 쓴다).

        전체 카메라의 '선반 앞 머묾'(선반 구역에 느리게 3초)은 여기 들어오지 않는다 — 상품 · 관절 인식 전의 임시 근거라 지웠다 (후속 58).
        이 카메라가 판정에 넣는 것: 사람의 위치 · 팔 뻗기(주인 근거) · 상품 개수 · 상품을 든 사람."""
        w, h = self.overview_size
        if self.counter is not None and products is not None:
            self.counter.update(frame.pts_ms, products, [o.bbox for o in identities])
        boxes = {}
        hands = []
        for obs in identities:
            if obs.person_id <= 0:
                continue
            screen = resolve(obs.person_id) if resolve else obs.person_id
            pid = self._store.get(screen, screen)   # 매장 신원 — 번호 맞바뀜을 되돌린 신원만 화면 신원과 다르다
            boxes[pid] = obs.bbox
            hands.append((pid, obs.bbox, getattr(obs, "keypoints", None)))
            point = self.floor.foot_on_floor(obs.bbox, w, h)
            band = self.floor.band_position(point)   # 띠는 band_map 을 맞춘 상자 기준 그대로
            foot = self.floor.foot_on_floor(obs.bbox, w, h, obs.keypoints) if self.floor.foot_mode != "bbox" else point
            in_band = any(z.name == self.config.shelf_zone for z in self.floor.zones_at(foot))
            if band is not None and not (-0.3 <= band <= 1.3):
                band = None
            floor_cm, ray = (self.floor_point(self.floor, obs.bbox, getattr(obs, "keypoints", None), w, h)
                             if self.config.position_mode == "floor" else (None, None))
            # 짝 후보 표시만 다르다 — 표본은 그대로 넣고, 선반 앞에 누가 있었나(note_band)·손님 장부·위험 판정도 그대로 본다
            candidate = not self.config.link_customers_only or self._link_candidate(pid, obs, w, h)
            self.linker.observe("overview", pid, frame.pts_ms, band, appearance(screen) if appearance else None, floor_cm, ray,
                                candidate)
            if in_band:
                self.fuser.note_band(frame.pts_ms, pid)
        self._note_boxes("overview", frame.pts_ms, boxes)   # 든 사람을 적기 전에 — 이 장면이 헷갈린 장면인지 먼저 안다
        if self.handover_on:
            self._note_touch(frame.pts_ms, boxes)
        if self.config.swap_ask_detail:
            flip = self._ask_detail(frame.pts_ms)
            if flip:   # 이 장면의 자리 표본 · 선반 앞 기록은 _read_swapped 가 고쳤다 — 아직 안 넘긴 손 자리만 여기서 고친다
                hands = [(flip.get(pid, pid), bbox, kp) for pid, bbox, kp in hands]
        if self.holders is not None and products is not None:
            self.holders.update(frame.pts_ms, products, hands, self.counter.region)
            if self.passes:
                self.passes["overview"].update(frame.pts_ms, products, hands, self.counter.region, self.counter.places)
            if self.items is not None:
                self.items.update(frame.pts_ms, products, hands, self.counter.region, self.counter.places)
            if self.config.overview_instant:
                self._count_held(frame)
        if self.config.sensor_instant:
            self._count_sensed(frame)
        self.linker.update(frame.pts_ms)
        if self.config.swap_repair and self.linker.closed != self._closed_seen:
            self._closed_seen = self.linker.closed
            self._repair_swaps(frame.pts_ms)
        reach_takes = (self._reach_takes(self.reach.update(frame, self._standing(identities)), resolve)
                       if self.reach else [])
        # 손 접촉도 방문과 같이 기다렸다 넘긴다 — 그 시간을 덮는 짝 기록이 쌓인 뒤에 주인을 정해야
        # 손 접촉과 방문이 같은 손님으로 해석된다 (2차 C1: 일찍 정하면 손 접촉과 방문의 주인이 갈렸다)
        delay = self.config.release_delay_seconds * 1000.0
        fused_takes, fused_visits = self._release(frame.pts_ms - delay, frame.pts_ms - self.visit_delay_ms)
        self._settle_held()
        fused_visits += self._sensor_only(frame.pts_ms, self._sensor_hold())
        self._settle_sensed()
        if not self.config.overview_reach_takes:
            reach_takes = []   # 주인 정하기 근거로만 (note_reach 는 위에서 이미 적음)
        merges = self._note_merges(merges)
        if self._store:
            # 손님 장부에는 매장 신원으로 (팔 뻗기 감지기는 위에서 화면 신원 그대로 봤다 — 그쪽은 _reach_takes 가 바꾼다)
            identities = [self._renamed(o, resolve) for o in identities]
        events, records = self.risk.update(frame, identities, reach_takes + fused_takes, merges, fused_visits)
        self.events.extend(events)
        return events, records

    def finish(self, frame: Frame, resolve: Callable[[int], int] | None = None) -> list[RiskEvent]:
        reach_takes = self._reach_takes(self.reach.flush(), resolve) if self.reach else []
        fused_takes, fused_visits = self._release(float("inf"), float("inf"))
        self._settle_held()
        if self.config.overview_reach_takes:
            fused_takes = reach_takes + fused_takes
        fused_visits += self._sensor_only(float("inf"))
        self._settle_sensed()
        if fused_takes or fused_visits:
            events, _ = self.risk.update(frame, [], fused_takes, [], fused_visits)
            self.events.extend(events)
        if self.handover_on:
            self._hand_overs(frame)   # 남은 방문을 모두 넘긴 뒤의 장부로 한 번 더
        done = self.risk.finish(frame, self.overview_size)
        self.events.extend(done)
        return done

    def _standing(self, identities: list[IdentityObservation]) -> list[IdentityObservation]:
        """발(상자 아래 가운데)이 화면의 선반 영역 밖인 사람만 — 선반 위 상품 포장의 사람 그림에 관절이 잡힌
        가짜 사람을 뺀다 (2차 N8-2 18.5초: 사람이 없는데 선반 안에 손목 둘)."""
        from ...zones.geometry import contains_point

        polys = [self.shelf_image.polygon_of(z.name) for z in self.shelf_image.zones]
        out = []
        for o in identities:
            fx, fy = (o.bbox[0] + o.bbox[2]) / 2.0, o.bbox[3]
            if not any(p and contains_point(p, fx, fy) for p in polys):
                out.append(o)
        return out

    def _reach_takes(self, reaches: list[TakeCandidate], resolve) -> list[TakeCandidate]:
        """전체 카메라 팔 뻗기 → 주인 정하기 근거로 적는다. overview_reach_takes 면 그 손님의 손 뻗기로도 넘긴다."""
        out = []
        axis = self.fuser.overview_axis
        for t in reaches:
            pid = self.store_id(resolve(t.person_id) if resolve else t.person_id)
            self.fuser.note_reach(axis.to_ms(t.start_frame), axis.to_ms(t.end_frame), pid)
            out.append(replace(t, person_id=pid, zone=self.config.shelf_zone))
        return out
