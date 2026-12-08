"""손에서 손으로 넘어가는 순간 — 카메라 하나가 보는 건넴 (fusion.hand_pass.PassWatch, 후속 98).

① 한 사람의 손목만 닿음 → ② 두 사람의 손목이 함께 닿음 → ③ 다른 사람의 손목만 닿음, 이 순서가 한 물건에서 이어져야 건넴이다.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from src.fusion.hand_pass import GAP_MS, PassWatch, touching  # noqa: E402
from src.fusion.overview_count import HOLD_FRAMES  # noqa: E402
from test_fusion import kp_with_wrist  # noqa: E402

STEP = 1000 / 15
REGION = (1400.0, 560.0, 1640.0, 800.0)     # 선반 자리
A, B, C = 1, 2, 3
BOX = {A: [500, 200, 700, 900], B: [720, 200, 920, 900], C: [100, 200, 300, 900]}
FAR = (-5000.0, -5000.0)                    # 손목이 물건에서 멀다


def item(x: float = 700, y: float = 500, name: str = "cantata", score: float = 0.9) -> list:
    return [name, x, y, x + 40, y + 60, score]


def mid(box: list) -> tuple[float, float]:
    return (box[1] + box[3]) / 2, (box[2] + box[4]) / 2


def people(at: tuple[float, float], *who: int, all_of: tuple = (A, B)) -> list:
    """who 의 손목은 at 에, 나머지 사람의 손목은 멀리."""
    return [(p, BOX[p], kp_with_wrist(*(at if p in who else FAR))) for p in all_of]


class Run:
    """장면을 이어 넣는다."""

    def __init__(self, watch: PassWatch | None = None, region=REGION, places=None) -> None:
        self.watch = watch or PassWatch()
        self.ms, self.region, self.places = 0.0, region, places
        self.out: list[dict] = []

    def feed(self, frames: int, who: tuple, box: list | None = None, all_of: tuple = (A, B)) -> "Run":
        box = box or item()
        for _ in range(frames):
            self.out += self.watch.update(self.ms, [box], people(mid(box), *who, all_of=all_of), self.region, self.places)
            self.ms += STEP
        return self

    def wait(self, ms: float) -> "Run":
        self.ms += ms
        return self


N = HOLD_FRAMES


def test_wrist_within_reach_touches_the_item_nearest_first() -> None:
    box = item()
    cx, cy = mid(box)
    ppl = [(A, BOX[A], kp_with_wrist(cx + 60, cy)), (B, BOX[B], kp_with_wrist(cx + 10, cy)), (C, BOX[C], kp_with_wrist(cx + 900, cy))]
    assert touching(box, ppl) == [B, A]


def test_wrist_not_seen_clearly_does_not_touch() -> None:
    box = item()
    assert touching(box, [(A, BOX[A], kp_with_wrist(*mid(box), conf=0.1)), (B, BOX[B], None)]) == []


def test_one_hand_then_both_hands_then_the_other_hand_is_a_pass() -> None:
    run = Run().feed(N, (A,)).feed(N, (A, B)).feed(N, (B,))
    assert len(run.out) == 1
    e = run.out[0]
    assert (e["giver"], e["receiver"], e["name"], e["frames"]) == (A, B, "cantata", N)
    assert e["start_ms"] == N * STEP and abs(e["end_ms"] - (2 * N - 1) * STEP) < 1e-6
    assert e["ms"] > e["end_ms"]                    # 받은 사람이 혼자 든 것을 확인한 때에 확정한다
    assert run.watch.events == run.out


def test_the_other_person_only_touched_and_the_first_kept_it_is_not_a_pass() -> None:
    run = Run().feed(N, (A,)).feed(N * 2, (A, B)).feed(N * 2, (A,))
    assert run.out == []


def test_touching_again_later_does_not_count_the_earlier_touch() -> None:
    """함께 닿았다가 다시 혼자 들면 그 닿음은 지운다 — 한참 뒤 든 사람이 바뀌어도 건넴이 아니다."""
    run = Run().feed(N, (A,)).feed(N, (A, B)).feed(N, (A,)).feed(N, (B,))
    assert run.out == []


def test_holder_changes_without_both_hands_on_it_is_not_a_pass() -> None:
    run = Run().feed(N, (A,)).feed(N * 2, (B,))
    assert run.out == []


def test_each_stage_needs_enough_frames() -> None:
    assert Run().feed(N - 1, (A,)).feed(N, (A, B)).feed(N, (B,)).out == []          # ① 이 짧다 — 든 사람을 못 정했다
    assert Run().feed(N, (A,)).feed(N - 1, (A, B)).feed(N, (B,)).out == []          # ② 가 짧다
    assert Run().feed(N, (A,)).feed(N, (A, B)).feed(N - 1, (B,)).out == []          # ③ 이 짧다 — 아직 확정 전


def test_pass_is_reported_once() -> None:
    run = Run().feed(N, (A,)).feed(N, (A, B)).feed(N * 4, (B,))
    assert len(run.out) == 1


def test_handing_back_is_a_second_pass() -> None:
    run = Run().feed(N, (A,)).feed(N, (A, B)).feed(N, (B,)).feed(N, (A, B)).feed(N, (A,))
    assert [(e["giver"], e["receiver"]) for e in run.out] == [(A, B), (B, A)]


def test_two_people_each_holding_their_own_item_is_not_a_pass() -> None:
    watch = PassWatch()
    a_item, b_item = item(520, 500), item(880, 500, "donggwaru")
    out = []
    for i in range(N * 6):
        ppl = [(A, BOX[A], kp_with_wrist(*mid(a_item))), (B, BOX[B], kp_with_wrist(*mid(b_item)))]
        out += watch.update(i * STEP, [a_item, b_item], ppl, REGION)
    assert out == []


def test_item_on_the_shelf_is_not_watched() -> None:
    """두 사람이 함께 선반에 손을 뻗은 것은 넘기는 것이 아니다."""
    on_shelf = item(1500, 650)
    assert Run().feed(N, (A,), on_shelf).feed(N, (A, B), on_shelf).feed(N, (B,), on_shelf).out == []


def test_item_over_a_known_place_is_on_the_shelf_and_elsewhere_in_the_region_is_in_hand() -> None:
    place = ["cantata", 1500, 650, 1540, 710, 0.9]
    over = item(1500, 650)
    assert Run(places=[place]).feed(N, (A,), over).feed(N, (A, B), over).feed(N, (B,), over).out == []
    lifted = item(1420, 570)                        # 선반 자리 안이지만 놓인 자리와 안 겹친다 — 손에 든 것
    assert len(Run(places=[place]).feed(N, (A,), lifted).feed(N, (A, B), lifted).feed(N, (B,), lifted).out) == 1


def test_without_a_shelf_region_nothing_is_judged() -> None:
    run = Run(region=None).feed(N, (A,)).feed(N, (A, B)).feed(N, (B,))
    assert run.out == [] and run.watch.frames == 0


def test_item_read_as_two_kinds_at_once_is_one_item() -> None:
    watch = PassWatch()
    out, ms = [], 0.0
    for who in [(A,)] * N + [(A, B)] * N + [(B,)] * N:
        boxes = [item(score=0.9), item(702, 501, "donggwaru", 0.5)]
        out += watch.update(ms, boxes, people(mid(boxes[0]), *who), REGION)
        ms += STEP
    assert len(out) == 1 and out[0]["name"] == "cantata" and out[0]["reads"] == {"cantata": N * 3}


def test_kind_is_the_one_read_most_often() -> None:
    run = Run().feed(N, (A,), item(name="donggwaru")).feed(N, (A, B)).feed(N, (B,))
    assert run.out[0]["name"] == "cantata" and run.out[0]["reads"] == {"donggwaru": N, "cantata": N * 2}


def test_item_moving_between_frames_is_followed() -> None:
    watch = PassWatch()
    out, ms = [], 0.0
    for i, who in enumerate([(A,)] * N + [(A, B)] * N + [(B,)] * N):
        box = item(600 + 12 * i, 500)
        out += watch.update(ms, [box], people(mid(box), *who), REGION)
        ms += STEP
    assert [(e["giver"], e["receiver"]) for e in out] == [(A, B)]


def test_item_unseen_too_long_starts_over() -> None:
    """물건이 오래 안 보였으면 같은 물건인지 모른다 — 앞에서 든 사람을 잇지 않는다."""
    run = Run().feed(N, (A,)).feed(N, (A, B)).wait(GAP_MS + 100).feed(N * 2, (B,))
    assert run.out == []


def test_short_gap_keeps_the_same_item() -> None:
    run = Run().feed(N, (A,)).feed(N, (A, B)).wait(GAP_MS - 200).feed(N, (B,))
    assert len(run.out) == 1


def test_low_score_box_is_not_read() -> None:
    low = item(score=0.1)
    assert Run().feed(N, (A,), low).feed(N, (A, B), low).feed(N, (B,), low).out == []


def test_third_person_touching_too_does_not_break_the_pass() -> None:
    three = (A, B, C)
    run = Run().feed(N, (A,), all_of=three).feed(N, (A, B, C), all_of=three).feed(N, (B,), all_of=three)
    assert [(e["giver"], e["receiver"]) for e in run.out] == [(A, B)]


def test_reset_clears_everything() -> None:
    run = Run().feed(N, (A,)).feed(N, (A, B)).feed(N, (B,))
    run.watch.reset()
    assert run.watch.events == [] and run.watch.live == [] and run.watch.frames == 0
