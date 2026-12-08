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
"""

from __future__ import annotations

from collections import Counter, deque
from dataclasses import replace
from typing import Callable

import numpy as np

from ..core.config import FusionConfig, InteractionConfig
from ..core.types import Frame, IdentityObservation, RiskEvent, TakeCandidate, ZoneType
from ..interaction.detector import InteractionDetector
from ..risk.customers import UNKNOWN_KIND, HeldItem, ShelfVisit
from ..zones.floor import FloorMap, foot_pixel
from ..zones.zone_map import ZoneMap
from .cross_view import CrossViewLinker
from .hand_pass import PassWatch
from .confusion import ConfusionWatch
from .item_tracks import SAME_MOMENT_MS, ItemEvent, ItemTracker
from .overview_count import HOLD_WITHIN_MS, HolderTracker, OverviewCounter
from .shelf_events import SensorEvent, ShelfEventFuser, TimeAxis
from .shelf_kinds import ShelfKindWatch

SENSOR_COUNTS = "센서가 세는 종류 — 센서 기록을 따름"
"""카메라가 손에서 본 물건을 안 센 까닭: 그 종류는 센서가 이 방문에서 이미 세고 있다 (fusion.sensor_instant)."""


class DualJudge:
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
        self._item_rows: dict[tuple[str, int], dict] = {}
        """(카메라, 그 카메라의 물건 번호) → 장부의 든 것 한 줄. 두 카메라가 본 같은 물건은 같은 줄을 가리킨다."""
        self._item_wait: list[ItemEvent] = []
        """선반 카메라가 본 물건의 일 가운데 아직 손님에게 못 이은 것 (두 화면 짝이 생기기를 기다린다)."""
        self._covered: list[tuple[float, float, float]] = []
        """이미 넘긴 선반 방문이 덮는 시간 (시작, 끝, 방문이 끝난 때) — 그 사이에 처음 본 든 것이 뒤늦게 오면 세지 않는다."""
        self.risk.reset()
        if self.reach is not None:
            self.reach.reset()
        self._pending_takes: list[tuple[float, TakeCandidate]] = []
        self._pending_visits: list[tuple[float, ShelfVisit, float, float]] = []
        self.held: list[dict] = []
        """손에 든 것을 본 기록 (fusion.overview_instant): pid · name · seen_ms(처음 본 때) · ms(확정한 때) · counted(셌나) ·
        why(안 셌으면 까닭) · until_ms(이것을 대신한 선반 방문이 끝난 때 — 아직 안 바뀌었으면 None).
        물건 단위로 센 줄(fusion.item_tracks)에는 item(장부의 물건 번호) · cam(본 카메라: overview · detail · both) ·
        holding(지금 그 물건을 든 것으로 보는 카메라들) · left(놓았다고 봤지만 장부에는 남은 카메라 → 그때 ms) ·
        end("놓음" = 선반에 도로 놓아 끝남)가 더 있다."""
        self._sensed: dict[int, list[dict]] = {}
        """센서 기록 번호 → 그 기록으로 먼저 센 줄들 (self.held 안의 cam = "sensor" 줄, 개수만큼). 본 기록은 빈 목록이라도 들어 있다
        (fusion.sensor_instant). 줄: count(+1 꺼냄 · −1 되돌림) · sensor((기록 번호, 몇째)) · lane · how(주인을 정한 근거) ·
        counted(주인을 정해 장부에 넣었나 — 못 정했으면 pid = −1, why = 까닭)."""
        self._sensor_end: dict[int, float] = {}
        if self.kinds is not None:
            self.kinds.reset()
        self.kind_finds: list[dict] = []
        """그 자리의 상품이 아닌 것이 놓였다고 본 것의 기록 (fusion.lane_kind_check · shelf_kind_check) — **기록만 한다**, 알림을 내거나
        손님의 판정을 바꾸지 않는다 (사용자 결정 2026-12-07, 후속 97 덧붙임). ms(본 때) · lane · kind(그 자리의 상품) ·
        seen(카메라가 본 종류, 못 봤으면 None) · pid(그 방문의 손님, 모르면 -1) · pids(그 사이 선반 앞에 있던 손님들) ·
        what(wrong · restored) · why(근거)."""
        """센서 기록 번호 → 그 기록을 묶어 간 선반 방문이 끝난 때 (ms)."""
        self._settled: list[tuple[float, float]] = []
        self._put_back: list[tuple[float, float]] = []
        """방금 넘긴 방문 가운데 돌려놓음을 확인한 것 (시작 · 끝 ms) — 그 시간에 카메라가 본 '놓음'은 진짜다."""
        self._waiting: list[tuple[float, float, str]] = []
        self._open_visits: list[tuple[float, str]] = []
        """선반 카메라가 알려 준, 아직 안 끝난 방문 (시작 ms — 공통 시각, 선반). fusion.sensor_hold_visits 가 그 사이의 센서 기록을 붙든다."""
        """넘길 때가 됐는데 전체 카메라 개수를 기다리느라 붙들고 있는 방문 (시작 ms, 끝 ms, 선반) — fusion.overview_count 일 때만 생긴다."""
        self.events: list[RiskEvent] = []
        self.unowned_takes = 0
        self._store: dict[int, int] = {}
        """전체 카메라 화면 신원 → 매장 신원. 번호 맞바뀜을 되돌린 신원만 들어 있다 (fusion.swap_repair). 없는 신원은 화면 신원 그대로."""
        self.swaps: list[dict] = []
        """되돌린 번호 맞바뀜: ms(이때부터 바꿔 읽음) · screen(화면 신원 둘) · store(그 둘이 그 전까지 가리키던 매장 신원) · 근거."""
        self._merges: list[dict] = []
        """손님 장부에 넘긴 합침 기록 (매장 신원으로 바꿔 적은 것). 받은 합침 기록과 길이가 같다."""
        self._boxes: dict[str, deque] = {"detail": deque(), "overview": deque()}
        """최근 장면의 사람 상자 (ms, {신원: 상자}) — 번호 맞바뀜 확인에 쓴다."""
        self._closed_seen = 0
        self.watch = {view: ConfusionWatch(limit=self.config.swap_overlap) for view in ("detail", "overview")}
        """카메라마다 두 사람을 헷갈린 구간 (겹침 · 합쳐짐). 번호 맞바뀜을 되돌릴 때 '언제부터'를 여기서 묻는다 (fusion.swap_since_confusion)."""
        self.flips: list[dict] = []
        """두 화면 짝이 서로 뒤집혔지만 전체 카메라 번호 맞바뀜으로 안 본 것 — 까닭과 함께 (재 보려고 적어 둔다)."""
        self.hand_checks: list[dict] = []
        """자기 것이 아닌 상품을 든 순간마다 따져 본 것 (fusion.handover, 장면마다 새로 쓴다): ms · pid(든 손님) · name ·
        say("직접 집음" · "넘기는 순간을 못 봄" · "기다림" · "줄 사람 없음" · "못 가름" — 건넴은 pass_checks 에 적힌다) · giver · giver_frames(건넨 손님 손에서 그 종류를 본 장면 수) · why."""
        self._touch: dict[tuple[int, int], list[float]] = {}
        """두 손님의 상자가 닿은 장면의 시각들 (전체 카메라, 작은 번호 먼저). 건넴에는 안 쓴다 (후속 98 — 상자가 닿은 것만으로
        건넴이라 하지 않는다). '직접 집음'(집은 사람 바로잡기)의 후보를 거를 때만 쓴다."""
        for w in self.passes.values():
            w.reset()
        self.pass_checks: list[dict] = []
        """카메라가 본 넘기는 순간마다 (장면마다 새로 쓴다): cam · start_ms · end_ms · giver · receiver (손님 — 선반 카메라의 사람을
        손님에게 못 이었으면 None) · name · frames (함께 닿은 장면 수) · agreed (다른 카메라도 같은 넘김을 봤나) · say
        (건넴 · 기다림 · 건넨 손님이 가진 것이 없음 · 손님을 못 이음 · 매장 카메라만 봄)."""
        self._hand_key = None
        self.asks: list[dict] = []
        """전체 카메라에서 합쳐졌던 상자가 다시 생긴 순간마다 선반 카메라에 물은 것 (fusion.swap_ask_detail): ms · store(사라졌던 번호,
        남아 있던 번호) · say("바뀜" · "그대로" · "못 물음") · why · gap_cm(사라졌던 번호의 사람이 앞이면 +) · samples."""

    # ------------------------------------------------------------------ 번호 맞바뀜 되돌리기 (fusion.swap_repair)

    def store_id(self, screen_id: int) -> int:
        """전체 카메라 화면 신원(합친 뒤 번호) → 매장 신원."""
        return self._store.get(screen_id, screen_id)

    def screen_id(self, store_id: int) -> int:
        """매장 신원 → 지금 그 사람에게 붙어 있는 전체 카메라 화면 신원."""
        for screen, store in self._store.items():
            if store == store_id:
                return screen
        return store_id

    def final_id(self, person_id: int, resolve: Callable[[int], int] | None = None) -> int:
        """판정에 적힌 번호 → 끝까지 합친 뒤의 매장 신원. resolve = 전체 카메라의 마지막 합침 풀이.
        번호를 바꿔 읽은 적이 있으면 화면 신원의 합침 풀이를 그대로 쓸 수 없어 손님 장부의 합침 기록을 따른다."""
        if self.swaps:
            return self.risk.book.resolve(person_id)
        return resolve(person_id) if resolve else person_id

    def _renamed(self, item, resolve):
        """화면 신원으로 적힌 관찰·집기 후보를 매장 신원으로. 바꿔 읽는 신원이 아니면 그대로 돌려준다."""
        if item.person_id <= 0:
            return item
        store = self._store.get(resolve(item.person_id) if resolve else item.person_id)
        return item if store is None else replace(item, person_id=store)

    def _note_merges(self, merges: list[dict]) -> list[dict]:
        for m in merges[len(self._merges):]:
            if m["from"] in self._store or m["into"] in self._store:
                gone = m["from"]
                m = {**m, "from": self.store_id(m["from"]), "into": self.store_id(m["into"])}
                self._store.pop(gone, None)   # 합쳐져 없어진 화면 신원
            self._merges.append(m)
        return self._merges

    def _note_boxes(self, view: str, pts_ms: float, boxes: dict) -> None:
        self.watch[view].update(pts_ms, boxes)
        if not self.config.swap_repair:
            return
        seen = self._boxes[view]
        seen.append((pts_ms, boxes))
        horizon = pts_ms - self.config.window_seconds * 1000.0 * 4.0
        while seen and seen[0][0] < horizon:
            seen.popleft()

    @staticmethod
    def box_overlap(a, b) -> float:
        """두 상자가 겹친 넓이 ÷ 작은 상자 넓이."""
        w = min(a[2], b[2]) - max(a[0], b[0])
        h = min(a[3], b[3]) - max(a[1], b[1])
        if w <= 0 or h <= 0:
            return 0.0
        small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
        return w * h / small if small > 0 else 0.0

    def _most_overlap(self, view: str, x: int, y: int, start: float, end: float) -> float | None:
        """그 시간 동안 두 사람이 한 장면에 함께 나온 것 중 가장 많이 겹친 정도. 함께 나온 장면이 없으면 None."""
        found = [self.box_overlap(boxes[x], boxes[y]) for ms, boxes in self._boxes[view]
                 if start <= ms <= end and x in boxes and y in boxes]
        return max(found) if found else None

    def _repair_swaps(self, now_ms: float) -> None:
        """방금 닫힌 조각에서 선반 카메라 두 사람의 짝이 서로 맞바뀌었고, 그 무렵 전체 카메라의 두 상자는 겹쳤는데
        선반 카메라의 두 상자는 떨어져 있었으면 — 전체 카메라가 번호를 뒤바꿔 붙인 것이다. 이번 조각 시작부터 두 번호를 바꿔 읽는다."""
        limit = self.config.swap_overlap
        for d1, d2, a, b in self.linker.mutual_swaps():
            (start, _, _), (since, end, _) = list(self.linker.windows)[-2:]
            over = self._most_overlap("overview", a, b, start, end)
            shelf = self._most_overlap("detail", d1, d2, start, end)
            if over is None or shelf is None or over < limit or shelf >= limit:
                why = ("함께 나온 장면 없음" if over is None or shelf is None
                       else "두 카메라 모두 겹침" if over >= limit else "전체 카메라가 안 겹침")
                self.flips.append({"ms": since, "found_ms": now_ms, "store": [a, b], "detail": [d1, d2], "why": why,
                                   "overview_overlap": None if over is None else round(over, 3),
                                   "detail_overlap": None if shelf is None else round(shelf, 3)})
                continue
            seen_since = since
            """전체 카메라가 본 것(자리 · 선반 앞에 있던 사람 · 팔 뻗기 · 든 상품)을 바꿔 읽기 시작할 때."""
            episode = self.watch["overview"].find(a, b, start, end) if self.config.swap_since_confusion else None
            if episode is not None and episode.switch_ms is not None:
                seen_since = min(since, episode.switch_ms)
            screens, moved = self._read_swapped(a, b, since, seen_since, now_ms)
            self.swaps.append({"ms": since, "found_ms": now_ms, "screen": screens, "store": [a, b],
                               "detail": [d1, d2], "overview_overlap": round(over, 3), "detail_overlap": round(shelf, 3),
                               "seen_ms": seen_since, "held_moved": moved, "how": "pair",
                               "episode": None if episode is None else episode.to_dict()})

    def _read_swapped(self, a: int, b: int, since_ms: float, seen_ms: float, now_ms: float) -> tuple[list[int], int]:
        """매장 신원 a · b 를 서로 바꿔 읽기 시작한다 — 짝 기록은 since_ms 부터, 전체 카메라가 본 것은 seen_ms 부터.
        (그 두 사람의 화면 신원, 주인을 옮긴 '든 것' 수)를 돌려준다."""
        screen_a, screen_b = self.screen_id(a), self.screen_id(b)
        self.linker.swap_overview(a, b, since_ms, seen_ms)
        self.fuser.swap_overview(a, b, seen_ms)
        moved = self._swap_held(a, b, seen_ms, now_ms) if seen_ms < since_ms else 0
        self.watch["overview"].rename(a, b)
        for screen, store in ((screen_a, b), (screen_b, a)):
            if screen == store:
                self._store.pop(screen, None)
            else:
                self._store[screen] = store
        return [screen_a, screen_b], moved

    # ------------------------------------------------------------------ 상자가 다시 생긴 순간에 선반 카메라에 묻기 (fusion.swap_ask_detail)

    def _toward_camera(self, point: tuple[float, float]) -> tuple[float, float] | None:
        """그 바닥 점에서 전체 카메라 쪽을 가리키는 방향 (단위 벡터) — 화면에서 아래쪽이 카메라에 가깝다."""
        if not self.floor.image_side_ok(*point):
            return None
        x, y = self.floor.to_image(*point)
        if not self.floor.on_floor_side(x, y + self.RAY_STEP):
            return None
        below = self.floor.to_floor(x, y + self.RAY_STEP)
        dx, dy = below[0] - point[0], below[1] - point[1]
        norm = (dx * dx + dy * dy) ** 0.5
        return (dx / norm, dy / norm) if norm > 1e-9 else None

    def _depth_order(self, hidden: int, kept: int, episode, now_ms: float) -> dict:
        """사라졌던 번호(hidden)와 남아 있던 번호(kept)의 사람 가운데 누가 전체 카메라 쪽에 가까웠나 — 선반 카메라의 발 자리로.
        say: "바뀜"(사라졌던 번호의 사람이 앞 — 남은 상자는 앞사람을 따라가므로 번호가 바뀐 것) · "그대로" · "못 물음"."""
        window = self.config.window_seconds * 1000.0
        ask = {"ms": now_ms, "gone_ms": episode.gone_ms, "store": [hidden, kept], "say": "못 물음", "why": "",
               "detail": None, "gap_cm": None, "samples": 0}
        if self.detail_floor is None:
            return {**ask, "why": "선반 카메라 바닥 지도 없음"}
        start = episode.start_ms
        before = {d: self.linker.owner(d, start - 2.0 * window, start) for d in self.linker.detail_ids(start - window)}
        mine = [d for d, o in before.items() if o == hidden]
        other = [d for d, o in before.items() if o == kept]
        if len(mine) != 1 or len(other) != 1:
            return {**ask, "why": "헷갈리기 전에 선반 카메라 짝이 한 사람씩이 아님"}
        d1, d2 = mine[0], other[0]
        ask["detail"] = [d1, d2]
        since = episode.gone_ms - window
        if self.watch["detail"].find(d1, d2, since, now_ms, 0.0) is not None:   # 발 자리를 재는 바로 그 시간에
            return {**ask, "why": "선반 카메라도 두 사람을 헷갈림"}
        feet1, feet2 = self.linker.detail_feet(d1, since, now_ms), self.linker.detail_feet(d2, since, now_ms)
        gaps = []
        for ms in sorted(set(feet1) & set(feet2)):
            p, q = feet1[ms], feet2[ms]
            toward = self._toward_camera(((p[0] + q[0]) / 2.0, (p[1] + q[1]) / 2.0))
            if toward is not None:
                gaps.append((p[0] - q[0]) * toward[0] + (p[1] - q[1]) * toward[1])
        ask["samples"] = len(gaps)
        if len(gaps) < self.config.swap_ask_min_samples:
            return {**ask, "why": "두 사람의 발목이 함께 보인 선반 카메라 장면이 모자람"}
        ask["gap_cm"] = round(sum(gaps) / len(gaps), 1)
        if min(gaps) < 0.0 < max(gaps):
            return {**ask, "why": "앞뒤 순서가 장면마다 다름"}
        if abs(ask["gap_cm"]) < self.config.swap_ask_min_gap_cm:
            return {**ask, "why": "앞뒤 차이가 작음"}
        return {**ask, "say": "바뀜" if ask["gap_cm"] > 0 else "그대로"}

    def _ask_detail(self, now_ms: float) -> dict[int, int]:
        """방금 장면에서 상자가 다시 생긴 사람마다 선반 카메라에 묻고, '바뀜'이면 지금부터 두 번호를 바꿔 읽는다.
        바꿔 읽기 시작한 두 번호 {a: b, b: a} 를 돌려준다 (없으면 빈 사전) — 이 장면에서 이미 모은 것을 부른 쪽이 고쳐 쓴다.
        한 장면에 하나만 바꾼다 (세 사람이 한꺼번에 얽힌 장면은 본 적이 없다)."""
        for hidden, kept, episode in list(self.watch["overview"].returned):
            ask = self._depth_order(hidden, kept, episode, now_ms)
            self.asks.append(ask)
            if ask["say"] != "바뀜":
                continue
            screens, moved = self._read_swapped(hidden, kept, now_ms, episode.gone_ms, now_ms)
            self.swaps.append({"ms": now_ms, "found_ms": now_ms, "screen": screens, "store": [hidden, kept],
                               "detail": ask["detail"], "overview_overlap": None, "detail_overlap": None,
                               "seen_ms": episode.gone_ms, "held_moved": moved, "how": "ask",
                               "gap_cm": ask["gap_cm"], "samples": ask["samples"], "episode": episode.to_dict()})
            return {hidden: kept, kept: hidden}
        return {}

    def _swap_held(self, a: int, b: int, since_ms: float, now_ms: float) -> int:
        """since_ms 부터 전체 카메라가 본 '손에 든 상품'의 주인을 a · b 사이에서 서로 바꾼다: 든 사람 기록, 이미 센 것(손님 장부), 적어 둔 줄."""
        if self.holders is None:
            return 0
        self.holders.swap(a, b, since_ms)
        if self.items is not None:
            self.items.swap(a, b, since_ms)
        flip = {a: b, b: a}
        moved = 0
        for row in self.held:
            if row["seen_ms"] >= since_ms and row["pid"] in flip:
                row["pid"] = flip[row["pid"]]
                self.holders.mark_told(row["pid"], row["name"])   # 옮겨 받은 사람에게 같은 종류를 또 세지 않게
                moved += 1
        seen: set[tuple[int, str]] = set()
        for row in sorted(self.held, key=lambda r: r["seen_ms"]):
            key = (row["pid"], row["name"])
            if row.get("item") is not None or row.get("cam") == "sensor":
                continue   # 물건 단위로 센 것 · 센서가 센 것은 하나마다 따로다 — 같은 종류 둘도 그대로 둔다
            if row["counted"] and row["until_ms"] is None and key in seen:
                row["counted"], row["why"] = False, "번호를 바꿔 읽어 옮겨 옴 — 이미 센 종류"
            elif row["counted"] and row["until_ms"] is None:
                seen.add(key)
        book = getattr(self.risk, "book", None)
        if book is not None and hasattr(book, "swap_held"):
            book.swap_held(a, b, since_ms, now_ms)
        return moved

    # ------------------------------------------------------------------

    def _link_candidate(self, person_id: int, obs: IdentityObservation, width: int, height: int) -> bool:
        """이 전체 카메라 표본이 그 신원을 두 화면 짝의 후보로 만들어도 되나 (`fusion.link_customers_only`).
        한 조각(0.5초)에 이런 표본이 하나라도 있는 신원만 후보다.

        ① 손님 장부가 손님으로 센 신원이면 된다 (매장 안 바닥에 risk.inside_seconds 이상 — 한 번 세면 그대로라,
           그 뒤 앞사람에게 가려 발이 안 보여도 후보로 남는다).
        ② 아직 아니어도, **지금 발목이 보이고 그 발이 매장 안 바닥 구역(risk.inside_zones)에 있으면** 된다 — 막 들어온 손님이
           1초를 채우기 전에도 짝이 맺히게. 발목이 안 보이는 표본은 여기에 못 든다: 상자 아래 가운데는 발이 아닐 수 있고
           (3차 N09 20.5초: 겹친 두 손님을 덮은 가짜 상자의 아래 가운데가 계산대 구역 안이었다), 반직선은 어디든 지나간다.
        창가 겉옷·가방의 가짜 사람 상자는 매장 안 바닥을 밟지 않아 둘 다 못 넘는다.
        장부는 이 장면의 짝짓기 뒤에 갱신되므로 ① 은 한 장면 늦다 — 조각(0.5초)에 견주면 무시할 만하다."""
        book = self.risk.book
        customer = book.customers.get(person_id)
        if customer is not None and customer.seen_inside:
            return True
        (px, py), ankle = foot_pixel(tuple(obs.bbox), getattr(obs, "keypoints", None), self.floor.ankle_conf)
        x, y = px / width, py / height
        if not ankle or not self.floor.on_floor_side(x, y):
            return False
        return any(z.name in book.config.inside_zones for z in self.floor.zones_at(self.floor.to_floor(x, y)))

    def detail_band(self, bbox) -> float:
        a, b = self.band_map
        if self.detail_point is not None:
            return a * self.detail_point(bbox, self.detail_width) + b
        return a * ((bbox[0] + bbox[2]) / 2.0 / self.detail_width) + b

    @staticmethod
    def hidden_behind(bbox, others) -> bool:
        """상자 아래 가운데가 더 앞에 선 다른 사람 상자 안인가 (`fusion.ankle_hidden_behind`). others = 같은 장면의 다른 사람 상자들.
        '더 앞' = 그 상자의 아래 변이 이 상자 아래 변보다 이 상자 높이의 5% 넘게 아래 (foot_pixel 이 발목을 상자 안으로 치는 여유와 같다)."""
        x1, y1, x2, y2 = bbox[:4]
        cx, pad = (x1 + x2) / 2.0, 0.05 * (y2 - y1)
        return any(o[0] <= cx <= o[2] and o[1] <= y2 and o[3] > y2 + pad for o in others)

    def _link_keypoints(self, obs, identities):
        """두 화면 짝의 발 자리를 잴 때 쓸 관절 — 앞사람에게 아래가 가린 상자면 None (발목을 안 믿고 반직선으로)."""
        keypoints = getattr(obs, "keypoints", None)
        if keypoints is None or not self.config.ankle_hidden_behind:
            return keypoints
        return None if self.hidden_behind(obs.bbox, [o.bbox for o in identities if o is not obs]) else keypoints

    RAY_STEP = 0.02
    """발목이 안 보일 때 반직선 방향을 잴 화면 세로 간격 (화면 높이 비율)."""

    @classmethod
    def floor_point(cls, fm: FloorMap, bbox, keypoints, width: int, height: int):
        """사람의 발을 바닥 cm 로: (점, 방향). 지평선 너머면 (None, None).

        발목이 보이면 두 발목의 가운데, 방향 None. 발목이 안 보이면(발이 화면 아래로 잘렸거나 앞사람·가구에 가림) 상자 아래 가운데와
        '화면 아래쪽'이 바닥에서 가리키는 방향 — 실제 발은 그 반직선 위 어딘가다 (2026-11-13: 3차 전체 카메라는 선반 앞 사람의 발이
        화면 아래로 잘리고, 계산대 사람의 발은 앞사람에게 가린다. 상자 아래를 발로 믿으면 40cm~1m 어긋났다)."""
        (px, py), ankle = foot_pixel(tuple(bbox), keypoints, fm.ankle_conf)
        x, y = px / width, py / height
        if not fm.on_floor_side(x, y):
            return None, None
        point = fm.to_floor(x, y)
        if ankle:
            return point, None
        if not fm.on_floor_side(x, y + cls.RAY_STEP):
            return point, None
        below = fm.to_floor(x, y + cls.RAY_STEP)
        dx, dy = below[0] - point[0], below[1] - point[1]
        norm = (dx * dx + dy * dy) ** 0.5
        return point, ((dx / norm, dy / norm) if norm > 1e-9 else None)

    def _shelf_checkout(self, pid: int, pts_ms: float, obs) -> None:
        """선반 카메라가 본 이 사람의 발이 계산대 구역 안인지를 장부에 알린다 (CustomerBook.shelf_foot, 후속 101).
        발목이 보일 때만 — 상자 아래 끝은 발이 아닐 수 있다. 두 카메라의 바닥 좌표는 같은 틀이라 매장 카메라의 구역을 그대로 쓴다."""
        tell = getattr(getattr(self.risk, "book", None), "shelf_foot", None)
        if self.detail_floor is None or self.floor is None or tell is None:
            return
        (px, py), ankle = foot_pixel(tuple(obs.bbox), getattr(obs, "keypoints", None), self.detail_floor.ankle_conf)
        x, y = px / self.detail_width, py / self.detail_height
        if not ankle or not self.detail_floor.on_floor_side(x, y):
            return
        owner = self.linker.current(pid)
        if owner is None:
            owner = self.linker.owner(pid, pts_ms)
        if owner is None:
            return
        zones = self.floor.zones_at(self.detail_floor.to_floor(x, y))
        tell(owner, pts_ms, any(z.type == ZoneType.CHECKOUT for z in zones))

    def expect_sensors(self) -> None:
        """센서 기록이 실행 중에 들어온다 (실시간, 후속 87) — 처음 목록이 비어 있어도 방문을 센서가 올 때까지 기다렸다 넘긴다.
        미리 목록을 준 것(녹화본 판정)과 같은 기다림이다."""
        if self.config.sensor_lag_seconds > 0:
            self.visit_delay_ms = max(self.VISIT_DELAY_MS,
                                      (self.config.event_tolerance_seconds + self.config.sensor_lag_seconds) * 1000.0)
            self.fuser.hold_wait_ms = self.visit_delay_ms

    def add_sensor(self, event: SensorEvent) -> None:
        """실행 중에 들어온 센서 기록 하나 (공통 시각 ms). 뒤에 붙인다 — 이미 쓴 기록의 차례는 안 바뀐다."""
        self.fuser.sensors.append(event)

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
            floor, ray = (self.floor_point(self.detail_floor, obs.bbox, self._link_keypoints(obs, identities),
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
            floor_cm, ray = (self.floor_point(self.floor, obs.bbox, self._link_keypoints(obs, identities), w, h)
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

    # ------------------------------------------------------------------ 건넴 (fusion.handover)

    TOUCH_PAD = 0.15
    """두 사람의 상자가 '닿았다' — 상자를 폭의 이만큼씩 넓혀 겹치면. 맞춰 정한 값이 아니다. 건넴에는 안 쓴다 (후속 98) —
    '직접 집음'(집은 사람 바로잡기)의 후보를 거를 때만 쓴다."""

    def _note_touch(self, pts_ms: float, boxes: dict) -> None:
        ids = sorted(boxes)
        for i, a in enumerate(ids):
            ax = (boxes[a][2] - boxes[a][0]) * self.TOUCH_PAD
            for b in ids[i + 1:]:
                bx = (boxes[b][2] - boxes[b][0]) * self.TOUCH_PAD
                if (min(boxes[a][2] + ax, boxes[b][2] + bx) > max(boxes[a][0] - ax, boxes[b][0] - bx)
                        and min(boxes[a][3], boxes[b][3]) > max(boxes[a][1], boxes[b][1])):
                    self._touch.setdefault((a, b), []).append(pts_ms)

    def _touched(self, a: int, b: int, start_ms: float, end_ms: float) -> bool:
        return any(start_ms <= t <= end_ms for t in self._touch.get((min(a, b), max(a, b)), ()))

    def _passes(self, book) -> tuple[list[dict], list[dict]]:
        """건넴으로 인정할 넘김 (선반 카메라가 본 것) 과, 카메라마다 본 넘김 전부 (보여 주려고).

        카메라 하나가 본 넘김 = 한 물건에서 '한 사람만 닿음 → 두 사람이 함께 닿음 → 다른 사람만 닿음' (PassWatch).
        인정 = **선반 카메라가 넘김을 봤다** (사용자 결정 2026-12-08, 후속 100 — "전체 카메라 각도보다 선반 카메라에서 건넴이 더 잘
        보인다"). 그 두 사람이 어느 손님인지 알아야 한다 (두 화면 짝 — 못 이으면 인정하지 않는다).
        매장 카메라도 판단은 하지만 인정에는 안 쓴다: 같은 두 손님 · 같은 방향의 넘김을 event_tolerance_seconds 안에 봤으면 선반
        카메라의 넘김과 같은 것으로 묶어 보여 주고 (agreed), 매장 카메라만 본 것은 건넴이 아니다.
        (후속 98 · 99 에서는 두 카메라가 모두 봐야 인정했다 — 3 · 4 · 5차 자리에서는 매장 카메라가 가려 한 번도 인정되지 않았다.)"""
        tol = self.config.event_tolerance_seconds * 1000.0
        seen: dict[str, list[dict]] = {}
        for cam, watch in self.passes.items():
            for e in watch.events:
                if cam == "detail":
                    who = [self.linker.owner(p, e["start_ms"], e["end_ms"]) for p in (e["giver"], e["receiver"])]
                else:
                    who = [e["giver"], e["receiver"]]
                giver, receiver = [book.resolve(p) if p is not None else None for p in who]
                seen.setdefault(cam, []).append({"cam": cam, "start_ms": e["start_ms"], "end_ms": e["end_ms"], "giver": giver,
                                                 "receiver": receiver, "name": e["name"], "reads": e["reads"],
                                                 "frames": e["frames"], "agreed": False,
                                                 "say": "매장 카메라만 봄" if cam == "overview" else "선반 카메라가 봄"})
        accepted = []
        for d in seen.get("detail", []):
            if d["giver"] is None or d["receiver"] is None or d["giver"] == d["receiver"]:
                d["say"] = "손님을 못 이음"   # 선반 카메라의 그 두 사람이 어느 손님인지 모른다
                continue
            rows, reads = [d], Counter(d["reads"])
            for a in seen.get("overview", []):
                if (not a["agreed"] and (a["giver"], a["receiver"]) == (d["giver"], d["receiver"])
                        and max(a["start_ms"], d["start_ms"]) - min(a["end_ms"], d["end_ms"]) <= tol):
                    a["agreed"] = d["agreed"] = True
                    a["say"] = d["say"]
                    rows.append(a)
                    reads += Counter(a["reads"])
                    break
            accepted.append({"ms": d["start_ms"], "giver": d["giver"], "receiver": d["receiver"], "reads": reads, "rows": rows})
        rows = sorted((r for rs in seen.values() for r in rs), key=lambda r: r["start_ms"])
        return sorted(accepted, key=lambda p: p["ms"]), rows

    def _hand_overs(self, frame: Frame) -> None:
        """손님끼리 건넨 것을 찾아 손님 장부의 건넴 기록을 맞춘다 (fusion.handover — 규칙은 설정의 설명).

        건넴 = 선반 카메라가 본 '손에서 손으로 넘어가는 순간' (_passes, 후속 98 · 100). 그때 건넨 손님이 가진 물건 하나가 받은 손님에게 간다.
        넘기는 순간을 선반 카메라가 못 봤으면 건넴이 아니다. 그래도 **물건은 든 손님의 것으로 센다** (Handover.direct —
        결제 · 확인 필요는 따라가지 않는다): 집은 것이 없는 손님이 든 것을 봤고 그것이 적혀 있던 손님이 한 명으로 정해지면 옮긴다.
        적혀 있던 손님 손에서 본 적이 없으면 '직접 집음', 본 적이 있으면 (전에 '건넴'이라 하던 것 — 건넸을 수도 있다)
        '든 것을 보고 옮김' (Handover.unseen) 이라 적는다.

        처음부터 다시 따진다: 넘김 · 든 구간을 시간순으로 본다. 장부에 이미 있는 건넴은 그대로 두고(건넬 때의 결제 상태를 지킨다),
        새로 생긴 것은 넣고, 없어진 것은 지운다."""
        book = self.risk.book
        key = (len(self.holders.samples), book.changes, len(self._pending_visits), len(self._open_visits),
               sum(len(w.events) for w in self.passes.values()), self.linker.closed)
        if key == self._hand_key:
            return
        axis = self.fuser.overview_axis
        slack = self.config.event_tolerance_seconds * 1000.0
        near = self.config.handover_near_seconds * 1000.0
        waiting = [s for s, _ in self._open_visits] + [s for _, _, s, _ in self._pending_visits]
        wanted: list[tuple[float, int, int, str, bool]] = []   # (ms, 건넨 손님, 받은 손님, 종류, 직접 집음)
        unseen: set[tuple] = set()   # 그 가운데 적혀 있던 손님 손에서도 본 것 — 건넸을 수 있지만 넘기는 순간을 못 봤다
        checks = []

        def have(pid: int, at: int) -> dict[str, int]:
            customer = book.customers.get(pid)
            out = dict(customer.picked_kinds(at)) if customer is not None else {}
            for _, giver, receiver, name, _ in wanted:
                if giver == pid:
                    k = name if out.get(name, 0) > 0 else UNKNOWN_KIND
                    out[k] = out.get(k, 0) - 1
                if receiver == pid:
                    out[name] = out.get(name, 0) + 1
            return {k: n for k, n in out.items() if n > 0}

        accepted, self.pass_checks = self._passes(book)
        steps = [(p["ms"], 0, p) for p in accepted] + [(start, 1, (start, end, pid, name)) for start, end, pid, name in self.holders.holds()]
        for ms, kind, what in sorted(steps, key=lambda x: x[:2]):
            if kind == 0:   # 선반 카메라가 본 넘김
                theirs = have(what["giver"], axis.to_frame(ms))
                read = [n for n, _ in what["reads"].most_common()]
                name = next((n for n in read if theirs.get(n)), None)
                if name is None and theirs.get(UNKNOWN_KIND):
                    name = read[0]
                if name is None and len(theirs) == 1:
                    name = next(iter(theirs))   # 가진 것이 한 종류뿐이다 — 넘긴 것은 그것이다 (종류가 다르게 읽혔다)
                for r in what["rows"]:
                    if any(s <= ms + slack for s in waiting):
                        r["say"] = "기다림"   # 이 순간을 덮을 수 있는 선반 방문이 아직 안 끝났다 — 건넨 손님의 집음이 아직 장부에 없을 수 있다
                    elif name is None:
                        r["say"] = "건넨 손님이 가진 것이 없음"
                    else:
                        r["say"] = "건넴"
                if name is not None and not any(s <= ms + slack for s in waiting):
                    wanted.append((ms, what["giver"], what["receiver"], name, False))
                continue
            start, end, pid, name = what
            pid = book.resolve(pid)
            at = axis.to_frame(start)
            mine = have(pid, at)
            if mine.get(name) or mine.get(UNKNOWN_KIND) or (mine and self.config.handover_own_any):
                continue   # 자기 것을 들었다
            row = {"ms": round(start, 1), "pid": pid, "name": name, "giver": None, "why": ""}
            checks.append(row)
            if any(s <= start + slack for s in waiting):
                row["say"] = "기다림"   # 이 순간을 덮을 수 있는 선반 방문이 아직 안 끝났다 — 직접 집었을 수 있다
                continue
            cands, why = [], []
            for q, other in book.customers.items():
                if q == pid:
                    continue
                theirs = have(q, at)
                if not (theirs.get(name) or theirs.get(UNKNOWN_KIND)):
                    continue
                if not theirs.get(UNKNOWN_KIND) and theirs.get(name, 0) <= self._locked_count(q, name, start + slack, book):
                    # 그 손님의 그 종류는 모두 꺼낸 순간에 그 손님 것으로 확실히 정한 물건이다 — 든 것을 봤다고 옮기지 않는다
                    # (후속 103). 선반 카메라가 넘기는 순간을 본 건넴은 위에서 그대로 옮긴다
                    why.append(f"손님 {q} 의 {name} 은 꺼낸 순간에 그 손님 것으로 정함")
                    continue
                if not (other.first_seen_ms <= start <= other.last_seen_ms + 1000.0):
                    why.append(f"손님 {q} 는 그때 매장에 없었음")
                elif not self._touched(pid, q, start - near, start + near):
                    why.append(f"손님 {q} 와 닿지 않았음")
                elif self.holders.count(q, name, start, min(end, start + HOLD_WITHIN_MS)) >= self.holders.min_frames:
                    why.append(f"손님 {q} 도 그때 들고 있었음")
                else:
                    cands.append(q)
            if len(cands) > 1:   # 그 종류를 가장 늦게까지 들고 있던 손님
                seen = {q: self.holders.last_seen(q, name, start) for q in cands}
                best = sorted((t, q) for q, t in seen.items() if t is not None)
                cands = [best[-1][1]] if best and (len(best) == 1 or best[-1][0] > best[-2][0]) else cands
            if len(cands) == 1 and any(p["giver"] == cands[0] and p["receiver"] == pid and start < p["ms"] <= start + near for p in accepted):
                # 매장 카메라가 받은 손님 손에서 먼저 봤고, 곧이어 선반 카메라가 그 두 손님의 넘김을 봤다 — 같은 일이다.
                # 여기서 옮기면 넘김 때 건넨 손님에게 물건이 없어 건넴이 안 된다 (3차 N09: 든 것 7.9초, 넘김 8.8초)
                row["giver"], row["say"] = cands[0], "넘기는 순간을 봄"
            elif len(cands) == 1:
                # 물건은 든 손님의 것으로 센다 (건넴이 아니다 — 결제 · 확인 필요는 따라가지 않는다).
                # 적혀 있던 손님 손에서 그 종류를 본 적이 없으면 든 손님이 직접 집었고 주인을 잘못 정했던 것이다 (4차 C12).
                # 본 적이 있으면 건넸을 수도 있지만, 넘기는 순간을 선반 카메라가 본 것이 아니라 건넴으로 안 친다 (후속 98 · 100)
                seen = self.holders.count(cands[0], name, 0.0, start - 0.1)
                row["giver"], row["giver_frames"] = cands[0], seen
                row["say"] = "직접 집음" if seen < self.config.handover_giver_frames else "넘기는 순간을 못 봄"
                wanted.append((start, cands[0], pid, name, True))
                if seen >= self.config.handover_giver_frames:
                    unseen.add(wanted[-1])
            else:
                row["say"] = "못 가름" if cands else "줄 사람 없음"
                row["why"] = (f"줄 수 있던 손님이 {len(cands)}명" if cands else "; ".join(why))
        self.hand_checks = checks

        old = {(h.ms, h.giver, h.receiver, h.name, h.direct): h for h in book.handovers}
        for k, h in old.items():
            if k not in wanted:
                book.drop_handover(h)
        for k in wanted:
            if k not in old:
                ms, giver, receiver, name, direct = k
                book.hand_over(giver, receiver, name, ms, axis.to_frame(ms), frame.pts_ms, direct)
        for h in book.handovers:
            h.unseen = (h.ms, h.giver, h.receiver, h.name, h.direct) in unseen
        self._hand_key = (len(self.holders.samples), book.changes, len(self._pending_visits), len(self._open_visits),
                          sum(len(w.events) for w in self.passes.values()), self.linker.closed)

    def _sensor_hold(self) -> list[tuple[float, float, str]]:
        """센서 기록을 붙들어 둘 방문들 (시작 ms, 끝 ms, 선반): 전체 카메라 개수를 기다리는 방문 + (fusion.sensor_hold_visits)
        끝났지만 아직 안 넘긴 방문 · 아직 안 끝난 방문 (끝 = 끝 모름)."""
        lag = self.config.sensor_lag_seconds * 1000.0   # 방문이 끝난 뒤 늦게 온 기록도 그 방문이 먼저 볼 수 있게
        hold = [(start_ms, stop_ms + lag, shelf) for start_ms, stop_ms, shelf in self._waiting]
        if self.config.sensor_hold_visits:
            hold += [(start_ms, stop_ms + lag, visit.shelf) for _, visit, start_ms, stop_ms in self._pending_visits]
            hold += [(start_ms, float("inf"), shelf) for start_ms, shelf in self._open_visits]
        return hold

    def _count_held(self, frame: Frame) -> None:
        """전체 카메라가 방금 '손에 들었다'고 확정한 상품을 그 손님의 물건으로 먼저 센다 (fusion.overview_instant).

        선반 방문은 선반을 가린 사람이 비켜야 끝난다 — 그때까지 개수를 기다리지 않는다. 손에서 처음 보기 조금 전에 선반 앞에 있던
        사람만 센다 (들고 들어온 손님 · 계산대에서 건네받은 일행은 안 센다)."""
        book = getattr(self.risk, "book", None)
        if book is None:
            return
        near = self.config.overview_instant_near_seconds * 1000.0
        axis = self.fuser.overview_axis
        if self.items is not None:
            self._count_items(frame, book, axis.to_frame, near)
            return
        for pid, name, seen_ms, ms in self.holders.fresh():
            at_shelf = pid in {book.resolve(p) for p in self.fuser.present(seen_ms - near, ms)}
            self.held.append({"pid": pid, "name": name, "seen_ms": seen_ms, "ms": ms, "counted": at_shelf,
                              "why": "" if at_shelf else "선반 앞에 있지 않았음", "until_ms": None})
            if at_shelf:
                book.add_held(HeldItem(pid, name, axis.to_frame(seen_ms - near), frame.index, seen_ms), frame.pts_ms)
            elif self.config.hold_per_run:
                self.holders.drop(pid, name)   # 선반에서 시작한 든 구간이 아니다 — 버린다. 끊겼다 다시 들면 또 따진다

    def _count_items(self, frame: Frame, book, to_frame, near: float) -> None:
        """물건 단위로 센다 (fusion.item_tracks): 선반에서 나와 손에 들린 물건은 +1, 선반에 도로 놓은 물건은 −1.
        선반 밖에서 처음 나타난 상자는 '안 셈'으로만 적는다. 종류가 바뀌어 읽히면 종류만 고친다 (개수는 그대로)."""
        events = [("overview", e) for e in self.items.fresh()]
        if self.items_detail is not None:
            # 선반 카메라가 본 것은 그 화면의 사람을 손님에게 이은 뒤에 넣는다. 짝이 아직 없으면 방문을 넘길 때까지만 기다린다
            wait, self._item_wait = self._item_wait, []
            held_back: set[int | None] = set()
            for e in wait:
                row = self._item_rows.get(("detail", e.item))
                if e.kind in ("kind", "back"):
                    # 그 물건의 집음이 아직 기다리는 중이면 같이 기다린다. 집음이 버려졌으면 (줄이 없으면) 같이 버려진다
                    if e.item in held_back:
                        self._item_wait.append(e)
                    elif row is not None:
                        events.append(("detail", replace(e, pid=row["pid"])))
                    continue
                owner = self.linker.owner(e.pid, e.seen_ms, e.ms)
                if owner is not None:
                    events.append(("detail", replace(e, pid=book.resolve(owner))))
                elif frame.pts_ms - e.ms <= self.visit_delay_ms:
                    self._item_wait.append(e)
                    held_back.add(e.item)
                elif e.kind == "pick":
                    self.held.append({"pid": -1, "name": e.name, "seen_ms": e.seen_ms, "ms": e.ms, "counted": False,
                                      "why": "선반 카메라의 사람을 손님에게 못 이음", "until_ms": None, "cam": "detail"})
        for cam, e in sorted(events, key=lambda ce: ce[1].ms):
            row = self._item_rows.get((cam, e.item))
            if e.kind == "pick":
                row = self._bind_item(cam, e, book)
                if row is not None:
                    continue   # 다른 카메라가 이미 센 그 물건이다 — 개수는 그대로, 종류만 합쳐 다시 본다
                row = {"pid": e.pid, "name": e.name, "seen_ms": e.seen_ms, "ms": e.ms, "counted": True, "why": "",
                       "until_ms": None, "item": sum(1 for r in self.held if r.get("item") is not None), "cam": cam,
                       "holding": [cam]}
                self.held.append(row)
                self._item_rows[(cam, e.item)] = row
                done = next((end for start, until, end in self._covered if start <= e.seen_ms <= until), None)
                if done is not None:
                    row["until_ms"] = done   # 그 시간을 덮는 방문을 이미 넘겼다 — 방문의 개수가 이 물건을 이미 세었다
                elif self._sensor_counts_kind(e.name):
                    # 센서가 이 방문에서 그 종류를 이미 세고 있다 — 카메라가 본 것은 더하지 않는다 (누가 들었는지는 이 줄에 남는다)
                    row["counted"], row["why"], row["by"] = False, SENSOR_COUNTS, "sensor"
                else:
                    book.add_held(HeldItem(e.pid, e.name, to_frame(e.seen_ms - near), frame.index, e.seen_ms, row["item"]),
                                  frame.pts_ms)
            elif e.kind == "reject":
                if any(r.get("item") is not None and r["until_ms"] is None and r["counted"] and cam not in r["holding"]
                       and book.resolve(r["pid"]) == e.pid for r in self.held):
                    continue   # 다른 카메라가 이미 센 그 손님의 물건이 이 카메라에 보인 것이다 — '안 셈'으로 적지 않는다
                self.held.append({"pid": e.pid, "name": e.name, "seen_ms": e.seen_ms, "ms": e.ms, "counted": False,
                                  "why": e.why, "until_ms": None, "cam": cam})
            elif row is None or row.get("end") == "놓음":
                continue
            elif e.kind == "back":
                # 이 카메라는 도로 놓는 것을 봤다. 장부가 그 물건을 아직 갖고 있으면 (다른 카메라가 들고 있다고 보거나,
                # 선반 방문의 개수로 이미 바뀌었으면) 개수는 그대로 두고 '이 카메라는 놓았다고 봤다'만 적는다 —
                # 든 채 선반 앞에 머문 것을 한 카메라가 '놓음'으로 볼 수 있다 (4차 N08-1, 3차 T08 선반 카메라).
                # 그 카메라가 그 손님의 물건을 다시 보면 새 물건이 아니라 이 물건이다 (_bind_item).
                # 방문의 개수로 바뀐 물건을 정말 놓았으면 그 놓음은 방문 (센서 · 선반 지도) 이 센다
                row["holding"] = [c for c in row["holding"] if c != cam]
                if row["until_ms"] is None and not row["holding"]:
                    if book.remove_held(row["item"]):
                        row["until_ms"], row["end"] = e.ms, "놓음"
                else:
                    row.setdefault("left", {})[cam] = e.ms
            elif row["until_ms"] is not None:
                continue   # 이미 선반 방문의 개수로 바뀐 물건이다
            elif e.kind == "kind":
                self._rename_item(row, book)
        if self.items_detail is not None:
            self._join_items(frame.pts_ms, book)
        for row in self.held:
            if row.get("cam") == "both" and row["until_ms"] is None:
                self._rename_item(row, book)   # 두 카메라가 읽은 것을 합치면 어느 한쪽의 종류가 안 바뀌어도 많은 쪽이 바뀔 수 있다

    def _seen_together(self, row: dict, cam: str, n: int) -> tuple[int, int] | None:
        """장부의 이 줄(다른 카메라가 센 물건)과 cam 카메라의 물건 n 이 같은 물건인가 (후속 86).

        두 카메라가 그 물건을 **같은 시각에 실제로 본** 장면이 '든 것으로 보는 장면 수'(min_frames) 이상이고, 그 장면들에서 읽힌 손
        (왼 · 오른 손목)이 다른 쪽이 더 많지 않으면 같은 물건이다. 맞으면 (손이 같은 장면 − 다른 장면, 함께 본 장면), 아니면 None.

        전에는 '같은 손님의 든 것 가운데 이 카메라가 아직 안 든 가장 이른 줄' = 본 순서로 묶었다. 한 카메라의 헛것 하나가 그 자리를
        차지하면 다른 카메라의 진짜 물건이 거기에 묶였다 (4차 N03: 선반 카메라가 6.29초에 센 마우스 줄에 전체 카메라의 10.07초
        칸타타가 묶임 — 두 카메라가 함께 본 적이 없는 것끼리). 손을 모르는 장면(손목이 안 보임 · 두 손목이 다 가까움)은
        같다 · 다르다 어느 쪽 근거도 아니다 — 손을 하나도 못 읽었으면 시각만으로 묶는다."""
        mine = self._tracker(cam).items[n].sights
        together = same = diff = 0
        for (other, m), r in self._item_rows.items():
            if r is not row or other == cam:
                continue
            theirs = self._tracker(other).items[m].sights
            k = 0
            for ms, side in mine:
                while k < len(theirs) and theirs[k][0] < ms - SAME_MOMENT_MS:
                    k += 1
                near = [(abs(t - ms), s) for t, s in theirs[k:k + 8] if abs(t - ms) <= SAME_MOMENT_MS]
                if not near:
                    continue
                together += 1
                seen = min(near, key=lambda x: x[0])[1]
                if side is not None and seen is not None:
                    same += side == seen
                    diff += side != seen
        if together < self.items.min_frames or diff > same:
            return None
        return same - diff, together

    def _tracker(self, cam: str) -> ItemTracker:
        return self.items if cam == "overview" else self.items_detail

    def _join_items(self, now_ms: float, book) -> None:
        """따로 센 두 줄이 같은 물건으로 드러나면 하나로 합친다 — 한 카메라씩만 든 것으로 보는 같은 손님의 두 줄을 두 카메라가
        함께 보게 됐다 (_seen_together). 집을 때는 한 카메라만 봤고 다른 카메라는 뒤에 따로 본 물건이다 (개수 −1, 이른 줄이 남는다)."""
        while True:
            alone = [r for r in self.held if r.get("item") is not None and r["counted"] and r["until_ms"] is None
                     and len(r["holding"]) == 1 and not r.get("left")]
            best = None
            for a in alone:
                for (cam, n), b in self._item_rows.items():
                    if b is a or b not in alone or cam in a["holding"] or b["holding"] != [cam] \
                            or book.resolve(a["pid"]) != book.resolve(b["pid"]) or self._tracker(cam).items[n].returned_ms is not None:
                        continue
                    score = self._seen_together(a, cam, n)
                    if score is not None and (best is None or score > best[0]):
                        best = (score, a, b)
            if best is None:
                return
            keep, gone = sorted(best[1:], key=lambda r: r["seen_ms"])
            for key, r in self._item_rows.items():
                if r is gone:
                    self._item_rows[key] = keep
            keep["holding"] += gone["holding"]
            keep["cam"] = "both"
            book.remove_held(gone["item"])
            gone.update(counted=False, why=f"다른 카메라가 센 물건과 같은 물건 — {now_ms / 1000:.2f}초에 함께 봄", until_ms=now_ms, holding=[])
            self._rename_item(keep, book)

    def _bind_item(self, cam: str, e: ItemEvent, book) -> dict | None:
        """이 카메라가 방금 본 물건이 장부에 이미 있는 물건인가 — ① 이 카메라가 놓았다고 봤지만 장부에 남은 물건,
        ② 그 손님의 든 것 가운데 이 카메라는 안 들고 있고 **다른 카메라가 같은 시각에 함께 본** 줄 (_seen_together).
        여럿이면 손이 같게 읽힌 장면이 가장 많은 줄. 함께 본 적이 없으면 같은 물건인지 모른다 — 새 물건으로 센다
        (뒤에 함께 보이면 _join_items 가 합친다)."""
        rows = sorted((r for r in self.held if r.get("item") is not None and r["counted"] and r.get("end") != "놓음"
                       and book.resolve(r["pid"]) == e.pid), key=lambda r: r["seen_ms"])
        # 이 카메라가 '놓았다'고 봤지만 장부에는 남아 있는 물건이 먼저다 — 놓은 것이 아니라 잠깐 선반에 겹쳐 보인 것이다.
        # 선반 방문의 개수로 이미 바뀐 물건도 여기 든다 (놓음은 안 빼고 다시 집음만 더하면 1개가 늘어난다 — 3차 T08 · 4차 N08-2)
        for row in rows:
            if cam in row.get("left", {}):
                del row["left"][cam]
                row["holding"].append(cam)
                self._item_rows[(cam, e.item)] = row
                return row
        seen = [(score, -row["seen_ms"], k) for k, row in enumerate(rows) if row["until_ms"] is None and cam not in row["holding"]
                for score in [self._seen_together(row, cam, e.item)] if score is not None]
        if seen:
            row = rows[max(seen)[2]]
            self._item_rows[(cam, e.item)] = row
            row["holding"].append(cam)
            row["cam"] = "both"
            self._rename_item(row, book)
            return row
        return None

    def _rename_item(self, row: dict, book) -> None:
        """장부 한 줄의 종류 = 그 물건을 본 카메라들이 읽은 것을 합쳐 가장 많은 것."""
        reads: Counter = Counter()
        for (cam, n), r in self._item_rows.items():
            if r is row:
                reads.update((self.items if cam == "overview" else self.items_detail).items[n].reads)
        if not reads:
            return
        best, n = reads.most_common(1)[0]
        if best != row["name"] and n > reads[row["name"]] and book.rename_held(row["item"], best):
            row["name"] = best

    def _settle_held(self) -> None:
        """방금 넘긴 선반 방문이 덮는 '든 것'을 지운다 — 그 방문의 개수 · 주인이 대신한다 (방문을 장부에 넣기 바로 전에 부른다)."""
        settled, self._settled = self._settled, []
        slack = self.config.event_tolerance_seconds * 1000.0   # 방문의 시작(선반 카메라가 본 가림)과 전체 카메라 시각의 어긋남 (3차 C02: 0.3초 앞)
        self._covered += [(start_ms - slack, end_ms + self.visit_delay_ms, end_ms) for start_ms, end_ms in settled]
        put_back, self._put_back = self._put_back, []
        for start_ms, end_ms in put_back:
            # 방문이 돌려놓음을 확인했다 (센서 · 선반 지도가 뺀다) — 그 시간에 카메라가 본 '놓음'은 진짜이니 다시 보면 새 물건이다
            for row in self.held:
                for cam, ms in list(row.get("left", {}).items()):
                    if start_ms - slack <= ms <= end_ms + self.visit_delay_ms:
                        del row["left"][cam]
        book = getattr(self.risk, "book", None)
        if book is None or not self.held:
            return
        for start_ms, end_ms in settled:
            gone = book.drop_held(start_ms - slack, end_ms + self.visit_delay_ms)
            for h in gone:
                for row in self.held:
                    if (row["until_ms"] is None and row["counted"] and row.get("cam") != "sensor"
                            and row["seen_ms"] == h.seen_ms and row["name"] == h.name):
                        row["until_ms"] = end_ms
            for row in self.held:
                # 센서가 대신 세게 된 카메라 줄 — 센서 기록이 방문이 끝난 뒤에 왔으면 그 줄은 방문 끝까지만이다 (그 뒤는 방문의 개수)
                if (row.get("by") == "sensor" and row["until_ms"] is not None and row["until_ms"] > end_ms
                        and start_ms - slack <= row["seen_ms"] <= end_ms + self.visit_delay_ms):
                    row["until_ms"] = end_ms

    # ------------------------------------------------------------------ 센서 기록이 온 순간 먼저 세기 (fusion.sensor_instant)

    def _sensor_counts_kind(self, name: str) -> bool:
        """센서가 그 종류를 지금 세고 있나 — 그 종류의 센서 줄이 아직 방문으로 안 바뀌고 남아 있다."""
        return any(r["until_ms"] is None and r["name"] == name for rows in self._sensed.values() for r in rows)

    def _count_sensed(self, frame: Frame) -> None:
        """센서 기록이 온 순간 그 개수를 손님 장부에 먼저 넣는다 (규칙은 설정 fusion.sensor_instant 의 설명)."""
        book = getattr(self.risk, "book", None)
        kinds = self.config.sensor_kinds
        if book is None or not kinds:
            return
        now = frame.pts_ms
        for i, s in enumerate(self.fuser.sensors):
            if i in self._sensed or s.time_ms > now:
                continue
            rows = self._sensed[i] = []
            kind = kinds.get(s.slot)
            removed, added = self.fuser._sensor_counts([s])
            if kind is None or i in self.fuser._sensor_used or not (removed or added):
                continue   # 판정에 안 쓰는 레인 · 선반 방문이 이미 묶어 간 기록 · 개수 변화가 없는 기록
            for k in range(removed + added):
                row = {"pid": -1, "name": kind, "seen_ms": s.at_ms, "ms": now, "counted": False, "why": "", "until_ms": None,
                       "cam": "sensor", "count": 1 if k < removed else -1, "sensor": (i, k), "lane": s.slot}
                rows.append(row)
                self.held.append(row)
        live = [r for rows in self._sensed.values() for r in rows if r["until_ms"] is None]
        if not live:
            return
        # 센서가 세고 있는 종류는 카메라가 손에서 보고 먼저 센 줄을 지운다 — 센서가 대신 센다. 장면마다 다시 본다: 카메라 줄의 종류는
        # 읽기가 쌓이며 바뀐다 (5차 N11: 든 물건 둘의 종류가 서로 바뀌어 읽혔다). 지운 줄은 '누가 들었나'의 근거로 남는다
        sensed = {r["name"] for r in live}
        for row in self.held:
            if (row.get("item") is not None and row["counted"] and row["until_ms"] is None and row["name"] in sensed
                    and row.get("end") != "놓음" and book.remove_held(row["item"])):
                row["until_ms"], row["by"] = now, "sensor"
        # 주인 — 장면마다 다시 본다: 든 사람이 뒤에 보이면 그 사람에게 옮긴다 (선반 방문이 끝나면 방문이 정한다)
        for row in live:
            if row.get("backed"):
                continue
            s = self.fuser.sensors[row["sensor"][0]]
            early = s.at_ms - self.config.event_tolerance_seconds * 1000.0 - s.lag_ms(self.config.sensor_lag_seconds)
            owner, how, backed, sure = self._sensed_owner(row, s, early, live, book)
            if owner is None:
                if not row["counted"]:
                    row["why"] = f"주인 미정 — {how}"
                continue
            if row["counted"]:
                if owner == book.resolve(row["pid"]):
                    # 먼저 정해 둔 주인의 손에서 그 종류를 봤다 — 두 근거가 같은 사람이다 (근거는 든 것을 본 쪽으로 적는다)
                    row.update(backed=backed, sure=bool(row.get("sure")) or sure, how=how)
                    continue
                # 다른 손님 손에서 그 종류를 봤다 — 그 손님에게 옮긴다. 먼저 정해 둔 줄은 여기서 끝나고 새 줄이 잇는다
                book.drop_sensed({row["sensor"][0]}, row["sensor"][1])
                row["until_ms"], row["end"] = now, "옮김"
                row = {k: v for k, v in row.items() if k != "end"} | {"until_ms": None}
                self._sensed[row["sensor"][0]].append(row)
                self.held.append(row)
            book.add_held(HeldItem(owner, row["name"], self.fuser.overview_axis.to_frame(early), frame.index, s.at_ms,
                                   None, row["count"], row["sensor"]), now)
            row.update(pid=owner, counted=True, why="", how=how, backed=backed, sure=sure, ms=now)

    def _locked(self, sensor: list[SensorEvent]) -> list[tuple[str, int, float]]:
        """그 센서 기록들의 꺼냄 가운데 **꺼낸 순간에 주인을 확실히 정해 둔 것** → [(종류, 손님, 센서 시각 ms), …] (후속 103).
        선반 방문 · 센서만의 방문이 그 기록을 묶어 갈 때 부른다 (ShelfEventFuser.locked) — 그 물건의 주인은 방문 끝에 다시 정하지 않는다."""
        book = getattr(self.risk, "book", None)
        if book is None:
            return []
        out = []
        for s in sensor:
            i = next((i for i, x in enumerate(self.fuser.sensors) if x is s), None)
            for row in self._sensed.get(i, ()):
                if row["until_ms"] is None and row["count"] > 0 and row["counted"] and row["pid"] > 0 and row.get("sure"):
                    out.append((row["name"], book.resolve(row["pid"]), s.at_ms))
        return out

    def _put_owners(self, sensor: list[SensorEvent]) -> list[tuple[str, int, bool]]:
        """그 센서 기록들의 되돌림 가운데 **그 순간 누가 놓았는지 정해 둔 것** → [(종류, 손님, 확실한가), …] (후속 104).
        확실 = 그 순간 칸에 손이 닿은 사람이 한 명. 선반 방문 · 센서만의 방문이 그 기록을 묶어 갈 때 부른다 (ShelfEventFuser.put_by)."""
        book = getattr(self.risk, "book", None)
        if book is None:
            return []
        out = []
        for s in sensor:
            i = next((i for i, x in enumerate(self.fuser.sensors) if x is s), None)
            for row in self._sensed.get(i, ()):
                if row["until_ms"] is None and row["count"] < 0 and row["counted"] and row["pid"] > 0:
                    out.append((row["name"], book.resolve(row["pid"]), bool(row.get("sure"))))
        return out

    def _locked_count(self, pid: int, name: str, until_ms: float, book) -> int:
        """그 손님의 그 종류 가운데 꺼낸 순간에 주인으로 확실히 정해 둔 개수 (until_ms 까지의 센서 기록) — 방문에 넘긴 것 + 아직 방문 전인 것."""
        n = sum(1 for ms, p, k in self.fuser.locked_units if k == name and ms <= until_ms and book.resolve(p) == pid)
        return n + sum(1 for rows in self._sensed.values() for r in rows
                       if r["until_ms"] is None and r["count"] > 0 and r["counted"] and r.get("sure") and r["name"] == name
                       and r["seen_ms"] <= until_ms and r["pid"] > 0 and book.resolve(r["pid"]) == pid)

    def _sensed_owner(self, row: dict, s: SensorEvent, early: float, live: list[dict],
                      book) -> tuple[int | None, str, bool, bool]:
        """센서 기록 한 개의 주인 → (손님, 근거, 든 것으로 받쳐졌나, 확실한가). 못 정하면 (None, 까닭, False, False).

        확실한가 (후속 103) — 꺼냄: 그 종류를 손에 든 것을 본 손님이 **한 명뿐**이었거나 (아직 센서 기록과 안 맞춘 든 줄의
        주인이 한 명), 그 순간 칸에 손이 닿은 사람이 한 명이었다. 그 종류를 든 손님이 여럿이거나 '선반 앞 한 명'으로만 정한 것은 확실하지
        않다. 확실한 것은 방문이 끝날 때 주인을 다시 정하지 않는다 (_locked).
        되돌림 (후속 104): 그 순간 칸에 손이 닿은 사람이 한 명이면 확실. 방문은 놓은 것을 그 순간 정한 손님의 몫에 적는다 (_put_owners).

        꺼냄: 그 종류를 손에 든 것을 카메라가 본 사람 (센서가 지운 카메라 줄의 주인을 물려받는다 — 이 방문에서 센서 몫을 덜 받은 사람부터,
        먼저 든 줄부터). 선반 방문이 끝날 때의 기준과 같다 (그 종류를 먼저 든 사람). 아직 아무도 든 것을 못 봤으면 그 순간 손이 칸에 닿은
        사람이 한 명 → 선반 앞에 한 명 (센서만의 방문과 같은 순서) 으로 먼저 정해 두고, 든 사람이 보이면 그 사람으로 바꾼다.
        되돌림: 손이 닿은 한 명 → 선반 앞 한 명 → 그 종류를 가진 선반 앞 손님이 한 명."""
        if row["count"] > 0:
            given = Counter(book.resolve(r["pid"]) for r in live if r.get("backed") and r["count"] > 0 and r["name"] == row["name"])
            holds = [r for r in self.held
                     if r.get("item") is not None and r["name"] == row["name"] and r["pid"] > 0 and r.get("end") != "놓음"
                     and "sensed" not in r and (r.get("by") == "sensor" or (r["counted"] and r["until_ms"] is None))]
            if holds:
                best = min(holds, key=lambda r: (given[book.resolve(r["pid"])], r["seen_ms"]))
                best["sensed"] = row["sensor"]
                return book.resolve(best["pid"]), "그 종류를 손에 든 사람", True, len({book.resolve(r["pid"]) for r in holds}) == 1
        if row["counted"]:
            return None, "", False, False   # 먼저 정해 둔 주인 그대로 — 든 사람이 보일 때까지
        late = s.at_ms + self.config.event_tolerance_seconds * 1000.0
        touched = {book.resolve(p) for p in self.fuser._touch_owners(early, late, self.fuser.slot_shelf.get(s.slot, s.slot))}
        if len(touched) == 1:
            return touched.pop(), "손-칸 접촉", row["count"] < 0, True
        there = {book.resolve(p) for p in self.fuser.present(early, late)}
        if len(there) == 1:
            return there.pop(), "선반 앞 한 명", row["count"] < 0, False
        if row["count"] > 0:
            return None, f"선반 앞 {len(there)}명 · 그 종류를 든 사람을 아직 못 봄", False, False
        have = [p for p in there if p in book.customers and book.customers[p].picked_kinds().get(row["name"], 0) > 0]
        if len(have) == 1:
            return have[0], "그 종류를 가진 손님이 한 명", True, False
        return None, f"선반 앞 {len(there)}명 · 그 종류를 가진 손님 {len(have)}명", False, False

    # ------------------------------------------------------------------ 레인의 상품이 아닌 것이 놓였나 (fusion.lane_kind_check)

    def _kind_event(self, e: dict) -> None:
        """선반 물품 종류 검사가 낸 것 하나 (어긋남 · 바로잡힘) 를 기록(kind_finds)에 적는다. 어긋남이면 그 사이 선반 앞에 있던 손님도
        함께 적는다 — 기록일 뿐 그 손님의 판정은 안 바뀐다."""
        lanes = [lane for lane, k in self.config.sensor_kinds.items() if k == e["expected"]]
        lane = lanes[0] if len(lanes) == 1 else "선반"      # 그 종류의 센서 레인이 하나면 그 이름으로 (레인 구역은 안 쓴다)
        row = {"ms": e["ms"], "confirmed_ms": e["confirmed_ms"], "lane": lane, "kind": e["expected"], "seen": e["seen"],
               "pid": -1, "pids": [], "what": e["what"], "box": list(e["box"]),
               "why": f"선반 카메라가 그 자리의 물건을 {self.config.shelf_kind_hold_seconds:g}초 이어서 그 종류로 읽음"}
        if e["what"] != "wrong":
            self.kind_finds.append(row)
            return
        book = getattr(self.risk, "book", None)
        people: list[int] = []
        if book is not None and e["start_ms"] is not None and e["end_ms"] is not None:
            people = sorted({book.resolve(p) for p in self.fuser.present(e["start_ms"], e["end_ms"])})
        row["pids"], row["pid"] = people, people[0] if len(people) == 1 else -1
        for a in self.kind_finds:
            # 같은 일을 센서 + 장부 근거(_lane_check)가 먼저 적었으면 거기에 보탠다
            if a.get("what", "wrong") == "wrong" and a["kind"] == e["expected"] and a.get("seen") in (None, e["seen"]) \
                    and e["start_ms"] is not None and e["start_ms"] <= a["ms"] <= e["confirmed_ms"]:
                a.update({k: v for k, v in row.items() if k not in ("ms", "pid", "why")}, seen=e["seen"],
                         why=a["why"] + " · " + row["why"])
                return
        self.kind_finds.append(row)

    def _lane_check(self, fused: ShelfVisit, shares: list[ShelfVisit], used: list[int], start_ms: float,
                    end_ms: float) -> ShelfVisit:
        """방금 만든 방문(fused + 사람별로 나눈 나머지 shares)이 묶은 센서 기록(used) 가운데 놓음을 본다 — 그 레인의 상품이 아닌 것이
        놓였으면 그 놓음의 종류를 카메라가 본 것으로 바꾼 방문을 돌려주고 기록(kind_finds)에 적는다 (규칙은 설정 fusion.lane_kind_check 의 설명)."""
        book = getattr(self.risk, "book", None)
        kinds = self.config.sensor_kinds
        if not self.config.lane_kind_check or book is None or not kinds or not used:
            return fused
        put: list[tuple[str, str, float]] = []      # 놓음 하나마다 (레인, 레인의 상품, 기록 시각)
        took: Counter = Counter()                   # 이 방문에서 센서 레인에서 꺼낸 것
        for i in used:
            s = self.fuser.sensors[i]
            kind = kinds.get(s.slot)
            removed, added = self.fuser._sensor_counts([s])
            if kind is None:
                continue
            took[kind] += removed
            put += [(s.slot, kind, s.at_ms)] * added
        if not put:
            return fused
        # ① 장부: 그 방문에 있던 손님들이 가진 것 (센서로 먼저 센 줄은 뺀다 — 이 방문의 꺼냄 · 놓음이 이미 들어 있다)
        people = {book.resolve(p) for p in self.fuser.present(start_ms, end_ms)}
        people |= {book.resolve(v.person_id) for v in [fused, *shares] if v.person_id > 0}
        have: Counter = Counter(took)
        for p in people:
            c = book.customers.get(p)
            if c is not None:
                have.update({k: n for k, n in replace(c, held=[h for h in c.held if h.sensor is None]).picked_kinds().items() if n > 0})
        # ② 선반 물품 종류 검사: 이 방문이 시작된 뒤 그 레인의 상품 자리에 다른 종류가 선 것을 선반 카메라가 확인했다
        stood: dict[str, list[str]] = {}
        if self.kinds is not None:
            for e in self.kinds.events:
                if e["what"] == "wrong" and e["ms"] >= start_ms:
                    stood.setdefault(e["expected"], []).append(e["seen"])
        wrong: list[tuple[str, str, str | None, float, str]] = []
        for lane, kind, ms in put:
            if stood.get(kind):
                wrong.append((lane, kind, stood[kind].pop(0), ms, "선반 카메라가 그 자리에 다른 종류가 선 것을 봄"))
            elif have[kind] > 0 or have[UNKNOWN_KIND] > 0:
                key = kind if have[kind] > 0 else UNKNOWN_KIND
                have[key] -= 1                      # 가진 것을 도로 놓았다
            elif people:
                wrong.append((lane, kind, None, ms, "그 방문의 손님 누구도 그 종류를 가진 적이 없음"))
            # 그 방문에 누가 있었는지 모르면 (선반 앞에서 본 손님이 없다) 장부로는 말할 수 없다 — 걸지 않는다
        if not wrong:
            return fused
        # 놓은 것은 나눈 몫(shares)에 적혀 있을 수도 있다 (후속 104) — 그 종류의 놓음이 적힌 방문을 찾아 거기서 고친다
        parts = [fused, *shares]
        kinds_of = [list(v.added_kinds) for v in parts]
        dropped = [0] * len(parts)
        by_sensor = Counter(kind for _, kind, _ in put)
        texts = []
        for lane, kind, other, ms, why in wrong:
            at = next((k for k, names in enumerate(kinds_of) if kind in names), None)
            added = kinds_of[at] if at is not None else []
            if kind in added and other is not None and added.count(other) > by_sensor[other]:
                # 카메라가 본 그 놓음이 이미 따로 세어져 있다 (센서보다 더 본 것으로) — 센서의 놓음과 같은 물건이다. 한 번만 센다
                added.remove(kind)
                dropped[at] += 1
            elif kind in added:
                added[added.index(kind)] = other or UNKNOWN_KIND
            texts.append(f"{lane} ({kind} 자리) 에 {other or '다른 물품'}")
            if any(a.get("what", "wrong") == "wrong" and a["kind"] == kind and a.get("seen") == other and a["ms"] >= start_ms
                   for a in self.kind_finds if other is not None):
                continue                            # 선반 물품 종류 검사가 이미 적었다 — 방문의 종류만 고친다
            who = parts[at].person_id if at is not None else fused.person_id      # 그 놓음이 적힌 몫의 손님
            self.kind_finds.append({"ms": ms, "lane": lane, "kind": kind, "seen": other, "pid": who, "why": why,
                                    "what": "wrong"})
        for k in range(1, len(parts)):
            if tuple(kinds_of[k]) != tuple(parts[k].added_kinds):
                shares[k - 1] = replace(parts[k], added=parts[k].added - dropped[k], added_kinds=tuple(kinds_of[k]))
        return replace(fused, added=fused.added - dropped[0], added_kinds=tuple(kinds_of[0]),
                       detail=fused.detail + " / 레인의 상품과 다른 물품이 놓임: " + ", ".join(texts))

    def _sensor_only(self, now_ms: float, hold: list | None = None) -> list[ShelfVisit]:
        """센서만의 방문 (ShelfEventFuser.sensor_only) + 레인의 상품이 아닌 것이 놓였는지 확인."""
        before = set(self.fuser._sensor_used)
        visits = self.fuser.sensor_only(now_ms, hold)
        used = sorted(self.fuser._sensor_used - before)    # 방문 하나가 센서 기록 하나 — 같은 순서다
        if len(used) != len(visits):
            return visits
        tol = self.config.event_tolerance_seconds * 1000.0
        out = []
        for i, v in zip(used, visits):
            s = self.fuser.sensors[i]
            out.append(self._lane_check(v, [], [i], s.at_ms - tol - s.lag_ms(self.config.sensor_lag_seconds), s.at_ms + tol))
        return out

    def _settle_sensed(self) -> None:
        """센서 기록을 묶은 방문(선반 방문 · 센서만의 방문)이 방금 나왔다 — 그 기록으로 먼저 센 것을 지운다. 방문이 대신한다
        (방문을 장부에 넣기 바로 전에 부른다)."""
        gone = {i for i, rows in self._sensed.items() if i in self.fuser._sensor_used and any(r["until_ms"] is None for r in rows)}
        if not gone:
            return
        book = getattr(self.risk, "book", None)
        if book is not None:
            book.drop_sensed(gone)
        for i in gone:
            s = self.fuser.sensors[i]
            # 센서만의 방문은 기록 시각 + 허용 시간까지를 덮는다 (ShelfEventFuser.sensor_only)
            end = self._sensor_end.get(i, s.at_ms + self.config.event_tolerance_seconds * 1000.0)
            for row in self._sensed[i]:
                if row["until_ms"] is None:
                    row["until_ms"] = max(end, row["ms"])   # 방문이 끝난 뒤에 온 기록 (4차 N04) — 센 순간보다 앞에서 끝나지 않는다

    def _standing(self, identities: list[IdentityObservation]) -> list[IdentityObservation]:
        """발(상자 아래 가운데)이 화면의 선반 영역 밖인 사람만 — 선반 위 상품 포장의 사람 그림에 관절이 잡힌
        가짜 사람을 뺀다 (2차 N8-2 18.5초: 사람이 없는데 선반 안에 손목 둘)."""
        from ..zones.geometry import contains_point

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

    def _count_ready(self, end_ms: float, until_ms: float) -> bool:
        """전체 카메라 개수를 쓰는 중이면: 방문 뒤의 개수를 봤거나, 더 기다릴 시간(overview_count_wait_seconds)이 지났나."""
        if self.counter is None or not self.counter.fed or self.counter.ready(end_ms) or self.config.count_source != "overview":
            return True
        return end_ms <= until_ms - self.config.overview_count_wait_seconds * 1000.0

    VISIT_DELAY_MS = 1500.0
    """선반 방문은 끝나고 이만큼 기다렸다 넘긴다 — 칸 그림 비교 결과(같은 무렵 확정)를 함께 붙이려고."""

    def _release(self, until_ms: float, visits_until_ms: float | None = None) -> tuple[list[TakeCandidate], list[ShelfVisit]]:
        visits_until_ms = until_ms if visits_until_ms is None else visits_until_ms
        takes, keep = [], []
        for end_ms, take in self._pending_takes:
            if end_ms <= until_ms:
                fused = self.fuser.detail_take(take)
                if fused is None:
                    self.unowned_takes += 1
                else:
                    takes.append(fused)
            else:
                keep.append((end_ms, take))
        self._pending_takes = keep
        visits, keepv = [], []
        self._waiting = []
        for item in self._pending_visits:
            end_ms, visit, start_ms, stop_ms = item
            if end_ms <= visits_until_ms and not self._count_ready(end_ms, visits_until_ms):
                # 평소라면 지금 넘겼을 방문 — 그때 묶였을 센서 기록이 그 사이 '센서만의 방문'으로 나가지 않게 적어 둔다
                self._waiting.append((start_ms, stop_ms, visit.shelf))
                keepv.append(item)
            elif end_ms <= visits_until_ms:
                used = set(self.fuser._sensor_used)
                fused = self.fuser.detail_visit(visit, start_ms, stop_ms)
                for i in self.fuser._sensor_used - used:
                    self._sensor_end[i] = stop_ms
                self._settled.append((start_ms, stop_ms))
                shares = self.fuser.take_shares()    # 든 사람별로 나눈 방문의 나머지 몫 (fusion.overview_owner)
                if any(v.added > 0 for v in [fused, *shares]):   # 놓은 것은 나눈 몫에 있을 수도 있다 (후속 104)
                    self._put_back.append((start_ms, stop_ms))
                fused = self._lane_check(fused, shares, sorted(self.fuser._sensor_used - used), start_ms, stop_ms)
                visits.append(fused)
                visits += shares
                if self.config.unchanged_clears_all and fused.removed == 0 and fused.added == 0                         and fused.slot_change is None:
                    # 물건 탐지도 칸 그림도 '그대로'인 방문: 그 시간 선반 앞에 있던 다른 손님의 손 뻗기도
                    # 아무것도 안 가져간 것이다 (설계 M-7 — 둘 다 그대로일 때만 집기를 지운다)
                    for other in self.fuser.present(start_ms, stop_ms) - {fused.person_id}:
                        visits.append(replace(fused, person_id=other, detail=fused.detail + " (함께 있던 손님)"))
            else:
                keepv.append(item)
        self._pending_visits = keepv
        return takes, visits
