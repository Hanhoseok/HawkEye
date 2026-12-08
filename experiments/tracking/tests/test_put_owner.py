"""놓은 것(센서 되돌림)은 그 순간 정한 손님의 몫에 적는다 (후속 104).

센서 기록이 온 순간 누가 놓았는지 정한다 (fusion.sensor_instant, DualJudge._sensed_owner). 선반 방문이 그 기록을 묶어 갈 때
놓은 것 하나의 사람은 이 순서로 정한다 (ShelfEventFuser._puts):
  ① 그 순간 칸에 손이 닿은 사람이 한 명 (확실) → 그 손님
  ② 방문이 주인을 정했다 → 그 주인
  ③ 그 순간 달리 정한 손님 (선반 앞 한 명 · 그 종류를 가진 손님이 한 명) → 그 손님
  ④ 못 정했다 → 예전대로 (나눈 방문의 첫 사람)
본 사례: 5차 C14 (손님 3 이 도로 놓은 애플사이다를 나눈 방문의 첫 사람인 손님 2 에게서 뺐다).
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from src.fusion.shelf_events import LOCKED, PUT_AT, ShelfEventFuser  # noqa: E402
from src.risk.customers import UNKNOWN_KIND, ShelfVisit  # noqa: E402
from test_lane_kind import check, shelf_visit  # noqa: E402
from test_lane_kind import judge_with as lane_judge  # noqa: E402
from test_overview_instant import frame_at  # noqa: E402
from test_sensed_lock import UNKNOWN, count, fuser, visit  # noqa: E402
from test_sensor_instant import judge_with, put, sensed  # noqa: E402

TOOK_TWO_PUT_ONE = [count(3000.0, "L1", -1), count(3500.0, "L2", -1), count(4000.0, "L2", 1)]
TWO_LOCKS = [("cantata", 7, 3000.0), ("donggwaru", 8, 3500.0)]
TOOK_AND_PUT = [count(3000.0, "L1", -1), count(3500.0, "L2", 1)]


def putting(f: ShelfEventFuser, *puts: tuple) -> ShelfEventFuser:
    """puts = 놓은 순간에 정해 둔 사람 (종류, 손님, 확실한가, 센서 시각 ms)."""
    f.put_by = lambda sensor: [(name, pid, sure) for name, pid, sure, ms in puts if any(s.at_ms == ms for s in sensor)]
    return f


def parts(f: ShelfEventFuser, v: ShelfVisit) -> list[tuple]:
    out = [f.detail_visit(v, 2000.0, 5000.0), *f.take_shares()]
    return [(p.person_id, p.removed_kinds, p.added_kinds) for p in out]


# ---------------------------------------------------------------------- 주인을 못 정한 방문

def test_put_goes_to_the_customer_decided_at_that_moment_not_to_the_first_one():
    # 5차 C14: 7번 · 8번이 하나씩 꺼냈고 8번이 도로 놓았다 — 예전에는 나눈 방문의 첫 사람(7번)에게서 뺐다
    both = visit(["cantata", "donggwaru"], ["donggwaru"])
    assert parts(fuser(TOOK_TWO_PUT_ONE, TWO_LOCKS), both) == [(7, ("cantata",), ("donggwaru",)), (8, ("donggwaru",), ())]
    f = putting(fuser(TOOK_TWO_PUT_ONE, TWO_LOCKS), ("donggwaru", 8, False, 4000.0))
    first = f.detail_visit(both, 2000.0, 5000.0)
    rest = f.take_shares()
    assert [(p.person_id, p.removed, p.added, p.added_kinds) for p in [first, *rest]] == [(7, 1, 0, ()), (8, 1, 1, ("donggwaru",))]
    assert f"꺼냄: donggwaru ({LOCKED}) · 놓음: donggwaru ({PUT_AT}) -> 손님 8" in rest[0].detail
    assert f.records[-1].how == f"{LOCKED} — 사람별로 나눔 ({UNKNOWN}) · 놓은 것은 {PUT_AT}에게"
    assert "놓은 사람: donggwaru → 손님 8" in f.records[-1].detail


def test_put_nobody_decided_stays_with_the_first_customer():
    f = putting(fuser(TOOK_TWO_PUT_ONE, TWO_LOCKS))
    assert parts(f, visit(["cantata", "donggwaru"], ["donggwaru"])) == [(7, ("cantata",), ("donggwaru",)), (8, ("donggwaru",), ())]
    assert f.records[-1].how == f"{LOCKED} — 사람별로 나눔 ({UNKNOWN})"


def test_customer_who_only_put_gets_a_share_of_their_own():
    # 7번이 칸타타를 꺼내는 동안 9번이 (앞 방문에서 집은) 동과루를 도로 놓았다
    f = putting(fuser(TOOK_AND_PUT, [("cantata", 7, 3000.0)]), ("donggwaru", 9, False, 3500.0))
    first = f.detail_visit(visit(["cantata"], ["donggwaru"]), 2000.0, 5000.0)
    rest = f.take_shares()
    assert [(p.person_id, p.removed, p.added) for p in [first, *rest]] == [(7, 1, 0), (9, 0, 1)]
    assert f"꺼낸 것 없음 · 놓음: donggwaru ({PUT_AT}) -> 손님 9" in rest[0].detail


def test_visit_with_only_puts_by_one_customer_is_that_customers_visit():
    f = putting(fuser([count(3500.0, "L2", 1)]), ("donggwaru", 8, False, 3500.0))
    assert parts(f, visit([], ["donggwaru"])) == [(8, (), ("donggwaru",))]
    assert f.records[-1].how == f"{PUT_AT} ({UNKNOWN})" and f.records[-1].owner == 8
    f = fuser([count(3500.0, "L2", 1)])                                     # 정해 둔 것이 없으면 예전대로 모름
    assert parts(f, visit([], ["donggwaru"])) == [(-1, (), ("donggwaru",))]


def test_take_nobody_decided_stays_unassigned_while_the_put_goes_to_its_customer():
    f = putting(fuser(TOOK_AND_PUT), ("donggwaru", 8, False, 3500.0))
    assert parts(f, visit(["cantata"], ["donggwaru"])) == [(8, (), ("donggwaru",)), (-1, ("cantata",), ())]
    assert f.records[-1].how == f"{UNKNOWN} · 놓은 것은 {PUT_AT}에게"


def test_no_more_puts_are_given_than_the_visit_counts():
    f = putting(fuser([count(3500.0, "L2", 1)]), ("donggwaru", 8, False, 3500.0), ("donggwaru", 7, False, 3500.0))
    assert parts(f, visit([], ["donggwaru"])) == [(8, (), ("donggwaru",))]


# ---------------------------------------------------------------------- 주인을 정한 방문

def test_visit_owner_keeps_a_put_that_was_not_sure():
    f = putting(fuser(TOOK_AND_PUT, band=(7,)), ("donggwaru", 8, False, 3500.0))
    assert parts(f, visit(["cantata"], ["donggwaru"])) == [(7, ("cantata",), ("donggwaru",))]
    assert f.records[-1].how == "선반 앞 한 명"


def test_put_by_the_one_hand_on_the_lane_leaves_the_visits_owner():
    f = putting(fuser(TOOK_AND_PUT, band=(7,)), ("donggwaru", 8, True, 3500.0))
    first = f.detail_visit(visit(["cantata"], ["donggwaru"]), 2000.0, 5000.0)
    rest = f.take_shares()
    assert [(p.person_id, p.removed, p.added) for p in [first, *rest]] == [(7, 1, 0), (8, 0, 1)]
    assert "꺼냄: cantata (선반 앞 한 명) -> 손님 7" in first.detail
    assert f.records[-1].how == f"선반 앞 한 명 · 놓은 것은 {PUT_AT}에게"


def test_put_decided_for_the_visits_owner_changes_nothing():
    f = putting(fuser(TOOK_AND_PUT, band=(7,)), ("donggwaru", 7, True, 3500.0))
    assert parts(f, visit(["cantata"], ["donggwaru"])) == [(7, ("cantata",), ("donggwaru",))]
    assert f.records[-1].how == "선반 앞 한 명" and f.take_shares() == []


# ---------------------------------------------------------------------- 센서만의 방문

def test_sensor_only_put_takes_the_customer_decided_at_that_moment():
    one = [count(3000.0, "L1", 1)]
    assert [v.person_id for v in fuser(one).sensor_only(20000.0)] == [-1]   # 선반 앞에 둘 — 못 정한다
    f = putting(fuser(one), ("cantata", 8, False, 3000.0))
    assert [(v.person_id, v.added) for v in f.sensor_only(20000.0)] == [(8, 1)] and f.records[-1].how == PUT_AT
    f = putting(fuser(one, band=(7,)), ("cantata", 8, False, 3000.0))       # 선반 앞 한 명으로 정해지면 그대로
    assert [v.person_id for v in f.sensor_only(20000.0)] == [7]


# ---------------------------------------------------------------------- 그 순간 누가 놓았나 (DualJudge._put_owners)

def test_put_by_the_one_hand_on_the_lane_is_sure():
    judge, risk = judge_with([put(1000.0)])
    judge.fuser._touch_owners = lambda start, end, shelf: {2}
    judge._count_sensed(frame_at(1000.0))
    row = sensed(judge)[0]
    assert (row["pid"], row["count"], row["how"], row["sure"]) == (2, -1, "손-칸 접촉", True)
    assert judge._put_owners(judge.fuser.sensors) == [("cantata", 2, True)]
    assert judge._locked(judge.fuser.sensors) == []                         # 꺼낸 것만 '정해 둔 주인' 이다
    assert judge.fuser.put_by == judge._put_owners


def test_put_by_the_only_customer_at_the_shelf_is_not_sure():
    judge, risk = judge_with([put(1000.0)])
    judge.fuser.note_band(950.0, 2)
    judge._count_sensed(frame_at(1000.0))
    assert judge._put_owners(judge.fuser.sensors) == [("cantata", 2, False)]


def test_put_nobody_was_decided_for_is_not_reported():
    judge, risk = judge_with([put(1000.0)])
    judge.fuser.note_band(950.0, 1)
    judge.fuser.note_band(960.0, 2)
    judge._count_sensed(frame_at(1000.0))
    assert judge._put_owners(judge.fuser.sensors) == []


def test_put_whose_visit_already_ended_is_not_reported():
    judge, risk = judge_with([put(1000.0)])
    judge.fuser.note_band(950.0, 2)
    judge._count_sensed(frame_at(1000.0))
    judge.fuser._sensor_used.add(0)
    judge._settle_sensed()
    assert judge._put_owners(judge.fuser.sensors) == []


# ---------------------------------------------------------------------- 다른 종류가 놓임 (나눈 몫도 본다)

def test_wrong_item_put_is_fixed_in_the_share_that_holds_the_put():
    # 1번이 칸타타(L1)를 꺼내는 동안 2번이 동과루 레인(L2)에 무엇을 놓았다 (2번의 손이 그 칸에 닿았다) — 아무도 동과루를 가진 적이 없다
    judge, risk = lane_judge([count(3000.0, "L1", -1), count(5000.0, "L2", 1)])
    judge.fuser.note_band(2500.0, 1)
    judge.fuser.put_by = lambda sensor: [("donggwaru", 2, True)] if any(s.at_ms == 5000.0 for s in sensor) else []
    used = set(judge.fuser._sensor_used)
    fused = judge.fuser.detail_visit(shelf_visit(), 2000.0, 6000.0)
    shares = judge.fuser.take_shares()
    assert [(v.person_id, v.added_kinds) for v in [fused, *shares]] == [(1, ()), (2, ("donggwaru",))]
    out = judge._lane_check(fused, shares, sorted(judge.fuser._sensor_used - used), 2000.0, 6000.0)
    assert [(a["lane"], a["pid"]) for a in judge.kind_finds] == [("L2", 2)]      # 놓은 손님에게 적는다
    assert out.added_kinds == () and (shares[0].person_id, shares[0].added, shares[0].added_kinds) == (2, 1, (UNKNOWN_KIND,))
    assert "레인의 상품과 다른 물품이 놓임" in out.detail


def test_lane_check_without_shares_is_unchanged():
    judge, risk = lane_judge([count(3000.0, "L1", -1), count(5000.0, "L2", 1)])
    judge.fuser.note_band(2500.0, 1)
    out = check(judge, shelf_visit())
    assert out.added_kinds == (UNKNOWN_KIND,) and len(judge.kind_finds) == 1
