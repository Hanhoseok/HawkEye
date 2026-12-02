"""센서 + 카메라를 상품 종류별로 합치기 (fusion.sensor_kinds, 후속 61 · D-24)."""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core.config import FusionConfig  # noqa: E402
from src.fusion.cross_view import CrossViewLinker  # noqa: E402
from src.fusion.shelf_events import SensorEvent, ShelfEventFuser, TimeAxis, visit_kinds  # noqa: E402
from src.risk.customers import ShelfVisit  # noqa: E402
from src.shelf.watcher import ShelfWatcher  # noqa: E402

LANES = {"L1": "shelf", "L2": "shelf", "L3": "shelf"}
KINDS = {"L1": "cantata", "L2": "donggwaru"}


def fuser(sensors, **cfg):
    config = FusionConfig(sensor_kinds=dict(KINDS), **cfg)
    return ShelfEventFuser(config, CrossViewLinker(config), TimeAxis(30.0), TimeAxis(30.0), dict(LANES), sensors)


def count(ms, lane, n):
    return SensorEvent(ms, lane, float(n), 1.0, unit="count")


def visit(removed=(), added=(), pid=1):
    return ShelfVisit(pid, "shelf", 0, 0, len(removed), len(added), "shelf", "[shelf] …", removed_kinds=tuple(removed),
                      added_kinds=tuple(added))


def test_visit_kinds_reads_fields_and_falls_back_to_the_detail_text():
    assert visit_kinds(visit(["cantata", "cantata"], ["donggwaru"])) == (Counter(cantata=2), Counter(donggwaru=1))
    old = ShelfVisit(1, "shelf", 0, 0, 2, 1, "shelf",
                     "[shelf] 사라짐: 1단 2번째 donggwaru, 1단 4번째 cantata / 생김: 2단 1번째 applecider -> 손님 1")
    assert visit_kinds(old) == (Counter(donggwaru=1, cantata=1), Counter(applecider=1))
    assert visit_kinds(ShelfVisit(1, "shelf", 0, 0, 0, 0, "shelf", "[shelf] 변화 없음 -> 손님 1")) == (Counter(), Counter())


def test_sensor_counts_its_lanes_and_camera_counts_the_rest():
    # 칸타타(L1 센서) 1개 + 애플사이다(센서 없음) 1개를 함께 꺼냄 — 예전에는 센서 개수 1로 바뀌어 애플사이다가 빠졌다
    f = fuser([count(3000.0, "L1", -1)])
    out = f.detail_visit(visit(["cantata", "applecider"]), 2000.0, 5000.0)
    assert (out.removed, out.added, out.source) == (2, 0, "sensor+vision")
    assert "센서 L1 -1개" in out.detail and "카메라 applecider -1" in out.detail


def test_same_item_seen_by_both_is_counted_once():
    f = fuser([count(3000.0, "L1", -1), count(3500.0, "L2", -2)])
    out = f.detail_visit(visit(["cantata", "donggwaru", "donggwaru"]), 2000.0, 5000.0)
    assert out.removed == 3


def test_camera_fills_what_the_sensor_missed_only_under_the_max_rule():
    # 3차 T05: 센서가 동과루 3개를 하나도 못 적었다
    out = fuser([]).detail_visit(visit(["donggwaru"] * 3), 2000.0, 5000.0)
    assert out.removed == 3 and "카메라 개수로 셈" in out.detail
    out = fuser([], sensor_kind_rule="sensor").detail_visit(visit(["donggwaru"] * 3), 2000.0, 5000.0)
    assert out.removed == 0 and "안 셈" in out.detail
    # 센서 2 · 카메라 3 → 3 (남는 1개만 카메라 개수)
    out = fuser([count(3000.0, "L2", -2)]).detail_visit(visit(["donggwaru"] * 3), 2000.0, 5000.0)
    assert out.removed == 3


def test_late_sensor_record_joins_the_visit_that_saw_that_kind():
    # 3차 N11: 방문 1(3.1~7.3초)에서 칸타타를 꺼냈는데 센서는 9.07초에 적었다 — 방문 2(8.3~11.9초, 동과루) 시간 안이다
    events = [count(9070.0, "L1", -1), count(11070.0, "L2", -1)]
    f = fuser(events, sensor_lag_seconds=3.0)
    first = f.detail_visit(visit(["cantata"]), 3100.0, 7300.0)
    second = f.detail_visit(visit(["donggwaru"]), 8300.0, 11900.0)
    assert (first.removed, second.removed) == (1, 1)
    assert first.source == "sensor+vision"
    # 늦음을 안 봐주면 칸타타가 두 번 세어진다 (방문 1 은 카메라 개수, 방문 2 는 센서 2건)
    f = fuser(events)
    assert [f.detail_visit(visit(["cantata"]), 3100.0, 7300.0).removed,
            f.detail_visit(visit(["donggwaru"]), 8300.0, 11900.0).removed] == [1, 2]


def test_late_record_of_another_kind_is_left_for_later():
    f = fuser([count(8000.0, "L2", -1)], sensor_lag_seconds=3.0)
    out = f.detail_visit(visit(["cantata"]), 3000.0, 6000.0)     # 카메라는 칸타타만 봤다 — 동과루 센서 기록은 이 방문 것이 아니다
    assert out.removed == 1
    f.note_band(6500.0, 7)
    late = f.sensor_only(20000.0)
    assert len(late) == 1 and late[0].removed == 1 and late[0].person_id == 7    # 기록 앞 늦음 시간 동안 선반 앞에 있던 사람


def test_sensor_only_keeps_records_inside_a_held_visit():
    f = fuser([count(5000.0, "L1", -1)])
    assert f.sensor_only(20000.0, [(3000.0, float("inf"), "shelf")]) == []      # 아직 안 끝난 방문 — 붙들어 둔다
    assert len(f.sensor_only(20000.0)) == 1


def test_returns_are_combined_by_kind_too():
    f = fuser([count(4000.0, "L1", 1)])
    out = f.detail_visit(visit([], ["cantata", "applecider"]), 3000.0, 6000.0)
    assert (out.removed, out.added) == (0, 2)


def test_without_sensor_kinds_the_old_rule_still_replaces_the_whole_count():
    config = FusionConfig()
    f = ShelfEventFuser(config, CrossViewLinker(config), TimeAxis(30.0), TimeAxis(30.0), dict(LANES), [count(3000.0, "L1", -1)])
    out = f.detail_visit(visit(["cantata", "applecider"]), 2000.0, 5000.0)
    assert out.removed == 1 and "센서와 다름" in out.detail


def test_slot_picture_change_is_left_out_when_slot_evidence_is_off():
    # 4차 C16: 앞 상품 둘의 자리만 맞바꿨다 — 선반 지도는 '변화 없음', 칸 그림은 '바뀜'. 상품 모델이 상품을 다 알면 칸 그림은 안 붙인다
    class Change:
        slot, start_ms, end_ms, ratio, direction = "L2", 2500.0, 4500.0, 0.13, "바뀜"

    def run(**cfg):
        f = fuser([], **cfg)
        f.note_slot_change(Change())
        return f.detail_visit(visit(), 2000.0, 5000.0)

    assert run().slot_change == "바뀜"
    assert run(slot_evidence=False).slot_change is None


def test_watcher_reports_open_visits():
    class Monitor:
        def __init__(self, name, since):
            self.name, self._occluded_since = name, since

    watcher = ShelfWatcher.__new__(ShelfWatcher)
    watcher.monitors = [({}, Monitor("shelf", 1200.0)), ({}, Monitor("side", None))]
    assert watcher.open_visits() == [(1200.0, "shelf")]


# ---------------------------------------------------------------- 변화 시작 시각 (센서 1.3 이상의 change_start_time)
def started(start_ms, confirm_ms, lane, n):
    return SensorEvent(confirm_ms, lane, float(n), 1.0, unit="count", start_ms=start_ms)


def test_start_time_joins_the_visit_it_happened_in_without_lag():
    # N11 과 같은 상황을 시작 시각으로: 칸타타는 6.5초에 움직이기 시작해 9.07초에 확정 — 늦음 설정 없이도 방문 1 에 묶인다
    f = fuser([started(6500.0, 9070.0, "L1", -1), started(10000.0, 11070.0, "L2", -1)])
    first = f.detail_visit(visit(["cantata"]), 3100.0, 7300.0)
    second = f.detail_visit(visit(["donggwaru"]), 8300.0, 11900.0)
    assert (first.removed, second.removed) == (1, 1)
    assert first.source == second.source == "sensor+vision"


def test_start_time_record_is_not_pulled_back_by_the_lag_rule():
    # 방문 A(3~6초)에서 카메라가 칸타타를 봤지만, 센서 기록은 8.5초에 시작한 다른 꺼냄 — 늦음 규칙(3초)으로 A 에 끌려가면 안 된다
    f = fuser([started(8500.0, 9500.0, "L1", -1)], sensor_lag_seconds=3.0)
    a = f.detail_visit(visit(["cantata"]), 3000.0, 6000.0)
    b = f.detail_visit(visit(["cantata"]), 8000.0, 11000.0)
    assert (a.source, b.source) == ("vision", "sensor+vision")
    # 시작 시각이 없는 옛 기록이면 예전처럼 A 가 가져간다
    f = fuser([count(9500.0, "L1", -1)], sensor_lag_seconds=3.0)
    assert f.detail_visit(visit(["cantata"]), 3000.0, 6000.0).source == "sensor+vision"


def test_sensor_only_owner_is_who_was_there_when_it_started():
    # 6.4초에 시작, 9초에 확정. 6.5초엔 7번, 8.8초엔 8번이 선반 앞 — 시작 시각으로 보면 7번 한 명
    f = fuser([started(6400.0, 9000.0, "L2", -1)], sensor_lag_seconds=3.0)
    f.note_band(6500.0, 7)
    f.note_band(8800.0, 8)
    out = f.sensor_only(20000.0)
    assert len(out) == 1 and out[0].person_id == 7
    # 확정 시각만 있으면 앞 3초 안에 두 명이 있어 주인을 못 정한다 (예전 동작)
    f = fuser([count(9000.0, "L2", -1)], sensor_lag_seconds=3.0)
    f.note_band(6500.0, 7)
    f.note_band(8800.0, 8)
    assert f.sensor_only(20000.0)[0].person_id == -1


def test_sensor_waits_on_arrival_time_not_start_time():
    # 시작 6초 · 확정 9초 — 확정 기록이 도착하기 전(now 9.5초)에는 센서만의 방문으로 내보내지 않는다 (3 × 허용 시간 = 3초)
    f = fuser([started(6000.0, 9000.0, "L1", -1)])
    assert f.sensor_only(9500.0) == []
    assert len(f.sensor_only(12500.0)) == 1


def test_load_sensor_events_reads_optional_start_sec(tmp_path):
    from src.fusion.shelf_events import load_sensor_events

    p = tmp_path / "s.csv"
    p.write_text("time_sec,slot,delta_g,confidence,start_sec\n9.07,L1,-1,1,6.5\n11.0,L2,-1,1,\n", encoding="utf-8")
    a, b = load_sensor_events(p)
    assert (a.time_ms, a.start_ms, a.at_ms) == (9070.0, 6500.0, 6500.0)
    assert (b.start_ms, b.at_ms) == (None, 11000.0)
    p.write_text("time_sec,slot,delta_g,confidence\n3.0,L1,-1,1\n", encoding="utf-8")   # 옛 형식 그대로
    assert load_sensor_events(p)[0].start_ms is None



# ---------------------------------------------------------------- 센서 · 다른 카메라와 맞춰 보기 (후속 70, 5차)
KINDS3 = {"L1": "cantata", "L2": "donggwaru", "L3": "applecider"}
SHELF = {"applecider": 1, "cantata": 1, "donggwaru": 3}


class FakeOverview:
    """전체 카메라 개수 — 방문마다 정해 둔 전 · 뒤 개수를 돌려준다 (before=None 이면 그 방문을 못 셈)."""

    fed = True

    def __init__(self, before: dict | None, after: dict | None = None):
        self.before, self.after = before, after

    def change(self, start_ms, end_ms):
        from src.fusion.overview_count import CountChange, Seen

        if self.before is None:
            return None
        b, a = Counter(self.before), Counter(self.after)
        seen = lambda c, s, e: Seen(s, e, tuple(sorted((k, n) for k, n in c.items() if n)))
        return CountChange(sum((b - a).values()), sum((a - b).values()), seen(b, 0.0, start_ms), seen(a, end_ms, end_ms + 1000.0))


def fuser3(sensors, overview=None, holders=None, **cfg):
    """세 레인 모두 센서 (5차) · 두 규칙 켬. cfg 로 끄거나 바꾼다."""
    cfg = {"sensor_other_agree": True, "sensor_kind_swap": True, **cfg}
    config = FusionConfig(sensor_kinds=dict(KINDS3), **cfg)
    return ShelfEventFuser(config, CrossViewLinker(config), TimeAxis(30.0), TimeAxis(30.0), dict(LANES), sensors,
                           overview=overview, holders=holders)


def after(**change):
    """SHELF 에서 종류별로 더하고 뺀 개수."""
    out = Counter(SHELF)
    out.update(change)
    return dict(out)


def test_sensor_and_shelf_map_agree_against_the_overview_kind():
    # 5차 C03: 센서 L3(애플사이다) -1, 선반 지도 애플사이다 -1, 전체 카메라는 동과루 -1 — 물건 하나 (예전에는 2개)
    run = lambda **cfg: fuser3([count(3500.0, "L3", -1)], FakeOverview(SHELF, after(donggwaru=-1)), **cfg).detail_visit(
        visit(["applecider"]), 3000.0, 6000.0)
    out = run()
    assert (out.removed, out.added) == (1, 0)
    assert "donggwaru -1 (센서 · 선반 지도가 같게 봄 — 안 셈)" in out.detail
    assert run(sensor_other_agree=False, sensor_kind_swap=False).removed == 2


def test_fake_return_seen_by_the_overview_only_is_dropped_when_the_others_agree():
    # 5차 T05: 센서 L2 -3, 선반 지도 동과루 3개, 전체 카메라 동과루 -3 · 애플사이다 +1 — 되돌림은 없었다
    run = lambda **cfg: fuser3([count(3500.0, "L2", -3)], FakeOverview(SHELF, after(donggwaru=-3, applecider=1)), **cfg
                               ).detail_visit(visit(["donggwaru"] * 3), 3000.0, 6000.0)
    assert (run().removed, run().added) == (3, 0)
    old = run(sensor_other_agree=False)
    assert (old.removed, old.added) == (3, 1)


def test_kind_mixup_across_directions():
    # 5차 N10-1 20.2초: 센서 동과루 +1, 선반 지도 동과루 +1, 전체 카메라 애플사이다 -1 · 동과루 +2
    out = fuser3([count(4000.0, "L2", 1)], FakeOverview(SHELF, after(applecider=-1, donggwaru=2))).detail_visit(
        visit([], ["donggwaru"]), 3000.0, 6000.0)
    assert (out.removed, out.added) == (0, 1)


def test_overview_agrees_with_the_sensor_when_counting_from_the_shelf_map():
    # 4차 N04 꼴 (count_source=shelf): 센서 칸타타 -1 · 동과루 -1, 전체 카메라 같음, 선반 지도만 동과루 -2
    sensors = lambda: [count(3500.0, "L1", -1), count(3600.0, "L2", -1)]
    seen = visit(["cantata", "donggwaru", "donggwaru"])
    out = fuser3(sensors(), FakeOverview(SHELF, after(cantata=-1, donggwaru=-1)), count_source="shelf").detail_visit(
        seen, 3000.0, 6000.0)
    assert out.removed == 2
    # 전체 카메라가 그 방문을 못 셌으면 견줄 것이 없다 — 예전처럼 선반 지도가 더 본 것을 센다
    assert fuser3(sensors(), FakeOverview(None), count_source="shelf").detail_visit(seen, 3000.0, 6000.0).removed == 3


def test_silent_sensor_keeps_what_the_cameras_saw():
    # Codex R1: 센서 기록이 없으면 '0' 은 놓침일 수 있다 — 두 카메라가 본 교환(칸타타 꺼냄 · 동과루 놓음)을 그대로 센다
    asked = []

    class Holders:
        def owners(self, names, start_ms, until_ms):
            asked.append(dict(names))
            return []

    f = fuser3([], FakeOverview(SHELF, after(cantata=-1, donggwaru=1)), holders=Holders())
    out = f.detail_visit(visit(["cantata"], ["donggwaru"], pid=0), 3000.0, 6000.0)
    assert (out.removed, out.added) == (1, 1)
    assert asked == [{"cantata": 1}]                        # 주인 못 정한 방문은 꺼낸 종류로 묻는다 (예전 그대로)
    # 4차 S1 꼴: 센서 늦음(영상 밖), 선반 지도만 칸타타 -1, 전체 카메라 변화 없음 → 1 (센서 놓침을 카메라가 메운다)
    out = fuser3([], FakeOverview(SHELF, SHELF), count_source="shelf").detail_visit(visit(["cantata"]), 3000.0, 6000.0)
    assert out.removed == 1 and "카메라 개수로 셈" in out.detail
    # 3차 T05 꼴: 센서 없음, 전체 카메라 동과루 -3
    out = fuser3([], FakeOverview(SHELF, after(donggwaru=-3))).detail_visit(visit(["donggwaru"] * 3), 3000.0, 6000.0)
    assert out.removed == 3


def test_kind_swap_only_when_the_other_camera_does_not_back_the_overview_kind():
    # 5차 C18: 센서 애플사이다 -1, 전체 카메라 동과루 -1, 선반 지도 변화 없음 → 같은 물건 1개
    sensors = lambda: [count(3500.0, "L3", -1)]
    over = lambda: FakeOverview(SHELF, after(donggwaru=-1))
    out = fuser3(sensors(), over()).detail_visit(visit(), 3000.0, 6000.0)
    assert out.removed == 1 and "donggwaru -1 (센서 applecider 와 같은 물건으로 봄 — 안 셈)" in out.detail
    # 선반 지도도 동과루 -1 을 봤으면 받쳐진 것 — 다른 물건이다 (2개)
    assert fuser3(sensors(), over()).detail_visit(visit(["donggwaru"]), 3000.0, 6000.0).removed == 2
    # 다른 카메라가 없으면(전체 카메라를 못 세서 선반 지도로 셈) 같은 사건인지 모른다 — 예전처럼
    out = fuser3(sensors(), FakeOverview(None)).detail_visit(visit(["donggwaru"]), 3000.0, 6000.0)
    assert out.removed == 2
    assert fuser3(sensors(), over(), sensor_kind_swap=False).detail_visit(visit(), 3000.0, 6000.0).removed == 2


def test_rules_never_make_an_empty_visit_out_of_a_sensor_record():
    # 꺼냈다 되돌림 (센서 L1 -1 · +1), 두 카메라 모두 변화 없음 → (1, 1). 0·0 방문은 함께 있던 손님의 집기까지 지운다
    out = fuser3([count(3500.0, "L1", -1), count(4500.0, "L1", 1)], FakeOverview(SHELF, SHELF)).detail_visit(
        visit(), 3000.0, 6000.0)
    assert (out.removed, out.added) == (1, 1)


def test_rules_do_nothing_under_the_sensor_rule():
    out = fuser3([count(3500.0, "L3", -1)], FakeOverview(SHELF, after(donggwaru=-1)), sensor_kind_rule="sensor"
                 ).detail_visit(visit(), 3000.0, 6000.0)
    assert (out.removed, out.added) == (1, 0)
