"""센서가 센 방문에 종류를 적고 (한계 D-44), 센서 레인에 그 레인의 상품이 아닌 것이 놓였는지 본다 (fusion.lane_kind_check, 후속 96).

평소에는 센서 레인의 종류 = 센서 (레인의 상품). 놓음 기록이 장부(그 종류를 가진 적이 없다)나 선반 물품 종류 검사
(그 자리에 다른 종류가 섰다 — fusion.shelf_kind_check, 후속 97. 후속 96 에서는 선반 지도의 '생김'이었다)와
어긋날 때만 그 놓음의 종류를 카메라 쪽으로 적고, 손님은 확인 필요, 레인 알림을 남긴다.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

from src.core.config import FusionConfig  # noqa: E402
from src.core.types import RiskLevel  # noqa: E402
from src.risk.customers import UNKNOWN_KIND, HeldItem, ShelfVisit  # noqa: E402
from test_overview_instant import frame_at, make_judge  # noqa: E402
from test_sensor_kinds import count, fuser, visit  # noqa: E402

KINDS = {"L1": "cantata", "L2": "donggwaru"}


# ---------------------------------------------------------------------- 센서가 센 방문의 종류 (D-44)

def test_visit_the_shelf_map_missed_carries_the_sensor_kind():
    # 5차 C05: 선반 지도는 '변화 없음', 센서 L2 가 꺼냄 1 — 전에는 종류 빈칸(종류 모름 1개)으로 장부에 들어갔다
    f = fuser([count(3000.0, "L2", -1)])
    out = f.detail_visit(visit(), 2000.0, 5000.0)
    assert (out.removed, out.removed_kinds, out.added_kinds) == (1, ("donggwaru",), ())


def test_sensor_kinds_and_camera_kinds_are_written_together():
    f = fuser([count(3000.0, "L1", -1), count(3500.0, "L2", 1)])
    out = f.detail_visit(visit(["applecider"]), 2000.0, 5000.0)             # 애플사이다는 센서가 없는 종류 — 카메라가 본 대로
    assert (out.removed, out.added) == (2, 1)
    assert sorted(out.removed_kinds) == ["applecider", "cantata"] and out.added_kinds == ("donggwaru",)


def test_sensor_wins_over_the_shelf_map_on_its_lanes():
    # 선반 지도는 동과루를 못 봤다 (5차 N04) — 센서가 센 만큼이 그 종류의 개수다
    f = fuser([count(3000.0, "L1", -1), count(3200.0, "L2", -1)])
    out = f.detail_visit(visit(["cantata"]), 2000.0, 5000.0)
    assert sorted(out.removed_kinds) == ["cantata", "donggwaru"]


def test_visit_without_a_sensor_record_keeps_the_shelf_map_kinds():
    f = fuser([])
    out = f.detail_visit(visit(["cantata"]), 2000.0, 5000.0)                # 센서가 놓쳤다 (5차 C21) — 선반 지도 그대로
    assert (out.removed, out.removed_kinds) == (1, ("cantata",))


def test_sensor_only_visit_carries_the_lane_kind():
    f = fuser([count(5000.0, "L1", -2), count(9000.0, "L2", 1)])
    took, put = f.sensor_only(20000.0)
    assert (took.removed_kinds, took.added_kinds) == (("cantata", "cantata"), ())
    assert (put.removed_kinds, put.added_kinds) == ((), ("donggwaru",))


# ---------------------------------------------------------------------- 레인의 상품이 아닌 것이 놓였나

def judge_with(sensors: list, **cfg):
    judge, risk = make_judge(overview_instant=True, item_tracks=True, lane_kind_check=True, sensor_kinds=dict(KINDS), **cfg)
    judge.fuser.sensors = sorted(sensors, key=lambda s: s.time_ms)
    judge.fuser.slot_shelf = {"L1": "shelf", "L2": "shelf"}
    return judge, risk


def shelf_visit(removed=(), added=(), pid=-1) -> ShelfVisit:
    return ShelfVisit(pid, "shelf", 0, 0, len(removed), len(added), "shelf", "[shelf] …", removed_kinds=tuple(removed),
                      added_kinds=tuple(added))


def check(judge, seen: ShelfVisit, start=2000.0, end=6000.0):
    """선반 방문 하나를 묶고 (detail_visit) 레인 확인까지 — DualJudge._release 가 하는 순서."""
    used = set(judge.fuser._sensor_used)
    fused = judge.fuser.detail_visit(seen, start, end)
    shares = judge.fuser.take_shares()
    return judge._lane_check(fused, shares, sorted(judge.fuser._sensor_used - used), start, end)


def test_putting_back_what_was_taken_is_fine():
    judge, risk = judge_with([count(3000.0, "L1", -1), count(5000.0, "L1", 1)])
    judge.fuser.note_band(2500.0, 1)
    out = check(judge, shelf_visit())
    assert out.lane_mismatch == () and judge.lane_alerts == [] and out.added_kinds == ("cantata",)


def test_putting_back_an_item_taken_on_an_earlier_visit_is_fine():
    judge, risk = judge_with([count(5000.0, "L1", 1)])
    risk.book.add_shelf_visit(shelf_visit(["cantata"], pid=1), 1000.0)             # 앞 방문에서 칸타타를 집었다
    judge.fuser.note_band(4500.0, 1)
    out = check(judge, shelf_visit())
    assert out.lane_mismatch == () and judge.lane_alerts == []


def test_put_on_a_lane_nobody_took_from_is_a_mismatch():
    # 칸타타(L1)를 집어 동과루 레인(L2)에 놓았다 — 센서: L1 -1, L2 +1
    judge, risk = judge_with([count(3000.0, "L1", -1), count(5000.0, "L2", 1)])
    judge.fuser.note_band(2500.0, 1)
    out = check(judge, shelf_visit())
    assert out.lane_mismatch == ("L2 (donggwaru 자리) 에 다른 물품",)
    assert out.removed_kinds == ("cantata",) and out.added_kinds == (UNKNOWN_KIND,)     # 놓인 것의 종류는 모름 — 동과루로 적지 않는다
    assert (out.removed, out.added) == (1, 1)                                           # 개수는 센서 그대로
    alert = judge.lane_alerts[0]
    assert (alert["lane"], alert["kind"], alert["seen"], alert["pid"]) == ("L2", "donggwaru", None, 1)
    assert "가진 적이 없음" in alert["why"] and "레인의 상품과 다른 물품이 놓임" in out.detail


def stand(judge, start_ms: float, seconds: float, items: list, blocked: bool = False) -> None:
    """선반 카메라가 그 시간 동안 본 선반 (선반 물품 종류 검사에 바로 넣는다)."""
    for i in range(int(seconds * 10)):
        for e in judge.kinds.update(start_ms + i * 100.0, items, blocked):
            judge._kind_event(e)


CANTATA_SPOT, DONGGWARU_SPOT = (300, 100, 330, 160), (260, 100, 290, 160)


def test_another_kind_standing_on_the_lane_is_a_mismatch_even_if_the_customer_took_from_that_lane():
    # 칸타타(L1) · 동과루(L2)를 꺼내고 L1 에 동과루를 놓았다 — 센서로는 '칸타타를 되돌림'과 같다.
    # 선반 카메라가 사람이 비킨 뒤 칸타타 자리에 동과루가 서 있는 것을 봤다 (선반 지도는 같은 자리의 종류 바뀜을 변화로 안 친다)
    judge, risk = judge_with([count(3000.0, "L1", -1), count(3200.0, "L2", -1), count(5000.0, "L1", 1)], shelf_kind_check=True)
    risk.book.add_shelf_visit(shelf_visit(pid=1), 500.0)
    judge.fuser.note_band(2500.0, 1)
    stand(judge, 0.0, 1.5, [["cantata", *CANTATA_SPOT, 0.9], ["donggwaru", *DONGGWARU_SPOT, 0.9]])
    stand(judge, 2000.0, 4.0, [], blocked=True)
    stand(judge, 6000.0, 1.5, [["donggwaru", *CANTATA_SPOT, 0.9], ["donggwaru", *DONGGWARU_SPOT, 0.9]])
    out = check(judge, shelf_visit())
    assert out.lane_mismatch == ("L1 (cantata 자리) 에 donggwaru",)
    assert sorted(out.removed_kinds) == ["cantata", "donggwaru"] and out.added_kinds == ("donggwaru",)   # 들고 나간 것은 칸타타
    assert (out.removed, out.added) == (2, 1)       # 개수는 센서 그대로
    (alert,) = judge.lane_alerts                    # 검사가 먼저 알렸다 — 방문 쪽은 종류만 고치고 또 알리지 않는다
    assert (alert["lane"], alert["kind"], alert["seen"], alert["pid"]) == ("L1", "cantata", "donggwaru", 1)
    assert risk.book.customers[1].lane_notes == ["L1 (cantata 자리) 에 donggwaru"]


def test_camera_extra_put_and_the_sensor_put_are_one_item():
    # 선반 지도가 그 놓음을 '동과루 생김'으로 따로 봐서 카메라 몫으로 이미 더해져 있다 — 센서의 놓음과 같은 물건, 한 번만 센다
    judge, risk = judge_with([count(3000.0, "L1", -1), count(3200.0, "L2", -1), count(5000.0, "L1", 1)], shelf_kind_check=True)
    judge.fuser.note_band(2500.0, 1)
    stand(judge, 0.0, 1.5, [["cantata", *CANTATA_SPOT, 0.9], ["donggwaru", *DONGGWARU_SPOT, 0.9]])
    stand(judge, 2000.0, 4.0, [], blocked=True)
    stand(judge, 6000.0, 1.5, [["donggwaru", *CANTATA_SPOT, 0.9], ["donggwaru", *DONGGWARU_SPOT, 0.9]])
    out = check(judge, shelf_visit(["cantata", "donggwaru"], ["donggwaru"]))
    assert out.added_kinds == ("donggwaru",) and (out.removed, out.added) == (2, 1)


def test_shelf_map_alone_seeing_another_kind_appear_is_not_a_mismatch():
    # 후속 96 의 근거 ② (선반 지도의 '생김') 는 뺐다 — 선반 물품 종류 검사가 확인한 것만 쓴다
    judge, risk = judge_with([count(3000.0, "L1", -1), count(3200.0, "L2", -1), count(5000.0, "L1", 1)])
    judge.fuser.note_band(2500.0, 1)
    out = check(judge, shelf_visit(["cantata", "donggwaru"], ["donggwaru"]))
    assert out.lane_mismatch == () and judge.lane_alerts == []


def test_shelf_map_confirming_the_lane_kind_is_fine():
    judge, risk = judge_with([count(3000.0, "L1", -1), count(5000.0, "L1", 1)])
    judge.fuser.note_band(2500.0, 1)
    out = check(judge, shelf_visit(["cantata"], ["cantata"]))
    assert out.lane_mismatch == () and judge.lane_alerts == []


def test_shelf_map_put_without_a_sensor_put_is_not_a_mismatch():
    # 5차 C17: 선반 지도만 '동과루 놓음'을 봤고 센서에는 놓음이 없다 — 카메라가 읽은 종류만으로는 걸지 않는다
    judge, risk = judge_with([count(3000.0, "L1", -1)])
    judge.fuser.note_band(2500.0, 1)
    out = check(judge, shelf_visit(["cantata"], ["donggwaru"]))
    assert out.lane_mismatch == () and judge.lane_alerts == []


def test_unknown_kind_in_hand_counts_as_having_it():
    judge, risk = judge_with([count(5000.0, "L2", 1)])
    risk.book.add_shelf_visit(ShelfVisit(1, "shelf", 0, 0, 1, 0, "shelf", "[shelf] 사라짐"), 1000.0)   # 종류를 모르는 1개
    judge.fuser.note_band(4500.0, 1)
    out = check(judge, shelf_visit())
    assert out.lane_mismatch == ()


def test_nobody_known_at_the_shelf_is_not_a_mismatch():
    judge, risk = judge_with([count(5000.0, "L2", 1)])
    out = check(judge, shelf_visit())
    assert out.lane_mismatch == () and judge.lane_alerts == []              # 누가 있었는지 모르면 장부로는 말할 수 없다


def test_item_counted_first_by_the_sensor_is_not_counted_as_held():
    # 센서로 먼저 센 줄(후속 95)은 이 방문의 꺼냄 · 놓음 자체다 — '가진 것'으로 두 번 치지 않는다
    judge, risk = judge_with([count(3000.0, "L1", -1), count(5000.0, "L2", 1)])
    risk.book.add_held(HeldItem(1, "donggwaru", 10, 20, 5000.0, None, -1, (1, 0)), 5000.0)
    risk.book.add_held(HeldItem(1, "cantata", 10, 20, 3000.0, None, 1, (0, 0)), 3000.0)
    judge.fuser.note_band(2500.0, 1)
    out = check(judge, shelf_visit())
    assert out.lane_mismatch == ("L2 (donggwaru 자리) 에 다른 물품",)


def test_setting_off_changes_nothing():
    judge, risk = make_judge(overview_instant=True, item_tracks=True, sensor_kinds=dict(KINDS))
    assert not FusionConfig().lane_kind_check
    judge.fuser.sensors = [count(3000.0, "L1", -1), count(5000.0, "L2", 1)]
    judge.fuser.slot_shelf = {"L1": "shelf", "L2": "shelf"}
    judge.fuser.note_band(2500.0, 1)
    out = check(judge, shelf_visit())
    assert out.lane_mismatch == () and out.added_kinds == ("donggwaru",)


def test_sensor_only_put_on_a_lane_the_customer_never_took_from():
    judge, risk = judge_with([count(5000.0, "L2", 1)])
    risk.book.add_shelf_visit(shelf_visit(["cantata"], pid=1), 1000.0)
    judge.fuser.note_band(4800.0, 1)
    (out,) = judge._sensor_only(20000.0)
    assert out.lane_mismatch == ("L2 (donggwaru 자리) 에 다른 물품",) and out.person_id == 1


# ---------------------------------------------------------------------- 판정

def test_customer_who_put_a_wrong_item_is_not_cleared():
    judge, risk = judge_with([])
    c = risk.book.add_shelf_visit(ShelfVisit(1, "shelf", 0, 0, 1, 1, "shelf", "[shelf] …", removed_kinds=("cantata",),
                                             added_kinds=(UNKNOWN_KIND,), lane_mismatch=("L2 (donggwaru 자리) 에 다른 물품",)), 1000.0)
    event = risk._judge(c, frame_at(9000.0))
    assert event.level == RiskLevel.REVIEW
    assert "레인의 상품과 다른 물품을 놓음: L2 (donggwaru 자리) 에 다른 물품 — 확인 필요" in event.reason


def test_alarm_stays_an_alarm():
    judge, risk = judge_with([])
    c = risk.book.add_shelf_visit(ShelfVisit(1, "shelf", 0, 0, 2, 1, "shelf", "[shelf] …", removed_kinds=("cantata", "donggwaru"),
                                             added_kinds=("donggwaru",), lane_mismatch=("L1 (cantata 자리) 에 donggwaru",)), 1000.0)
    event = risk._judge(c, frame_at(9000.0))
    assert event.level == RiskLevel.HIGH_RISK and "레인의 상품과 다른 물품을 놓음" in event.reason


# ---------------------------------------------------------------------- 센서 기록 이어 읽기

def test_sensor_record_that_does_not_follow_the_one_before_is_read_from_the_counts(tmp_path):
    import shoot3_eval

    path = tmp_path / "N11.csv"
    path.write_text("time_sec,lane,event,before,after,delta,in_video,start_sec\n"
                    "6.61,L3,REMOVE,2,1,-1,1,4.648\n"
                    "7.61,L1,REMOVE,1,0,-1,1,3.878\n"
                    "12.61,L1,ADD,0,1,1,1,11.186\n"
                    "13.61,L3,ADD,0,2,2,1,12.156\n", encoding="utf-8")       # 5차 N11: L3 은 1개 남았는데 '0 → 2'로 적혔다
    events = shoot3_eval.load_sensor(path, 0.0)
    assert [(e.slot, e.delta_g) for e in events] == [("L3", -1.0), ("L1", -1.0), ("L1", 1.0), ("L3", 1.0)]


def test_sensor_record_is_left_alone_when_the_counts_would_flip_it(tmp_path):
    import shoot3_eval

    path = tmp_path / "x.csv"
    path.write_text("time_sec,lane,event,before,after,delta,in_video,start_sec\n"
                    "1.0,L1,REMOVE,3,2,-1,1,\n"
                    "5.0,L1,REMOVE,3,2,-1,1,\n", encoding="utf-8")           # 뒤 개수 차이가 0 — 적힌 그대로 둔다
    assert [e.delta_g for e in shoot3_eval.load_sensor(path, 0.0)] == [-1.0, -1.0]


def test_live_sensor_rows_are_read_in_continuity_too():
    """실시간 쪽도 같은 규칙 — 앞 개수가 앞 기록의 뒤 개수와 다르면 뒤 개수끼리의 차이로 읽는다."""
    from src.inputs.live_feeds import sensor_event

    def row(at, event, before, after, lane=3):
        return {"sent": 1000.0 + at, "data": {"message_type": "EVENT", "event": event, "lane_id": lane,
                                               "previous_count": before, "current_count": after}}

    last: dict[str, int] = {}
    first = sensor_event(row(6.6, "REMOVE", 2, 1), 1000.0, last=last)
    second = sensor_event(row(13.6, "ADD", 0, 2), 1000.0, last=last)        # 5차 N11: 적힌 것은 +2, 실제 +1
    assert (first.delta_g, second.delta_g) == (-1.0, 1.0)
    assert sensor_event(row(13.6, "ADD", 0, 2), 1000.0).delta_g == 2.0      # last 를 안 주면 적힌 그대로


def test_live_sensor_continuity_follows_rows_it_does_not_emit():
    """RESYNC · 안 쓰는 레인의 줄도 개수를 바꾼다 — 그 뒤 기록을 그 개수에서 이어 읽는다. 방향이 뒤집히면 적힌 그대로."""
    from src.inputs.live_feeds import sensor_event

    def row(event, before, after, lane=1):
        return {"sent": 1001.0, "data": {"message_type": "EVENT", "event": event, "lane_id": lane,
                                         "previous_count": before, "current_count": after}}

    last: dict[str, int] = {}
    assert sensor_event(row("REMOVE", 3, 2), 1000.0, last=last).delta_g == -1.0
    assert sensor_event(row("RESYNC", 2, 5), 1000.0, last=last) is None      # 채워 넣음 — 판정에는 안 넣는다
    assert sensor_event(row("REMOVE", 5, 4), 1000.0, last=last).delta_g == -1.0   # RESYNC 뒤 개수에서 이어진다
    assert sensor_event(row("ADD", 2, 3), 1000.0, last=last).delta_g == 1.0  # 4 → 3 은 방향이 뒤집힌다 — 적힌 그대로 +1
    assert sensor_event(row("REMOVE", 9, 8, lane=2), 1000.0, lanes=("L1",), last=last) is None
    assert last["L2"] == 8


def test_recorded_sensor_continuity_follows_resync_rows(tmp_path):
    """녹화본도 RESYNC · 영상 밖 줄의 개수를 따라간다 — 채워 넣은 뒤의 기록을 잘못 고치지 않는다."""
    import shoot3_eval

    f = tmp_path / "X.csv"
    f.write_text("time_sec,lane,event,before,after,delta,in_video\n"
                 "1.0,L1,REMOVE,3,2,-1,1\n"
                 "2.0,L1,RESYNC,2,5,0,1\n"
                 "3.0,L1,REMOVE,5,4,-1,1\n"
                 "4.0,L1,REMOVE,4,2,-2,0\n"
                 "5.0,L1,REMOVE,2,1,-1,1\n", encoding="utf-8")
    assert [e.delta_g for e in shoot3_eval.load_sensor(f, 0.0)] == [-1.0, -1.0, -1.0]
