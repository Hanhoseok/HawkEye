"""계산대에 있는지는 선반 카메라가 본 발 자리로도 인정한다 (CustomerBook.shelf_foot · DualJudge._shelf_checkout, 후속 101).

배경 (5차 · 4차 L1 17.3초): 결제하던 손님이 매장 카메라에서 앞사람에게 가려 머리 · 어깨만 보였다. 사람 상자의 아래 끝이
몸 가운데라 발 자리가 계산대 구역 밖으로 튀었고, 막 구역에 들어온 다른 손님이 결제를 받았다 (4차는 주인 없는 결제).
선반 카메라는 그 손님의 발을 가림 없이 보고 있었다 (사용자 2026-12-08).
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from src.core.config import FusionConfig  # noqa: E402
from src.core.types import ZoneType  # noqa: E402
from src.fusion.judge import DualJudge  # noqa: E402
from src.fusion.shelf_events import TimeAxis  # noqa: E402
from src.risk.customers import CHECKOUT_SEEN_MS  # noqa: E402
from src.risk.payments import PaymentEvent  # noqa: E402
from src.zones.floor import FloorMap, FloorZone  # noqa: E402
from test_risk import AISLE, CHECKOUT, at, engine, person  # noqa: E402
from test_swap_ask_detail import CORNERS, DETAIL, OVERVIEW, H, W, detail_box  # noqa: E402
from test_swap_ask_detail import person as seen  # noqa: E402

PAY = 4.0


def play(shelf=lambda t: True, hidden_y=AISLE, pay=PAY, until=4.5):
    """손님 1 은 처음부터 계산대에 서 있지만 매장 카메라에서는 발 자리가 hidden_y (구역 밖) 로 잡힌다.
    손님 2 는 3.5초에 계산대 구역으로 들어온다. shelf(t) = 선반 카메라가 그때 손님 1 의 발을 계산대 구역 안에서 봤나 (None = 못 봄)."""
    eng = engine(payments=[PaymentEvent(time_sec=pay, items=1)])
    for i in range(10, int(until * 10)):
        t = i / 10
        eng.update(at(t), [person(1, hidden_y), person(2, CHECKOUT if t >= 3.5 else AISLE, x=250)])
        if shelf(t) is not None:            # 선반 카메라의 장면은 매장 카메라의 장면 사이에 온다
            eng.book.shelf_foot(1, t * 1000.0 + 30.0, shelf(t))
    return eng


def test_payment_goes_to_the_customer_the_shelf_camera_sees_at_the_counter():
    """매장 카메라에서는 가려 구역 밖으로 보이지만 선반 카메라가 계산대에서 봤다 — 오래 서 있던 그 손님이 결제자다."""
    eng = play()
    assert eng.book.payments[0].person_id == 1 and eng.book.payments[0].method == "checkout"


def test_without_the_shelf_camera_the_one_who_just_stepped_in_gets_it():
    eng = play(shelf=lambda t: None)
    assert eng.book.payments[0].person_id == 2


def test_shelf_camera_alone_is_enough_when_nobody_else_is_at_the_counter():
    """주인 없는 결제였던 모양 (4차 L1): 매장 카메라는 계산대에 아무도 없다고 봤다."""
    eng = engine(payments=[PaymentEvent(time_sec=PAY, items=1)])
    for i in range(10, 45):
        eng.update(at(i / 10), [person(1, AISLE)])
        eng.book.shelf_foot(1, i * 100.0 + 30.0, True)
    assert eng.book.payments[0].person_id == 1
    assert play(shelf=lambda t: None, until=3.4, pay=3.3).book.payments[0].method == "unmatched"


def test_seen_outside_the_counter_by_the_shelf_camera_is_no_longer_standing():
    """선반 카메라가 그 손님의 발을 구역 밖에서 보면 계산대에 있다고 두지 않는다."""
    eng = play(shelf=lambda t: t < 2.0)
    c = eng.book.customers[1]
    assert c.shelf_checkout_ms is None and c.checkout_since_ms is None
    assert eng.book.payments[0].person_id == 2


def test_an_old_sighting_does_not_keep_the_customer_at_the_counter():
    """선반 카메라가 더는 못 보면 (발목이 안 보이거나 화면 밖) 본 지 CHECKOUT_SEEN_MS 뒤부터는 매장 카메라를 따른다."""
    eng = play(shelf=lambda t: True if t < 2.0 else None)
    c = eng.book.customers[1]
    assert c.checkout_since_ms is None and c.last_checkout_ms < 2000.0 + CHECKOUT_SEEN_MS
    assert eng.book.payments[0].person_id == 2


def test_customer_the_store_camera_never_made_is_not_created():
    eng = engine()
    eng.book.shelf_foot(7, 1000.0, True)
    assert 7 not in eng.book.customers


def test_customer_who_left_is_not_brought_back_to_the_counter():
    eng = play()
    eng.book.customers[1].departed = True
    eng.book.customers[1].checkout_since_ms = None
    eng.book.shelf_foot(1, 9000.0, True)
    assert eng.book.customers[1].checkout_since_ms is None


def test_merged_customers_keep_the_latest_sighting():
    eng = play(until=3.0)
    eng.book._get(5, 2000.0).shelf_checkout_ms = 9999.0
    eng.book.merge(5, 1)
    assert eng.book.customers[eng.book.resolve(1)].shelf_checkout_ms == 9999.0


# ------------------------------------------------------------------ 판정기: 선반 카메라의 발 → 장부

COUNTER = FloorZone("counter", ZoneType.CHECKOUT, ((0.0, 0.0), (120.0, 0.0), (120.0, 120.0), (0.0, 120.0)))
AT_COUNTER, AWAY_FROM_IT = (60.0, 60.0), (300.0, 300.0)
"""바닥 자리 (cm): 계산대 구역 안 · 밖."""


class Book:
    def __init__(self):
        self.calls = []

    def resolve(self, pid):
        return pid

    def shelf_foot(self, pid, ms, at_checkout):
        self.calls.append((pid, ms, at_checkout))


class Risk:
    def __init__(self):
        self.book = Book()

    def reset(self):
        pass


def judge(shelf_floor=True, zones=(COUNTER,)):
    j = DualJudge(FusionConfig(position_mode="floor"), Risk(), FloorMap("overview", CORNERS, OVERVIEW, list(zones)),
                  (1.0, 0.0), TimeAxis(15.0), TimeAxis(15.0), W, (W, H), {}, None, None,
                  detail_floor=FloorMap("detail", CORNERS, DETAIL) if shelf_floor else None, detail_height=H)
    j.reset()
    j.linker._current[1] = 11          # 선반 카메라 1번 = 손님 11
    return j


def test_shelf_camera_foot_inside_the_counter_zone_is_told_to_the_book():
    j = judge()
    j._shelf_checkout(1, 1000.0, seen(1, detail_box(AT_COUNTER)))
    j._shelf_checkout(1, 1066.0, seen(1, detail_box(AWAY_FROM_IT)))
    assert j.risk.book.calls == [(11, 1000.0, True), (11, 1066.0, False)]


def test_hidden_ankles_say_nothing():
    """발목이 안 보이면 상자 아래 끝은 발이 아닐 수 있다 — 안이라고도 밖이라고도 안 한다."""
    j = judge()
    j._shelf_checkout(1, 1000.0, seen(1, detail_box(AT_COUNTER), ankles=False))
    assert j.risk.book.calls == []


def test_person_not_linked_to_a_customer_says_nothing():
    j = judge()
    j._shelf_checkout(2, 1000.0, seen(2, detail_box(AT_COUNTER)))
    assert j.risk.book.calls == []


def test_without_a_shelf_camera_floor_map_nothing_is_told():
    j = judge(shelf_floor=False)
    j._shelf_checkout(1, 1000.0, seen(1, detail_box(AT_COUNTER)))
    assert j.risk.book.calls == []
