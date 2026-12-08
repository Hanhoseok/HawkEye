"""선반 물품 종류 검사 — 선반 카메라가 본 선반의 물건 전체에서 '그 자리의 종류가 아닌 것'이 서 있는지 본다 (fusion.shelf_kind_check, 후속 97).

사용자 설계 (2026-12-07):
    - 레인 맨 앞 물건만이 아니라 선반에 있는 물건 전체를 본다 (선반 카메라).
    - 선반 앞에 사람이 있다가 없어질 때마다 판정한다.
    - 상품 모델이 잠깐 틀리게 읽는 것(깜빡임)은 무시하고, 오래 유지된 종류를 진짜 종류로 본다.

하는 일:
    1. 자리: 상품 상자를 자리(Spot)로 묶는다 — 앞 장면의 자리 상자와 겹침(IoU)이 절반 이상이면 같은 자리. 뒤 상품의 '윗부분만' 상자와 '전체' 상자가
       두 자리로 갈라져도 괜찮다 (개수를 세지 않고 종류만 본다). 앞 · 뒤 상품이 한 자리로 합쳐지는 쪽이 나쁘다 (종류가 다르면 읽기가 오락가락한다).
    2. 종류: 한 자리가 같은 종류로 hold_seconds 만큼 **이어서** 읽혀야 그 자리의 종류로 친다. 그 사이 다른 종류로 읽히면 처음부터 다시 센다.
       선반이 가려진 동안은 보지 않는다 (손 · 든 물건이 섞인다).
    3. 등록: 처음으로 종류가 정해진 물건들이 '그 자리에 있어야 하는 종류'다 (매장 세팅이 끝난 상태 — 녹화본은 영상의 처음).
       나중에 새로 생긴 자리는 가장 가까운 등록 자리의 종류를 물려받는다 (밀어 주는 레인은 뒤 상품이 앞으로 오고 뒤로 밀린다).
    4. 판정: 선반을 가린 사람이 비킬 때마다, 그 뒤 처음으로 hold_seconds 를 채운 종류가 그 자리의 지금 종류다.
       등록된 종류와 다르면 '어긋남'을 낸다 (그 자리에 다시 등록된 종류가 서면 '바로잡힘').
       사람이 다녀가지 않은 동안에는 종류를 다시 정하지 않는다 — 물건은 사람이 없으면 안 바뀐다. 그때 다르게 읽히는 것은 읽기 오류다.

레인 구역(화면 좌표)을 쓰지 않는다. 카메라를 옮기면 등록만 다시 하면 된다.
"""

from __future__ import annotations

from dataclasses import dataclass, field


def _iou(a, b) -> float:
    x1, y1, x2, y2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def _gap(a, b) -> float:
    """두 상자 가운데 사이 거리 ÷ 크기 (크기 = 넓이의 제곱근 평균)."""
    ax, ay, bx, by = (a[0] + a[2]) / 2, (a[1] + a[3]) / 2, (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    size = (max(1.0, (a[2] - a[0]) * (a[3] - a[1])) ** 0.5 + max(1.0, (b[2] - b[0]) * (b[3] - b[1])) ** 0.5) / 2
    return ((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5 / size


def _in_front(front, back) -> bool:
    """front 상자가 back 상자의 앞(카메라 쪽 — 화면에서 더 아래)에 서서 가릴 수 있나: 가로로 절반 넘게 겹치고, 위 · 아래 끝이 모두 더 아래."""
    overlap = min(front[2], back[2]) - max(front[0], back[0])
    return overlap * 2.0 > min(front[2] - front[0], back[2] - back[0]) and front[1] > back[1] and front[3] > back[3]


@dataclass
class Spot:
    """선반 위의 한 자리."""

    id: int
    box: tuple[float, float, float, float]
    born_ms: float
    expected: str | None = None
    """그 자리에 있어야 하는 종류 (등록). 아직 못 정했으면 None."""
    kind: str | None = None
    """지금 그 자리에 서 있다고 본 종류 (hold_seconds 를 채운 마지막 종류)."""
    run_kind: str | None = None
    run_start_ms: float = 0.0
    run_read_ms: float = 0.0
    run_clear_ms: float = 0.0
    """지금 이어 읽히는 종류 · 그 처음 시각 · 읽힌 시간의 합 (가려진 동안과 못 찾은 장면은 안 더한다) · 처음 읽힌 때까지 선반을 본 시간의 합."""
    last_ms: float = 0.0
    due: int = 0
    """아직 판정하지 않은 가장 이른 방문(가림)의 번호. 0 = 판정할 것이 없다 (사람이 다녀가지 않았다)."""
    wrong: bool = False
    """지금 어긋난 것으로 알려 둔 자리."""
    inherited: int | None = None
    """새로 생긴 자리가 종류를 물려받은 등록 자리 번호."""


@dataclass
class Episode:
    """선반이 가려진 한 번 (사람이 선반 앞에 있다가 없어짐)."""

    id: int
    start_ms: float
    end_ms: float | None = None


class ShelfKindWatch:
    IOU = 0.5
    """같은 자리로 보는 상자 겹침. 흔히 쓰는 절반 — 촬영에 맞춘 값이 아니다."""

    def __init__(self, hold_seconds: float, score: float, near: float = 1.0) -> None:
        self.hold_ms = hold_seconds * 1000.0
        self.score = score
        self.near = near
        """새로 생긴 자리가 등록 자리의 종류를 물려받는 거리 (가운데 사이 거리 ÷ 크기). 이보다 멀면 등록된 자리가 아니다 — 판정하지 않는다."""
        self.reset()

    def reset(self) -> None:
        self.spots: list[Spot] = []
        self.episodes: list[Episode] = []
        self.registered_ms: float | None = None
        """등록이 끝난 시각. 그 전에는 판정하지 않는다."""
        self.events: list[dict] = []
        """낸 것 전부 (어긋남 · 바로잡힘)."""
        self._blocked = False
        self._last_ms: float | None = None
        self._clear_ms = 0.0
        self._next = 1
        self.inherit_gaps: list[float] = []
        self.reveals: list[dict] = []
        """뒤 자리에서 옆 줄의 종류가 읽혀 판정하지 않은 것 (보기 · 재기용)."""
        self.longest_flicker_ms = 0.0
        """등록된 종류와 다르게 이어 읽혔지만 hold_seconds 를 못 채우고 끝난 것 가운데 가장 긴 것 (재기용)."""

    # -- 상태 ---------------------------------------------------------------------------------------------------------
    @property
    def standing(self) -> list[Spot]:
        """지금 어긋난 채 서 있는 자리들."""
        return [s for s in self.spots if s.wrong]

    def _episode(self, n: int) -> Episode | None:
        return self.episodes[n - 1] if 0 < n <= len(self.episodes) else None

    def _revealed(self, s: Spot, label: str) -> bool:
        """자리 s 에서 등록된 종류가 아닌 label 이 읽혔다 — '옆 줄의 물건이 드러난 것'으로 설명되나.
        s 가 다른 등록 자리의 뒤에 있고 (앞에 선 것이 가리던 자리), label 로 등록된 자리가 물건 하나 크기 안에 있으면 그렇다.
        맨 앞 자리(앞에 선 등록 자리가 없다)는 드러날 것이 없다 — 늘 판정한다."""
        solid = [o for o in self.spots if o is not s and o.expected is not None and o.inherited is None]
        if not any(_in_front(o.box, s.box) for o in solid):
            return False
        return any(o.expected == label and _gap(o.box, s.box) <= self.near for o in solid)

    # -- 한 장면 -------------------------------------------------------------------------------------------------------
    def update(self, now_ms: float, products: list | None, blocked: bool, region=None) -> list[dict]:
        """선반 카메라 한 장면. products = [[종류, x1, y1, x2, y2, 점수], …] (None = 이 장면은 상품을 안 찾았다),
        blocked = 지금 선반이 가려져 있나, region = 선반 자리 (x1, y1, x2, y2) — 주면 가운데가 그 안인 상자만 본다.
        이번 장면에 새로 난 어긋남 · 바로잡힘을 돌려준다."""
        dt = 0.0 if self._last_ms is None else max(0.0, now_ms - self._last_ms)
        self._last_ms = now_ms
        if blocked:
            if not self._blocked:
                self._blocked = True
                self.episodes.append(Episode(len(self.episodes) + 1, now_ms))
            return []
        if self._blocked:
            self._blocked = False
            ep = self.episodes[-1]
            ep.end_ms = now_ms
            for s in self.spots:
                # 사람이 다녀갔다 — 모든 자리를 다시 본다. 이어 읽던 것은 버린다 (가려진 사이 물건이 바뀌었을 수 있다)
                s.due = s.due or ep.id
                s.run_kind, s.run_read_ms, s.run_clear_ms = None, 0.0, self._clear_ms
        if products is None:
            return []
        self._clear_ms += dt
        out: list[dict] = []
        taken: set[int] = set()
        boxes = []
        for label, x1, y1, x2, y2, score in sorted(products, key=lambda p: -p[5]):
            if score < self.score:
                continue
            if region is not None and not (region[0] <= (x1 + x2) / 2 <= region[2] and region[1] <= (y1 + y2) / 2 <= region[3]):
                continue
            box = (float(x1), float(y1), float(x2), float(y2))
            if any(_iou(box, other) >= self.IOU for _, other in boxes):
                continue             # 같은 물건에 상자가 둘 (종류만 다르게 겹쳐 잡힘) — 점수 높은 쪽만 읽는다
            boxes.append((label, box))
        for label, box in boxes:
            best, best_iou = None, self.IOU
            for s in self.spots:
                if s.id in taken:
                    continue
                v = _iou(s.box, box)
                if v >= best_iou:
                    best, best_iou = s, v
            if best is None:
                best = Spot(self._next, box, now_ms, due=len(self.episodes) if self.registered_ms is not None else 0)
                self._next += 1
                self.spots.append(best)
            taken.add(best.id)
            best.box = tuple(0.8 * a + 0.2 * b for a, b in zip(best.box, box))
            best.last_ms = now_ms
            self._read(best, label, now_ms, dt, out)
        if self.registered_ms is None and self._clear_ms >= self.hold_ms and any(s.kind for s in self.spots):
            # 등록: 지금까지 종류가 정해진 물건들이 '그 자리에 있어야 하는 종류'다
            self.registered_ms = now_ms
            for s in self.spots:
                s.expected, s.due = s.kind, 0
        self.events += out
        return out

    def _read(self, s: Spot, label: str, now_ms: float, dt: float, out: list[dict]) -> None:
        if s.run_kind != label:
            if s.run_kind is not None and s.expected is not None and s.run_kind != s.expected:
                self.longest_flicker_ms = max(self.longest_flicker_ms, s.run_read_ms)
            s.run_kind, s.run_start_ms, s.run_read_ms, s.run_clear_ms = label, now_ms, 0.0, self._clear_ms
            return
        s.run_read_ms += dt
        if s.expected is not None and label != s.expected and not s.wrong:
            self.longest_flicker_ms = max(self.longest_flicker_ms, s.run_read_ms)
        if s.run_read_ms < self.hold_ms:
            return
        if s.run_read_ms * 2.0 < self._clear_ms - s.run_clear_ms:
            return                   # 드문드문 보인다 (본 시간의 절반도 안 읽힘) — 깜빡이는 것은 종류로 치지 않는다
        if self.registered_ms is None:
            s.kind = label          # 등록 전: 종류만 정해 둔다
            return
        if s.expected is None and s.kind is None:
            if not s.due:
                # 등록 뒤 아무도 다녀가지 않았는데 처음 종류가 정해졌다 — 늦게 잡힌 원래 물건이다. 그 종류로 등록한다
                s.kind = s.expected = label
                return
            # 사람이 다녀간 뒤 새로 생긴 자리 — 가장 가까운 등록 자리의 종류를 물려받는다
            near = [(g, o) for o in self.spots if o is not s and o.expected is not None and o.inherited is None
                    for g in [_gap(o.box, s.box)] if g <= self.near]
            if near:
                owner = min(near, key=lambda x: x[0])[1]
                s.expected, s.inherited = owner.expected, owner.id
                self.inherit_gaps.append(round(min(near, key=lambda x: x[0])[0], 2))
        if not s.due:
            return                   # 사람이 다녀가지 않았다 — 종류를 다시 정하지 않는다
        first = self._episode(s.due) if s.due else None
        last = self.episodes[-1] if self.episodes else None
        s.due = 0
        before, s.kind = s.kind, label
        if s.expected is None:
            return
        base = {"spot": s.id, "expected": s.expected, "seen": label, "ms": s.run_start_ms, "confirmed_ms": now_ms,
                "box": tuple(round(v, 1) for v in s.box),
                "start_ms": first.start_ms if first else None, "end_ms": last.end_ms if last else None}
        if label != s.expected and not s.wrong:
            if self._revealed(s, label):
                # 뒤 자리에서 옆 줄의 종류가 읽혔다 — 앞 물건이 빠져 옆 줄의 물건이 드러난 것일 수 있다. 어긋남으로 치지 않는다
                self.reveals.append({**base, "what": "revealed"})
                return
            s.wrong = True
            out.append({**base, "what": "wrong"})
        elif label == s.expected and s.wrong:
            s.wrong = False
            out.append({**base, "what": "restored", "was": before})
