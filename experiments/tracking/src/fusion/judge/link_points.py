"""DualJudge 의 한 부분 — 두 화면의 사람 짝 (CrossViewLinker) 에 넘길 값을 화면 좌표에서 구한다.

    floor_point       사람의 발을 바닥 cm 로 (발목이 안 보이면 상자 아래에서 뻗는 반직선)
    detail_band       진열대 카메라 사람 상자 → 선반 앞 띠 위치 (2차의 방식)
    _link_candidate   이 매장 카메라 표본이 그 신원을 짝 후보로 만들어도 되나 (fusion.link_customers_only)
    _shelf_checkout   진열대 카메라가 본 발이 계산대 구역 안인지를 손님 장부에 알린다

이 파일의 상태: 없음 (설정 · 바닥 지도만 읽는다)
"""

from __future__ import annotations

from ...core.types import IdentityObservation, ZoneType
from ...zones.floor import FloorMap, foot_pixel


class LinkPoints:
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

    def detail_band(self, bbox) -> float:
        a, b = self.band_map
        if self.detail_point is not None:
            return a * self.detail_point(bbox, self.detail_width) + b
        return a * ((bbox[0] + bbox[2]) / 2.0 / self.detail_width) + b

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
