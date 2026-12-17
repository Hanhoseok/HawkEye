"""DualJudge 의 한 부분 — 진열대 카메라의 손 접촉 · 선반 방문을 기다렸다가 주인을 정해 넘긴다.

진열대 카메라의 사건은 두 화면 짝이 그 시간을 덮을 때까지 기다렸다 넘긴다. 센서가 늦게 적는 매장은 그 기록이 올 때까지 더 기다린다.

    _release        때가 된 손 접촉 · 방문을 ShelfEventFuser 로 주인 · 개수를 정해 꺼낸다
    _count_ready    매장 카메라 개수를 쓰는 중이면 방문 뒤의 개수를 봤나
    _sensor_hold    센서 기록을 붙들어 둘 방문들 (그 사이의 기록이 '센서만의 방문' 으로 먼저 나가지 않게)
    _sensor_only    센서만의 방문 (카메라가 방문을 못 본 센서 기록)
    expect_sensors · add_sensor   센서 기록이 실행 중에 들어올 때 (실시간)

이 파일의 상태: _pending_takes · _pending_visits · _waiting · _open_visits · unowned_takes (visit_delay_ms 는 DualJudge.__init__ 이 정한다)
다른 부분에서 쓰는 것: _lane_check (lane_kinds.py), _settled · _put_back (held.py), _sensor_end (sensed.py)
"""

from __future__ import annotations

from dataclasses import replace

from ...core.types import TakeCandidate
from ...risk.customers import ShelfVisit
from ..shelf_events import SensorEvent


class ReleaseQueue:
    def _reset_release(self) -> None:
        """이 부분의 상태를 처음으로."""
        self._pending_takes: list[tuple[float, TakeCandidate]] = []
        """선반 카메라의 손 접촉 가운데 아직 안 넘긴 것 (끝난 때 ms, 손 접촉)."""
        self._pending_visits: list[tuple[float, ShelfVisit, float, float]] = []
        """선반 방문 가운데 아직 안 넘긴 것 (끝난 때 ms, 방문, 시작 ms, 끝 ms)."""
        self._waiting: list[tuple[float, float, str]] = []
        """넘길 때가 됐는데 전체 카메라 개수를 기다리느라 붙들고 있는 방문 (시작 ms, 끝 ms, 선반) — fusion.overview_count 일 때만 생긴다."""
        self._open_visits: list[tuple[float, str]] = []
        """선반 카메라가 알려 준, 아직 안 끝난 방문 (시작 ms — 공통 시각, 선반). fusion.sensor_hold_visits 가 그 사이의 센서 기록을 붙든다."""
        self.unowned_takes = 0

    VISIT_DELAY_MS = 1500.0
    """선반 방문은 끝나고 이만큼 기다렸다 넘긴다 — 칸 그림 비교 결과(같은 무렵 확정)를 함께 붙이려고."""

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

    def _count_ready(self, end_ms: float, until_ms: float) -> bool:
        """전체 카메라 개수를 쓰는 중이면: 방문 뒤의 개수를 봤거나, 더 기다릴 시간(overview_count_wait_seconds)이 지났나."""
        if self.counter is None or not self.counter.fed or self.counter.ready(end_ms) or self.config.count_source != "overview":
            return True
        return end_ms <= until_ms - self.config.overview_count_wait_seconds * 1000.0

    def _sensor_hold(self) -> list[tuple[float, float, str]]:
        """센서 기록을 붙들어 둘 방문들 (시작 ms, 끝 ms, 선반): 전체 카메라 개수를 기다리는 방문 + (fusion.sensor_hold_visits)
        끝났지만 아직 안 넘긴 방문 · 아직 안 끝난 방문 (끝 = 끝 모름)."""
        lag = self.config.sensor_lag_seconds * 1000.0   # 방문이 끝난 뒤 늦게 온 기록도 그 방문이 먼저 볼 수 있게
        hold = [(start_ms, stop_ms + lag, shelf) for start_ms, stop_ms, shelf in self._waiting]
        if self.config.sensor_hold_visits:
            hold += [(start_ms, stop_ms + lag, visit.shelf) for _, visit, start_ms, stop_ms in self._pending_visits]
            hold += [(start_ms, float("inf"), shelf) for start_ms, shelf in self._open_visits]
        return hold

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
