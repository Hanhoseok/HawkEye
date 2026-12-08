"""센서 기록이 온 순간 그 개수를 손님 장부에 먼저 넣는다 (fusion.sensor_instant, 후속 95).

선반 방문의 개수는 선반을 가린 사람이 비켜야 나온다. 센서 기록은 안 기다려도 된다 — 기록이 온 장면에 +1 / −1 을 넣고,
그 기록을 묶은 방문이 장부에 들어오면 지운다 (방문의 개수 · 주인이 대신한다).
규칙: 센서 레인의 종류는 센서가 적은 만큼이 그 종류의 개수다 — 카메라가 그 종류를 손에서 보고 먼저 센 것은 지운다.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from src.core.config import FusionConfig, RiskConfig  # noqa: E402
from src.fusion.judge import SENSOR_COUNTS  # noqa: E402
from src.fusion.shelf_events import SensorEvent  # noqa: E402
from src.risk.customers import CustomerBook, HeldItem  # noqa: E402
from test_dwell_payment import zones  # noqa: E402
from test_item_tracks import OUT, Q, SHELF, Run, box, feed  # noqa: E402
from test_overview_instant import frame_at, make_judge  # noqa: E402

KINDS = {"L1": "cantata", "L2": "donggwaru"}


def judge_with(sensors: list, **cfg):
    judge, risk = make_judge(overview_instant=True, item_tracks=True, sensor_instant=True, sensor_kinds=KINDS, **cfg)
    judge.fuser.sensors = sorted(sensors, key=lambda s: s.time_ms)
    return judge, risk


def took(ms: float, lane: str = "L1", n: int = 1, start: float | None = None) -> SensorEvent:
    return SensorEvent(ms, lane, -float(n), unit="count", start_ms=start)


def put(ms: float, lane: str = "L1", n: int = 1) -> SensorEvent:
    return SensorEvent(ms, lane, float(n), unit="count")


def sensed(judge) -> list[dict]:
    return [h for h in judge.held if h.get("cam") == "sensor"]


def taken(risk, pid: int) -> int:
    return risk.book.customers[pid].taken if pid in risk.book.customers else 0


def pick(judge, run: Run, name: str = "cantata", people: list | None = None) -> None:
    feed(judge, run, [box(name, SHELF)], people, times=6)
    for at in OUT:
        feed(judge, run, [box(name, at)], people)


# ---------------------------------------------------------------------- 기록이 온 순간 센다

def test_record_is_counted_when_it_arrives_not_before():
    judge, risk = judge_with([took(3000.0, start=2400.0)])
    judge.fuser.note_band(2500.0, 1)
    judge._count_sensed(frame_at(2900.0))
    assert sensed(judge) == [] and taken(risk, 1) == 0                      # 기록이 아직 안 왔다
    judge._count_sensed(frame_at(3033.0))
    c = risk.book.customers[1]
    assert c.taken == 1 and c.count_detail() == "센서가 셈 +1개"
    assert [(a.kind, a.count, a.evidence, a.detail) for a in c.actions] == [("SENSED", 1, "센서", "cantata")]
    row = sensed(judge)[0]
    assert (row["pid"], row["counted"], row["how"], row["seen_ms"], row["ms"]) == (1, True, "선반 앞 한 명", 2400.0, 3033.0)
    judge._count_sensed(frame_at(3066.0))
    assert risk.book.customers[1].taken == 1 and len(sensed(judge)) == 1    # 한 번만


def test_two_units_in_one_record_are_two_items():
    judge, risk = judge_with([took(3000.0, n=2)])
    judge.fuser.note_band(2900.0, 1)
    judge._count_sensed(frame_at(3033.0))
    assert risk.book.customers[1].taken == 2 and risk.book.customers[1].picked_kinds() == {"cantata": 2}


def test_put_back_takes_one_off_at_once():
    judge, risk = judge_with([took(3000.0), put(6000.0)])
    judge.fuser.note_band(2900.0, 1)
    judge._count_sensed(frame_at(3033.0))
    judge.fuser.note_band(5900.0, 1)
    judge._count_sensed(frame_at(6033.0))
    c = risk.book.customers[1]
    assert c.taken == 0 and c.count_detail() == "센서가 셈 +0개" and c.picked_kinds() == {}
    assert [h["count"] for h in sensed(judge)] == [1, -1]


def test_lane_without_a_kind_and_record_already_in_a_visit_are_skipped():
    judge, risk = judge_with([took(3000.0, "L9"), took(3100.0)])
    judge.fuser.note_band(2900.0, 1)
    judge.fuser._sensor_used.add(1)                                         # 선반 방문이 이미 묶어 갔다
    judge._count_sensed(frame_at(3200.0))
    assert sensed(judge) == [] and taken(risk, 1) == 0


def test_setting_is_off_unless_asked_and_needs_sensor_kinds():
    assert not FusionConfig().sensor_instant
    judge, risk = make_judge(overview_instant=True, item_tracks=True, sensor_instant=True)   # 센서 레인의 종류를 안 줬다
    judge.fuser.sensors = [took(3000.0)]
    judge.fuser.note_band(2900.0, 1)
    judge._count_sensed(frame_at(3033.0))
    assert sensed(judge) == [] and taken(risk, 1) == 0


# ---------------------------------------------------------------------- 카메라가 먼저 센 것과 겹치지 않는다

def test_record_replaces_the_item_the_camera_counted_first():
    judge, risk = judge_with([took(3000.0)])
    run = Run()
    pick(judge, run)                                                        # 카메라가 손에서 보고 먼저 +1
    assert risk.book.customers[1].taken == 1 and run.ms < 3000.0
    judge._count_sensed(frame_at(3033.0))
    assert risk.book.customers[1].taken == 1                                # 2 가 아니다 — 센서가 대신 센다
    cam = next(h for h in judge.held if h.get("item") is not None)
    assert (cam["until_ms"], cam["by"]) == (3033.0, "sensor")
    row = sensed(judge)[0]
    assert (row["pid"], row["how"], row["backed"]) == (1, "그 종류를 손에 든 사람", True)


def test_camera_item_of_that_kind_is_not_added_while_the_sensor_counts_it():
    judge, risk = judge_with([took(1000.0)])
    judge.fuser.note_band(950.0, 1)
    judge._count_sensed(frame_at(1000.0))
    run = Run(start_ms=1033.0)
    pick(judge, run)                                                        # 같은 종류를 카메라가 뒤에 봤다 — 같은 물건이다
    assert risk.book.customers[1].taken == 1
    cam = next(h for h in judge.held if h.get("item") is not None)
    assert (cam["counted"], cam["why"], cam["by"]) == (False, SENSOR_COUNTS, "sensor")


def test_camera_item_of_another_kind_is_still_counted():
    judge, risk = judge_with([took(1000.0)])
    judge.fuser.note_band(950.0, 1)
    judge._count_sensed(frame_at(1000.0))
    run = Run(start_ms=1033.0)
    pick(judge, run, "applecider")                                          # 센서가 없는 종류
    judge._count_sensed(frame_at(run.ms))
    assert risk.book.customers[1].taken == 2
    assert risk.book.customers[1].picked_kinds() == {"cantata": 1, "applecider": 1}


# ---------------------------------------------------------------------- 주인

def test_owner_waits_when_two_stand_there_and_nobody_holds_it():
    judge, risk = judge_with([took(1000.0)])
    judge.fuser.note_band(950.0, 1)
    judge.fuser.note_band(960.0, 2)
    judge._count_sensed(frame_at(1000.0))
    row = sensed(judge)[0]
    assert not row["counted"] and row["why"].startswith("주인 미정") and taken(risk, 1) == taken(risk, 2) == 0
    run = Run(start_ms=1033.0)
    pick(judge, run)                                                        # 손님 1 손에서 그 종류를 봤다
    judge._count_sensed(frame_at(run.ms))
    assert taken(risk, 1) == 1 and taken(risk, 2) == 0
    assert (row["pid"], row["counted"], row["how"]) == (1, True, "그 종류를 손에 든 사람")


def test_owner_moves_to_the_one_seen_holding_it():
    judge, risk = judge_with([took(1000.0)])
    judge.fuser.note_band(950.0, 2)                                         # 그 순간 선반 앞에는 손님 2 만 보였다
    judge._count_sensed(frame_at(1000.0))
    assert taken(risk, 2) == 1
    run = Run(start_ms=1033.0)
    pick(judge, run)                                                        # 든 사람은 손님 1 이다 (5차 C19)
    judge._count_sensed(frame_at(run.ms))
    assert taken(risk, 1) == 1 and taken(risk, 2) == 0
    first, second = sensed(judge)
    assert (first["pid"], first["end"], first["until_ms"]) == (2, "옮김", run.ms)
    assert (second["pid"], second["until_ms"], second["how"]) == (1, None, "그 종류를 손에 든 사람")
    judge._count_sensed(frame_at(run.ms + 33.0))
    assert len(sensed(judge)) == 2 and taken(risk, 1) == 1                  # 든 것으로 받쳐진 뒤에는 그대로


def test_second_unit_goes_to_the_holder_who_got_fewer():
    judge, risk = judge_with([took(3000.0, n=2)])
    run = Run()
    pick(judge, run)                                                        # 손님 1 이 든 것 하나만 카메라가 봤다
    judge.fuser.note_band(2900.0, 1)
    judge._count_sensed(frame_at(3033.0))
    assert risk.book.customers[1].taken == 2                                # 하나는 든 사람, 하나는 선반 앞 한 명
    assert sorted(h["how"] for h in sensed(judge)) == ["그 종류를 손에 든 사람", "선반 앞 한 명"]


def test_put_back_goes_to_the_one_customer_there_who_has_that_kind():
    judge, risk = judge_with([put(6000.0)])
    risk.book.add_held(HeldItem(1, "cantata", 10, 20, 1000.0), 1500.0)
    risk.book.add_held(HeldItem(2, "donggwaru", 10, 20, 1000.0), 1500.0)
    judge.fuser.note_band(5900.0, 1)
    judge.fuser.note_band(5950.0, 2)
    judge._count_sensed(frame_at(6033.0))
    assert taken(risk, 1) == 0 and taken(risk, 2) == 1
    assert sensed(judge)[0]["how"] == "그 종류를 가진 손님이 한 명"


# ---------------------------------------------------------------------- 방문이 대신한다

def test_visit_that_took_the_record_replaces_it():
    judge, risk = judge_with([took(3000.0)])
    judge.fuser.note_band(2900.0, 1)
    judge._count_sensed(frame_at(3033.0))
    judge._settle_sensed()
    assert risk.book.customers[1].taken == 1                                # 아직 어느 방문도 그 기록을 안 묶었다
    judge.fuser._sensor_used.add(0)
    judge._sensor_end[0] = 5000.0
    judge._settle_sensed()
    assert risk.book.customers[1].taken == 0 and risk.book.customers[1].held == []
    assert sensed(judge)[0]["until_ms"] == 5000.0 and not judge._sensor_counts_kind("cantata")
    judge._count_sensed(frame_at(5100.0))
    assert risk.book.customers[1].taken == 0                                # 다시 세지 않는다


def test_row_of_a_record_that_came_after_its_visit_does_not_end_before_it_began():
    judge, risk = judge_with([took(3000.0)])
    judge.fuser.note_band(2900.0, 1)
    judge._count_sensed(frame_at(3033.0))
    judge.fuser._sensor_used.add(0)
    judge._sensor_end[0] = 2000.0                                           # 방문은 기록이 오기 전에 끝났다 (4차 N04)
    judge._settle_sensed()
    assert sensed(judge)[0]["until_ms"] == 3033.0


# ---------------------------------------------------------------------- 손님 장부

def book() -> CustomerBook:
    return CustomerBook(RiskConfig(), zones())


def test_time_window_drop_leaves_sensor_items():
    b = book()
    b.add_held(HeldItem(1, "cantata", 20, 40, 2000.0), 2500.0)
    b.add_held(HeldItem(1, "cantata", 20, 40, 2100.0, None, 1, (0, 0)), 2500.0)
    gone = b.drop_held(1000.0, 5000.0)
    assert [h.sensor for h in gone] == [None]
    assert [h.sensor for h in b.customers[1].held] == [(0, 0)] and b.customers[1].taken == 1


def test_drop_sensed_by_record_and_by_unit():
    b = book()
    b.add_held(HeldItem(1, "cantata", 20, 40, 2000.0, None, 1, (0, 0)), 2500.0)
    b.add_held(HeldItem(2, "cantata", 20, 40, 2000.0, None, 1, (0, 1)), 2500.0)
    b.add_held(HeldItem(1, "donggwaru", 20, 40, 3000.0, None, 1, (1, 0)), 3500.0)
    assert b.drop_sensed({0}, 1) == 1 and b.customers[2].taken == 0 and b.customers[1].taken == 2
    assert b.drop_sensed({0, 1}) == 2 and b.customers[1].taken == 0
    assert b.drop_sensed({0, 1}) == 0
