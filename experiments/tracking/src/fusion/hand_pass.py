"""손에서 손으로 넘어가는 순간 — 한 카메라의 상품 상자와 손목으로 '건넴'을 본다 (fusion.handover, 후속 98).

사용자 (2026-12-07): "사람 상자가 닿았는지만 보기에 잘못 탐지된다. 손에서 손으로 넘어가는 순간을 봐야 한다. 매장 카메라 ·
선반 카메라 모두 판단하고, 모든 카메라에서 건넴 판정이 났을 때 건넴으로 인정한다."
사용자 (2026-12-08, 후속 100): "선반 카메라만 넘기는 순간을 볼 때 건넴으로 인정하는 것으로 수정하자." — 카메라마다 보는 것은
그대로고, 인정은 선반 카메라가 본 넘김으로 한다 (DualJudge._passes).

카메라 하나가 보는 '건넴' (PassWatch) — 손에 든 물건 하나를 장면마다 따라가며 그 물건에 닿은 손목을 본다:

  ① 한 사람(A)의 손목만 닿아 있다          — A 가 들고 있다
  ② A 와 다른 사람(B)의 손목이 함께 닿는다   — 넘기는 순간
  ③ B 의 손목만 닿아 있다                  — B 가 들고 있다

①②③ 이 이 순서로 한 물건에서 이어지면 A → B 건넴이다. ② 뒤에 다시 A 만 닿으면 (B 가 손만 댔다) 건넴이 아니다.
'닿는다' = 상품 상자 가운데에서 손목까지가 상자 대각선의 reach 배 안 (든 사람을 정할 때와 같은 기준 — overview_count.holder_of).
선반 위에 놓인 상자는 안 본다 (두 사람이 함께 선반에 손을 뻗은 것은 넘기는 것이 아니다).

못 보는 것: 넘기는 순간이 몸에 가린 카메라 (손목 · 상자가 안 보인다) — 그 카메라는 건넴을 못 본다.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from .overview_count import HOLD_FRAMES, REACH, SCORE, WRIST_CONF, WRISTS, center, iou

SAME_BOX = 0.2
"""종류와 상관없이 이만큼 겹친 상자는 한 물건이다 (item_tracks.SAME_BOX 와 같은 뜻)."""
ON_PLACE = 0.2
"""상자가 선반 위 물건 자리와 이만큼 겹치면 선반 위에 있는 것이다 (item_tracks.ON_PLACE 와 같은 값)."""
LINK = 2.0
"""앞 장면의 상자에서 대각선의 이 배수 안에 있으면 같은 물건이다. 맞춰 정한 값이 아니다."""
GAP_MS = 600.0
"""이만큼 안 보인 물건은 끊는다 (item_tracks.LINK_GAP_MS 와 같은 값)."""


def _diag(box: list) -> float:
    return ((box[3] - box[1]) ** 2 + (box[4] - box[2]) ** 2) ** 0.5 or 1.0


def touching(item: list, people: list, reach: float = REACH) -> list[int]:
    """이 상품 상자에 손목이 닿은 사람들 — 가까운 순. people = [(신원, 사람 상자, 관절 또는 None), …]"""
    cx, cy = center(item)
    diag = _diag(item)
    near = []
    for pid, _, kp in people:
        ds = [((kp[k][0] - cx) ** 2 + (kp[k][1] - cy) ** 2) ** 0.5 for k in WRISTS
              if kp is not None and len(kp) > k and kp[k][2] >= WRIST_CONF]
        if ds and min(ds) / diag <= reach:
            near.append((min(ds) / diag, pid))
    return [pid for _, pid in sorted(near)]


@dataclass
class _Held:
    """손에 든 물건 하나를 이어 본 줄."""

    last: list
    last_ms: float
    holder: int | None = None
    """지금 든 사람 (그 사람의 손목만 닿은 장면이 min_frames 만큼 이어졌다)."""
    run: tuple = (None, 0)
    """(사람, 그 사람의 손목만 닿은 장면이 이어진 수)."""
    shared: dict = field(default_factory=dict)
    """다른 사람 → 든 사람과 함께 닿은 장면들의 때 (든 사람이 다시 혼자 들면 비운다)."""
    reads: Counter = field(default_factory=Counter)


class PassWatch:
    """카메라 하나. update 에 장면을 넣으면 그 장면에서 확정된 건넴을 돌려준다."""

    def __init__(self, min_frames: int = HOLD_FRAMES, reach: float = REACH, score: float = SCORE) -> None:
        self.min_frames, self.reach, self.score = min_frames, reach, score
        self.reset()

    def reset(self) -> None:
        self.live: list[_Held] = []
        self.events: list[dict] = []
        """확정된 건넴: start_ms · end_ms (함께 닿은 처음 · 끝) · ms (확정한 때) · giver · receiver (이 카메라의 신원) · name
        (가장 많이 읽힌 종류) · reads (읽힌 종류별 장면 수) · frames (함께 닿은 장면 수)."""
        self.frames = 0
        """상품 상자를 받은 장면 수 — 0 이면 이 카메라는 판단할 것이 없었다."""

    def update(self, ms: float, items: list, people: list, region, places: list | None = None) -> list[dict]:
        """한 장면. items = [[종류, x1, y1, x2, y2, 점수], …], people = [(신원, 사람 상자, 관절), …], region = 선반 자리 (없으면 안 본다),
        places = 선반 위 물건이 놓여 있던 자리들 (없으면 선반 자리 안의 상자를 선반 위로 본다)."""
        if region is None:
            return []
        self.frames += 1
        boxes: list = []
        for it in sorted((i for i in items if i[5] >= self.score), key=lambda i: -i[5]):
            if all(iou(k, it) < SAME_BOX for k in boxes):
                boxes.append(it)
        seen = []
        for it in boxes:
            if self._on_shelf(it, region, places):
                continue
            who = touching(it, people, self.reach)
            if who:
                seen.append((it, who))
        self.live = [h for h in self.live if ms - h.last_ms <= GAP_MS]
        pairs = sorted((self._far(h, it), i, j) for i, h in enumerate(self.live) for j, (it, _) in enumerate(seen))
        used_h, used_s, out = set(), set(), []
        for far, i, j in pairs:
            if far > LINK or i in used_h or j in used_s:
                continue
            used_h.add(i); used_s.add(j)
            out += self._step(self.live[i], ms, *seen[j])
        for j, (it, who) in enumerate(seen):
            if j not in used_s:
                h = _Held(it, ms)
                self.live.append(h)
                out += self._step(h, ms, it, who)
        self.events += out
        return out

    @staticmethod
    def _far(h: _Held, it: list) -> float:
        a, b = center(h.last), center(it)
        return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5 / max(_diag(h.last), _diag(it))

    @staticmethod
    def _on_shelf(it: list, region, places: list | None) -> bool:
        if places:
            return any(iou(p, it) >= ON_PLACE for p in places)
        cx, cy = center(it)
        return region[0] <= cx <= region[2] and region[1] <= cy <= region[3]

    def _step(self, h: _Held, ms: float, it: list, who: list[int]) -> list[dict]:
        h.last, h.last_ms = it, ms
        h.reads[it[0]] += 1
        if len(who) == 1:
            p = who[0]
            h.run = (p, h.run[1] + 1) if h.run[0] == p else (p, 1)
            if h.run[1] < self.min_frames:
                return []
            if h.holder is None or h.holder == p:
                h.holder, h.shared = p, {}
                return []
            times = h.shared.get(p, [])
            giver, h.holder, h.shared = h.holder, p, {}
            if len(times) < self.min_frames:
                return []       # 함께 닿은 순간을 못 봤다 — 든 사람이 바뀐 것만으로는 건넴이라 하지 않는다
            return [{"start_ms": times[0], "end_ms": times[-1], "ms": ms, "giver": giver, "receiver": p,
                     "name": h.reads.most_common(1)[0][0], "reads": dict(h.reads), "frames": len(times)}]
        h.run = (None, 0)
        if h.holder is not None and h.holder in who:
            for q in who:
                if q != h.holder:
                    h.shared.setdefault(q, []).append(ms)
        return []
