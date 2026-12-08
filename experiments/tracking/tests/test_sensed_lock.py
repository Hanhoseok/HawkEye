"""꺼낸 순간에 확실히 정한 주인은 선반 방문이 끝날 때 다시 정하지 않는다 (후속 103).

센서 기록이 온 순간 그 물건의 주인을 정한다 (fusion.sensor_instant). 그 종류를 손에 든 것을 본 손님이 한 명뿐이었거나 그 순간
칸에 손이 닿은 사람이 한 명이었으면 '확실' 이다. 확실한 물건은:
  - 그 기록을 묶은 선반 방문 · 센서만의 방문이 주인을 다시 정하지 않는다 (ShelfEventFuser.locked)
  - '든 것을 보고 옮김' 으로 다른 손님에게 안 옮긴다 (DualJudge._hand_overs) — 선반 카메라가 넘기는 순간을 본 건넴은 그대로 옮긴다
본 사례: 5차 L1 (세 손님이 하나씩 꺼냈는데 방문 끝에 다시 나누며 손님 1 의 동과루가 손님 2 에게 갔다).
"""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from src.core.config import FusionConfig  # noqa: E402
from src.fusion.cross_view import CrossViewLinker  # noqa: E402
from src.fusion.overview_count import HolderTracker  # noqa: E402
from src.fusion.shelf_events import FIRST_HELD, LOCKED, SensorEvent, ShelfEventFuser, TimeAxis  # noqa: E402
from src.risk.customers import ShelfVisit  # noqa: E402
from test_handover import found, judge_with_pick, passed  # noqa: E402
from test_item_tracks import Run  # noqa: E402
from test_overview_instant import frame_at  # noqa: E402
from test_overview_owner import A_BOX, B_BOX, held, hold, someone  # noqa: E402
from test_sensor_instant import judge_with, pick, sensed, taken, took  # noqa: E402

LANES = {"L1": "shelf", "L2": "shelf"}
KINDS = {"L1": "cantata", "L2": "donggwaru"}
PAIR = [someone(7, A_BOX), someone(8, B_BOX)]          # 7번의 상자 안 = x 680, 8번의 상자 안 = x 900
UNKNOWN = "선반 앞 여러 명 또는 없음 — 모름"


def count(ms: float, lane: str, n: int) -> SensorEvent:
    return SensorEvent(ms, lane, float(n), 1.0, unit="count")


def fuser(sensors: list, locks=(), band=(7, 8), tracker: HolderTracker | None = None, **cfg) -> ShelfEventFuser:
    """센서 레인 L1 = 칸타타, L2 = 동과루. locks = 꺼낸 순간에 확실히 정해 둔 주인 [(종류, 손님, 센서 시각 ms), …].
    band = 그 시간 선반 앞에 있던 손님들 (둘이면 다른 근거로는 주인을 못 정한다, 하나면 '선반 앞 한 명')."""
    config = FusionConfig(sensor_kinds=dict(KINDS), overview_owner=tracker is not None, **cfg)
    f = ShelfEventFuser(config, CrossViewLinker(config), TimeAxis(30.0), TimeAxis(30.0), dict(LANES), sensors, None, tracker)
    f.hold_wait_ms = 1500.0
    for pid in band:
        f.note_band(3000.0, pid)
    if locks:
        f.locked = lambda sensor: [lock for lock in locks if any(s.at_ms == lock[2] for s in sensor)]
    return f


def visit(removed=(), added=()) -> ShelfVisit:
    return ShelfVisit(-1, "shelf", 0, 0, len(removed), len(added), "shelf", "[shelf] …", removed_kinds=tuple(removed),
                      added_kinds=tuple(added))


def parts(f: ShelfEventFuser, v: ShelfVisit) -> list[tuple]:
    out = [f.detail_visit(v, 2000.0, 5000.0), *f.take_shares()]
    return [(p.person_id, p.removed, p.added, p.removed_kinds) for p in out]


BOTH = [count(3000.0, "L1", -1), count(3500.0, "L2", -1)]


# ---------------------------------------------------------------------- 주인을 못 정한 방문

def test_items_decided_at_the_take_keep_their_owners_when_the_visit_cannot_tell():
    f = fuser(BOTH, [("cantata", 7, 3000.0), ("donggwaru", 8, 3500.0)])
    first = f.detail_visit(visit(["cantata", "donggwaru"]), 2000.0, 5000.0)
    rest = f.take_shares()
    assert [(p.person_id, p.removed, p.removed_kinds) for p in [first, *rest]] == [(7, 1, ("cantata",)), (8, 1, ("donggwaru",))]
    assert f"({LOCKED}) -> 손님 7" in first.detail and f"({LOCKED}) -> 손님 8" in rest[0].detail
    assert f.records[-1].how == f"{LOCKED} — 사람별로 나눔 ({UNKNOWN})"
    assert f.locked_units == [(3000.0, 7, "cantata"), (3500.0, 8, "donggwaru")]


def test_without_the_hook_the_visit_decides_as_before():
    f = fuser(BOTH)
    assert parts(f, visit(["cantata", "donggwaru"])) == [(-1, 2, 0, ("cantata", "donggwaru"))] and f.locked_units == []


def test_one_customer_decided_for_every_item_owns_the_visit():
    f = fuser(BOTH, [("cantata", 8, 3000.0), ("donggwaru", 8, 3500.0)])
    assert parts(f, visit(["cantata", "donggwaru"])) == [(8, 2, 0, ("cantata", "donggwaru"))]
    assert f.records[-1].how == f"{LOCKED} ({UNKNOWN})"


def test_the_rest_goes_to_whoever_held_it_and_got_nothing_yet():
    # 5차 L1: 손님 7 의 것은 꺼낸 순간에 정해졌다. 남은 동과루는 7번 · 8번 손에서 다 보였다 (7번이 먼저) — 예전에는 먼저 든 7번이 받았다
    tracker = HolderTracker()
    hold(tracker, 4.0, 5.0, [held("donggwaru", 680)], PAIR)
    hold(tracker, 4.5, 5.5, [held("donggwaru", 900)], PAIR)
    f = fuser(BOTH, tracker=tracker)
    assert parts(f, visit(["cantata", "donggwaru"])) == [(7, 1, 0, ("donggwaru",)), (-1, 1, 0, ("cantata",))]
    f = fuser(BOTH, [("cantata", 7, 3000.0)], tracker=tracker)
    assert parts(f, visit(["cantata", "donggwaru"])) == [(7, 1, 0, ("cantata",)), (8, 1, 0, ("donggwaru",))]
    assert f.records[-1].how == f"{LOCKED} · {FIRST_HELD} — 사람별로 나눔 ({UNKNOWN})"


def test_item_nobody_decided_or_held_stays_unassigned():
    f = fuser(BOTH, [("cantata", 7, 3000.0)], tracker=HolderTracker())
    assert parts(f, visit(["cantata", "donggwaru"])) == [(7, 1, 0, ("cantata",)), (-1, 1, 0, ("donggwaru",))]
    f = fuser(BOTH, [("cantata", 7, 3000.0)])                               # 든 사람 기록이 없어도 같다
    assert parts(f, visit(["cantata", "donggwaru"])) == [(7, 1, 0, ("cantata",)), (-1, 1, 0, ("donggwaru",))]


def test_no_more_items_are_kept_than_the_visit_counts():
    f = fuser([count(3000.0, "L1", -1)], [("cantata", 7, 3000.0), ("cantata", 8, 3000.0)])
    assert parts(f, visit(["cantata"])) == [(7, 1, 0, ("cantata",))] and len(f.locked_units) == 1


# ---------------------------------------------------------------------- 주인을 정한 방문

def test_item_decided_for_another_customer_leaves_the_visits_owner():
    f = fuser(BOTH, [("donggwaru", 8, 3500.0)], band=(7,))
    first = f.detail_visit(visit(["cantata", "donggwaru"]), 2000.0, 5000.0)
    rest = f.take_shares()
    assert [(p.person_id, p.removed_kinds) for p in [first, *rest]] == [(7, ("cantata",)), (8, ("donggwaru",))]
    assert "(선반 앞 한 명) -> 손님 7" in first.detail and f"({LOCKED}) -> 손님 8" in rest[0].detail
    assert f.records[-1].how == "선반 앞 한 명 — 꺼낸 순간에 다른 손님으로 정한 것은 그 손님에게"


def test_items_decided_for_the_visits_owner_change_nothing():
    f = fuser(BOTH, [("cantata", 7, 3000.0), ("donggwaru", 7, 3500.0)], band=(7,))
    assert parts(f, visit(["cantata", "donggwaru"])) == [(7, 2, 0, ("cantata", "donggwaru"))]
    assert f.records[-1].how == "선반 앞 한 명"


def test_owner_with_nothing_left_still_gets_what_was_put_back():
    # 7번이 동과루를 도로 놓는 동안 8번이 칸타타를 꺼냈다 — 놓은 것은 방문의 주인 7번, 꺼낸 것은 8번
    f = fuser([count(3000.0, "L1", -1), count(3500.0, "L2", 1)], [("cantata", 8, 3000.0)], band=(7,))
    first = f.detail_visit(visit(["cantata"], ["donggwaru"]), 2000.0, 5000.0)
    rest = f.take_shares()
    assert (first.person_id, first.removed, first.added, first.removed_kinds, first.added_kinds) == (7, 0, 1, (), ("donggwaru",))
    assert "꺼낸 것 없음 (선반 앞 한 명) -> 손님 7" in first.detail
    assert [(p.person_id, p.removed, p.added, p.added_kinds) for p in rest] == [(8, 1, 0, ())]


def test_item_decided_for_the_owner_is_not_moved_to_someone_seen_holding_that_kind():
    tracker = HolderTracker()
    hold(tracker, 4.0, 5.0, [held("cantata", 900)], PAIR)                   # 8번 손에서 칸타타가 보였다
    one = [count(3000.0, "L1", -1)]
    f = fuser(one, band=(7,), tracker=tracker, holder_over_owner=True)
    assert parts(f, visit(["cantata"])) == [(8, 1, 0, ("cantata",))]         # 정해 둔 것이 없으면 먼저 든 8번에게 간다 (후속 71)
    f = fuser(one, [("cantata", 7, 3000.0)], band=(7,), tracker=tracker, holder_over_owner=True)
    assert parts(f, visit(["cantata"])) == [(7, 1, 0, ("cantata",))]


def test_customer_who_already_got_a_decided_item_gets_no_more_from_the_owner():
    # 8번의 동과루는 꺼낸 순간에 정해졌다. 8번 손의 물건이 칸타타로도 읽혔다 — 한 손님에게는 이 방문에서 하나만 (4차 C19)
    tracker = HolderTracker()
    hold(tracker, 4.0, 5.0, [held("cantata", 900)], PAIR)
    f = fuser(BOTH, band=(7,), tracker=tracker, holder_over_owner=True)
    assert parts(f, visit(["cantata", "donggwaru"])) == [(7, 1, 0, ("donggwaru",)), (8, 1, 0, ("cantata",))]
    f = fuser(BOTH, [("donggwaru", 8, 3500.0)], band=(7,), tracker=tracker, holder_over_owner=True)
    assert parts(f, visit(["cantata", "donggwaru"])) == [(7, 1, 0, ("cantata",)), (8, 1, 0, ("donggwaru",))]


# ---------------------------------------------------------------------- 센서만의 방문

def test_sensor_record_no_visit_took_keeps_the_owner_decided_at_the_take():
    one = [count(3000.0, "L1", -1)]
    f = fuser(one)
    assert [v.person_id for v in f.sensor_only(20000.0)] == [-1]            # 선반 앞에 둘 — 못 정한다
    f = fuser(one, [("cantata", 8, 3000.0)])
    assert [(v.person_id, v.removed) for v in f.sensor_only(20000.0)] == [(8, 1)]
    assert f.records[-1].how == LOCKED and f.locked_units == [(3000.0, 8, "cantata")]


def test_sensor_record_decided_for_two_customers_is_left_to_the_usual_rule():
    two = [count(3000.0, "L1", -2)]
    f = fuser(two, [("cantata", 7, 3000.0), ("cantata", 8, 3000.0)])
    assert [v.person_id for v in f.sensor_only(20000.0)] == [-1] and f.locked_units == []


# ---------------------------------------------------------------------- 먼저 든 사람 (HolderTracker.owners)

def test_someone_who_already_got_an_item_comes_after_those_who_got_none():
    tracker = HolderTracker()
    hold(tracker, 4.0, 5.0, [held("donggwaru", 680)], PAIR)
    hold(tracker, 4.5, 5.5, [held("donggwaru", 900)], PAIR)
    assert tracker.owners({"donggwaru": 1}, 3000.0, 9000.0) == [("donggwaru", 7)]
    assert tracker.owners({"donggwaru": 1}, 3000.0, 9000.0, Counter({7: 1})) == [("donggwaru", 8)]
    assert tracker.owners({"donggwaru": 1}, 3000.0, 9000.0, Counter({7: 1, 8: 1})) == [("donggwaru", 7)]   # 다 받았으면 첫 사람


# ---------------------------------------------------------------------- 확실한가 (DualJudge._sensed_owner)

def test_take_is_sure_when_one_customer_was_seen_holding_that_kind():
    judge, risk = judge_with([took(1000.0)])
    judge.fuser.note_band(950.0, 1)
    judge.fuser.note_band(960.0, 2)
    judge._count_sensed(frame_at(1000.0))
    assert judge._locked(judge.fuser.sensors) == []                         # 아직 주인 미정
    run = Run(start_ms=1033.0)
    pick(judge, run)
    judge._count_sensed(frame_at(run.ms))
    row = sensed(judge)[0]
    assert (row["pid"], row["how"], row["sure"]) == (1, "그 종류를 손에 든 사람", True)
    assert judge._locked(judge.fuser.sensors) == [("cantata", 1, 1000.0)]
    assert judge.fuser.locked == judge._locked                              # 방문을 만드는 쪽이 이것을 묻는다


def test_take_given_to_the_only_customer_at_the_shelf_is_not_sure():
    judge, risk = judge_with([took(1000.0)])
    judge.fuser.note_band(950.0, 2)
    judge._count_sensed(frame_at(1000.0))
    row = sensed(judge)[0]
    assert (row["pid"], row["how"], row["sure"]) == (2, "선반 앞 한 명", False) and taken(risk, 2) == 1
    assert judge._locked(judge.fuser.sensors) == []


def test_take_becomes_sure_when_the_same_customer_is_then_seen_holding_it():
    judge, risk = judge_with([took(1000.0)])
    judge.fuser.note_band(950.0, 1)
    judge._count_sensed(frame_at(1000.0))
    assert not sensed(judge)[0]["sure"]
    run = Run(start_ms=1033.0)
    pick(judge, run)
    judge._count_sensed(frame_at(run.ms))
    assert len(sensed(judge)) == 1
    row = sensed(judge)[0]
    assert (row["pid"], row["how"], row["sure"], row["backed"]) == (1, "그 종류를 손에 든 사람", True, True)


def test_take_is_sure_when_one_hand_touched_the_lane():
    judge, risk = judge_with([took(1000.0)])
    judge.fuser.note_band(950.0, 1)
    judge.fuser.note_band(960.0, 2)
    judge.fuser._touch_owners = lambda start, end, shelf: {2}
    judge._count_sensed(frame_at(1000.0))
    row = sensed(judge)[0]
    assert (row["pid"], row["how"], row["sure"]) == (2, "손-칸 접촉", True)
    assert judge._locked(judge.fuser.sensors) == [("cantata", 2, 1000.0)]


def test_take_is_not_sure_when_two_customers_hold_that_kind():
    # 4차 L1: 센서 기록이 왔을 때 두 손님이 그 종류를 들고 있었다 — 먼저 든 줄의 주인에게 주지만 확실하지 않다
    judge, risk = judge_with([took(1000.0)])
    for pid, item, seen in ((1, 11, 900.0), (2, 12, 950.0)):
        judge.held.append({"pid": pid, "name": "cantata", "seen_ms": seen, "ms": seen, "counted": True, "why": "",
                           "until_ms": None, "item": item})
    judge._count_sensed(frame_at(1033.0))
    row = sensed(judge)[0]
    assert (row["pid"], row["how"], row["sure"]) == (1, "그 종류를 손에 든 사람", False)
    assert judge._locked(judge.fuser.sensors) == []


def test_put_back_is_not_among_the_items_decided_at_the_take():
    # 놓은 것은 '정해 둔 주인' 이 아니다 — 누가 놓았는지는 따로 묻는다 (후속 104, tests/test_put_owner.py)
    from test_sensor_instant import put
    judge, risk = judge_with([put(1000.0)])
    judge.fuser._touch_owners = lambda start, end, shelf: {2}
    judge._count_sensed(frame_at(1000.0))
    row = sensed(judge)[0]
    assert (row["pid"], row["count"]) == (2, -1) and judge._locked(judge.fuser.sensors) == []


def test_take_whose_visit_already_ended_is_not_kept():
    judge, risk = judge_with([took(1000.0)])
    judge.fuser._touch_owners = lambda start, end, shelf: {2}
    judge._count_sensed(frame_at(1000.0))
    assert len(judge._locked(judge.fuser.sensors)) == 1
    judge.fuser._sensor_used.add(0)
    judge._settle_sensed()
    assert judge._locked(judge.fuser.sensors) == []                         # 그 기록은 방문이 대신했다


# ---------------------------------------------------------------------- 든 것을 보고 옮김 (DualJudge._hand_overs)

def test_item_decided_at_the_take_is_not_moved_to_someone_seen_holding_that_kind():
    # 4차 C12 의 모양: 1번에게 적힌 칸타타를 2번이 들고 있는 것이 보였다 — 정해 둔 것이 없으면 2번에게 옮긴다
    judge, b = judge_with_pick(giver_held=False)
    hold(judge.holders, 5.0, 6.0, [held("cantata", 900)], [someone(1, A_BOX, (690, 540)), someone(2, B_BOX, (910, 540))])
    assert found(judge, b) == [(1, 2, "cantata", 5000.0)]
    # 그 칸타타가 꺼낸 순간에 1번 것으로 확실히 정해진 것이면 안 옮긴다
    judge, b = judge_with_pick(giver_held=False)
    hold(judge.holders, 5.0, 6.0, [held("cantata", 900)], [someone(1, A_BOX, (690, 540)), someone(2, B_BOX, (910, 540))])
    judge.fuser.locked_units.append((300.0, 1, "cantata"))
    assert found(judge, b) == [] and (b.customers[1].taken, b.customers[2].taken) == (1, 0)
    check = judge.hand_checks[0]
    assert check["say"] == "줄 사람 없음" and check["why"] == "손님 1 의 cantata 은 꺼낸 순간에 그 손님 것으로 정함"


def test_second_item_of_that_kind_not_decided_at_the_take_can_still_move():
    judge, b = judge_with_pick(giver_kinds=("cantata", "cantata"), giver_held=False)
    hold(judge.holders, 5.0, 6.0, [held("cantata", 900)], [someone(1, A_BOX, (690, 540)), someone(2, B_BOX, (910, 540))])
    judge.fuser.locked_units.append((300.0, 1, "cantata"))                  # 둘 가운데 하나만 정해 둔 것
    assert found(judge, b) == [(1, 2, "cantata", 5000.0)] and (b.customers[1].taken, b.customers[2].taken) == (1, 1)


def test_pass_seen_by_the_shelf_camera_still_moves_an_item_decided_at_the_take():
    judge, b = judge_with_pick()
    judge.fuser.locked_units.append((300.0, 1, "cantata"))
    passed(judge, cams=("detail",))
    assert found(judge, b) == [(1, 2, "cantata", 4500.0)] and not b.handovers[0].direct
    assert (b.customers[1].taken, b.customers[2].taken) == (0, 1)


def test_item_decided_later_than_the_hold_does_not_block_the_move():
    judge, b = judge_with_pick(giver_held=False)
    hold(judge.holders, 5.0, 6.0, [held("cantata", 900)], [someone(1, A_BOX, (690, 540)), someone(2, B_BOX, (910, 540))])
    judge.fuser.locked_units.append((8000.0, 1, "cantata"))                 # 2번이 든 것(5초)보다 뒤에 꺼낸 것이다
    assert found(judge, b) == [(1, 2, "cantata", 5000.0)]
