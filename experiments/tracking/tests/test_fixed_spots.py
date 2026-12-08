"""놓인 자리 — 선반 밖에서 곁에 사람 없이 같은 자리에 보인 상자는 든 것이 아니다 (HolderTracker, 후속 102).

5차 L1: 창가 탁자 위 물건이 매장 카메라에서 내내 칸타타로 읽혔다. 그 앞에서 몸을 숙인 손님의 상자가 그 자리를 덮어
'칸타타를 든 사람'이 됐고, 곁에 있던 손님의 칸타타가 그 손님에게 옮겨졌다.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from src.fusion.overview_count import HOLD_FRAMES, HolderTracker  # noqa: E402
from test_overview_count import STEP  # noqa: E402
from test_overview_owner import A_BOX, B_BOX, REGION, held, someone  # noqa: E402

N = HOLD_FRAMES
SPOT = held("cantata", 680)                 # 가운데 (700, 530) — A_BOX 안
FAR = [100, 200, 300, 900]                  # 그 자리와 먼 사람


class Run:
    def __init__(self, tracker: HolderTracker | None = None) -> None:
        self.t, self.ms = tracker or HolderTracker(min_frames=N), 0.0

    def feed(self, frames: int, items: list, people: list) -> "Run":
        for _ in range(frames):
            self.t.update(self.ms, items, people, REGION)
            self.ms += STEP
        return self


def test_box_seen_with_nobody_around_becomes_a_fixed_spot() -> None:
    run = Run().feed(N - 1, [SPOT], [someone(1, FAR)])
    assert run.t.fixed() == [] and not run.t.on_fixed(SPOT)
    run.feed(1, [SPOT], [someone(1, FAR)])
    assert len(run.t.fixed()) == 1 and run.t.on_fixed(SPOT)
    assert run.t.samples == []


def test_person_covering_a_fixed_spot_does_not_hold_it() -> None:
    """5차 L1 — 놓인 것 앞에 선 사람의 상자가 그 자리를 덮는다."""
    run = Run().feed(N, [SPOT], []).feed(N * 3, [SPOT], [someone(1, A_BOX)])
    assert run.t.samples == [] and run.t.holds() == [] and run.t.fresh() == []


def test_wrist_passing_a_fixed_spot_does_not_hold_it() -> None:
    run = Run().feed(N, [SPOT], []).feed(N * 3, [SPOT], [someone(1, A_BOX, (700, 530))])
    assert run.t.samples == [] and run.t.holds() == []


def test_holds_written_before_the_spot_was_known_are_forgotten() -> None:
    """들어오자마자 그 앞에 서 있었다 — 비켜난 뒤에야 놓인 것임을 안다. 언제 알았든 답이 같다."""
    run = Run().feed(N * 2, [SPOT], [someone(1, A_BOX)])
    assert len(run.t.samples) == N * 2 and len(run.t.holds()) == 1
    run.feed(N, [SPOT], [someone(1, FAR)])
    assert run.t.samples == [] and run.t.holds() == [] and run.t.fresh() == []
    assert run.t.count(1, "cantata", 0.0, run.ms) == 0 and run.t.first_holders("cantata", 0.0, run.ms) == []


def test_item_held_elsewhere_is_still_held() -> None:
    mine = held("cantata", 900)             # 가운데 (920, 530) — B_BOX 안, 놓인 자리와 안 겹친다
    run = Run().feed(N, [SPOT], []).feed(N, [SPOT, mine], [someone(2, B_BOX, (920, 530))])
    assert {(pid, name) for _, pid, name in run.t.samples} == {(2, "cantata")}
    assert [(pid, name) for _, _, pid, name in run.t.holds()] == [(2, "cantata")]


def test_forgetting_keeps_the_holds_made_elsewhere() -> None:
    mine = held("donggwaru", 900)
    run = Run().feed(N, [SPOT, mine], [someone(1, A_BOX), someone(2, B_BOX, (920, 530))])
    assert {(pid, name) for _, pid, name in run.t.samples} == {(1, "cantata"), (2, "donggwaru")}
    run.feed(N, [SPOT], [someone(1, FAR)])
    assert {(pid, name) for _, pid, name in run.t.samples} == {(2, "donggwaru")}
    assert run.t.fresh() == [(2, "donggwaru", 0.0, (N - 1) * STEP)]


def test_item_carried_away_from_where_it_was_put_down_is_held_again() -> None:
    """계산대에 올려 둔 상품 — 놓여 있는 동안은 든 것이 아니고, 다시 들고 자리를 뜨면 든 것이다."""
    run = Run().feed(N, [SPOT], [])
    moved = held("cantata", 880)
    run.feed(N, [moved], [someone(2, B_BOX, (900, 530))])
    assert [(pid, name) for _, _, pid, name in run.t.holds()] == [(2, "cantata")]


def test_box_read_as_two_kinds_at_once_counts_one_frame() -> None:
    twin = held("donggwaru", 682)
    run = Run().feed(N - 1, [SPOT, twin], [])
    assert run.t.fixed() == []
    run.feed(1, [SPOT, twin], [])
    assert len(run.t.fixed()) == 1


def test_box_inside_two_people_is_not_alone() -> None:
    """두 사람 상자에 걸친 상자는 누가 들었는지 모를 뿐, 곁에 사람이 없는 것이 아니다."""
    run = Run().feed(N * 2, [SPOT], [someone(1, A_BOX), someone(2, [650, 200, 1020, 900])])
    assert run.t.fixed() == [] and run.t.spots == []


def test_box_on_the_shelf_is_not_a_spot() -> None:
    on_shelf = held("cantata", 1500, 650)
    run = Run().feed(N * 2, [on_shelf], [])
    assert run.t.spots == []


def test_unsure_holds_at_a_fixed_spot_are_forgotten_too() -> None:
    t = HolderTracker(min_frames=N)
    t.confused = lambda pid, ms: True
    run = Run(t).feed(N, [SPOT], [someone(1, A_BOX)])
    assert len(t.unsure) == N
    run.feed(N, [SPOT], [])
    assert t.unsure == [] and run.feed(N, [SPOT], [someone(1, A_BOX)]).t.unsure == []


def test_swap_after_forgetting_keeps_boxes_in_step() -> None:
    mine = held("donggwaru", 900)
    run = Run().feed(N, [SPOT, mine], [someone(1, A_BOX), someone(2, B_BOX, (920, 530))])
    run.t.swap(1, 2, 0.0)
    run.feed(N, [SPOT], [])
    assert {(pid, name) for _, pid, name in run.t.samples} == {(1, "donggwaru")}
    assert len(run.t._boxes) == len(run.t.samples)


def test_reset_clears_the_spots() -> None:
    run = Run().feed(N, [SPOT], [])
    run.t.reset()
    assert run.t.spots == [] and run.t.fixed() == [] and run.t._boxes == []
