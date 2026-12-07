"""선반 물품 종류 검사 (fusion.shelf_kind_check, src/fusion/shelf_kinds.py, 후속 97).

사용자 설계: 선반의 물건 전체를 보고, 선반 앞에 사람이 있다가 없어질 때마다 판정하고, 오래 유지된 종류만 그 자리의 종류로 친다.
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
from src.fusion.shelf_kinds import ShelfKindWatch  # noqa: E402
from src.risk.customers import ShelfVisit  # noqa: E402
from test_overview_instant import frame_at, make_judge  # noqa: E402

# 앞줄 셋 (왼쪽부터 애플사이다 · 동과루 · 칸타타) 과 그 뒤의 윗부분만 보이는 것들
A, D, C = (100, 100, 130, 160), (130, 100, 160, 160), (160, 100, 190, 160)
A_BACK, D_BACK = (96, 84, 124, 110), (118, 80, 146, 104)


def box(kind, spot, score=0.9):
    return [kind, *spot, score]


SHELF = [box("applecider", A), box("donggwaru", D), box("cantata", C), box("applecider", A_BACK), box("donggwaru", D_BACK)]


def feed(w, start_ms, seconds, items, blocked=False, step=100.0):
    out = []
    for i in range(int(round(seconds * 1000 / step))):
        out += w.update(start_ms + i * step, items, blocked)
    return out


def watch(hold=1.0):
    return ShelfKindWatch(hold, 0.25)


def swapped():
    return [box("donggwaru", A), box("applecider", D), box("cantata", C), box("applecider", A_BACK), box("donggwaru", D_BACK)]


# ---------------------------------------------------------------------- 등록 · 판정 시점

def test_first_look_registers_the_kind_of_every_item():
    w = watch()
    assert feed(w, 0, 2.0, SHELF) == []
    assert w.registered_ms is not None
    assert sorted(s.expected for s in w.spots) == ["applecider", "applecider", "cantata", "donggwaru", "donggwaru"]


def test_swap_is_found_when_the_person_leaves():
    w = watch()
    feed(w, 0, 2.0, SHELF)
    feed(w, 2000, 3.0, None, blocked=True)
    events = feed(w, 5000, 2.0, swapped())
    assert [(e["what"], e["expected"], e["seen"]) for e in events] == [("wrong", "applecider", "donggwaru"),
                                                                         ("wrong", "donggwaru", "applecider")]
    e = events[0]
    assert (e["start_ms"], e["end_ms"]) == (2000.0, 5000.0)      # 그 사이 선반 앞에 있던 사람을 찾을 구간
    assert 6000.0 <= e["confirmed_ms"] <= 6200.0                 # 사람이 비킨 뒤 1초를 채워야 확정
    assert len(w.standing) == 2


def test_nothing_is_judged_until_the_kind_has_held_long_enough():
    w = watch(hold=1.0)
    feed(w, 0, 2.0, SHELF)
    feed(w, 2000, 3.0, None, blocked=True)
    assert feed(w, 5000, 0.8, swapped()) == []


def test_short_misread_after_a_visit_is_ignored():
    # 사람이 비킨 직후 0.4초 동안 동과루가 애플사이다로 읽혔다가 돌아왔다 — 깜빡임이다
    w = watch()
    feed(w, 0, 2.0, SHELF)
    feed(w, 2000, 3.0, None, blocked=True)
    flick = [box("applecider", A), box("applecider", D), box("cantata", C)]
    assert feed(w, 5000, 0.4, flick) == []
    assert feed(w, 5400, 3.0, SHELF) == []
    assert w.standing == []


def test_misread_that_keeps_coming_back_never_becomes_the_kind():
    w = watch()
    feed(w, 0, 2.0, SHELF)
    feed(w, 2000, 3.0, None, blocked=True)
    flick = [box("applecider", A), box("applecider", D), box("cantata", C)]
    out = []
    for i in range(10):       # 0.5초 틀리게 · 0.5초 맞게를 되풀이
        out += feed(w, 5000 + i * 1000, 0.5, flick) + feed(w, 5500 + i * 1000, 0.5, SHELF[:3])
    assert out == []


def test_kind_does_not_change_while_nobody_visits():
    # 아무도 다녀가지 않았는데 다르게 읽힌다 — 물건은 사람이 없으면 안 바뀐다. 읽기 오류다
    w = watch()
    feed(w, 0, 2.0, SHELF)
    assert feed(w, 2000, 5.0, swapped()) == []


def test_item_seen_only_now_and_then_is_not_a_kind():
    # 사람이 다녀간 뒤 열 장면에 한 번꼴로만 다른 종류가 잡힌다 — 드문드문 보이는 것은 종류로 치지 않는다
    w = watch(hold=0.5)
    feed(w, 0, 2.0, SHELF)
    feed(w, 2000, 3.0, None, blocked=True)
    out = []
    for i in range(300):
        out += w.update(5000 + i * 100.0, [box("donggwaru", A)] if i % 10 == 0 else [], False)
    assert out == []


def test_two_boxes_on_one_item_are_read_as_the_stronger_one():
    # 같은 물건에 상자가 둘 (종류만 다르게 겹쳐 잡힘, 4차 N08-1) — 점수 높은 쪽만 읽는다. 자리가 둘로 늘지 않는다
    w = watch()
    both = SHELF + [box("donggwaru", A_BACK, 0.4)]
    feed(w, 0, 2.0, both)
    feed(w, 2000, 3.0, None, blocked=True)
    assert feed(w, 5000, 3.0, both) == []
    assert len(w.spots) == 5


def test_weak_boxes_are_not_read():
    w = watch()
    feed(w, 0, 2.0, SHELF)
    feed(w, 2000, 3.0, None, blocked=True)
    assert feed(w, 5000, 3.0, [box("donggwaru", A, 0.2), box("donggwaru", D), box("cantata", C)]) == []


# ---------------------------------------------------------------------- 물건 전체 · 뒤 자리

def test_item_behind_the_front_one_is_judged_too():
    # 뒤 자리의 애플사이다가 칸타타로 읽힌다 — 칸타타 자리는 물건 하나 크기보다 멀다. 옆 줄이 드러난 것으로 설명이 안 된다
    w = watch()
    feed(w, 0, 2.0, SHELF)
    feed(w, 2000, 3.0, None, blocked=True)
    events = feed(w, 5000, 2.0, [box("applecider", A), box("donggwaru", D), box("cantata", C), box("cantata", A_BACK)])
    assert [(e["what"], e["expected"], e["seen"]) for e in events] == [("wrong", "applecider", "cantata")]


def test_neighbour_item_showing_behind_an_emptied_row_is_not_a_mismatch():
    # 4차 L1: 동과루를 다 꺼내자 그 뒤 자리에서 옆 줄의 애플사이다가 보인다 — 앞 물건이 빠져 드러난 것, 놓인 것이 아니다
    w = watch()
    shelf = [box("applecider", A), box("donggwaru", D), box("cantata", C), box("donggwaru", A_BACK)]
    feed(w, 0, 2.0, shelf)
    feed(w, 2000, 3.0, None, blocked=True)
    assert feed(w, 5000, 3.0, [box("applecider", A), box("cantata", C), box("applecider", A_BACK)]) == []
    assert [(r["expected"], r["seen"]) for r in w.reveals] == [("donggwaru", "applecider")]


def test_front_item_is_always_judged():
    # 맨 앞 자리는 앞에 선 것이 없다 — 옆 줄의 종류가 읽혀도 드러난 것일 수 없다
    w = watch()
    feed(w, 0, 2.0, SHELF)
    feed(w, 2000, 3.0, None, blocked=True)
    events = feed(w, 5000, 2.0, [box("donggwaru", A), box("donggwaru", D), box("cantata", C)])
    assert [(e["expected"], e["seen"]) for e in events] == [("applecider", "donggwaru")]


def test_new_place_takes_the_kind_of_the_nearest_registered_place():
    # 사람이 다녀간 뒤 새 자리에 물건이 섰다 — 가장 가까운 등록 자리의 종류가 그 자리의 종류다
    w = watch()
    feed(w, 0, 2.0, SHELF[:3])
    feed(w, 2000, 3.0, None, blocked=True)
    near_c = (166, 122, 196, 182)         # 칸타타 자리 바로 앞 (겹침은 절반이 안 된다 — 새 자리다)
    events = feed(w, 5000, 2.0, SHELF[:3] + [box("donggwaru", near_c)])
    assert [(e["expected"], e["seen"]) for e in events] == [("cantata", "donggwaru")]


def test_new_place_behind_a_registered_one_showing_a_neighbour_kind_is_not_judged():
    # 새 자리가 등록 자리의 뒤에 있고 읽힌 종류의 등록 자리가 가까이 있다 — 옆 줄의 물건이 드러난 것일 수 있다
    w = watch()
    feed(w, 0, 2.0, SHELF[:3])
    feed(w, 2000, 3.0, None, blocked=True)
    assert feed(w, 5000, 2.0, SHELF[:3] + [box("donggwaru", (166, 78, 196, 138))]) == []
    assert [(r["expected"], r["seen"]) for r in w.reveals] == [("cantata", "donggwaru")]


def test_new_place_far_from_every_registered_place_is_not_judged():
    w = watch()
    feed(w, 0, 2.0, SHELF[:3])
    feed(w, 2000, 3.0, None, blocked=True)
    assert feed(w, 5000, 2.0, SHELF[:3] + [box("donggwaru", (400, 100, 430, 160))]) == []


def test_item_first_read_late_with_nobody_around_is_registered_as_it_is():
    # 등록 뒤 아무도 안 다녀갔는데 처음 잡힌 물건 — 늦게 잡힌 원래 물건이다. 옆 자리의 종류를 물려받지 않는다
    w = watch()
    feed(w, 0, 2.0, SHELF[:3])
    assert feed(w, 2000, 2.0, SHELF) == []
    feed(w, 4000, 3.0, None, blocked=True)
    assert feed(w, 7000, 2.0, SHELF) == []


# ---------------------------------------------------------------------- 바로잡힘 · 여러 번의 방문

def test_putting_it_right_is_reported():
    w = watch()
    feed(w, 0, 2.0, SHELF)
    feed(w, 2000, 3.0, None, blocked=True)
    feed(w, 5000, 2.0, swapped())
    feed(w, 7000, 3.0, None, blocked=True)
    events = feed(w, 10000, 2.0, SHELF)
    assert sorted((e["what"], e["expected"]) for e in events) == [("restored", "applecider"), ("restored", "donggwaru")]
    assert w.standing == []


def test_still_wrong_after_the_next_visit_is_not_reported_again():
    w = watch()
    feed(w, 0, 2.0, SHELF)
    feed(w, 2000, 3.0, None, blocked=True)
    feed(w, 5000, 2.0, swapped())
    feed(w, 7000, 3.0, None, blocked=True)
    assert feed(w, 10000, 2.0, swapped()) == []
    assert len(w.standing) == 2


def test_check_cut_short_by_the_next_person_covers_both_visits():
    # 비킨 뒤 0.5초 만에 다음 사람이 가렸다 — 판정을 못 끝냈다. 다음에 비켰을 때 두 방문을 함께 본다
    w = watch()
    feed(w, 0, 2.0, SHELF)
    feed(w, 2000, 3.0, None, blocked=True)
    assert feed(w, 5000, 0.5, swapped()) == []
    feed(w, 5500, 2.5, None, blocked=True)
    events = feed(w, 8000, 2.0, swapped())
    assert [(e["start_ms"], e["end_ms"]) for e in events] == [(2000.0, 8000.0)] * 2


def test_frames_without_detection_do_not_count():
    w = watch()
    feed(w, 0, 2.0, SHELF)
    feed(w, 2000, 3.0, None, blocked=True)
    assert feed(w, 5000, 5.0, None) == []


def test_region_keeps_only_items_on_the_shelf():
    w = watch()
    region = (90, 70, 200, 170)
    for i in range(20):
        w.update(i * 100.0, SHELF + [box("cantata", (500, 300, 530, 360))], False, region)
    assert len(w.spots) == 5


# ---------------------------------------------------------------------- 판정에 잇기

def judge_with(**cfg):
    judge, risk = make_judge(overview_instant=True, item_tracks=True, shelf_kind_check=True,
                             sensor_kinds={"L1": "cantata", "L2": "donggwaru"}, **cfg)
    return judge, risk


def look(judge, start_ms, seconds, items, blocked=False):
    """선반 카메라 장면을 판정에 넣는다 (가려진 동안은 선반 지도가 '안 끝난 방문'을 알려 준다)."""
    for i in range(int(seconds * 10)):
        judge.detail_step(start_ms + i * 100.0, [], [], [], open_visits=[(start_ms, "shelf")] if blocked else [],
                          products=items)


def customer(risk, pid, ms=500.0):
    return risk.book.add_shelf_visit(ShelfVisit(pid, "shelf", 0, 0, 0, 0, "shelf", "[shelf] 변화 없음"), ms)


def test_setting_is_off_by_default_and_needs_the_shelf_camera_items():
    assert not FusionConfig().shelf_kind_check
    judge, risk = make_judge(overview_instant=True, item_tracks=True)
    assert judge.kinds is None
    judge, risk = judge_with()
    for i in range(30):
        judge.detail_step(i * 100.0, [], [], [], open_visits=[], products=None)     # 상품 상자가 안 들어온다 — 아무 일도 안 한다
    assert judge.kinds.spots == [] and judge.lane_alerts == []


def test_swap_alerts_and_the_customer_at_the_shelf_is_not_cleared():
    judge, risk = judge_with()
    c = customer(risk, 1)
    judge.fuser.note_band(3000.0, 1)                 # 1번이 그 사이 선반 앞에 있었다
    look(judge, 0, 2.0, SHELF)
    look(judge, 2000, 3.0, [], blocked=True)
    look(judge, 5000, 2.0, swapped())
    kinds = sorted((a["lane"], a["kind"], a["seen"], a["pid"]) for a in judge.lane_alerts)
    assert kinds == [("L2", "donggwaru", "applecider", 1), ("선반", "applecider", "donggwaru", 1)]   # 애플사이다는 센서 레인이 없다
    assert c.lane_mismatches == ["선반 (applecider 자리) 에 donggwaru", "L2 (donggwaru 자리) 에 applecider"]
    event = risk._judge(c, frame_at(9000.0))
    assert event.level == RiskLevel.REVIEW and "레인의 상품과 다른 물품을 놓음" in event.reason and "확인 필요" in event.reason


def test_everyone_who_was_at_the_shelf_is_noted_and_nobody_else():
    judge, risk = judge_with()
    a, b, other = customer(risk, 1), customer(risk, 2), customer(risk, 3)
    judge.fuser.note_band(3000.0, 1)
    judge.fuser.note_band(4000.0, 2)
    judge.fuser.note_band(9000.0, 3)                 # 3번은 그 뒤에 왔다
    look(judge, 0, 2.0, SHELF)
    look(judge, 2000, 3.0, [], blocked=True)
    look(judge, 5000, 2.0, swapped())
    assert a.lane_notes and b.lane_notes and not other.lane_notes
    assert all(al["pids"] == [1, 2] and al["pid"] == -1 for al in judge.lane_alerts)


def test_alert_without_anyone_known_at_the_shelf():
    judge, risk = judge_with()
    look(judge, 0, 2.0, SHELF)
    look(judge, 2000, 3.0, [], blocked=True)
    look(judge, 5000, 2.0, swapped())
    assert len(judge.lane_alerts) == 2 and all(a["pids"] == [] for a in judge.lane_alerts)


def test_customer_already_gone_is_marked_late():
    judge, risk = judge_with()
    c = customer(risk, 1)
    judge.fuser.note_band(3000.0, 1)
    look(judge, 0, 2.0, SHELF)
    look(judge, 2000, 3.0, [], blocked=True)
    c.departed = True                                # 검사가 끝나기 전에 나가서 판정이 났다
    look(judge, 5000, 2.0, swapped())
    assert all(a["late"] == [1] for a in judge.lane_alerts)


def test_putting_it_right_is_kept_in_the_alert_list():
    judge, risk = judge_with()
    look(judge, 0, 2.0, SHELF)
    look(judge, 2000, 3.0, [], blocked=True)
    look(judge, 5000, 2.0, swapped())
    look(judge, 7000, 3.0, [], blocked=True)
    look(judge, 10000, 2.0, SHELF)
    assert [a["what"] for a in judge.lane_alerts] == ["wrong", "wrong", "restored", "restored"]


def test_merged_customers_keep_the_note_once():
    judge, risk = judge_with()
    a, b = customer(risk, 1), customer(risk, 2)
    a.lane_notes.append("L2 (donggwaru 자리) 에 applecider")
    b.lane_notes.append("L2 (donggwaru 자리) 에 applecider")
    risk.book.merge(2, 1)
    assert risk.book.customers[1].lane_mismatches == ["L2 (donggwaru 자리) 에 applecider"]
