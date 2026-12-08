"""계층 2: 매장 단위 신원 레지스트리.

tracker 의 `lost_track_buffer` 는 **초 단위 짧은 공백**을 메우는 장치다.
고객이 매장에 5분 머무르며 선반 뒤로 스무 번 사라지는 것을 버티게 하려고
버퍼를 키우면, 이미 나간 사람까지 붙잡고 있어 오병합만 늘어난다.
(실측: buffer 30 -> 90 -> 150 으로 키워도 재식별은 복구되지 않았다.
 docs/tracker-comparison.md)

그래서 tracker 위에 계층을 하나 더 둔다.

    [계층 1] tracker            프레임 간 연결. 초 단위 공백 담당.
                 | TrackObservation
    [계층 2] IdentityRegistry   매장 안에 있는 사람들의 외형을 보관.
                                새 track 이 생기면 먼저 대조 -> 기존 신원에 잇거나 신규 입장.
                 | IdentityObservation

이 계층은 **tracker 구현을 전혀 모른다.** `TrackObservation` 만 받으므로
ByteTrack 이든 BoT-SORT 든 그대로 동작한다.

설계상 중요한 점:

* 임베딩은 **매 프레임 뽑지 않는다.** 새 track 의 판정 기간과 주기적 갱신 때만 뽑는다.
* 한 사람당 **템플릿을 여러 개** 보관한다. 같은 카메라 안에서도 사람 크기가
  4~10배 변하므로(docs/scale-limits.md), 하나만 두면 멀리 있을 때와 가까이 있을 때를 잇지 못한다.
* 너무 작은 관측은 **신원 판단에 쓰지 않는다.** 텐서 65px 미만에서는
  탐지 재현율이 43% 이하로 떨어지고 신원이 유실되기 시작한다(docs/scale-limits.md).

## 즉시 판정 + 나중에 합치기 (late merge)

새 track 은 사진 한 장으로 즉시 판정한다. 천장 시점에서는 한 장 비교가 자주 틀려
같은 사람이 새 신원으로 등록된다(MERL train: 같은 사람을 57% 만 이어줌).

판정을 몇 초 보류하고 사진을 모아 평균하면 정확해지지만, 보류하는 동안(person_id = -1)의
행동은 계층 3 이 볼 수 없다. 게다가 연속 프레임은 자세가 거의 같아서 평균해도 별 도움이 안 됐다
(연속 8장 = 0.5초 모아도 67%). 잡음이 상쇄되려면 사진 사이에 시간 간격이 있어야 한다.

그래서 판정은 즉시 하고, 신원마다 0.5초 간격으로 사진을 계속 모은다. 새로 등록된 신원이
10장(약 5초)을 모으면 '그 직전에 사라진 사람'과 평균끼리 다시 비교해 같으면 합친다(88%).

## 임시 신원 (identity.tentative_seconds)

새로 등록한 신원은 '임시'로 시작해, 정해진 시간 동안 연속으로 정식 조건(전체 카메라: 발이 매장 안 바닥)을
채워야 정식 신원이 된다. 임시 신원은 새 track 의 대조 상대·나중에 합치기 상대가 되지 않는다.
번호는 그대로 내보내므로 뒤 계층은 달라지지 않는다 — 가짜 사람(외투·창밖 행인·문 앞 조각)이 보관함에
남아 진짜 손님과 맺어지는 길만 막는다 (C-11).

합친 기록은 `merges` 에 남는다. 이미 내보낸 관측의 person_id 는 바뀌지 않으므로,
뒤 계층(상태·위험 판정)이 이 기록을 받아 두 신원의 이력을 하나로 합쳐야 한다.
`resolve(person_id)` 가 최종 신원을 알려준다.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field, replace

import numpy as np

from ..core.config import IdentityConfig
from ..core.types import Frame, IdentityObservation, TrackObservation

POSE_CONF = 0.5
"""관절을 '보인다'고 치는 신뢰도 하한 (포개진 두 상자의 관절 견주기). 자세 모델은 이보다 낮은 관절의 좌표를 (0, 0) 으로 낸다."""


def _unit(vector: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vector))
    return vector / norm if norm > 0 else vector


@dataclass
class _Person:
    """매장 안에 있는(또는 있었던) 한 사람."""

    person_id: int
    templates: list[np.ndarray] = field(default_factory=list)
    template_heights: list[float] = field(default_factory=list)
    first_seen: int = 0
    last_seen: int = 0
    # 시간 판단은 프레임 번호가 아니라 영상 재생 시각(ms)으로 한다.
    # 프레임 번호는 원본 fps 와 stride 에 따라 같은 값이 다른 시간을 뜻하기 때문이다.
    first_seen_ms: float = 0.0
    last_seen_ms: float = 0.0
    last_template_ms: float = -1e18
    last_bbox: tuple | None = None
    """마지막으로 보인 위치. 위치·시간 근거(stitching)에 쓴다."""

    embedding_sum: np.ndarray | None = None
    embedding_count: int = 0
    recent: deque = field(default_factory=lambda: deque(maxlen=3))
    """최근 사진 몇 장. 판정 직전 신원 확인(recent_consistency)에 쓴다."""

    tentative: bool = False
    """아직 임시 신원인가 (identity.tentative_seconds). 임시면 대조·나중에 합치기 상대가 아니다."""
    promote_since_ms: float | None = None
    """정식 조건을 연속으로 채우기 시작한 시각. 조건이 끊기면 None."""

    def similarity(self, embedding: np.ndarray) -> float:
        """보관 중인 템플릿 중 가장 닮은 것과의 코사인 유사도 (새 track 즉시 판정용)."""
        if not self.templates:
            return -1.0
        return float(max(float(t @ embedding) for t in self.templates))

    def add_template(self, embedding: np.ndarray, height: float, max_templates: int) -> None:
        """템플릿을 보관한다. 가득 차면 크기가 가장 비슷한 것을 대체한다.

        크기가 비슷한 것을 버려야 '멀 때'와 '가까울 때'의 템플릿이 함께 남는다.
        오래된 것부터 버리면 최근 크기로만 쏠려 스케일 변화를 못 견딘다.
        """
        if len(self.templates) < max_templates:
            self.templates.append(embedding)
            self.template_heights.append(height)
            return
        closest = min(
            range(len(self.template_heights)),
            key=lambda i: abs(self.template_heights[i] - height),
        )
        self.templates[closest] = embedding
        self.template_heights[closest] = height

    def add_embedding(self, embedding: np.ndarray) -> None:
        """평균 대표값에 임베딩 하나를 보탠다."""
        if self.embedding_sum is None:
            self.embedding_sum = embedding.astype(np.float64).copy()
        else:
            self.embedding_sum = self.embedding_sum + embedding
        self.embedding_count += 1
        self.recent.append(embedding)

    @property
    def mean(self) -> np.ndarray | None:
        """지금까지 모은 임베딩 전체의 평균. '나중에 합치기'에서 쓰는 대표 외형."""
        if self.embedding_sum is None:
            return None
        return _unit(self.embedding_sum)


class IdentityRegistry:
    """TrackObservation 에 매장 단위 person_id 를 붙인다.

    embedder 는 `embed(frame, boxes) -> (N, D) 정규화된 ndarray` 만 제공하면 된다.
    None 이면 외형 대조 없이 track_id 를 그대로 신원으로 쓴다(비교 실험용).
    """

    def __init__(
        self,
        config: IdentityConfig,
        embedder=None,
        imgsz: int = 640,
    ) -> None:
        self.config = config
        self.embedder = embedder
        self.imgsz = imgsz
        self._promote_check = None
        self.reset()

    def reset(self) -> None:
        self._people: dict[int, _Person] = {}
        self._track_to_person: dict[int, int] = {}
        self._track_last_ms: dict[int, float] = {}
        self._recheck: dict[int, int] = {}
        """오래 끊겼다 되살아나 신원을 다시 판정해야 하는 track -> 그 번호가 갖고 있던 신원."""
        self._alias: dict[int, int] = {}
        self.merges: list[dict] = []
        """나중에 합친 기록. {"from": 없어진 신원, "into": 남은 신원, "frame", "similarity"}.
        "why": "second_box" 가 붙은 것은 포개진 채 태어난 신원을 이어받은 것이다 (_succeed, 후속 105 — similarity 는 태어날 때의 한 장 유사도)"""
        self._next_person_id = 1
        self._min_bbox_px: float | None = None
        self.promotions: list[dict] = []
        """임시 → 정식으로 올린 기록. {"person": 신원, "ms": 시각, "since_ms": 조건을 채우기 시작한 시각}"""
        self.holds: list[dict] = []
        """신원을 주지 않고 보류한 기록. {"track", "ms", "why": "score"(탐지 점수 낮음) | "nested"(신원 있는 상자와 포개짐)}"""
        self._track_last_bbox: dict[int, tuple] = {}
        self._prev_frame_ms: float | None = None
        """바로 앞 장면의 시각. 어떤 track 이 그 장면에 없었으면 '끊겼다 돌아온' 것이다."""
        self._denied: dict[int, int] = {}
        """자리를 건너뛴 track -> 그 번호가 갖고 있던 신원. 신원이 다시 정해질 때까지 그 신원에는 번호·위치 가산점을 주지 않는다."""
        self.jumps: list[dict] = []
        """끊겼다 돌아오며 자리를 건너뛰어 다시 판정하게 된 기록. {"track", "ms", "person": 갖고 있던 신원, "gap_ms"}"""
        self._born_in: dict[int, tuple[int, float]] = {}
        """이미 보이는 신원의 상자에 포개진 채 태어난 새 신원 -> (그 신원, 태어날 때 그 신원과의 생김새 유사도). 그 신원이 곧바로 사라져
        돌아오지 않으면 같은 사람으로 합친다 (_succeed, 후속 105)."""
        self.duplicates: list[dict] = []
        """한 장면에 같은 신원을 가진 상자가 둘 이상이라 신원을 내려놓게 한 기록.
        {"track", "ms", "person", "kept": 신원을 지킨 track, "likeness"·"kept_likeness": 그 신원 평균 외형과의 유사도(못 뽑으면 None)}"""

    def set_promote_check(self, check) -> None:
        """임시 신원을 정식으로 올리는 조건 `check(bbox) -> bool` (예: 발이 매장 안 바닥). None 이면 시간만 본다."""
        self._promote_check = check

    def is_tentative(self, person_id: int) -> bool:
        """아직 임시 신원인가 (합쳐진 신원은 최종 신원 기준)."""
        person = self._people.get(self.resolve(person_id))
        return person is not None and person.tentative

    def resolve(self, person_id: int) -> int:
        """합쳐진 신원이면 최종적으로 남은 신원을 돌려준다."""
        while person_id in self._alias:
            person_id = self._alias[person_id]
        return person_id

    def appearance(self, person_id: int) -> np.ndarray | None:
        """그 손님의 외형 평균(단위 벡터). 카메라 사이 연결의 보조 근거 (설계 M-4). 사진이 없으면 None."""
        person = self._people.get(self.resolve(person_id))
        return person.mean if person is not None else None

    def recent_consistency(self, person_id: int) -> float | None:
        """최근 사진 몇 장의 평균과 그 이전 평균의 유사도.

        추적 번호가 다른 사람에게 옮겨 붙었으면 최근 모습이 이전 모습과 달라져 낮아진다
        (UCF-Crime Shoplifting047: 집기 기록을 가진 번호가 문가의 다른 사람으로 옮겨 붙어 오경보).
        기록이 모자라면 None — 확인할 수 없다는 뜻이지, 괜찮다는 뜻이 아니다.
        """
        person = self._people.get(self.resolve(person_id))
        cfg = self.config
        if person is None or person.embedding_sum is None:
            return None
        k = len(person.recent)
        if k < cfg.swap_check_samples or person.embedding_count - k < cfg.swap_check_min_older:
            return None
        recent = np.sum(np.stack(list(person.recent)), axis=0)
        older = person.embedding_sum - recent
        return float(_unit(older) @ _unit(recent))

    # ------------------------------------------------------------------
    # 내부 헬퍼
    # ------------------------------------------------------------------

    def _ensure_threshold(self, frame: Frame) -> None:
        """텐서 기준 최소 크기를 이 영상의 화면 픽셀 기준으로 환산한다.

        텐서 픽셀 = 화면 픽셀 x imgsz / 프레임의 긴 변  (docs/scale-limits.md)
        """
        if self._min_bbox_px is not None:
            return
        if frame.image is None:
            self._min_bbox_px = 0.0
            return
        h, w = frame.image.shape[:2]
        longest = max(h, w) or 1
        self._min_bbox_px = self.config.min_tensor_height * longest / float(self.imgsz)

    def _at_edge(self, obs: TrackObservation, frame: Frame) -> bool:
        """bbox 가 화면 가장자리에 걸려 몸이 잘려 있는가."""
        margin = self.config.edge_margin
        if margin <= 0 or frame.image is None:
            return False
        h, w = frame.image.shape[:2]
        x1, y1, x2, y2 = obs.bbox
        sides = self.config.edge_sides
        return (("left" in sides and x1 <= margin * w) or ("top" in sides and y1 <= margin * h)
                or ("right" in sides and x2 >= (1 - margin) * w) or ("bottom" in sides and y2 >= (1 - margin) * h))

    def _usable(self, obs: TrackObservation) -> bool:
        """이 관측을 신원 판단에 써도 되는 크기인가."""
        height = obs.bbox[3] - obs.bbox[1]
        return height >= (self._min_bbox_px or 0.0)

    def _confident(self, obs: TrackObservation) -> bool:
        """탐지 점수가 신원을 정할 만큼 높은가 (identity.min_identity_score, 0 이면 늘 참)."""
        return obs.score >= self.config.min_identity_score

    @staticmethod
    def _nested(a, b) -> float:
        """두 상자가 포개진 정도 = 겹친 넓이 ÷ 작은 상자의 넓이 (0~1)."""
        w = min(a[2], b[2]) - max(a[0], b[0])
        h = min(a[3], b[3]) - max(a[1], b[1])
        if w <= 0 or h <= 0:
            return 0.0
        small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
        return w * h / small if small > 0 else 0.0

    @staticmethod
    def _pose_gap(a: TrackObservation, b: TrackObservation) -> float | None:
        """두 상자에 모두 보이는 관절 사이 거리의 중앙값 ÷ 작은 상자의 폭. 공통 관절이 없으면 None."""
        if not a.keypoints or not b.keypoints:
            return None
        gaps = sorted(
            ((ka[0] - kb[0]) ** 2 + (ka[1] - kb[1]) ** 2) ** 0.5
            for ka, kb in zip(a.keypoints, b.keypoints)
            if ka[2] >= POSE_CONF and kb[2] >= POSE_CONF
        )
        width = min(a.bbox[2] - a.bbox[0], b.bbox[2] - b.bbox[0])
        if not gaps or width <= 0:
            return None
        mid = len(gaps) // 2
        median = gaps[mid] if len(gaps) % 2 else (gaps[mid - 1] + gaps[mid]) / 2
        return median / width

    def _one_person_two_boxes(self, obs: TrackObservation, other: TrackObservation) -> bool:
        """obs 가 other 와 '한 사람 위의 두 상자'일 수 있는가 — 포개져 있고, 관절이 다른 사람이라고 말하지 않는다."""
        cfg = self.config
        if self._nested(obs.bbox, other.bbox) < cfg.nested_hold_overlap:
            return False
        if cfg.nested_pose_gap > 0:
            gap = self._pose_gap(obs, other)
            if gap is not None and gap > cfg.nested_pose_gap:
                return False
        return True

    def _update_tentative(self, person: _Person, obs: TrackObservation, now_ms: float) -> None:
        """임시 신원이 정식 조건을 연속으로 tentative_seconds 동안 채웠으면 정식으로 올린다."""
        ok = self._usable(obs) and (self._promote_check is None or bool(self._promote_check(obs.bbox)))
        if not ok:
            person.promote_since_ms = None
            return
        if person.promote_since_ms is None:
            person.promote_since_ms = now_ms
        if now_ms - person.promote_since_ms >= self.config.tentative_seconds * 1000.0:
            person.tentative = False
            self.promotions.append({"person": person.person_id, "ms": now_ms, "since_ms": person.promote_since_ms})

    def _active_people(self, now_ms: float) -> list[_Person]:
        """아직 매장 안에 있다고 보는 사람들.

        기준은 '마지막으로 보인 뒤 얼마나 지났는가'이며, 체류 시간과는 무관하다.
        """
        limit_ms = self.config.retire_after_seconds * 1000.0
        return [p for p in self._people.values() if now_ms - p.last_seen_ms <= limit_ms]

    @staticmethod
    def _observation(obs: TrackObservation, person_id: int, **extra) -> IdentityObservation:
        return IdentityObservation(
            person_id=person_id,
            track_id=obs.track_id,
            bbox=obs.bbox,
            frame=obs.frame,
            timestamp=obs.timestamp,
            score=obs.score,
            class_name=obs.class_name,
            keypoints=obs.keypoints,
            camera_id=obs.camera_id,
            **extra,
        )

    # ------------------------------------------------------------------
    # 공개 API
    # ------------------------------------------------------------------

    def assign(
        self, frame: Frame, observations: list[TrackObservation]
    ) -> list[IdentityObservation]:
        self._ensure_threshold(frame)
        cfg = self.config

        known: list[tuple[TrackObservation, int]] = []
        pending: list[TrackObservation] = []  # 신원을 새로 정해야 하는 관측
        refresh: list[TrackObservation] = []  # 템플릿만 갱신할 관측

        refresh_ms = cfg.template_refresh_seconds * 1000.0
        recheck_ms = cfg.track_gap_recheck_seconds * 1000.0
        revived: dict[int, int] = {}  # 이번 장면에서 다시 판정할 track -> 그 번호가 갖고 있던 신원
        waiting: list[TrackObservation] = []  # 다시 판정해야 하는데 아직 판단할 수 없는 관측 (신원 보류)
        prev_ms, self._prev_frame_ms = self._prev_frame_ms, frame.pts_ms
        seen_before: dict[int, float] = {}  # track -> 이 장면 전에 마지막으로 보인 시각
        for obs in observations:
            person_id = self._track_to_person.get(obs.track_id)
            last_ms = self._track_last_ms.get(obs.track_id)
            last_bbox = self._track_last_bbox.get(obs.track_id)
            self._track_last_ms[obs.track_id] = frame.pts_ms
            self._track_last_bbox[obs.track_id] = obs.bbox
            if last_ms is not None:
                seen_before[obs.track_id] = last_ms
            long_gap = recheck_ms > 0 and last_ms is not None and frame.pts_ms - last_ms > recheck_ms
            # 오래 끊겼다 되살아난 track 은 tracker 가 다른 사람에게 번호를 붙였을 수 있다.
            # 번호의 신원을 그냥 물려주지 않고 새 track 처럼 다시 판정한다 (원래 주인은 우대).
            if person_id is not None and long_gap:
                self._recheck[obs.track_id] = person_id
            elif (cfg.track_jump_recheck and person_id is not None and last_bbox is not None
                    and prev_ms is not None and last_ms is not None and last_ms < prev_ms
                    and self._nested(obs.bbox, last_bbox) <= 0.0):
                # 짧게 끊겼다 돌아왔는데 끊기기 전 상자와 전혀 겹치지 않는다 — tracker 가 번호를 다른 것에 붙였을 수 있다.
                # 다시 판정하되, 그 번호의 신원에는 가산점을 주지 않는다 (identity.track_jump_recheck).
                self._recheck[obs.track_id] = person_id
                self._denied[obs.track_id] = person_id
                self.jumps.append({"track": obs.track_id, "ms": frame.pts_ms, "person": person_id, "gap_ms": frame.pts_ms - last_ms})
            if obs.track_id in self._recheck:
                at_edge = self._at_edge(obs, frame)
                if not self._confident(obs):
                    # 탐지 점수가 낮은 상자 — 사람이 아닐 수 있다. 원래 주인 가산점으로 신원을 되살리지 않고 보류한다.
                    self._track_to_person.pop(obs.track_id, None)
                    self.holds.append({"track": obs.track_id, "ms": frame.pts_ms, "why": "score"})
                    waiting.append(obs)
                    continue
                if self._usable(obs) and not at_edge:
                    self._track_to_person.pop(obs.track_id, None)
                    owner = self._recheck.pop(obs.track_id)
                    if self._denied.get(obs.track_id) != owner:
                        revived[obs.track_id] = owner
                    person_id = None
                elif not (at_edge and person_id is not None):
                    # 너무 작아 판단할 수 없다 — 확인 못 한 신원을 물려주지 않고 보류한다(새 track 과 같음).
                    # 물려주면 그 신원이 '살아 있음'이 되어 진짜 주인이 돌아와도 그 신원을 못 받는다
                    # (C12: 니트 손님의 번호가 창밖 행인에게 옮겨 붙어 니트 손님 신원을 붙잡음).
                    self._track_to_person.pop(obs.track_id, None)
                    waiting.append(obs)
                    continue
                # 가장자리에 걸린 동안은 몸이 잘려 판정이 흔들리므로 원래 신원으로 두고 미룬다.
            if person_id is None:
                pending.append(obs)
                continue
            known.append((obs, person_id))

        if cfg.one_box_per_identity:
            known = self._one_box_each(known, seen_before, pending, frame)

        for obs, person_id in known:
            person = self._people[person_id]
            person.last_seen = frame.index
            person.last_seen_ms = frame.pts_ms
            person.last_bbox = obs.bbox
            if person.tentative:
                self._update_tentative(person, obs, frame.pts_ms)
            due = frame.pts_ms - person.last_template_ms >= refresh_ms
            if due and self._usable(obs):
                refresh.append(obs)

        # 이번 프레임에 이미 살아 있는 track 이 점유한 신원은 대조 대상에서 뺀다.
        # 한 사람이 같은 프레임에 두 개의 track 으로 존재할 수는 없기 때문이다.
        occupied = {pid for _, pid in known}

        results = [self._observation(obs, pid) for obs, pid in known]
        results += [self._observation(obs, -1) for obs in waiting]

        for obs in pending:
            if self._usable(obs) and not self._confident(obs):
                self.holds.append({"track": obs.track_id, "ms": frame.pts_ms, "why": "score"})
        usable_pending = [o for o in pending if self._usable(o) and self._confident(o)]
        visible = [obs for obs, _ in known]  # 이번 장면에 신원이 있는 상자 (포개짐 확인용)
        embeddings = self._embed(frame, refresh + usable_pending)
        cursor = 0

        grown: list[_Person] = []  # 사진이 한 장 늘어난 신원 (나중에 합치기 확인 대상)

        # 1) 살아 있는 track 의 템플릿 갱신
        for obs in refresh:
            emb = embeddings[cursor] if embeddings is not None else None
            cursor += 1
            if emb is None:
                continue
            person = self._people[self._track_to_person[obs.track_id]]
            person.add_template(emb, obs.bbox[3] - obs.bbox[1], cfg.max_templates)
            person.add_embedding(emb)
            person.last_template_ms = frame.pts_ms
            grown.append(person)

        # 2) 새로 생긴 track 에 신원을 배정
        for obs in pending:
            if not self._usable(obs) or not self._confident(obs):
                # 너무 작거나 탐지 점수가 낮아 신원을 판단할 수 없다. 배정을 보류하고 다음 프레임에 다시 시도한다.
                results.append(self._observation(obs, -1))
                continue

            emb = embeddings[cursor] if embeddings is not None else None
            cursor += 1

            if self._at_edge(obs, frame):
                # 몸이 잘린 사진으로는 누구든 닮아 보인다. 합치지 않고 새 신원으로 두면
                # 몸이 다 보인 뒤 '나중에 합치기'가 판단한다. 잘못 합치는 것보다 잠깐 쪼개지는 편이 낫다.
                person_id, similarity, stitched = None, None, False
            else:
                person_id, similarity, stitched = self._match(
                    emb, obs.bbox, frame.pts_ms, occupied, favored=revived.get(obs.track_id),
                    denied=self._denied.get(obs.track_id),
                )

            if person_id is None and cfg.nested_hold_overlap > 0 and any(
                self._one_person_two_boxes(obs, other) for other in visible
            ):
                # 이미 신원이 있는 상자와 포개진 상자 — 한 사람 위에 상자가 둘 나온 것일 수 있다.
                # (관절이 서로 멀면 포개 선 두 사람이므로 여기로 오지 않는다 — identity.nested_pose_gap)
                # 새 신원을 만들지 않고 보류한다 (되살아난 번호였다면 다음 장면에도 원래 주인을 우대해 다시 본다).
                if obs.track_id in revived:
                    self._recheck[obs.track_id] = revived[obs.track_id]
                self.holds.append({"track": obs.track_id, "ms": frame.pts_ms, "why": "nested"})
                results.append(self._observation(obs, -1))
                continue

            if person_id is None:
                host = self._host_of(obs, None if self._at_edge(obs, frame) else emb, visible)
                person_id = self._next_person_id
                self._next_person_id += 1
                if host is not None:
                    self._born_in[person_id] = host
                self._people[person_id] = _Person(
                    recent=deque(maxlen=cfg.swap_check_samples),
                    person_id=person_id,
                    first_seen=frame.index,
                    last_seen=frame.index,
                    first_seen_ms=frame.pts_ms,
                    last_seen_ms=frame.pts_ms,
                    tentative=cfg.tentative_seconds > 0,
                )
                similarity = None

            person = self._people[person_id]
            person.last_seen = frame.index
            person.last_seen_ms = frame.pts_ms
            person.last_bbox = obs.bbox
            if person.tentative:
                self._update_tentative(person, obs, frame.pts_ms)
            if emb is not None:
                person.add_template(emb, obs.bbox[3] - obs.bbox[1], cfg.max_templates)
                person.add_embedding(emb)
                person.last_template_ms = frame.pts_ms
                grown.append(person)

            self._track_to_person[obs.track_id] = person_id
            self._denied.pop(obs.track_id, None)
            occupied.add(person_id)
            visible.append(obs)

            results.append(
                self._observation(
                    obs,
                    person_id,
                    is_new=similarity is None,
                    matched_similarity=similarity,
                    stitched=stitched,
                )
            )

        # 3) 나중에 합치기
        merged = False
        for person in grown:
            if person.person_id in self._people and self._late_merge(person, frame) is not None:
                merged = True
        if self._born_in and self._succeed(frame):
            merged = True
        if merged:
            results = [
                replace(o, person_id=self.resolve(o.person_id)) if o.person_id > 0 else o
                for o in results
            ]

        results.sort(key=lambda o: o.track_id)
        return results

    def _one_box_each(self, known, seen_before: dict[int, float], pending: list, frame: Frame):
        """한 장면에 같은 신원을 가진 상자가 둘 이상이면 하나만 그 신원을 지킨다 (identity.one_box_per_identity).

        지키는 쪽 = 그 신원의 평균 외형과 더 닮은 상자. 외형을 못 뽑으면(임베더 없음·상자가 너무 작음·사진 없음) 또는 같으면
        그 신원을 가장 최근까지 이어 온 track, 그것도 같으면 탐지 점수가 높은 쪽.
        나머지는 신원을 내려놓고 새 track 처럼 다시 판정한다 — 그 신원은 이 장면에 점유돼 있어 다시 받지 못한다.
        """
        groups: dict[int, list[TrackObservation]] = {}
        for obs, pid in known:
            groups.setdefault(pid, []).append(obs)
        dropped: set[int] = set()
        for pid, group in groups.items():
            if len(group) < 2:
                continue
            likeness: dict[int, float] = {}
            mean = self._people[pid].mean
            if mean is not None and all(self._usable(o) for o in group):
                embeddings = self._embed(frame, group)
                if embeddings is not None:
                    likeness = {o.track_id: round(float(mean @ e), 4) for o, e in zip(group, embeddings)}
            keep = max(group, key=lambda o: (likeness.get(o.track_id, 0.0), seen_before.get(o.track_id, -1e18), o.score))
            for obs in group:
                if obs is keep:
                    continue
                dropped.add(obs.track_id)
                self._track_to_person.pop(obs.track_id, None)
                self._recheck.pop(obs.track_id, None)
                self.duplicates.append({"track": obs.track_id, "ms": frame.pts_ms, "person": pid, "kept": keep.track_id,
                                        "likeness": likeness.get(obs.track_id), "kept_likeness": likeness.get(keep.track_id)})
                pending.append(obs)
        return [(obs, pid) for obs, pid in known if obs.track_id not in dropped] if dropped else known

    def _late_merge(self, person: _Person, frame: Frame) -> int | None:
        """새로 등록됐던 신원이 사진을 충분히 모았으면, 직전에 사라진 사람과 다시 비교해 합친다.

        합칠 수 있는 상대의 조건:
          - 이 신원이 처음 나타나기 **전에** 사라졌다. 같은 시각에 함께 보인 적이 있다면
            한 사람일 수 없다. 이 조건이 오병합을 막는 가장 강한 근거다.
            late_merge_overlap_seconds 를 주면 첫 관측 뒤 그 시간 안의 겹침은 봐주되, 상대가 지금부터
            그 시간 이상 안 보였어야 한다 (계속 함께 보이는 두 사람은 합치지 않음).
          - 사라진 지 retire_after_seconds 이내였다.
          - 평균끼리의 유사도 >= late_merge_threshold.
        """
        cfg = self.config
        if not cfg.late_merge_enabled or person.embedding_count not in cfg.late_merge_samples:
            return None
        if person.tentative:
            return None  # 임시 신원은 합치지 않는다 — 정식이 된 뒤 다음 확인 때 본다
        mean = person.mean
        if mean is None:
            return None
        retire_ms = cfg.retire_after_seconds * 1000.0
        best_id, best_sim = None, cfg.late_merge_threshold
        for other in self._people.values():
            if other is person or other.mean is None or other.tentative:
                continue
            overlap_ms = cfg.late_merge_overlap_seconds * 1000.0
            if other.last_seen_ms >= person.first_seen_ms + overlap_ms:
                continue  # 함께 보인 적이 있다 (late_merge_overlap_seconds 이내의 짧은 겹침은 봐줌)
            if overlap_ms > 0 and frame.pts_ms - other.last_seen_ms < overlap_ms:
                continue  # 겹침을 봐줄 때는 상대가 그만큼 안 보인 뒤에만 — 지금도 함께 보이는 두 사람을 합치지 않게
            if person.first_seen_ms - other.last_seen_ms > retire_ms:
                continue
            sim = float(other.mean @ mean)
            if sim >= best_sim:
                best_id, best_sim = other.person_id, sim
        if best_id is None:
            return None
        self._absorb(best_id, person)
        self.merges.append(
            {"from": person.person_id, "into": best_id, "frame": frame.index, "similarity": best_sim}
        )
        return best_id

    def _host_of(self, obs: TrackObservation, look: np.ndarray | None, visible: list[TrackObservation]) -> tuple[int, float] | None:
        """새 신원이 되려는 상자 obs 가 **그 사람 위의 두 번째 상자일 수 있는** 이미 보이는 신원 → (신원, 생김새 유사도). 없으면 None.

        조건: 그 신원의 상자와 포개져 있고 (nested_hold_overlap 이상), obs 의 생김새가 그 신원과 **생김새만으로** 대조 기준
        (match_threshold) 을 넘는다 — 그 신원이 이 장면에 보이지 않았다면 obs 는 그 신원에 이어졌을 상자다. 여럿이면 가장 닮은 쪽.
        여기 오는 상자는 관절로는 '다른 사람' 이라고 읽힌 것이다 (아니면 포개짐 보류에 걸렸다). 관절이 멀다는 것은 두 상자가 다른 것을
        덮는다는 뜻이지 사람이 둘이라는 뜻이 아니다 — 그 신원의 상자가 사람과 옆의 가구를 함께 덮은 늘어난 상자면 관절이 가구에 찍힌다
        (5차 T03 12.96초: 문 앞 의자까지 덮은 상자 ↔ 윗몸 상자, 포개짐 1.00 · 관절 0.78 · 생김새 0.73).
        look 이 None (화면 끝에 걸려 몸이 잘린 상자 · 외형을 못 뽑음) 이면 근거가 없다. 나중에 합치기의 겹침 봐주기가 꺼져 있으면 안 쓴다."""
        cfg = self.config
        if look is None or cfg.nested_hold_overlap <= 0 or not cfg.late_merge_enabled or cfg.late_merge_overlap_seconds <= 0:
            return None
        best: tuple[int, float] | None = None
        for other in visible:
            host = self._people.get(self._track_to_person.get(other.track_id, -1))
            if host is None or self._nested(obs.bbox, other.bbox) < cfg.nested_hold_overlap:
                continue
            sim = host.similarity(look)
            if sim >= cfg.match_threshold and (best is None or sim > best[1]):
                best = (host.person_id, sim)
        return best

    def _succeed(self, frame: Frame) -> bool:
        """포개진 채 태어난 새 신원(_born_in)을, 포개져 있던 그 신원이 곧바로 사라져 돌아오지 않으면 그 신원에 합친다 (후속 105).

        한 사람에게 상자가 둘 나와 옛 번호가 틀린 상자를 쥔 채 끊기면, 맞는 상자는 새 신원으로 남았다 — 그 신원이 그 장면에 '보이는 중'
        이라 대조에서 빠지기 때문이다. 손님이 문 앞에서 이렇게 갈리면 문을 나간 것은 새 신원이라 나감이 안 잡혔다 (5차 T03).
        때의 조건은 나중에 합치기(_late_merge)의 겹침 봐주기와 같다 (late_merge_overlap_seconds):
          - 그 신원이 새 신원이 태어난 뒤 그 시간 안에 사라졌다. 그보다 오래 함께 보였으면 두 사람이다 — 버린다.
          - 그 사이 함께 보인 장면에서는 두 상자가 늘 포개져 있었다. 한 장면이라도 따로 보였으면 두 사람이다 — 버린다.
          - 그 신원이 사라진 지 그 시간이 지났다. 한두 장면 끊긴 것만으로는 합치지 않는다.
        생김새는 태어날 때 본 것 (_host_of) 을 쓴다 — 나중에 합치기처럼 사진을 10장 모을 때까지 기다리면 그 전에 나가 버린다."""
        overlap_ms = self.config.late_merge_overlap_seconds * 1000.0
        merged = False
        for new_id, (host_id, look) in list(self._born_in.items()):
            person, host = self._people.get(new_id), self._people.get(self.resolve(host_id))
            apart = (person is not None and host is not None and person.last_seen_ms == host.last_seen_ms == frame.pts_ms
                     and self._nested(person.last_bbox, host.last_bbox) < self.config.nested_hold_overlap)
            if (person is None or host is None or host is person or apart
                    or host.last_seen_ms >= person.first_seen_ms + overlap_ms):
                del self._born_in[new_id]      # 이미 합쳐졌다 / 따로 보였다 / 함께 오래 보였다 — 두 사람
                continue
            if frame.pts_ms - host.last_seen_ms < overlap_ms:
                continue                       # 아직 모른다 — 잠깐 끊긴 것일 수 있다
            del self._born_in[new_id]
            self._absorb(host.person_id, person)
            self.merges.append({"from": new_id, "into": host.person_id, "frame": frame.index, "similarity": look,
                                "why": "second_box"})
            merged = True
        return merged

    def _absorb(self, into_id: int, person: _Person) -> None:
        """person 을 into 신원에 합친다. 이후 person 의 track 은 into 로 나간다."""
        into = self._people[into_id]
        into.embedding_sum = into.embedding_sum + person.embedding_sum
        into.embedding_count += person.embedding_count
        for t, h in zip(person.templates, person.template_heights):
            into.add_template(t, h, self.config.max_templates)
        into.last_seen = person.last_seen
        into.last_seen_ms = person.last_seen_ms
        into.last_bbox = person.last_bbox
        into.last_template_ms = person.last_template_ms
        into.recent = person.recent  # 지금 보이는 쪽(합쳐진 신원)의 최근 모습
        for track_id, pid in self._track_to_person.items():
            if pid == person.person_id:
                self._track_to_person[track_id] = into_id
        self._alias[person.person_id] = into_id
        del self._people[person.person_id]

    def _near(self, person: _Person, bbox, now_ms: float) -> bool:
        """방금 가까운 곳에서 사라진 사람인가 (위치·시간 근거).

        위치는 발 위치(bbox 아래쪽 중앙)로 본다. 팔을 뻗으면 bbox 위쪽은 크게 움직이지만
        아래쪽은 거의 그대로여서, 가운데보다 흔들림이 적다.
        """
        cfg = self.config
        if not cfg.stitch_enabled or person.last_bbox is None:
            return False
        if now_ms - person.last_seen_ms > cfg.stitch_max_seconds * 1000.0:
            return False
        px1, py1, px2, py2 = person.last_bbox
        nx1, ny1, nx2, ny2 = bbox
        body = max(py2 - py1, ny2 - ny1, 1.0)
        dist = (((px1 + px2) / 2 - (nx1 + nx2) / 2) ** 2 + (py2 - ny2) ** 2) ** 0.5
        return dist / body <= cfg.stitch_max_distance

    def _match(
        self, query: np.ndarray | None, bbox, now_ms: float, occupied: set[int], favored: int | None = None,
        denied: int | None = None,
    ) -> tuple[int | None, float | None, bool]:
        """가장 그럴듯한 기존 신원을 찾는다. 없으면 (None, None, False).

        두 가지 기준이 있다.
          - 생김새만으로:           유사도 >= match_threshold
          - 위치·시간이 맞을 때:    유사도 >= stitch_threshold (완화)

        후보가 여럿이면 '위치·시간이 맞는 쪽'에 가산점을 주어 고른다.
        방금 같은 자리에서 사라진 사람이, 20초 전 멀리서 사라진 사람보다
        생김새가 조금 덜 닮았더라도 훨씬 그럴듯하기 때문이다.

        favored 는 되살아난 track 이 원래 갖고 있던 신원이다. tracker 가 그 번호를 이어 붙인 것도
        근거이므로 '위치·시간이 맞는 쪽'과 같은 가산점을 준다. 사진 한 장 비교는 같은 사람도 자주 놓쳐서
        (57%) 가산점 없이 다시 판정하면 맞게 이어진 번호까지 새 손님으로 쪼갰다 (2차 촬영 C21).

        denied 는 자리를 건너뛴 track 이 갖고 있던 신원이다(identity.track_jump_recheck). 번호도 위치도 근거가 못 되므로
        그 신원에는 가산점을 주지 않는다 — 생김새만으로 기준을 넘어야 다시 그 신원이 된다.
        """
        if query is None:
            return None, None, False
        cfg = self.config
        bonus = cfg.match_threshold - cfg.stitch_threshold
        best: tuple[float, int, float, bool] | None = None  # (유효점수, id, 유사도, stitched)
        for person in self._active_people(now_ms):
            if person.person_id in occupied:
                continue
            if person.tentative and person.person_id != favored:
                continue  # 임시 신원(가짜 사람일 수 있음)은 대조 상대가 아니다 — 되살아난 번호의 원래 주인만 예외
            sim = person.similarity(query)
            near = person.person_id == favored or (person.person_id != denied and self._near(person, bbox, now_ms))
            effective = sim + (bonus if near else 0.0)
            if effective < cfg.match_threshold:
                continue
            if best is None or effective > best[0]:
                # 생김새만으로도 기준을 넘었다면 stitching 덕분이 아니다
                best = (effective, person.person_id, sim, near and sim < cfg.match_threshold)
        if best is None:
            return None, None, False
        _, pid, sim, stitched = best
        return pid, sim, stitched

    def _embed(self, frame: Frame, observations: list[TrackObservation]):
        if not observations or self.embedder is None or frame.image is None:
            return None
        boxes = np.array([o.bbox for o in observations], dtype=np.float32)
        return self.embedder.embed(frame.image, boxes)

    # ------------------------------------------------------------------
    # 요약
    # ------------------------------------------------------------------

    def summary(self) -> str:
        lines = [f"등록된 신원 : {len(self._people)}명", f"track -> 신원 매핑 : {len(self._track_to_person)}건"]
        merged = len(self._track_to_person) - len(self._people)
        if merged > 0:
            lines.append(f"이어붙인 track : {merged}건 (tracker 가 쪼갠 것을 신원으로 복원)")
        if self.merges:
            lines.append(f"나중에 합친 신원 : {len(self.merges)}건")
        if self.config.tentative_seconds > 0:
            left = sum(1 for p in self._people.values() if p.tentative)
            lines.append(f"정식으로 올린 신원 : {len(self.promotions)}명, 임시로 끝난 신원 : {left}명")
        return "\n".join(lines)
